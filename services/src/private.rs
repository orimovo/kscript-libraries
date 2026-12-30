//! Files and values that belong to the operator alone.
use rustls::{
    ClientConfig, RootCertStore,
    crypto::ring,
    pki_types::{CertificateDer, pem::PemObject},
};
use std::{fs, io::Read, path::Path, sync::Arc};

const MAX_CA: u64 = 64 * 1024;
const MAX_SECRET: u64 = 16 * 1024;

/// A regular file that only its owner can read, at an absolute path without a
/// link. `None` for anything else.
pub(crate) fn file(path: &str, max: u64) -> Option<Vec<u8>> {
    let path = Path::new(path);
    let meta = path.symlink_metadata().ok()?;
    if !path.is_absolute() || !meta.is_file() || meta.len() > max {
        return None;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
            return None;
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return None;
        }
    }
    let mut data = vec![];
    fs::File::open(path)
        .and_then(|f| f.take(max + 1).read_to_end(&mut data))
        .ok()?;
    (data.len() as u64 <= max).then_some(data)
}

/// The certificates in a private file, instead of the public roots.
pub(crate) fn authority(path: &str) -> Option<RootCertStore> {
    let pem = file(path, MAX_CA)?;
    let mut roots = RootCertStore::empty();
    for certificate in CertificateDer::pem_slice_iter(&pem) {
        roots.add(certificate.ok()?).ok()?;
    }
    (!roots.is_empty()).then_some(roots)
}

/// The bytes of a file that `authority` accepts.
pub(crate) fn pem(path: &str) -> Option<Vec<u8>> {
    authority(path)?;
    file(path, MAX_CA)
}

/// Checks the certificate and the name of the server, always.
pub(crate) fn tls(roots: RootCertStore) -> Option<ClientConfig> {
    // Deprecated for lacking post-quantum key exchange. It is the provider the
    // HTTP client already links, and builds on every release platform.
    #[allow(deprecated)]
    let provider = ring::default_provider();
    let tls = ClientConfig::builder_with_provider(Arc::new(provider))
        .with_safe_default_protocol_versions()
        .ok()?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Some(tls)
}

/// A password or key, from exactly one of three places. A file and a variable
/// are read at each use, so a new key needs no restart.
pub(crate) enum Secret {
    Value(String),
    File(String),
    Variable(String),
}

impl Secret {
    /// `None` when no place is named. Two places or an unusable one are wrong.
    pub(crate) fn new(
        value: Option<String>,
        file: Option<String>,
        variable: Option<String>,
    ) -> Result<Option<Self>, &'static str> {
        let secret = match (value, file, variable) {
            (None, None, None) => return Ok(None),
            (Some(value), None, None) => Self::Value(value),
            (None, Some(path), None) => Self::File(path),
            (None, None, Some(name)) => Self::Variable(name),
            _ => return Err("configuration"),
        };
        secret.read()?;
        Ok(Some(secret))
    }

    pub(crate) fn read(&self) -> Result<String, &'static str> {
        let text = match self {
            Self::Value(value) => value.clone(),
            Self::File(path) => file(path, MAX_SECRET)
                .and_then(|data| String::from_utf8(data).ok())
                .map(|text| text.trim_end_matches(['\r', '\n']).to_owned())
                .ok_or("configuration")?,
            // The host starts this process with an empty environment and adds
            // only what the person who starts it names.
            Self::Variable(name) => std::env::var(name).map_err(|_| "configuration")?,
        };
        if text.is_empty() || text.len() > 4096 || text.chars().any(char::is_control) {
            return Err("configuration");
        }
        Ok(text)
    }
}

const MAX_PASSWORD: u64 = 4096;

/// The text of a file that Docker, Kubernetes or a person put there for this
/// program. Another user may have to read it, so its folder keeps others out.
/// A link has to stay in that folder.
fn mounted(path: &str) -> Option<String> {
    let path = Path::new(path);
    if !path.is_absolute() {
        return None;
    }
    let real = path.canonicalize().ok()?;
    let meta = real.metadata().ok()?;
    if !real.starts_with(path.parent()?.canonicalize().ok()?) || !meta.is_file() {
        return None;
    }
    #[cfg(unix)]
    if std::os::unix::fs::MetadataExt::mode(&meta) & 0o022 != 0 {
        return None;
    }
    let mut data = vec![];
    let open = fs::File::open(&real).ok()?;
    // One more than allowed shows a file that is too long.
    open.take(MAX_PASSWORD + 1).read_to_end(&mut data).ok()?;
    let text = String::from_utf8(data)
        .ok()
        .filter(|t| t.len() as u64 <= MAX_PASSWORD)?;
    let line = text.strip_suffix('\n').unwrap_or(&text);
    let line = line.strip_suffix('\r').unwrap_or(line);
    (!line.is_empty() && !line.chars().any(char::is_control)).then(|| line.to_owned())
}

/// Puts the password of a file into the address that has none. The setting is
/// told when something is wrong, and never what the file holds.
pub(crate) fn password(
    setting: &str,
    url: Option<&mut String>,
    file: Option<String>,
) -> Result<(), &'static str> {
    let Some(file) = file else {
        return Ok(());
    };
    let wrong = |why: &str| {
        eprintln!("{setting}: {why}");
        "configuration"
    };
    let url = url.ok_or_else(|| wrong("there is no address that needs a password"))?;
    let (scheme, rest) = url
        .split_once("://")
        .ok_or_else(|| wrong("the address is a file, and has no password"))?;
    let place = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (user, host) = match rest[..place].rsplit_once('@') {
        Some((user, host)) => (user, host),
        None => ("", &rest[..place]),
    };
    let mut options = rest[place..].split(['?', '&']).skip(1);
    if user.contains(':') || options.any(|option| option.starts_with("password=")) {
        return Err(wrong(
            "the address has a password already. Leave one of them out",
        ));
    }
    let text = mounted(&file).ok_or_else(|| {
        wrong("expected a file with one line of at most 4096 bytes, that only its owner can change")
    })?;
    let mut written = String::new();
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() {
            written.push(byte.into());
        } else {
            written.push_str(&format!("%{byte:02X}"));
        }
    }
    *url = format!("{scheme}://{user}:{written}@{host}{}", &rest[place..]);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::lab::folder;

    #[test]
    fn a_secret_has_one_private_place() {
        let dir = folder("secret");
        let path = dir.join("key");
        let write = |text: &str| {
            fs::write(&path, text).unwrap();
            #[cfg(unix)]
            {
                use std::os::unix::fs::PermissionsExt;
                fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
            }
        };
        let some = |text: &str| Some(text.to_owned());
        let from = |path: &Path| Secret::new(None, some(path.to_str().unwrap()), None);
        assert!(matches!(Secret::new(None, None, None), Ok(None)));
        assert!(Secret::new(some("a"), some("/b"), None).is_err());
        assert!(Secret::new(some("a"), None, some("B")).is_err());
        for bad in ["", "a\r\nb", "a\0"] {
            assert!(Secret::new(some(bad), None, None).is_err());
        }
        assert!(Secret::new(None, None, some("KSCRIPT_NO_SUCH_VARIABLE")).is_err());
        assert!(from(&path).is_err());
        write("one\n");
        let secret = from(&path).unwrap().unwrap();
        assert_eq!(secret.read().unwrap(), "one");
        // A new key counts at once.
        write("two");
        assert_eq!(secret.read().unwrap(), "two");
        write(&"x".repeat(MAX_SECRET as usize + 1));
        assert!(secret.read().is_err());
        write("three");
        assert!(Secret::new(None, some("key"), None).is_err());
        #[cfg(unix)]
        {
            use std::os::unix::fs::{PermissionsExt, symlink};
            let link = dir.join("link");
            symlink(&path, &link).unwrap();
            assert!(from(&link).is_err());
            fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
            assert!(secret.read().is_err());
        }
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_password_file_completes_the_address() {
        let dir = folder("password");
        let path = dir.join("PASSWORD");
        let give = |url: &str, path: &Path| {
            let mut url = url.to_owned();
            let file = Some(path.to_str().unwrap().to_owned());
            password("databasePasswordFile", Some(&mut url), file).map(|()| url)
        };
        for (text, written) in [
            ("abc", "abc"),
            ("abc\n", "abc"),
            ("abc\r\n", "abc"),
            ("a:b@c/d%é ", "a%3Ab%40c%2Fd%25%C3%A9%20"),
        ] {
            fs::write(&path, text).unwrap();
            assert_eq!(
                give("postgresql://app@db:5432/shop?sslmode=disable", &path).unwrap(),
                format!("postgresql://app:{written}@db:5432/shop?sslmode=disable")
            );
            assert_eq!(
                give("redis://db", &path).unwrap(),
                format!("redis://:{written}@db")
            );
        }
        // Exactly at the limit, and one over it.
        fs::write(&path, "x".repeat(4096)).unwrap();
        assert!(give("redis://db", &path).is_ok());
        for bad in ["", "\n", "a\nb", "abc\n\n", "a\0", &"x".repeat(4097)] {
            fs::write(&path, bad).unwrap();
            assert!(give("redis://db", &path).is_err(), "{:?}", bad.len());
        }
        fs::write(&path, "abc").unwrap();
        for url in [
            "postgresql://app:own@db/shop",
            "postgresql://app:@db/shop",
            "postgresql://app@db/shop?password=own",
            "postgresql://app@db/shop?sslmode=disable&password=own",
            "/data/shop.sqlite",
        ] {
            assert!(give(url, &path).is_err(), "{url}");
        }
        assert!(password("jobsPasswordFile", None, Some("/x".into())).is_err());
        assert!(give("redis://db", Path::new("PASSWORD")).is_err());
        assert!(give("redis://db", &dir).is_err());
        assert!(give("redis://db", &dir.join("none")).is_err());
        #[cfg(unix)]
        {
            use std::os::unix::fs::{PermissionsExt, symlink};
            // Kubernetes has a link to the version of today beside it.
            symlink("PASSWORD", dir.join("inside")).unwrap();
            assert!(give("redis://db", &dir.join("inside")).is_ok());
            let own = dir.join("own");
            fs::create_dir(&own).unwrap();
            symlink("../PASSWORD", own.join("outside")).unwrap();
            assert!(give("redis://db", &own.join("outside")).is_err());
            fs::set_permissions(&path, fs::Permissions::from_mode(0o666)).unwrap();
            assert!(give("redis://db", &path).is_err());
        }
        fs::remove_dir_all(dir).unwrap();
    }
}
