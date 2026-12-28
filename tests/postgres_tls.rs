//! Remote PostgreSQL needs TLS with a pinned authority. The configuration cases
//! run everywhere; the handshake cases use a disposable loopback peer.
use super::super::Storage;
use std::{
    io::{BufRead, BufReader},
    path::PathBuf,
    process::{Command, Stdio},
};

/// A public self-signed certificate. Its private key was discarded.
const AUTHORITY: &str = "-----BEGIN CERTIFICATE-----
MIIBUDCB+KADAgECAhQur/lYhh/pBwhelGLU25sHBqLc3jAKBggqhkjOPQQDAjAP
MQ0wCwYDVQQDDARVbml0MB4XDTI2MTIxODE3Mjc0OFoXDTM2MTIxNTE3Mjc0OFow
DzENMAsGA1UEAwwEVW5pdDBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABHY5P1Rx
oH1r9EZ9L84dF8u/KaBZ54Wv6p2iTCDmLRa/3drW03cd2QSPLy00RGNOCJtBGQBL
JXavUQCuRPsqLN+jMjAwMB0GA1UdDgQWBBSiYme0avxvrBT80zLDX8TMDz2ygDAP
BgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0cAMEQCIFb0VAywG/JUo+aiEpIi
7o19MYt1GgLL5b9X+eeC/vjpAiBZywOvfIGHiZ8y/NPtjr/sg/HIKNiJPN2LE8Xz
6FDMuA==
-----END CERTIFICATE-----
";

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("ksql-tls-{name}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        Self(dir)
    }

    /// Writes a file only the owner can read.
    fn file(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        std::fs::write(&path, text).unwrap();
        #[cfg(unix)]
        set_mode(&path, 0o600);
        path.to_str().unwrap().to_string()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.0).unwrap();
    }
}

#[cfg(unix)]
fn set_mode(path: impl AsRef<std::path::Path>, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

fn refusal(url: &str, ca: Option<&str>) -> Option<&'static str> {
    Storage::open_with(url, ca, false).err()
}

fn rejected(url: &str, ca: Option<&str>) {
    assert_eq!(refusal(url, ca), Some("invalid_database"), "{url} {ca:?}");
}

#[test]
fn remote_hosts_need_an_authority_and_required_tls() {
    let scratch = Scratch::new("modes");
    let ca = scratch.file("ca.pem", AUTHORITY);
    for url in [
        "postgresql://u:p@postgres/db",
        "postgresql://u:p@postgres/db?sslmode=require",
        "postgresql://u:p@localhost/db?sslmode=require",
        "postgresql://u:p@192.0.2.1/db?sslmode=require",
        "postgresql://u:p@127.0.0.1,postgres/db?sslmode=require",
    ] {
        rejected(url, None);
    }
    for url in [
        "postgresql://u:p@postgres/db",
        "postgresql://u:p@postgres/db?sslmode=prefer",
        "postgresql://u:p@postgres/db?sslmode=disable",
        "postgresql://u:p@postgres/db?sslmode=verify-full",
        "postgresql://u:p@postgres/db?sslmode=require&hostaddr=192.0.2.1",
        "postgresql://u:p@127.0.0.1/db",
        "postgresql://u:pa@ss@postgres/db?sslmode=require",
    ] {
        rejected(url, Some(&ca));
    }
    #[cfg(unix)]
    rejected("postgresql://u:p@%2Ftmp/db?sslmode=require", Some(&ca));
    let database = scratch.0.join("app.db");
    rejected(database.to_str().unwrap(), Some(&ca));
    // Past every check, so only the absent server stops it.
    assert_eq!(
        refusal("postgresql://u:p@localhost:1/db?sslmode=require", Some(&ca)),
        Some("database_unavailable")
    );
}

#[test]
fn the_authority_file_is_checked() {
    const URL: &str = "postgresql://u:p@localhost:1/db?sslmode=require";
    let scratch = Scratch::new("files");
    rejected(URL, Some(scratch.0.to_str().unwrap()));
    rejected(URL, Some(scratch.0.join("absent.pem").to_str().unwrap()));
    for (name, text) in [
        ("empty.pem", String::new()),
        ("text.pem", "not a certificate".into()),
        ("broken.pem", AUTHORITY.replace("MIIB", "!!!!")),
        (
            "garbage.pem",
            "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n".into(),
        ),
        ("large.pem", AUTHORITY.repeat(200)),
    ] {
        rejected(URL, Some(&scratch.file(name, &text)));
    }
    #[cfg(unix)]
    {
        let open = scratch.file("open.pem", AUTHORITY);
        set_mode(&open, 0o644);
        rejected(URL, Some(&open));
        let ca = scratch.file("ca.pem", AUTHORITY);
        // The same readable file, named from the working directory.
        let up = "../".repeat(std::env::current_dir().unwrap().components().count());
        let relative = format!("{up}{}", ca.trim_start_matches('/'));
        assert!(std::fs::metadata(&relative).is_ok());
        rejected(URL, Some(&relative));
        let link = scratch.0.join("link.pem");
        std::os::unix::fs::symlink(&ca, &link).unwrap();
        rejected(URL, Some(link.to_str().unwrap()));
        std::fs::hard_link(&ca, scratch.0.join("second.pem")).unwrap();
        rejected(URL, Some(&ca));
    }
}

#[test]
fn a_silent_server_cannot_stall_startup() {
    let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = server.local_addr().unwrap().port();
    let url = format!("postgresql://u:p@127.0.0.1:{port}/db");
    let started = std::time::Instant::now();
    assert_eq!(refusal(&url, None), Some("database_unavailable"));
    assert!(started.elapsed() < std::time::Duration::from_secs(20));
}

/// After a cancelled read the server accepts but never answers.
#[test]
fn short_reads_share_one_attempt_to_connect_again() {
    let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    server.set_nonblocking(true).unwrap();
    let port = server.local_addr().unwrap().port();
    let mut db = super::Postgres {
        operator: false,
        client: None,
        target: super::Target::new(
            &format!("postgresql://u:p@127.0.0.1:{port}/db"),
            None,
            "",
            false,
        )
        .unwrap(),
        cache: super::Cache::new(),
    };
    let read = |db: &mut super::Postgres, id| {
        let flight = super::Flight::new(id, std::time::Duration::from_millis(30));
        let fields = ["sql.query", "SELECT 1 AS n", "0"].map(String::from);
        let request = super::Request::parse(&fields).unwrap();
        db.run(request, Some(&flight), None)
    };
    for id in 0..20 {
        assert_eq!(read(&mut db, id), Err("timeout"));
        assert!(!db.target.lost);
    }
    let mut sockets = vec![];
    while let Ok((socket, _)) = server.accept() {
        sockets.push(socket);
    }
    assert_eq!(sockets.len(), 1);
    // It hung for too long. The process then ends, which closes it.
    db.target.attempt.as_mut().unwrap().until = std::time::Instant::now();
    assert_eq!(read(&mut db, 20), Err("database_unavailable"));
    assert!(db.target.lost);
}

#[test]
fn an_authority_without_a_database_is_a_configuration_error() {
    let config: crate::Config = serde_json::from_str(r#"{"databaseCa":"/ca.pem"}"#).unwrap();
    assert!(matches!(
        crate::Services::open(config),
        Err("configuration")
    ));
}

#[test]
#[ignore = "requires Python 3, the OpenSSL CLI and a private loopback listener"]
fn postgres_certificate_validation() {
    let mut server = Command::new("python3")
        .args(["-I", "-B", "../tests/postgres_tls.py"])
        .current_dir(env!("CARGO_MANIFEST_DIR"))
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut line = String::new();
    BufReader::new(server.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let (port, ca, other): (u16, String, String) =
        serde_json::from_str(&line).expect("TLS fixture startup");
    let scratch = Scratch::new("handshake");
    let ca = scratch.file("ca.pem", &ca);
    let other = scratch.file("other.pem", &other);
    let open = |host: &str, ca: &str| {
        let url = format!("postgresql://app:disposable@{host}:{port}/app?sslmode=require");
        refusal(&url, Some(ca))
    };
    // The order matches the fixture's cases.
    let accepted = [open("localhost", &ca), open("127.0.0.1", &ca)];
    let refused = [
        ("unknown authority", open("127.0.0.1", &other)),
        ("wrong name", open("127.0.0.1", &ca)),
        ("expired", open("127.0.0.1", &ca)),
        ("not yet valid", open("127.0.0.1", &ca)),
        ("no TLS", open("127.0.0.1", &ca)),
        ("no channel binding", open("127.0.0.1", &ca)),
    ];
    assert!(server.wait().unwrap().success(), "TLS fixture failed");
    assert_eq!(accepted, [None, None]);
    for (case, result) in refused {
        assert_eq!(result, Some("database_unavailable"), "{case}");
    }
}

/// A real server, for CI. The URL must require TLS.
#[test]
#[ignore = "requires KSCRIPT_TEST_POSTGRES_TLS and KSCRIPT_TEST_POSTGRES_CA"]
fn real_postgres_over_tls() {
    let url = std::env::var("KSCRIPT_TEST_POSTGRES_TLS").unwrap();
    let ca = std::env::var("KSCRIPT_TEST_POSTGRES_CA").unwrap();
    let mut db = Storage::open_with(&url, Some(&ca), false).unwrap();
    let query = "SELECT ssl::text FROM pg_stat_ssl WHERE pid = pg_backend_pid()";
    let reply = db
        .call(&["sql.query", query, "0"].map(String::from))
        .unwrap();
    assert_eq!(reply.last().map(String::as_str), Some("ttrue"));
}
