//! Digests and keyed digests beyond SHA-256. Errors carry a fixed code, never input.
use super::{MAX_MAC_KEY, MAX_MAC_MESSAGE, Reply, b64};
use base64::Engine;
use md5::{Digest, Md5};
use ring::{digest, hmac};

pub(super) fn crypto(fields: &[String]) -> Reply {
    let value = match fields {
        [op, text] if op == "crypto.sha512" => of(&digest::SHA512, text)?,
        [op, text] if op == "crypto.legacySha1" => of(&digest::SHA1_FOR_LEGACY_USE_ONLY, text)?,
        [op, text] if op == "crypto.legacyMd5" => {
            bounded(text)?;
            hex(&Md5::digest(text.as_bytes()))
        }
        [op, hash, encoding, key, message] if op == "crypto.hmac" => {
            encode(encoding, mac(hash, key, message)?.as_ref())?
        }
        [op, hash, encoding, key, message, given] if op == "crypto.verifyHmac" => {
            let algorithm = algorithm(hash)?;
            let key = key_of(algorithm, key, message)?;
            let tag = match encoding.as_str() {
                "hex" => unhex(given),
                "base64" => b64().decode(given).ok(),
                _ => return Err("input"),
            };
            // Constant time, and a tag of another length is refused.
            u8::from(tag.is_some_and(|tag| hmac::verify(&key, message.as_bytes(), &tag).is_ok()))
                .to_string()
        }
        _ => return super::seal::crypto(fields),
    };
    Ok(vec![value])
}

fn bounded(text: &str) -> Result<(), &'static str> {
    if text.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    Ok(())
}

fn of(algorithm: &'static digest::Algorithm, text: &str) -> Result<String, &'static str> {
    bounded(text)?;
    Ok(hex(digest::digest(algorithm, text.as_bytes()).as_ref()))
}

fn algorithm(name: &str) -> Result<hmac::Algorithm, &'static str> {
    match name {
        "sha1" => Ok(hmac::HMAC_SHA1_FOR_LEGACY_USE_ONLY),
        "sha256" => Ok(hmac::HMAC_SHA256),
        "sha512" => Ok(hmac::HMAC_SHA512),
        _ => Err("input"),
    }
}

fn key_of(algorithm: hmac::Algorithm, key: &str, message: &str) -> Result<hmac::Key, &'static str> {
    if key.is_empty() || key.len() > MAX_MAC_KEY || message.len() > MAX_MAC_MESSAGE {
        return Err("input");
    }
    Ok(hmac::Key::new(algorithm, key.as_bytes()))
}

fn mac(hash: &str, key: &str, message: &str) -> Result<hmac::Tag, &'static str> {
    let key = key_of(algorithm(hash)?, key, message)?;
    Ok(hmac::sign(&key, message.as_bytes()))
}

fn encode(encoding: &str, bytes: &[u8]) -> Result<String, &'static str> {
    match encoding {
        "hex" => Ok(hex(bytes)),
        "base64" => Ok(b64().encode(bytes)),
        _ => Err("input"),
    }
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut output = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        write!(output, "{byte:02x}").expect("writing to a String cannot fail");
    }
    output
}

// Lowercase hex only, as `hmacSha256` writes it.
fn unhex(text: &str) -> Option<Vec<u8>> {
    if !text.len().is_multiple_of(2) || text.len() > 128 {
        return None;
    }
    text.as_bytes()
        .chunks(2)
        .map(|pair| {
            let digit = |byte: u8| match byte {
                b'0'..=b'9' => Some(byte - b'0'),
                b'a'..=b'f' => Some(byte - b'a' + 10),
                _ => None,
            };
            Some(digit(pair[0])? * 16 + digit(pair[1])?)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ask(fields: &[&str]) -> Reply {
        crypto(&fields.iter().map(ToString::to_string).collect::<Vec<_>>())
    }

    fn one(fields: &[&str]) -> String {
        ask(fields).unwrap().remove(0)
    }

    #[test]
    fn digests_of_abc_match_the_published_ones() {
        assert_eq!(
            one(&["crypto.legacyMd5", "abc"]),
            "900150983cd24fb0d6963f7d28e17f72"
        );
        assert_eq!(
            one(&["crypto.legacySha1", "abc"]),
            "a9993e364706816aba3e25717850c26c9cd0d89d"
        );
        assert_eq!(
            one(&["crypto.sha512", "abc"]),
            "ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a\
             2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f"
        );
    }

    // RFC 2202 case 2 and RFC 4231 case 2.
    #[test]
    fn keyed_digests_match_the_rfc_vectors() {
        let (key, message) = ("Jefe", "what do ya want for nothing?");
        let sha1 = one(&["crypto.hmac", "sha1", "hex", key, message]);
        assert_eq!(sha1, "effcdf6ae5eb2fa2d27416d5f184df9c259a7c79");
        let sha512 = one(&["crypto.hmac", "sha512", "hex", key, message]);
        assert_eq!(
            sha512,
            "164b7a7bfcf819e2e395fbe73b56e0a387bd64222e831fd610270cd7ea250554\
             9758bf75c05a994a6d034f65f8f0e6fdcaeab1a34d4a6b4b636e070a38bce737"
        );
        let base64 = one(&["crypto.hmac", "sha256", "base64", key, message]);
        assert_eq!(base64, "W9zBRr9gdU5qBCQmCJV1x1oAPwidJzmDnexYuWTsOEM=");
        for (hash, encoding, tag) in [
            ("sha1", "hex", &sha1),
            ("sha512", "hex", &sha512),
            ("sha256", "base64", &base64),
        ] {
            let verify = |tag: &str, message: &str| {
                one(&["crypto.verifyHmac", hash, encoding, key, message, tag])
            };
            assert_eq!(verify(tag, message), "1");
            assert_eq!(verify(tag, "what do ya want for nothing"), "0");
            assert_eq!(verify(&tag[..tag.len() - 2], message), "0");
            assert_eq!(verify("", message), "0");
        }
    }

    #[test]
    fn inputs_over_the_limits_and_unknown_names_are_refused() {
        let long = "a".repeat(MAX_MAC_MESSAGE + 1);
        let key = "k".repeat(MAX_MAC_KEY + 1);
        for fields in [
            vec!["crypto.legacyMd5", &long],
            vec!["crypto.legacySha1", &long],
            vec!["crypto.sha512", &long],
            vec!["crypto.hmac", "md5", "hex", "k", "m"],
            vec!["crypto.hmac", "sha1", "octal", "k", "m"],
            vec!["crypto.hmac", "sha1", "hex", "", "m"],
            vec!["crypto.hmac", "sha1", "hex", &key, "m"],
            vec!["crypto.verifyHmac", "sha1", "hex", "k", &long, "00"],
        ] {
            assert_eq!(ask(&fields), Err("input"), "{}", fields[0]);
        }
        assert!(ask(&["crypto.sha512", &long[1..]]).is_ok());
    }
}
