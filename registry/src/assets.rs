use super::Result;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, Read},
    path::Path,
};

const CATALOGUE: &str = "kscript-libraries-v1.json";
const EDITOR: &str = "kscript-ide.vsix";
/// The rights of the first-party packages. Releases before it have none.
const RIGHTS: &str = "kscript-rights-v1.json";
/// The most that a catalogue can be. KScript reads the same.
pub const CATALOGUE_LIMIT: u64 = 16 << 20;
/// Files that a release may have, each with the most that it can be. The
/// signer is moved by hand, so it takes them before anything writes them.
const OPTIONAL: [(&str, u64); 5] = [
    (RIGHTS, 256 << 10),
    ("kscript-rights-v2.json", 1 << 20),
    ("kscript-packages-v1.json", 16 << 20),
    ("kscript-withdrawn-v1.json", 1 << 20),
    ("kscript-bundle-v1.zip", 32 << 20),
];
const NATIVE: [&str; 2] = ["kscript-services-", "kscript-registry-"];
const PLATFORMS: [&str; 6] = [
    "linux-x64",
    "linux-arm64",
    "macos-x64",
    "macos-arm64",
    "windows-x64.exe",
    "windows-arm64.exe",
];

fn open(path: &Path, limit: u64) -> Result<(io::Take<fs::File>, u64)> {
    let metadata =
        fs::symlink_metadata(path).map_err(|err| format!("{}: {err}", path.display()))?;
    if !metadata.is_file() || !(1..=limit).contains(&metadata.len()) {
        return Err(format!("invalid file or size: {}", path.display()).into());
    }
    Ok((fs::File::open(path)?.take(limit + 1), metadata.len()))
}

pub fn read(path: &Path, limit: u64) -> Result<Vec<u8>> {
    let (mut file, len) = open(path, limit)?;
    let mut bytes = Vec::with_capacity(len as usize);
    file.read_to_end(&mut bytes)?;
    if bytes.len() as u64 != len {
        return Err(format!("file changed: {}", path.display()).into());
    }
    Ok(bytes)
}

fn sha256(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}

fn core(dir: &Path) -> Result<BTreeMap<String, String>> {
    let editor = sha256(&read(&dir.join(EDITOR), 131072)?);
    let bytes = read(&dir.join(CATALOGUE), CATALOGUE_LIMIT)?;
    let catalogue: serde_json::Value = serde_json::from_slice(&bytes)?;
    if catalogue["schemaVersion"] != 1
        || catalogue["files"]
            .as_object()
            .is_none_or(|files| files.is_empty())
        || catalogue["ideSha256"] != editor
    {
        return Err("invalid catalogue or mismatched VSIX".into());
    }
    Ok(BTreeMap::from([
        (CATALOGUE.into(), sha256(&bytes)),
        (EDITOR.into(), editor),
    ]))
}

fn platform_asset(name: &str) -> bool {
    NATIVE.iter().any(|prefix| {
        name.strip_prefix(prefix)
            .is_some_and(|suffix| PLATFORMS.contains(&suffix))
    })
}

fn native_digest(dir: &Path, name: &str) -> Result<String> {
    if !platform_asset(name) {
        return Err(format!("unsupported platform asset: {name}").into());
    }
    let (mut file, len) = open(&dir.join(name), 64 * 1024 * 1024)?;
    let mut hash = Sha256::new();
    if io::copy(&mut file, &mut hash)? != len {
        return Err(format!("file changed: {name}").into());
    }
    Ok(hex::encode(hash.finalize()))
}

fn validate(files: &BTreeMap<String, String>) -> Result<()> {
    for (name, hash) in files {
        if (!matches!(name.as_str(), CATALOGUE | EDITOR)
            && !optional(name)
            && !platform_asset(name))
            || hash.len() != 64
            || !hash.bytes().all(|b| b.is_ascii_hexdigit())
        {
            return Err("invalid registry asset".into());
        }
    }
    for prefix in NATIVE {
        let count = files
            .keys()
            .filter(|name| name.starts_with(prefix) && !later(name))
            .count();
        if count != 0 && count != PLATFORMS.len() {
            return Err(format!("incomplete {prefix} platform set").into());
        }
    }
    Ok(())
}

/// The most that a list of a later name can be.
const LATER_LIMIT: u64 = 32 << 20;

/// A list that a later publisher adds: `kscript-WORD-vNUMBER.json` or `.zip`.
/// The signer is moved by hand, so it takes such a name before anything has it.
pub fn later(name: &str) -> bool {
    let small = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    let Some((word, number)) = name
        .strip_prefix("kscript-")
        .and_then(|rest| {
            rest.strip_suffix(".json")
                .or_else(|| rest.strip_suffix(".zip"))
        })
        .and_then(|rest| rest.rsplit_once("-v"))
    else {
        return false;
    };
    // The index is what names the others.
    name != super::INDEX
        && !matches!(name, CATALOGUE)
        && !OPTIONAL.iter().any(|(known, _)| *known == name)
        && word
            .split('-')
            .all(|part| !part.is_empty() && part.bytes().all(small))
        && !number.is_empty()
        && !number.starts_with('0')
        && number.bytes().all(|b| b.is_ascii_digit())
}

fn optional(name: &str) -> bool {
    OPTIONAL.iter().any(|(known, _)| *known == name) || later(name)
}

/// What stands in a release folder and is published without being signed.
fn unsigned(name: &str) -> bool {
    name == "SHA256SUMS"
        || name.starts_with("library-") && name.ends_with(".zip")
        || name
            .strip_prefix("kscript-desktop-")
            .is_some_and(|suffix| PLATFORMS.contains(&suffix))
}

/// A file that the signer does not know would go out unsigned, so there is none.
pub fn nothing_else(dir: &Path) -> Result<()> {
    for entry in fs::read_dir(dir)? {
        let name = entry?
            .file_name()
            .into_string()
            .map_err(|_| "invalid file name")?;
        if !matches!(name.as_str(), CATALOGUE | EDITOR)
            && !optional(&name)
            && !unsigned(&name)
            // The index and its signature are refused where they are written.
            && !NATIVE.iter().any(|prefix| name.starts_with(prefix))
        {
            return Err(format!("unknown file in the release: {name}").into());
        }
    }
    Ok(())
}

pub fn collect(dir: &Path) -> Result<BTreeMap<String, String>> {
    let mut files = core(dir)?;
    for (name, limit) in OPTIONAL {
        if fs::symlink_metadata(dir.join(name)).is_ok() {
            files.insert(name.into(), sha256(&read(&dir.join(name), limit)?));
        }
    }
    for entry in fs::read_dir(dir)? {
        let name = entry?
            .file_name()
            .into_string()
            .map_err(|_| "invalid file name")?;
        if later(&name) {
            let digest = sha256(&read(&dir.join(&name), LATER_LIMIT)?);
            files.insert(name, digest);
        } else if NATIVE.iter().any(|prefix| name.starts_with(prefix))
            && name != super::INDEX
            && name != super::SIGNATURE
        {
            files.insert(name.clone(), native_digest(dir, &name)?);
        }
    }
    validate(&files)?;
    Ok(files)
}

pub fn verify(
    dir: &Path,
    expected: &BTreeMap<String, String>,
    selection: Option<&str>,
) -> Result<Vec<String>> {
    validate(expected)?;
    let checked = match selection {
        None => collect(dir)?,
        Some("catalogue") => core(dir)?,
        Some(name) => {
            let mut files = core(dir)?;
            files.insert(name.into(), native_digest(dir, name)?);
            files
        }
    };
    for (name, hash) in &checked {
        if expected.get(name) != Some(hash) {
            return Err(format!("missing or mismatched signed digest for {name}").into());
        }
    }
    if selection.is_none() && checked.len() != expected.len() {
        return Err("missing signed files".into());
    }
    Ok(checked.into_keys().collect())
}
