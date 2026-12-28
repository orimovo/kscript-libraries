//! Relying party tests against a local provider with keys generated per test.
use super::*;
use ring::{
    rand::SystemRandom,
    signature::{ECDSA_P256_SHA256_FIXED_SIGNING, EcdsaKeyPair, KeyPair},
};
use serde_json::json;
use std::{
    io::{Read, Write},
    net::TcpListener,
    sync::{Arc, Mutex},
};

struct Signer {
    pair: EcdsaKeyPair,
    random: SystemRandom,
    kid: &'static str,
}

impl Signer {
    fn new(kid: &'static str) -> Self {
        let random = SystemRandom::new();
        let pkcs8 =
            EcdsaKeyPair::generate_pkcs8(&ECDSA_P256_SHA256_FIXED_SIGNING, &random).unwrap();
        let pair =
            EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_FIXED_SIGNING, pkcs8.as_ref(), &random)
                .unwrap();
        Self { pair, random, kid }
    }

    fn jwk(&self) -> Value {
        let point = self.pair.public_key().as_ref();
        json!({
            "kty": "EC", "crv": "P-256", "use": "sig", "alg": "ES256", "kid": self.kid,
            "x": URL_SAFE_NO_PAD.encode(&point[1..33]),
            "y": URL_SAFE_NO_PAD.encode(&point[33..65]),
        })
    }

    fn sign(&self, header: Value, claims: &Value) -> String {
        let part = |v: &Value| URL_SAFE_NO_PAD.encode(serde_json::to_vec(v).unwrap());
        let signed = format!("{}.{}", part(&header), part(claims));
        let signature = self.pair.sign(&self.random, signed.as_bytes()).unwrap();
        format!("{signed}.{}", URL_SAFE_NO_PAD.encode(signature.as_ref()))
    }

    fn token(&self, typ: &str, claims: &Value) -> String {
        self.sign(json!({"alg": "ES256", "kid": self.kid, "typ": typ}), claims)
    }
}

#[derive(Default)]
struct State {
    discovery: Value,
    keys: Value,
    token: (u16, Value),
    /// How long the token answer takes.
    slow: Duration,
    requests: Vec<(String, String)>,
}

struct Provider {
    issuer: String,
    state: Arc<Mutex<State>>,
    signer: Signer,
}

impl Provider {
    fn start() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let issuer = format!("http://{}", listener.local_addr().unwrap());
        let signer = Signer::new("one");
        let state = Arc::new(Mutex::new(State {
            discovery: json!({
                "issuer": issuer,
                "authorization_endpoint": format!("{issuer}/authorize"),
                "token_endpoint": format!("{issuer}/token"),
                "jwks_uri": format!("{issuer}/keys"),
                "end_session_endpoint": format!("{issuer}/logout"),
            }),
            keys: json!({"keys": [signer.jwk()]}),
            token: (200, json!({})),
            slow: Duration::ZERO,
            requests: vec![],
        }));
        let shared = state.clone();
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { break };
                let shared = shared.clone();
                std::thread::spawn(move || {
                    let mut data = vec![];
                    let mut chunk = [0; 4096];
                    let request = loop {
                        let n = stream.read(&mut chunk).unwrap_or(0);
                        data.extend_from_slice(&chunk[..n]);
                        let text = String::from_utf8_lossy(&data).into_owned();
                        if let Some((head, body)) = text.split_once("\r\n\r\n") {
                            let length: usize = head
                                .lines()
                                .find_map(|l| {
                                    l.to_ascii_lowercase()
                                        .strip_prefix("content-length:")
                                        .map(|v| v.trim().parse().unwrap())
                                })
                                .unwrap_or(0);
                            if body.len() >= length {
                                break text;
                            }
                        }
                        if n == 0 {
                            return;
                        }
                    };
                    let path = request.split_whitespace().nth(1).unwrap().to_owned();
                    if path == "/token" {
                        std::thread::sleep(shared.lock().unwrap().slow);
                    }
                    let (status, body) = {
                        let mut state = shared.lock().unwrap();
                        state.requests.push((path.clone(), request.clone()));
                        match path.as_str() {
                            "/.well-known/openid-configuration" => (200, state.discovery.clone()),
                            "/keys" => (200, state.keys.clone()),
                            "/token" => state.token.clone(),
                            _ => (404, json!({})),
                        }
                    };
                    let body = body.to_string();
                    let _ = write!(
                        stream,
                        "HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nLocation: /keys\r\nContent-Length: {}\r\n\r\n{body}",
                        body.len()
                    );
                    // Close an unannounced idle connection a little later, as
                    // real servers do.
                    std::thread::sleep(Duration::from_millis(100));
                });
            }
        });
        Self {
            issuer,
            state,
            signer,
        }
    }

    fn client(&self) -> (Oidc, Db) {
        let db = crate::identity::testing::blank();
        let settings: Settings = serde_json::from_value(self.settings()).unwrap();
        (Oidc::open(settings, &db).unwrap(), db)
    }

    fn settings(&self) -> Value {
        json!({
            "issuer": self.issuer,
            "clientId": "site",
            "clientSecret": "fixture secret:+",
            "redirectUri": "https://site.test/auth/callback",
            "postLogoutRedirectUri": "https://site.test/",
        })
    }

    // A client with its own time to finish a sign-in, on a database in use.
    fn waiting(&self, seconds: i64, db: &Db) -> Result<Oidc, &'static str> {
        let mut settings = self.settings();
        settings["signInSeconds"] = json!(seconds);
        Oidc::open(serde_json::from_value(settings).unwrap(), db)
    }

    fn requests(&self, path: &str) -> Vec<String> {
        self.state
            .lock()
            .unwrap()
            .requests
            .iter()
            .filter(|r| r.0 == path)
            .map(|r| r.1.clone())
            .collect()
    }

    fn answer(&self, status: u16, id_token: &str) {
        self.state.lock().unwrap().token = (status, json!({"id_token": id_token}));
    }

    fn id_claims(&self, nonce: &str) -> Value {
        let now = now().unwrap();
        json!({"iss": self.issuer, "aud": "site", "sub": "player-1", "name": "Ada\u{7}",
               "email": "ada@site.test", "nonce": nonce, "iat": now, "exp": now + 300})
    }

    fn notice_claims(&self, jti: &str) -> Value {
        let mut events = Map::new();
        events.insert(PURGED.into(), json!({}));
        json!({"iss": self.issuer, "aud": "site", "iat": now().unwrap(), "jti": jti,
               "sub_id": {"format": "iss_sub", "iss": self.issuer, "sub": "player-1"},
               "events": events})
    }

    fn question_claims(&self, jti: &str) -> Value {
        let now = now().unwrap();
        json!({"iss": self.issuer, "aud": "site", "iat": now, "exp": now + 60, "jti": jti,
               "sub_id": {"format": "iss_sub", "iss": self.issuer, "sub": "player-1"}})
    }
}

fn call(client: &mut Oidc, db: &mut Db, fields: &[&str]) -> Reply {
    let fields: Vec<String> = fields.iter().map(|s| (*s).to_owned()).collect();
    client.call(&fields, db)
}

struct Started {
    secret: String,
    state: String,
    nonce: String,
    challenge: String,
}

fn start(client: &mut Oidc, db: &mut Db, return_to: &str) -> Started {
    let reply = call(client, db, &["oidc.begin", return_to]).unwrap();
    let url = Url::parse(&reply[2]).unwrap();
    let query = |name: &str| {
        url.query_pairs()
            .find(|p| p.0 == name)
            .map(|p| p.1.into_owned())
            .unwrap()
    };
    assert_eq!(query("response_type"), "code");
    assert_eq!(query("code_challenge_method"), "S256");
    assert!(query("scope").split(' ').any(|s| s == "openid"));
    assert!(is_token(&query("state")) && is_token(&query("nonce")));
    Started {
        secret: reply[0].clone(),
        state: query("state"),
        nonce: query("nonce"),
        challenge: query("code_challenge"),
    }
}

fn finish(client: &mut Oidc, db: &mut Db, started: &Started) -> Vec<String> {
    let fields = ["oidc.finish", &started.secret, &started.state, "code-1", ""];
    call(client, db, &fields).unwrap()
}

fn sign_in(provider: &Provider, client: &mut Oidc, db: &mut Db) -> String {
    let started = start(client, db, "/account?tab=1");
    let claims = provider.id_claims(&started.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(client, db, &started);
    assert_eq!(reply[0], "signed_in");
    reply[1].clone()
}

#[test]
fn code_flow_issues_a_digest_only_session() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let started = start(&mut client, &mut db, "/account?tab=1");
    let claims = provider.id_claims(&started.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(&mut client, &mut db, &started);
    assert_eq!(
        (
            reply[0].as_str(),
            reply[3].as_str(),
            reply[4].as_str(),
            reply[5].as_str()
        ),
        ("signed_in", "/account?tab=1", "player-1", "Ada")
    );

    let request = provider.requests("/token").remove(0);
    let (head, body) = request.split_once("\r\n\r\n").unwrap();
    let pairs: std::collections::HashMap<_, _> = Url::parse(&format!("http://x.invalid/?{body}"))
        .unwrap()
        .query_pairs()
        .into_owned()
        .collect();
    assert_eq!(pairs["grant_type"], "authorization_code");
    assert_eq!(pairs["redirect_uri"], "https://site.test/auth/callback");
    assert_eq!(
        URL_SAFE_NO_PAD.encode(Sha256::digest(pairs["code_verifier"].as_bytes())),
        started.challenge
    );
    assert!(!body.contains("fixture"));
    assert!(head.contains(&STANDARD.encode("site:fixture+secret%3A%2B")));

    let session = reply[1].clone();
    let view = call(&mut client, &mut db, &["oidc.session", &session]).unwrap();
    assert_eq!(view[1], "player-1");
    let stored: String = db
        .query_row("SELECT digest FROM oidc_sessions", [], |r| r.get(0))
        .unwrap();
    assert_eq!(stored, digest(&session));

    // The same callback cannot be spent twice.
    assert_eq!(finish(&mut client, &mut db, &started), ["expired"]);
}

#[test]
fn callback_is_bound_to_the_browser_that_started_it() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let first = start(&mut client, &mut db, "/");
    let second = start(&mut client, &mut db, "//evil.example");
    let crossed = ["oidc.finish", &second.secret, &first.state, "code", ""];
    // A wrong state signs nobody in and leaves the sign-in waiting.
    let reply = call(&mut client, &mut db, &crossed).unwrap();
    assert_eq!(reply, ["mismatch"]);
    let claims = provider.id_claims(&second.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut client, &mut db, &second)[0], "signed_in");
    let unknown = ["oidc.finish", &"a".repeat(64), &first.state, "code", ""];
    assert_eq!(call(&mut client, &mut db, &unknown).unwrap(), ["expired"]);
    let denied = [
        "oidc.finish",
        &first.secret,
        &first.state,
        "",
        "access_denied",
    ];
    assert_eq!(
        call(&mut client, &mut db, &denied).unwrap(),
        ["declined", "/"]
    );
    let late = start(&mut client, &mut db, "/");
    db.execute("UPDATE oidc_logins SET expires_at=0", [])
        .unwrap();
    assert_eq!(finish(&mut client, &mut db, &late), ["expired"]);
    assert_eq!(provider.requests("/token").len(), 1);
}

#[test]
fn return_paths_stay_on_this_site() {
    for bad in [
        "",
        "a",
        "//x",
        "/\\x",
        "https://x",
        "/a/../b",
        "/%2e%2e/b",
        "/a b",
        "/a\nb",
        "/#x",
    ] {
        assert_eq!(safe_path(bad), "/", "{bad:?}");
    }
    assert_eq!(safe_path("/a/b?c=//d"), "/a/b?c=//d");
}

#[test]
fn bad_id_tokens_never_sign_in() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let other = Signer::new("one");
    let cases: Vec<Box<dyn Fn(Value) -> String + '_>> = {
        let with = |name: &'static str, value: Value| -> Box<dyn Fn(Value) -> String + '_> {
            let signer = &provider.signer;
            Box::new(move |mut claims: Value| {
                claims[name] = value.clone();
                signer.token("JWT", &claims)
            })
        };
        let header = |head: Value| -> Box<dyn Fn(Value) -> String + '_> {
            let signer = &provider.signer;
            Box::new(move |claims| signer.sign(head.clone(), &claims))
        };
        vec![
            with("iss", json!("https://other.test")),
            with("aud", json!("other")),
            with("aud", json!(["site", "other"])),
            with("azp", json!("other")),
            with("exp", json!(0)),
            with("iat", json!(now().unwrap() + 3600)),
            with("nonce", json!("0".repeat(64))),
            with("sub", json!("")),
            header(json!({"alg": "none"})),
            header(json!({"alg": "HS256"})),
            header(json!({"alg": "RS256"})),
            header(json!({"alg": "ES384"})),
            header(json!({"alg": "ES256", "crit": ["x"], "x": 1})),
            header(json!({"alg": "ES256", "typ": "secevent+jwt"})),
            header(json!({"alg": "ES256", "kid": "unknown"})),
            Box::new(|claims| other.token("JWT", &claims)),
            Box::new(|claims| {
                let token = provider.signer.token("JWT", &claims);
                let (head, _) = token.rsplit_once('.').unwrap();
                // A DER-shaped or truncated signature is not the 64-byte form.
                format!("{head}.{}", URL_SAFE_NO_PAD.encode([0x30u8; 70]))
            }),
            Box::new(|claims| provider.signer.token("JWT", &claims) + "="),
            Box::new(|claims| provider.signer.token("JWT", &claims) + ".x"),
        ]
    };
    for (index, forge) in cases.iter().enumerate() {
        let started = start(&mut client, &mut db, "/");
        let claims = provider.id_claims(&started.nonce);
        provider.answer(200, &forge(claims));
        assert_eq!(
            finish(&mut client, &mut db, &started),
            ["failed", "/", "token"],
            "{index}"
        );
    }
    let count: i64 = db
        .query_row("SELECT count(*) FROM oidc_sessions", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 0);
    // Unknown key IDs may not drive repeated key downloads.
    assert_eq!(provider.requests("/keys").len(), 1);
}

#[test]
fn token_endpoint_failures_and_redirects_fail() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    for status in [302, 400, 500] {
        let started = start(&mut client, &mut db, "/");
        let claims = provider.id_claims(&started.nonce);
        provider.answer(status, &provider.signer.token("JWT", &claims));
        assert_eq!(
            finish(&mut client, &mut db, &started),
            ["failed", "/", "exchange"]
        );
    }
}

#[test]
fn discovery_must_name_the_issuer_and_keep_server_endpoints_on_it() {
    for (field, value) in [
        ("issuer", "https://other.test"),
        ("token_endpoint", "http://127.0.0.1:1/token"),
        ("jwks_uri", "https://other.test/keys"),
        ("authorization_endpoint", "https://other.test/authorize"),
        ("end_session_endpoint", "https://other.test/logout"),
    ] {
        let provider = Provider::start();
        provider.state.lock().unwrap().discovery[field] = json!(value);
        let (mut client, mut db) = provider.client();
        let reply = call(&mut client, &mut db, &["oidc.begin", "/"]);
        assert_eq!(reply, Err("unavailable"), "{field}");
    }
}

#[test]
fn csrf_guards_posts_and_logout_ends_the_session() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let session = sign_in(&provider, &mut client, &mut db);
    let other = sign_in(&provider, &mut client, &mut db);
    let proof = call(&mut client, &mut db, &["oidc.session", &session]).unwrap()[0].clone();
    for (secret, submitted) in [
        (&other, proof.as_str()),
        (&session, ""),
        (&session, &*other),
    ] {
        for op in ["oidc.post", "oidc.logout"] {
            let reply = call(&mut client, &mut db, &[op, secret, submitted]);
            assert_eq!(reply, Err("credentials"));
        }
    }
    assert!(call(&mut client, &mut db, &["oidc.post", &session, &proof]).is_ok());
    let reply = call(&mut client, &mut db, &["oidc.logout", &session, &proof]).unwrap();
    let url = Url::parse(&reply[0]).unwrap();
    assert_eq!(url.path(), "/logout");
    assert!(
        url.query_pairs()
            .any(|p| p.0 == "client_id" && p.1 == "site")
    );
    assert!(url.query_pairs().any(|p| p.0 == "post_logout_redirect_uri"));
    assert_eq!(
        call(&mut client, &mut db, &["oidc.session", &session]),
        Err("credentials")
    );
    db.execute("UPDATE oidc_sessions SET expires_at=0", [])
        .unwrap();
    assert_eq!(
        call(&mut client, &mut db, &["oidc.session", &other]),
        Err("credentials")
    );
}

#[test]
fn deletion_notices_purge_sessions_once() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let session = sign_in(&provider, &mut client, &mut db);
    let claims = provider.notice_claims("n1");
    let notice = provider.signer.token("secevent+jwt", &claims);
    let reply = call(&mut client, &mut db, &["oidc.notice", &notice]).unwrap();
    assert_eq!(reply, ["purged", "player-1"]);
    assert_eq!(
        call(&mut client, &mut db, &["oidc.session", &session]),
        Err("credentials")
    );
    assert_eq!(
        call(&mut client, &mut db, &["oidc.notice", &notice]),
        Err("invalid_request")
    );

    let mut verification = provider.notice_claims("n2");
    let mut events = Map::new();
    events.insert(VERIFICATION.into(), json!({"state": "s"}));
    verification["events"] = events.into();
    let token = provider
        .signer
        .token("application/secevent+jwt", &verification);
    let reply = call(&mut client, &mut db, &["oidc.notice", &token]).unwrap();
    assert_eq!(reply[0], "verification");
}

#[test]
fn bad_notices_are_refused() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let session = sign_in(&provider, &mut client, &mut db);
    let other = Signer::new("one");
    let send = |client: &mut Oidc, db: &mut Db, token: &str| {
        call(client, db, &["oidc.notice", token]).unwrap_err()
    };
    for (name, value, code) in [
        ("iss", json!("https://other.test"), "invalid_issuer"),
        ("aud", json!("other"), "invalid_audience"),
        ("aud", json!(["site", "other"]), "invalid_audience"),
        ("iat", json!(0), "invalid_request"),
        ("iat", json!(now().unwrap() + 3600), "invalid_request"),
        ("exp", json!(now().unwrap() + 60), "invalid_request"),
        ("nonce", json!("x"), "invalid_request"),
        ("jti", Value::Null, "invalid_request"),
        ("events", json!({}), "invalid_request"),
        ("events", json!({"a": {}, "b": {}}), "invalid_request"),
        ("events", json!({"a": {}}), "invalid_request"),
        (
            "sub_id",
            json!({"format": "iss_sub", "iss": "x", "sub": "player-1"}),
            "invalid_request",
        ),
        (
            "sub_id",
            json!({"format": "email", "sub": "player-1"}),
            "invalid_request",
        ),
    ] {
        let mut claims = provider.notice_claims("bad");
        claims[name] = value;
        let token = provider.signer.token("secevent+jwt", &claims);
        assert_eq!(send(&mut client, &mut db, &token), code, "{name}");
    }
    let claims = provider.notice_claims("bad");
    let forged = other.token("secevent+jwt", &claims);
    assert_eq!(send(&mut client, &mut db, &forged), "authentication_failed");
    let typed = provider.signer.token("JWT", &claims);
    assert_eq!(send(&mut client, &mut db, &typed), "invalid_request");
    assert_eq!(send(&mut client, &mut db, "junk"), "invalid_request");
    assert!(call(&mut client, &mut db, &["oidc.session", &session]).is_ok());
}

#[test]
fn questions_are_short_lived_and_single_use() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    for (typ, kind, id) in [
        ("data-export-query+jwt", "data_export", "q1"),
        ("subscriptions-query+jwt", "subscriptions", "q2"),
    ] {
        let token = provider.signer.token(typ, &provider.question_claims(id));
        let reply = call(&mut client, &mut db, &["oidc.question", &token]).unwrap();
        assert_eq!(reply, [kind, "player-1"]);
        let replay = call(&mut client, &mut db, &["oidc.question", &token]);
        assert_eq!(replay, Err("invalid_request"));
    }
    for (name, value) in [
        ("exp", json!(0)),
        ("iat", json!(now().unwrap() - 600)),
        ("events", json!({})),
        ("jti", json!("")),
    ] {
        let mut claims = provider.question_claims("q3");
        claims[name] = value;
        let token = provider.signer.token("data-export-query+jwt", &claims);
        assert!(
            call(&mut client, &mut db, &["oidc.question", &token]).is_err(),
            "{name}"
        );
    }
}

#[test]
fn unreachable_provider_is_reported_as_unavailable() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    provider.state.lock().unwrap().discovery = json!([]);
    let token = provider
        .signer
        .token("secevent+jwt", &provider.notice_claims("n"));
    let reply = call(&mut client, &mut db, &["oidc.notice", &token]);
    assert_eq!(reply, Err("unavailable"));
}

#[test]
fn a_deletion_during_the_exchange_leaves_no_session() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let started = start(&mut client, &mut db, "/");
    let claims = provider.id_claims(&started.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let notice = provider
        .signer
        .token("secevent+jwt", &provider.notice_claims("n"));
    call(&mut client, &mut db, &["oidc.notice", &notice]).unwrap();
    assert_eq!(finish(&mut client, &mut db, &started)[0], "failed");
}

#[test]
fn sessions_belong_to_one_client_and_revoke_ends_them() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let session = sign_in(&provider, &mut client, &mut db);
    let (mut other, _) = provider.client();
    other.settings.client_id = "other".to_owned();
    let read = ["oidc.session", session.as_str()];
    assert_eq!(call(&mut other, &mut db, &read), Err("credentials"));
    let revoke = ["oidc.revoke", "player-1"];
    assert_eq!(call(&mut other, &mut db, &revoke).unwrap(), ["0"]);
    assert_eq!(call(&mut client, &mut db, &revoke).unwrap(), ["1"]);
    assert_eq!(call(&mut client, &mut db, &read), Err("credentials"));
}

#[test]
fn a_full_login_table_drops_the_oldest() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let first = start(&mut client, &mut db, "/");
    db.execute(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<?1)
         INSERT INTO oidc_logins (digest, state, nonce, verifier, return_to, expires_at)
         SELECT 'filler'||i,'','','','/',?2 FROM n",
        params![MAX_LOGINS - 1, now().unwrap() + LOGIN_SECONDS + 1],
    )
    .unwrap();
    let newest = start(&mut client, &mut db, "/");
    let count: i64 = db
        .query_row("SELECT count(*) FROM oidc_logins", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, MAX_LOGINS);
    assert_eq!(finish(&mut client, &mut db, &first), ["expired"]);
    let claims = provider.id_claims(&newest.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut client, &mut db, &newest)[0], "signed_in");
}

#[test]
fn failed_provider_requests_are_not_repeated_at_once() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    provider.state.lock().unwrap().keys = json!([]);
    let token = provider
        .signer
        .token("secevent+jwt", &provider.notice_claims("n"));
    for _ in 0..3 {
        let reply = call(&mut client, &mut db, &["oidc.notice", &token]);
        assert_eq!(reply, Err("unavailable"));
    }
    assert_eq!(provider.requests("/keys").len(), 1);

    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    provider.state.lock().unwrap().discovery = json!([]);
    for _ in 0..3 {
        assert_eq!(
            call(&mut client, &mut db, &["oidc.begin", "/"]),
            Err("unavailable")
        );
    }
    assert_eq!(
        provider.requests("/.well-known/openid-configuration").len(),
        1
    );
}

#[test]
fn keys_and_issuers_outside_the_rules_are_refused() {
    let signer = Signer::new("one");
    assert!(key(&signer.jwk()).is_some());
    for (name, value) in [
        ("use", "enc"),
        ("crv", "P-384"),
        ("kty", "RSA"),
        ("x", "AA"),
    ] {
        let mut jwk = signer.jwk();
        jwk[name] = json!(value);
        assert!(key(&jwk).is_none(), "{name}");
    }
    let db = crate::identity::testing::blank();
    for issuer in ["http://account.example.org", "https://account.example.org/"] {
        let settings: Settings = serde_json::from_value(json!({
            "issuer": issuer, "clientId": "site", "clientSecret": "fixture",
            "redirectUri": "https://site.test/auth/callback",
        }))
        .unwrap();
        assert!(Oidc::open(settings, &db).is_err(), "{issuer}");
    }
}

// The runtime only runs during a call, so it cannot see the server close a
// connection in between. A pooled one would fail the token exchange.
#[test]
fn a_connection_closed_between_calls_does_not_fail_the_sign_in() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let started = start(&mut client, &mut db, "/");
    std::thread::sleep(Duration::from_millis(300));
    let claims = provider.id_claims(&started.nonce);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut client, &mut db, &started)[0], "signed_in");
}

fn pending_seconds(db: &Db) -> i64 {
    db.query_row(
        "SELECT expires_at - started FROM oidc_logins ORDER BY rowid DESC LIMIT 1",
        [],
        |r| r.get(0),
    )
    .unwrap()
}

#[test]
fn the_time_to_finish_a_sign_in_is_a_setting() {
    let provider = Provider::start();
    let (mut usual, mut db) = provider.client();
    assert_eq!(
        call(&mut usual, &mut db, &["oidc.begin", "/"]).unwrap()[1],
        "600"
    );
    assert_eq!(pending_seconds(&db), 600);
    let mut longer = provider.waiting(3600, &db).unwrap();
    assert_eq!(
        call(&mut longer, &mut db, &["oidc.begin", "/"]).unwrap()[1],
        "3600"
    );
    assert_eq!(pending_seconds(&db), 3600);
    for seconds in [59, 3601, 0, -1] {
        assert_eq!(provider.waiting(seconds, &db).err(), Some("configuration"));
    }
}

#[test]
fn a_changed_setting_does_not_move_when_a_sign_in_began() {
    let provider = Provider::start();
    let (mut usual, mut db) = provider.client();
    // Begun with the usual time and finished after the operator allowed an hour.
    let started = start_step(&mut usual, &mut db, "login", "");
    let mut longer = provider.waiting(3600, &db).unwrap();
    let mut claims = provider.id_claims(&started.nonce);
    claims["auth_time"] = json!(now().unwrap() - 600);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut longer, &mut db, &started)[0], "failed");
    // A sign-in that an earlier version began has no start time kept.
    let started = start_step(&mut usual, &mut db, "login", "");
    db.execute("UPDATE oidc_logins SET started=NULL", [])
        .unwrap();
    let mut claims = provider.id_claims(&started.nonce);
    claims["auth_time"] = json!(now().unwrap());
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut usual, &mut db, &started)[0], "signed_in");
}

#[test]
fn a_deletion_is_remembered_for_the_longest_sign_in() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let notice = provider
        .signer
        .token("secevent+jwt", &provider.notice_claims("n1"));
    call(&mut client, &mut db, &["oidc.notice", &notice]).unwrap();
    let kept: i64 = db
        .query_row("SELECT expires_at FROM oidc_purged", [], |r| r.get(0))
        .unwrap();
    assert!(kept >= now().unwrap() + MAX_LOGIN_SECONDS);
}

// Step-up sign-in: `prompt` and `maxAge` on begin, `auth_time` on finish.

fn start_step(client: &mut Oidc, db: &mut Db, prompt: &str, max_age: &str) -> Started {
    let reply = call(client, db, &["oidc.begin", "/", prompt, max_age]).unwrap();
    let url = Url::parse(&reply[2]).unwrap();
    let query = |name: &str| {
        url.query_pairs()
            .find(|p| p.0 == name)
            .map(|p| p.1.into_owned())
    };
    assert_eq!(
        query("prompt").as_deref(),
        (!prompt.is_empty()).then_some(prompt)
    );
    assert_eq!(
        query("max_age").as_deref(),
        (!max_age.is_empty()).then_some(max_age)
    );
    Started {
        secret: reply[0].clone(),
        state: query("state").unwrap(),
        nonce: query("nonce").unwrap(),
        challenge: query("code_challenge").unwrap(),
    }
}

fn sessions(db: &Db) -> i64 {
    db.query_row("SELECT count(*) FROM oidc_sessions", [], |r| r.get(0))
        .unwrap()
}

// Signs in with the claims changed by `edit` and returns the callback reply.
fn step_up(prompt: &str, max_age: &str, edit: impl Fn(&mut Value, i64)) -> (Vec<String>, i64) {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let started = start_step(&mut client, &mut db, prompt, max_age);
    let mut claims = provider.id_claims(&started.nonce);
    edit(&mut claims, now().unwrap());
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(&mut client, &mut db, &started);
    (reply, sessions(&db))
}

fn authenticated_at(at: i64) -> impl Fn(&mut Value, i64) {
    move |claims, now| claims["auth_time"] = json!(now + at)
}

#[test]
fn step_up_options_are_exact() {
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    for (prompt, max_age) in [
        ("none", ""),
        ("LOGIN", ""),
        ("login consent", ""),
        ("", "-1"),
        ("", "abc"),
        ("", "1.5"),
        ("", " 5"),
        ("", "+5"),
        ("", "2592001"),
        ("", "99999999999"),
    ] {
        let fields = ["oidc.begin", "/", prompt, max_age];
        assert_eq!(call(&mut client, &mut db, &fields), Err("input"));
    }
    let pending: i64 = db
        .query_row("SELECT count(*) FROM oidc_logins", [], |r| r.get(0))
        .unwrap();
    assert_eq!(pending, 0);
    // The two options are only sent when asked for.
    start_step(&mut client, &mut db, "", "");
    start_step(&mut client, &mut db, "login", "");
    start_step(&mut client, &mut db, "", "0");
    start_step(&mut client, &mut db, "login", "300");
    start_step(&mut client, &mut db, "", "2592000");
    // The first form of begin still works, with no step-up.
    start(&mut client, &mut db, "/");
}

#[test]
fn a_fresh_auth_time_is_returned() {
    let (reply, count) = step_up("login", "300", |claims, now| {
        claims["auth_time"] = json!(now - 5)
    });
    assert_eq!(reply[0], "signed_in");
    assert_eq!(reply.len(), 8);
    assert!(reply[7].parse::<i64>().unwrap() > 0);
    assert_eq!(count, 1);
    // Without a step-up the claim is passed on when it is sound.
    let (reply, _) = step_up("", "", |claims, now| {
        claims["auth_time"] = json!(now - 5000)
    });
    assert_eq!(
        (reply[0].as_str(), reply[7].is_empty()),
        ("signed_in", false)
    );
}

/// Changes the claims of a token, given the time now.
type Claims = Box<dyn Fn(&mut Value, i64)>;

#[test]
fn a_missing_or_malformed_auth_time_fails_a_step_up() {
    for (prompt, max_age) in [("", "300"), ("login", ""), ("login", "300")] {
        let cases: Vec<(&str, Claims)> = vec![
            ("missing", Box::new(|_, _| {})),
            ("null", Box::new(|c, _| c["auth_time"] = Value::Null)),
            (
                "string",
                Box::new(|c, now| c["auth_time"] = json!(now.to_string())),
            ),
            ("bool", Box::new(|c, _| c["auth_time"] = json!(true))),
            ("array", Box::new(|c, now| c["auth_time"] = json!([now]))),
            (
                "object",
                Box::new(|c, now| c["auth_time"] = json!({"t": now})),
            ),
            ("negative", Box::new(|c, _| c["auth_time"] = json!(-1))),
            ("huge", Box::new(|c, _| c["auth_time"] = json!(1e15))),
        ];
        for (label, edit) in cases {
            let (reply, count) = step_up(prompt, max_age, edit);
            assert_eq!(
                reply,
                ["failed", "/", "token"],
                "{label} {prompt} {max_age}"
            );
            assert_eq!(count, 0, "{label}");
        }
    }
}

#[test]
fn an_auth_time_in_the_future_fails_a_step_up() {
    for ahead in [SKEW + 10, 3600, 86_400] {
        let (reply, count) = step_up("", "300", authenticated_at(ahead));
        assert_eq!((reply[0].as_str(), count), ("failed", 0), "{ahead}");
    }
    // Later than the token itself, beyond the skew.
    let (reply, _) = step_up("", "300", |c, now| {
        c["iat"] = json!(now - 200);
        c["auth_time"] = json!(now - 100);
    });
    assert_eq!(reply[0], "failed");
    // Within the skew is fine.
    let (reply, _) = step_up("", "300", authenticated_at(SKEW - 10));
    assert_eq!(reply[0], "signed_in");
}

#[test]
fn an_old_auth_time_fails_a_step_up() {
    let (reply, count) = step_up("", "300", authenticated_at(-(300 + SKEW + 10)));
    assert_eq!((reply[0].as_str(), count), ("failed", 0));
    let (reply, _) = step_up("", "300", authenticated_at(-3600));
    assert_eq!(reply[0], "failed");
    // Exactly at the limit, and within the skew past it.
    for age in [0, 300, 300 + SKEW - 10] {
        let (reply, _) = step_up("", "300", authenticated_at(-age));
        assert_eq!(reply[0], "signed_in", "{age}");
    }
    // A zero age asks for authentication just now.
    let (reply, _) = step_up("", "0", authenticated_at(0));
    assert_eq!(reply[0], "signed_in");
    let (reply, _) = step_up("", "0", authenticated_at(-(SKEW + 10)));
    assert_eq!(reply[0], "failed");
}

#[test]
fn a_forced_prompt_needs_authentication_since_it_began() {
    let (reply, _) = step_up("login", "", authenticated_at(0));
    assert_eq!(reply[0], "signed_in");
    // The session the person already had is not a new login.
    let (reply, count) = step_up("login", "", authenticated_at(-(SKEW + 10)));
    assert_eq!((reply[0].as_str(), count), ("failed", 0));
    let (reply, _) = step_up("login", "86400", authenticated_at(-3600));
    assert_eq!(reply[0], "failed");
}

#[test]
fn a_bad_auth_time_is_dropped_when_no_step_up_was_asked_for() {
    let cases: Vec<Claims> = vec![
        Box::new(|c, now| c["auth_time"] = json!(now.to_string())),
        Box::new(|c, _| c["auth_time"] = json!(-5)),
        Box::new(|c, now| c["auth_time"] = json!(now + 3600)),
    ];
    for edit in cases {
        let (reply, count) = step_up("", "", edit);
        assert_eq!(
            (reply[0].as_str(), reply[7].as_str(), count),
            ("signed_in", "", 1)
        );
    }
    let (reply, _) = step_up("", "", |_, _| {});
    assert_eq!(reply[7], "");
}

#[test]
fn an_old_or_replayed_token_fails_even_with_a_fresh_auth_time() {
    // An ID token issued long ago, whatever it says about `auth_time`.
    let (reply, count) = step_up("login", "300", |c, now| {
        c["iat"] = json!(now - 4000);
        c["exp"] = json!(now - 3000);
        c["auth_time"] = json!(now);
    });
    assert_eq!((reply[0].as_str(), count), ("failed", 0));
    // A token for another sign-in carries another nonce.
    let (reply, _) = step_up("login", "300", |c, now| {
        c["nonce"] = json!("0".repeat(64));
        c["auth_time"] = json!(now);
    });
    assert_eq!(reply[0], "failed");
    // The callback cannot be used twice, so the step-up cannot be replayed.
    let provider = Provider::start();
    let (mut client, mut db) = provider.client();
    let started = start_step(&mut client, &mut db, "login", "300");
    let mut claims = provider.id_claims(&started.nonce);
    claims["auth_time"] = json!(now().unwrap());
    provider.answer(200, &provider.signer.token("JWT", &claims));
    assert_eq!(finish(&mut client, &mut db, &started)[0], "signed_in");
    assert_eq!(finish(&mut client, &mut db, &started), ["expired"]);
    assert_eq!(sessions(&db), 1);
}

#[test]
fn a_step_up_keeps_the_subject_and_the_other_checks() {
    // `sub` is still the account subject, and a bad token fails as before.
    let (reply, _) = step_up("login", "300", authenticated_at(0));
    assert_eq!(reply[4], "player-1");
    let (reply, count) = step_up("login", "300", |c, now| {
        c["auth_time"] = json!(now);
        c["aud"] = json!("other");
    });
    assert_eq!((reply[0].as_str(), count), ("failed", 0));
    let (reply, _) = step_up("login", "300", |c, now| {
        c["auth_time"] = json!(now);
        c["sub"] = json!("");
    });
    assert_eq!(reply[0], "failed");
}

#[test]
fn pending_sign_ins_from_an_older_store_gain_the_step_up_columns() {
    // Only a file has upgrades.
    if crate::identity::testing::server().is_some() {
        return;
    }
    let provider = Provider::start();
    let db = crate::identity::testing::blank();
    db.batch(
        "CREATE TABLE oidc_logins (
            digest TEXT PRIMARY KEY, state TEXT NOT NULL, nonce TEXT NOT NULL,
            verifier TEXT NOT NULL, return_to TEXT NOT NULL, expires_at INTEGER NOT NULL
        ) STRICT;
        INSERT INTO oidc_logins VALUES ('d','s','n','v','/',9999999999);",
    )
    .unwrap();
    let settings: Settings = serde_json::from_value(json!({
        "issuer": provider.issuer, "clientId": "site", "clientSecret": "x",
        "redirectUri": "https://site.test/auth/callback",
    }))
    .unwrap();
    Oidc::open(settings.clone(), &db).unwrap();
    // Opening again changes nothing.
    Oidc::open(settings, &db).unwrap();
    let (prompt, max_age): (String, Option<i64>) = db
        .query_row("SELECT prompt, max_age FROM oidc_logins", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .unwrap();
    assert_eq!((prompt.as_str(), max_age), ("", None));
}

#[test]
fn a_store_that_stopped_between_the_two_additions_is_repaired() {
    // Only a file has upgrades.
    if crate::identity::testing::server().is_some() {
        return;
    }
    let provider = Provider::start();
    let db = crate::identity::testing::blank();
    db.batch(
        "CREATE TABLE oidc_logins (
            digest TEXT PRIMARY KEY, state TEXT NOT NULL, nonce TEXT NOT NULL,
            verifier TEXT NOT NULL, return_to TEXT NOT NULL, expires_at INTEGER NOT NULL,
            prompt TEXT NOT NULL DEFAULT ''
        ) STRICT;",
    )
    .unwrap();
    let settings: Settings = serde_json::from_value(json!({
        "issuer": provider.issuer, "clientId": "site", "clientSecret": "x",
        "redirectUri": "https://site.test/auth/callback",
    }))
    .unwrap();
    Oidc::open(settings, &db).unwrap();
    let max_age = db.query_row("SELECT max_age FROM oidc_logins", [], |r| {
        r.get::<_, Option<i64>>(0)
    });
    assert!(matches!(max_age, Err(crate::identity::db::Error::NoRows)));
}

#[test]
fn a_sign_in_carries_the_named_claims_the_hints_and_why_it_failed() {
    let provider = Provider::start();
    let db_and_client = |claims: Value| {
        let db = crate::identity::testing::blank();
        let settings: Settings = serde_json::from_value(json!({
            "issuer": provider.issuer,
            "clientId": "site",
            "clientSecret": "fixture secret:+",
            "redirectUri": "https://site.test/auth/callback",
            "claims": claims,
        }))
        .unwrap();
        (Oidc::open(settings, &db), db)
    };
    // An address the provider calls unverified must not come by another door.
    for claims in [
        json!(["email"]),
        json!([""]),
        json!(["a b"]),
        json!(["x".repeat(65)]),
        json!(vec!["x"; 17]),
    ] {
        assert_eq!(
            db_and_client(claims.clone()).0.err(),
            Some("configuration"),
            "{claims}"
        );
    }
    let (client, mut db) =
        db_and_client(json!(["picture", "locale", "groups", "large", "missing"]));
    let mut client = client.unwrap();

    let reply = call(
        &mut client,
        &mut db,
        &["oidc.begin", "/", "", "", "ada@site.test", "da en-GB"],
    )
    .unwrap();
    let url = Url::parse(&reply[2]).unwrap();
    let asked = |name: &str| {
        url.query_pairs()
            .find(|p| p.0 == name)
            .map(|p| p.1.into_owned())
    };
    assert_eq!(asked("login_hint").as_deref(), Some("ada@site.test"));
    assert_eq!(asked("ui_locales").as_deref(), Some("da en-GB"));
    for (hint, locales) in [
        ("a\nb", ""),
        (&*"x".repeat(255), ""),
        ("", "en&x=1"),
        ("", &*"a".repeat(65)),
    ] {
        let fields = ["oidc.begin", "/", "", "", hint, locales];
        assert_eq!(
            call(&mut client, &mut db, &fields),
            Err("input"),
            "{hint} {locales}"
        );
    }

    let started = start(&mut client, &mut db, "/");
    let mut claims = provider.id_claims(&started.nonce);
    claims["picture"] = json!("https://id.site.test/ada.png");
    claims["locale"] = json!("da");
    claims["groups"] = json!(["editors"]);
    claims["large"] = json!("x".repeat(5000));
    claims["secret"] = json!("not named");
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(&mut client, &mut db, &started);
    assert_eq!((reply[0].as_str(), reply.len()), ("signed_in", 9));
    let kept: Value = serde_json::from_str(&reply[8]).unwrap();
    assert_eq!(
        kept,
        json!({"picture": "https://id.site.test/ada.png", "locale": "da", "groups": ["editors"]})
    );
    assert_eq!(
        call(&mut client, &mut db, &["oidc.claims", &reply[1]]).unwrap(),
        [reply[8].clone()]
    );
    assert_eq!(
        call(&mut client, &mut db, &["oidc.claims", &"0".repeat(64)]),
        Err("credentials")
    );

    // Why a sign-in failed, as a fixed code and never the provider's own words.
    for (error, status, reason) in [
        ("server_error", 200, "provider"),
        ("", 500, "exchange"),
        ("", 200, "token"),
    ] {
        let started = start(&mut client, &mut db, "/");
        provider.answer(
            status,
            &provider
                .signer
                .token("JWT", &provider.id_claims("another nonce")),
        );
        let code = if error.is_empty() { "code-1" } else { "" };
        let fields = ["oidc.finish", &started.secret, &started.state, code, error];
        assert_eq!(
            call(&mut client, &mut db, &fields).unwrap(),
            ["failed", "/", reason]
        );
    }
}

#[test]
fn a_claim_that_the_application_cannot_read_is_left_out() {
    let provider = Provider::start();
    let mut db = crate::identity::testing::blank();
    let settings: Settings = serde_json::from_value(json!({
        "issuer": provider.issuer,
        "clientId": "site",
        "clientSecret": "fixture secret:+",
        "redirectUri": "https://site.test/auth/callback",
        "claims": ["huge", "deep", "within", "picture", "level"],
    }))
    .unwrap();
    let mut client = Oidc::open(settings, &db).unwrap();
    let started = start(&mut client, &mut db, "/");
    let mut claims = provider.id_claims(&started.nonce);
    // Past the numbers and the depth that `parseJson` takes.
    claims["huge"] = json!({"id": u64::MAX});
    claims["deep"] = (0..60).fold(json!(1), |inner, _| json!([inner]));
    claims["within"] = (0..8).fold(json!(1), |inner, _| json!([inner]));
    claims["picture"] = json!("ada.png");
    claims["level"] = json!([i64::MIN, i64::MAX, 1.5, null, true]);
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(&mut client, &mut db, &started);
    assert_eq!(reply[0], "signed_in");
    let kept: Value = serde_json::from_str(&reply[8]).unwrap();
    let names: Vec<&String> = kept.as_object().unwrap().keys().collect();
    assert_eq!(names, ["level", "picture", "within"]);
}

#[test]
fn the_kept_claims_stay_within_the_documented_bytes_as_they_are_written() {
    let provider = Provider::start();
    let mut db = crate::identity::testing::blank();
    let names: Vec<String> = (10..26).map(|number| format!("claim{number}")).collect();
    let settings: Settings = serde_json::from_value(json!({
        "issuer": provider.issuer,
        "clientId": "site",
        "clientSecret": "fixture secret:+",
        "redirectUri": "https://site.test/auth/callback",
        "claims": names,
    }))
    .unwrap();
    let mut client = Oidc::open(settings, &db).unwrap();
    let started = start(&mut client, &mut db, "/");
    let mut claims = provider.id_claims(&started.nonce);
    for name in &names {
        // Names and values alone add up to the limit, so only the marks
        // around them are left to pass it.
        claims[name] = json!("x".repeat(247));
    }
    provider.answer(200, &provider.signer.token("JWT", &claims));
    let reply = finish(&mut client, &mut db, &started);
    assert_eq!(reply[0], "signed_in");
    assert!(reply[8].len() <= 4096, "{}", reply[8].len());
    let kept: Value = serde_json::from_str(&reply[8]).unwrap();
    assert!(!kept.as_object().unwrap().is_empty());
}

#[path = "outside_service.rs"]
mod outside;
