use super::*;

const ME: &str = "S-1-5-21-1-2-3-1001";

#[test]
fn only_the_owner_the_system_and_administrators_may_read() {
    let own = format!("D:PAI(A;;FA;;;{ME})(A;ID;FA;;;SY)(A;ID;0x1f01ff;;;BA)(A;;FA;;;OW)");
    assert!(!others_read(&own, ME));
    for other in [
        "(A;ID;0x1200a9;;;BU)",
        "(A;;FR;;;WD)",
        "(A;;GR;;;AU)",
        "(A;ID;FA;;;S-1-5-21-1-2-3-1002)",
        "(A;;CCSWRC;;;BU)",
        "(A;;0x80000000;;;WD)",
        "(XA;;FR;;;WD;(x))",
        "(A;;FA;;;LA)",
    ] {
        assert!(others_read(&format!("{own}{other}"), ME), "{other}");
    }
    // The built-in Administrator is that user.
    assert!(!others_read("D:(A;;FA;;;LA)", "S-1-5-21-1-2-3-500"));
}

#[test]
fn what_does_not_let_anyone_read_is_no_warning() {
    for entry in [
        "(D;;FA;;;WD)",
        "(A;OICIIO;FA;;;BU)",
        "(A;;WD;;;BU)",
        "(A;;0x100000;;;BU)",
        "(A;;RCWD;;;BU)",
    ] {
        assert!(!others_read(&format!("D:PAI{entry}"), ME), "{entry}");
    }
}

#[test]
fn a_list_that_says_nothing_lets_everyone_read() {
    for list in ["", "O:BA", "D:NO_ACCESS_CONTROL", "D:(A;;FA)"] {
        assert!(others_read(list, ME), "{list}");
    }
}

#[cfg(windows)]
mod on_windows {
    use super::*;
    use std::{fs, path::PathBuf, process::Command};

    struct Folder(PathBuf);

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn grant(path: &str, what: &str) {
        let root = std::env::var("SystemRoot").unwrap();
        let done = Command::new(format!(r"{root}\System32\icacls.exe"))
            .args([path, "/grant", what])
            .output()
            .unwrap();
        assert!(done.status.success(), "{done:?}");
    }

    /// A folder whose files Users can read.
    fn open_folder() -> Folder {
        let name = crate::identity::token().unwrap();
        let folder = Folder(std::env::temp_dir().join(format!("ks-acl-{name}")));
        fs::create_dir(&folder.0).unwrap();
        grant(folder.0.to_str().unwrap(), "*S-1-5-32-545:(OI)(CI)(R)");
        folder
    }

    #[test]
    fn a_new_key_is_for_its_owner_alone_and_a_widened_one_is_seen() {
        let folder = open_folder();
        let plain = folder.0.join("plain.txt");
        fs::write(&plain, "x").unwrap();
        let plain = plain.to_str().unwrap();
        assert_eq!(shared(plain), Some(true), "the folder passes Users on");
        let key = folder.0.join("key.pem");
        let key = key.to_str().unwrap();
        crate::idp::keys::create(key).unwrap();
        assert_eq!(shared(key), Some(false));
        let written = fs::read(key).unwrap();
        assert!(crate::idp::keys::create(key).is_err());
        assert_eq!(fs::read(key).unwrap(), written, "never written over");
        grant(key, "*S-1-5-32-545:(R)");
        assert_eq!(shared(key), Some(true));
    }
}

#[test]
fn a_file_that_could_not_be_checked_is_said() {
    assert_eq!(notice("keyFile", Some(false)), None);
    let said = |shared| notice("keyFile", shared).expect("a line");
    assert!(said(Some(true)).starts_with("oidcProvider.keyFile can be read by others"));
    assert_eq!(
        said(None),
        "oidcProvider.keyFile could not be checked for who can read it."
    );
}
