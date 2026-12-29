use super::*;
use crate::identity::{Identity, testing};
use std::{cell::RefCell, fs, path::PathBuf};

const ISSUER: &str = "https://id.example.test";
const APPS: [App<'static>; 2] = [
    App {
        id: "shop",
        name: "<b>Shop</b>",
        notice: Some("https://shop.example.test/notice"),
        export: Some("https://shop.example.test/export"),
        subscriptions: None,
        trusted: true,
    },
    App {
        id: "books",
        name: "Books",
        notice: None,
        export: Some("http://books.example.test/export"),
        subscriptions: None,
        trusted: false,
    },
];

/// The folder of a test, removed when dropped.
struct Root(PathBuf);

impl Drop for Root {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

struct Store {
    identity: Identity,
    db: Db,
    /// Of every person here, made for this run.
    password: String,
    /// Last, so that the database is closed first: Windows removes no open file.
    _root: Root,
}

impl Store {
    fn new() -> Self {
        let root = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(crate::identity::token().unwrap());
        let builder = &mut fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder.create(&root).unwrap();
        let path = root.join("id.sqlite");
        let identity = Identity::open(path.to_str().unwrap(), Default::default()).unwrap();
        let db = testing::raw(path);
        // A store on a server has these tables from the start.
        if db.file().is_some() {
            db.batch(super::super::FILE_TABLES).unwrap();
        }
        let password = crate::identity::token().unwrap();
        Self {
            identity,
            db,
            password,
            _root: Root(root),
        }
    }

    /// A signed-in person: the secret, the form token and the account.
    fn person(&mut self, email: &str) -> (String, String, i64) {
        let password = self.password.clone();
        self.person_with(email, &password)
    }

    fn person_with(&mut self, email: &str, password: &str) -> (String, String, i64) {
        let mut call = |fields: &[&str]| {
            let fields: Vec<String> = fields.iter().map(|s| s.to_string()).collect();
            self.identity.call(&fields).unwrap()
        };
        call(&["auth.register", email, password]);
        let guest = call(&["auth.beginBrowser"]);
        let signed = call(&[
            "auth.browserLogin",
            &guest[0],
            &guest[2],
            email,
            password,
            "60",
        ]);
        let secret = signed[0].clone();
        let proof = call(&["auth.browser", &secret])[0].clone();
        let user = accounts::signed_in(&self.db, &secret).unwrap();
        (secret, proof, user)
    }

    fn grant(&self, user: i64, client: &str) {
        self.db
            .execute(
                "INSERT INTO oidc_grants VALUES (?1,?2,'openid profile',100,9999999999,1)",
                params![user, client],
            )
            .unwrap();
    }

    fn waiting(&self) -> usize {
        self.db
            .query("SELECT client FROM oidc_notices", [""; 0])
            .unwrap()
            .len()
    }
}

fn wire(post: Post<'_>) -> Wire<'_> {
    Wire {
        issuer: ISSUER,
        sign: &sign,
        post,
    }
}

fn sign(typ: &str, claims: &Value) -> Result<String, &'static str> {
    Ok(json!({"typ": typ, "claims": claims}).to_string())
}

fn never(_: Url, _: &str, _: String) -> Result<(u16, Vec<u8>), &'static str> {
    panic!("nothing is sent")
}

#[test]
fn a_person_sees_and_disconnects_only_their_own_apps() {
    let mut store = Store::new();
    let (ann, ann_proof, ann_id) = store.person("ann@example.test");
    let (bob, bob_proof, bob_id) = store.person("bob@example.test");
    store.grant(ann_id, "shop");
    store.grant(bob_id, "books");
    let found = listed(&store.db, &ann, &APPS).unwrap();
    assert_eq!(found, ["shop", "<b>Shop</b>", "openid profile", "100", "1"]);
    assert_eq!(listed(&store.db, "nobody", &APPS), Err("credentials"));
    // Somebody else's app, an unknown one: the same answer, and nothing gone.
    let theirs = disconnect_own(&store.db, &ann, &ann_proof, "books");
    let unknown = disconnect_own(&store.db, &ann, &ann_proof, "nothing");
    assert_eq!((theirs, unknown), (Ok(vec![]), Ok(vec![])));
    assert_eq!(listed(&store.db, &bob, &APPS).unwrap().len(), 5);
    // A forged form: no token, or the token of another session.
    for proof in ["", bob_proof.as_str()] {
        assert_eq!(
            disconnect_own(&store.db, &ann, proof, "shop"),
            Err("credentials")
        );
    }
    assert_eq!(listed(&store.db, &ann, &APPS).unwrap().len(), 5);
    disconnect_own(&store.db, &ann, &ann_proof, "shop").unwrap();
    assert!(listed(&store.db, &ann, &APPS).unwrap().is_empty());
}

#[test]
fn only_https_addresses_of_the_public_internet_are_called() {
    for uri in [
        "http://shop.example.test/n",
        "https://user@shop.example.test/n",
        "https://shop.example.test/n#part",
        "https://127.0.0.1/n",
        "https://[::1]/n",
        "https://10.0.0.5/n",
        "https://169.254.169.254/latest",
        "file:///etc/passwd",
        "shop.example.test",
    ] {
        assert!(address(uri).is_err(), "{uri}");
    }
    assert!(address("https://shop.example.test:8443/n?a=1").is_ok());
    // A name that leads to this machine is refused when it is looked up.
    let out = Outbound::new().unwrap();
    for uri in ["https://localhost:9/n", "http://shop.example.test/n"] {
        let url = Url::parse(uri).unwrap();
        assert!(
            out.post(url, "application/jwt", String::new()).is_err(),
            "{uri}"
        );
    }
}

#[test]
fn a_notice_waits_outlives_the_account_and_is_tried_a_bounded_number_of_times() {
    let mut store = Store::new();
    let (_, _, user) = store.person("ann@example.test");
    store.grant(user, "shop");
    store.grant(user, "books");
    let tx = store.db.write().unwrap();
    gone(&tx, user).unwrap();
    tx.execute("DELETE FROM users WHERE id=?1", [user]).unwrap();
    assert!(grants_of(&tx, user).unwrap().is_empty());
    tx.commit().unwrap();
    assert_eq!(store.waiting(), 2);
    // The app without an address for notices is dropped, unsent.
    let found = notify(&store.db, &APPS, wire(&never)).unwrap();
    assert_eq!(found, ["dropped", "books"]);
    let sent = RefCell::new(Vec::new());
    let refuses = |url: Url, content: &str, body: String| {
        sent.borrow_mut()
            .push((url.to_string(), content.to_owned(), body));
        Ok((302, Vec::new()))
    };
    let found = notify(&store.db, &APPS, wire(&refuses)).unwrap();
    assert_eq!(found, ["failed", "shop"]);
    // Not due again at once.
    let found = notify(&store.db, &APPS, wire(&never)).unwrap();
    assert_eq!(found, ["none", ""]);
    let (url, content, body) = sent.borrow()[0].clone();
    assert_eq!(url, "https://shop.example.test/notice");
    assert_eq!(content, "application/secevent+jwt");
    let body: Value = serde_json::from_str(&body).unwrap();
    assert_eq!(body["typ"], "secevent+jwt");
    assert_eq!(body["claims"]["aud"], "shop");
    assert_eq!(body["claims"]["iss"], ISSUER);
    assert!(body["claims"]["events"][PURGED].is_object());
    assert!(body["claims"].get("exp").is_none());
    for turn in 1..TRIES {
        store
            .db
            .execute("UPDATE oidc_notices SET due_at=0", [""; 0])
            .unwrap();
        let found = notify(&store.db, &APPS, wire(&refuses)).unwrap();
        let expected = if turn + 1 < TRIES {
            "failed"
        } else {
            "dropped"
        };
        assert_eq!(found[0], expected, "try {turn}");
    }
    assert_eq!(store.waiting(), 0);
}

#[test]
fn only_an_app_that_the_person_let_in_is_asked_about_them() {
    let mut store = Store::new();
    let (ann, ann_proof, ann_id) = store.person("ann@example.test");
    let (bob, bob_proof, bob_id) = store.person("bob@example.test");
    store.grant(ann_id, "shop");
    store.grant(bob_id, "books");
    let answer = |_: Url, _: &str, body: String| {
        let body: Value = serde_json::from_str(&body).unwrap();
        assert_eq!(body["typ"], "data-export-query+jwt");
        assert!(body["claims"]["exp"].is_i64());
        Ok((200, br#"{"orders":[]}"#.to_vec()))
    };
    let asked = |who: &str, client: &str, kind: &str, post: Post| {
        let proof = if who == ann { &ann_proof } else { &bob_proof };
        ask(&store.db, who, proof, &APPS, client, kind, wire(post))
    };
    let forged = ask(
        &store.db,
        &ann,
        &bob_proof,
        &APPS,
        "shop",
        "data_export",
        wire(&never),
    );
    assert_eq!(forged, Err("credentials"));
    assert_eq!(
        asked(&ann, "shop", "data_export", &answer),
        Ok(vec![r#"{"orders":[]}"#.into()])
    );
    assert_eq!(asked(&bob, "shop", "data_export", &never), Err("missing"));
    assert_eq!(asked(&ann, "shop", "subscriptions", &never), Err("missing"));
    assert_eq!(asked(&ann, "shop", "password", &never), Err("operation"));
    // An address of the settings that is not HTTPS is never called.
    assert_eq!(
        asked(&bob, "books", "data_export", &never),
        Err("configuration")
    );
    let moved = |_: Url, _: &str, _: String| Ok((302, b"{}".to_vec()));
    assert_eq!(asked(&ann, "shop", "data_export", &moved), Err("network"));
}

#[test]
fn deleting_an_account_keeps_a_notice_and_needs_no_provider() {
    for provider in [false, true] {
        let mut store = Store::new();
        if !provider {
            // A server has the tables from the start, so only a file is without.
            if store.db.file().is_none() {
                continue;
            }
            store.db.batch("DROP TABLE oidc_notices").unwrap();
        }
        let (secret, proof, user) = store.person("ann@example.test");
        if provider {
            store.grant(user, "shop");
        }
        let fields: Vec<String> = [
            "auth.deleteAccount",
            &secret,
            &proof,
            &store.password,
        ]
        .iter()
        .map(|s| s.to_string())
        .collect();
        store.identity.call(&fields).unwrap();
        assert!(
            store
                .db
                .query("SELECT id FROM users", [""; 0])
                .unwrap()
                .is_empty()
        );
        if provider {
            assert_eq!(store.waiting(), 1);
        }
    }
}

#[test]
fn an_active_subscription_or_no_answer_refuses_a_deletion() {
    let mut store = Store::new();
    let (ann, _, ann_id) = store.person("ann@example.test");
    store.grant(ann_id, "shop");
    let apps = [App {
        subscriptions: Some("https://shop.example.test/subscriptions"),
        ..APPS[0]
    }];
    let answers = |status: u16, body: &'static str| {
        move |_: Url, _: &str, _: String| Ok((status, body.as_bytes().to_vec()))
    };
    for (status, body, expected) in [
        (200, r#"{"active":false}"#, Ok(())),
        (200, r#"{"active":true}"#, Err("subscribed")),
        (200, r#"{}"#, Err("unavailable")),
        (500, r#"{"active":false}"#, Err("unavailable")),
    ] {
        let post = answers(status, body);
        assert_eq!(
            unsubscribed(&store.db, &ann, &apps, wire(&post)),
            expected,
            "{status} {body}"
        );
    }
    let silent = |_: Url, _: &str, _: String| Err("network");
    assert_eq!(
        unsubscribed(&store.db, &ann, &apps, wire(&silent)),
        Err("unavailable")
    );
    // An app that was disconnected is no longer asked.
    disconnect(&store.db, ann_id, "shop").unwrap();
    assert_eq!(unsubscribed(&store.db, &ann, &apps, wire(&silent)), Ok(()));
}

#[test]
fn a_wrong_password_is_refused_before_any_app_is_asked() {
    let mut store = Store::new();
    // Made for this run: one is the account's, the other is not.
    let right = crate::identity::token().unwrap();
    let wrong = crate::identity::token().unwrap();
    let (ann, proof, _) = store.person_with("ann@example.test", &right);
    store
        .db
        .execute("UPDATE browsers SET auth_at=1, passkey_at=NULL", [""; 0])
        .unwrap();
    let ask = crate::idp::before_deletion(&mut store.identity, &ann, &proof, &wrong);
    assert_eq!(ask, Err("credentials"));
    let ask = crate::idp::before_deletion(&mut store.identity, &ann, &proof, &right);
    assert_eq!(ask, Ok(()));
}
