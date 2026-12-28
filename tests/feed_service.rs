//! The feed of changes that an application copies its account model from.
use super::*;

/// (position, address, name, given) of each change after `after`.
fn changes(store: &Store, auth: &mut Identity, after: &str) -> Vec<(i64, String, String, String)> {
    let reply = raw(store, auth, "changes", &[after, "100"]).unwrap();
    reply
        .chunks(10)
        .map(|one| {
            (
                one[9].parse().unwrap(),
                one[1].clone(),
                one[3].clone(),
                one[8].clone(),
            )
        })
        .collect()
}

#[test]
fn every_change_of_what_is_copied_comes_once_at_its_latest_and_a_password_is_none() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    register(&mut auth, ALEX);
    let first = changes(&store, &mut auth, "0");
    assert_eq!(
        first.iter().map(|one| one.1.as_str()).collect::<Vec<_>>(),
        [JO, ALEX]
    );
    let seen = first[1].0.to_string();
    assert!(changes(&store, &mut auth, &seen).is_empty());

    // A sign-in and a new password are no change.
    let session = sign_in(&mut auth, JO, phrase(), "");
    app(&store, &mut auth, "setPassword", &["1", other_phrase()]).unwrap();
    assert_eq!(
        call(&mut auth, &["auth.browser", &session.0]),
        Err("credentials")
    );
    assert!(changes(&store, &mut auth, &seen).is_empty());

    app(&store, &mut auth, "update", &["1", "name", "Jo"]).unwrap();
    app(&store, &mut auth, "update", &["1", "name", "Jo B"]).unwrap();
    let next = changes(&store, &mut auth, &seen);
    assert_eq!(next.len(), 1);
    assert_eq!((next[0].1.as_str(), next[0].2.as_str()), (JO, "Jo B"));
    let seen = next[0].0.to_string();
    app(&store, &mut auth, "markVerified", &["2"]).unwrap();
    app(&store, &mut auth, "setAddress", &["1", "jo.b@example.test"]).unwrap();
    let next = changes(&store, &mut auth, &seen);
    assert_eq!(
        next.iter().map(|one| one.1.as_str()).collect::<Vec<_>>(),
        [ALEX, "jo.b@example.test"]
    );
}

#[test]
fn a_change_after_the_latest_account_was_deleted_is_not_lost() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    register(&mut auth, ALEX);
    let seen = changes(&store, &mut auth, "0")[1].0.to_string();
    app(&store, &mut auth, "delete", &["2"]).unwrap();
    // The deletion is listed, however late the copy asks.
    assert_eq!(
        app(&store, &mut auth, "deleted", &["0", "10"])
            .unwrap()
            .len(),
        3
    );
    app(&store, &mut auth, "update", &["1", "name", "Jo"]).unwrap();
    assert_eq!(changes(&store, &mut auth, &seen).len(), 1);
}

#[test]
fn only_picked_fields_come_and_a_position_of_another_store_says_so() {
    let store = Store::new();
    let mut auth = store.all();
    register(&mut auth, JO);
    app(&store, &mut auth, "update", &["1", "name", "Jo"]).unwrap();
    assert_eq!(
        raw(&store, &mut auth, "changes", &["1000", "10"]),
        Err("resync")
    );
    let picked: Access = serde_json::from_value(json!({
        "keyDigest": digest(&store.key), "allow": ["read"], "fields": ["name"]
    }))
    .unwrap();
    let mut auth = store
        .plain()
        .with_accounts(Some(picked), None, None)
        .unwrap();
    let found = changes(&store, &mut auth, "0");
    assert_eq!(
        (
            found[0].1.as_str(),
            found[0].2.as_str(),
            found[0].3.as_str()
        ),
        ("", "Jo", "name")
    );
    // Passkeys are a pick of their own.
    assert_eq!(raw(&store, &mut auth, "passkeys", &["1"]), Err("field"));
    let picked: Access = serde_json::from_value(json!({
        "keyDigest": digest(&store.key), "allow": ["read"], "fields": ["passkeys"]
    }))
    .unwrap();
    let mut auth = store
        .plain()
        .with_accounts(Some(picked), None, None)
        .unwrap();
    let empty = match crate::identity::testing::server() {
        Some(_) => "''::bytea",
        None => "x''",
    };
    let seen = store
        .plain()
        .connection()
        .query_row("SELECT max(changed) FROM users", [], |row| {
            row.get::<_, i64>(0)
        })
        .unwrap();
    store.sql(&format!(
        "INSERT INTO passkeys(credential,user_id,key,counter,eligible,backed_up,name,created_at)
         VALUES('one',1,{empty},0,FALSE,FALSE,'Laptop',5)",
    ));
    // A new passkey brings its account back.
    let after = seen.to_string();
    assert_eq!(changes(&store, &mut auth, &after).len(), 1);
    let listed = raw(&store, &mut auth, "passkeys", &["1"]).unwrap();
    assert_eq!(listed[1..], ["Laptop", "5", "", "0"]);
}
