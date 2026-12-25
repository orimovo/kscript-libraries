//! What the W3C text of Web Authentication Level 2 asks of a server, in its
//! order: section 7.1 for a new passkey and 7.2 for its use. The challenge and
//! the account belong to the caller. Each refusal has a word of its own for the
//! log and the tests. It never holds data of the answer.
use super::cbor::{self, Value};
use base64::Engine;
use ring::{agreement, rand::SystemRandom, signature};
use serde::Deserialize;
use sha2::{Digest, Sha256};

/// The whole answer of a page.
const MAX_ANSWER: usize = 16 * 1024;
const MAX_CREDENTIAL: usize = 1023;
const ES256: i128 = -7;
const RS256: i128 = -257;
const BOM: &[u8] = b"\xef\xbb\xbf";

const PRESENT: u8 = 0x01;
const VERIFIED: u8 = 0x04;
const ELIGIBLE: u8 = 0x08;
const BACKED_UP: u8 = 0x10;
const ATTESTED: u8 = 0x40;
const EXTENDED: u8 = 0x80;

type Checked<T> = Result<T, &'static str>;

/// Where the answers come from, as the operator wrote it down.
#[derive(Clone)]
pub(super) struct Place {
    pub site: String,
    pub domain: String,
}

impl Place {
    /// While somebody develops, each server on the computer has a port of its own.
    fn holds(&self, origin: &str) -> bool {
        origin == self.site
            || self.site == "http://localhost"
                && origin
                    .strip_prefix("http://localhost:")
                    .is_some_and(|port| port.parse::<u16>().is_ok_and(|n| n.to_string() == port))
    }
}

pub(super) fn url() -> base64::engine::GeneralPurpose {
    base64::engine::general_purpose::URL_SAFE_NO_PAD
}

/// What passkey.js sends after it made a passkey.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Made {
    id: String,
    #[serde(rename = "clientDataJSON")]
    client_data: String,
    attestation_object: String,
}

/// What passkey.js sends after it used one.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Used {
    id: String,
    #[serde(rename = "clientDataJSON")]
    client_data: String,
    authenticator_data: String,
    signature: String,
    #[serde(default)]
    user_handle: Option<String>,
}

/// A field that is there, also when it is null.
fn there<'de, D: serde::Deserializer<'de>>(
    input: D,
) -> Result<Option<serde_json::Value>, D::Error> {
    serde_json::Value::deserialize(input).map(Some)
}

/// The browser may add fields that nobody knows yet, so those stay out of it.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ClientData {
    #[serde(rename = "type")]
    kind: String,
    challenge: String,
    origin: String,
    #[serde(default, deserialize_with = "there")]
    cross_origin: Option<serde_json::Value>,
    #[serde(default, deserialize_with = "there")]
    top_origin: Option<serde_json::Value>,
    #[serde(default, deserialize_with = "there")]
    token_binding: Option<serde_json::Value>,
}

/// The part of an answer that the browser wrote.
struct Client {
    data: ClientData,
    hash: [u8; 32],
}

impl Client {
    fn read(bytes: &[u8]) -> Checked<Self> {
        let text = std::str::from_utf8(bytes.strip_prefix(BOM).unwrap_or(bytes));
        let data = text
            .ok()
            .and_then(|text| serde_json::from_str(text).ok())
            .ok_or("client-data")?;
        Ok(Self {
            data,
            // The signature covers the bytes as they came.
            hash: Sha256::digest(bytes).into(),
        })
    }

    fn challenge(&self) -> Checked<Vec<u8>> {
        bytes(&self.data.challenge).ok_or("challenge")
    }

    /// Everything but the challenge, which the caller has spent by now.
    fn check(&self, kind: &str, place: &Place) -> Checked<()> {
        if self.data.kind != kind {
            return Err("type");
        }
        if !place.holds(&self.data.origin) {
            return Err("origin");
        }
        // Stricter than the text: no page of somebody else has this one inside.
        let own = self.data.cross_origin.as_ref().is_none_or(|v| v == false);
        if !own || self.data.top_origin.is_some() {
            return Err("cross-origin");
        }
        if self.data.token_binding.as_ref().is_some_and(
            |binding| !matches!(binding["status"].as_str(), Some(status) if status != "present"),
        ) {
            return Err("token-binding");
        }
        Ok(())
    }
}

fn bytes(text: &str) -> Option<Vec<u8>> {
    url().decode(text).ok()
}

fn credential(id: &str) -> Checked<Vec<u8>> {
    bytes(id)
        .filter(|id| (1..=MAX_CREDENTIAL).contains(&id.len()))
        .ok_or("credential")
}

fn parse<T: serde::de::DeserializeOwned>(answer: &str) -> Checked<T> {
    // An array would also fill a struct.
    if answer.len() > MAX_ANSWER || !answer.trim_start().starts_with('{') {
        return Err("answer");
    }
    serde_json::from_str(answer).map_err(|_| "answer")
}

struct Attested<'a> {
    id: &'a [u8],
    key: &'a [u8],
}

/// What the authenticator says about itself, the person and the passkey.
struct Authenticator<'a> {
    flags: u8,
    counter: u32,
    attested: Option<Attested<'a>>,
}

impl<'a> Authenticator<'a> {
    fn read(data: &'a [u8], place: &Place) -> Checked<Self> {
        let (domain, rest) = data.split_at_checked(32).ok_or("authenticator-data")?;
        let (head, mut rest) = rest.split_at_checked(5).ok_or("authenticator-data")?;
        if domain != Sha256::digest(place.domain.as_bytes()).as_slice() {
            return Err("domain");
        }
        let flags = head[0];
        if flags & PRESENT == 0 {
            return Err("present");
        }
        if flags & VERIFIED == 0 {
            return Err("verified");
        }
        if flags & ELIGIBLE == 0 && flags & BACKED_UP != 0 {
            return Err("backup");
        }
        let mut attested = None;
        if flags & ATTESTED != 0 {
            // The model of the device comes first. Nobody asked for it.
            let (_, after) = rest.split_at_checked(16).ok_or("authenticator-data")?;
            let (length, after) = after.split_at_checked(2).ok_or("authenticator-data")?;
            let length = usize::from(u16::from_be_bytes([length[0], length[1]]));
            let (id, after) = after
                .split_at_checked(length)
                .filter(|_| (1..=MAX_CREDENTIAL).contains(&length))
                .ok_or("credential")?;
            let (_, end) = cbor::first(after).ok_or("key")?;
            let key = &after[..after.len() - end.len()];
            attested = Some(Attested { id, key });
            rest = end;
        }
        if flags & EXTENDED != 0 {
            let (extensions, end) = cbor::first(rest).ok_or("extensions")?;
            extensions.map().ok_or("extensions")?;
            rest = end;
        }
        if !rest.is_empty() {
            return Err("authenticator-data");
        }
        Ok(Self {
            flags,
            counter: u32::from_be_bytes([head[1], head[2], head[3], head[4]]),
            attested,
        })
    }
}

/// The public half of a passkey: the kind that phones, Macs and security keys
/// make, or the one of Windows Hello on a PC without the first.
enum Key<'a> {
    P256([u8; 65]),
    Rsa(&'a [u8]),
}

const RSA_EXPONENT: [u8; 3] = [1, 0, 1];

impl<'a> Key<'a> {
    fn read(cose: &'a [u8]) -> Option<Self> {
        let value = cbor::whole(cose)?;
        let entries = value.map()?;
        let field = |label: i128| cbor::get(entries, &Value::Int(label));
        let number = |label| field(label).and_then(Value::int);
        match (number(1)?, number(3)?, entries.len()) {
            (2, ES256, 5) if number(-1)? == 1 => {
                let mut point = [4; 65];
                let half = |label| field(label)?.bytes().filter(|part| part.len() == 32);
                point[1..33].copy_from_slice(half(-2)?);
                point[33..].copy_from_slice(half(-3)?);
                Some(Self::P256(point))
            }
            (3, RS256, 4) if field(-2)?.bytes()? == RSA_EXPONENT => {
                let modulus = field(-1)?.bytes()?;
                let bits = modulus.len() * 8 - modulus.first()?.leading_zeros() as usize;
                let sound = modulus[0] != 0 && modulus.last()? % 2 == 1;
                (sound && (2048..=4096).contains(&bits)).then_some(Self::Rsa(modulus))
            }
            _ => None,
        }
    }

    /// A made-up point would only show at the first sign-in, when the person
    /// has no other way into the account.
    fn exists(&self) -> bool {
        let Self::P256(point) = self else {
            return true;
        };
        let random = SystemRandom::new();
        agreement::EphemeralPrivateKey::generate(&agreement::ECDH_P256, &random).is_ok_and(|own| {
            let other = agreement::UnparsedPublicKey::new(&agreement::ECDH_P256, point);
            agreement::agree_ephemeral(own, &other, |_| ()).is_ok()
        })
    }

    fn alg(&self) -> i128 {
        match self {
            Self::P256(_) => ES256,
            Self::Rsa(_) => RS256,
        }
    }

    fn signed(&self, data: &[u8], hash: &[u8; 32], proof: &[u8]) -> bool {
        let message = [data, hash].concat();
        match self {
            Self::P256(point) => {
                signature::UnparsedPublicKey::new(&signature::ECDSA_P256_SHA256_ASN1, point)
                    .verify(&message, proof)
                    .is_ok()
            }
            Self::Rsa(modulus) => signature::RsaPublicKeyComponents {
                n: *modulus,
                e: &RSA_EXPONENT[..],
            }
            .verify(&signature::RSA_PKCS1_2048_8192_SHA256, &message, proof)
            .is_ok(),
        }
    }
}

/// A new passkey as the store keeps it.
pub(super) struct New {
    /// Base64url, as the answer had it.
    pub id: String,
    /// The key as the authenticator wrote it, with its algorithm.
    pub key: Vec<u8>,
    pub counter: u32,
    pub eligible: bool,
    pub backed_up: bool,
}

/// An answer that was only read. `challenge` belongs to the caller, who spends
/// it before anything else is looked at.
pub(super) struct Registration {
    id: String,
    credential: Vec<u8>,
    client: Client,
    object: Vec<u8>,
}

impl Registration {
    pub fn read(answer: &str) -> Checked<Self> {
        let made: Made = parse(answer)?;
        Ok(Self {
            credential: credential(&made.id)?,
            id: made.id,
            client: Client::read(&bytes(&made.client_data).ok_or("client-data")?)?,
            object: bytes(&made.attestation_object).ok_or("attestation")?,
        })
    }

    pub fn challenge(&self) -> Checked<Vec<u8>> {
        self.client.challenge()
    }

    pub fn check(self, place: &Place) -> Checked<New> {
        self.client.check("webauthn.create", place)?;
        let object = cbor::whole(&self.object).ok_or("attestation")?;
        let entries = object.map().filter(|e| e.len() == 3).ok_or("attestation")?;
        let field = |name| cbor::get(entries, &Value::Text(name)).ok_or("attestation");
        let data = field("authData")?.bytes().ok_or("attestation")?;
        let said = Authenticator::read(data, place)?;
        let attested = said.attested.ok_or("attested")?;
        if attested.id != self.credential {
            return Err("credential");
        }
        let key = Key::read(attested.key).filter(Key::exists).ok_or("key")?;
        let statement = field("attStmt")?.map().ok_or("statement")?;
        match field("fmt")? {
            Value::Text("none") if statement.is_empty() => {}
            // Signed with the passkey itself. It names no maker.
            Value::Text("packed") if statement.len() == 2 => {
                let part = |name| cbor::get(statement, &Value::Text(name));
                let alg = part("alg").and_then(Value::int);
                let proof = part("sig").and_then(Value::bytes).ok_or("statement")?;
                if alg != Some(key.alg()) || !key.signed(data, &self.client.hash, proof) {
                    return Err("statement");
                }
            }
            _ => return Err("statement"),
        }
        Ok(New {
            id: self.id,
            key: attested.key.to_vec(),
            counter: said.counter,
            eligible: said.flags & ELIGIBLE != 0,
            backed_up: said.flags & BACKED_UP != 0,
        })
    }
}

/// What the store has of the passkey that somebody presents.
pub(super) struct Known {
    pub key: Vec<u8>,
    pub counter: u32,
    pub eligible: bool,
}

/// What a good answer changes in the store.
pub(super) struct Seen {
    pub counter: u32,
    pub backed_up: bool,
}

pub(super) struct Assertion {
    pub id: String,
    pub handle: Option<Vec<u8>>,
    client: Client,
    data: Vec<u8>,
    signature: Vec<u8>,
}

impl Assertion {
    pub fn read(answer: &str) -> Checked<Self> {
        let used: Used = parse(answer)?;
        credential(&used.id)?;
        Ok(Self {
            client: Client::read(&bytes(&used.client_data).ok_or("client-data")?)?,
            data: bytes(&used.authenticator_data).ok_or("authenticator-data")?,
            signature: bytes(&used.signature).ok_or("signature")?,
            handle: used
                .user_handle
                .map(|handle| bytes(&handle).ok_or("handle"))
                .transpose()?,
            id: used.id,
        })
    }

    pub fn challenge(&self) -> Checked<Vec<u8>> {
        self.client.challenge()
    }

    pub fn check(&self, place: &Place, known: &Known) -> Checked<Seen> {
        self.client.check("webauthn.get", place)?;
        let said = Authenticator::read(&self.data, place)?;
        if said.attested.is_some() {
            return Err("authenticator-data");
        }
        let key = Key::read(&known.key).ok_or("key")?;
        if !key.signed(&self.data, &self.client.hash, &self.signature) {
            return Err("signature");
        }
        // A copy of the device counts on its own. Synced passkeys stay at 0.
        if (said.counter != 0 || known.counter != 0) && said.counter <= known.counter {
            return Err("counter");
        }
        if (said.flags & ELIGIBLE != 0) != known.eligible {
            return Err("backup");
        }
        Ok(Seen {
            counter: said.counter,
            backed_up: said.flags & BACKED_UP != 0,
        })
    }
}
