//! Exercise the raw provider trust boundary independently of the HTTP forms.
use super::{
    AuthThrottle, Identity, codes::Purpose, digest, mailer::publish, private_directory, token,
};
use std::{fs, path::PathBuf};

struct Private(PathBuf);

impl Private {
    fn new() -> Self {
        let root = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(token().unwrap());
        let builder = &mut fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder.create(&root).unwrap();
        Self(root)
    }

    fn auth(&self) -> Identity {
        Identity::open(
            self.0.join("id.sqlite").to_str().unwrap(),
            Default::default(),
        )
        .unwrap()
    }
}

impl Drop for Private {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn args(fields: &[&str]) -> Vec<String> {
    fields.iter().map(|s| s.to_string()).collect()
}

const ADDRESS: &str = "Jo@example.test";
const PASSWORD: &str = "fixture passphrase only";

#[test]
fn browser_and_bearer_login_share_attempts_but_stale_guests_do_not_count() {
    let dir = Private::new();
    let open = || {
        Identity::open(
            dir.0.join("id.sqlite").to_str().unwrap(),
            AuthThrottle {
                max_attempts: 2,
                window_seconds: 60,
            },
        )
        .unwrap()
    };
    let mut browser = open();
    let mut bearer = open();
    let guest = browser.call(&args(&["auth.beginBrowser"])).unwrap();
    let (secret, csrf) = (&guest[0], &guest[2]);
    bearer
        .call(&args(&["auth.register", ADDRESS, PASSWORD]))
        .unwrap();
    let login =
        |password: &str| args(&["auth.browserLogin", secret, csrf, ADDRESS, password, "60"]);
    let bearer_login = args(&["auth.login", "JO@EXAMPLE.test", PASSWORD, "60"]);
    browser.call(&login(PASSWORD)).unwrap();
    for _ in 0..2 {
        assert_eq!(browser.call(&login("incorrect")), Err("credentials"));
    }
    assert!(bearer.call(&bearer_login).is_ok());
    let guest = browser.call(&args(&["auth.beginBrowser"])).unwrap();
    let login = |password: &str| {
        args(&[
            "auth.browserLogin",
            &guest[0],
            &guest[2],
            ADDRESS,
            password,
            "60",
        ])
    };
    assert_eq!(browser.call(&login("incorrect")), Err("credentials"));
    assert_eq!(
        bearer.call(&args(&["auth.login", ADDRESS, "incorrect", "60"])),
        Err("credentials")
    );
    assert_eq!(browser.call(&login(PASSWORD)), Err("credentials"));
    assert_eq!(bearer.call(&bearer_login), Err("credentials"));
    assert!(browser.call(&args(&["auth.browser", &guest[0]])).is_ok());
}

#[test]
fn browser_proofs_and_bearer_credentials_are_separate() {
    let dir = Private::new();
    let mut auth = dir.auth();
    let guest = auth.call(&args(&["auth.beginBrowser"])).unwrap();
    let (secret, proof) = (&guest[0], &guest[2]);
    assert_eq!(auth.call(&args(&["auth.user", secret])), Err("missing"));
    assert_eq!(auth.call(&args(&["auth.logout", secret])).unwrap(), ["0"]);
    assert_eq!(
        auth.call(&args(&["auth.browser", proof])),
        Err("credentials")
    );
    for forged in [secret, &digest(secret), &token().unwrap()] {
        assert_eq!(
            auth.call(&args(&[
                "auth.browserRegister",
                secret,
                forged,
                ADDRESS,
                PASSWORD
            ])),
            Err("credentials")
        );
    }
    assert_eq!(
        auth.call(&args(&[
            "auth.browserLogin",
            secret,
            proof,
            ADDRESS,
            PASSWORD,
            "0"
        ])),
        Err("input")
    );
    assert_eq!(
        auth.call(&args(&["auth.requestRecovery", secret, proof, ADDRESS])),
        Err("denied")
    );
    assert_eq!(
        auth.call(&args(&[
            "auth.resetPassword",
            secret,
            proof,
            secret,
            PASSWORD
        ])),
        Err("denied")
    );
    assert_eq!(
        auth.call(&args(&[
            "auth.requestRecovery",
            secret,
            proof,
            ADDRESS,
            "elsewhere"
        ])),
        Err("operation")
    );
    let count: i64 = auth
        .db
        .query_row("SELECT count(*) FROM users", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 0);
}

#[test]
fn publish_never_overwrites_an_existing_message() {
    let dir = Private::new();
    let key = token().unwrap();
    let path = dir.0.join(format!("ks-reset-{key}.json"));
    publish(&dir.0, Purpose::Reset, &key, "first").unwrap();
    assert!(publish(&dir.0, Purpose::Reset, &key, "second").is_err());
    assert_eq!(fs::read_to_string(path).unwrap(), "first");
    assert_eq!(fs::read_dir(&dir.0).unwrap().count(), 1);
    assert!(private_directory(&dir.0.join("missing")).is_err());
    #[cfg(unix)]
    {
        use std::os::unix::fs::{PermissionsExt, symlink};
        let link = dir.0.join("link");
        symlink(&dir.0, &link).unwrap();
        assert!(private_directory(&link).is_err());
        fs::set_permissions(&dir.0, fs::Permissions::from_mode(0o755)).unwrap();
        assert!(private_directory(&dir.0).is_err());
    }
}

#[test]
fn failed_spooling_rolls_back_without_disclosing_account_or_code() {
    let dir = Private::new();
    let mut auth = dir.auth().with_recovery_outbox(dir.0.to_str()).unwrap();
    let guest = auth.call(&args(&["auth.beginBrowser"])).unwrap();
    let (secret, proof) = (&guest[0], &guest[2]);
    auth.call(&args(&["auth.register", ADDRESS, PASSWORD]))
        .unwrap();
    let request = args(&["auth.requestRecovery", secret, proof, ADDRESS]);
    let missing = auth
        .call(&args(&[
            "auth.requestRecovery",
            secret,
            proof,
            "unknown@example.test",
        ]))
        .unwrap();
    assert!(missing.is_empty());
    // A directory can become unavailable between initial validation and
    // the exclusive file creation. Exercise that error without permissions.
    auth.outbox = Some(dir.0.join("missing"));
    assert_eq!(auth.mail_reset(Some(secret), ADDRESS).unwrap(), missing);
    let count: i64 = auth
        .db
        .query_row("SELECT count(*) FROM password_resets", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 0);
    auth.outbox = Some(dir.0.clone());
    assert_eq!(auth.call(&request).unwrap(), missing);
    let first: String = auth
        .db
        .query_row("SELECT digest FROM password_resets", [], |r| r.get(0))
        .unwrap();
    auth.db
        .execute("UPDATE password_resets SET expires_at=expires_at-61", [])
        .unwrap();
    assert_eq!(auth.call(&request).unwrap(), missing);
    let next: String = auth
        .db
        .query_row("SELECT digest FROM password_resets", [], |r| r.get(0))
        .unwrap();
    assert_ne!(first, next);
    assert!(!dir.0.join(format!("ks-reset-{first}.json")).exists());
    assert!(dir.0.join(format!("ks-reset-{next}.json")).exists());
}

#[test]
fn the_sessions_setting_only_shortens_a_sign_in() {
    let dir = Private::new();
    let settings = |text: &str| serde_json::from_str::<super::Sessions>(text).unwrap();
    assert!(
        dir.auth()
            .with_sessions(Some(settings(r#"{"seconds":0}"#)))
            .is_err()
    );
    assert!(
        dir.auth()
            .with_sessions(Some(settings(r#"{"seconds":600,"idleSeconds":900}"#)))
            .is_err()
    );
    let limit = settings(r#"{"seconds":7200,"idleSeconds":900}"#);
    assert_eq!(limit.lasts(3600), 3600);
    assert_eq!(limit.lasts(86400), 7200);
    assert_eq!(limit.quiet(None, 3600), Some(900));
    assert_eq!(limit.quiet(Some(600), 3600), Some(600));
    assert_eq!(limit.quiet(Some(1800), 3600), Some(900));
    assert_eq!(limit.quiet(None, 600), None);
    let mut auth = dir.auth().with_sessions(Some(limit)).unwrap();
    auth.call(&args(&["auth.register", ADDRESS, PASSWORD]))
        .unwrap();
    for (life, seconds) in [("86400", "7200"), ("600", "600")] {
        let guest = auth.call(&args(&["auth.beginBrowser"])).unwrap();
        let fields = [
            "auth.browserLogin",
            &guest[0],
            &guest[2],
            ADDRESS,
            PASSWORD,
            life,
        ];
        assert_eq!(auth.call(&args(&fields)).unwrap()[1], seconds, "{life}");
    }
}
