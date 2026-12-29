//! The refusals of the provider, on a file store.
use super::*;
use crate::identity::{self, Identity};
use std::path::PathBuf;

const CALLBACK: &str = "https://app.example/callback";
const SECRET: &str = "a-long-random-client-secret-for-tests";
const SESSION: &str = "1111111111111111111111111111111111111111111111111111111111111111";
const VERIFIER: &str = "verifier-verifier-verifier-verifier-verifier";

/// The folder of a test, removed when dropped.
pub(super) struct Root(pub(super) PathBuf);

impl Drop for Root {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.0).unwrap();
    }
}

struct Setup {
    identity: Identity,
    provider: Provider,
    /// Last, so that the database is closed first: Windows removes no open file.
    _root: Root,
}

impl Setup {
    fn new() -> Self {
        // The temporary folder of macOS is behind a link, which the store refuses.
        let dir = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(format!("ks-idp-{}", token().unwrap()));
        std::fs::create_dir(&dir).unwrap();
        let store = dir.join("accounts.sqlite");
        let identity = Identity::open(store.to_str().unwrap(), Default::default()).unwrap();
        let pair = identity::crypto(&["crypto.es256KeyPair".to_owned()]).unwrap();
        let key = dir.join("key.pem");
        std::fs::write(&key, &pair[1]).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&key, std::fs::Permissions::from_mode(0o600)).unwrap();
        }
        let client = |id: &str| {
            json!({"id": id, "name": id, "secretHash": digest(SECRET),
                   "redirectUris": [CALLBACK]})
        };
        let settings: Settings = serde_json::from_value(json!({
            "issuer": "https://account.example", "keyFile": key.to_str().unwrap(),
            "clients": [client("shop"), client("other")],
        }))
        .unwrap();
        let provider = Provider::open(settings, identity.connection()).unwrap();
        let db = identity.connection();
        db.execute(
            "INSERT INTO users(id,subject,address,password_hash,name,verified_at)
             VALUES(1,'subject-1','ada@example.com','hash','Ada',1)",
            params![],
        )
        .unwrap();
        db.execute(
            "INSERT INTO browsers(digest,user_id,expires_at,auth_at)
             VALUES(?1,1,?2,?3)",
            params![digest(SESSION), now().unwrap() + 3600, now().unwrap()],
        )
        .unwrap();
        Self {
            _root: Root(dir),
            identity,
            provider,
        }
    }

    fn call(&mut self, fields: &[&str]) -> Vec<String> {
        let fields: Vec<String> = fields.iter().map(|f| (*f).to_owned()).collect();
        self.provider
            .call(&fields, self.identity.connection())
            .unwrap()
    }

    fn query(client: &str, redirect: &str) -> String {
        let challenge = URL_SAFE_NO_PAD.encode(Sha256::digest(VERIFIER.as_bytes()));
        format!(
            "response_type=code&client_id={client}&redirect_uri={redirect}&state=s&nonce=n\
             &scope=openid%20email%20offline_access&code_challenge={challenge}\
             &code_challenge_method=S256"
        )
    }

    /// Consents and gives the code.
    fn code(&mut self) -> String {
        let asked = self.call(&["idp.authorize", &Self::query("shop", CALLBACK), SESSION]);
        let address = if asked[0] == "consent" {
            self.call(&["idp.decide", &asked[1], SESSION, &csrf(SESSION), "allow"])[1].clone()
        } else {
            asked[1].clone()
        };
        pairs(address.split_once('?').unwrap().1).unwrap()["code"].clone()
    }

    fn token(&mut self, client: &str, form: &str) -> (String, Value) {
        let basic = format!("Basic {}", STANDARD.encode(format!("{client}:{SECRET}")));
        let reply = self.call(&["idp.token", &basic, form]);
        (reply[0].clone(), serde_json::from_str(&reply[1]).unwrap())
    }

    fn exchange(code: &str) -> String {
        format!(
            "grant_type=authorization_code&code={code}&redirect_uri={CALLBACK}\
             &code_verifier={VERIFIER}"
        )
    }

    fn signed_in(&mut self) -> Value {
        let code = self.code();
        let (status, body) = self.token("shop", &Self::exchange(&code));
        assert_eq!(status, "200", "{body}");
        body
    }

    fn refresh(&mut self, token: &Value) -> (String, Value) {
        let form = format!(
            "grant_type=refresh_token&refresh_token={}",
            token.as_str().unwrap()
        );
        self.token("shop", &form)
    }

    fn userinfo(&mut self, token: &Value) -> String {
        let bearer = format!("Bearer {}", token.as_str().unwrap());
        self.call(&["idp.userinfo", &bearer])[0].clone()
    }

    fn rows(&self, table: &str) -> i64 {
        let sql = format!("SELECT count(*) FROM {table}");
        let db = self.identity.connection();
        db.query_row(&sql, params![], |row| row.get(0)).unwrap()
    }

    fn sql(&self, sql: &str) {
        self.identity.connection().execute(sql, params![]).unwrap();
    }
}

#[test]
fn an_unknown_application_or_address_gets_a_page_and_no_redirect() {
    let mut setup = Setup::new();
    for (client, redirect) in [
        ("nobody", CALLBACK),
        ("shop", "https://app.example/callback/"),
        ("shop", "https://app.example/callback?x=1"),
        ("shop", "https://evil.example/callback"),
    ] {
        let reply = setup.call(&["idp.authorize", &Setup::query(client, redirect), SESSION]);
        assert_eq!(reply[0], "error", "{client} {redirect}");
    }
}

#[test]
fn a_code_works_once_for_its_application_address_and_verifier() {
    let mut setup = Setup::new();
    let code = setup.code();
    for (client, form) in [
        ("other", Setup::exchange(&code)),
        (
            "shop",
            Setup::exchange(&code).replace("callback", "elsewhere"),
        ),
    ] {
        assert_eq!(setup.token(client, &form).0, "400", "{client}");
    }
    let code = setup.code();
    let wrong = Setup::exchange(&code).replace(VERIFIER, &"x".repeat(44));
    assert_eq!(setup.token("shop", &wrong).0, "400");
    let code = setup.code();
    let (status, first) = setup.token("shop", &Setup::exchange(&code));
    assert_eq!(status, "200", "{first}");
    assert_eq!(setup.userinfo(&first["access_token"]), "200");
    // A second use ends what the first gave.
    assert_eq!(setup.token("shop", &Setup::exchange(&code)).0, "400");
    assert_eq!(setup.userinfo(&first["access_token"]), "401");
    assert_eq!(setup.refresh(&first["refresh_token"]).0, "400");
}

#[test]
fn a_reused_refresh_token_ends_the_grant() {
    let mut setup = Setup::new();
    let first = setup.signed_in();
    let (status, second) = setup.refresh(&first["refresh_token"]);
    assert_eq!(status, "200", "{second}");
    assert_ne!(first["refresh_token"], second["refresh_token"]);
    assert_eq!(setup.refresh(&first["refresh_token"]).0, "400");
    assert_eq!(setup.refresh(&second["refresh_token"]).0, "400");
    assert_eq!(setup.userinfo(&second["access_token"]), "401");
}

#[test]
fn scopes_never_grow_and_an_id_token_is_no_access_token() {
    let mut setup = Setup::new();
    let body = setup.signed_in();
    assert_eq!(setup.userinfo(&body["id_token"]), "401");
    assert_eq!(setup.userinfo(&body["refresh_token"]), "401");
    let form = format!(
        "grant_type=refresh_token&refresh_token={}&scope=openid%20profile",
        body["refresh_token"].as_str().unwrap()
    );
    assert_eq!(setup.token("shop", &form).1["error"], "invalid_scope");
}

#[test]
fn sign_out_password_change_disconnect_and_deletion_end_the_tokens() {
    for end in [
        "DELETE FROM browsers",
        "UPDATE browsers SET user_id=NULL",
        "UPDATE users SET password_hash='changed'",
        "UPDATE users SET session_mark='ended'",
        "disconnect",
        "DELETE FROM users",
    ] {
        let mut setup = Setup::new();
        let body = setup.signed_in();
        match end {
            "disconnect" => disconnect(setup.identity.connection(), 1, "shop").unwrap(),
            sql => setup.sql(sql),
        }
        assert_eq!(setup.userinfo(&body["access_token"]), "401", "{end}");
        assert_eq!(setup.refresh(&body["refresh_token"]).0, "400", "{end}");
    }
}

// A session that only ran out is not a sign-out.
#[test]
fn a_session_that_ran_out_keeps_its_grant() {
    let mut setup = Setup::new();
    let body = setup.signed_in();
    setup.sql("UPDATE browsers SET expires_at=1");
    setup.sql("DELETE FROM browsers");
    assert_eq!(setup.refresh(&body["refresh_token"]).0, "200");
}

#[test]
fn consent_takes_a_proof_from_the_same_session_and_only_once() {
    let mut setup = Setup::new();
    let asked = setup.call(&["idp.authorize", &Setup::query("shop", CALLBACK), SESSION]);
    assert_eq!(asked[0], "consent");
    let fields: Vec<String> = ["idp.decide", &asked[1], SESSION, "forged", "allow"]
        .map(str::to_owned)
        .to_vec();
    let db = setup.identity.connection();
    assert_eq!(setup.provider.call(&fields, db), Err("credentials"));
    let proof = csrf(SESSION);
    let decide = ["idp.decide", &asked[1], SESSION, &proof, "allow"];
    assert_eq!(setup.call(&decide)[0], "redirect");
    assert_eq!(setup.call(&decide)[0], "error");
}

#[test]
fn a_trusted_application_is_recorded_and_can_be_disconnected() {
    let mut setup = Setup::new();
    setup.provider.settings.clients[0].trusted = true;
    let body = setup.signed_in();
    let db = setup.identity.connection();
    let grants = grants_of(db, 1).unwrap();
    assert_eq!(grants[0].0, "shop");
    let wider = Setup::query("shop", CALLBACK).replace("openid%20", "openid%20profile%20");
    assert_eq!(
        setup.call(&["idp.authorize", &wider, SESSION])[0],
        "redirect"
    );
    let grants = grants_of(setup.identity.connection(), 1).unwrap();
    assert!(grants[0].1.contains("profile"), "{grants:?}");
    disconnect(setup.identity.connection(), 1, "shop").unwrap();
    assert_eq!(setup.userinfo(&body["access_token"]), "401");
}

// However often it was renewed since, an old refresh token ends the grant.
#[test]
fn a_refresh_token_spent_long_ago_still_ends_the_grant() {
    let mut setup = Setup::new();
    let first = setup.signed_in();
    let mut last = first.clone();
    for _ in 0..200 {
        last = setup.refresh(&last["refresh_token"]).1;
    }
    assert_eq!(setup.refresh(&first["refresh_token"]).0, "400");
    assert_eq!(setup.refresh(&last["refresh_token"]).0, "400");
    let rows = setup
        .identity
        .connection()
        .query("SELECT digest FROM oidc_issued", params![])
        .unwrap();
    assert!(rows.is_empty(), "{}", rows.len());
}

#[test]
fn wrong_secrets_never_lock_the_application_out() {
    let mut setup = Setup::new();
    let code = setup.code();
    let wrong = format!("Basic {}", STANDARD.encode("shop:wrong"));
    let statuses: Vec<String> = (0..40)
        .map(|_| setup.call(&["idp.token", &wrong, ""])[0].clone())
        .collect();
    assert_eq!(
        (statuses[0].as_str(), statuses[39].as_str()),
        ("401", "429")
    );
    assert_eq!(setup.token("shop", &Setup::exchange(&code)).0, "200");
}

// An application that stops being trusted was never consented to.
#[test]
fn what_a_trusted_application_was_given_is_no_consent() {
    let mut setup = Setup::new();
    setup.provider.settings.clients[0].trusted = true;
    let body = setup.signed_in();
    setup.provider.settings.clients[0].trusted = false;
    assert_eq!(setup.userinfo(&body["access_token"]), "401");
    let asked = setup.call(&["idp.authorize", &Setup::query("shop", CALLBACK), SESSION]);
    assert_eq!(asked[0], "consent");
}

#[test]
fn revoking_a_spent_refresh_token_ends_the_grant_and_a_zero_byte_is_refused() {
    let mut setup = Setup::new();
    let first = setup.signed_in();
    let second = setup.refresh(&first["refresh_token"]).1;
    let basic = format!("Basic {}", STANDARD.encode(format!("shop:{SECRET}")));
    let other = format!("Basic {}", STANDARD.encode(format!("other:{SECRET}")));
    let form = format!("token={}", first["refresh_token"].as_str().unwrap());
    setup.call(&["idp.revoke", &other, &form]);
    assert_eq!(setup.userinfo(&second["access_token"]), "200");
    setup.call(&["idp.revoke", &basic, &form]);
    assert_eq!(setup.userinfo(&second["access_token"]), "401");
    let query = Setup::query("shop", CALLBACK).replace("state=s", "state=a%00b");
    assert_eq!(setup.call(&["idp.authorize", &query, SESSION])[0], "error");
    assert_eq!(setup.refresh(&json!("a%00b.c")).0, "400");
}

/// The session ends between the read of it and the write of what it asked for.
/// A trigger does that: the read still answers with the session.
#[test]
fn a_sign_out_during_a_request_leaves_nothing_behind() {
    let end: &[&str] = match identity::testing::server() {
        None => &["CREATE TRIGGER ends AFTER UPDATE OF sid ON browsers
                   BEGIN DELETE FROM browsers WHERE digest=OLD.digest; END"],
        // PostgreSQL answers with the row as it was updated, then runs this.
        Some(_) => &[
            "CREATE FUNCTION ends() RETURNS trigger LANGUAGE plpgsql AS
             $$ BEGIN DELETE FROM browsers WHERE digest=OLD.digest; RETURN NULL; END $$",
            "CREATE TRIGGER ends AFTER UPDATE OF sid ON browsers
             FOR EACH ROW EXECUTE FUNCTION ends()",
        ],
    };
    for agreed_before in [true, false] {
        let mut setup = Setup::new();
        if agreed_before {
            setup.signed_in();
        }
        end.iter().for_each(|sql| setup.sql(sql));
        let reply = setup.call(&["idp.authorize", &Setup::query("shop", CALLBACK), SESSION]);
        assert_eq!(reply[0], "login", "{reply:?}");
        assert_eq!(setup.rows("oidc_issued"), 0);
    }
    // The answer to a consent page is held to the same.
    let mut setup = Setup::new();
    let asked = setup.call(&["idp.authorize", &Setup::query("shop", CALLBACK), SESSION]);
    assert_eq!(asked[0], "consent", "{asked:?}");
    end.iter().for_each(|sql| setup.sql(sql));
    let fields = ["idp.decide", &asked[1], SESSION, &csrf(SESSION), "allow"];
    let fields: Vec<String> = fields.iter().map(|f| (*f).to_owned()).collect();
    let refused = setup
        .provider
        .call(&fields, setup.identity.connection())
        .err();
    assert_eq!(refused, Some("credentials"));
    assert_eq!(setup.rows("oidc_issued") + setup.rows("oidc_grants"), 0);
}
