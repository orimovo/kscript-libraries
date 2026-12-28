//! The signing keys of the provider: ES256, from PEM files of the settings.
//! The private text stays here and is never logged or returned.
//!
//! A minimal version with the interface of the provider core.
use crate::identity;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde_json::{Value, json};

pub(crate) struct Keys {
    current: String,
    /// The published keys: the current one first.
    set: Vec<Value>,
}

fn crypto(op: &str, args: &[&str]) -> Result<String, &'static str> {
    let mut fields = vec![op.to_owned()];
    fields.extend(args.iter().map(|a| (*a).to_owned()));
    let mut reply = identity::crypto(&fields).map_err(|_| "configuration")?;
    reply.pop().ok_or("configuration")
}

fn read(path: &str) -> Result<String, &'static str> {
    let meta = std::fs::symlink_metadata(path).map_err(|_| "configuration")?;
    if !meta.is_file() || meta.len() > 16 * 1024 {
        return Err("configuration");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 {
            return Err("permissions");
        }
    }
    std::fs::read_to_string(path).map_err(|_| "configuration")
}

/// The public key of a private one, and the key as published.
fn published(private: &str) -> Result<Value, &'static str> {
    let public = crypto("crypto.publicKey", &[private])?;
    let kid = crypto("crypto.thumbprint", &[&public])?;
    let mut jwk: Value = serde_json::from_str(&crypto("crypto.jwk", &[&public])?)
        .map_err(|_| "configuration")?;
    if jwk["kty"] != "EC" {
        return Err("configuration");
    }
    jwk["kid"] = json!(kid);
    jwk["use"] = json!("sig");
    jwk["alg"] = json!("ES256");
    Ok(jwk)
}

impl Keys {
    pub(crate) fn open(current: &str, previous: Option<&str>) -> Result<Self, &'static str> {
        let current = read(current)?;
        let mut set = vec![published(&current)?];
        if let Some(path) = previous {
            set.push(published(&read(path)?)?);
        }
        Ok(Self { current, set })
    }

    /// A compact ES256 token of this type.
    pub(crate) fn sign(&self, typ: &str, claims: &Value) -> Result<String, &'static str> {
        let head = json!({"alg":"ES256","typ":typ,"kid":self.set[0]["kid"]});
        let message = format!(
            "{}.{}",
            URL_SAFE_NO_PAD.encode(head.to_string()),
            URL_SAFE_NO_PAD.encode(claims.to_string())
        );
        let signature = crypto("crypto.sign", &[&self.current, &message])?;
        Ok(format!("{message}.{signature}"))
    }

    pub(crate) fn jwks(&self) -> Value {
        json!({"keys": self.set})
    }
}
