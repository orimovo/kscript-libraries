//! One library version as one signed file, `package.kspkg`: a first line with
//! the publisher's signature, then the package bytes. The program reads the
//! files from the catalogue of the release, and works out all that it signs.
use super::{Result, assets};
use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::de::{Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde::{Serialize, de};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
    fs::{self, File},
    io::Write,
    path::Path,
};

/// The word of the first line, and the first line of the signed text.
const KIND: &str = "kscript-package-v1";
/// The first line: the word, a space, 128 hex digits and a line feed.
const HEAD: usize = KIND.len() + 1 + 128 + 1;
const MOST_FILE: u64 = 8 << 20;
const MOST_FILES: usize = 256;
const MOST_TEXT: usize = 1 << 20;
const MANIFEST: &str = "kscript.json";
const ENTRY: &str = "src/index.kscript";

/// The package bytes. The fields stand in the order of their names, which is
/// the order that they are written in.
#[derive(Serialize)]
struct Package {
    files: BTreeMap<String, String>,
    format: u8,
    name: String,
    version: String,
}

/// What the publisher's list says of a package.
pub struct Sealed {
    pub name: String,
    pub version: String,
    pub digest: String,
    /// The sizes of the files, added.
    pub size: u64,
    /// The SHA-256 of the package bytes.
    pub file: String,
}

impl Sealed {
    fn signed_text(&self) -> String {
        let Sealed {
            name,
            version,
            digest,
            size,
            file,
        } = self;
        format!("{KIND}\n{name}\n{version}\n{digest}\n{size}\n{file}\n")
    }

    pub fn line(&self) -> String {
        serde_json::json!({"name":self.name,"version":self.version,"digest":self.digest,
            "size":self.size,"file":self.file})
        .to_string()
    }
}

/// JSON in which no object has a name twice, at any depth.
struct Strict(serde_json::Value);

impl<'de> Deserialize<'de> for Strict {
    fn deserialize<D: Deserializer<'de>>(input: D) -> std::result::Result<Self, D::Error> {
        struct Read;
        impl<'de> Visitor<'de> for Read {
            type Value = Strict;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("JSON")
            }
            fn visit_bool<E>(self, v: bool) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_i64<E>(self, v: i64) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_u64<E>(self, v: u64) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_f64<E>(self, v: f64) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_str<E>(self, v: &str) -> std::result::Result<Strict, E> {
                Ok(Strict(v.into()))
            }
            fn visit_unit<E>(self) -> std::result::Result<Strict, E> {
                Ok(Strict(serde_json::Value::Null))
            }
            fn visit_seq<A: SeqAccess<'de>>(
                self,
                mut seq: A,
            ) -> std::result::Result<Strict, A::Error> {
                let mut list = Vec::new();
                while let Some(Strict(item)) = seq.next_element()? {
                    list.push(item);
                }
                Ok(Strict(list.into()))
            }
            fn visit_map<A: MapAccess<'de>>(
                self,
                mut map: A,
            ) -> std::result::Result<Strict, A::Error> {
                let mut object = serde_json::Map::new();
                while let Some((key, Strict(value))) = map.next_entry::<String, Strict>()? {
                    if object.insert(key, value).is_some() {
                        return Err(de::Error::custom("a name stands twice"));
                    }
                }
                Ok(Strict(object.into()))
            }
        }
        input.deserialize_any(Read)
    }
}

fn strict(bytes: &[u8]) -> Result<serde_json::Value> {
    Ok(serde_json::from_slice::<Strict>(bytes)
        .map_err(|err| format!("invalid JSON: {err}"))?
        .0)
}

fn word(text: &str, allowed: fn(u8) -> bool) -> bool {
    !text.is_empty() && text.bytes().all(allowed)
}

/// `kscript/` and words of small letters and digits with one hyphen between.
fn check_name(name: &str) -> Result<&str> {
    let small = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit();
    name.strip_prefix("kscript/")
        .filter(|slug| name.len() <= 64 && slug.split('-').all(|part| word(part, small)))
        .ok_or_else(|| "invalid package name".into())
}

/// A SemVer version without `v` and build, in small letters.
fn check_version(version: &str) -> Result<()> {
    let number =
        |text: &str| word(text, |b| b.is_ascii_digit()) && (text == "0" || !text.starts_with('0'));
    let (core, pre) = match version.split_once('-') {
        Some((core, pre)) => (core, Some(pre)),
        None => (version, None),
    };
    let numbers: Vec<_> = core.split('.').collect();
    let mark = |b: u8| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-';
    let part =
        |text: &str| word(text, mark) && (!word(text, |b| b.is_ascii_digit()) || number(text));
    let valid = version.len() <= 64
        && numbers.len() == 3
        && numbers
            .iter()
            .all(|text| number(text) && text.parse::<i64>().is_ok())
        && pre.is_none_or(|pre| pre.split('.').all(part));
    valid.then_some(()).ok_or_else(|| "invalid version".into())
}

/// A name that Windows takes for a device, with any extension.
fn device(segment: &str) -> bool {
    let stem = segment.split('.').next().unwrap_or(segment);
    let stem = stem.to_ascii_lowercase();
    matches!(stem.as_str(), "con" | "prn" | "aux" | "nul")
        || ["com", "lpt"].iter().any(|port| {
            stem.strip_prefix(port)
                .is_some_and(|n| n.len() == 1 && matches!(n.as_bytes()[0], b'1'..=b'9'))
        })
}

/// Paths that are safe on every system, also where letters have no case.
fn check_paths<'a>(paths: impl Iterator<Item = &'a String>) -> Result<()> {
    // Each folder and file in small letters, as it was first written, and
    // whether it is a file.
    let mut seen: BTreeMap<String, (&str, bool)> = BTreeMap::new();
    for path in paths {
        let allowed = |b: u8| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-');
        let segments: Vec<_> = path.split('/').collect();
        let safe = path.len() <= 120
            && segments.len() <= 8
            && segments.iter().all(|s| {
                word(s, allowed) && !s.starts_with('.') && !s.ends_with('.') && !device(s)
            });
        if !safe {
            return Err(format!("unsafe path in the package: {path:?}").into());
        }
        let mut end = 0;
        for (at, segment) in segments.iter().enumerate() {
            end += segment.len() + usize::from(at > 0);
            let part = &path[..end];
            let file = at + 1 == segments.len();
            match seen.insert(part.to_ascii_lowercase(), (part, file)) {
                Some((other, was_file)) if other != part || was_file != file || file => {
                    return Err(format!("{path} and {other} cannot both be in a package").into());
                }
                _ => {}
            }
        }
    }
    Ok(())
}

/// The manifest, the entry and the parts: all that a package holds.
fn wanted(manifest: &str, name: &str, version: &str) -> Result<BTreeSet<String>> {
    let manifest = strict(manifest.as_bytes())?;
    if manifest["name"] != name || manifest["version"] != version {
        return Err("kscript.json names another package or version".into());
    }
    let mut files = BTreeSet::from([MANIFEST.to_owned(), ENTRY.to_owned()]);
    if let Some(parts) = manifest.get("parts") {
        for part in parts.as_array().ok_or("invalid parts")? {
            let part = part.as_str().ok_or("invalid parts")?;
            if !part.starts_with("src/") || !files.insert(part.to_owned()) {
                return Err("invalid parts".into());
            }
        }
    }
    Ok(files)
}

/// Checks the whole package and works out what is signed.
fn seal(package: &Package, bytes: &[u8]) -> Result<Sealed> {
    check_name(&package.name)?;
    check_version(&package.version)?;
    let files = &package.files;
    if package.format != 1 || !(1..=MOST_FILES).contains(&files.len()) {
        return Err("invalid package format or number of files".into());
    }
    if files.values().any(|text| text.len() > MOST_TEXT) {
        return Err("a file of the package is too large".into());
    }
    check_paths(files.keys())?;
    let manifest = files
        .get(MANIFEST)
        .ok_or("the package has no kscript.json")?;
    let expected = wanted(manifest, &package.name, &package.version)?;
    if !expected.iter().eq(files.keys()) {
        return Err("a package holds kscript.json, src/index.kscript and its parts".into());
    }
    if (HEAD + bytes.len()) as u64 > MOST_FILE {
        return Err("the package is too large".into());
    }
    let listed: String = files
        .iter()
        .map(|(path, text)| {
            format!(
                "{}  {}  {path}\n",
                hex::encode(Sha256::digest(text)),
                text.len()
            )
        })
        .collect();
    Ok(Sealed {
        name: package.name.clone(),
        version: package.version.clone(),
        digest: format!("k1:{}", hex::encode(Sha256::digest(listed))),
        size: files.values().map(|text| text.len() as u64).sum(),
        file: hex::encode(Sha256::digest(bytes)),
    })
}

/// The package of `name` and `version` as the catalogue holds it.
fn collect(catalogue: &[u8], name: &str, version: &str) -> Result<Package> {
    let slug = check_name(name)?;
    check_version(version)?;
    let catalogue = strict(catalogue)?;
    let text = |path: &str| {
        catalogue["files"][format!("kscript-{slug}/{path}")]
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| format!("the catalogue has no {path} of {name}"))
    };
    let manifest = text(MANIFEST)?;
    let files = wanted(&manifest, name, version)?
        .into_iter()
        .map(|path| Ok((path.clone(), text(&path)?)))
        .collect::<Result<_>>()?;
    Ok(Package {
        files,
        format: 1,
        name: name.into(),
        version: version.into(),
    })
}

/// Writes the signed package of a catalogue. It never replaces a file.
pub fn sign(
    catalogue: &Path,
    name: &str,
    version: &str,
    key: &SigningKey,
    output: &Path,
) -> Result<Sealed> {
    let package = collect(
        &assets::read(catalogue, assets::CATALOGUE_LIMIT)?,
        name,
        version,
    )?;
    let bytes = serde_json::to_vec(&package)?;
    let sealed = seal(&package, &bytes)?;
    let signature = key.sign(sealed.signed_text().as_bytes());
    let mut whole = format!("{KIND} {}\n", hex::encode(signature.to_bytes())).into_bytes();
    whole.extend(bytes);
    // What goes out is what a reader of the file accepts.
    open(&whole, name, version, &key.verifying_key())?;
    let mut file = File::create_new(output)?;
    if let Err(error) = file.write_all(&whole).and_then(|()| file.sync_all()) {
        let _ = fs::remove_file(output);
        return Err(error.into());
    }
    Ok(sealed)
}

/// What a signed package holds, when it is that of `name` and `version`.
fn open(whole: &[u8], name: &str, version: &str, key: &VerifyingKey) -> Result<Sealed> {
    let invalid = "not a signed KScript package";
    let (head, bytes) = whole.split_at_checked(HEAD).ok_or(invalid)?;
    let signature = head
        .strip_prefix(KIND.as_bytes())
        .and_then(|rest| rest.strip_prefix(b" "))
        .and_then(|rest| rest.strip_suffix(b"\n"))
        .filter(|hex| hex.iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')))
        .ok_or(invalid)?;
    let signature = Signature::from_slice(&hex::decode(signature)?)?;
    let value = strict(bytes)?;
    let text = |key: &str| value[key].as_str().map(str::to_owned).ok_or(invalid);
    let files = value["files"]
        .as_object()
        .ok_or(invalid)?
        .iter()
        .map(|(path, text)| Ok((path.clone(), text.as_str().ok_or(invalid)?.to_owned())))
        .collect::<Result<_>>()?;
    let package = Package {
        files,
        format: 1,
        name: text("name")?,
        version: text("version")?,
    };
    // One encoding only: order, spaces, escapes and no other names.
    if serde_json::to_vec(&package)? != bytes {
        return Err("the package is not written as a package is".into());
    }
    if package.name != name || package.version != version {
        return Err("this is another package or version".into());
    }
    let sealed = seal(&package, bytes)?;
    key.verify_strict(sealed.signed_text().as_bytes(), &signature)
        .map_err(|_| "invalid package signature")?;
    Ok(sealed)
}

pub fn verify(file: &Path, name: &str, version: &str, key: &VerifyingKey) -> Result<Sealed> {
    open(&assets::read(file, MOST_FILE)?, name, version, key)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn paths(list: &[&str]) -> Result<()> {
        let list: Vec<String> = list.iter().map(|path| path.to_string()).collect();
        check_paths(list.iter())
    }

    #[test]
    fn a_path_is_safe_on_every_system() {
        paths(&[
            "kscript.json",
            "src/index.kscript",
            "src/a.kscript",
            "src/b/c",
        ])
        .unwrap();
        for list in [
            &["src/a", "SRC/b"][..],
            &["a", "A/b"],
            &["a/b", "a"],
            &["src/a", "src/A"],
            &["a", "a"],
            &["/a"],
            &["a//b"],
            &["a/../b"],
            &["./a"],
            &[".a"],
            &["a."],
            &["a b"],
            &["a\\b"],
            &["é"],
            &["CON"],
            &["src/nul.kscript"],
            &["com1.txt"],
            &["1/2/3/4/5/6/7/8/9"],
        ] {
            assert!(paths(list).is_err(), "{list:?}");
        }
        assert!(paths(&[&"a".repeat(121)]).is_err());
        paths(&[&"a".repeat(120), "com10", "1/2/3/4/5/6/7/8"]).unwrap();
    }

    #[test]
    fn names_and_versions_have_one_form() {
        check_name("kscript/oidc-provider").unwrap();
        for name in [
            "http",
            "kscript/",
            "kscript/A",
            "kscript/a--b",
            "kscript/-a",
            "acme/a",
            "kscript/a/b",
        ] {
            assert!(check_name(name).is_err(), "{name}");
        }
        assert!(check_name(&format!("kscript/{}", "a".repeat(57))).is_err());
        for version in ["0.1.0", "1.0.0-rc.18", "0.0.0-a-1.0"] {
            check_version(version).unwrap();
        }
        for version in [
            "1.0",
            "01.0.0",
            "1.0.0-01",
            "1.0.0-rc.01",
            "v1.0.0",
            "1.0.0+1",
            "1.0.0-RC.1",
            "1.0.0-",
            "1.0.0-a..b",
            "9223372036854775808.0.0",
        ] {
            assert!(check_version(version).is_err(), "{version}");
        }
    }

    #[test]
    fn no_name_stands_twice_at_any_depth() {
        strict(br#"{"a":1,"b":{"a":1},"c":[{"a":1}]}"#).unwrap();
        for text in [
            r#"{"a":1,"a":2}"#,
            r#"{"b":{"a":1,"a":2}}"#,
            r#"[{"a":1,"\u0061":2}]"#,
        ] {
            assert!(strict(text.as_bytes()).is_err(), "{text}");
        }
    }
}
