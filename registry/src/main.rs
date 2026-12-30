//! Offline signing and verification of KScript library releases.
mod assets;
mod package;
mod state;

use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, env, fs::File, io::Write, path::Path, process::ExitCode};
use zeroize::Zeroizing;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const REGISTRY: &str = "orimovo/kscript-libraries";
const INDEX: &str = "kscript-registry-v1.json";
const SIGNATURE: &str = "kscript-registry-v1.sig";
const USAGE: &str = "Usage:
  kscript-registry public-key
  kscript-registry sign DIR CHANNEL TAG PUBLIC_KEY
  kscript-registry verify DIR CHANNEL TAG PUBLIC_KEY STATE_DIR [catalogue|ASSET]
  kscript-registry package CATALOGUE NAME VERSION PUBLIC_KEY OUTPUT
  kscript-registry verify-package FILE NAME VERSION PUBLIC_KEY
CHANNEL is stable or prerelease. TAG is catalog/NUMBER.ATTEMPT.
Sign, package and public-key read KSCRIPT_REGISTRY_SIGNING_KEY (32-byte hex seed).
Verify needs an independently pinned 32-byte hex public key. Omit ASSET to check all files.";

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct Registry {
    schema_version: u8,
    registry: String,
    channel: String,
    tag: String,
    sha256: BTreeMap<String, String>,
}

fn signing_key() -> Result<SigningKey> {
    let secret = Zeroizing::new(
        env::var("KSCRIPT_REGISTRY_SIGNING_KEY")
            .map_err(|_| "KSCRIPT_REGISTRY_SIGNING_KEY is required")?,
    );
    let mut seed = Zeroizing::new([0; 32]);
    hex::decode_to_slice(secret.as_bytes(), &mut *seed)
        .map_err(|_| "expected a 32-byte hex signing seed")?;
    Ok(SigningKey::from_bytes(&seed))
}

fn public_key(key: &str) -> Result<VerifyingKey> {
    let mut bytes = [0; 32];
    hex::decode_to_slice(key, &mut bytes).map_err(|_| "expected a 32-byte hex public key")?;
    let pin = VerifyingKey::from_bytes(&bytes)?;
    if pin.is_weak() {
        return Err("invalid public key".into());
    }
    Ok(pin)
}

/// The signing key, when it is the one of the pinned public key.
fn pinned_key(pin: VerifyingKey) -> Result<SigningKey> {
    let key = signing_key()?;
    if key.verifying_key() != pin {
        return Err("signing key does not match pinned public key".into());
    }
    Ok(key)
}

fn sign(dir: &Path, channel: &str, tag: &str, pin: VerifyingKey) -> Result<()> {
    let key = pinned_key(pin)?;
    for name in [INDEX, SIGNATURE] {
        if dir.join(name).symlink_metadata().is_ok() {
            return Err(format!("refusing to replace {name}").into());
        }
    }
    assets::nothing_else(dir)?;
    let index = Registry {
        schema_version: 1,
        registry: REGISTRY.into(),
        channel: channel.into(),
        tag: tag.into(),
        sha256: assets::collect(dir)?,
    };
    let bytes = serde_json::to_vec(&index)?;
    let signature = key.sign(&bytes);
    File::create_new(dir.join(INDEX))?.write_all(&bytes)?;
    File::create_new(dir.join(SIGNATURE))?.write_all(&signature.to_bytes())?;
    println!("Signed {channel} {tag} ({} files)", index.sha256.len());
    // So that a mistyped name is seen in the log of the run.
    for name in index.sha256.keys().filter(|name| assets::later(name)) {
        println!("Listed a file of a later name: {name}");
    }
    Ok(())
}

fn verify(
    dir: &Path,
    channel: &str,
    tag: &str,
    pin: VerifyingKey,
    state_dir: &Path,
    selection: Option<&str>,
) -> Result<()> {
    let bytes = assets::read(&dir.join(INDEX), 16384)?;
    let signature = Signature::from_slice(&assets::read(&dir.join(SIGNATURE), 64)?)?;
    pin.verify_strict(&bytes, &signature)
        .map_err(|_| "invalid registry signature")?;
    let index: Registry = serde_json::from_slice(&bytes)?;
    // Require a single encoding, including unique file names and no extra fields.
    if index.schema_version != 1
        || index.registry != REGISTRY
        || serde_json::to_vec(&index)? != bytes
    {
        return Err("invalid registry document".into());
    }
    if index.channel != channel || index.tag != tag {
        return Err("signed channel or tag does not match the requested release".into());
    }
    let checked = assets::verify(dir, &index.sha256, selection)?;
    state::record(
        state_dir,
        dir,
        channel,
        tag,
        hex::encode(Sha256::digest(&bytes)),
    )?;
    println!("Verified {channel} {tag} ({})", checked.join(", "));
    Ok(())
}

fn run() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    match args.as_slice() {
        [cmd] if cmd == "public-key" => {
            println!("{}", hex::encode(signing_key()?.verifying_key().as_bytes()));
        }
        [cmd] if cmd == "--help" => println!("{USAGE}"),
        [cmd, catalogue, name, version, key, output] if cmd == "package" => {
            let key = pinned_key(public_key(key)?)?;
            let sealed = package::sign(catalogue.as_ref(), name, version, &key, output.as_ref())?;
            println!("{}", sealed.line());
        }
        [cmd, file, name, version, key] if cmd == "verify-package" => {
            let sealed = package::verify(file.as_ref(), name, version, &public_key(key)?)?;
            println!("{}", sealed.line());
        }
        [cmd, dir, channel, tag, key, rest @ ..] => {
            if !matches!(channel.as_str(), "stable" | "prerelease") {
                return Err("invalid channel".into());
            }
            state::version(tag)?;
            let pin = public_key(key)?;
            match (cmd.as_str(), rest) {
                ("sign", []) => sign(dir.as_ref(), channel, tag, pin)?,
                ("verify", [state, selection @ ..]) if selection.len() <= 1 => verify(
                    dir.as_ref(),
                    channel,
                    tag,
                    pin,
                    state.as_ref(),
                    selection.first().map(String::as_str),
                )?,
                _ => return Err(USAGE.into()),
            }
        }
        _ => return Err(USAGE.into()),
    }
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("kscript-registry: {error}");
            ExitCode::FAILURE
        }
    }
}
