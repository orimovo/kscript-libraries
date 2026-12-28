//! Sessions in Redis. These run with `KSCRIPT_TEST_SESSIONS=redis` under
//! `tests/redis_server.py`.
use super::super::testing::{self, keys, redis};
use super::{EMAIL, Identity, PASSWORD, Temp, args, digest};
use std::{thread, time::Duration};

fn call(auth: &mut Identity, fields: &[&str]) -> Result<Vec<String>, &'static str> {
    auth.call(&args(fields))
}

/// A signed-in browser: its secret and the proof of its forms.
fn sign_in(auth: &mut Identity, life: &[&str]) -> (String, String) {
    let guest = call(auth, &["auth.beginBrowser"]).unwrap();
    let mut fields = vec!["auth.browserLogin", &guest[0], &guest[2], EMAIL, PASSWORD];
    fields.extend(life);
    let opened = call(auth, &fields).unwrap();
    let form = call(auth, &["auth.browser", &opened[0]]).unwrap();
    (opened[0].clone(), form[0].clone())
}

fn signed(auth: &mut Identity, secret: &str) -> bool {
    matches!(call(auth, &["auth.browser", secret]), Ok(found) if found.len() > 1)
}

fn set_up() -> Option<(Temp, String, Identity)> {
    if !testing::sessions() {
        return None;
    }
    let temp = Temp::new();
    let path = temp.path("identity.db");
    let mut auth = Identity::open(&path, Default::default()).unwrap();
    call(&mut auth, &["auth.register", EMAIL, PASSWORD]).unwrap();
    Some((temp, path, auth))
}

#[test]
fn sessions_are_keys_that_end_by_themselves_and_no_rows() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (secret, _) = sign_in(&mut auth, &["600"]);
    let token = call(&mut auth, &["auth.login", EMAIL, PASSWORD, "1"]).unwrap();
    let db = testing::raw(&path);
    let rows: i64 = db
        .query_row(
            "SELECT (SELECT count(*) FROM browsers)+(SELECT count(*) FROM sessions)",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(rows, 0);
    // Under the digest of the secret, never the secret.
    let browser = format!("b:{}", digest(&secret));
    assert_eq!(keys(&path, "b:*"), std::slice::from_ref(&browser));
    let left = testing::redis(&path, &["PTTL", &browser]);
    assert!(matches!(left, crate::redis::Value::Number(ms) if (590_000..=600_000).contains(&ms)));
    assert_eq!(
        call(&mut auth, &["auth.lifetime", &token[1]]).unwrap()[1],
        "1"
    );
    thread::sleep(Duration::from_millis(1100));
    assert_eq!(call(&mut auth, &["auth.user", &token[1]]), Err("missing"));
    assert!(signed(&mut auth, &secret));
}

#[test]
fn a_quiet_session_ends_and_a_visit_keeps_it() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (secret, _) = sign_in(&mut auth, &["3600", "300"]);
    let browser = format!("b:{}", digest(&secret));
    let left = |path: &str| match redis(path, &["PTTL", &browser]) {
        crate::redis::Value::Number(ms) => ms,
        _ => panic!(),
    };
    assert!((290_000..=300_000).contains(&left(&path)));
    // As after more than a minute without a visit: the next one is noted.
    redis(&path, &["HSET", &browser, "seen", "1"]);
    redis(&path, &["PEXPIRE", &browser, "100000"]);
    assert!(signed(&mut auth, &secret));
    assert!((290_000..=300_000).contains(&left(&path)));
}

#[test]
fn what_ends_a_session_is_the_mark_of_its_account() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (secret, _) = sign_in(&mut auth, &["600"]);
    let token = call(&mut auth, &["auth.login", EMAIL, PASSWORD, "600"]).unwrap();
    // The server could not be reached when the sessions were ended.
    testing::raw(&path)
        .execute("UPDATE users SET session_mark='other'", [])
        .unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &secret]),
        Err("credentials")
    );
    assert_eq!(call(&mut auth, &["auth.user", &token[1]]), Err("missing"));
    assert_eq!(keys(&path, "b:*").len(), 0);
}

#[test]
fn signing_out_everywhere_and_a_new_password_end_them() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (first, proof) = sign_in(&mut auth, &["600"]);
    let (second, _) = sign_in(&mut auth, &["600"]);
    let token = call(&mut auth, &["auth.login", EMAIL, PASSWORD, "600"]).unwrap();
    let put = ["auth.values.put", &second, "basket", "[1]"];
    call(&mut auth, &put).unwrap();
    let next = "another passphrase only";
    let change = ["auth.changePassword", &first, &proof, PASSWORD, next];
    call(&mut auth, &change).unwrap();
    for secret in [&first, &second] {
        assert_eq!(
            call(&mut auth, &["auth.browser", secret]),
            Err("credentials")
        );
    }
    assert_eq!(call(&mut auth, &["auth.user", &token[1]]), Err("missing"));
    // Nothing of the account stays, not even what it kept.
    assert_eq!(keys(&path, "[btu]:*"), [] as [&str; 0]);
}

#[test]
fn a_store_that_was_replaced_knows_none_of_the_old_sessions() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (secret, _) = sign_in(&mut auth, &["600"]);
    // Another account under the same number, as in a new store.
    testing::raw(&path)
        .execute("UPDATE users SET subject='other'", [])
        .unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &secret]),
        Err("credentials")
    );
}

#[test]
fn a_passkey_or_a_password_is_asked_after_ten_minutes() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let (secret, proof) = sign_in(&mut auth, &["600"]);
    let browser = format!("b:{}", digest(&secret));
    redis(&path, &["HSET", &browser, "passkey", "1"]);
    // Without a recent proof, a change asks for the password.
    let token = |password| ["auth.token.create", &secret, &proof, "cli", password, ""];
    assert_eq!(call(&mut auth, &token("")), Err("credentials"));
    assert!(call(&mut auth, &token(PASSWORD)).is_ok());
}

#[test]
fn guests_keep_values_up_to_a_limit_of_holders() {
    let Some((_temp, path, mut auth)) = set_up() else {
        return;
    };
    let guest = call(&mut auth, &["auth.beginBrowser"]).unwrap();
    call(&mut auth, &["auth.values.put", &guest[0], "a", "1"]).unwrap();
    assert_eq!(keys(&path, "b:*").len(), 1);
    // As many others as there may be.
    let fill = "for n = 1, 65535 do redis.call('ZADD', KEYS[1], '9999999999999', 'b:' .. n) end";
    let guests = format!("{{kscript_sessions_{}}}:guests", &digest(&path)[..24]);
    testing::redis(&path, &["EVAL", fill, "1", &guests]);
    let late = call(&mut auth, &["auth.beginBrowser"]).unwrap();
    let put = ["auth.values.put", &late[0], "a", "1"];
    assert_eq!(call(&mut auth, &put), Err("full"));
    // One that has its place keeps it, and takes it along at the sign-in.
    call(&mut auth, &["auth.values.put", &guest[0], "b", "2"]).unwrap();
    let login = [
        "auth.browserLogin",
        &guest[0],
        &guest[2],
        EMAIL,
        PASSWORD,
        "600",
    ];
    let opened = call(&mut auth, &login).unwrap();
    let kept = call(&mut auth, &["auth.values.all", &opened[0]]).unwrap();
    assert_eq!(kept, ["a", "1", "b", "2"]);
}
