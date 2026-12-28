//! ES256 and RS256 keys as PEM and JWK, and certificate requests. Keys come from
//! the script on each call and are never kept. Errors carry a fixed code.
use super::{MAX_MAC_MESSAGE, Reply};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, STANDARD_NO_PAD, URL_SAFE_NO_PAD},
};
use ring::{
    agreement,
    rand::SystemRandom,
    signature::{
        ECDSA_P256_SHA256_ASN1_SIGNING, ECDSA_P256_SHA256_FIXED, ECDSA_P256_SHA256_FIXED_SIGNING,
        EcdsaKeyPair, EcdsaSigningAlgorithm, KeyPair, RSA_PKCS1_2048_8192_SHA256, RSA_PKCS1_SHA256,
        RsaKeyPair, UnparsedPublicKey,
    },
};
use sha2::{Digest, Sha256};

/// Room for a 4096-bit RSA private key with its header lines.
const MAX_PEM: usize = 16 * 1024;
const MAX_NAMES: usize = 100;

const SEQUENCE: u8 = 0x30;
const SET: u8 = 0x31;
const INTEGER: u8 = 0x02;
const BITS: u8 = 0x03;
const OCTETS: u8 = 0x04;
const NULL: u8 = 0x05;
const OID: u8 = 0x06;
const UTF8: u8 = 0x0c;

const RSA_ENCRYPTION: &[u8] = &[0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01];
const RSA_SHA256: &[u8] = &[0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x0b];
const EC_PUBLIC_KEY: &[u8] = &[0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01];
const P256: &[u8] = &[0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07];
const ECDSA_SHA256: &[u8] = &[0x2a, 0x86, 0x48, 0xce, 0x3d, 0x04, 0x03, 0x02];
const COMMON_NAME: &[u8] = &[0x55, 0x04, 0x03];
const EXTENSION_REQUEST: &[u8] = &[0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x09, 0x0e];
const ALTERNATIVE_NAME: &[u8] = &[0x55, 0x1d, 0x11];

pub(super) fn crypto(fields: &[String]) -> Reply {
    let value = match fields {
        [op] if op == "crypto.es256KeyPair" => return generate(),
        [op, private, message] if op == "crypto.sign" => signature(private, message)?,
        [op, public, message, given] if op == "crypto.verify" => {
            u8::from(verify(public, message, given)?).to_string()
        }
        [op, private] if op == "crypto.publicKey" => {
            public_pem(&private_key(private, &ECDSA_P256_SHA256_FIXED_SIGNING)?.public())
        }
        [op, public] if op == "crypto.jwk" => jwk(&public_key(public)?),
        [op, public] if op == "crypto.thumbprint" => {
            URL_SAFE_NO_PAD.encode(Sha256::digest(jwk(&public_key(public)?)))
        }
        [op, kty, crv, x, y, n, e] if op == "crypto.publicKeyFromJwk" => {
            public_pem(&from_jwk(kty, crv, x, y, n, e)?)
        }
        [op, private, names @ ..] if op == "crypto.certificateRequest" => {
            certificate_request(private, names)?
        }
        _ => return Err("operation"),
    };
    Ok(vec![value])
}

enum Public {
    /// The uncompressed point: 4, then x and y.
    Ec([u8; 65]),
    /// The modulus and the exponent without leading zeros.
    Rsa(Vec<u8>, Vec<u8>),
    Ed25519([u8; 32]),
}

enum Private {
    Ec(Box<EcdsaKeyPair>),
    Rsa(Box<RsaKeyPair>),
}

impl Private {
    fn public(&self) -> Public {
        match self {
            Self::Ec(pair) => Public::Ec(
                pair.public_key()
                    .as_ref()
                    .try_into()
                    .expect("a P-256 point has 65 bytes"),
            ),
            Self::Rsa(pair) => {
                rsa_public(pair.public_key().as_ref()).expect("ring writes its own public key")
            }
        }
    }

    fn sign(&self, message: &[u8]) -> Result<Vec<u8>, &'static str> {
        let random = SystemRandom::new();
        match self {
            Self::Ec(pair) => pair
                .sign(&random, message)
                .map(|signature| signature.as_ref().to_vec())
                .map_err(|_| "crypto"),
            Self::Rsa(pair) => {
                let mut signature = vec![0; pair.public().modulus_len()];
                pair.sign(&RSA_PKCS1_SHA256, &random, message, &mut signature)
                    .map_err(|_| "crypto")?;
                Ok(signature)
            }
        }
    }
}

/// A P-256 private key that signs for the sign-in provider.
pub(crate) struct Es256(Private);

/// The key of a PEM private key, when it is P-256.
pub(crate) fn es256(text: &str) -> Result<Es256, &'static str> {
    match private_key(text, &ECDSA_P256_SHA256_FIXED_SIGNING)? {
        key @ Private::Ec(_) => Ok(Es256(key)),
        Private::Rsa(_) => Err("input"),
    }
}

impl Es256 {
    /// Unpadded base64url, as a JSON web signature carries it.
    pub(crate) fn sign(&self, message: &[u8]) -> Result<String, &'static str> {
        Ok(URL_SAFE_NO_PAD.encode(self.0.sign(message)?))
    }

    /// `x` and `y` of the public point, as a JSON web key holds them.
    pub(crate) fn point(&self) -> (String, String) {
        let Public::Ec(point) = self.0.public() else {
            unreachable!("es256 keeps P-256 keys only")
        };
        (base64url(&point[1..33]), base64url(&point[33..]))
    }

    /// The thumbprint of the public key (RFC 7638).
    pub(crate) fn id(&self) -> String {
        base64url(&Sha256::digest(jwk(&self.0.public())))
    }
}

pub(crate) fn base64url(bytes: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(bytes)
}

#[cfg(all(test, unix))]
pub(crate) fn from_base64url(text: &str) -> Option<Vec<u8>> {
    URL_SAFE_NO_PAD.decode(text).ok()
}

#[cfg(all(test, unix))]
pub(crate) fn key_operation(fields: &[String]) -> Reply {
    crypto(fields)
}

// DER, as far as keys and certificate requests need it.

struct Der<'a>(&'a [u8]);

impl<'a> Der<'a> {
    /// The content of the next value, which must have this tag.
    fn take(&mut self, tag: u8) -> Result<&'a [u8], &'static str> {
        let [found, first, rest @ ..] = self.0 else {
            return Err("input");
        };
        if *found != tag {
            return Err("input");
        }
        let (length, rest) = match (*first, rest) {
            (short @ 0..=0x7f, rest) => (usize::from(short), rest),
            (0x81, [length, rest @ ..]) => (usize::from(*length), rest),
            (0x82, [high, low, rest @ ..]) => {
                (usize::from(u16::from_be_bytes([*high, *low])), rest)
            }
            _ => return Err("input"),
        };
        let (content, after) = rest.split_at_checked(length).ok_or("input")?;
        self.0 = after;
        Ok(content)
    }

    fn end(&self) -> Result<(), &'static str> {
        self.0.is_empty().then_some(()).ok_or("input")
    }
}

fn der(tag: u8, parts: &[&[u8]]) -> Vec<u8> {
    let length: usize = parts.iter().map(|part| part.len()).sum();
    let mut out = vec![tag];
    match u16::try_from(length).expect("keys and names stay below 64 KiB") {
        short @ 0..=0x7f => out.push(short as u8),
        one @ 0x80..=0xff => out.extend([0x81, one as u8]),
        two => {
            out.push(0x82);
            out.extend(two.to_be_bytes());
        }
    }
    for part in parts {
        out.extend_from_slice(part);
    }
    out
}

// An unsigned number: a zero stands before a set top bit.
fn number(bytes: &[u8]) -> Vec<u8> {
    let zero: &[u8] = if bytes.first().is_some_and(|first| *first >= 0x80) {
        &[0]
    } else {
        &[]
    };
    der(INTEGER, &[zero, bytes])
}

fn unsigned(bytes: &[u8]) -> Result<Vec<u8>, &'static str> {
    let at = bytes.iter().position(|byte| *byte != 0).ok_or("input")?;
    Ok(bytes[at..].to_vec())
}

// PEM. Line ends may be real ones or the two characters `\n` of a settings file.

fn pem(text: &str) -> Result<(String, Vec<u8>), &'static str> {
    if text.len() > MAX_PEM {
        return Err("input");
    }
    let text = text.replace("\\n", "\n");
    let rest = text.trim().strip_prefix("-----BEGIN ").ok_or("input")?;
    let (label, rest) = rest.split_once("-----").ok_or("input")?;
    let body = rest
        .strip_suffix("-----")
        .and_then(|rest| rest.strip_suffix(label))
        .and_then(|rest| rest.strip_suffix("-----END "))
        .ok_or("input")?;
    let body: String = body.chars().filter(|c| !c.is_ascii_whitespace()).collect();
    Ok((
        label.to_string(),
        STANDARD.decode(body).map_err(|_| "input")?,
    ))
}

fn armour(label: &str, der: &[u8]) -> String {
    let body = STANDARD.encode(der);
    let mut out = format!("-----BEGIN {label}-----\n");
    for line in body.as_bytes().chunks(64) {
        out.push_str(std::str::from_utf8(line).expect("base64 is ASCII"));
        out.push('\n');
    }
    out.push_str(&format!("-----END {label}-----\n"));
    out
}

fn private_key(text: &str, curve: &'static EcdsaSigningAlgorithm) -> Result<Private, &'static str> {
    let (label, mut bytes) = pem(text)?;
    let key = decoded_private(&label, &bytes, curve);
    bytes.fill(0);
    key
}

fn decoded_private(
    label: &str,
    bytes: &[u8],
    curve: &'static EcdsaSigningAlgorithm,
) -> Result<Private, &'static str> {
    let random = SystemRandom::new();
    let key = match label {
        "PRIVATE KEY" => EcdsaKeyPair::from_pkcs8(curve, bytes, &random)
            .map(|pair| Private::Ec(Box::new(pair)))
            .or_else(|_| RsaKeyPair::from_pkcs8(bytes).map(|pair| Private::Rsa(Box::new(pair))))
            .map_err(|_| "input"),
        "RSA PRIVATE KEY" => RsaKeyPair::from_der(bytes)
            .map(|pair| Private::Rsa(Box::new(pair)))
            .map_err(|_| "input"),
        // What `openssl ecparam -genkey` writes.
        "EC PRIVATE KEY" => {
            let mut outer = Der(bytes);
            let mut key = Der(outer.take(SEQUENCE)?);
            outer.end()?;
            if key.take(INTEGER)? != [1] {
                return Err("input");
            }
            let secret = key.take(OCTETS)?;
            let mut named = Der(key.take(0xa0)?);
            if named.take(OID)? != P256 {
                return Err("input");
            }
            let mut point = Der(key.take(0xa1)?);
            let point = point.take(BITS)?.strip_prefix(&[0]).ok_or("input")?;
            EcdsaKeyPair::from_private_key_and_public_key(curve, secret, point, &random)
                .map(|pair| Private::Ec(Box::new(pair)))
                .map_err(|_| "input")
        }
        _ => Err("input"),
    }?;
    // ring counts a key of 2041 bits as 2048 bits long. It is refused here.
    if let Private::Rsa(pair) = &key {
        rsa_public(pair.public_key().as_ref())?;
    }
    Ok(key)
}

fn rsa_public(bytes: &[u8]) -> Result<Public, &'static str> {
    let mut outer = Der(bytes);
    let mut key = Der(outer.take(SEQUENCE)?);
    outer.end()?;
    let n = unsigned(key.take(INTEGER)?)?;
    let e = unsigned(key.take(INTEGER)?)?;
    key.end()?;
    rsa(n, e)
}

fn rsa(n: Vec<u8>, e: Vec<u8>) -> Result<Public, &'static str> {
    // 2048 to 8192 bits, the range that signatures are checked for. `n` has no
    // leading zero, so 256 bytes are 2048 bits only with the top bit set.
    let short = n.len() < 256 || (n.len() == 256 && n[0] < 0x80);
    // An exponent is odd and at least 3.
    let weak = e.last().is_none_or(|last| last & 1 == 0) || e == [1];
    if short || weak || n.len() > 1024 || e.len() > 5 {
        return Err("input");
    }
    Ok(Public::Rsa(n, e))
}

fn point(bytes: &[u8]) -> Result<Public, &'static str> {
    let point: [u8; 65] = bytes.try_into().map_err(|_| "input")?;
    if point[0] != 4 {
        return Err("input");
    }
    // ring checks a point only when it uses one. An agreement with a key that is
    // thrown away refuses a point that is not on the curve.
    let random = SystemRandom::new();
    let spare = agreement::EphemeralPrivateKey::generate(&agreement::ECDH_P256, &random)
        .map_err(|_| "random")?;
    let peer = agreement::UnparsedPublicKey::new(&agreement::ECDH_P256, point);
    agreement::agree_ephemeral(spare, &peer, |_| ()).map_err(|_| "input")?;
    Ok(Public::Ec(point))
}

/// A PEM of either kind, or an Ed25519 key as `verifyEd25519` takes it.
fn public_key(text: &str) -> Result<Public, &'static str> {
    if !text.trim_start().starts_with("-----BEGIN ") {
        return super::public_key(text).map(Public::Ed25519);
    }
    let (label, bytes) = pem(text)?;
    match label.as_str() {
        "RSA PUBLIC KEY" => rsa_public(&bytes),
        "PUBLIC KEY" => {
            let mut outer = Der(&bytes);
            let mut info = Der(outer.take(SEQUENCE)?);
            outer.end()?;
            let mut algorithm = Der(info.take(SEQUENCE)?);
            let key = info.take(BITS)?.strip_prefix(&[0]).ok_or("input")?;
            info.end()?;
            match algorithm.take(OID)? {
                oid if oid == RSA_ENCRYPTION => rsa_public(key),
                oid if oid == EC_PUBLIC_KEY && algorithm.take(OID)? == P256 => point(key),
                _ => Err("input"),
            }
        }
        _ => Err("input"),
    }
}

fn public_info(public: &Public) -> Vec<u8> {
    let (algorithm, key) = match public {
        Public::Ec(point) => (
            der(SEQUENCE, &[&der(OID, &[EC_PUBLIC_KEY]), &der(OID, &[P256])]),
            point.to_vec(),
        ),
        Public::Rsa(n, e) => (
            der(SEQUENCE, &[&der(OID, &[RSA_ENCRYPTION]), &der(NULL, &[])]),
            der(SEQUENCE, &[&number(n), &number(e)]),
        ),
        Public::Ed25519(key) => (
            der(SEQUENCE, &[&der(OID, &[&[0x2b, 0x65, 0x70]])]),
            key.to_vec(),
        ),
    };
    der(SEQUENCE, &[&algorithm, &der(BITS, &[&[0], &key])])
}

fn public_pem(public: &Public) -> String {
    armour("PUBLIC KEY", &public_info(public))
}

// Members in the order of RFC 7638, so that the same text gives the thumbprint.
// Every value is base64url, which needs no escaping.
fn jwk(public: &Public) -> String {
    let text = |bytes: &[u8]| URL_SAFE_NO_PAD.encode(bytes);
    match public {
        Public::Ec(point) => format!(
            r#"{{"crv":"P-256","kty":"EC","x":"{}","y":"{}"}}"#,
            text(&point[1..33]),
            text(&point[33..])
        ),
        Public::Rsa(n, e) => format!(r#"{{"e":"{}","kty":"RSA","n":"{}"}}"#, text(e), text(n)),
        Public::Ed25519(key) => {
            format!(r#"{{"crv":"Ed25519","kty":"OKP","x":"{}"}}"#, text(key))
        }
    }
}

fn from_jwk(
    kty: &str,
    crv: &str,
    x: &str,
    y: &str,
    n: &str,
    e: &str,
) -> Result<Public, &'static str> {
    let bytes = |text: &str| {
        if text.len() > 1500 {
            return Err("input");
        }
        URL_SAFE_NO_PAD.decode(text).map_err(|_| "input")
    };
    match (kty, crv) {
        ("EC", "P-256") => {
            let (x, y) = (bytes(x)?, bytes(y)?);
            if x.len() != 32 || y.len() != 32 {
                return Err("input");
            }
            point(&[&[4], x.as_slice(), y.as_slice()].concat())
        }
        ("RSA", _) => rsa(unsigned(&bytes(n)?)?, unsigned(&bytes(e)?)?),
        _ => Err("input"),
    }
}

fn generate() -> Reply {
    let random = SystemRandom::new();
    let pkcs8 = EcdsaKeyPair::generate_pkcs8(&ECDSA_P256_SHA256_FIXED_SIGNING, &random)
        .map_err(|_| "random")?;
    let private = armour("PRIVATE KEY", pkcs8.as_ref());
    let public = private_key(&private, &ECDSA_P256_SHA256_FIXED_SIGNING)?.public();
    Ok(vec![public_pem(&public), private])
}

/// Unpadded base64url, as a JSON web signature carries it.
fn signature(private: &str, message: &str) -> Result<String, &'static str> {
    if message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    let key = private_key(private, &ECDSA_P256_SHA256_FIXED_SIGNING)?;
    Ok(URL_SAFE_NO_PAD.encode(key.sign(message.as_bytes())?))
}

// Either base64 alphabet, with padding or without.
fn any_base64(text: &str) -> Option<Vec<u8>> {
    let plain: String = text
        .trim_end_matches('=')
        .chars()
        .map(|c| match c {
            '-' => '+',
            '_' => '/',
            c => c,
        })
        .collect();
    STANDARD_NO_PAD.decode(plain).ok()
}

fn verify(public: &str, message: &str, given: &str) -> Result<bool, &'static str> {
    if message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    let public = public_key(public)?;
    let Some(given) = any_base64(given).filter(|given| given.len() <= 1024) else {
        return Ok(false);
    };
    let message = message.as_bytes();
    Ok(match &public {
        Public::Ec(point) => UnparsedPublicKey::new(&ECDSA_P256_SHA256_FIXED, point)
            .verify(message, &given)
            .is_ok(),
        Public::Rsa(n, e) => UnparsedPublicKey::new(
            &RSA_PKCS1_2048_8192_SHA256,
            der(SEQUENCE, &[&number(n), &number(e)]),
        )
        .verify(message, &given)
        .is_ok(),
        // `verifyEd25519` has its own checks for this kind.
        Public::Ed25519(_) => return Err("input"),
    })
}

fn host_name(name: &str) -> bool {
    let plain = name.strip_prefix("*.").unwrap_or(name);
    name.len() <= 253
        && plain.split('.').all(|label| {
            !label.is_empty()
                && label.len() <= 63
                && !label.starts_with('-')
                && !label.ends_with('-')
                && label
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
}

// PKCS #10 (RFC 2986): the first name is the common name, when it fits there,
// and every name stands among the alternative names.
fn certificate_request(private: &str, names: &[String]) -> Result<String, &'static str> {
    if names.is_empty() || names.len() > MAX_NAMES || !names.iter().all(|name| host_name(name)) {
        return Err("input");
    }
    let key = private_key(private, &ECDSA_P256_SHA256_ASN1_SIGNING)?;
    let subject = match names[0].len() {
        0..=64 => der(
            SEQUENCE,
            &[&der(
                SET,
                &[&der(
                    SEQUENCE,
                    &[
                        &der(OID, &[COMMON_NAME]),
                        &der(UTF8, &[names[0].as_bytes()]),
                    ],
                )],
            )],
        ),
        _ => der(SEQUENCE, &[]),
    };
    let listed: Vec<u8> = names
        .iter()
        .flat_map(|name| der(0x82, &[name.as_bytes()]))
        .collect();
    let extension = der(
        SEQUENCE,
        &[
            &der(OID, &[ALTERNATIVE_NAME]),
            &der(OCTETS, &[&der(SEQUENCE, &[&listed])]),
        ],
    );
    let attributes = der(
        0xa0,
        &[&der(
            SEQUENCE,
            &[
                &der(OID, &[EXTENSION_REQUEST]),
                &der(SET, &[&der(SEQUENCE, &[&extension])]),
            ],
        )],
    );
    let request = der(
        SEQUENCE,
        &[
            &number(&[0]),
            &subject,
            &public_info(&key.public()),
            &attributes,
        ],
    );
    let algorithm = match key {
        Private::Ec(_) => der(SEQUENCE, &[&der(OID, &[ECDSA_SHA256])]),
        Private::Rsa(_) => der(SEQUENCE, &[&der(OID, &[RSA_SHA256]), &der(NULL, &[])]),
    };
    let signed = key.sign(&request)?;
    Ok(armour(
        "CERTIFICATE REQUEST",
        &der(
            SEQUENCE,
            &[&request, &algorithm, &der(BITS, &[&[0], &signed])],
        ),
    ))
}

#[cfg(test)]
#[path = "keys_tests.rs"]
mod tests;
