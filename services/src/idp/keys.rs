//! The signing keys of the sign-in provider: the current one, and the one before
//! it while tokens that it signed still live. Both are P-256 private keys as PEM
//! in files that only the operator can read. No error holds any of a file.
use crate::{identity, private};
use serde_json::{Value, json};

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

#[cfg(all(test, unix))]
#[path = "keys_tests.rs"]
mod tests;
