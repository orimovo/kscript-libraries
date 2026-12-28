//! What the security review tried and got through, one test for each. Run with
//! cargo test --locked --manifest-path services/Cargo.toml accounts_tests::attacks
use super::*;

const DAY: i64 = 86_400;
const VICTIM: &str = "victim@example.test";

#[test]
fn a_click_elsewhere_does_not_vouch_for_a_stranger() {
    let store = Store::new();
    let mut auth = store.all();
    // A stranger signs up with the address of someone else and asks to confirm it.
    register(&mut auth, VICTIM);
    register(&mut auth, ALEX);
    let stranger = sign_in(&mut auth, VICTIM, phrase(), "");
    let bearer = call(&mut auth, &["auth.login", VICTIM, phrase(), "600"]).unwrap();
    post(&mut auth, "auth.requestCode", &stranger, &["verify"]).unwrap();
    let code = store.code("verify-address-v1");
    // The owner of the mailbox presses the button, as a guest or in an account of their own.
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    let owner = guest(&mut auth);
    for session in [&owner, &alex] {
        assert_eq!(
            post(&mut auth, "auth.redeemCode", session, &["verify", &code]),
            Err("credentials")
        );
    }
    assert_eq!(app(&store, &mut auth, "find", &["1"]).unwrap()[7], "");
    // So the first sign-in by mail still ends everything that the stranger has.
    post(&mut auth, "auth.requestCode", &owner, &["signIn", VICTIM]).unwrap();
    let mailed = store.code("sign-in-v1");
    let args = ["signIn", &mailed, "600", ""];
    post(&mut auth, "auth.redeemCode", &owner, &args).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &stranger.0]),
        Err("credentials")
    );
    assert_eq!(call(&mut auth, &["auth.user", &bearer[1]]), Err("missing"));
    assert_eq!(
        call(&mut auth, &["auth.login", VICTIM, phrase(), "60"]),
        Err("credentials")
    );
}

#[test]
fn a_mailbox_gets_five_links_however_often_somebody_asks() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    register(&mut auth, ALEX);
    let strangers: Vec<_> = (0..3).map(|_| guest(&mut auth)).collect();
    let alex = sign_in(&mut auth, ALEX, phrase(), "");
    let (mut links, mut moves) = (vec![], 0);
    // Ten minutes, and every browser asks again as soon as it may.
    for _ in 0..10 {
        for stranger in &strangers {
            post(&mut auth, "auth.requestCode", stranger, &["signIn", JO]).unwrap();
            links.extend(store.mails("sign-in-v1"));
        }
        let args = ["address", VICTIM, phrase()];
        post(&mut auth, "auth.requestCode", &alex, &args).unwrap();
        moves += store.mails("change-address-v1").len();
        store.sql("UPDATE codes SET created_at=created_at-61");
    }
    assert_eq!((links.len(), moves), (5, 5));
    // The last link of a browser works. Its earlier one does not.
    let code = |n: usize| links[n]["code"].as_str().unwrap().to_owned();
    let mut redeem = |n: usize, code: &str| {
        let args = ["signIn", code, "600", ""];
        post(&mut auth, "auth.redeemCode", &strangers[n], &args)
    };
    assert_eq!(redeem(0, &code(0)), Err("credentials"));
    assert!(redeem(0, &code(3)).is_ok());
}

#[test]
fn a_store_that_cannot_write_tells_nobody_who_has_an_account() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    // What a full disk does: reading works, and a new row does not.
    store.sql(match crate::identity::testing::server() {
        None => {
            "CREATE TRIGGER full_codes BEFORE INSERT ON codes BEGIN SELECT RAISE(FAIL,'full'); END;
             CREATE TRIGGER full_resets BEFORE INSERT ON password_resets BEGIN SELECT RAISE(FAIL,'full'); END;"
        }
        Some(_) => {
            "ALTER TABLE codes ADD CHECK (false) NOT VALID;
             ALTER TABLE password_resets ADD CHECK (false) NOT VALID;"
        }
    });
    let visitor = guest(&mut auth);
    for email in [JO, "nobody@example.test"] {
        assert_eq!(
            post(&mut auth, "auth.requestCode", &visitor, &["signIn", email]),
            Ok(vec![])
        );
        assert_eq!(
            post(&mut auth, "auth.requestRecovery", &visitor, &[email]),
            Ok(vec![])
        );
    }
    assert_eq!(store.files(), 0);
}

#[test]
fn a_deleted_account_is_gone_from_the_file_too() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, ALEX);
    let mut gone = vec![];
    for (id, own) in [("2", true), ("3", false)] {
        let email = format!("deleted{id}@example.test");
        let (name, fact) = (format!("Zzyzx {id}"), format!("private fact {id}"));
        let facts = json!({"diary": fact}).to_string();
        call(
            &mut auth,
            &["auth.register", &email, phrase(), &name, &facts],
        )
        .unwrap();
        let session = sign_in(&mut auth, &email, phrase(), "");
        let draft = format!("draft of {id}");
        call(&mut auth, &["auth.values.put", &session.0, "draft", &draft]).unwrap();
        let hash: String = crate::identity::testing::raw(store.file())
            .query_row(
                "SELECT password_hash FROM users WHERE id=?1",
                [id.parse::<i64>().unwrap()],
                |r| r.get(0),
            )
            .unwrap();
        if own {
            post(&mut auth, "auth.deleteAccount", &session, &[phrase()]).unwrap();
        } else {
            app(&store, &mut auth, "delete", &[id]).unwrap();
        }
        gone.extend([email, name, fact, draft, hash]);
    }
    // A server keeps its own journal, which only its operator clears.
    if crate::identity::testing::server().is_some() {
        return;
    }
    // The provider still runs, so this also looks at its journal.
    for entry in fs::read_dir(&store.root).unwrap() {
        let path = entry.unwrap().path();
        if path.is_file() {
            let raw = fs::read(&path).unwrap();
            for text in &gone {
                let found = raw.windows(text.len()).any(|w| w == text.as_bytes());
                assert!(!found, "{text} in {path:?}");
            }
        }
    }
}

#[test]
fn a_crash_leaves_no_message_behind() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    drop(auth);
    let stray = |name: &str, age: u64, ends: i64| {
        let message = json!({"address": JO, "code": digest(name), "expiresAt": ends * 1000});
        let key = digest(&format!("{name} {ends}"));
        let path = store.outbox().join(name.replace('?', &key));
        fs::write(&path, message.to_string()).unwrap();
        let written = std::time::SystemTime::now() - Duration::from_secs(age);
        let file = fs::File::options().write(true).open(&path).unwrap();
        file.set_modified(written).unwrap();
        path
    };
    let now = sessions::now();
    // Killed while it wrote a message, or before it kept the code.
    let gone = [
        stray("ks-reset-?.pending", 120, now + 600),
        stray("ks-sign-in-?.pending", 120, now + 600),
        stray("ks-verify-?.json", 0, now - 1),
        stray("ks-address-?.1700000000.claim", 0, now - 1),
    ];
    // Another worker is busy with these, another application has the same
    // directory, or somebody else made the file.
    let kept = [
        stray("ks-verify-?.pending", 0, now + 600),
        stray("ks-verify-?.json", 0, now + 600),
        stray("ks-verify-?.json.part", 120, now - 1),
        stray("notes-?.pending", 120, now - 1),
    ];
    store.all();
    for path in &gone {
        assert!(!path.exists(), "{path:?}");
    }
    for path in &kept {
        assert!(path.exists(), "{path:?}");
        fs::remove_file(path).unwrap();
    }
    assert_eq!(store.mails("sign-in-v1").len(), 1);
    assert_eq!(store.mails("password-reset-v1").len(), 1);
}

#[test]
fn a_clock_that_jumps_back_locks_nobody_out_and_keeps_nothing_alive() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let made = app(&store, &mut auth, "create", &[ALEX, "", "", "{}", "1"]).unwrap();
    let quiet = sign_in(&mut auth, JO, phrase(), "300");
    let opened = app(&store, &mut auth, "login", &["", &made[0], "3600", ""]).unwrap();
    let old = signed(&mut auth, &opened[0]);
    let visitor = guest(&mut auth);
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let (link, reset) = (store.code("sign-in-v1"), store.code("password-reset-v1"));
    for _ in 0..5 {
        let args = ["auth.login", JO, other_phrase(), "60"];
        assert_eq!(call(&mut auth, &args), Err("credentials"));
    }
    // The clock was a day ahead when all of this was written.
    store.sql(&format!(
        "UPDATE codes SET created_at=created_at+{DAY},expires_at=expires_at+{DAY};
         UPDATE password_resets SET expires_at=expires_at+{DAY};
         UPDATE auth_attempts SET expires_at=expires_at+{DAY};
         UPDATE browsers SET expires_at=expires_at+{DAY},seen_at=seen_at+{DAY},auth_at=auth_at+{DAY};"
    ));
    // A code for 15 minutes must not work for a day, nor an hour's quiet session.
    let args = ["signIn", &link, "600", ""];
    assert_eq!(
        post(&mut auth, "auth.redeemCode", &visitor, &args),
        Err("credentials")
    );
    assert_eq!(
        post(
            &mut auth,
            "auth.resetPassword",
            &visitor,
            &[&reset, other_phrase()]
        ),
        Err("credentials")
    );
    assert_eq!(
        call(&mut auth, &["auth.browser", &quiet.0]),
        Err("credentials")
    );
    // A sign-in from the future is not a recent one.
    assert_eq!(
        post(&mut auth, "auth.deleteAccount", &old, &[""]),
        Err("credentials")
    );
    // And everybody gets in again, and gets new mail that works.
    assert!(call(&mut auth, &["auth.login", JO, phrase(), "60"]).is_ok());
    post(&mut auth, "auth.requestRecovery", &visitor, &[JO]).unwrap();
    let reset = store.code("password-reset-v1");
    let other = guest(&mut auth);
    post(
        &mut auth,
        "auth.resetPassword",
        &other,
        &[&reset, other_phrase()],
    )
    .unwrap();
    post(&mut auth, "auth.requestCode", &visitor, &["signIn", JO]).unwrap();
    let args = ["signIn", &store.code("sign-in-v1"), "600", ""];
    assert!(post(&mut auth, "auth.redeemCode", &visitor, &args).is_ok());
}

#[test]
fn a_link_from_a_clock_ahead_does_not_hold_up_the_next_one() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    let visitor = guest(&mut auth);
    let args = ["signIn", JO];
    post(&mut auth, "auth.requestCode", &visitor, &args).unwrap();
    store.mails("sign-in-v1");
    store.sql("UPDATE codes SET created_at=created_at+86400,expires_at=expires_at+86400");
    post(&mut auth, "auth.requestCode", &visitor, &args).unwrap();
    let args = ["signIn", &store.code("sign-in-v1"), "600", ""];
    assert!(post(&mut auth, "auth.redeemCode", &visitor, &args).is_ok());
}
