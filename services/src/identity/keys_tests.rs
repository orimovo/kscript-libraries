use super::*;
use ring::signature::ECDSA_P256_SHA256_ASN1;

fn ask(fields: &[&str]) -> Reply {
    crypto(&fields.iter().map(ToString::to_string).collect::<Vec<_>>())
}

fn one(fields: &[&str]) -> String {
    ask(fields).unwrap().remove(0)
}

fn from_members(kty: &str, crv: &str, x: &str, y: &str, n: &str, e: &str) -> String {
    one(&["crypto.publicKeyFromJwk", kty, crv, x, y, n, e])
}

#[test]
fn a_new_pair_signs_and_verifies_its_own_messages() {
    let pair = ask(&["crypto.es256KeyPair"]).unwrap();
    let (public, private) = (&pair[0], &pair[1]);
    assert!(public.starts_with("-----BEGIN PUBLIC KEY-----\n"));
    assert!(private.starts_with("-----BEGIN PRIVATE KEY-----\n"));
    assert_eq!(&one(&["crypto.publicKey", private]), public);
    let signature = one(&["crypto.sign", private, "header.claims"]);
    assert_eq!(signature.len(), 86, "r and s, 32 bytes each");
    let verify =
        |key: &str, message: &str, given: &str| one(&["crypto.verify", key, message, given]);
    assert_eq!(verify(public, "header.claims", &signature), "1");
    assert_eq!(verify(public, "header.claim", &signature), "0");
    assert_eq!(verify(public, "header.claims", &signature[..84]), "0");
    assert_eq!(verify(public, "header.claims", "!"), "0");
    let other = ask(&["crypto.es256KeyPair"]).unwrap().remove(0);
    assert_eq!(verify(&other, "header.claims", &signature), "0");
    // One line with `\n`, as a settings file holds it.
    let line = private.replace('\n', "\\n");
    assert_eq!(&one(&["crypto.publicKey", &line]), public);
}

// RFC 7515, appendix A.3.
#[test]
fn the_es256_token_of_the_rfc_verifies() {
    let public = from_members(
        "EC",
        "P-256",
        "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU",
        "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0",
        "",
        "",
    );
    let message = "eyJhbGciOiJFUzI1NiJ9.eyJpc3MiOiJqb2UiLA0KICJleHAiOjEzMDA4MTkzODAsDQogImh0dHA6\
                   Ly9leGFtcGxlLmNvbS9pc19yb290Ijp0cnVlfQ";
    let signature =
        "DtEhU3ljbEg8L38VWAfUAqOyKAM6-Xx-F4GawxaepmXFCgfTjDxw5djxLa8ISlSApmWQxfKTUJqPP3-Kg6NU1Q";
    assert_eq!(one(&["crypto.verify", &public, message, signature]), "1");
    assert_eq!(
        one(&["crypto.jwk", &public]),
        r#"{"crv":"P-256","kty":"EC","x":"f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU","y":"x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0"}"#
    );
}

// The example of RFC 7638, section 3.1.
#[test]
fn the_thumbprint_of_the_rfc_key_matches() {
    let n = "0vx7agoebGcQSuuPiLJXZptN9nndrQmbXEps2aiAFbWhM78LhWx4cbbfAAtVT86zwu1RK7aPFFxuhDR1L6tS\
             oc_BJECPebWKRXjBZCiFV4n3oknjhMstn64tZ_2W-5JsGY4Hc5n9yBXArwl93lqt7_RN5w6Cf0h4QyQ5v-6\
             5YGjQR0_FDW2QvzqY368QQMicAtaSqzs8KJZgnYb9c7d0zgdAZHzu6qMQvRL5hajrn1n91CbOpbISD08qNLy\
             rdkt-bFTWhAI4vMQFh6WeZu0fM4lFd2NcRwr3XPksINHaQ-G_xBniIqbw0Ls1jF44-csFCur-kEgU8awapJzK\
             nqDKgw";
    let public = from_members("RSA", "", "", "", n, "AQAB");
    assert_eq!(
        one(&["crypto.thumbprint", &public]),
        "NzbLsXh8uDCcd-6MNwXF4W_7noWXFZAfHkxZsRGC9Xs"
    );
    assert_eq!(
        one(&["crypto.jwk", &public]),
        format!(r#"{{"e":"AQAB","kty":"RSA","n":"{n}"}}"#)
    );
}

#[test]
fn an_ed25519_key_has_a_jwk_too() {
    // RFC 8037, appendix A.3, whose key is the one of RFC 8032 test 1.
    let public = "11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=";
    assert_eq!(
        one(&["crypto.thumbprint", public]),
        "kPrK_qmxVWaYVA9wwBF6Iuo3vVzz7TxHCTwXBygrS4k"
    );
}

#[test]
fn a_certificate_request_is_signed_by_its_key() {
    let pair = ask(&["crypto.es256KeyPair"]).unwrap();
    let request = one(&["crypto.certificateRequest", &pair[1], "a.test", "*.a.test"]);
    let (label, bytes) = pem(&request).unwrap();
    assert_eq!(label, "CERTIFICATE REQUEST");
    let mut outer = Der(&bytes);
    let mut whole = Der(outer.take(SEQUENCE).unwrap());
    let signed = der(SEQUENCE, &[whole.take(SEQUENCE).unwrap()]);
    whole.take(SEQUENCE).unwrap();
    let signature = whole.take(BITS).unwrap().strip_prefix(&[0]).unwrap();
    whole.end().unwrap();
    let Public::Ec(point) = public_key(&pair[0]).unwrap() else {
        panic!("not an EC key")
    };
    UnparsedPublicKey::new(&ECDSA_P256_SHA256_ASN1, point)
        .verify(&signed, signature)
        .unwrap();
    for name in ["a.test", "*.a.test"] {
        assert!(
            bytes
                .windows(name.len())
                .any(|part| part == name.as_bytes())
        );
    }
    // A name past the common name's room, and the most names.
    let long = format!("{}test", "a.".repeat(100));
    assert!(ask(&["crypto.certificateRequest", &pair[1], &long]).is_ok());
    let many = vec!["a.test"; MAX_NAMES];
    let fields: Vec<&str> = ["crypto.certificateRequest", &pair[1]]
        .into_iter()
        .chain(many)
        .collect();
    assert!(ask(&fields).is_ok());
    let over: Vec<&str> = fields.iter().copied().chain(["a.test"]).collect();
    assert_eq!(ask(&over), Err("input"));
}

#[test]
fn bad_keys_names_and_members_are_refused_without_their_text() {
    let pair = ask(&["crypto.es256KeyPair"]).unwrap();
    let (public, private) = (pair[0].as_str(), pair[1].as_str());
    let long = "a".repeat(MAX_PEM + 1);
    let cut = private.replace("-----END PRIVATE KEY-----", "");
    let body: String = private
        .lines()
        .filter(|line| !line.starts_with('-'))
        .collect();
    let other_label = private.replace("PRIVATE KEY", "SECRET KEY");
    for key in ["", "text", &long, &cut, &body, &other_label, public] {
        assert_eq!(ask(&["crypto.sign", key, "m"]), Err("input"));
    }
    for key in ["", "text", &long, private] {
        assert_eq!(ask(&["crypto.jwk", key]), Err("input"));
    }
    for name in [
        "", "a b", "a..test", "-a.test", "a.test/x", "*.*.test", "a.test\n",
    ] {
        assert_eq!(
            ask(&["crypto.certificateRequest", private, name]),
            Err("input"),
            "{name}"
        );
    }
    assert_eq!(ask(&["crypto.certificateRequest", private]), Err("input"));
    for members in [
        ["EC", "P-384", "AA", "AA", "", ""],
        ["EC", "P-256", "AA", "AA", "", ""],
        ["RSA", "", "", "", "AQAB", "AQAB"],
        ["oct", "", "", "", "", ""],
    ] {
        let fields: Vec<&str> = ["crypto.publicKeyFromJwk"]
            .into_iter()
            .chain(members)
            .collect();
        assert_eq!(ask(&fields), Err("input"), "{}", members[0]);
    }
}

#[test]
fn a_short_rsa_key_is_refused() {
    let members = |n: &[u8]| {
        let n = URL_SAFE_NO_PAD.encode(n);
        ask(&["crypto.publicKeyFromJwk", "RSA", "", "", "", &n, "AQAB"])
    };
    let mut n = vec![0xff; 256];
    assert!(members(&n).is_ok());
    n[0] = 0x7f;
    assert_eq!(members(&n), Err("input"), "2047 bits");
    assert_eq!(members(&[0xff; 128]), Err("input"), "1024 bits");
    assert_eq!(members(&[0xff; 1025]), Err("input"));
    // Leading zeros do not make a key longer.
    assert_eq!(
        members(&[[0; 1].as_slice(), &[0xff; 128]].concat()),
        Err("input")
    );
}

// Every cut and every changed byte of a key ends in an answer, not in a panic.
#[test]
fn damaged_der_never_panics() {
    let pair = ask(&["crypto.es256KeyPair"]).unwrap();
    for text in &pair {
        let (label, bytes) = pem(text).unwrap();
        for at in 0..bytes.len() {
            let mut changed = bytes.clone();
            changed[at] ^= 0xff;
            for damaged in [&changed[..], &bytes[..at]] {
                let damaged = armour(&label, damaged);
                let _ = ask(&["crypto.jwk", &damaged]);
                let _ = ask(&["crypto.sign", &damaged, "m"]);
            }
        }
    }
}

#[test]
fn a_point_off_the_curve_is_refused() {
    let public = ask(&["crypto.es256KeyPair"]).unwrap().remove(0);
    let jwk = one(&["crypto.jwk", &public]);
    let member = |name: &str| {
        let (_, rest) = jwk.split_once(&format!(r#""{name}":""#)).unwrap();
        URL_SAFE_NO_PAD
            .decode(rest.split('"').next().unwrap())
            .unwrap()
    };
    let (x, y) = (member("x"), member("y"));
    let mut moved = y.clone();
    moved[31] ^= 1;
    let from = |x: &[u8], y: &[u8]| {
        let (x, y) = (URL_SAFE_NO_PAD.encode(x), URL_SAFE_NO_PAD.encode(y));
        ask(&["crypto.publicKeyFromJwk", "EC", "P-256", &x, &y, "", ""])
    };
    assert!(from(&x, &y).is_ok());
    assert_eq!(from(&x, &moved), Err("input"));
    assert_eq!(from(&[0; 32], &[0; 32]), Err("input"));
    assert_eq!(from(&[0xff; 32], &y), Err("input"));
    // The same point inside a PEM, which ends with the y coordinate.
    let body: String = public
        .lines()
        .filter(|line| !line.starts_with('-'))
        .collect();
    let mut der = STANDARD.decode(body).unwrap();
    *der.last_mut().unwrap() ^= 1;
    let changed = format!(
        "-----BEGIN PUBLIC KEY-----\n{}\n-----END PUBLIC KEY-----\n",
        STANDARD.encode(der)
    );
    assert_eq!(ask(&["crypto.jwk", &changed]), Err("input"));
    assert_eq!(ask(&["crypto.verify", &changed, "m", "AAAA"]), Err("input"));
}

#[test]
fn an_even_or_tiny_rsa_exponent_is_refused() {
    let n = URL_SAFE_NO_PAD.encode([0xff; 256]);
    let with = |e: &[u8]| {
        let e = URL_SAFE_NO_PAD.encode(e);
        ask(&["crypto.publicKeyFromJwk", "RSA", "", "", "", &n, &e])
    };
    for e in [&[3][..], &[1, 0, 1]] {
        assert!(with(e).is_ok(), "{e:?}");
    }
    for e in [&[][..], &[0], &[1], &[0, 1], &[2], &[4], &[1, 0, 0]] {
        assert_eq!(with(e), Err("input"), "{e:?}");
    }
}
