//! Run with cargo test --locked --manifest-path services/Cargo.toml identity
use super::{
    AuthThrottle, Identity, MAX_MAC_KEY, MAX_MAC_MESSAGE, MAX_PENDING_ATTEMPTS, crypto, digest,
    sign, token, validate_new_password, verify_mac,
};
use crate::jobs::Jobs;
use base64::Engine;
use std::{fs, path::PathBuf, thread, time::Duration};

struct Temp(PathBuf);

impl Temp {
    fn new() -> Self {
        let path = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(token().unwrap());
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn path(&self, file: &str) -> String {
        self.0.join(file).to_str().unwrap().to_owned()
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn args(fields: &[&str]) -> Vec<String> {
    fields.iter().map(|s| s.to_string()).collect()
}

const PASSWORD: &str = "fixture passphrase only";
const EMAIL: &str = "Jo@example.test";

#[test]
fn a_new_password_has_at_least_15_characters() {
    // Characters, not bytes: each of these is two bytes long.
    for (count, accepted) in [(14, false), (15, true)] {
        assert_eq!(
            validate_new_password(&"é".repeat(count), super::MINIMUM_PASSWORD).is_ok(),
            accepted
        );
    }
}

#[test]
fn default_throttle_survives_restart_and_preserves_existing_sessions() {
    let temp = Temp::new();
    let path = temp.path("identity.db");
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    let user = auth
        .call(&args(&["auth.register", EMAIL, PASSWORD]))
        .unwrap();
    let login = args(&["auth.login", EMAIL, PASSWORD, "60"]);
    let session = auth.call(&login).unwrap();
    for _ in 0..5 {
        for address in ["jo@EXAMPLE.test", "unknown@example.test"] {
            assert_eq!(
                auth.call(&args(&["auth.login", address, "incorrect", "60"])),
                Err("credentials")
            );
        }
    }
    drop(auth);
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    assert_eq!(auth.call(&login), Err("credentials"));
    assert_eq!(
        auth.call(&args(&[
            "auth.login",
            "Unknown@example.test",
            PASSWORD,
            "60"
        ])),
        Err("credentials")
    );
    assert_eq!(auth.call(&args(&["auth.user", &session[1]])).unwrap(), user);
    let db = crate::identity::testing::raw(&path);
    let attempts: i64 = db
        .query_row(
            "SELECT count(*) FROM auth_attempts WHERE expires_at > unixepoch() + 30",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(attempts, 11); // One registration and two sets of five failures.
    db.execute("UPDATE auth_attempts SET expires_at=0", [])
        .unwrap();
    assert!(auth.call(&login).is_ok());
}

#[test]
fn concurrent_workers_share_the_last_slot_and_fail_closed_at_capacity() {
    use std::sync::{Arc, Barrier};
    let temp = Temp::new();
    let path = temp.path("identity.db");
    let open = || {
        Identity::open(
            &path,
            AuthThrottle {
                max_attempts: 1,
                window_seconds: 60,
            },
        )
        .unwrap()
    };
    let mut auth = open();
    let gate = Arc::new(Barrier::new(4));
    let workers: Vec<_> = (0..4)
        .map(|_| {
            let gate = gate.clone();
            let mut worker = open();
            thread::spawn(move || {
                gate.wait();
                worker.reserve_attempt("same-key", None).unwrap()
            })
        })
        .collect();
    let admitted = workers
        .into_iter()
        .filter_map(|t| t.join().unwrap())
        .count();
    assert_eq!(admitted, 1);

    auth.db
        .execute(
            "WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x+1<?1)
         INSERT INTO auth_attempts(digest,expires_at)
         SELECT 'other-'||x, unixepoch()+60 FROM n",
            [MAX_PENDING_ATTEMPTS],
        )
        .unwrap();
    assert_eq!(auth.reserve_attempt("new-key", None).unwrap(), None);
    auth.db
        .execute(
            "UPDATE auth_attempts SET expires_at=0 WHERE digest!='same-key'",
            [],
        )
        .unwrap();
    assert!(auth.reserve_attempt("new-key", None).unwrap().is_some());
    assert_eq!(auth.reserve_attempt("same-key", None).unwrap(), None);
    let rows: i64 = auth
        .db
        .query_row("SELECT count(*) FROM auth_attempts", [], |r| r.get(0))
        .unwrap();
    assert_eq!(rows, MAX_PENDING_ATTEMPTS - 2 * 128 + 1);
}

#[test]
fn argon2id_interop_and_profile_limits() {
    // PHP password_hash(PASSWORD_ARGON2ID, memory_cost=19456, time_cost=2, threads=1).
    let phc = "$argon2id$v=19$m=19456,t=2,p=1$NUsyVFl5dUE2SmNSLmZsSA$IYbGaQf9CRkVkU0uWUbB5ac8RSdQnM2gIPeiV364S+M";
    let verify = |password: &str, hash: &str| {
        crypto(&args(&["crypto.verifyPassword", password, hash])).unwrap()
    };
    assert_eq!(verify(PASSWORD, phc), ["1"]);
    assert_eq!(verify("incorrect", phc), ["0"]);
    for invalid in [
        "malformed".to_owned(),
        phc.replace("19456", "1000000000"),
        phc.replace("argon2id", "argon2i"),
        phc.replace("v=19", "v=16"),
        phc.replace("t=2", "t=1"),
        phc[..phc.len() - 3].to_owned(),
    ] {
        assert_eq!(verify(PASSWORD, &invalid), ["0"]);
    }
    let hash = || {
        crypto(&args(&["crypto.hashPassword", PASSWORD]))
            .unwrap()
            .remove(0)
    };
    let one = hash();
    assert!(one.starts_with("$argon2id$v=19$m=19456,t=2,p=1$"));
    assert_ne!(one, hash());
    assert_eq!(verify(PASSWORD, &one), ["1"]);
    assert_eq!(crypto(&args(&["crypto.hashPassword", ""])), Err("input"));
    assert_eq!(
        crypto(&args(&["crypto.sha256", "abc"])).unwrap(),
        ["ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"]
    );
    assert_eq!(
        crypto(&args(&["crypto.randomToken", "seed"])),
        Err("operation")
    );
}

#[test]
fn registration_login_revocation_and_expiry() {
    let temp = Temp::new();
    let path = temp.path("auth.db");
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    assert_eq!(auth.call(&args(&["crypto.randomToken"])), Err("operation"));
    let create = args(&["auth.register", EMAIL, PASSWORD]);
    let login = args(&["auth.login", EMAIL, PASSWORD, "60"]);
    let user = auth.call(&create).unwrap();
    assert_eq!(user[1], EMAIL);
    assert_eq!(
        auth.call(&args(&[
            "auth.register",
            "jo@EXAMPLE.test",
            "another passphrase"
        ])),
        Err("duplicate")
    );
    for fields in [
        ["auth.login", "other@example.test", PASSWORD, "60"],
        ["auth.login", EMAIL, "another passphrase", "60"],
    ] {
        assert_eq!(auth.call(&args(&fields)), Err("credentials"));
    }
    let first = auth.call(&login).unwrap();
    let second = auth.call(&login).unwrap();
    assert_eq!(first[0], user[0]);
    assert_ne!(first[1], second[1]);
    assert_eq!(first[1].len(), 64);
    assert!(first[1].bytes().all(|b| b.is_ascii_hexdigit()));
    drop(auth);

    let db = crate::identity::testing::raw(&path);
    let hash: String = db
        .query_row("SELECT password_hash FROM users", [], |r| r.get(0))
        .unwrap();
    assert!(hash.starts_with("$argon2id$"));
    let count: i64 = crate::identity::testing::count(&path, "sessions").unwrap_or_else(|| {
        db.query_row(
            "SELECT count(*) FROM sessions WHERE digest IN (?1,?2)",
            [digest(&first[1]), digest(&second[1])],
            |r| r.get(0),
        )
        .unwrap()
    });
    assert_eq!(count, 2);
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    let read = |token: &str| args(&["auth.user", token]);
    let logout = args(&["auth.logout", &first[1]]);
    assert_eq!(auth.call(&read(&first[1])).unwrap(), user);
    assert_eq!(auth.call(&read(&digest(&first[1]))), Err("missing"));
    assert_eq!(auth.call(&logout).unwrap(), ["1"]);
    assert_eq!(auth.call(&logout).unwrap(), ["0"]);
    assert_eq!(auth.call(&read(&first[1])), Err("missing"));
    assert_eq!(auth.call(&read(&second[1])).unwrap(), user);
    if !crate::identity::testing::sessions() {
        db.execute("UPDATE sessions SET expires_at=0", []).unwrap();
        assert_eq!(auth.call(&read(&second[1])), Err("missing"));
    }
    let expiring = auth
        .call(&args(&["auth.login", EMAIL, PASSWORD, "1"]))
        .unwrap();
    thread::sleep(Duration::from_millis(1100));
    assert_eq!(auth.call(&read(&expiring[1])), Err("missing"));
}

#[test]
fn reject_untrusted_fields_before_mutation() {
    let temp = Temp::new();
    let mut auth = Identity::open(&temp.path("id.db"), Default::default()).unwrap();
    for invalid in [
        "",
        "missing",
        "a..b@example.test",
        "a@a..com",
        "x@xn--a.test",
        "a@-bad.test",
        "me@t.1",
        "aé@b.com",
        "x\0y@example.test",
    ] {
        assert_eq!(
            auth.call(&args(&["auth.register", invalid, PASSWORD])),
            Err("input")
        );
    }
    for password in ["too short", &"x".repeat(1025)] {
        assert_eq!(
            auth.call(&args(&["auth.register", EMAIL, password])),
            Err("input")
        );
    }
    for ttl in ["0", "2592001", "-1", "01", "1.1", "9223372036854775808"] {
        assert_eq!(
            auth.call(&args(&["auth.login", EMAIL, PASSWORD, ttl])),
            Err("input")
        );
    }
    assert_eq!(
        auth.call(&args(&["auth.login", EMAIL, PASSWORD, "10", "override"])),
        Err("operation")
    );

    let mut jobs = Jobs::open(&temp.path("queue.db")).unwrap();
    for fields in [
        ["queue.enqueue", "bad--name", "data", "0", "1", ""],
        ["queue.enqueue", "work", &"é".repeat(32769), "0", "1", ""],
        ["queue.enqueue", "work", "data", "-1", "1", ""],
        ["queue.enqueue", "work", "data", "0", "101", ""],
        ["queue.enqueue", "work", "data", "0", "1", &"x".repeat(257)],
        ["queue.schedule", "work", "invalid task", "data", "5", "3"],
        [
            "queue.schedule",
            "work",
            "daily",
            &"é".repeat(32769),
            "5",
            "3",
        ],
        ["queue.schedule", "work", "daily", "data", "0", "1"],
        ["queue.schedule", "work", "daily", "data", "2592001", "1"],
        ["queue.schedule", "work", "daily", "data", "1", "101"],
    ] {
        assert_eq!(jobs.call(&args(&fields)), Err("input"));
    }
    for fields in [
        &["queue.failedIds", "work", "0", "101"][..],
        &["queue.failedIds", "work", "-1", "10"],
        &["queue.inspectFailed", "work", "0"],
        &["queue.retryFailed", "work", "01"],
        &["queue.forgetFailed", "bad--name", "1"],
        &["queue.pruneFailed", "bad--name", "1"],
        &["queue.pruneFailed", "work", "-1"],
        &["queue.pruneFailed", "work", "31536001"],
    ] {
        assert_eq!(jobs.call(&args(fields)), Err("input"));
    }
    assert_eq!(
        jobs.call(&args(&["queue.reserve", "work", "0"])),
        Err("input")
    );
    assert_eq!(
        jobs.call(&args(&["queue.reserve", "work", "10"])),
        Err("empty")
    );
}

#[test]
fn private_databases_cannot_alias() {
    // What keeps a file private.
    if crate::identity::testing::server().is_some() {
        return;
    }
    let temp = Temp::new();
    let path = temp.path("identity.db");
    assert!(Identity::open("relative", Default::default()).is_err());
    drop(Identity::open(&path, Default::default()).unwrap());
    assert!(Jobs::open(&path).is_err());
    let jobs = temp.path("jobs.db");
    drop(Jobs::open(&jobs).unwrap());
    assert!(Identity::open(&jobs, Default::default()).is_err());
    #[cfg(unix)]
    {
        use std::os::unix::fs::{PermissionsExt, symlink};
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let link = temp.path("link.db");
        symlink(&path, &link).unwrap();
        assert!(Identity::open(&link, Default::default()).is_err());
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(Identity::open(&path, Default::default()).is_err());
        fs::hard_link(&jobs, temp.path("alias.db")).unwrap();
        assert!(Jobs::open(&jobs).is_err());
    }
}

#[test]
fn claim_retry_and_ack_survive_restart() {
    let temp = Temp::new();
    let path = temp.path("jobs.db");
    let mut jobs = Jobs::open(&path).unwrap();
    let payload = "one\nline é";
    let enqueue = args(&["queue.enqueue", "letters", payload, "0", "3", "event-1"]);
    let id = jobs.call(&enqueue).unwrap();
    assert_eq!(jobs.call(&enqueue).unwrap(), id);
    assert_eq!(
        jobs.call(&args(&[
            "queue.enqueue",
            "letters",
            "different",
            "0",
            "3",
            "event-1"
        ])),
        Err("conflict")
    );
    drop(jobs);
    let mut jobs = Jobs::open(&path).unwrap();
    let claim = args(&["queue.reserve", "letters", "60"]);
    let first = jobs.call(&claim).unwrap();
    assert_eq!(first[..3], [id[0].as_str(), payload, "1"]);
    assert_eq!(jobs.call(&claim), Err("empty"));
    let ack = |lease: &str| args(&["queue.ack", &id[0], lease]);
    let retry = |lease: &str| args(&["queue.retry", &id[0], lease, "0"]);
    assert_eq!(jobs.call(&ack(&digest(&first[3]))).unwrap(), ["0"]);
    assert_eq!(jobs.call(&retry(&first[3])).unwrap(), ["1"]);
    let second = jobs.call(&claim).unwrap();
    assert_eq!(second[2], "2");
    assert_ne!(first[3], second[3]);
    assert_eq!(jobs.call(&ack(&first[3])).unwrap(), ["0"]);
    assert_eq!(jobs.call(&retry(&first[3])).unwrap(), ["0"]);
    drop(jobs);
    let mut jobs = Jobs::open(&path).unwrap();
    assert_eq!(jobs.call(&ack(&second[3])).unwrap(), ["1"]);
    assert_eq!(jobs.call(&ack(&second[3])).unwrap(), ["0"]);
    assert_eq!(jobs.call(&claim), Err("empty"));
    assert_ne!(jobs.call(&enqueue).unwrap(), id);
}

#[test]
fn delayed_jobs_and_expired_final_leases() {
    let temp = Temp::new();
    let mut jobs = Jobs::open(&temp.path("jobs.db")).unwrap();
    let claim = args(&["queue.reserve", "work", "2"]);
    let failed = args(&["queue.failed", "work"]);
    jobs.call(&args(&["queue.enqueue", "work", "delayed", "120", "1", ""]))
        .unwrap();
    assert_eq!(jobs.call(&claim), Err("empty"));
    for attempts in ["2", "1"] {
        jobs.call(&args(&["queue.enqueue", "work", "data", "0", attempts, ""]))
            .unwrap();
    }
    let first = jobs.call(&claim).unwrap();
    let last = jobs.call(&claim).unwrap();
    assert_ne!(first[0], last[0]);
    assert_eq!(jobs.call(&failed).unwrap(), ["0"]);
    thread::sleep(Duration::from_millis(2100));
    assert_eq!(
        jobs.call(&args(&["queue.ack", &first[0], &first[3]]))
            .unwrap(),
        ["0"]
    );
    assert_eq!(
        jobs.call(&args(&["queue.retry", &first[0], &first[3], "0"]))
            .unwrap(),
        ["0"]
    );
    assert_eq!(jobs.call(&failed).unwrap(), ["1"]);
    // Long, because this lease must not end before the retry on a slow machine.
    let again = jobs.call(&args(&["queue.reserve", "work", "60"])).unwrap();
    assert_eq!(again[0], first[0]);
    assert_ne!(again[3], first[3]);
    assert_eq!(
        jobs.call(&args(&["queue.retry", &again[0], &again[3], "10"]))
            .unwrap(),
        ["1"]
    );
    assert_eq!(jobs.call(&claim), Err("empty"));
    assert_eq!(jobs.call(&failed).unwrap(), ["2"]);
}

#[test]
fn concurrent_claims_return_one_owner() {
    let temp = Temp::new();
    let path = temp.path("jobs.db");
    let mut jobs = Jobs::open(&path).unwrap();
    jobs.call(&args(&["queue.enqueue", "work", "payload", "0", "3", ""]))
        .unwrap();
    let results = race(&path, &["queue.reserve", "work", "30"]);
    assert_eq!(results.iter().filter(|r| r.is_ok()).count(), 1);
    assert_eq!(results.iter().filter(|r| **r == Err("empty")).count(), 3);
}

fn race(path: &str, fields: &[&str]) -> Vec<Result<Vec<String>, &'static str>> {
    use std::sync::{Arc, Barrier};
    let gate = Arc::new(Barrier::new(4));
    let threads: Vec<_> = (0..4)
        .map(|_| {
            let gate = gate.clone();
            let mut worker = Jobs::open(path).unwrap();
            let request = args(fields);
            thread::spawn(move || {
                gate.wait();
                worker.call(&request)
            })
        })
        .collect();
    threads.into_iter().map(|t| t.join().unwrap()).collect()
}

#[test]
fn scheduled_jobs_do_not_overlap_and_retries_cannot_steal_a_lease() {
    let temp = Temp::new();
    let path = temp.path("schedule.db");
    let mut jobs = Jobs::open(&path).unwrap();
    let tick = ["queue.schedule", "mail", "daily", "payload", "3600", "1"];
    let results = race(&path, &tick);
    assert_eq!(results.iter().filter(|r| r.is_ok()).count(), 1);
    assert_eq!(results.iter().filter(|r| **r == Err("skipped")).count(), 3);
    let claim = args(&["queue.reserve", "mail", "60"]);
    let first = jobs.call(&claim).unwrap();
    let id = &first[0];
    let retry = ["queue.retryFailed", "mail", id];
    let inspect = args(&["queue.inspectFailed", "mail", id]);
    let stale = args(&["queue.ack", id, &first[3]]);
    // Move only the schedule deadline. Even when due, the task must wait
    // through an active lease, terminal failure and operator requeue.
    let db = rusqlite::Connection::open(&path).unwrap();
    db.execute("UPDATE schedules SET next_at=0", []).unwrap();
    assert_eq!(jobs.call(&args(&tick)), Err("skipped"));
    assert_eq!(jobs.call(&args(&retry)).unwrap(), ["0"]);
    assert_eq!(jobs.call(&inspect), Err("missing"));
    db.execute("UPDATE jobs SET available_at=0", []).unwrap();
    assert_eq!(jobs.call(&inspect).unwrap(), ["payload", "1"]);
    assert_eq!(jobs.call(&args(&tick)), Err("skipped"));
    let results: Vec<_> = race(&path, &retry)
        .into_iter()
        .map(Result::unwrap)
        .collect();
    assert_eq!(results.iter().filter(|r| r[0] == "1").count(), 1);
    assert_eq!(results.iter().filter(|r| r[0] == "0").count(), 3);
    assert_eq!(jobs.call(&args(&tick)), Err("skipped"));
    let second = jobs.call(&claim).unwrap();
    assert_eq!(second[0], *id);
    assert_ne!(second[3], first[3]);
    assert_eq!(jobs.call(&stale).unwrap(), ["0"]);
    assert_eq!(
        jobs.call(&args(&["queue.ack", id, &second[3]])).unwrap(),
        ["1"]
    );
    let next = jobs.call(&args(&tick)).unwrap();
    assert_ne!(next[0], *id);
    let fresh = jobs.call(&claim).unwrap();
    jobs.call(&args(&["queue.ack", &fresh[0], &fresh[3]]))
        .unwrap();
    drop(jobs);
    let mut jobs = Jobs::open(&path).unwrap();
    assert_eq!(jobs.call(&args(&tick)), Err("skipped"));
    assert_eq!(jobs.call(&claim), Err("empty"));
}

// RFC 4231 cases 1 to 4, 6 and 7. Binary keys and data bypass the text protocol.
#[test]
fn hmac_sha256_matches_rfc_4231() {
    let long_key = [0xaa; 131];
    let case4: Vec<u8> = (1..=25).collect();
    for (key, message, expected) in [
        (
            &[0x0b; 20][..],
            &b"Hi There"[..],
            "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7",
        ),
        (
            b"Jefe",
            b"what do ya want for nothing?",
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843",
        ),
        (
            &[0xaa; 20],
            &[0xdd; 50],
            "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe",
        ),
        (
            &case4,
            &[0xcd; 50],
            "82558a389a443c0ea4cc819899f2083a85f0faa3e578f8077a2e3ff46729665b",
        ),
        (
            &long_key,
            b"Test Using Larger Than Block-Size Key - Hash Key First",
            "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54",
        ),
        (
            &long_key,
            b"This is a test using a larger than block-size key and a larger than block-size data. The key needs to be hashed before being used by the HMAC algorithm.",
            "9b09ffa71b942fcb27635fbcd5b0e944bfdc63644f0713938a7f51535c3a35e2",
        ),
    ] {
        assert_eq!(sign(key, message).unwrap(), expected);
        assert_eq!(verify_mac(key, message, expected), Ok(true));
    }
}

#[test]
fn hmac_sha256_rejects_bad_input() {
    let mac = crypto(&args(&["crypto.hmacSha256", "Jefe", "data"])).unwrap()[0].clone();
    let verify = |key: &str, message: &str, mac: &str| {
        crypto(&args(&["crypto.verifyHmacSha256", key, message, mac]))
    };
    assert_eq!(verify("Jefe", "data", &mac).unwrap(), ["1"]);
    let flipped = format!(
        "{}{}",
        &mac[..63],
        if mac.ends_with('0') { '1' } else { '0' }
    );
    for bad in [
        "",
        &mac[..62],
        &mac[..63],
        &flipped,
        &mac.to_ascii_uppercase(),
        &format!("{mac}00"),
        &"g".repeat(64),
        &"é".repeat(32),
    ] {
        assert_eq!(verify("Jefe", "data", bad).unwrap(), ["0"]);
    }
    assert_eq!(verify("other", "data", &mac).unwrap(), ["0"]);
    assert_eq!(verify("Jefe", "other", &mac).unwrap(), ["0"]);

    let key = "k".repeat(MAX_MAC_KEY);
    let message = "m".repeat(MAX_MAC_MESSAGE);
    assert!(crypto(&args(&["crypto.hmacSha256", &key, &message])).is_ok());
    assert!(crypto(&args(&["crypto.hmacSha256", "Jefe", ""])).is_ok());
    for (key, message) in [
        ("", "data"),
        (&*"k".repeat(MAX_MAC_KEY + 1), "data"),
        ("Jefe", &*"m".repeat(MAX_MAC_MESSAGE + 1)),
    ] {
        assert_eq!(
            crypto(&args(&["crypto.hmacSha256", key, message])),
            Err("input")
        );
        assert_eq!(verify(key, message, &mac), Err("input"));
    }
    assert_eq!(
        crypto(&args(&["crypto.hmacSha256", "Jefe"])),
        Err("operation")
    );
}

fn b64(hex: &str) -> String {
    let bytes: Vec<u8> = (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
        .collect();
    base64::engine::general_purpose::STANDARD.encode(bytes)
}

// RFC 8032 section 7.1 tests 1 and 2: the only vectors with text messages.
const VECTORS: [(&str, &str, &str, &str); 2] = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "r",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
];

fn ssh_line(public_hex: &str, comment: &str) -> String {
    let blob = format!("0000000b7373682d6564323535313900000020{public_hex}");
    format!("ssh-ed25519 {}{comment}", b64(&blob))
}

#[test]
fn ed25519_matches_rfc_8032_with_text_messages() {
    for (seed, public, message, signature) in VECTORS {
        let (private, key, signature) = (b64(seed), b64(public), b64(signature));
        assert_eq!(
            crypto(&args(&["crypto.signEd25519", &private, message])).unwrap(),
            std::slice::from_ref(&signature)
        );
        for key in [
            key.clone(),
            ssh_line(public, ""),
            ssh_line(public, " relay@example.test"),
        ] {
            assert_eq!(
                crypto(&args(&["crypto.verifyEd25519", &key, message, &signature])).unwrap(),
                ["1"]
            );
        }
    }
}

#[test]
fn ed25519_changed_message_key_or_signature_is_false() {
    let (_, public, message, signature) = VECTORS[1];
    let (key, signature) = (b64(public), b64(signature));
    let verify = |key: &str, message: &str, signature: &str| {
        crypto(&args(&["crypto.verifyEd25519", key, message, signature]))
    };
    assert_eq!(verify(&key, message, &signature).unwrap(), ["1"]);
    assert_eq!(verify(&key, "s", &signature).unwrap(), ["0"]);
    assert_eq!(verify(&key, "", &signature).unwrap(), ["0"]);
    assert_eq!(verify(&key, "rr", &signature).unwrap(), ["0"]);
    assert_eq!(
        verify(&b64(VECTORS[0].1), message, &signature).unwrap(),
        ["0"]
    );
    // Flip each bit of one byte in every region of the signature.
    let raw = base64::engine::general_purpose::STANDARD
        .decode(&signature)
        .unwrap();
    for index in [0, 31, 32, 63] {
        let mut bad = raw.clone();
        bad[index] ^= 1;
        let bad = base64::engine::general_purpose::STANDARD.encode(bad);
        assert_eq!(verify(&key, message, &bad).unwrap(), ["0"]);
    }
    // A signature of the wrong shape is false, never an error.
    let long = format!("{signature}AAAA");
    for bad in [
        "",
        "AAAA",
        &signature[..80],
        &long,
        &"é".repeat(64),
        &signature.replace('=', ""),
    ] {
        assert_eq!(verify(&key, message, bad).unwrap(), ["0"]);
    }
    // Changing one bit of the key changes the answer.
    let mut raw = base64::engine::general_purpose::STANDARD
        .decode(&key)
        .unwrap();
    raw[0] ^= 1;
    let other = base64::engine::general_purpose::STANDARD.encode(raw);
    assert_eq!(verify(&other, message, &signature).unwrap(), ["0"]);
}

#[test]
fn ed25519_malformed_or_foreign_keys_are_refused_without_echo() {
    let (_, public, _, signature) = VECTORS[1];
    let signature = b64(signature);
    let rsa = format!("ssh-rsa {}", b64("000000077373682d727361"));
    let wrong_type = format!(
        "ssh-ed25519 {}",
        b64(&format!("0000000b7373682d6564323535313800000020{public}"))
    );
    let short_key = format!(
        "ssh-ed25519 {}",
        b64(&format!(
            "0000000b7373682d6564323535313900000010{}",
            &public[..32]
        ))
    );
    let trailing = format!(
        "ssh-ed25519 {}",
        b64(&format!("0000000b7373682d6564323535313900000020{public}00"))
    );
    let oversized = format!("ssh-ed25519 {}", "A".repeat(2000));
    let secret = "SECRETSECRETSECRETSECRETSECRETSECRETSECRET!";
    for key in [
        "",
        secret,
        &b64(&public[..62]),
        &b64(&format!("{public}00")),
        &b64(public).replace('=', ""),
        &b64(public).to_ascii_uppercase(),
        &format!(" {}", b64(public)),
        &rsa,
        &wrong_type,
        &short_key,
        &trailing,
        &oversized,
        "ssh-ed25519 ",
        "ssh-ed25519",
        "ecdsa-sha2-nistp256 AAAA",
    ] {
        let result = crypto(&args(&["crypto.verifyEd25519", key, "r", &signature]));
        assert_eq!(result, Err("input"));
    }
    let too_long = "m".repeat(MAX_MAC_MESSAGE + 1);
    assert_eq!(
        crypto(&args(&[
            "crypto.verifyEd25519",
            &b64(public),
            &too_long,
            &signature
        ])),
        Err("input")
    );
    assert_eq!(
        crypto(&args(&["crypto.verifyEd25519", &b64(public), "r"])),
        Err("operation")
    );
}

#[test]
fn ed25519_sign_refuses_bad_private_keys_with_a_fixed_code() {
    let good = b64(VECTORS[1].0);
    assert!(
        crypto(&args(&[
            "crypto.signEd25519",
            &good,
            &"m".repeat(MAX_MAC_MESSAGE)
        ]))
        .is_ok()
    );
    for bad in [
        "",
        "AAAA",
        &b64(&VECTORS[1].0[..62]),
        &b64(&format!("{}00", VECTORS[1].0)),
        &good.replace('=', ""),
        "not base64 at all, but long enough to look like a secret....",
    ] {
        let result = crypto(&args(&["crypto.signEd25519", bad, "r"]));
        assert_eq!(result, Err("input"));
    }
    assert_eq!(
        crypto(&args(&[
            "crypto.signEd25519",
            &good,
            &"m".repeat(MAX_MAC_MESSAGE + 1)
        ])),
        Err("input")
    );
}

#[test]
fn ed25519_key_pairs_are_fresh_and_sign_what_they_verify() {
    let first = crypto(&args(&["crypto.ed25519KeyPair"])).unwrap();
    let second = crypto(&args(&["crypto.ed25519KeyPair"])).unwrap();
    assert_eq!(first.len(), 2);
    assert_ne!(first[0], second[0]);
    assert_ne!(first[1], second[1]);
    for pair in [&first, &second] {
        assert_eq!(pair[0].len(), 44);
        assert_eq!(pair[1].len(), 44);
        let signature = crypto(&args(&["crypto.signEd25519", &pair[1], "hello 雪"])).unwrap();
        let verify = |key: &str, message: &str| {
            crypto(&args(&[
                "crypto.verifyEd25519",
                key,
                message,
                &signature[0],
            ]))
            .unwrap()
        };
        assert_eq!(verify(&pair[0], "hello 雪"), ["1"]);
        assert_eq!(verify(&pair[0], "hello 雪!"), ["0"]);
        assert_eq!(verify(&first[0], "hello 雪") == ["1"], pair[0] == first[0]);
    }
    assert_eq!(
        crypto(&args(&["crypto.ed25519KeyPair", "extra"])),
        Err("operation")
    );
}

// Python (tools-free integer maths) enumerated the eight points of order dividing 8
// by multiplying curve points by the group order, then every canonical, non-canonical
// and sign-bit encoding of them.
const SMALL_ORDER_HEX: [&str; 14] = [
    "0000000000000000000000000000000000000000000000000000000000000000",
    "0100000000000000000000000000000000000000000000000000000000000000",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05",
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "0000000000000000000000000000000000000000000000000000000000000080",
    "0100000000000000000000000000000000000000000000000000000000000080",
    "26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc85",
    "c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac03fa",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
];

#[test]
fn ed25519_small_order_keys_are_refused_like_malformed_keys() {
    let (_, public, _, signature) = VECTORS[1];
    let signature = b64(signature);
    for hex in SMALL_ORDER_HEX {
        let raw = b64(hex);
        for key in [raw.clone(), ssh_line(hex, ""), ssh_line(hex, " c")] {
            assert_eq!(
                crypto(&args(&["crypto.verifyEd25519", &key, "r", &signature])),
                Err("input")
            );
        }
    }
    // The identity-point forgery from the review: key and R are the identity, S is zero.
    let forged = b64(&format!("01{}", "00".repeat(63)));
    for message in ["", "r", "anything"] {
        assert_eq!(
            crypto(&args(&[
                "crypto.verifyEd25519",
                &b64(SMALL_ORDER_HEX[1]),
                message,
                &forged
            ])),
            Err("input")
        );
    }
    // A sound key is untouched by the check.
    assert!(
        crypto(&args(&[
            "crypto.verifyEd25519",
            &b64(public),
            "r",
            &signature
        ]))
        .is_ok()
    );
}

#[test]
fn ed25519_small_order_r_is_not_a_valid_signature() {
    let key = b64(VECTORS[1].1);
    for hex in SMALL_ORDER_HEX {
        let forged = b64(&format!("{hex}{}", "00".repeat(32)));
        assert_eq!(
            crypto(&args(&["crypto.verifyEd25519", &key, "r", &forged])).unwrap(),
            ["0"]
        );
    }
}

#[test]
fn ed25519_fresh_key_pair_signs_and_verifies() {
    let pair = crypto(&args(&["crypto.ed25519KeyPair"])).unwrap();
    let signature = crypto(&args(&["crypto.signEd25519", &pair[1], "hello"])).unwrap();
    assert_eq!(
        crypto(&args(&[
            "crypto.verifyEd25519",
            &pair[0],
            "hello",
            &signature[0]
        ]))
        .unwrap(),
        ["1"]
    );
    assert_eq!(
        crypto(&args(&[
            "crypto.verifyEd25519",
            &pair[0],
            "hellO",
            &signature[0]
        ]))
        .unwrap(),
        ["0"]
    );
}

#[test]
fn the_accounts_have_their_own_settings_and_role() {
    let open = |text: &str| crate::Services::open(serde_json::from_str(text).unwrap()).err();
    let accounts = "postgresql://u:one@127.0.0.1:9/app";
    for text in [
        r#"{"identityCa":"/ca.pem"}"#.to_owned(),
        r#"{"identityName":"shop"}"#.to_owned(),
        r#"{"identity":"/srv/accounts.sqlite","identityName":"shop"}"#.to_owned(),
        r#"{"identity":"/srv/accounts.sqlite","identityCa":"/ca.pem"}"#.to_owned(),
        // The same role in the same database, written in another way.
        format!(
            r#"{{"identity":"{accounts}","database":"postgres://u:two@127.0.0.1:9/app?sslmode=disable"}}"#
        ),
        // Another host has to prove who it is.
        r#"{"identity":"postgresql://u:p@db.example.org/app"}"#.to_owned(),
        r#"{"identitySessions":"redis://127.0.0.1:9"}"#.to_owned(),
        r#"{"identity":"/srv/accounts.sqlite","identitySessionsCa":"/ca.pem"}"#.to_owned(),
        // A script of the application would reach the sessions.
        r#"{"identity":"/srv/accounts.sqlite","identitySessions":"redis://a:b@127.0.0.1:9/1",
            "redis":{"url":"redis://127.0.0.1:9","scripts":true}}"#
            .to_owned(),
    ] {
        assert_eq!(open(&text), Some("configuration"), "{text}");
    }
    let alone = format!(r#"{{"identity":"{accounts}"}}"#);
    assert_eq!(open(&alone), Some("unavailable"));
}

#[test]
fn workers_that_start_at_once_share_one_store_and_leave_other_tables_alone() {
    let Some(url) = super::testing::server() else {
        return;
    };
    let temp = Temp::new();
    let path = temp.path("identity.db");
    thread::scope(|scope| {
        for _ in 0..8 {
            scope.spawn(|| drop(Identity::open(&path, Default::default()).unwrap()));
        }
    });
    // A schema with tables of somebody else is refused, not built over.
    let name = &token().unwrap()[..24];
    let (mut client, driver) = (
        postgres::Client::connect(&url, postgres::NoTls).unwrap(),
        format!("kscript_identity_{name}"),
    );
    client
        .batch_execute(&format!(
            "CREATE SCHEMA {driver}; CREATE TABLE {driver}.users (id int)"
        ))
        .unwrap();
    let place = super::Place {
        url,
        name: Some(name.to_owned()),
        ..Default::default()
    };
    assert_eq!(
        Identity::open_at(place, Default::default()).err(),
        Some("storage")
    );
}

#[test]
fn a_server_store_of_an_earlier_version_gains_the_new_columns() {
    if super::testing::server().is_none() {
        return;
    }
    let temp = Temp::new();
    let path = temp.path("identity.db");
    let place = super::testing::place(&path);
    let earlier = super::db::Server {
        url: &place.url,
        ca: None,
        name: place.name.as_deref(),
        private: false,
        steps: &super::schema::STEPS[..1],
    };
    drop(super::db::Db::server(&earlier).unwrap());
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    auth.call(&args(&["auth.register", EMAIL, PASSWORD]))
        .unwrap();
    auth.call(&args(&["auth.login", EMAIL, PASSWORD, "60"]))
        .unwrap();
}

#[test]
fn a_session_server_that_hangs_stops_no_write_of_anybody() {
    use std::time::Instant;
    // It takes a connection and never says a word.
    let hanging = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let temp = Temp::new();
    let path = temp.path("identity.db");
    let mut others = Identity::open(&path, Default::default()).unwrap();
    others
        .call(&args(&["auth.register", EMAIL, PASSWORD]))
        .unwrap();
    let mut place = super::testing::place(&path);
    place.sessions = Some(format!("redis://{}", hanging.local_addr().unwrap()));
    let mut auth = Identity::open_at(place, Default::default()).unwrap();
    let signing = thread::spawn(move || {
        let login = args(&["auth.login", EMAIL, PASSWORD, "60"]);
        auth.call(&login)
    });
    // Long enough for the sign-in to be waiting for its session.
    thread::sleep(Duration::from_millis(1500));
    let start = Instant::now();
    others
        .call(&args(&["auth.register", "sam@example.test", PASSWORD]))
        .unwrap();
    assert!(
        start.elapsed() < Duration::from_secs(2),
        "{:?}",
        start.elapsed()
    );
    assert_eq!(signing.join().unwrap(), Err("storage"));
}

#[cfg(test)]
#[path = "kept_sessions.rs"]
mod kept_sessions;
