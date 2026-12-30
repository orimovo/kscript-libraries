//! Accounts, mailed codes and the powers of an application, on the provider's
//! own frames. Run with
//! cargo test --locked --manifest-path services/Cargo.toml accounts_tests
use super::{
    Access, Identity, Lifetimes, MailSettings, SERVE_WORKERS, cores, digest, hash_password, token,
    turns,
};
use crate::{
    mail::{self, Mailer},
    state::State,
};
use crate::identity::db::params;
use serde_json::{Value, json};
use std::{
    fs,
    io::{Read, Write},
    net::TcpListener,
    path::{Path, PathBuf},
    sync::{Arc, LazyLock, mpsc},
    thread,
    time::{Duration, Instant},
};

const JO: &str = "Jo@example.test";
const ALEX: &str = "alex@example.test";
const FIELDS: [&str; 6] = [
    "email",
    "name",
    "facts",
    "createdAt",
    "updatedAt",
    "verifiedAt",
];
const ALL: [&str; 4] = ["read", "signIn", "manage", "import"];

/// The made-up passwords of these tests. They sit in a file, where the code
/// scan does not take them for passwords of the provider.
static PHRASES: LazyLock<Value> = LazyLock::new(|| {
    let folder = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/identity");
    serde_json::from_slice(&fs::read(folder.join("phrases.json")).unwrap()).unwrap()
});

fn phrase() -> &'static str {
    PHRASES["first"].as_str().unwrap()
}

fn other_phrase() -> &'static str {
    PHRASES["other"].as_str().unwrap()
}

fn short_phrase() -> &'static str {
    PHRASES["short"].as_str().unwrap()
}

struct Store {
    root: PathBuf,
    key: String,
}

fn private(path: &Path) {
    let builder = &mut fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.create(path).unwrap();
}

impl Store {
    fn new() -> Self {
        let root = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(token().unwrap());
        private(&root);
        private(&root.join("outbox"));
        Self {
            root,
            key: token().unwrap(),
        }
    }

    fn file(&self) -> PathBuf {
        self.root.join("identity.sqlite")
    }

    fn outbox(&self) -> PathBuf {
        self.root.join("outbox")
    }

    fn plain(&self) -> Identity {
        Identity::open(self.file().to_str().unwrap(), Default::default()).unwrap()
    }

    fn open(&self, allow: &[&str], mail: Value) -> Result<Identity, &'static str> {
        self.open_with(allow, mail, None)
    }

    fn open_with(
        &self,
        allow: &[&str],
        mail: Value,
        mailer: Option<Arc<Mailer>>,
    ) -> Result<Identity, &'static str> {
        let access: Access = serde_json::from_value(json!({
            "keyDigest": digest(&self.key), "allow": allow, "fields": FIELDS
        }))
        .unwrap();
        self.plain()
            .with_recovery_outbox(self.outbox().to_str())?
            .with_accounts(
                Some(access),
                Some((
                    serde_json::from_value::<MailSettings>(mail).map_err(|_| "json")?,
                    mailer,
                )),
                None,
            )
    }

    /// Every power, and mail that stays in the outbox.
    fn all(&self) -> Identity {
        self.open(&ALL, mail()).unwrap()
    }

    fn sql(&self, sql: &str) {
        let db = crate::identity::testing::raw(self.file());
        db.batch(sql).unwrap();
    }

    fn count(&self, table: &str) -> i64 {
        if let Some(found) = crate::identity::testing::count(self.file(), table) {
            return found;
        }
        crate::identity::testing::raw(self.file())
            .query_row(&format!("SELECT count(*) FROM {table}"), [], |r| r.get(0))
            .unwrap()
    }

    /// Reads the messages of one kind and takes them out.
    fn mails(&self, kind: &str) -> Vec<Value> {
        let mut found = vec![];
        for entry in fs::read_dir(self.outbox()).unwrap() {
            let path = entry.unwrap().path();
            let message: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
            if message["kind"] == kind {
                fs::remove_file(path).unwrap();
                found.push(message);
            }
        }
        found
    }

    fn code(&self, kind: &str) -> String {
        let mails = self.mails(kind);
        assert_eq!(mails.len(), 1, "{kind}");
        mails[0]["code"].as_str().unwrap().to_owned()
    }

    fn files(&self) -> usize {
        fs::read_dir(self.outbox()).unwrap().count()
    }
}

impl Drop for Store {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn mail() -> Value {
    json!({"site": "https://shop.example", "from": "accounts@shop.example"})
}

fn call(auth: &mut Identity, fields: &[&str]) -> Result<Vec<String>, &'static str> {
    let fields: Vec<String> = fields.iter().map(|s| s.to_string()).collect();
    auth.call(&fields)
}

/// A page visit without a cookie: the secret and the proof for its forms.
fn guest(auth: &mut Identity) -> (String, String) {
    let values = call(auth, &["auth.beginBrowser"]).unwrap();
    (values[0].clone(), values[2].clone())
}

fn post(
    auth: &mut Identity,
    op: &str,
    session: &(String, String),
    args: &[&str],
) -> Result<Vec<String>, &'static str> {
    call(auth, &[&[op, &session.0, &session.1], args].concat())
}

fn signed(auth: &mut Identity, secret: &str) -> (String, String) {
    let values = call(auth, &["auth.browser", secret, "v2"]).unwrap();
    assert_eq!(values.len(), 9);
    (secret.to_owned(), values[0].clone())
}

fn sign_in(auth: &mut Identity, email: &str, password: &str, idle: &str) -> (String, String) {
    let session = guest(auth);
    let args = [email, password, "3600", idle];
    let values = post(auth, "auth.browserLogin", &session, &args).unwrap();
    signed(auth, &values[0])
}

fn register(auth: &mut Identity, email: &str) -> Vec<String> {
    call(auth, &["auth.register", email, phrase(), "", "{}"]).unwrap()
}

#[test]
fn a_file_of_the_released_provider_keeps_its_accounts_and_credentials() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    // A store on a server starts empty, so there is no older one.
    if crate::identity::testing::server().is_some() {
        return;
    }
    let store = Store::new();
    let known: Value = serde_json::from_str(include_str!("fixtures/identity/rc16.json")).unwrap();
    let text = |name: &str| known[name].as_str().unwrap().to_owned();
    let row = |name: &str| -> Vec<String> { serde_json::from_value(known[name].clone()).unwrap() };
    fs::write(
        store.file(),
        include_bytes!("fixtures/identity/rc16.sqlite"),
    )
    .unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(store.file(), fs::Permissions::from_mode(0o600)).unwrap();
    }
    // The file is older than its sessions may be. Move only their ends.
    store.sql(
        "UPDATE sessions SET expires_at=unixepoch()+600;
         UPDATE browsers SET expires_at=unixepoch()+600;
         UPDATE password_resets SET expires_at=unixepoch()+600;",
    );
    let hashes = || -> Vec<String> {
        crate::identity::testing::raw(store.file())
            .query("SELECT id||address||subject||password_hash FROM users ORDER BY id", [])
            .unwrap()
            .iter()
            .map(|row| row.get(0).unwrap())
            .collect()
    };
    let before = hashes();
    for _ in 0..2 {
        // Opening it again changes nothing either.
        let mut auth = store.all();
        assert_eq!(hashes(), before);
        // An older library reads what it always read.
        assert_eq!(
            call(&mut auth, &["auth.user", &text("bearer")]).unwrap(),
            row("jo")
        );
        let view = call(&mut auth, &["auth.browser", &text("browser")]).unwrap();
        assert_eq!(view[1..], row("jo"));
        assert_eq!(
            call(&mut auth, &["auth.browser", &text("guest")])
                .unwrap()
                .len(),
            1
        );
    }
    let mut auth = store.all();
    let full = call(&mut auth, &["auth.user", &text("bearer"), "v2"]).unwrap();
    // Nobody knows when it was made, and nobody has confirmed the address.
    assert_eq!(full[..3], row("jo"));
    assert_eq!(full[3..], ["", "{}", "", "", ""]);
    for email in [JO, ALEX] {
        assert!(call(&mut auth, &["auth.login", email, phrase(), "60"]).is_ok());
    }
    let session = (text("guest"), super::csrf(&text("guest")));
    post(
        &mut auth,
        "auth.resetPassword",
        &session,
        &[&text("reset"), other_phrase()],
    )
    .unwrap();
    assert!(call(&mut auth, &["auth.login", ALEX, other_phrase(), "60"]).is_ok());
    let session = (text("browser"), super::csrf(&text("browser")));
    let next = post(&mut auth, "auth.browserRotate", &session, &[]).unwrap();
    assert!(call(&mut auth, &["auth.browser", &next[0]]).is_ok());
}

#[test]
fn an_account_keeps_a_name_and_facts() {
    let store = Store::new();
    let mut auth = store.plain();
    let facts = r#"{"plan":"free","city":"Örebro"}"#;
    let made = call(&mut auth, &["auth.register", JO, phrase(), "Jo", facts]).unwrap();
    assert_eq!(made[3], "Jo");
    assert_eq!(made[4], r#"{"city":"Örebro","plan":"free"}"#);
    assert!(made[5].parse::<i64>().unwrap() > 1_700_000_000_000 && made[5] == made[6]);
    assert_eq!(made[7], "");
    let login = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.user", &login[1], "v2"]).unwrap(),
        made
    );
    let session = sign_in(&mut auth, JO, phrase(), "");
    for op in ["auth.browser", "auth.browserPost"] {
        let fields: &[&str] = if op == "auth.browser" {
            &[op, &session.0, "v2"]
        } else {
            &[op, &session.0, &session.1, "v2"]
        };
        assert_eq!(call(&mut auth, fields).unwrap()[1..], made);
    }
    store.sql("UPDATE users SET updated_at=5");
    post(&mut auth, "auth.update", &session, &["name", "Jo B"]).unwrap();
    let now = call(&mut auth, &["auth.user", &login[1], "v2"]).unwrap();
    assert_eq!(
        (now[3].as_str(), &now[4], &now[5]),
        ("Jo B", &made[4], &made[5])
    );
    assert!(now[6].parse::<i64>().unwrap() > 1_700_000_000_000);
    post(
        &mut auth,
        "auth.update",
        &session,
        &["facts", r#"{"plan":"pro"}"#],
    )
    .unwrap();
    let now = call(&mut auth, &["auth.user", &login[1], "v2"]).unwrap();
    assert_eq!(
        (now[3].as_str(), now[4].as_str()),
        ("Jo B", r#"{"plan":"pro"}"#)
    );

    let many = |n: usize, len: usize| {
        let facts: serde_json::Map<_, _> = (0..n)
            .map(|i| (format!("k{i}"), json!("x".repeat(len))))
            .collect();
        Value::Object(facts).to_string()
    };
    for ok in [many(16, 100), many(1, 1024)] {
        post(&mut auth, "auth.update", &session, &["facts", &ok]).unwrap();
    }
    let long = format!(r#"{{"{}":"x"}}"#, "k".repeat(33));
    for bad in [
        many(17, 1),
        many(1, 1025),
        many(16, 1024),
        long,
        r#"{"Plan":"x"}"#.into(),
        r#"{"":"x"}"#.into(),
        r#"{"plan":1}"#.into(),
        r#"{"plan":null}"#.into(),
        "[]".into(),
        "{".into(),
    ] {
        assert_eq!(
            post(&mut auth, "auth.update", &session, &["facts", &bad]),
            Err("input")
        );
        assert_eq!(
            call(&mut auth, &["auth.register", ALEX, phrase(), "", &bad]),
            Err("input")
        );
    }
    for name in ["x".repeat(201), "a\nb".into()] {
        assert_eq!(
            post(&mut auth, "auth.update", &session, &["name", &name]),
            Err("input")
        );
    }
    let visitor = guest(&mut auth);
    assert_eq!(
        post(&mut auth, "auth.update", &visitor, &["name", "Mallory"]),
        Err("credentials")
    );
    // A duplicate sign-up answers as a new one and stores nothing.
    let args = [JO, other_phrase(), "Mallory", "{}"];
    assert_eq!(
        post(&mut auth, "auth.browserRegister", &visitor, &args),
        Ok(vec![])
    );
    assert_eq!(
        call(&mut auth, &["auth.user", &login[1], "v2"]).unwrap()[3],
        "Jo B"
    );
    assert_eq!(store.count("users"), 1);
}

#[test]
fn a_session_ends_after_a_quiet_time_and_at_its_fixed_end() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "300");
    let seen = || -> f64 {
        crate::identity::testing::raw(store.file())
            .query_row(
                "SELECT unixepoch('subsec')-seen_at FROM browsers",
                [],
                |r| r.get(0),
            )
            .unwrap()
    };
    // A visit is written down at most once a minute.
    store.sql("UPDATE browsers SET seen_at=seen_at-50");
    signed(&mut auth, &session.0);
    assert!(seen() > 45.0);
    store.sql("UPDATE browsers SET seen_at=seen_at-200");
    signed(&mut auth, &session.0);
    assert!(seen() < 45.0);
    // The new secret of a rotated session has the same limits.
    let next = post(&mut auth, "auth.browserRotate", &session, &[]).unwrap();
    let session = signed(&mut auth, &next[0]);
    store.sql("UPDATE browsers SET seen_at=seen_at-301");
    for op in ["auth.browserRotate", "auth.browserLogout"] {
        assert_eq!(post(&mut auth, op, &session, &[]), Err("credentials"));
    }
    let args = [phrase(), other_phrase()];
    assert_eq!(
        post(&mut auth, "auth.changePassword", &session, &args),
        Err("credentials")
    );
    assert_eq!(store.count("browsers"), 1);
    assert_eq!(
        call(&mut auth, &["auth.browser", &session.0]),
        Err("credentials")
    );
    assert_eq!(store.count("browsers"), 0);

    // Use never stretches a session past its fixed end.
    let session = sign_in(&mut auth, JO, phrase(), "300");
    store.sql("UPDATE browsers SET expires_at=unixepoch()-1");
    assert_eq!(
        call(&mut auth, &["auth.browser", &session.0]),
        Err("credentials")
    );
    // Without a quiet limit a session is never written to.
    let session = sign_in(&mut auth, JO, phrase(), "");
    signed(&mut auth, &session.0);
    let quiet: bool = crate::identity::testing::raw(store.file())
        .query_row("SELECT seen_at IS NULL FROM browsers", [], |r| r.get(0))
        .unwrap();
    assert!(quiet);
    for idle in ["299", "3601", "0", "x"] {
        let visitor = guest(&mut auth);
        let args = [JO, phrase(), "3600", idle];
        assert_eq!(
            post(&mut auth, "auth.browserLogin", &visitor, &args),
            Err("input")
        );
    }
}

#[test]
fn signing_out_everywhere_ends_every_session_of_one_person() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    register(&mut auth, ALEX);
    let one = sign_in(&mut auth, JO, phrase(), "");
    let two = sign_in(&mut auth, JO, phrase(), "");
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    let bearer = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    assert_eq!(
        post(&mut auth, "auth.browserLogout", &visitor, &["everywhere"]),
        Err("credentials")
    );
    assert_eq!(
        call(
            &mut auth,
            &["auth.browserLogout", &one.0, &two.1, "everywhere"]
        ),
        Err("credentials")
    );
    post(&mut auth, "auth.browserLogout", &one, &["everywhere"]).unwrap();
    for secret in [&one.0, &two.0] {
        assert_eq!(
            call(&mut auth, &["auth.browser", secret]),
            Err("credentials")
        );
    }
    assert_eq!(call(&mut auth, &["auth.user", &bearer[1]]), Err("missing"));
    assert_eq!((store.count("codes"), store.files()), (0, 0));
    signed(&mut auth, &alex.0);
}

#[test]
fn powers_over_accounts_need_the_key_and_the_operator() {
    let store = Store::new();
    let key = store.key.clone();
    let mut auth = store.plain();
    let user = register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    let id = user[0].as_str();
    let subject = user[2].as_str();
    let frames: Vec<(&str, Vec<&str>)> = vec![
        ("read", vec!["find", id]),
        ("read", vec!["findAddress", JO]),
        ("read", vec!["findSubject", subject]),
        ("read", vec!["count"]),
        ("read", vec!["list", "0", "10"]),
        ("signIn", vec!["login", "", id, "60", ""]),
        ("manage", vec!["create", ALEX, phrase(), "", "{}", "0"]),
        ("manage", vec!["update", id, "name", "Mallory"]),
        ("manage", vec!["setAddress", id, "mallory@example.test"]),
        ("manage", vec!["setPassword", id, other_phrase()]),
        ("manage", vec!["markVerified", id]),
        ("manage", vec!["signOut", id]),
        ("manage", vec!["delete", id]),
        (
            "import",
            vec!["import", "sam@example.test", "", "", "{}", "", ""],
        ),
    ];
    let state = || -> Vec<String> {
        crate::identity::testing::raw(store.file())
            .query(
                "SELECT address||password_hash||name||facts||coalesce(CAST(verified_at AS TEXT),'') FROM users
                 UNION ALL SELECT digest FROM browsers",
                [],
            )
            .unwrap()
            .iter()
            .map(|row| row.get(0).unwrap())
            .collect()
    };
    let before = state();
    let frame = |key: &str, args: &[&str]| -> Vec<String> {
        [
            &[format!("auth.accounts.{}", args[0]), key.to_owned()][..],
            &args[1..].iter().map(|s| s.to_string()).collect::<Vec<_>>(),
        ]
        .concat()
    };
    for (power, args) in &frames {
        // No `accounts` in the configuration.
        assert_eq!(auth.call(&frame(&key, args)), Err("denied"));
        let others: Vec<&str> = ALL.into_iter().filter(|p| p != power).collect();
        let mut others = store.open(&others, mail()).unwrap();
        assert_eq!(others.call(&frame(&key, args)), Err("denied"));
        let mut all = store.all();
        // Neither a stranger, the digest from the file nor a session can do it.
        for wrong in ["", &digest(&key), &token().unwrap(), &session.0] {
            assert_eq!(all.call(&frame(wrong, args)), Err("denied"));
        }
        assert_eq!(state(), before);
    }
    for (_, args) in &frames {
        store
            .all()
            .call(&frame(&key, args))
            .map(|_| ())
            .or_else(|code| {
                // The last frames come after the account was deleted.
                if code == "missing" {
                    Ok(())
                } else {
                    Err((args, code))
                }
            })
            .unwrap();
    }
    assert_eq!(store.all().call(&frame(&key, &["other"])), Err("operation"));
    let wrong = json!({"keyDigest": "short", "allow": []});
    let access: Access = serde_json::from_value(wrong).unwrap();
    assert!(
        store
            .plain()
            .with_accounts(Some(access), None, None)
            .is_err()
    );
    for wrong in [
        json!({"keyDigest": digest(&key), "allow": ["everything"]}),
        json!({"keyDigest": digest(&key)}),
        json!({"key": key, "allow": []}),
        json!({"keyDigest": digest(&key), "allow": [], "fields": ["password"]}),
    ] {
        assert!(serde_json::from_value::<Access>(wrong).is_err());
    }
}

#[test]
fn a_key_sees_only_the_fields_that_it_names() {
    let store = Store::new();
    let mut auth = store.all();
    let made = raw(
        &store,
        &mut auth,
        "create",
        &["jo@example.test", "", "Jo", r#"{"plan":"free"}"#, "1"],
    )
    .unwrap();
    assert_eq!(made.len(), 9);
    assert_eq!(made[8], "email,name,facts,createdAt,updatedAt,verifiedAt");
    let narrow = |fields: Value| {
        let access: Access = serde_json::from_value(json!({
            "keyDigest": digest(&store.key), "allow": ["read", "manage", "import"], "fields": fields
        }))
        .unwrap();
        store
            .plain()
            .with_accounts(Some(access), None, None)
            .unwrap()
    };
    // Nothing named: the number and the subject only, on every way to read.
    let access: Access = serde_json::from_value(json!({
        "keyDigest": digest(&store.key), "allow": ["read", "manage", "import"]
    }))
    .unwrap();
    let mut none = store
        .plain()
        .with_accounts(Some(access), None, None)
        .unwrap();
    let bare: Vec<String> = [&made[0], "", &made[2], "", "", "", "", "", ""]
        .map(str::to_owned)
        .to_vec();
    for (op, args) in [
        ("find", vec![made[0].as_str()]),
        ("findSubject", vec![made[2].as_str()]),
        ("findSubjects", vec![made[2].as_str(), "nobody"]),
        ("list", vec!["0", "10"]),
    ] {
        assert_eq!(raw(&store, &mut none, op, &args).unwrap(), bare, "{op}");
    }
    assert_eq!(
        raw(&store, &mut none, "findAddress", &["jo@example.test"]),
        Err("field")
    );
    assert_eq!(
        raw(&store, &mut none, "findAddress", &["nobody@example.test"]),
        Err("field")
    );
    let created = raw(
        &store,
        &mut none,
        "create",
        &["sam@example.test", "", "Sam", "{}", "0"],
    )
    .unwrap();
    assert!(created.len() == 9 && created[1].is_empty() && created[3].is_empty());
    let imported = raw(
        &store,
        &mut none,
        "import",
        &["kim@example.test", "", "Kim", "{}", "", ""],
    )
    .unwrap();
    assert_eq!(imported.len(), 10);
    assert!(imported[1].is_empty() && imported[3].is_empty() && imported[9] == "0");
    // One named field and no other.
    let seen = raw(&store, &mut narrow(json!(["name"])), "find", &[&made[0]]).unwrap();
    assert_eq!(
        (seen[1].as_str(), seen[3].as_str(), seen[8].as_str()),
        ("", "Jo", "name")
    );
    // A deleted account is listed by its subject, after the position asked for.
    let gone = raw(&store, &mut none, "delete", &[&made[0]]).unwrap();
    assert!(gone[2] == made[2] && gone[1].is_empty());
    let listed = raw(&store, &mut none, "deleted", &["0", "10"]).unwrap();
    assert_eq!(listed.len(), 3);
    assert_eq!(listed[1], made[2]);
    assert_eq!(
        raw(&store, &mut none, "deleted", &[&listed[0], "10"]),
        Ok(vec![])
    );
    let many = vec![made[2].as_str(); 101];
    assert_eq!(raw(&store, &mut none, "findSubjects", &many), Err("input"));
}

#[test]
fn a_person_who_deletes_their_own_account_is_listed() {
    let store = Store::new();
    let mut auth = store.all();
    let made = register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    post(&mut auth, "auth.deleteAccount", &session, &[phrase()]).unwrap();
    let listed = app(&store, &mut auth, "deleted", &["0", "10"]).unwrap();
    assert_eq!(listed.len(), 3);
    assert_eq!(listed[1], made[2]);
}

#[test]
fn reading_needs_the_power_and_an_import_shows_the_named_fields_only() {
    let store = Store::new();
    let keyed = |allow: &[&str], fields: Value| {
        let access: Access = serde_json::from_value(json!({
            "keyDigest": digest(&store.key), "allow": allow, "fields": fields
        }))
        .unwrap();
        store
            .plain()
            .with_accounts(Some(access), None, None)
            .unwrap()
    };
    let mut importer = keyed(
        &["import", "manage", "signIn"],
        json!(["name", "createdAt"]),
    );
    for (op, args) in [
        ("deleted", vec!["0", "10"]),
        ("findSubjects", vec!["nobody"]),
    ] {
        assert_eq!(raw(&store, &mut importer, op, &args), Err("denied"), "{op}");
    }
    let imported = raw(
        &store,
        &mut importer,
        "import",
        &[JO, "", "Jo", r#"{"plan":"free"}"#, "1600000000000", ""],
    )
    .unwrap();
    assert_eq!(imported.len(), 10);
    assert!(imported[1].is_empty() && imported[4].is_empty() && imported[6].is_empty());
    assert_eq!(
        (
            imported[3].as_str(),
            imported[5].as_str(),
            imported[8].as_str()
        ),
        ("Jo", "1600000000000", "name,createdAt")
    );
}

/// A frame with the application's key.
fn raw(
    store: &Store,
    auth: &mut Identity,
    op: &str,
    args: &[&str],
) -> Result<Vec<String>, &'static str> {
    let op = format!("auth.accounts.{op}");
    call(auth, &[&[op.as_str(), &store.key], args].concat())
}

/// `raw` without the value of each account that names the fields it has.
fn app(
    store: &Store,
    auth: &mut Identity,
    op: &str,
    args: &[&str],
) -> Result<Vec<String>, &'static str> {
    let mut reply = raw(store, auth, op, args)?;
    match op {
        "find" | "findAddress" | "findSubject" | "create" | "delete" | "import" => {
            reply.remove(8);
        }
        "list" => {
            reply = reply.chunks(9).flat_map(|one| one[..8].to_vec()).collect();
        }
        _ => {}
    }
    Ok(reply)
}

#[test]
fn accounts_are_found_counted_and_paged() {
    let store = Store::new();
    let mut auth = store.all();
    assert_eq!(app(&store, &mut auth, "count", &[]).unwrap(), ["0"]);
    assert!(
        app(&store, &mut auth, "list", &["0", "10"])
            .unwrap()
            .is_empty()
    );
    let made: Vec<_> = [JO, ALEX, "sam@example.test"]
        .iter()
        .map(|email| register(&mut auth, email))
        .collect();
    assert_eq!(app(&store, &mut auth, "count", &[]).unwrap(), ["3"]);
    let first = app(&store, &mut auth, "list", &["0", "2"]).unwrap();
    assert_eq!(first, made[..2].concat());
    let rest = app(&store, &mut auth, "list", &[&made[1][0], "2"]).unwrap();
    assert_eq!(rest, made[2]);
    for (op, value) in [
        ("find", made[0][0].as_str()),
        ("findAddress", "JO@example.test"),
        ("findSubject", &made[0][2]),
    ] {
        assert_eq!(app(&store, &mut auth, op, &[value]).unwrap(), made[0]);
    }
    for (op, value) in [
        ("find", "99"),
        ("findAddress", "nobody@example.test"),
        ("findSubject", ""),
    ] {
        assert_eq!(app(&store, &mut auth, op, &[value]), Err("missing"));
    }
    for args in [["0", "0"], ["0", "101"], ["-1", "10"]] {
        assert_eq!(app(&store, &mut auth, "list", &args), Err("input"));
    }
    // The largest page still fits in one frame of the wire.
    let facts: serde_json::Map<_, _> = (0..8)
        .map(|i| (format!("k{i}"), json!("x".repeat(1010))))
        .collect();
    let facts = Value::Object(facts).to_string();
    assert!(facts.len() > 8000 && facts.len() <= 8192);
    let name = "雪".repeat(200);
    let page = app(&store, &mut auth, "list", &["0", "1"]).unwrap();
    app(
        &store,
        &mut auth,
        "update",
        &[&page[0], "name", &name, "facts", &facts],
    )
    .unwrap();
    let page = app(&store, &mut auth, "list", &["0", "1"]).unwrap();
    let mut frame = vec![];
    crate::wire::write(&mut frame, Ok((vec![page; 100].concat(), None))).unwrap();
    let (reply, _) = crate::wire::read(&mut frame.as_slice()).unwrap().unwrap();
    assert_eq!((reply[0].as_str(), reply.len()), ("", 801));
}

#[test]
fn an_application_signs_in_a_person_it_knows() {
    let store = Store::new();
    let mut auth = store.all();
    let user = register(&mut auth, JO);
    let visitor = guest(&mut auth);
    let opened = app(
        &store,
        &mut auth,
        "login",
        &[&visitor.0, &user[0], "600", "300"],
    )
    .unwrap();
    assert_eq!(opened[1], "600");
    let view = call(&mut auth, &["auth.browser", &opened[0], "v2"]).unwrap();
    assert_eq!(view[1..], user);
    // The visitor's secret is spent, and the new one is no bearer token.
    assert_eq!(
        call(&mut auth, &["auth.browser", &visitor.0]),
        Err("credentials")
    );
    assert_eq!(call(&mut auth, &["auth.user", &opened[0]]), Err("missing"));
    // The session that a browser held before ends too.
    app(
        &store,
        &mut auth,
        "login",
        &[&opened[0], &user[0], "600", ""],
    )
    .unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &opened[0]]),
        Err("credentials")
    );
    assert!(app(&store, &mut auth, "login", &["", &user[0], "600", ""]).is_ok());
    assert_eq!(
        app(&store, &mut auth, "login", &["", "99", "600", ""]),
        Err("missing")
    );
    for args in [
        ["bad", &user[0], "600", ""],
        ["", &user[0], "0", ""],
        ["", &user[0], "2592001", ""],
        ["", "0", "600", ""],
    ] {
        assert_eq!(app(&store, &mut auth, "login", &args), Err("input"));
    }
}

#[test]
fn a_mailed_code_signs_in_once_in_the_browser_that_asked() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    app(&store, &mut auth, "markVerified", &["1"]).unwrap();
    let (asked, other) = (guest(&mut auth), guest(&mut auth));
    let ask = |auth: &mut Identity, session: &(String, String), email: &str| {
        post(auth, "auth.requestCode", session, &["signIn", email])
    };
    // Known, unknown and repeated requests answer alike.
    assert_eq!(ask(&mut auth, &asked, "nobody@example.test"), Ok(vec![]));
    assert_eq!((store.count("codes"), store.files()), (0, 0));
    assert_eq!(ask(&mut auth, &asked, "JO@example.test"), Ok(vec![]));
    assert_eq!(ask(&mut auth, &asked, JO), Ok(vec![]));
    let mails = store.mails("sign-in-v1");
    assert_eq!(mails.len(), 1);
    let code = mails[0]["code"].as_str().unwrap().to_owned();
    assert_eq!(mails[0]["address"], JO);
    let link = format!("https://shop.example/sign-in?code={code}");
    assert_eq!(mails[0]["link"], json!(link));
    assert!(mails[0]["text"].as_str().unwrap().contains(&link));
    // Only its digest is stored.
    if crate::identity::testing::server().is_none() {
        let raw = fs::read(store.file()).unwrap();
        assert!(!raw.windows(64).any(|w| w == code.as_bytes()));
    }

    let redeem = |auth: &mut Identity, session: &(String, String), code: &str| {
        post(
            auth,
            "auth.redeemCode",
            session,
            &["signIn", code, "600", ""],
        )
    };
    assert_eq!(redeem(&mut auth, &other, &code), Err("credentials"));
    assert_eq!(
        redeem(&mut auth, &asked, &digest(&code)),
        Err("credentials")
    );
    // It is a code for one purpose.
    for (op, args) in [
        ("auth.redeemCode", vec!["verify", code.as_str()]),
        ("auth.resetPassword", vec![code.as_str(), other_phrase()]),
    ] {
        assert_eq!(post(&mut auth, op, &asked, &args), Err("credentials"));
    }
    let opened = redeem(&mut auth, &asked, &code).unwrap();
    signed(&mut auth, &opened[0]);
    assert_eq!(
        call(&mut auth, &["auth.browser", &asked.0]),
        Err("credentials")
    );
    assert_eq!(redeem(&mut auth, &asked, &code), Err("credentials"));
    let again = guest(&mut auth);
    assert_eq!(redeem(&mut auth, &again, &code), Err("credentials"));

    // An expired one does not, and a signed-in person asks for none.
    ask(&mut auth, &again, JO).unwrap();
    let code = store.code("sign-in-v1");
    store.sql("UPDATE codes SET expires_at=unixepoch()");
    assert_eq!(redeem(&mut auth, &again, &code), Err("credentials"));
    let session = signed(&mut auth, &opened[0]);
    assert_eq!(ask(&mut auth, &session, JO), Err("credentials"));
    // A new address ends a code that went to the old one.
    let late = guest(&mut auth);
    ask(&mut auth, &late, JO).unwrap();
    let code = store.code("sign-in-v1");
    app(&store, &mut auth, "setAddress", &["1", "new@example.test"]).unwrap();
    assert_eq!(redeem(&mut auth, &late, &code), Err("credentials"));
}

#[test]
fn nobody_cancels_or_floods_the_codes_of_someone_else() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let owner = guest(&mut auth);
    let args = ["signIn", JO];
    post(&mut auth, "auth.requestCode", &owner, &args).unwrap();
    let code = store.code("sign-in-v1");
    // The mailbox gets at most five in the lifetime of a code.
    for _ in 0..8 {
        let stranger = guest(&mut auth);
        post(&mut auth, "auth.requestCode", &stranger, &args).unwrap();
        post(&mut auth, "auth.requestCode", &stranger, &args).unwrap();
    }
    assert_eq!(store.mails("sign-in-v1").len(), 4);
    post(
        &mut auth,
        "auth.redeemCode",
        &owner,
        &["signIn", &code, "600", ""],
    )
    .unwrap();
    assert_eq!(store.count("codes"), 0);
    // After a minute the same browser gets a new code, and the old one is dead.
    let owner = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &owner, &args).unwrap();
    let first = store.code("sign-in-v1");
    store.sql("UPDATE codes SET created_at=created_at-61");
    post(&mut auth, "auth.requestCode", &owner, &args).unwrap();
    let second = store.code("sign-in-v1");
    let redeem = |auth: &mut Identity, code: &str| {
        post(
            auth,
            "auth.redeemCode",
            &owner,
            &["signIn", code, "600", ""],
        )
    };
    assert_eq!(redeem(&mut auth, &first), Err("credentials"));
    assert!(redeem(&mut auth, &second).is_ok());
}

#[test]
fn the_first_mailed_sign_in_ends_what_a_stranger_prepared() {
    let store = Store::new();
    let mut auth = store.all();
    // A stranger signs up with the address of someone else and stays signed in.
    let made = register(&mut auth, JO);
    let stranger = sign_in(&mut auth, JO, phrase(), "");
    let bearer = call(&mut auth, &["auth.login", JO, phrase(), "600"]).unwrap();
    post(
        &mut auth,
        "auth.requestCode",
        &stranger,
        &["address", "mallory@example.test", phrase()],
    )
    .unwrap();
    let prepared = store.code("change-address-v1");
    // And connects an account of another service that they hold.
    store.sql(
        "INSERT INTO outside_links(user_id,issuer,subject,created_at)
         SELECT id,'https://elsewhere.example','stranger',0 FROM users",
    );
    let owner = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &owner, &["signIn", JO]).unwrap();
    let code = store.code("sign-in-v1");
    let opened = post(
        &mut auth,
        "auth.redeemCode",
        &owner,
        &["signIn", &code, "600", ""],
    )
    .unwrap();
    let view = call(&mut auth, &["auth.browser", &opened[0], "v2"]).unwrap();
    assert_eq!(view[1..4], made[..3]);
    assert_ne!(view[8], "");
    assert_eq!(store.count("outside_links"), 0);
    assert_eq!(
        call(&mut auth, &["auth.browser", &stranger.0]),
        Err("credentials")
    );
    assert_eq!(call(&mut auth, &["auth.user", &bearer[1]]), Err("missing"));
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    let session = signed(&mut auth, &opened[0]);
    assert_eq!(
        post(
            &mut auth,
            "auth.redeemCode",
            &session,
            &["address", &prepared]
        ),
        Err("credentials")
    );
    // Once the address is confirmed, a password lives beside the codes.
    app(&store, &mut auth, "setPassword", &["1", other_phrase()]).unwrap();
    let owner = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &owner, &["signIn", JO]).unwrap();
    let code = store.code("sign-in-v1");
    post(
        &mut auth,
        "auth.redeemCode",
        &owner,
        &["signIn", &code, "600", ""],
    )
    .unwrap();
    assert!(call(&mut auth, &["auth.login", JO, other_phrase(), "60"]).is_ok());
}

#[test]
fn an_address_is_confirmed_by_the_provider_alone() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    let verified = |auth: &mut Identity| {
        !call(auth, &["auth.browser", &session.0, "v2"]).unwrap()[8].is_empty()
    };
    let visitor = guest(&mut auth);
    assert_eq!(
        post(&mut auth, "auth.requestCode", &visitor, &["verify"]),
        Err("credentials")
    );
    post(&mut auth, "auth.requestCode", &session, &["verify"]).unwrap();
    let code = store.code("verify-address-v1");
    assert!(!verified(&mut auth));
    // The code dies with the address that it was made for.
    app(&store, &mut auth, "setAddress", &["1", "new@example.test"]).unwrap();
    let redeem = |auth: &mut Identity, session: &(String, String), code: &str| {
        post(auth, "auth.redeemCode", session, &["verify", code])
    };
    assert_eq!(redeem(&mut auth, &session, &code), Err("credentials"));
    post(&mut auth, "auth.requestCode", &session, &["verify"]).unwrap();
    let code = store.code("verify-address-v1");
    // Only the account itself confirms it, with the proof of its own page.
    assert_eq!(redeem(&mut auth, &visitor, &code), Err("credentials"));
    assert_eq!(
        call(
            &mut auth,
            &["auth.redeemCode", &session.0, &visitor.1, "verify", &code]
        ),
        Err("credentials")
    );
    assert!(!verified(&mut auth));
    assert_eq!(redeem(&mut auth, &session, &code), Ok(vec![]));
    assert!(verified(&mut auth));
    assert_eq!(redeem(&mut auth, &session, &code), Err("credentials"));
    // Nothing is sent for a confirmed address.
    assert_eq!(
        post(&mut auth, "auth.requestCode", &session, &["verify"]),
        Ok(vec![])
    );
    assert_eq!(store.files(), 0);
    // An address that the application sets is not confirmed.
    app(&store, &mut auth, "setAddress", &["1", "NEW@example.test"]).unwrap();
    assert!(verified(&mut auth));
    app(
        &store,
        &mut auth,
        "setAddress",
        &["1", "third@example.test"],
    )
    .unwrap();
    assert!(!verified(&mut auth));
    app(&store, &mut auth, "markVerified", &["1"]).unwrap();
    assert!(verified(&mut auth));
    // A reset code proves the mailbox too.
    app(&store, &mut auth, "setAddress", &["1", JO]).unwrap();
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let message = &store.mails("password-reset-v1")[0];
    let code = message["code"].as_str().unwrap();
    assert_eq!(
        message["link"],
        json!(format!("https://shop.example/reset-password?code={code}"))
    );
    post(
        &mut auth,
        "auth.resetPassword",
        &visitor,
        &[code, other_phrase()],
    )
    .unwrap();
    assert_ne!(app(&store, &mut auth, "find", &["1"]).unwrap()[7], "");
}

#[test]
fn a_new_address_counts_only_after_its_code() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    register(&mut auth, ALEX);
    let session = sign_in(&mut auth, JO, phrase(), "");
    let ask = |auth: &mut Identity, email: &str, password: &str| {
        post(
            auth,
            "auth.requestCode",
            &session,
            &["address", email, password],
        )
    };
    // The cookie alone is not enough, however new the session is.
    for password in ["", other_phrase()] {
        assert_eq!(
            ask(&mut auth, "new@example.test", password),
            Err("credentials")
        );
    }
    assert_eq!(store.files(), 0);
    // A taken address answers alike, tells the old address alike and waits alike.
    assert_eq!(ask(&mut auth, "ALEX@example.test", phrase()), Ok(vec![]));
    assert!(store.mails("change-address-v1").is_empty());
    let notice = &store.mails("address-notice-v1")[0];
    assert_eq!(notice["address"], JO);
    assert!(notice.get("code").is_none() && !notice.to_string().to_lowercase().contains("alex"));
    assert_eq!(ask(&mut auth, "new@example.test", phrase()), Ok(vec![]));
    assert_eq!(store.files(), 0);
    store.sql("UPDATE codes SET created_at=created_at-61");

    ask(&mut auth, "new@example.test", phrase()).unwrap();
    let dead = store.code("change-address-v1");
    store.sql("UPDATE codes SET created_at=created_at-61");
    ask(&mut auth, "new@example.test", phrase()).unwrap();
    let message = &store.mails("change-address-v1")[0];
    assert_eq!(message["address"], "new@example.test");
    let code = message["code"].as_str().unwrap();
    assert_eq!(store.mails("address-notice-v1").len(), 1);
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    assert_eq!(
        call(
            &mut auth,
            &["auth.login", "new@example.test", phrase(), "60"]
        ),
        Err("credentials")
    );

    let redeem = |auth: &mut Identity, session: &(String, String), code: &str| {
        post(auth, "auth.redeemCode", session, &["address", code])
    };
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    let visitor = guest(&mut auth);
    for other in [&alex, &visitor] {
        assert_eq!(redeem(&mut auth, other, code), Err("credentials"));
    }
    assert_eq!(redeem(&mut auth, &session, &dead), Err("credentials"));
    assert_eq!(redeem(&mut auth, &session, code), Ok(vec![]));
    assert_eq!(redeem(&mut auth, &session, code), Err("credentials"));
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    assert!(
        call(
            &mut auth,
            &["auth.login", "new@example.test", phrase(), "60"]
        )
        .is_ok()
    );
    let user = app(&store, &mut auth, "find", &["1"]).unwrap();
    assert!(user[1] == "new@example.test" && !user[7].is_empty());

    // Somebody else may take the address while the code is on its way.
    ask(&mut auth, "late@example.test", phrase()).unwrap();
    let code = store.code("change-address-v1");
    register(&mut auth, "late@example.test");
    assert_eq!(redeem(&mut auth, &session, &code), Err("duplicate"));
    assert_eq!(
        app(&store, &mut auth, "setAddress", &["1", "late@example.test"]),
        Err("duplicate")
    );
    assert_eq!(
        app(&store, &mut auth, "find", &["1"]).unwrap()[1],
        "new@example.test"
    );
}

#[test]
fn wrong_passwords_are_counted_for_every_step_that_asks_again() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    for round in 0..5 {
        let args: &[&str] = if round % 2 == 0 {
            &["address", ALEX, other_phrase()]
        } else {
            &[other_phrase()]
        };
        let op = if round % 2 == 0 {
            "auth.requestCode"
        } else {
            "auth.deleteAccount"
        };
        assert_eq!(post(&mut auth, op, &session, args), Err("credentials"));
    }
    // The right one is refused now, here and at the sign-in form.
    assert_eq!(
        post(&mut auth, "auth.deleteAccount", &session, &[phrase()]),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    assert_eq!(store.count("users"), 1);
    store.sql("UPDATE auth_attempts SET expires_at=0");
    // A right one gives the allowance back.
    for _ in 0..6 {
        store.sql("DELETE FROM codes");
        post(
            &mut auth,
            "auth.requestCode",
            &session,
            &["address", "new@example.test", phrase()],
        )
        .unwrap();
    }
}

#[test]
fn a_deleted_account_leaves_nothing_behind() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, ALEX);
    let made = register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    let bearer = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    post(&mut auth, "auth.requestCode", &session, &["verify"]).unwrap();
    post(
        &mut auth,
        "auth.requestCode",
        &session,
        &["address", "new@example.test", phrase()],
    )
    .unwrap();
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    assert_eq!(store.files(), 5);
    // A sender that is waiting to try again holds a message under another name.
    let held = fs::read_dir(store.outbox())
        .unwrap()
        .map(|e| e.unwrap().path())
        .find(|p| p.to_str().unwrap().contains("ks-verify-"))
        .unwrap();
    fs::rename(&held, held.with_extension("1700000000.claim")).unwrap();
    assert_eq!(
        post(&mut auth, "auth.deleteAccount", &session, &[""]),
        Err("credentials")
    );
    post(&mut auth, "auth.deleteAccount", &session, &[phrase()]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &session.0]),
        Err("credentials")
    );
    assert_eq!(call(&mut auth, &["auth.user", &bearer[1]]), Err("missing"));
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    for (table, rows) in [
        ("users", 1),
        ("sessions", 0),
        ("codes", 0),
        ("password_resets", 0),
    ] {
        assert_eq!(store.count(table), rows, "{table}");
    }
    assert_eq!(store.files(), 0);
    // The address is free again, for somebody with a new subject and number.
    let next = register(&mut auth, JO);
    assert_ne!(next[2], made[2]);
    assert_eq!(next[0], "3");
    // The application gets the record, to remove rows of its own.
    assert_eq!(app(&store, &mut auth, "delete", &["3"]).unwrap(), next);
    assert_eq!(app(&store, &mut auth, "delete", &["3"]), Err("missing"));
    app(&store, &mut auth, "delete", &["1"]).unwrap();
    assert_eq!(register(&mut auth, JO)[0], "4");
}

#[test]
fn an_account_without_a_password_needs_a_recent_sign_in() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.all();
    let made = app(&store, &mut auth, "create", &[JO, "", "Jo", "{}", "1"]).unwrap();
    assert!(made[3] == "Jo" && !made[7].is_empty());
    let opened = app(&store, &mut auth, "login", &["", &made[0], "3600", ""]).unwrap();
    let session = signed(&mut auth, &opened[0]);
    store.sql("UPDATE browsers SET auth_at=auth_at-601");
    for password in ["", "!", phrase()] {
        assert_eq!(
            post(&mut auth, "auth.deleteAccount", &session, &[password]),
            Err("credentials")
        );
    }
    let opened = app(&store, &mut auth, "login", &["", &made[0], "3600", ""]).unwrap();
    let session = signed(&mut auth, &opened[0]);
    post(&mut auth, "auth.deleteAccount", &session, &[""]).unwrap();
    assert_eq!(store.count("users"), 0);
}

#[test]
fn an_application_sets_a_password_under_the_same_rules() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    assert_eq!(
        app(&store, &mut auth, "setPassword", &["1", &"x".repeat(14)]),
        Err("input")
    );
    let hash = hash_password(other_phrase()).unwrap();
    app(&store, &mut auth, "setPassword", &["1", other_phrase()]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &session.0]),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    assert!(call(&mut auth, &["auth.login", JO, other_phrase(), "60"]).is_ok());
    assert_eq!(
        app(&store, &mut auth, "setPassword", &["9", other_phrase()]),
        Err("missing")
    );
    // A hash is a password like any other text here.
    app(&store, &mut auth, "setPassword", &["1", &hash]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.login", JO, other_phrase(), "60"]),
        Err("credentials")
    );
    for args in [
        [ALEX, "short", "", "{}", "0"],
        ["bad", phrase(), "", "{}", "0"],
        [ALEX, phrase(), "", "[]", "0"],
        [ALEX, phrase(), "", "{}", "yes"],
    ] {
        assert_eq!(app(&store, &mut auth, "create", &args), Err("input"));
    }
    assert_eq!(
        app(&store, &mut auth, "create", &[JO, phrase(), "", "{}", "0"]),
        Err("duplicate")
    );
}

/// A hash of the test password as another system would have made it.
fn made_elsewhere(algorithm: argon2::Algorithm, m: u32, t: u32, password: &str) -> String {
    use argon2::password_hash::{PasswordHasher, SaltString};
    let params = argon2::Params::new(m, t, 1, None).unwrap();
    let salt = SaltString::encode_b64(b"a salt of the old one").unwrap();
    argon2::Argon2::new(algorithm, argon2::Version::V0x13, params)
        .hash_password(password.as_bytes(), &salt)
        .unwrap()
        .to_string()
}

#[test]
fn an_import_keeps_older_hashes_and_numbers_only_when_asked() {
    let store = Store::new();
    let mut auth = store.all();
    let hash_of = |email: &str| -> String {
        crate::identity::testing::raw(store.file())
            .query_row(
                "SELECT password_hash FROM users WHERE address=?1",
                [email],
                |r| r.get(0),
            )
            .unwrap()
    };
    let import = |auth: &mut Identity, email: &str, hash: &str, keep: &str, id: &str| {
        app(
            &store,
            auth,
            "import",
            &[email, hash, "", "{}", "", "", keep, id],
        )
    };
    let old = made_elsewhere(argon2::Algorithm::Argon2i, 65_536, 4, phrase());
    let dropped = import(&mut auth, "dropped@example.test", &old, "0", "").unwrap();
    assert_eq!(dropped[8], "0");
    let kept = import(&mut auth, JO, &old, "1", "41").unwrap();
    assert_eq!((kept[0].as_str(), kept[8].as_str()), ("41", "1"));
    assert_eq!(hash_of(JO), old);
    // A wrong password changes nothing, and takes as long as for nobody.
    for email in [JO, "nobody@example.test"] {
        let start = Instant::now();
        assert_eq!(
            call(&mut auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        assert!(start.elapsed() >= Duration::from_millis(100), "{email}");
    }
    assert_eq!(hash_of(JO), old);
    assert!(!auth.old_kinds().unwrap().is_empty());
    // The first sign-in makes it one of ours, and the number stays.
    let session = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    assert_eq!(session[0], "41");
    assert!(hash_of(JO).starts_with("$argon2id$v=19$m=19456,t=2,p=1$"));
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    // With nothing left to renew, a refusal is as quick as before.
    assert!(auth.old_kinds().unwrap().is_empty());

    // A password that is too short stays with its old hash until its owner
    // chooses a new one through the mailbox.
    let weak = made_elsewhere(argon2::Algorithm::Argon2id, 19_456, 3, short_phrase());
    let short = "short@example.test";
    assert_eq!(import(&mut auth, short, &weak, "1", "").unwrap()[8], "1");
    assert_eq!(
        call(&mut auth, &["auth.login", short, short_phrase(), "60"]),
        Err("credentials")
    );
    assert_eq!(hash_of(short), weak);
    assert_eq!(store.mails("password-reset-v1").len(), 1);
    app(&store, &mut auth, "delete", &["42"]).unwrap();

    // A number is one that no account has had, deleted ones included.
    assert_eq!(import(&mut auth, ALEX, "", "0", "41"), Err("input"));
    assert_eq!(import(&mut auth, ALEX, "", "0", "7"), Err("input"));
    assert_eq!(import(&mut auth, ALEX, "", "0", "50").unwrap()[0], "50");
    app(&store, &mut auth, "delete", &["50"]).unwrap();
    assert_eq!(import(&mut auth, ALEX, "", "0", "50"), Err("input"));
    assert_eq!(register(&mut auth, ALEX)[0], "51");
    for id in ["0", "-3", "1000000000001", "05", "x"] {
        assert_eq!(
            import(&mut auth, "x@example.test", "", "0", id),
            Err("input"),
            "{id}"
        );
    }
    assert_eq!(
        import(&mut auth, "x@example.test", "", "yes", ""),
        Err("input")
    );

    // Beyond the bounds nothing is kept, whatever the import asks.
    let large = old.replace("m=65536", "m=65537");
    let slow = old.replace("t=4", "t=5");
    let costly = made_by_bcrypt(13, phrase());
    for (n, hash) in [large.as_str(), slow.as_str(), costly.as_str(), "!", ""]
        .into_iter()
        .enumerate()
    {
        let email = format!("person{n}@example.test");
        assert_eq!(
            import(&mut auth, &email, hash, "1", "").unwrap()[8],
            "0",
            "{n}"
        );
        assert_eq!(
            call(&mut auth, &["auth.login", &email, phrase(), "60"]),
            Err("credentials")
        );
    }

    // The same check for a program that keeps passwords of its own.
    let verify = |password: &str, hash: &str, op: &str| {
        super::crypto(&[op.into(), password.into(), hash.into()])
            .unwrap()
            .remove(0)
    };
    assert_eq!(verify(phrase(), &old, "crypto.verifyOldPassword"), "1");
    assert_eq!(verify(phrase(), &old, "crypto.verifyPassword"), "0");
    assert_eq!(
        verify(other_phrase(), &old, "crypto.verifyOldPassword"),
        "0"
    );
    let own = hash_password(phrase()).unwrap();
    assert_eq!(verify(phrase(), &own, "crypto.verifyOldPassword"), "1");
    assert_eq!(verify(phrase(), &large, "crypto.verifyOldPassword"), "0");
}

/// A bcrypt hash as another system would have made it.
fn made_by_bcrypt(cost: u32, password: &str) -> String {
    bcrypt::hash_with_salt(password, cost, *b"a salt, 16 bytes")
        .unwrap()
        .format_for_version(bcrypt::Version::TwoY)
}

#[test]
fn a_bcrypt_hash_is_kept_only_on_request_and_replaced_at_the_first_sign_in() {
    let store = Store::new();
    let mut auth = store.all();
    let hash_of = |email: &str| -> String {
        crate::identity::testing::raw(store.file())
            .query_row(
                "SELECT password_hash FROM users WHERE address=?1",
                [email],
                |r| r.get(0),
            )
            .unwrap()
    };
    let import = |auth: &mut Identity, email: &str, hash: &str, keep: &str| {
        app(
            &store,
            auth,
            "import",
            &[email, hash, "", "{}", "", "", keep, ""],
        )
        .unwrap()
    };
    let old = made_by_bcrypt(4, phrase());
    assert_eq!(import(&mut auth, "dropped@example.test", &old, "0")[8], "0");
    assert_eq!(import(&mut auth, JO, &old, "1")[8], "1");
    // Cost 12 is the most, and the broken `2x` of old PHP is not read.
    assert_eq!(
        import(
            &mut auth,
            "most@example.test",
            &old.replace("$04$", "$12$"),
            "1"
        )[8],
        "1"
    );
    assert_eq!(
        import(
            &mut auth,
            "more@example.test",
            &old.replace("$04$", "$13$"),
            "1"
        )[8],
        "0"
    );
    assert_eq!(
        import(
            &mut auth,
            "broken@example.test",
            &old.replace("$2y$", "$2x$"),
            "1"
        )[8],
        "0"
    );
    app(&store, &mut auth, "delete", &["3"]).unwrap();
    // Passwords that a program keeps itself are not read this way.
    let fields = [
        "crypto.verifyOldPassword".into(),
        phrase().into(),
        old.clone(),
    ];
    assert_eq!(super::crypto(&fields).unwrap(), ["0"]);
    // A wrong password takes as long as an unknown account.
    for email in [JO, "nobody@example.test"] {
        let start = Instant::now();
        assert_eq!(
            call(&mut auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        assert!(start.elapsed() >= Duration::from_millis(100), "{email}");
    }
    assert_eq!(hash_of(JO), old);
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    assert!(hash_of(JO).starts_with("$argon2id$v=19$m=19456,t=2,p=1$"));
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
}

#[test]
fn a_project_may_lower_the_password_minimum_to_eight_and_no_further() {
    let store = Store::new();
    for (minimum, ok) in [(0, false), (7, false), (8, true), (15, true), (16, false)] {
        let made = store.plain().with_password_minimum(Some(minimum));
        assert_eq!(made.err(), (!ok).then_some("configuration"), "{minimum}");
    }
    let of = |length: usize| -> String { phrase().chars().take(length).collect() };
    let register = |auth: &mut Identity, email: &str, password: &str| {
        call(auth, &["auth.register", email, password, "", "{}"])
    };
    // Unset, the minimum is still 15, also for an imported password.
    let mut auth = store.all();
    assert_eq!(register(&mut auth, JO, &of(14)), Err("input"));
    let old = made_by_bcrypt(4, &of(8));
    app(
        &store,
        &mut auth,
        "import",
        &[ALEX, &old, "", "{}", "", "", "1", ""],
    )
    .unwrap();
    assert_eq!(
        call(&mut auth, &["auth.login", ALEX, &of(8), "60"]),
        Err("credentials")
    );
    drop(auth);

    let mut auth = store.all().with_password_minimum(Some(8)).unwrap();
    assert_eq!(register(&mut auth, JO, &of(7)), Err("input"));
    assert!(register(&mut auth, JO, &of(8)).is_ok());
    assert!(call(&mut auth, &["auth.login", JO, &of(8), "60"]).is_ok());
    // The imported account signs in too, and its hash becomes ours.
    assert!(call(&mut auth, &["auth.login", ALEX, &of(8), "60"]).is_ok());
}

fn kept(store: &Store, auth: &mut Identity, email: &str, hash: &str) {
    let made = app(
        store,
        auth,
        "import",
        &[email, hash, "", "{}", "", "", "1", ""],
    )
    .unwrap();
    assert_eq!(made[8], "1", "{email}");
}

#[test]
fn a_refusal_waits_only_after_a_password_was_checked() {
    let store = Store::new();
    let mut auth = store.all();
    kept(&store, &mut auth, JO, &made_by_bcrypt(4, phrase()));
    for _ in 0..5 {
        assert!(call(&mut auth, &["auth.login", ALEX, other_phrase(), "60"]).is_err());
    }
    // An empty password, a bad address and a throttled address check nothing,
    // so nothing has to be hidden and nothing holds the provider. A check
    // would be seen, and a wait would take over a minute.
    auth.costs
        .insert(super::OWN_KIND.to_owned(), Duration::from_secs(60));
    super::CHECKED.take();
    for (email, password) in [(JO, ""), ("no address", phrase()), (ALEX, phrase())] {
        let start = Instant::now();
        assert_eq!(
            call(&mut auth, &["auth.login", email, password, "60"]),
            Err("credentials")
        );
        assert!(start.elapsed() < Duration::from_secs(30), "{email}");
        assert!(super::CHECKED.take().is_empty(), "{email}");
    }
}

#[test]
fn every_refusal_takes_the_same_work() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, "own@example.test");
    let bcrypt = made_by_bcrypt(4, phrase());
    let held = [
        ("a@example.test", bcrypt.replacen("$2b$", "$2a$", 1)),
        ("b@example.test", bcrypt),
        ("c@example.test", made_by_bcrypt(5, phrase())),
        (
            "d@example.test",
            made_elsewhere(argon2::Algorithm::Argon2id, 8192, 1, phrase()),
        ),
        // Our settings with a salt of another length.
        (
            "e@example.test",
            made_elsewhere(argon2::Algorithm::Argon2id, 19_456, 2, phrase()),
        ),
    ];
    for (email, hash) in &held {
        kept(&store, &mut auth, email, hash);
    }
    let checks = |auth: &mut Identity, email: &str| {
        super::CHECKED.take();
        assert_eq!(
            call(auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        let mut checks = super::CHECKED.take();
        checks.sort();
        checks
    };
    // The first refusal of a provider takes what every later one does.
    let mut fresh = store.all();
    let unknown = checks(&mut fresh, "first@example.test");
    assert_eq!(fresh.costs.len(), unknown.len());
    assert_eq!(checks(&mut fresh, "nobody@example.test"), unknown);
    for email in ["own@example.test"]
        .into_iter()
        .chain(held.iter().map(|(email, _)| *email))
    {
        assert_eq!(checks(&mut store.all(), email), unknown, "first {email}");
    }
    store.sql("DELETE FROM auth_attempts");
    // Our own, one for both bcrypt versions of a cost, one more cost, argon2.
    assert_eq!(unknown.len(), 4, "{unknown:?}");
    for email in ["own@example.test"]
        .into_iter()
        .chain(held.iter().map(|(email, _)| *email))
    {
        assert_eq!(checks(&mut auth, email), unknown, "{email}");
    }
    for (email, _) in &held {
        assert!(call(&mut auth, &["auth.login", email, phrase(), "60"]).is_ok());
    }
}

#[test]
fn an_imported_hash_of_our_settings_alone_takes_the_same_work() {
    let store = Store::new();
    let mut auth = store.all();
    let hash = made_elsewhere(argon2::Algorithm::Argon2id, 19_456, 2, phrase());
    kept(&store, &mut auth, JO, &hash);
    let mut checks = |email: &str| {
        super::CHECKED.take();
        assert_eq!(
            call(&mut auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        super::CHECKED.take()
    };
    let unknown = checks("nobody@example.test");
    assert_eq!(unknown.len(), 1, "{unknown:?}");
    assert_eq!(checks(JO), unknown);
}

#[test]
fn a_right_password_refused_for_its_length_takes_the_same_work() {
    let store = Store::new();
    let mut auth = store.all();
    let long = phrase().repeat(5);
    assert!(long.len() > 72);
    kept(&store, &mut auth, JO, &made_by_bcrypt(4, short_phrase()));
    kept(&store, &mut auth, ALEX, &made_by_bcrypt(5, &long));
    let mut checks = |email: &str, password: &str| {
        super::CHECKED.take();
        assert_eq!(
            call(&mut auth, &["auth.login", email, password, "60"]),
            Err("credentials")
        );
        let mut checks = super::CHECKED.take();
        checks.sort();
        checks
    };
    let unknown = checks("nobody@example.test", other_phrase());
    assert_eq!(checks(JO, short_phrase()), unknown);
    assert_eq!(checks(ALEX, &long), unknown);
}

#[test]
fn a_provider_that_began_with_a_right_password_still_takes_the_same_work() {
    let store = Store::new();
    let mut auth = store.all();
    let bcrypt = made_by_bcrypt(4, phrase());
    kept(&store, &mut auth, JO, &bcrypt);
    // Stays, so that its kind is still held after the first one signed in.
    kept(&store, &mut auth, ALEX, &bcrypt);
    let slow = made_by_bcrypt(5, phrase());
    kept(&store, &mut auth, "slow@example.test", &slow);
    let mut fresh = store.all();
    assert!(call(&mut fresh, &["auth.login", JO, phrase(), "60"]).is_ok());
    let checks = |auth: &mut Identity, email: &str| {
        super::CHECKED.take();
        assert_eq!(
            call(auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        let mut checks = super::CHECKED.take();
        checks.sort();
        checks
    };
    let unknown = checks(&mut fresh, "nobody@example.test");
    assert_eq!(unknown.len(), 3, "{unknown:?}");
    let mut known: Vec<&String> = fresh.costs.keys().collect();
    known.sort();
    assert_eq!(known, unknown.iter().collect::<Vec<_>>());
    for email in [JO, ALEX, "slow@example.test"] {
        assert_eq!(checks(&mut fresh, email), unknown, "{email}");
    }
}

#[test]
fn the_wait_is_longer_than_the_slowest_hash_held_takes_here() {
    let store = Store::new();
    let mut auth = store.all();
    let slowest = made_elsewhere(argon2::Algorithm::Argon2id, 65_536, 4, phrase());
    kept(&store, &mut auth, JO, &slowest);
    kept(&store, &mut auth, ALEX, &made_by_bcrypt(4, phrase()));
    // What a check takes here is what the provider measured at its own first
    // one. The wait is compared with that and not with a second measurement, as
    // two runs on a busy machine differ by any amount. The first refusal is of
    // an address that no account has.
    for email in ["nobody@example.test", JO, ALEX] {
        super::CHECKED.take();
        let start = Instant::now();
        assert_eq!(
            call(&mut auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        let took = start.elapsed();
        let mut checks = super::CHECKED.take();
        checks.sort();
        let measured: Vec<&String> = auth.costs.keys().collect();
        assert_eq!(checks.len(), 3, "{email}: {checks:?}");
        assert!(checks.iter().all(|kind| measured.contains(&kind)));
        assert!(checks.iter().any(|kind| kind == super::work_of(&slowest)));
        let held = auth.old_kinds().unwrap();
        let floor = auth.refusal_floor(&held).unwrap();
        // Longer than every check together, so than the slowest one too.
        assert!(floor > auth.costs.values().sum::<Duration>(), "{email}");
        // A sleep is never shorter than asked, so this holds on any machine.
        assert!(took >= floor, "{email}: {took:?} {floor:?}");
    }
}

#[test]
fn one_fewer_checks_run_at_once_than_the_workers_that_serve() {
    for (workers, checks) in [
        ("1", 1),
        ("2", 1),
        ("3", 2),
        ("4", 3),
        ("04", 3),
        ("32", 31),
    ] {
        assert_eq!(turns(Some(workers), 64), checks, "{workers}");
    }
    // Without a usable count it is one.
    assert_eq!(turns(None, 64), 1);
    for text in [
        "",
        "0",
        "33",
        "100",
        "-4",
        "+4",
        " 4",
        "4 ",
        "4\n",
        "4.0",
        "0x4",
        "four",
        "٤",
        "99999999999999999999",
    ] {
        assert_eq!(turns(Some(text), 64), 1, "{text:?}");
    }
}

#[test]
fn no_more_checks_run_at_once_than_there_are_cores() {
    for (workers, cores, checks) in [
        ("8", 2, 2),
        ("8", 7, 7),
        ("8", 64, 7),
        ("4", 2, 2),
        ("32", 4, 4),
        ("2", 8, 1),
        ("8", 1, 1),
        // A count of no cores still leaves one check.
        ("8", 0, 1),
    ] {
        assert_eq!(turns(Some(workers), cores), checks, "{workers} {cores}");
    }
}

#[test]
fn the_worker_count_of_the_host_is_read_from_the_environment() {
    const EXPECTED: &str = "KSCRIPT_TEST_TURNS";
    if let Ok(expected) = std::env::var(EXPECTED) {
        assert_eq!(Store::new().plain().turns.to_string(), expected);
        return;
    }
    // Runs this test again in a process of its own, which has the variable.
    let name = thread::current().name().unwrap().to_owned();
    for (workers, checks) in [
        (None, "1"),
        (Some(""), "1"),
        (Some("2"), "1"),
        (Some("4"), "3"),
        (Some("32"), "31"),
        (Some("33"), "1"),
    ] {
        // No more than the cores of this machine.
        let checks = checks.parse::<usize>().unwrap().min(cores()).to_string();
        let mut again = std::process::Command::new(std::env::current_exe().unwrap());
        again
            .args(["--exact", &name])
            .env(EXPECTED, &checks)
            .env_remove(SERVE_WORKERS);
        if let Some(workers) = workers {
            again.env(SERVE_WORKERS, workers);
        }
        let done = again.output().unwrap();
        let out = String::from_utf8_lossy(&done.stdout);
        assert!(
            done.status.success() && out.contains("1 passed"),
            "{workers:?}: {out}"
        );
    }
}

#[test]
fn forty_callers_at_once_with_old_hashes_get_a_turn_or_a_quick_refusal() {
    // As a host with up to two workers leaves it, and as one with four does.
    for checks in [1, 3] {
        forty_callers(checks);
    }
}

fn forty_callers(checks: i64) {
    let store = Store::new();
    let mut auth = store.all();
    // A check must last long enough for others to arrive during it, also
    // where callers reach the database one after another.
    kept(&store, &mut auth, JO, &made_by_bcrypt(10, phrase()));
    // Records the most turns that were ever held.
    store.sql(match crate::identity::testing::server() {
        None => {
            "CREATE TABLE held(turns INTEGER NOT NULL);
             CREATE TRIGGER held_turns AFTER INSERT ON auth_attempts WHEN NEW.digest='turn'
             BEGIN INSERT INTO held SELECT count(*) FROM auth_attempts WHERE digest='turn'; END"
        }
        Some(_) => {
            "CREATE TABLE held(turns bigint NOT NULL);
             CREATE FUNCTION held_turns() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                 IF NEW.digest='turn' THEN
                     INSERT INTO held SELECT count(*) FROM auth_attempts WHERE digest='turn';
                 END IF;
                 RETURN NEW;
             END $$;
             CREATE TRIGGER held_turns AFTER INSERT ON auth_attempts
                 FOR EACH ROW EXECUTE FUNCTION held_turns()"
        }
    });
    let most = || -> i64 {
        crate::identity::testing::raw(store.file())
            .query_row("SELECT max(turns) FROM held", [], |r| r.get(0))
            .unwrap()
    };
    let emails = [JO, "nobody@example.test"];
    auth.turns = checks;
    let workers: Vec<Identity> = (0..40)
        .map(|_| {
            let mut worker = store.all();
            worker.turns = checks;
            worker
        })
        .collect();
    let start = std::sync::Barrier::new(workers.len());
    let answers: Vec<_> = std::thread::scope(|scope| {
        let callers: Vec<_> = workers
            .into_iter()
            .enumerate()
            .map(|(n, mut worker)| {
                let start = &start;
                scope.spawn(move || {
                    start.wait();
                    call(
                        &mut worker,
                        &["auth.login", emails[n % 2], other_phrase(), "60"],
                    )
                })
            })
            .collect();
        callers.into_iter().map(|c| c.join().unwrap()).collect()
    });
    for answer in &answers {
        assert!(matches!(answer, Err("busy" | "credentials")), "{answer:?}");
    }
    assert!(answers.contains(&Err("busy")));
    assert!(answers.contains(&Err("credentials")));
    // How many overlap is up to the machine. That the last turn is given and
    // none past it, `each_server_holds_to_the_turns_of_its_own_worker_count` shows.
    assert!((1..=checks).contains(&most()), "{}", most());

    // Every turn was given back. With every turn held, a known and an
    // unknown account get the same refusal, and no attempt is counted.
    assert_eq!(store.count("auth_attempts WHERE digest='turn'"), 0);
    store.sql("DELETE FROM auth_attempts");
    let hold = "INSERT INTO auth_attempts(digest,expires_at) VALUES('turn',unixepoch('subsec')+9)";
    for _ in 0..checks {
        store.sql(hold);
    }
    for email in emails {
        for password in [phrase(), other_phrase()] {
            assert_eq!(
                call(&mut auth, &["auth.login", email, password, "60"]),
                Err("busy")
            );
        }
    }
    assert_eq!(store.count("auth_attempts"), checks);
    // A turn that was never given back runs out, and the old hash goes.
    store.sql("UPDATE auth_attempts SET expires_at=0");
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    // Without old hashes there are no turns.
    for _ in 0..checks {
        store.sql(hold);
    }
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
}

#[test]
fn a_turn_that_cannot_be_asked_for_is_busy_and_not_counted() {
    let store = Store::new();
    let mut auth = store.all();
    kept(&store, &mut auth, JO, &made_by_bcrypt(4, phrase()));
    let writer = crate::identity::testing::raw(store.file());
    // Longer than the provider waits for the database.
    let held = writer.write().unwrap();
    let sign = |auth: &mut Identity| call(auth, &["auth.login", JO, phrase(), "60"]).map(|_| ());
    assert_eq!(sign(&mut auth), Err("busy"));
    drop(held);
    assert_eq!(store.count("auth_attempts"), 0);
    assert_eq!(sign(&mut auth), Ok(()));
}

#[test]
fn each_server_holds_to_the_turns_of_its_own_worker_count() {
    let store = Store::new();
    let mut two = store.all();
    register(&mut two, ALEX);
    kept(&store, &mut two, JO, &made_by_bcrypt(4, phrase()));
    let mut four = store.all();
    four.turns = 3;
    let held = "auth_attempts WHERE digest='turn'";
    let hold = || {
        store.sql(
            "INSERT INTO auth_attempts(digest,expires_at) VALUES('turn',unixepoch('subsec')+9)",
        )
    };
    let wrong = |auth: &mut Identity| call(auth, &["auth.login", ALEX, other_phrase(), "60"]);
    hold();
    assert_eq!(wrong(&mut two), Err("busy"));
    assert_eq!(wrong(&mut four), Err("credentials"));
    hold();
    assert_eq!(wrong(&mut four), Err("credentials"));
    // The last of three turns was taken and given back.
    assert_eq!(store.count(held), 2);
    hold();
    assert_eq!(wrong(&mut four), Err("busy"));
    // Turns that ran out free their places.
    store.sql("UPDATE auth_attempts SET expires_at=0 WHERE digest='turn'");
    assert_eq!(wrong(&mut two), Err("credentials"));
    assert_eq!(store.count(held), 0);
}

#[test]
fn two_first_sign_ins_at_once_both_succeed_with_two_turns() {
    let store = Store::new();
    let mut auth = store.all();
    let old = made_elsewhere(argon2::Algorithm::Argon2id, 65_536, 4, phrase());
    kept(&store, &mut auth, JO, &old);
    let ready = std::sync::Barrier::new(2);
    let both = [auth, store.all()];
    thread::scope(|scope| {
        let ready = &ready;
        let signing: Vec<_> = both
            .into_iter()
            .map(|mut auth| {
                auth.turns = 2;
                scope.spawn(move || {
                    ready.wait();
                    call(&mut auth, &["auth.login", JO, phrase(), "60"]).map(|_| ())
                })
            })
            .collect();
        for one in signing {
            assert_eq!(one.join().unwrap(), Ok(()));
        }
    });
    assert_eq!(store.count("auth_attempts WHERE digest='turn'"), 0);
}

#[test]
fn a_signed_in_check_without_a_turn_is_not_counted() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    store.sql(&format!(
        "UPDATE users SET password_hash='{}';
         DELETE FROM auth_attempts;
         INSERT INTO auth_attempts(digest,expires_at) VALUES('turn',unixepoch('subsec')+9)",
        made_by_bcrypt(4, phrase())
    ));
    let change = [phrase(), other_phrase()];
    assert_eq!(
        post(&mut auth, "auth.deleteAccount", &session, &[phrase()]),
        Err("busy")
    );
    assert_eq!(
        post(&mut auth, "auth.changePassword", &session, &change),
        Err("busy")
    );
    assert_eq!(store.count("auth_attempts"), 1);
    // A turn that ends later than a new one would is dropped. An attempt that
    // is refused gives its turn back.
    store.sql("UPDATE auth_attempts SET expires_at=unixepoch('subsec')+3600");
    for _ in 0..6 {
        assert_eq!(
            post(&mut auth, "auth.deleteAccount", &session, &[other_phrase()]),
            Err("credentials")
        );
    }
    assert_eq!(store.count("auth_attempts WHERE digest='turn'"), 0);
    store.sql("DELETE FROM auth_attempts");
    assert!(post(&mut auth, "auth.changePassword", &session, &change).is_ok());
}

#[test]
fn a_bcrypt_password_over_72_bytes_is_reset_and_never_taken_over() {
    let store = Store::new();
    let mut auth = store.all();
    let long = format!("{}{}", phrase().repeat(4), "the end that bcrypt never read");
    assert!(long.len() > 72);
    let old = made_by_bcrypt(4, &long);
    kept(&store, &mut auth, JO, &old);
    let other = format!("{}{}", &long[..72], "another end");
    assert_eq!(
        call(&mut auth, &["auth.login", JO, &other, "60"]),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.login", JO, &long, "60"]),
        Err("credentials")
    );
    let stored: String = crate::identity::testing::raw(store.file())
        .query_row("SELECT password_hash FROM users", [], |r| r.get(0))
        .unwrap();
    assert_eq!(stored, old);
    assert_eq!(store.mails("password-reset-v1").len(), 1);
    // 72 bytes are all checked, so such a password is taken over.
    let whole = long[..72].to_owned();
    kept(&store, &mut auth, ALEX, &made_by_bcrypt(4, &whole));
    assert!(call(&mut auth, &["auth.login", ALEX, &whole, "60"]).is_ok());
}

#[test]
fn the_second_of_two_first_sign_ins_at_once_asks_again() {
    let store = Store::new();
    let mut auth = store.all();
    let old = made_elsewhere(argon2::Algorithm::Argon2id, 65_536, 4, phrase());
    // Every check takes a turn for as long as any old hash is held.
    kept(&store, &mut auth, JO, &old);
    let mut second = store.all();
    let sign = |auth: &mut Identity, email: &str| {
        call(auth, &["auth.login", email, phrase(), "60"]).map(|_| ())
    };
    // Nothing outside can hold a check still, and a quick one can end before
    // the second has asked. So two sign in at once until they did overlap.
    let asked_again = (0..20).any(|attempt| {
        let email = format!("first{attempt}@site.test");
        kept(&store, &mut auth, &email, &old);
        let (first, answer) = std::thread::scope(|scope| {
            let first = scope.spawn(|| sign(&mut auth, &email));
            // The second asks while the first is being checked.
            while store.count("auth_attempts WHERE digest='turn'") == 0 && !first.is_finished() {
                std::thread::sleep(Duration::from_millis(1));
            }
            let asking = scope.spawn(|| sign(&mut second, &email));
            // A limit that holds only sometimes would let both be checked here.
            while !asking.is_finished() {
                assert!(store.count("auth_attempts WHERE digest='turn'") <= 1);
                std::thread::sleep(Duration::from_millis(1));
            }
            (first.join().unwrap(), asking.join().unwrap())
        });
        assert_eq!(first, Ok(()));
        // Let in only where the first had given its turn back.
        assert!(matches!(answer, Ok(()) | Err("busy")), "{answer:?}");
        answer == Err("busy")
    });
    assert!(asked_again);
    assert_eq!(sign(&mut second, JO), Ok(()));
}

#[test]
fn imported_accounts_keep_only_hashes_of_our_own_kind() {
    let store = Store::new();
    let mut auth = store.all();
    let own = hash_password(phrase()).unwrap();
    let import = |auth: &mut Identity, email: &str, hash: &str| {
        let facts = r#"{"old_id":"7"}"#;
        app(
            &store,
            auth,
            "import",
            &[email, hash, "Jo", facts, "1600000000000", ""],
        )
    };
    let made = import(&mut auth, JO, &own).unwrap();
    assert_eq!(
        made[3..],
        [
            "Jo",
            r#"{"old_id":"7"}"#,
            "1600000000000",
            &made[6],
            "",
            "1"
        ]
    );
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    assert_eq!(import(&mut auth, "JO@example.test", &own), Err("duplicate"));
    let foreign = [
        "$2b$12$abcdefghijklmnopqrstuuK0Zz1Zz1Zz1Zz1Zz1Zz1Zz1Zz1Zz1Zz".to_owned(),
        own.replace("m=19456", "m=1048576"),
        own.replace("t=2", "t=9"),
        own.replace("argon2id", "argon2i"),
        String::new(),
        "!".into(),
    ];
    for (n, hash) in foreign.iter().enumerate() {
        let email = format!("person{n}@example.test");
        let made = import(&mut auth, &email, hash).unwrap();
        assert_eq!(made[8], "0");
        for password in [phrase(), "!", hash] {
            assert_eq!(
                call(&mut auth, &["auth.login", &email, password, "60"]),
                Err("credentials")
            );
        }
    }
    // None of this used the allowance of the sign-up form.
    register(&mut auth, ALEX);

    // The owner of a short password gets a mail to choose a longer one. The
    // answer is the same as for a wrong password.
    let short = hash_password(short_phrase()).unwrap();
    let email = "short@example.test";
    import(&mut auth, email, &short).unwrap();
    let refused = call(&mut auth, &["auth.login", email, "wrong", "60"]);
    assert_eq!(store.files(), 0);
    assert_eq!(
        call(&mut auth, &["auth.login", email, short_phrase(), "60"]),
        refused
    );
    let code = store.code("password-reset-v1");
    let visitor = guest(&mut auth);
    post(
        &mut auth,
        "auth.resetPassword",
        &visitor,
        &[&code, other_phrase()],
    )
    .unwrap();
    assert!(call(&mut auth, &["auth.login", email, other_phrase(), "60"]).is_ok());

    let later = "99999999999999";
    for args in [
        ["x@example.test", "", "", "{}", later, ""],
        ["x@example.test", "", "", "{}", "", later],
        ["x@example.test", "", "", "{}", "-1", ""],
        ["bad", "", "", "{}", "", ""],
    ] {
        assert_eq!(app(&store, &mut auth, "import", &args), Err("input"));
    }
}

#[test]
fn an_account_without_a_password_takes_as_long_to_refuse() {
    let store = Store::new();
    let mut auth = store.all();
    // Without an outbox there is no padding to hide behind.
    auth.outbox = None;
    register(&mut auth, JO);
    app(&store, &mut auth, "create", &[ALEX, "", "", "{}", "0"]).unwrap();
    let mut time = |email: &str| {
        let start = Instant::now();
        assert_eq!(
            call(&mut auth, &["auth.login", email, other_phrase(), "60"]),
            Err("credentials")
        );
        start.elapsed()
    };
    // In turns, so that a busy moment of the machine slows both.
    let (known, without): (Vec<_>, Vec<_>) = (0..5).map(|_| (time(JO), time(ALEX))).unzip();
    let (known, without) = (*known.iter().min().unwrap(), *without.iter().min().unwrap());
    assert!(without * 2 > known, "{without:?} against {known:?}");
}

#[test]
fn mail_settings_are_checked_before_anything_is_sent() {
    let store = Store::new();
    let with = |change: &dyn Fn(&mut Value)| {
        let mut settings = mail();
        change(&mut settings);
        store.open(&[], settings).map(|_| ())
    };
    assert_eq!(with(&|_| {}), Ok(()));
    assert_eq!(with(&|m| m["paths"] = json!({"signIn": "/in"})), Ok(()));
    let text = |text: &str| json!({"subject": "Hi", "text": text});
    assert_eq!(
        with(&|m| m["texts"] = json!({"signIn": text("{link}")})),
        Ok(())
    );
    assert_eq!(
        with(&|m| m["texts"] = json!({"notice": text("Changed")})),
        Ok(())
    );
    for site in [
        "http://shop.example",
        "http://127.0.0.1:80",
        "https://shop.example/",
        "https://Shop.example",
        "https://shop.example/a",
        "https://a@shop.example",
        "shop.example",
    ] {
        assert!(with(&|m| m["site"] = json!(site)).is_err(), "{site}");
    }
    // The site of a person who develops. It mails nobody.
    for site in [
        "http://localhost",
        "http://127.0.0.1:8000",
        "http://[::1]:1",
    ] {
        assert_eq!(with(&|m| m["site"] = json!(site)), Ok(()), "{site}");
        let sent = with(&|m| {
            m["site"] = json!(site);
            m["mailer"] = json!("shop");
        });
        assert!(sent.is_err(), "{site}");
    }
    for site in [
        "http://localhost:0",
        "http://localhost:08",
        "http://localhost:65536",
        "http://localhost.example",
        "http://localhost@shop.example",
        "http://localhost:80@shop.example",
        "http://localhost/",
        "http://localhost.",
        "HTTP://localhost",
        "https://localhost:8000/",
    ] {
        assert!(with(&|m| m["site"] = json!(site)).is_err(), "{site}");
    }
    for path in [
        "in",
        "//other.example",
        "/in?x=1",
        "/in#x",
        "/a b",
        "/\\other",
        "",
    ] {
        assert!(
            with(&|m| m["paths"] = json!({"signIn": path})).is_err(),
            "{path}"
        );
    }
    assert!(with(&|m| m["texts"] = json!({"signIn": text("no link")})).is_err());
    assert!(with(&|m| m["texts"] = json!({"notice": text("{link}")})).is_err());
    assert!(
        with(&|m| m["texts"] = json!({"signIn": {"subject": "a\nb", "text": "{link}"}})).is_err()
    );
    assert!(with(&|m| m["from"] = json!("nobody")).is_err());
    assert!(with(&|m| m["other"] = json!(1)).is_err());
    // A link needs the outbox, and the times have limits.
    let settings = || serde_json::from_value::<MailSettings>(mail()).unwrap();
    assert!(
        store
            .plain()
            .with_accounts(None, Some((settings(), None)), None)
            .is_err()
    );
    for (seconds, ok) in [(299, false), (300, true), (3600, true), (3601, false)] {
        let codes: Lifetimes = serde_json::from_value(json!({"signIn": seconds})).unwrap();
        assert_eq!(
            store.plain().with_accounts(None, None, Some(codes)).is_ok(),
            ok
        );
    }
    // Without `accountMail` there is no code to ask for, whoever asks.
    let mut auth = store
        .plain()
        .with_recovery_outbox(store.outbox().to_str())
        .unwrap();
    register(&mut auth, JO);
    let visitor = guest(&mut auth);
    assert_eq!(
        post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]),
        Err("denied")
    );
    // A reset message then looks as it always did.
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let message = &store.mails("password-reset-v1")[0];
    let mut fields: Vec<_> = message.as_object().unwrap().keys().cloned().collect();
    fields.sort();
    assert_eq!(fields, ["address", "code", "expiresAt", "kind"]);
}

/// A mail service on the loopback address that answers with the next status.
fn receiver(answers: Vec<u16>) -> (String, mpsc::Receiver<(String, Value)>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let origin = format!("http://{}", listener.local_addr().unwrap());
    let (sent, received) = mpsc::channel();
    thread::spawn(move || {
        for status in answers {
            let (mut stream, _) = listener.accept().unwrap();
            stream
                .set_read_timeout(Some(Duration::from_secs(5)))
                .unwrap();
            let mut data = vec![];
            let mut buffer = [0; 4096];
            let (head, body) = loop {
                let n = stream.read(&mut buffer).unwrap();
                data.extend_from_slice(&buffer[..n]);
                let text = String::from_utf8_lossy(&data).into_owned();
                if let Some((head, body)) = text.split_once("\r\n\r\n") {
                    let length: usize = head
                        .lines()
                        .find_map(|l| {
                            l.to_ascii_lowercase()
                                .strip_prefix("content-length: ")?
                                .parse()
                                .ok()
                        })
                        .unwrap();
                    if body.len() >= length {
                        break (head.to_owned(), body.to_owned());
                    }
                }
            };
            let reply =
                format!("HTTP/1.1 {status} X\r\ncontent-length: 0\r\nconnection: close\r\n\r\n");
            stream.write_all(reply.as_bytes()).unwrap();
            sent.send((head, serde_json::from_str(&body).unwrap()))
                .unwrap();
        }
    });
    (origin, received)
}

/// `shop` as the settings of `mail` have it, with `default` for the others.
fn mailer(store: &Store, default: &str, origin: &str) -> Option<Arc<Mailer>> {
    let settings = json!({
        "default": default, "from": {"email": "shop@shop.example"},
        "mailers": {"shop": {"transport": "sendgrid", "origin": origin, "key": "SG.fixture"}}
    });
    let state = State::new(store.root.join("state.sqlite"));
    let mail = mail::Mail::open(Some(serde_json::from_value(settings).unwrap()), state).unwrap();
    assert!(mail.sender("other").is_err());
    mail.sender("shop").unwrap()
}

#[test]
fn no_link_leaves_where_no_letter_does() {
    let store = Store::new();
    for default in ["log", "fake"] {
        assert!(mailer(&store, default, "http://127.0.0.1:9").is_none());
    }
}

fn until(what: &str, ready: impl Fn() -> bool) {
    let start = Instant::now();
    while !ready() {
        assert!(start.elapsed() < Duration::from_secs(20), "{what}");
        thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn the_provider_sends_and_tries_again() {
    let store = Store::new();
    let (origin, received) = receiver(vec![500, 202, 202]);
    let mut auth = store
        .open_with(&ALL, mail(), mailer(&store, "shop", &origin))
        .unwrap();
    register(&mut auth, JO);
    let wait = Duration::from_secs(20);
    let visitor = guest(&mut auth);
    // Nothing goes out for an address without an account.
    post(
        &mut auth,
        "auth.requestCode",
        &visitor,
        &["signIn", "nobody@example.test"],
    )
    .unwrap();
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    let (head, first) = received.recv_timeout(wait).unwrap();
    assert!(head.starts_with("POST /v3/mail/send ") && head.contains("Bearer SG.fixture"));
    assert_eq!(first["personalizations"], json!([{"to": [{"email": JO}]}]));
    assert_eq!(first["from"], json!({"email": "accounts@shop.example"}));
    // The refused message stays, and the operator can see the status.
    let error = store.outbox().join("ks-mail-error.json");
    let status = |file: &Path| -> Value {
        fs::read(file)
            .ok()
            .and_then(|text| serde_json::from_slice::<Value>(&text).ok())
            .map_or(Value::Null, |v| v["status"].clone())
    };
    until("the refusal is written down", || status(&error) == 500);
    let claim = || {
        fs::read_dir(store.outbox())
            .unwrap()
            .map(|e| e.unwrap().path())
            .find(|p| p.extension().is_some_and(|e| e == "claim"))
    };
    let held = claim().unwrap();
    let name = held.file_name().unwrap().to_str().unwrap();
    let aged = format!("{}.1700000000.claim", name.split_once('.').unwrap().0);
    fs::rename(&held, store.outbox().join(aged)).unwrap();
    let (_, second) = received.recv_timeout(wait).unwrap();
    assert_eq!(first, second);
    until("the outbox is empty", || store.files() == 0);
    let text = second["content"][0]["value"].as_str().unwrap();
    let code = text.split("code=").nth(1).unwrap()[..64].to_owned();
    post(
        &mut auth,
        "auth.redeemCode",
        &visitor,
        &["signIn", &code, "600", ""],
    )
    .unwrap();

    // A dead code is not sent, and neither is an expired message.
    let later = (std::time::SystemTime::now() + Duration::from_secs(600))
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_millis() as u64;
    for expires in [1, later] {
        let message =
            json!({"kind": "sign-in-v1", "address": JO, "code": code, "expiresAt": expires});
        let path = store
            .outbox()
            .join(format!("ks-sign-in-{}.json", digest(&format!("{expires}"))));
        fs::write(&path, message.to_string()).unwrap();
        fs::File::options()
            .write(true)
            .open(&path)
            .unwrap()
            .set_modified(std::time::SystemTime::now() - Duration::from_secs(60))
            .unwrap();
    }
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let (_, third) = received.recv_timeout(wait).unwrap();
    assert!(
        third["content"][0]["value"]
            .as_str()
            .unwrap()
            .contains("/reset-password?code=")
    );
    until("only live messages were kept", || store.files() == 0);
}

#[test]
fn an_interrupted_upgrade_is_finished() {
    // Only a file has upgrades.
    if crate::identity::testing::server().is_some() {
        return;
    }
    let store = Store::new();
    let mut auth = store.plain();
    let made = register(&mut auth, JO);
    drop(auth);
    store.sql("ALTER TABLE users DROP COLUMN verified_at; ALTER TABLE browsers DROP COLUMN method; DROP TABLE codes;");
    let mut auth = store.plain();
    let login = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.user", &login[1], "v2"]).unwrap(),
        made
    );
    let db = crate::identity::testing::raw(store.file());
    let version: i64 = db
        .query_row("PRAGMA user_version", params![], |r| r.get(0))
        .unwrap();
    assert_eq!(version, 1);
}

#[path = "feed_service.rs"]
mod feed;
#[cfg(test)]
#[path = "sessions_service.rs"]
mod sessions;

#[path = "accounts_attacks.rs"]
mod attacks;
