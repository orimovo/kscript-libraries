//! The signing keys of the sign-in provider: the one that signs, and a second one
//! that is only published. The second is the key before this one while its tokens
//! still live, or the next one: with several servers, publish a new key on all of
//! them before any signs with it. Both are P-256 private keys as PEM in files
//! that only the operator can read, not links. Windows does not refuse a file
//! that others can read, but the start log says so. No error holds any of a file.
use crate::{identity, private};
use serde_json::{Value, json};
use std::io::Write;

const MAX_FILE: u64 = 16 * 1024;
const MAX_CLAIMS: usize = 64 * 1024;

pub(crate) struct Keys {
    current: identity::Es256,
    previous: Option<identity::Es256>,
}

fn read(path: &str) -> Result<identity::Es256, &'static str> {
    let mut data = private::file(path, MAX_FILE).ok_or("configuration")?;
    let key = std::str::from_utf8(&data)
        .map_err(|_| "configuration")
        .and_then(|text| identity::es256(text).map_err(|_| "configuration"));
    data.fill(0);
    key
}

fn published(key: &identity::Es256) -> Value {
    let (x, y) = key.point();
    json!({"kty": "EC", "crv": "P-256", "x": x, "y": y,
        "kid": key.id(), "use": "sig", "alg": "ES256"})
}

impl Keys {
    /// Refuses a file that others can read, and a key that is not P-256.
    pub(crate) fn open(current: &str, previous: Option<&str>) -> Result<Self, &'static str> {
        Ok(Self {
            current: read(current)?,
            previous: previous.map(read).transpose()?,
        })
    }

    /// A compact JSON web signature (ES256) of these claims by the current key.
    /// The caller puts `iss` and every other claim in.
    pub(crate) fn sign(&self, typ: &str, claims: &Value) -> Result<String, &'static str> {
        if typ.is_empty() || typ.len() > 64 || !typ.bytes().all(|b| b.is_ascii_graphic()) {
            return Err("input");
        }
        if !claims.is_object() {
            return Err("input");
        }
        let header = json!({"alg": "ES256", "typ": typ, "kid": self.current.id()});
        let claims = claims.to_string();
        if claims.len() > MAX_CLAIMS {
            return Err("input");
        }
        let signed = format!(
            "{}.{}",
            identity::base64url(header.to_string().as_bytes()),
            identity::base64url(claims.as_bytes())
        );
        let signature = self.current.sign(signed.as_bytes())?;
        Ok(format!("{signed}.{signature}"))
    }

    /// The public keys as a JWKS document, the current one first.
    pub(crate) fn jwks(&self) -> Value {
        let mut keys = vec![published(&self.current)];
        if let Some(previous) = &self.previous
            && previous.id() != self.current.id()
        {
            keys.push(published(previous));
        }
        json!({ "keys": keys })
    }
}

/// `kscript-services new-key FILE`: writes a new private key to a new file that
/// only its owner can read, and returns its `kid`. The key itself is not shown.
pub(crate) fn create(path: &str) -> Result<String, &'static str> {
    if !std::path::Path::new(path).is_absolute() {
        return Err("arguments");
    }
    let mut pair = identity::crypto(&["crypto.es256KeyPair".to_owned()])?;
    let mut private = pair.pop().ok_or("crypto")?.into_bytes();
    let kid = std::str::from_utf8(&private)
        .map_err(|_| "crypto")
        .and_then(identity::es256)
        .map(|key| key.id());
    let mut open = std::fs::OpenOptions::new();
    // Never over a file that is there: tokens may still be signed with it.
    open.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut open, 0o600);
    // Nobody may open the file while its rights are still those of its folder.
    #[cfg(windows)]
    std::os::windows::fs::OpenOptionsExt::share_mode(&mut open, 0);
    let mut file = match open.open(path) {
        Ok(file) => file,
        Err(_) => {
            private.fill(0);
            return Err("file");
        }
    };
    #[cfg(windows)]
    if !crate::acl::restrict(path) {
        private.fill(0);
        drop(file);
        let _ = std::fs::remove_file(path);
        return Err("file");
    }
    let written = file.write_all(&private).and_then(|()| file.sync_all());
    private.fill(0);
    written.map_err(|_| "file")?;
    kid
}

#[cfg(all(test, unix))]
#[path = "keys_tests.rs"]
mod tests;
