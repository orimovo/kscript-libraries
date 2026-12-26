//! `logDatabaseErrors`.
use super::{Scratch, call};
use crate::storage::{Log, Storage};
use std::{
    fs,
    io::{Read, Write},
    net::TcpListener,
    path::Path,
    thread,
};

fn logged(url: &str, log: &Path) -> super::super::Result<Storage> {
    Storage::open_logged(url, None, false, Some(Log::open(log.to_owned())?))
}

fn read(log: &Path) -> String {
    fs::read_to_string(log).unwrap()
}

#[test]
fn a_failed_statement_is_written_to_the_file_and_only_there() {
    let scratch = Scratch::new("log-on");
    let log = scratch.0.join("database.log");
    let mut db = logged(&scratch.path(), &log).unwrap();
    let ok = ["sql.query", "SELECT 1 AS one", "0"];
    call(&mut db, &ok).unwrap();
    assert_eq!(read(&log), "");
    let wrong = ["sql.query", "SELECT * FROM ledger_7431", "0"];
    // The program gets the code and nothing the database said.
    assert_eq!(call(&mut db, &wrong), Err("sql_no_table"));
    let lines = read(&log);
    assert_eq!(lines.lines().count(), 1, "{lines}");
    assert!(lines.contains(" sql.query "));
    assert!(lines.contains("ledger_7431"));
    // A later request that works adds nothing.
    call(&mut db, &ok).unwrap();
    assert_eq!(read(&log), lines);
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        assert_eq!(fs::metadata(&log).unwrap().mode() & 0o777, 0o600);
    }
}

#[test]
fn without_the_setting_no_file_is_made() {
    let scratch = Scratch::new("log-off");
    let mut db = Storage::open(&scratch.path()).unwrap();
    let wrong = ["sql.query", "SELECT * FROM ledger_7431", "0"];
    assert_eq!(call(&mut db, &wrong), Err("sql_no_table"));
    let files = fs::read_dir(&scratch.0).unwrap();
    let names: Vec<_> = files.map(|file| file.unwrap().file_name()).collect();
    assert!(
        names
            .iter()
            .all(|name| name.to_str().unwrap().starts_with("fixture.db")),
        "{names:?}"
    );
}

#[test]
fn only_the_settings_turn_it_on() {
    let scratch = Scratch::new("log-settings");
    let log = scratch.0.join("database.log");
    let open = |settings: serde_json::Value| {
        let mut config: crate::Config = serde_json::from_value(settings).map_err(|_| "json")?;
        config.database_log = log.to_str().unwrap().to_owned();
        crate::Services::open(config).map(drop)
    };
    let database = scratch.path();
    assert_eq!(open(serde_json::json!({ "database": database })), Ok(()));
    assert!(!log.exists());
    let alone = serde_json::json!({ "logDatabaseErrors": true });
    assert_eq!(open(alone), Err("configuration"));
    // The path is no setting.
    let elsewhere = serde_json::json!({ "database": database, "database_log": "/tmp/x" });
    assert_eq!(open(elsewhere), Err("json"));
    let on = serde_json::json!({ "database": database, "logDatabaseErrors": true });
    assert_eq!(open(on), Ok(()));
    assert_eq!(read(&log), "");
}

#[test]
fn a_file_that_others_can_open_is_refused_and_a_full_one_starts_again() {
    let scratch = Scratch::new("log-file");
    let log = scratch.0.join("database.log");
    fs::create_dir(&log).unwrap();
    assert!(Log::open(log.clone()).is_err());
    fs::remove_dir(&log).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::{PermissionsExt, symlink};
        let elsewhere = scratch.0.join("elsewhere");
        symlink(&elsewhere, &log).unwrap();
        assert!(Log::open(log.clone()).is_err());
        assert!(!elsewhere.exists());
        fs::remove_file(&log).unwrap();
        fs::write(&log, "").unwrap();
        fs::set_permissions(&log, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(Log::open(log.clone()).is_err());
        fs::set_permissions(&log, fs::Permissions::from_mode(0o600)).unwrap();
    }
    let kept = Log::open(log.clone()).unwrap();
    kept.add("sql.query", "first");
    let full = fs::OpenOptions::new().write(true).open(&log).unwrap();
    full.set_len(1 << 20).unwrap();
    kept.add("sql.query", "second");
    let lines = read(&log);
    assert!(lines.ends_with(" sql.query second\n"));
    assert_eq!(lines.lines().count(), 1);
}

/// A server that asks for the password in clear, reads it and then refuses
/// the sign-in, as PostgreSQL does for a wrong one.
fn refusing() -> (u16, thread::JoinHandle<Vec<u8>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut length = [0; 4];
        stream.read_exact(&mut length).unwrap();
        let mut startup = vec![0; u32::from_be_bytes(length) as usize - 4];
        stream.read_exact(&mut startup).unwrap();
        stream.write_all(b"R\0\0\0\x08\0\0\0\x03").unwrap();
        let mut head = [0; 5];
        stream.read_exact(&mut head).unwrap();
        assert_eq!(head[0], b'p');
        let length = u32::from_be_bytes(head[1..].try_into().unwrap());
        let mut password = vec![0; length as usize - 4];
        stream.read_exact(&mut password).unwrap();
        let fields =
            b"SFATAL\0VFATAL\0C28P01\0Mpassword authentication failed for user \"app\"\0\0";
        stream.write_all(b"E").unwrap();
        let length = fields.len() as u32 + 4;
        stream.write_all(&length.to_be_bytes()).unwrap();
        stream.write_all(fields).unwrap();
        password
    });
    (port, server)
}

#[test]
fn a_failed_sign_in_is_written_without_the_password() {
    let scratch = Scratch::new("log-sign-in");
    let log = scratch.0.join("database.log");
    let (port, server) = refusing();
    let url = format!("postgresql://app:Zq7-not-in-the-log@127.0.0.1:{port}/shop");
    assert_eq!(logged(&url, &log).map(drop), Err("database_unavailable"));
    // The server did get it.
    assert_eq!(server.join().unwrap(), b"Zq7-not-in-the-log\0");
    let lines = read(&log);
    assert!(lines.contains(" open "), "{lines}");
    assert!(lines.contains("password authentication failed"));
    assert!(!lines.contains("Zq7"));

    // Nobody listens: the cause is written, and still no password.
    fs::remove_file(&log).unwrap();
    let gone = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = gone.local_addr().unwrap().port();
    drop(gone);
    let url = format!("postgresql://app:Zq7-not-in-the-log@127.0.0.1:{port}/shop");
    assert_eq!(logged(&url, &log).map(drop), Err("database_unavailable"));
    let lines = read(&log);
    assert!(lines.contains("error connecting to server"), "{lines}");
    assert!(!lines.contains("Zq7"));
}
