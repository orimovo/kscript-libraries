//! Guests without a row, values in a session and named tokens, on the
//! provider's own frames. Run with
//! cargo test --locked --manifest-path services/Cargo.toml accounts_tests::sessions
use super::{super::TokenLimits, *};

const DAY_MS: i64 = 86_400_000;

pub(super) fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64
}

fn put(
    auth: &mut Identity,
    secret: &str,
    key: &str,
    value: &str,
) -> Result<Vec<String>, &'static str> {
    call(auth, &["auth.values.put", secret, key, value])
}

fn get(auth: &mut Identity, secret: &str, key: &str) -> Result<String, &'static str> {
    call(auth, &["auth.values.get", secret, key]).map(|mut values| values.remove(0))
}

/// ID, secret and end.
fn make(auth: &mut Identity, session: &(String, String), name: &str, ttl: &str) -> Vec<String> {
    post(auth, "auth.token.create", session, &[name, phrase(), ttl]).unwrap()
}

fn listed(auth: &mut Identity, secret: &str) -> Vec<Vec<String>> {
    let values = call(auth, &["auth.token.list", secret]).unwrap();
    assert_eq!(values.len() % 6, 0);
    values.chunks(6).map(<[String]>::to_vec).collect()
}

#[test]
fn visitors_who_only_look_leave_no_row() {
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let rows = || -> Vec<i64> {
        [
            "browsers",
            "sessions",
            "spent_guests",
            "session_values",
            "auth_attempts",
            "settings",
        ]
        .iter()
        .map(|table| store.count(table))
        .collect()
    };
    let before = rows();
    let mut last = guest(&mut auth);
    for _ in 0..10_000 {
        last = guest(&mut auth);
        assert_eq!(
            call(&mut auth, &["auth.browser", &last.0]).unwrap(),
            [last.1.clone()]
        );
    }
    post(&mut auth, "auth.browserPost", &last, &[]).unwrap();
    assert_eq!(get(&mut auth, &last.0, "theme"), Err("missing"));
    assert_eq!(rows(), before);

    // One changed digit anywhere, and it is not ours.
    for at in 0..64 {
        let digit = if last.0.as_bytes()[at] == b'0' {
            "1"
        } else {
            "0"
        };
        let mut other = last.0.clone();
        other.replace_range(at..=at, digit);
        assert_eq!(
            call(&mut auth, &["auth.browser", &other]),
            Err("credentials")
        );
        let forged = (other.clone(), super::super::csrf(&other));
        assert_eq!(
            post(&mut auth, "auth.browserPost", &forged, &[]),
            Err("credentials")
        );
    }
    // A guest of another identity file is a stranger here.
    let elsewhere = Store::new();
    let other = guest(&mut elsewhere.plain());
    assert_eq!(
        call(&mut auth, &["auth.browser", &other.0]),
        Err("credentials")
    );

    for (end, answer) in [(now() + 60, Ok(1)), (now() - 1, Err("credentials"))] {
        let secret = auth.guests.issue(end).unwrap();
        assert_eq!(
            call(&mut auth, &["auth.browser", &secret]).map(|v| v.len()),
            answer
        );
        let session = (secret.clone(), super::super::csrf(&secret));
        let login = post(
            &mut auth,
            "auth.browserLogin",
            &session,
            &[JO, phrase(), "60"],
        );
        assert_eq!(login.map(|_| 1), answer);
    }
    assert_eq!(call(&mut auth, &["auth.beginBrowser"]).unwrap()[1], "900");
    assert_eq!(
        call(&mut auth, &["auth.beginBrowser", "86400"]).unwrap()[1],
        "86400"
    );
    for bad in ["59", "2592001", "x", ""] {
        assert_eq!(call(&mut auth, &["auth.beginBrowser", bad]), Err("input"));
    }
}

#[test]
fn a_guest_signs_in_once() {
    let store = Store::new();
    let mut auth = store.all();
    let user = register(&mut auth, JO);
    let visitor = guest(&mut auth);
    let args = [JO, phrase(), "60", "", "v2"];
    let opened = post(&mut auth, "auth.browserLogin", &visitor, &args).unwrap();
    // The person comes with the cookie, so a handler can move what a guest made.
    assert_eq!((opened[1].as_str(), &opened[2..]), ("60", &user[..]));
    assert_eq!(
        post(&mut auth, "auth.browserLogin", &visitor, &args),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.browser", &visitor.0]),
        Err("credentials")
    );
    assert_eq!(
        put(&mut auth, &visitor.0, "theme", "dark"),
        Err("credentials")
    );
    assert_eq!(
        app(&store, &mut auth, "login", &[&visitor.0, &user[0], "60"])
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        (store.count("spent_guests"), store.count("browsers")),
        (1, 2)
    );

    // A wrong password spends nothing.
    let visitor = guest(&mut auth);
    let wrong = [JO, other_phrase(), "60"];
    assert_eq!(
        post(&mut auth, "auth.browserLogin", &visitor, &wrong),
        Err("credentials")
    );
    assert!(call(&mut auth, &["auth.browser", &visitor.0]).is_ok());

    // The mark goes once the secret would have ended anyway.
    store.sql("UPDATE spent_guests SET expires_at=1");
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    let code = store.code("sign-in-v1");
    let args = ["signIn", &code, "60", "", "v2"];
    let opened = post(&mut auth, "auth.redeemCode", &visitor, &args).unwrap();
    assert_eq!(opened[2..5], user[..3]);
    assert_eq!(store.count("spent_guests"), 1);
    assert_eq!(
        call(&mut auth, &["auth.browser", &visitor.0]),
        Err("credentials")
    );

    let visitor = guest(&mut auth);
    put(&mut auth, &visitor.0, "theme", "dark").unwrap();
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let code = store.code("password-reset-v1");
    post(
        &mut auth,
        "auth.resetPassword",
        &visitor,
        &[&code, other_phrase()],
    )
    .unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &visitor.0]),
        Err("credentials")
    );
    assert_eq!(
        (store.count("browsers"), store.count("session_values")),
        (0, 0)
    );
}

#[test]
fn a_guest_from_before_the_upgrade_has_the_same_rights() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let old = |ends: i64| {
        let secret = token().unwrap();
        let row = format!(
            "INSERT INTO browsers(digest,expires_at) VALUES('{}',{ends})",
            digest(&secret)
        );
        store.sql(&row);
        (secret.clone(), super::super::csrf(&secret))
    };
    let ended = old(now() - 1);
    assert_eq!(
        call(&mut auth, &["auth.browser", &ended.0]),
        Err("credentials")
    );
    let visitor = old(now() + 600);
    put(&mut auth, &visitor.0, "theme", "dark").unwrap();
    let args = [JO, phrase(), "60"];
    let opened = post(&mut auth, "auth.browserLogin", &visitor, &args).unwrap();
    assert_eq!(get(&mut auth, &opened[0], "theme").unwrap(), "dark");
    assert_eq!(
        post(&mut auth, "auth.browserLogin", &visitor, &args),
        Err("credentials")
    );
}

#[test]
fn values_stay_with_their_session() {
    let store = Store::new();
    let mut auth = store.all();
    let jo = register(&mut auth, JO);
    register(&mut auth, ALEX);
    let (visitor, other) = (guest(&mut auth), guest(&mut auth));
    put(&mut auth, &visitor.0, "theme", "light").unwrap();
    put(&mut auth, &visitor.0, "theme", "dark").unwrap();
    call(
        &mut auth,
        &["auth.values.flash", &visitor.0, "status", "sävéd"],
    )
    .unwrap();
    assert_eq!(store.count("browsers"), 1);
    assert_eq!(get(&mut auth, &other.0, "theme"), Err("missing"));

    // Signing in keeps them, and so does a new secret.
    let args = [JO, phrase(), "3600", "300"];
    let opened = post(&mut auth, "auth.browserLogin", &visitor, &args).unwrap();
    assert_eq!(get(&mut auth, &visitor.0, "theme"), Err("credentials"));
    let session = signed(&mut auth, &opened[0]);
    let next = post(&mut auth, "auth.browserRotate", &session, &[]).unwrap();
    let session = signed(&mut auth, &next[0]);
    assert_eq!(get(&mut auth, &session.0, "theme").unwrap(), "dark");
    // A flashed value is seen once, by itself or among all.
    assert_eq!(get(&mut auth, &session.0, "status").unwrap(), "sävéd");
    assert_eq!(get(&mut auth, &session.0, "status"), Err("missing"));
    call(
        &mut auth,
        &["auth.values.flash", &session.0, "status", "again"],
    )
    .unwrap();
    let all = ["auth.values.all", &session.0];
    assert_eq!(
        call(&mut auth, &all).unwrap(),
        ["status", "again", "theme", "dark"]
    );
    assert_eq!(call(&mut auth, &all).unwrap(), ["theme", "dark"]);

    put(&mut auth, &session.0, "basket", "[1]").unwrap();
    let mut one =
        |op: &str, key: &str| call(&mut auth, &[&format!("auth.values.{op}"), &session.0, key]);
    assert_eq!(one("has", "basket").unwrap(), ["1"]);
    assert_eq!(one("pull", "basket").unwrap(), ["[1]"]);
    assert_eq!(one("pull", "basket"), Err("missing"));
    assert_eq!(one("has", "basket").unwrap(), ["0"]);
    assert_eq!(one("forget", "theme").unwrap(), ["1"]);
    assert_eq!(one("forget", "theme").unwrap(), ["0"]);
    for key in ["a", "b"] {
        put(&mut auth, &session.0, key, "x").unwrap();
    }
    assert_eq!(
        call(&mut auth, &["auth.values.flush", &session.0]).unwrap(),
        ["2"]
    );
    assert_eq!(call(&mut auth, &all).unwrap(), Vec::<String>::new());

    // Someone else at the same browser starts without them.
    put(&mut auth, &session.0, "note", "Jo's").unwrap();
    let opened = app(&store, &mut auth, "login", &[&session.0, "2", "60"]).unwrap();
    assert_eq!(get(&mut auth, &opened[0], "note"), Err("missing"));
    assert_eq!(store.count("session_values"), 0);
    // The application's own sign-in takes what a guest kept.
    put(&mut auth, &other.0, "note", "a guest's").unwrap();
    let opened = app(&store, &mut auth, "login", &[&other.0, &jo[0], "60"]).unwrap();
    assert_eq!(get(&mut auth, &opened[0], "note").unwrap(), "a guest's");
    let session = signed(&mut auth, &opened[0]);
    post(&mut auth, "auth.browserLogout", &session, &[]).unwrap();
    assert_eq!(store.count("session_values"), 0);

    // What follows changes rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    // They end with a quiet session, and reading them counts as a visit.
    let session = sign_in(&mut auth, JO, phrase(), "300");
    put(&mut auth, &session.0, "note", "x").unwrap();
    for _ in 0..2 {
        store.sql("UPDATE browsers SET seen_at=seen_at-200");
        get(&mut auth, &session.0, "note").unwrap();
    }
    store.sql("UPDATE browsers SET seen_at=seen_at-301");
    assert_eq!(put(&mut auth, &session.0, "note", "y"), Err("credentials"));
    assert_eq!(
        (store.count("session_values"), store.count("browsers")),
        (0, 1)
    );
    for bad in ["", "bad", JO] {
        assert_eq!(get(&mut auth, bad, "note"), Err("credentials"));
    }
}

/// A page behind a link on another site looks, and leaves everything as it is.
#[test]
fn looking_changes_nothing_and_needs_a_person() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let visitor = guest(&mut auth);
    let look =
        |auth: &mut Identity, args: &[&str]| call(auth, &[&["auth.values.look"], args].concat());
    put(&mut auth, &visitor.0, "theme", "dark").unwrap();
    for args in [&[visitor.0.as_str()][..], &[visitor.0.as_str(), "theme"]] {
        assert_eq!(look(&mut auth, args), Err("credentials"));
    }
    let session = sign_in(&mut auth, JO, phrase(), "300");
    let secret = session.0.as_str();
    assert_eq!(look(&mut auth, &[secret]).unwrap(), Vec::<String>::new());
    assert_eq!(look(&mut auth, &[secret, "theme"]), Err("missing"));
    put(&mut auth, secret, "theme", "dark").unwrap();
    put(&mut auth, secret, "basket", "[1]").unwrap();
    call(&mut auth, &["auth.values.flash", secret, "status", "saved"]).unwrap();
    for _ in 0..2 {
        assert_eq!(
            look(&mut auth, &[secret]).unwrap(),
            ["basket", "[1]", "theme", "dark"]
        );
        assert_eq!(look(&mut auth, &[secret, "theme"]).unwrap(), ["dark"]);
        assert_eq!(look(&mut auth, &[secret, "status"]), Err("missing"));
    }
    let long = "k".repeat(65);
    for key in ["", "_status", "a b", "é", "%", &long] {
        assert_eq!(look(&mut auth, &[secret, key]), Err("input"));
    }
    assert!(look(&mut auth, &[secret, "theme", "basket"]).is_err());
    // Three of the person and one of the visitor.
    assert_eq!(store.count("session_values"), 4);
    assert_eq!(get(&mut auth, secret, "status").unwrap(), "saved");
    // What follows changes rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    store.sql("UPDATE browsers SET seen_at=seen_at-301");
    for bad in [secret, "", "bad", JO] {
        assert_eq!(look(&mut auth, &[bad]), Err("credentials"));
    }
}

#[test]
fn values_have_limits() {
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let visitor = guest(&mut auth);
    let long = "k".repeat(65);
    for key in ["", "_status", "a b", "é", "a\n", &long] {
        for op in ["get", "pull", "has", "forget"] {
            let op = format!("auth.values.{op}");
            assert_eq!(call(&mut auth, &[&op, &visitor.0, key]), Err("input"));
        }
        assert_eq!(put(&mut auth, &visitor.0, key, "x"), Err("input"));
    }
    assert_eq!(store.count("browsers"), 0);
    for n in 0..32 {
        put(&mut auth, &visitor.0, &format!("k{n}"), "x").unwrap();
    }
    assert_eq!(put(&mut auth, &visitor.0, "k32", "x"), Err("input"));
    put(&mut auth, &visitor.0, "k31", "y").unwrap();
    assert_eq!(store.count("session_values"), 32);
    call(&mut auth, &["auth.values.flush", &visitor.0]).unwrap();
    assert_eq!(
        put(&mut auth, &visitor.0, "a", &"x".repeat(4097)),
        Err("input")
    );
    // Bytes count, not characters.
    assert_eq!(
        put(&mut auth, &visitor.0, "a", &"é".repeat(2049)),
        Err("input")
    );
    for key in ["a", "b", "c"] {
        put(&mut auth, &visitor.0, key, &"x".repeat(4096)).unwrap();
    }
    assert_eq!(
        put(&mut auth, &visitor.0, "d", &"x".repeat(4096)),
        Err("input")
    );
    put(&mut auth, &visitor.0, "d", &"x".repeat(4092)).unwrap();
    assert_eq!(put(&mut auth, &visitor.0, "e", "x"), Err("input"));
    assert_eq!(store.count("session_values"), 4);

    // What follows changes rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    // A full table refuses the next guest. It keeps what the others have.
    store.sql(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<65535)
         INSERT INTO browsers(digest,expires_at) SELECT 'guest'||i,unixepoch()+600 FROM n",
    );
    let late = guest(&mut auth);
    assert_eq!(put(&mut auth, &late.0, "a", "x"), Err("full"));
    call(&mut auth, &["auth.values.pull", &visitor.0, "a"]).unwrap();
    put(&mut auth, &visitor.0, "a", "still").unwrap();
    let session = sign_in(&mut auth, JO, phrase(), "");
    put(&mut auth, &session.0, "a", "x").unwrap();
    store.sql("UPDATE browsers SET expires_at=1 WHERE digest='guest1'");
    put(&mut auth, &late.0, "a", "x").unwrap();
}

#[test]
fn a_named_token_lasts_until_somebody_revokes_it() {
    let store = Store::new();
    let mut auth = store.all();
    let jo = register(&mut auth, JO);
    register(&mut auth, ALEX);
    let session = sign_in(&mut auth, JO, phrase(), "");
    for password in ["", other_phrase()] {
        let args = ["deploy", password, ""];
        assert_eq!(
            post(&mut auth, "auth.token.create", &session, &args),
            Err("credentials")
        );
    }
    let made = make(&mut auth, &session, "deploy", "");
    assert_eq!(made[2], "");
    let list = listed(&mut auth, &session.0);
    assert_eq!(
        (list.len(), &list[0][0], list[0][1].as_str()),
        (1, &made[0], "deploy")
    );
    assert_eq!(list[0][3..], ["", "", "0"]);
    assert!(!list.concat().contains(&made[1]) && !list.concat().contains(&digest(&made[1])));

    // The session that made it ends, and a month passes.
    post(&mut auth, "auth.browserLogout", &session, &[]).unwrap();
    store.sql(&format!(
        "UPDATE tokens SET created_at=created_at-{}",
        31 * DAY_MS
    ));
    assert_eq!(call(&mut auth, &["auth.user", &made[1], "v2"]).unwrap(), jo);
    assert_eq!(call(&mut auth, &["auth.user", &made[1]]).unwrap(), jo[..3]);
    // It is no browser session, and it makes no tokens.
    assert_eq!(
        call(&mut auth, &["auth.browser", &made[1]]),
        Err("credentials")
    );
    let held = (made[1].clone(), super::super::csrf(&made[1]));
    let args = ["more", phrase(), ""];
    assert_eq!(
        post(&mut auth, "auth.token.create", &held, &args),
        Err("credentials")
    );

    // The last use is written at most once a minute.
    let used = |ago: i64| {
        store.sql(&format!(
            "UPDATE tokens SET last_used_at=last_used_at-{ago}"
        ));
    };
    let session = sign_in(&mut auth, JO, phrase(), "");
    let last = |auth: &mut Identity| listed(auth, &session.0)[0][3].parse::<i64>().unwrap();
    used(50_000);
    let before = last(&mut auth);
    call(&mut auth, &["auth.user", &made[1]]).unwrap();
    assert_eq!(last(&mut auth), before);
    used(10_001);
    call(&mut auth, &["auth.user", &made[1]]).unwrap();
    assert!(last(&mut auth) > before);

    // Nobody sees or ends the token of someone else.
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    assert!(listed(&mut auth, &alex.0).is_empty());
    for id in [&made[0], "99"] {
        assert_eq!(
            post(&mut auth, "auth.token.revoke", &alex, &[id]),
            Err("missing")
        );
    }
    let visitor = guest(&mut auth);
    assert_eq!(
        call(&mut auth, &["auth.token.list", &visitor.0]),
        Err("credentials")
    );
    assert_eq!(
        post(&mut auth, "auth.token.revoke", &visitor, &[&made[0]]),
        Err("credentials")
    );
    assert_eq!(
        call(
            &mut auth,
            &["auth.token.revoke", &session.0, &alex.1, &made[0]]
        ),
        Err("credentials")
    );
    assert!(call(&mut auth, &["auth.user", &made[1]]).is_ok());
    post(&mut auth, "auth.token.revoke", &session, &[&made[0]]).unwrap();
    assert_eq!(call(&mut auth, &["auth.user", &made[1]]), Err("missing"));
    assert!(listed(&mut auth, &session.0).is_empty());

    // Whoever holds a token can end it, and only that one.
    let (one, two) = (
        make(&mut auth, &session, "one", ""),
        make(&mut auth, &session, "two", ""),
    );
    assert_ne!(one[0], made[0]);
    assert_eq!(call(&mut auth, &["auth.logout", &one[1]]).unwrap(), ["1"]);
    assert_eq!(call(&mut auth, &["auth.logout", &one[1]]).unwrap(), ["0"]);
    assert!(call(&mut auth, &["auth.user", &two[1]]).is_ok());
}

#[test]
fn what_ends_named_tokens() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, ALEX);
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    let kept = make(&mut auth, &alex, "alex", "");
    let jo = register(&mut auth, JO)[0].clone();
    let token = |auth: &mut Identity, password: &str| {
        call(auth, &["auth.token.login", JO, password, "cli", ""]).unwrap()[1].clone()
    };
    let live = |auth: &mut Identity, token: &str| call(auth, &["auth.user", token]).is_ok();

    let mut held = token(&mut auth, phrase());
    let session = sign_in(&mut auth, JO, phrase(), "");
    post(&mut auth, "auth.browserLogout", &session, &["everywhere"]).unwrap();
    app(&store, &mut auth, "signOut", &[&jo]).unwrap();
    assert!(live(&mut auth, &held));
    let session = sign_in(&mut auth, JO, phrase(), "");
    let args = ["everywhere", "tokens"];
    post(&mut auth, "auth.browserLogout", &session, &args).unwrap();
    assert!(!live(&mut auth, &held));
    held = token(&mut auth, phrase());
    app(&store, &mut auth, "signOut", &[&jo, "tokens"]).unwrap();
    assert!(!live(&mut auth, &held));

    held = token(&mut auth, phrase());
    let session = sign_in(&mut auth, JO, phrase(), "");
    post(
        &mut auth,
        "auth.changePassword",
        &session,
        &[phrase(), other_phrase()],
    )
    .unwrap();
    assert!(!live(&mut auth, &held));
    held = token(&mut auth, other_phrase());
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let code = store.code("password-reset-v1");
    post(
        &mut auth,
        "auth.resetPassword",
        &visitor,
        &[&code, phrase()],
    )
    .unwrap();
    assert!(!live(&mut auth, &held));
    held = token(&mut auth, phrase());
    app(&store, &mut auth, "setPassword", &[&jo, other_phrase()]).unwrap();
    assert!(!live(&mut auth, &held));

    // Somebody signed up with this address before its owner came.
    app(&store, &mut auth, "delete", &[&jo]).unwrap();
    let jo = register(&mut auth, JO)[0].clone();
    held = token(&mut auth, phrase());
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    let code = store.code("sign-in-v1");
    let opened = post(
        &mut auth,
        "auth.redeemCode",
        &visitor,
        &["signIn", &code, "3600"],
    )
    .unwrap();
    assert!(!live(&mut auth, &held));

    // Without a password the sign-in must be recent.
    let session = signed(&mut auth, &opened[0]);
    let args = ["cli", "", ""];
    held = post(&mut auth, "auth.token.create", &session, &args).unwrap()[1].clone();
    store.sql("UPDATE browsers SET auth_at=auth_at-601");
    assert_eq!(
        post(&mut auth, "auth.token.create", &session, &args),
        Err("credentials")
    );
    let list = app(&store, &mut auth, "tokens", &[&jo]).unwrap();
    assert_eq!((list.len(), list[1].as_str()), (6, "cli"));
    assert_eq!(
        app(&store, &mut auth, "revokeToken", &[&jo, &kept[0]]),
        Err("missing")
    );
    app(&store, &mut auth, "revokeToken", &[&jo, &list[0]]).unwrap();
    assert!(!live(&mut auth, &held));
    app(&store, &mut auth, "delete", &[&jo]).unwrap();
    assert!(live(&mut auth, &kept[1]));
    assert_eq!(store.count("tokens"), 1);
    let mut reader = store.open(&["read", "signIn", "import"], mail()).unwrap();
    for (op, args) in [("tokens", &["1"][..]), ("revokeToken", &["1", "1"])] {
        assert_eq!(app(&store, &mut reader, op, args), Err("denied"));
    }
}

#[test]
fn tokens_have_limits_and_ends() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    let long = "n".repeat(65);
    for (name, seconds) in [
        ("", ""),
        (" ", ""),
        (&long, ""),
        ("a\nb", ""),
        ("a", "0"),
        ("a", "315360001"),
        ("a", "x"),
    ] {
        let args = [name, phrase(), seconds];
        assert_eq!(
            post(&mut auth, "auth.token.create", &session, &args),
            Err("input")
        );
        let args = ["auth.token.login", JO, phrase(), name, seconds];
        assert_eq!(call(&mut auth, &args), Err("input"));
    }
    let life = |auth: &mut Identity, token: &str| call(auth, &["auth.lifetime", token]);
    let short = make(&mut auth, &session, "short", "2");
    let end: i64 = short[2].parse().unwrap();
    let left = life(&mut auth, &short[1]).unwrap();
    assert_eq!(left[0], short[2]);
    assert!(end <= (now() + 3) * 1000 && ["1", "2"].contains(&left[1].as_str()));
    let lasting = make(&mut auth, &session, &"n".repeat(64), "");
    assert_eq!(life(&mut auth, &lasting[1]).unwrap(), ["", ""]);
    let login = call(&mut auth, &["auth.login", JO, phrase(), "60"]).unwrap();
    let left = life(&mut auth, &login[1]).unwrap();
    assert_eq!(left[0], login[2]);
    assert!((58..=60).contains(&left[1].parse::<i64>().unwrap()));
    // Asking is no use of the token.
    assert!(
        listed(&mut auth, &session.0)
            .iter()
            .all(|row| row[3].is_empty())
    );

    store.sql("UPDATE tokens SET expires_at=expires_at-3000; UPDATE sessions SET expires_at=1");
    let unknown = token().unwrap();
    for ended in [&short[1], &login[1], &session.0, &unknown, "bad"] {
        assert_eq!(life(&mut auth, ended), Err("missing"));
        assert_eq!(call(&mut auth, &["auth.user", ended]), Err("missing"));
        assert_eq!(call(&mut auth, &["auth.logout", ended]).unwrap(), ["0"]);
    }
    // One that ended by itself stays on the list for a week.
    let list = listed(&mut auth, &session.0);
    assert_eq!(
        (list.len(), list[0][5].as_str(), list[1][5].as_str()),
        (2, "1", "0")
    );
    store.sql(&format!(
        "UPDATE tokens SET expires_at=expires_at-{}",
        7 * DAY_MS
    ));
    assert_eq!(listed(&mut auth, &session.0).len(), 1);

    // Fifty at once, and no more than fifty that ended.
    let fill = |live: bool, n: i64| {
        let end = if live {
            "NULL"
        } else {
            "unixepoch()*1000-1000"
        };
        store.sql(&format!(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<{n})
             INSERT INTO tokens(digest,user_id,name,created_at,expires_at)
             SELECT '{live}'||i,1,'n',1,{end} FROM n"
        ));
    };
    fill(false, 80);
    fill(true, 48);
    make(&mut auth, &session, "fiftieth", "");
    let list = listed(&mut auth, &session.0);
    assert_eq!(list.iter().filter(|row| row[5] == "1").count(), 50);
    assert_eq!((list.len(), store.count("tokens")), (100, 100));
    let args = ["more", phrase(), "60"];
    assert_eq!(
        post(&mut auth, "auth.token.create", &session, &args),
        Err("full")
    );
    post(&mut auth, "auth.token.revoke", &session, &[&lasting[0]]).unwrap();
    post(&mut auth, "auth.token.create", &session, &args).unwrap();
}

#[test]
fn an_operator_limits_how_long_tokens_last() {
    let store = Store::new();
    let limits = |json: Value| serde_json::from_value::<TokenLimits>(json);
    for bad in [json!({"maxSeconds": 0}), json!({"maxSeconds": 315_360_001})] {
        assert!(
            store
                .plain()
                .with_tokens(Some(limits(bad).unwrap()))
                .is_err()
        );
    }
    assert!(limits(json!({"maxSeconds": 60, "other": 1})).is_err() && limits(json!({})).is_err());
    let limit = limits(json!({"maxSeconds": 3600})).unwrap();
    let mut auth = store.plain().with_tokens(Some(limit)).unwrap();
    register(&mut auth, JO);
    for (asked, most) in [("", 3600), ("7200", 3600), ("600", 600)] {
        let args = ["auth.token.login", JO, phrase(), "cli", asked];
        // Hashing the password takes seconds on a slow machine, so the end is
        // measured from both sides of the call.
        let before = now();
        let made = call(&mut auth, &args).unwrap();
        let end = made[2].parse::<i64>().unwrap() / 1000;
        assert!(
            (before + most..=now() + most).contains(&end),
            "{asked}: {end}"
        );
    }
}

#[test]
fn a_token_by_password_is_counted_as_a_sign_in() {
    let store = Store::new();
    let mut auth = store.plain();
    register(&mut auth, JO);
    let session = sign_in(&mut auth, JO, phrase(), "");
    for n in 0..5 {
        let wrong = if n % 2 == 0 {
            call(
                &mut auth,
                &["auth.token.login", JO, other_phrase(), "cli", ""],
            )
        } else {
            post(
                &mut auth,
                "auth.token.create",
                &session,
                &["cli", other_phrase(), ""],
            )
        };
        assert_eq!(wrong, Err("credentials"));
    }
    // The right one comes too late, on every way in.
    assert_eq!(
        call(&mut auth, &["auth.token.login", JO, phrase(), "cli", ""]),
        Err("credentials")
    );
    let args = ["cli", phrase(), ""];
    assert_eq!(
        post(&mut auth, "auth.token.create", &session, &args),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.login", JO, phrase(), "60"]),
        Err("credentials")
    );
    assert_eq!(store.count("tokens"), 0);
}

#[test]
fn a_lasting_guest_id_does_not_show_its_secret() {
    let store = Store::new();
    let mut auth = store.plain();
    let (one, two) = (
        call(&mut auth, &["auth.guest"]).unwrap(),
        call(&mut auth, &["auth.guest"]).unwrap(),
    );
    assert!(one[0] != two[0] && one[0] != one[1] && one[0] != digest(&one[1]));
    assert_eq!(call(&mut auth, &["auth.guest", &one[1]]).unwrap(), one[..1]);
    // Whoever knows the id cannot act as that guest.
    assert_ne!(
        call(&mut auth, &["auth.guest", &one[0]]).unwrap()[0],
        one[0]
    );
    for bad in ["", "bad", &one[1].to_uppercase()] {
        assert_eq!(call(&mut auth, &["auth.guest", bad]), Err("input"));
    }
    assert_eq!(store.count("browsers"), 0);
}
