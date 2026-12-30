//! A sign-in at the provider that ends in a session of the identity store.
use super::*;
use crate::identity::{Identity, testing};

const PASSWORD: &str = "fixture passphrase only";
const ADA: &str = "ada@site.test";

struct Site {
    provider: Provider,
    auth: Identity,
    oidc: Oidc,
    path: String,
    /// Last, so that the databases are closed when it goes: Windows does not
    /// remove a file that is open.
    _folder: Folder,
}

struct Folder(std::path::PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.0).unwrap();
    }
}

fn texts(fields: &[&str]) -> Vec<String> {
    fields.iter().map(|field| (*field).to_owned()).collect()
}

impl Site {
    fn new() -> Self {
        let folder = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(token().unwrap());
        std::fs::create_dir(&folder).unwrap();
        let path = folder.join("identity.db").to_str().unwrap().to_owned();
        let provider = Provider::start();
        let auth = Identity::open(&path, Default::default()).unwrap();
        let mut settings = provider.settings();
        settings["accounts"] = json!(true);
        let settings = serde_json::from_value(settings).unwrap();
        let oidc = Oidc::open(settings, auth.connection()).unwrap();
        Self {
            provider,
            auth,
            oidc,
            path,
            _folder: Folder(folder),
        }
    }

    fn call(&mut self, fields: &[&str]) -> Reply {
        self.auth.call(&texts(fields))
    }

    fn outside(&mut self, fields: &[&str]) -> Reply {
        self.auth.outside(&mut self.oidc, &texts(fields))
    }

    fn count(&self, table: &str) -> i64 {
        let sql = format!("SELECT count(*) FROM {table}");
        testing::raw(&self.path)
            .query_row(&sql, [], |row| row.get(0))
            .unwrap()
    }

    fn guest(&mut self) -> (String, String) {
        let reply = self.call(&["auth.beginBrowser"]).unwrap();
        (reply[0].clone(), reply[2].clone())
    }

    /// A browser signed in with the password.
    fn password(&mut self, email: &str) -> (String, String) {
        let (secret, proof) = self.guest();
        let login = ["auth.browserLogin", &secret, &proof, email, PASSWORD, "600"];
        let opened = self.call(&login).unwrap();
        let form = self.call(&["auth.browser", &opened[0]]).unwrap();
        (opened[0].clone(), form[0].clone())
    }

    fn register(&mut self, email: &str) {
        self.call(&["auth.register", email, PASSWORD]).unwrap();
    }

    /// Follows a sign-in that was begun to its return. `verified` is the
    /// provider's claim, or none.
    fn come_back(
        &mut self,
        begun: &[String],
        browser: &str,
        verified: Option<bool>,
    ) -> Vec<String> {
        let url = Url::parse(&begun[2]).unwrap();
        let query = |name: &str| {
            let found = url.query_pairs().find(|p| p.0 == name);
            found.unwrap().1.into_owned()
        };
        let mut claims = self.provider.id_claims(&query("nonce"));
        if let Some(verified) = verified {
            claims["email_verified"] = json!(verified);
        }
        let signed = self.provider.signer.token("JWT", &claims);
        self.provider.answer(200, &signed);
        let state = query("state");
        self.outside(&[
            "oidc.signIn",
            &begun[0],
            &state,
            "code",
            "",
            browser,
            "600",
            "",
        ])
        .unwrap()
    }

    fn begin(&mut self) -> Vec<String> {
        let fields = texts(&["oidc.begin", "/account"]);
        self.oidc.call(&fields, self.auth.connection()).unwrap()
    }

    fn sign_in(&mut self, browser: &str, verified: Option<bool>) -> Vec<String> {
        let begun = self.begin();
        self.come_back(&begun, browser, verified)
    }

    fn connect(&mut self, session: &(String, String)) -> Vec<String> {
        let fields = ["oidc.connect", &session.0, &session.1, PASSWORD, "/account"];
        self.outside(&fields).unwrap()
    }
}

#[test]
fn a_new_person_with_a_verified_address_gets_an_account_and_a_usual_session() {
    let mut site = Site::new();
    let (guest, _) = site.guest();
    site.call(&["auth.values.put", &guest, "basket", "[1]"])
        .unwrap();
    let reply = site.sign_in(&guest, Some(true));
    assert_eq!(reply[..2], ["signed_in", "/account"]);
    let (session, user) = (reply[2].clone(), reply[4].clone());
    let seen = site.call(&["auth.browser", &session, "v2"]).unwrap();
    assert_eq!(seen[1..4], [user.as_str(), ADA, seen[3].as_str()]);
    // What the guest kept came along, and the guest's secret is spent.
    assert_eq!(
        site.call(&["auth.values.get", &session, "basket"]).unwrap(),
        ["[1]"]
    );
    assert_eq!(site.count("oidc_sessions"), 0);
    assert_eq!(site.count("users WHERE verified_at IS NOT NULL"), 1);
    // The next time it is the same account.
    let again = site.sign_in("", None);
    assert_eq!(again[0], "signed_in");
    assert_eq!(again[4], user);
    assert_eq!(site.count("users"), 1);
}

#[test]
fn silence_about_an_address_makes_no_account_and_says_nothing_about_one() {
    let mut site = Site::new();
    for verified in [None, Some(false)] {
        assert_eq!(site.sign_in("", verified), ["refused", "/account"]);
    }
    assert_eq!(site.count("users"), 0);
    site.register(ADA);
    for verified in [None, Some(false)] {
        assert_eq!(site.sign_in("", verified), ["refused", "/account"]);
    }
}

#[test]
fn an_address_never_connects_an_account_by_itself() {
    let mut site = Site::new();
    site.register("ADA@site.test");
    assert_eq!(site.sign_in("", Some(true)), ["exists", "/account"]);
    assert_eq!(site.count("outside_links"), 0);
    assert_eq!(site.count("browsers WHERE user_id IS NOT NULL"), 0);
}

#[test]
fn a_signed_in_person_connects_the_provider_with_a_proof() {
    let mut site = Site::new();
    site.register("other@site.test");
    let session = site.password("other@site.test");
    let wrong = [
        "oidc.connect",
        &session.0,
        &session.1,
        "not the password",
        "/",
    ];
    assert_eq!(site.outside(&wrong), Err("credentials"));
    let forged = token().unwrap();
    let unproven = ["oidc.connect", &session.0, &forged, PASSWORD, "/"];
    assert_eq!(site.outside(&unproven), Err("credentials"));

    // The return counts only in the browser that asked.
    let begun = site.connect(&session);
    let elsewhere = site.password("other@site.test");
    let failed = ["failed", "/account", "callback"];
    assert_eq!(site.come_back(&begun, &elsewhere.0, None), failed);
    let begun = site.connect(&session);
    assert_eq!(site.come_back(&begun, "", None), failed);
    // And only while that session lasts.
    let begun = site.connect(&session);
    site.call(&["auth.browserLogout", &session.0, &session.1])
        .unwrap();
    assert_eq!(site.come_back(&begun, &session.0, None), failed);
    assert_eq!(site.count("outside_links"), 0);

    let session = site.password("other@site.test");
    let begun = site.connect(&session);
    assert_eq!(
        site.come_back(&begun, &session.0, None),
        ["connected", "/account"]
    );
    let links = site.outside(&["oidc.links", &session.0]).unwrap();
    assert_eq!(links[0], site.provider.issuer);
    // Now the provider signs that account in, whatever address it says.
    let reply = site.sign_in("", None);
    assert_eq!(reply[0], "signed_in");
    assert_eq!(reply[5], "other@site.test");

    // Another account cannot take the same person.
    site.register("third@site.test");
    let third = site.password("third@site.test");
    let begun = site.connect(&third);
    assert_eq!(
        site.come_back(&begun, &third.0, None),
        ["taken", "/account"]
    );
}

#[test]
fn a_sign_out_while_the_provider_answers_ends_the_connecting() {
    let mut site = Site::new();
    site.register(ADA);
    let session = site.password(ADA);
    let begun = site.connect(&session);
    site.provider.state.lock().unwrap().slow = Duration::from_millis(800);
    let mut other = Identity::open(&site.path, Default::default()).unwrap();
    let (secret, proof) = session.clone();
    let leaving = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        other.call(&texts(&["auth.browserLogout", &secret, &proof]))
    });
    let failed = ["failed", "/account", "callback"];
    assert_eq!(site.come_back(&begun, &session.0, None), failed);
    leaving.join().unwrap().unwrap();
    assert_eq!(site.count("outside_links"), 0);
}

#[test]
fn a_connect_return_signs_nobody_into_a_session_of_the_provider() {
    let mut site = Site::new();
    site.register(ADA);
    let session = site.password(ADA);
    let begun = site.connect(&session);
    let url = Url::parse(&begun[2]).unwrap();
    let state = url.query_pairs().find(|p| p.0 == "state").unwrap().1;
    let nonce = url.query_pairs().find(|p| p.0 == "nonce").unwrap().1;
    let claims = site.provider.id_claims(&nonce);
    let signed = site.provider.signer.token("JWT", &claims);
    site.provider.answer(200, &signed);
    let finish = texts(&["oidc.finish", &begun[0], &state, "code", ""]);
    let reply = site.oidc.call(&finish, site.auth.connection()).unwrap();
    assert_eq!(reply, ["failed", "/account", "callback"]);
    assert_eq!(site.count("oidc_sessions"), 0);
}

#[test]
fn the_last_way_into_an_account_stays() {
    let mut site = Site::new();
    let reply = site.sign_in("", Some(true));
    let session = reply[2].clone();
    let proof = site.call(&["auth.browser", &session]).unwrap()[0].clone();
    let disconnect = ["oidc.disconnect", &session, &proof, ""];
    assert_eq!(site.outside(&disconnect), Err("input"));
    assert_eq!(site.count("outside_links"), 1);

    site.register("other@site.test");
    let other = site.password("other@site.test");
    let link = testing::raw(&site.path);
    link.execute("DELETE FROM outside_links", []).unwrap();
    let begun = site.connect(&other);
    site.come_back(&begun, &other.0, None);
    let disconnect = ["oidc.disconnect", &other.0, &other.1, PASSWORD];
    site.outside(&disconnect).unwrap();
    assert_eq!(site.count("outside_links"), 0);
}

#[test]
fn a_deleted_person_loses_sessions_and_connection_and_the_account_stays() {
    let mut site = Site::new();
    let reply = site.sign_in("", Some(true));
    let session = reply[2].clone();
    let claims = site.provider.notice_claims("gone-1");
    let notice = site.provider.signer.token("secevent+jwt", &claims);
    let notice = texts(&["oidc.notice", &notice]);
    let told = site.oidc.call(&notice, site.auth.connection()).unwrap();
    assert_eq!(told, ["purged", "player-1"]);
    assert_eq!(site.call(&["auth.browser", &session]), Err("credentials"));
    assert_eq!(site.count("outside_links"), 0);
    assert_eq!(site.count("users"), 1);
    assert_eq!(
        site.sign_in("", Some(true)),
        ["failed", "/account", "removed"]
    );
}

#[test]
fn it_is_off_unless_the_settings_turn_it_on() {
    let mut site = Site::new();
    let settings = serde_json::from_value(site.provider.settings()).unwrap();
    site.oidc = Oidc::open(settings, site.auth.connection()).unwrap();
    let guest = site.guest();
    let browser = &guest.0;
    for fields in [
        &["oidc.links", browser][..],
        &["oidc.connect", browser, &guest.1, "", "/"],
        &["oidc.signIn", browser, "", "", "", "", "600", ""],
        &["oidc.disconnect", browser, &guest.1, ""],
    ] {
        assert_eq!(site.outside(fields), Err("denied"), "{fields:?}");
    }
}
