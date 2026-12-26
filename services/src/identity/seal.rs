//! AES-256-GCM with a key that the script holds. The service keeps no key.
//! A sealed value is `v1.` and base64url of the nonce, the ciphertext and the tag.
use super::{MAX_MAC_MESSAGE, Reply};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use ring::aead::{AES_256_GCM, Aad, LessSafeKey, NONCE_LEN, Nonce, UnboundKey};

const VERSION: &str = "v1.";
const MAX_CONTEXT: usize = 1024;
/// The newest key and the ones that it took the place of.
const MAX_KEYS: usize = 8;
const TAG_LEN: usize = 16;
/// The base64url of the longest sealed value.
const MAX_SEALED: usize = (NONCE_LEN + MAX_MAC_MESSAGE + TAG_LEN) * 4 / 3 + 4;

pub(super) fn crypto(fields: &[String]) -> Reply {
    match fields {
        [op] if op == "crypto.encryptionKey" => {
            let mut bytes = [0u8; 32];
            getrandom::fill(&mut bytes).map_err(|_| "random")?;
            let key = URL_SAFE_NO_PAD.encode(bytes);
            bytes.fill(0);
            Ok(vec![key])
        }
        [op, key, context, text] if op == "crypto.encrypt" => {
            Ok(vec![encrypt(key, context, text)?])
        }
        // A changed value, another key or another context is one answer: no.
        [op, context, sealed, keys @ ..] if op == "crypto.decrypt" => {
            Ok(match decrypt(keys, context, sealed)? {
                Some(text) => vec!["1".into(), text],
                None => vec!["0".into(), String::new()],
            })
        }
        _ => super::keys::crypto(fields),
    }
}

fn key_of(text: &str) -> Result<LessSafeKey, &'static str> {
    let mut bytes = URL_SAFE_NO_PAD.decode(text).map_err(|_| "input")?;
    // It refuses every length but 32 bytes.
    let key = UnboundKey::new(&AES_256_GCM, &bytes);
    bytes.fill(0);
    Ok(LessSafeKey::new(key.map_err(|_| "input")?))
}

fn encrypt(key: &str, context: &str, text: &str) -> Result<String, &'static str> {
    if text.len() > MAX_MAC_MESSAGE || context.len() > MAX_CONTEXT {
        return Err("input");
    }
    let key = key_of(key)?;
    let mut nonce = [0u8; NONCE_LEN];
    getrandom::fill(&mut nonce).map_err(|_| "random")?;
    let mut sealed = text.as_bytes().to_vec();
    key.seal_in_place_append_tag(
        Nonce::assume_unique_for_key(nonce),
        Aad::from(context.as_bytes()),
        &mut sealed,
    )
    .map_err(|_| "crypto")?;
    let mut whole = nonce.to_vec();
    whole.append(&mut sealed);
    Ok(format!("{VERSION}{}", URL_SAFE_NO_PAD.encode(whole)))
}

fn decrypt(keys: &[String], context: &str, sealed: &str) -> Result<Option<String>, &'static str> {
    if context.len() > MAX_CONTEXT || keys.is_empty() || keys.len() > MAX_KEYS {
        return Err("input");
    }
    // Every key has to be one, also when an earlier one opens the value.
    let keys = keys
        .iter()
        .map(|key| key_of(key))
        .collect::<Result<Vec<_>, _>>()?;
    let Some(body) = sealed
        .strip_prefix(VERSION)
        .filter(|body| body.len() <= MAX_SEALED)
        .and_then(|body| URL_SAFE_NO_PAD.decode(body).ok())
    else {
        return Ok(None);
    };
    let Some((nonce, rest)) = body.split_first_chunk::<NONCE_LEN>() else {
        return Ok(None);
    };
    for key in &keys {
        // Opening writes over the bytes, so each key has its own copy.
        let mut copy = rest.to_vec();
        if let Ok(text) = key.open_in_place(
            Nonce::assume_unique_for_key(*nonce),
            Aad::from(context.as_bytes()),
            &mut copy,
        ) {
            return Ok(String::from_utf8(text.to_vec()).ok());
        }
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ask(fields: &[&str]) -> Reply {
        crypto(&fields.iter().map(ToString::to_string).collect::<Vec<_>>())
    }

    fn key() -> String {
        ask(&["crypto.encryptionKey"]).unwrap().remove(0)
    }

    fn open(key: &str, context: &str, sealed: &str) -> Vec<String> {
        ask(&["crypto.decrypt", context, sealed, key]).unwrap()
    }

    #[test]
    fn a_sealed_value_opens_with_the_same_key_and_context_only() {
        let key = key();
        assert_eq!(key.len(), 43);
        for text in ["", "a token, £5 and 漢字", &"x".repeat(MAX_MAC_MESSAGE)] {
            let sealed = ask(&["crypto.encrypt", &key, "user:7", text])
                .unwrap()
                .remove(0);
            assert!(sealed.starts_with("v1.") && sealed.len() <= MAX_SEALED + VERSION.len());
            assert_eq!(open(&key, "user:7", &sealed), ["1", text]);
            assert_eq!(open(&key, "user:8", &sealed), ["0", ""]);
            assert_eq!(open(&self::key(), "user:7", &sealed), ["0", ""]);
        }
        let again = |()| {
            ask(&["crypto.encrypt", &key, "", "same"])
                .unwrap()
                .remove(0)
        };
        assert_ne!(again(()), again(()), "each seal takes a fresh nonce");
    }

    #[test]
    fn a_value_opens_after_the_key_was_changed() {
        let (old, new) = (key(), key());
        let sealed = ask(&["crypto.encrypt", &old, "", "kept"])
            .unwrap()
            .remove(0);
        let open = |keys: &[&str]| {
            let fields = [&["crypto.decrypt", "", sealed.as_str()], keys].concat();
            ask(&fields)
        };
        assert_eq!(open(&[&new, &old]).unwrap(), ["1", "kept"]);
        assert_eq!(open(&[&new]).unwrap(), ["0", ""]);
        let mut most = vec![new.as_str(); MAX_KEYS - 1];
        most.push(&old);
        assert_eq!(open(&most).unwrap(), ["1", "kept"]);
        most.push(&new);
        assert_eq!(open(&most), Err("input"));
    }

    #[test]
    fn a_changed_or_cut_value_does_not_open() {
        let key = key();
        let sealed = ask(&["crypto.encrypt", &key, "", "secret"])
            .unwrap()
            .remove(0);
        for at in 3..sealed.len() {
            let other = if &sealed[at..=at] == "A" { "B" } else { "A" };
            let changed = format!("{}{other}{}", &sealed[..at], &sealed[at + 1..]);
            assert_eq!(open(&key, "", &changed)[0], "0", "{at}");
            assert_eq!(open(&key, "", &sealed[..at])[0], "0", "{at}");
        }
        for wrong in ["", "v1.", "v2.AAAA", "v1.!!", "secret"] {
            assert_eq!(open(&key, "", wrong), ["0", ""], "{wrong}");
        }
    }

    #[test]
    fn a_bad_key_and_too_much_are_refused() {
        let key = key();
        let long = "x".repeat(MAX_MAC_MESSAGE + 1);
        let context = "c".repeat(MAX_CONTEXT + 1);
        for fields in [
            vec!["crypto.encrypt", "short", "", "text"],
            vec![
                "crypto.encrypt",
                "a password of any length is not a key!!",
                "",
                "text",
            ],
            vec!["crypto.encrypt", &key, "", &long],
            vec!["crypto.encrypt", &key, &context, "text"],
            vec!["crypto.decrypt", "", "v1.AAAA", "short"],
            vec!["crypto.decrypt", "", "v1.AAAA", &key, "short"],
            vec!["crypto.decrypt", "", "v1.AAAA"],
            vec!["crypto.decrypt", &context, "v1.AAAA", &key],
        ] {
            assert_eq!(ask(&fields), Err("input"));
        }
    }
}
