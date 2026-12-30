//! Windows: who may read a file. Through the system's own `icacls` and `whoami`,
//! by their full paths and by security identifiers, which no language translates.

/// SYSTEM, Administrators, and whoever owns the file, as a list writes them.
const TRUSTED: [&str; 7] = [
    "SY",
    "BA",
    "OW",
    "CO",
    "S-1-5-18",
    "S-1-5-32-544",
    "S-1-3-4",
];

/// Whether a list of rights in the SDDL form lets anyone read who is not `own`,
/// SYSTEM or Administrators. A list that cannot be read, or none, does.
pub(crate) fn others_read(sddl: &str, own: &str) -> bool {
    let Some((_, list)) = sddl.split_once("D:") else {
        return true;
    };
    if list.starts_with("NO_ACCESS_CONTROL") {
        return true;
    }
    // The built-in Administrator of a computer is written by a short name.
    let local = own.ends_with("-500");
    list.split('(').skip(1).any(|entry| {
        let Some(entry) = entry.split(')').next() else {
            return true;
        };
        let parts: Vec<&str> = entry.split(';').collect();
        let [kind, flags, rights, .., who] = parts[..] else {
            return true;
        };
        let allows = matches!(kind, "A" | "XA" | "OA" | "ZA");
        // One that only passes on to what is inside says nothing of this file.
        let here = !flags.as_bytes().chunks(2).any(|flag| flag == b"IO");
        let known = who == own || TRUSTED.contains(&who) || local && who == "LA";
        allows && here && !known && reads(rights)
    })
}

/// What the start log says of a key file, from what `shared` found.
pub(crate) fn notice(setting: &str, shared: Option<bool>) -> Option<String> {
    let found = match shared {
        Some(false) => return None,
        Some(true) => "can be read by others than its owner, SYSTEM and Administrators",
        None => "could not be checked for who can read it",
    };
    Some(format!("oidcProvider.{setting} {found}."))
}

/// Whether these rights include reading the content.
fn reads(rights: &str) -> bool {
    if let Some(hex) = rights.strip_prefix("0x") {
        // Read data, generic all and generic read.
        return u32::from_str_radix(hex, 16).map_or(true, |mask| mask & 0x9000_0001 != 0);
    }
    let pairs = rights.as_bytes().chunks(2);
    pairs
        .into_iter()
        .any(|pair| matches!(pair, b"FA" | b"FR" | b"GA" | b"GR" | b"CC"))
}

#[cfg(windows)]
pub(crate) use windows::{restrict, shared};

#[cfg(windows)]
mod windows {
    use super::others_read;
    use std::{path::PathBuf, process::Command};

    fn system(name: &str) -> PathBuf {
        let root = std::env::var_os("SystemRoot").unwrap_or_else(|| r"C:\Windows".into());
        PathBuf::from(root).join("System32").join(name)
    }

    /// The identifier of the user that this process runs as.
    fn user() -> Option<String> {
        let found = Command::new(system("whoami.exe"))
            .args(["/user", "/fo", "csv", "/nh"])
            .output()
            .ok()
            .filter(|found| found.status.success())?;
        let line = String::from_utf8_lossy(&found.stdout);
        let id = line.trim().rsplit(',').next()?.trim_matches('"');
        id.starts_with("S-1-").then(|| id.to_owned())
    }

    fn icacls(args: &[&std::ffi::OsStr]) -> bool {
        Command::new(system("icacls.exe"))
            .args(args)
            .output()
            .is_ok_and(|done| done.status.success())
    }

    /// The list of rights of a file, which `icacls` saves as UTF-16.
    fn list(path: &str) -> Option<String> {
        let name = crate::identity::token().ok()?;
        let saved = std::env::temp_dir().join(format!("kscript-acl-{name}"));
        let done = icacls(&[path.as_ref(), "/save".as_ref(), saved.as_os_str()]);
        let bytes = std::fs::read(&saved);
        let _ = std::fs::remove_file(&saved);
        if !done {
            return None;
        }
        let units: Vec<u16> = bytes
            .ok()?
            .chunks_exact(2)
            .map(|pair| u16::from_le_bytes([pair[0], pair[1]]))
            .collect();
        let text = String::from_utf16(&units).ok()?;
        // The name of the file, then its list.
        text.lines().nth(1).map(str::to_owned)
    }

    /// Whether others than this user, SYSTEM and Administrators may read the
    /// file. None when that could not be asked.
    pub(crate) fn shared(path: &str) -> Option<bool> {
        Some(others_read(&list(path)?, &user()?))
    }

    /// Leaves the file to this user alone, and checks that it did.
    pub(crate) fn restrict(path: &str) -> bool {
        let Some(user) = user() else {
            return false;
        };
        let only = format!("*{user}:(F)");
        let set = icacls(&[
            path.as_ref(),
            "/inheritance:r".as_ref(),
            "/grant:r".as_ref(),
            only.as_ref(),
        ]);
        set && shared(path) == Some(false)
    }
}

#[cfg(test)]
#[path = "../../tests/acl.rs"]
mod tests;
