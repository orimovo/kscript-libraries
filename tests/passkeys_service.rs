//! Passkeys on the provider's own frames, with a device made of a few lines.
//! Each check of the W3C text has a wrong answer here that only it refuses. Run
//! cargo test --locked --manifest-path services/Cargo.toml passkeys
use super::{
    Identity, Use,
    cbor::{self, Value as Cbor},
    check::{Assertion, Known, Place, Registration, url},
    handle,
};
use crate::identity::{MailSettings, PasskeySettings, digest, token};
use base64::Engine;
use hmac::Mac;
use ring::{
    rand::SystemRandom,
    signature::{ECDSA_P256_SHA256_ASN1_SIGNING, EcdsaKeyPair, KeyPair},
};
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use std::{fs, path::PathBuf};

const SITE: &str = "https://shop.example";
const JO: &str = "jo@example.test";
const PLACE: fn() -> Place = || Place {
    site: SITE.into(),
    domain: "shop.example".into(),
};

fn phrase() -> String {
    ["fixture", "passphrase", "of", "passkeys"].join(" ")
}

// A writer for the few shapes that an authenticator sends.
fn head(kind: u8, number: usize) -> Vec<u8> {
    match number {
        0..=23 => vec![kind << 5 | number as u8],
        24..=255 => vec![kind << 5 | 24, number as u8],
        _ => vec![kind << 5 | 25, (number >> 8) as u8, number as u8],
    }
}

fn data(bytes: &[u8]) -> Vec<u8> {
    [head(2, bytes.len()), bytes.to_vec()].concat()
}

fn text(text: &str) -> Vec<u8> {
    [head(3, text.len()), text.as_bytes().to_vec()].concat()
}

fn int(number: i64) -> Vec<u8> {
    if number < 0 {
        head(1, (-1 - number) as usize)
    } else {
        head(0, number as usize)
    }
}

fn map(entries: &[(Vec<u8>, Vec<u8>)]) -> Vec<u8> {
    let mut out = head(5, entries.len());
    for (key, value) in entries {
        out.extend([key.as_slice(), value].concat());
    }
    out
}

/// What a device or a browser says. A test changes one part of it.
#[derive(Clone)]
struct Said {
    client: Map<String, Value>,
    before: Vec<u8>,
    domain: String,
    flags: u8,
    counter: u32,
    /// Another number in the answer than in the signed part.
    other: Option<Vec<u8>>,
    key: Option<Vec<u8>>,
    extensions: Vec<u8>,
    after: Vec<u8>,
    format: &'static str,
    statement: Option<Vec<u8>>,
    object: fn(Vec<u8>) -> Vec<u8>,
    handle: Option<Vec<u8>>,
    /// Signs something else.
    forged: bool,
}

struct Device {
    pair: EcdsaKeyPair,
    id: Vec<u8>,
    handle: Vec<u8>,
    counter: u32,
}

const UP_UV: u8 = 5;

impl Device {
    fn new() -> Self {
        let random = SystemRandom::new();
        let kind = &ECDSA_P256_SHA256_ASN1_SIGNING;
        let file = EcdsaKeyPair::generate_pkcs8(kind, &random).unwrap();
        Self {
            pair: EcdsaKeyPair::from_pkcs8(kind, file.as_ref(), &random).unwrap(),
            id: token().unwrap().into_bytes(),
            handle: vec![],
            counter: 0,
        }
    }

    fn cose(&self) -> Vec<u8> {
        let point = self.pair.public_key().as_ref();
        ec2(&point[1..33], &point[33..])
    }

    fn sign(&self, message: &[u8]) -> Vec<u8> {
        let proof = self.pair.sign(&SystemRandom::new(), message).unwrap();
        proof.as_ref().to_vec()
    }

    fn said(&self, kind: &str, challenge: &str) -> Said {
        let client =
            json!({"type": kind, "challenge": challenge, "origin": SITE, "crossOrigin": false});
        Said {
            client: client.as_object().unwrap().clone(),
            before: vec![],
            domain: "shop.example".into(),
            flags: UP_UV,
            counter: self.counter,
            other: None,
            key: None,
            extensions: vec![],
            after: vec![],
            format: "none",
            statement: None,
            object: |object| object,
            handle: Some(self.handle.clone()),
            forged: false,
        }
    }

    fn client(said: &Said) -> (Vec<u8>, Vec<u8>) {
        let written = Value::Object(said.client.clone()).to_string();
        let bytes = [said.before.as_slice(), written.as_bytes()].concat();
        let hash = Sha256::digest(&bytes).to_vec();
        (bytes, hash)
    }

    fn authenticator(said: &Said, attested: &[u8]) -> Vec<u8> {
        [
            Sha256::digest(&said.domain).as_slice(),
            &[said.flags],
            &said.counter.to_be_bytes(),
            attested,
            &said.extensions,
            &said.after,
        ]
        .concat()
    }

    /// The answer of `navigator.credentials.create`, as passkey.js sends it.
    fn register(&self, said: &Said) -> String {
        let (client, hash) = Self::client(said);
        let attested = [
            &[7; 16],
            &(self.id.len() as u16).to_be_bytes()[..],
            &self.id,
            &said.key.clone().unwrap_or_else(|| self.cose()),
        ]
        .concat();
        let flags = said.flags;
        let said = Said {
            flags: flags | 0x40,
            ..said.clone()
        };
        let signed = Self::authenticator(&said, &attested);
        let message = [signed.as_slice(), &hash].concat();
        let statement = said.statement.clone().unwrap_or_else(|| match said.format {
            "packed" => map(&[
                (text("alg"), int(-7)),
                (text("sig"), data(&self.sign(&message))),
            ]),
            _ => map(&[]),
        });
        let object = (said.object)(map(&[
            (text("fmt"), text(said.format)),
            (text("attStmt"), statement),
            (text("authData"), data(&signed)),
        ]));
        json!({
            "id": url().encode(said.other.as_ref().unwrap_or(&self.id)),
            "clientDataJSON": url().encode(client), "attestationObject": url().encode(object)
        })
        .to_string()
    }

    /// The answer of `navigator.credentials.get`.
    fn use_it(&self, said: &Said) -> String {
        let (client, hash) = Self::client(said);
        let signed = Self::authenticator(said, &[]);
        let mut message = [signed.as_slice(), &hash].concat();
        if said.forged {
            message.push(0);
        }
        json!({
            "id": url().encode(said.other.as_ref().unwrap_or(&self.id)),
            "clientDataJSON": url().encode(client), "authenticatorData": url().encode(signed),
            "signature": url().encode(self.sign(&message)),
            "userHandle": said.handle.as_ref().map(|handle| url().encode(handle))
        })
        .to_string()
    }
}

fn ec2(x: &[u8], y: &[u8]) -> Vec<u8> {
    map(&[
        (int(1), int(2)),
        (int(3), int(-7)),
        (int(-1), int(1)),
        (int(-2), data(x)),
        (int(-3), data(y)),
    ])
}

fn rsa(modulus: &[u8], exponent: &[u8]) -> Vec<u8> {
    map(&[
        (int(1), int(3)),
        (int(3), int(-257)),
        (int(-1), data(modulus)),
        (int(-2), data(exponent)),
    ])
}

struct Store {
    root: PathBuf,
}

impl Store {
    fn new() -> Self {
        let root = std::env::temp_dir()
            .canonicalize()
            .unwrap()
            .join(token().unwrap());
        for path in [root.clone(), root.join("outbox")] {
            let builder = &mut fs::DirBuilder::new();
            #[cfg(unix)]
            {
                use std::os::unix::fs::DirBuilderExt;
                builder.mode(0o700);
            }
            builder.create(path).unwrap();
        }
        Self { root }
    }

    fn open(&self, passkeys: Value, mail: Option<Value>) -> Result<Identity, &'static str> {
        // No mailer: the messages stay in the outbox.
        let mail = mail.map(|mail| (serde_json::from_value::<MailSettings>(mail).unwrap(), None));
        let passkeys = serde_json::from_value::<PasskeySettings>(passkeys).map_err(|_| "json")?;
        Identity::open(
            self.root.join("identity.sqlite").to_str().unwrap(),
            serde_json::from_value(json!({"maxAttempts": 100, "windowSeconds": 60})).unwrap(),
        )?
        .with_recovery_outbox(self.root.join("outbox").to_str())?
        .with_accounts(None, mail, None)?
        .with_passkeys(Some(passkeys))
    }

    fn shop(&self) -> Identity {
        self.open(json!({"name": "Shop"}), Some(mail(SITE)))
            .unwrap()
    }

    fn sql(&self, sql: &str) {
        let db = crate::identity::testing::raw(self.root.join("identity.sqlite"));
        db.batch(sql).unwrap();
    }

    fn count(&self, what: &str) -> i64 {
        let path = self.root.join("identity.sqlite");
        if let Some(found) = crate::identity::testing::count(&path, what) {
            return found;
        }
        crate::identity::testing::raw(path)
            .query_row(&format!("SELECT count(*) FROM {what}"), [], |r| r.get(0))
            .unwrap()
    }

    /// Reads the messages of one kind and takes them out.
    fn mails(&self, kind: &str) -> Vec<Value> {
        let mut found = vec![];
        for entry in fs::read_dir(self.root.join("outbox")).unwrap() {
            let path = entry.unwrap().path();
            let message: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
            if message["kind"] == kind {
                fs::remove_file(path).unwrap();
                found.push(message);
            }
        }
        found
    }
}

impl Drop for Store {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn mail(site: &str) -> Value {
    json!({"site": site, "from": "accounts@example.test"})
}

fn call(auth: &mut Identity, fields: &[&str]) -> Result<Vec<String>, &'static str> {
    auth.call(&fields.iter().map(|&f| f.to_owned()).collect::<Vec<_>>())
}

/// A page of one browser: the secret in its cookie and the proof in its forms.
#[derive(Clone)]
struct Page {
    secret: String,
    csrf: String,
}

impl Page {
    fn guest(auth: &mut Identity) -> Self {
        let begun = call(auth, &["auth.beginBrowser", "3600"]).unwrap();
        Self::with(auth, &begun[0])
    }

    fn with(auth: &mut Identity, secret: &str) -> Self {
        let csrf = call(auth, &["auth.browser", secret]).unwrap().remove(0);
        Self {
            secret: secret.into(),
            csrf,
        }
    }

    fn post(
        &self,
        auth: &mut Identity,
        op: &str,
        args: &[&str],
    ) -> Result<Vec<String>, &'static str> {
        call(auth, &[&[op, &self.secret, &self.csrf], args].concat())
    }

    fn passkey(
        &self,
        auth: &mut Identity,
        op: &str,
        args: &[&str],
    ) -> Result<Vec<String>, &'static str> {
        self.post(auth, &format!("auth.passkey.{op}"), args)
    }

    fn options(&self, auth: &mut Identity, args: &[&str]) -> Result<Value, &'static str> {
        let fields = [&["auth.passkey.options", &self.secret], args].concat();
        call(auth, &fields).map(|reply| serde_json::from_str(&reply[0]).unwrap())
    }

    fn challenge(&self, auth: &mut Identity, args: &[&str]) -> String {
        let options = self.options(auth, args).unwrap();
        let (_, each) = options.as_object().unwrap().iter().next().unwrap();
        each["challenge"].as_str().unwrap().into()
    }

    /// Makes a passkey for what the page asks.
    fn make(&self, auth: &mut Identity, device: &mut Device, args: &[&str]) -> String {
        let options = self.options(auth, args).unwrap();
        let options = &options["create"];
        device.handle = url()
            .decode(options["user"]["id"].as_str().unwrap())
            .unwrap();
        device.register(&device.said("webauthn.create", options["challenge"].as_str().unwrap()))
    }

    fn show(&self, auth: &mut Identity, device: &Device, what: &str) -> String {
        let challenge = self.challenge(auth, &[what]);
        device.use_it(&device.said("webauthn.get", &challenge))
    }
}

fn sign_up(auth: &mut Identity, device: &mut Device, address: &str) -> Page {
    let page = Page::guest(auth);
    let answer = page.make(auth, device, &["signUp"]);
    let made = page
        .passkey(
            auth,
            "register",
            &[address, &answer, "Jo", "{}", "3600", "", "v2"],
        )
        .unwrap();
    assert_eq!((made.len(), made[3].as_str()), (10, address));
    Page::with(auth, &made[0])
}

fn sign_in(auth: &mut Identity, device: &Device) -> Result<Page, &'static str> {
    let page = Page::guest(auth);
    let answer = page.show(auth, device, "signIn");
    let done = page.passkey(auth, "login", &[&answer, "3600"])?;
    Ok(Page::with(auth, &done[0]))
}

fn proof(auth: &mut Identity, page: &Page) -> String {
    call(auth, &["auth.passkey.proof", &page.secret])
        .unwrap()
        .remove(0)
}

const REFUSED: Result<Vec<String>, &str> = Err("credentials");

#[test]
fn a_person_signs_up_and_in_with_a_passkey_alone() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    let guest = Page::guest(auth);
    let options = guest.options(auth, &["signUp"]).unwrap();
    let create = &options["create"];
    assert_eq!(create["rp"], json!({"id": "shop.example", "name": "Shop"}));
    assert_eq!(create["attestation"], "none");
    assert_eq!(
        create["authenticatorSelection"]["userVerification"],
        "required"
    );
    assert_eq!(create["authenticatorSelection"]["residentKey"], "required");
    let algorithms: Vec<_> = create["pubKeyCredParams"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| p["alg"].as_i64())
        .collect();
    assert_eq!(algorithms, [Some(-7), Some(-257)]);

    // Whoever only looks leaves nothing behind.
    assert_eq!(store.count("spent_challenges") + store.count("browsers"), 0);
    let answer = guest.make(auth, &mut phone, &["signUp"]);
    let made = guest
        .passkey(
            auth,
            "register",
            &[JO, &answer, "Jo", "{}", "3600", "", "v2"],
        )
        .unwrap();
    let (cookie, subject) = (&made[0], &made[4]);
    assert_eq!(phone.handle, handle(subject));
    let page = Page::with(auth, cookie);
    let known = call(auth, &["auth.browser", &page.secret, "v2"]).unwrap();
    assert!(known.contains(&"Jo".into()));
    // The cookie of the guest is spent, and so is the challenge.
    assert_eq!(call(auth, &["auth.browser", &guest.secret]), REFUSED);

    // No password opens it, and no password can be set by hand.
    let other = Page::guest(auth);
    assert_eq!(
        other.post(auth, "auth.browserLogin", &[JO, "!", "3600"]),
        REFUSED
    );
    assert!(call(auth, &["auth.login", JO, &phrase(), "60"]).is_err());

    phone.counter = 0;
    let again = sign_in(auth, &phone).unwrap();
    assert_ne!(again.secret, page.secret);
    let listed = call(auth, &["auth.passkey.list", &again.secret]).unwrap();
    assert_eq!(
        (listed.len(), listed[1].as_str(), listed[4].as_str()),
        (5, "Passkey", "0")
    );
    assert!(!listed[3].is_empty());

    // The same device cannot open a second account, and an address has one.
    let mut tablet = Device::new();
    for (known, address) in [
        (true, "al@example.test"),
        (false, JO),
        (false, "JO@EXAMPLE.TEST"),
    ] {
        let device = if known { &mut phone } else { &mut tablet };
        let guest = Page::guest(auth);
        let answer = guest.make(auth, device, &["signUp"]);
        assert_eq!(
            guest.passkey(auth, "register", &[address, &answer, "", "{}", "60"]),
            REFUSED
        );
    }
    assert_eq!((store.count("users"), store.count("passkeys")), (1, 1));
}

/// The word for the one check that refuses an answer.
type Wrong = (&'static str, fn(&mut Said));

const CLIENT: [Wrong; 16] = [
    ("client-data", |s| s.before = b"\xff".to_vec()),
    ("client-data", |s| {
        s.before = b"\xef\xbb\xbf\xef\xbb\xbf".to_vec()
    }),
    ("client-data", |s| drop(s.client.remove("origin"))),
    ("client-data", |s| {
        drop(s.client.insert("type".into(), json!(1)))
    }),
    ("type", |s| {
        drop(s.client.insert("type".into(), json!("payment.get")))
    }),
    ("type", |s| {
        drop(s.client.insert("type".into(), json!("WEBAUTHN.GET")))
    }),
    ("origin", |s| {
        drop(
            s.client
                .insert("origin".into(), json!("https://evil.example")),
        )
    }),
    ("origin", |s| {
        drop(
            s.client
                .insert("origin".into(), json!("https://shop.example/")),
        )
    }),
    ("origin", |s| {
        drop(
            s.client
                .insert("origin".into(), json!("http://shop.example")),
        )
    }),
    ("origin", |s| {
        drop(
            s.client
                .insert("origin".into(), json!("https://shop.example:444")),
        )
    }),
    ("cross-origin", |s| {
        drop(s.client.insert("crossOrigin".into(), json!(true)))
    }),
    ("cross-origin", |s| {
        drop(s.client.insert("crossOrigin".into(), json!(null)))
    }),
    ("cross-origin", |s| {
        drop(s.client.insert("topOrigin".into(), json!(SITE)))
    }),
    ("cross-origin", |s| {
        drop(s.client.insert("topOrigin".into(), json!(null)))
    }),
    ("token-binding", |s| {
        drop(s.client.insert(
            "tokenBinding".into(),
            json!({"status": "present", "id": "x"}),
        ))
    }),
    ("token-binding", |s| {
        drop(s.client.insert("tokenBinding".into(), json!("supported")))
    }),
];

const DEVICE: [Wrong; 8] = [
    ("domain", |s| s.domain = "evil.example".into()),
    ("domain", |s| s.domain = "example".into()),
    ("present", |s| s.flags = 4),
    ("verified", |s| s.flags = 1),
    ("backup", |s| s.flags = UP_UV | 0x10),
    ("authenticator-data", |s| s.after = vec![0]),
    ("extensions", |s| {
        (s.flags, s.extensions) = (UP_UV | 0x80, vec![0x81, 0])
    }),
    ("extensions", |s| s.flags = UP_UV | 0x80),
];

const SOUND: [fn(&mut Said); 6] = [
    |_| {},
    // A mark in front, and fields that nobody knows yet.
    |s| s.before = b"\xef\xbb\xbf".to_vec(),
    |s| drop(s.client.insert("extra".into(), json!({"a": [1]}))),
    |s| drop(s.client.remove("crossOrigin")),
    |s| {
        drop(
            s.client
                .insert("tokenBinding".into(), json!({"status": "supported"})),
        )
    },
    // Extensions that nobody asked for are read for their length.
    |s| {
        s.flags = UP_UV | 0x80 | 0x08;
        s.extensions = map(&[
            (text("credProps"), map(&[(text("rk"), vec![0xf5])])),
            (text("uvm"), vec![0x81, 0x82, 2, 0xf9, 0, 0]),
        ]);
    },
];

#[test]
fn each_check_of_a_new_passkey_refuses_its_own_wrong_answer() {
    const OWN: [Wrong; 21] = [
        ("credential", |s| s.other = Some(b"another".to_vec())),
        ("credential", |s| s.other = Some(vec![])),
        ("credential", |s| s.other = Some(vec![1; 1024])),
        ("key", |s| s.key = Some(ec2(&[1; 32], &[1; 32]))),
        ("key", |s| s.key = Some(ec2(&[0; 32], &[0; 32]))),
        ("key", |s| s.key = Some(ec2(&[1; 31], &[1; 32]))),
        ("key", |s| s.key = Some(rsa(&[0xff; 255], &[1, 0, 1]))),
        ("key", |s| s.key = Some(rsa(&[0xff; 513], &[1, 0, 1]))),
        ("key", |s| {
            s.key = Some(rsa(&[[0].as_slice(), &[0xff; 256]].concat(), &[1, 0, 1]))
        }),
        ("key", |s| s.key = Some(rsa(&[0xfe; 256], &[1, 0, 1]))),
        ("key", |s| s.key = Some(rsa(&[0xff; 256], &[3]))),
        // EdDSA, which was not offered, and a key with more than it needs.
        ("key", |s| {
            s.key = Some(map(&[
                (int(1), int(1)),
                (int(3), int(-8)),
                (int(-1), int(6)),
                (int(-2), data(&[1; 32])),
            ]))
        }),
        ("key", |s| s.key = Some(int(1))),
        ("attestation", |s| s.object = |o| [o, vec![0]].concat()),
        ("attestation", |s| s.object = |o| o[..o.len() - 1].to_vec()),
        ("attestation", |s| {
            s.object = |_| map(&[(text("fmt"), text("none"))])
        }),
        ("statement", |s| {
            s.statement = Some(map(&[(text("x"), int(1))]))
        }),
        ("statement", |s| s.format = "android-key"),
        ("statement", |s| s.format = "fido-u2f"),
        ("statement", |s| {
            s.format = "packed";
            s.statement = Some(map(&[
                (text("alg"), int(-7)),
                (text("sig"), data(&[1; 70])),
            ]));
        }),
        // Certificates name a maker, and nobody here knows one.
        ("statement", |s| {
            s.format = "packed";
            s.statement = Some(map(&[
                (text("alg"), int(-7)),
                (text("sig"), data(&[1; 70])),
                (text("x5c"), vec![0x81, 0x41, 0]),
            ]));
        }),
    ];
    let device = Device::new();
    let read = |change: fn(&mut Said)| {
        let mut said = device.said("webauthn.create", "AAAA");
        change(&mut said);
        Registration::read(&device.register(&said)).and_then(|made| made.check(&PLACE()))
    };
    for (n, change) in SOUND.into_iter().enumerate() {
        assert_eq!(read(change).map(|new| new.key), Ok(device.cose()), "{n}");
    }
    assert!(read(|s| s.format = "packed").is_ok());
    let kept = read(|s| (s.flags, s.counter) = (UP_UV | 0x18, 9))
        .ok()
        .unwrap();
    assert!(kept.eligible && kept.backed_up && kept.counter == 9);
    let flags = CLIENT.into_iter().chain(DEVICE).chain(OWN);
    for (n, (word, change)) in flags.enumerate() {
        assert_eq!(read(change).err(), Some(word), "{n}");
    }
    // The answer of the other kind, and a passkey without the attested part.
    let used = device.use_it(&device.said("webauthn.create", "AAAA"));
    assert_eq!(Registration::read(&used).err(), Some("answer"));

    // Through the provider all of them are one refusal, and nobody has an account.
    let store = Store::new();
    let auth = &mut store.shop();
    for (_, change) in CLIENT.into_iter().chain(DEVICE).chain(OWN) {
        let page = Page::guest(auth);
        let mut said = device.said("webauthn.create", &page.challenge(auth, &["signUp"]));
        change(&mut said);
        let answer = device.register(&said);
        assert_eq!(
            page.passkey(auth, "register", &[JO, &answer, "", "{}", "60"]),
            REFUSED
        );
    }
    assert_eq!(store.count("users") + store.count("passkeys"), 0);
}

#[test]
fn each_check_of_a_sign_in_refuses_its_own_wrong_answer() {
    const OWN: [Wrong; 5] = [
        ("signature", |s| s.forged = true),
        ("counter", |s| s.counter = 7),
        ("counter", |s| s.counter = 6),
        ("counter", |s| s.counter = 0),
        ("backup", |s| s.flags = UP_UV | 0x08),
    ];
    let device = Device::new();
    let read = |counter: u32, eligible: bool, change: fn(&mut Said)| {
        let mut said = device.said("webauthn.get", "AAAA");
        said.counter = 8;
        change(&mut said);
        let known = Known {
            key: device.cose(),
            counter,
            eligible,
        };
        Assertion::read(&device.use_it(&said)).and_then(|used| used.check(&PLACE(), &known))
    };
    for change in SOUND.into_iter().take(5) {
        assert_eq!(read(7, false, change).ok().unwrap().counter, 8);
    }
    assert!(read(7, true, SOUND[5]).is_ok());
    // A synced passkey never counts. One that starts to count goes on.
    assert!(read(0, false, |s| s.counter = 0).is_ok() && read(0, false, |_| {}).is_ok());
    assert!(
        read(7, true, |s| s.flags = UP_UV | 0x18)
            .ok()
            .unwrap()
            .backed_up
    );
    assert_eq!(read(7, true, |_| {}).err(), Some("backup"));
    for (n, (word, change)) in CLIENT.into_iter().chain(DEVICE).chain(OWN).enumerate() {
        assert_eq!(read(7, false, change).err(), Some(word), "{n}");
    }
    // The key of somebody else, and an answer that brings a key along.
    let known = Known {
        key: Device::new().cose(),
        counter: 0,
        eligible: false,
    };
    let sound = device.use_it(&device.said("webauthn.get", "AAAA"));
    assert_eq!(
        Assertion::read(&sound)
            .unwrap()
            .check(&PLACE(), &known)
            .err(),
        Some("signature")
    );
    let mut said = device.said("webauthn.get", "AAAA");
    said.flags |= 0x40;
    said.after = [&[7; 16], &[0, 1][..], &[1], &device.cose()].concat();
    let known = Known {
        key: device.cose(),
        ..known
    };
    let brought = Assertion::read(&device.use_it(&said)).unwrap();
    assert_eq!(
        brought.check(&PLACE(), &known).err(),
        Some("authenticator-data")
    );

    // Through the provider: one refusal for all, and nothing about it is kept.
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    sign_up(auth, &mut phone, JO);
    let mut stranger = Device::new();
    stranger.handle = phone.handle.clone();
    let mut wrong: Vec<fn(&mut Said)> = CLIENT
        .into_iter()
        .chain(DEVICE)
        .map(|(_, change)| change)
        .collect();
    wrong.extend([
        (|s| s.forged = true) as fn(&mut Said),
        |s| s.handle = None,
        |s| s.handle = Some(vec![]),
        |s| s.handle = Some(vec![1; 32]),
    ]);
    for (n, change) in wrong.into_iter().enumerate() {
        let page = Page::guest(auth);
        let mut said = phone.said("webauthn.get", &page.challenge(auth, &["signIn"]));
        change(&mut said);
        let answer = phone.use_it(&said);
        assert_eq!(
            page.passkey(auth, "login", &[&answer, "60"]),
            REFUSED,
            "{n}"
        );
    }
    assert_eq!(sign_in(auth, &stranger).err(), Some("credentials"));
    assert_eq!(store.count("passkeys WHERE last_used_at IS NOT NULL"), 0);
    // A copy that counts on its own is found out, and the account is not closed.
    phone.counter = 5;
    sign_in(auth, &phone).unwrap();
    assert_eq!(sign_in(auth, &phone).err(), Some("credentials"));
    phone.counter = 6;
    sign_in(auth, &phone).unwrap();
    store.sql("DELETE FROM users");
    phone.counter = 7;
    assert_eq!(sign_in(auth, &phone).err(), Some("credentials"));
}

#[test]
fn a_challenge_works_once_for_one_thing_in_one_browser() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    let owner = sign_up(auth, &mut phone, JO);
    let answer = |challenge: &str| phone.use_it(&phone.said("webauthn.get", challenge));
    let guest = Page::guest(auth);

    // A wrong answer uses it up too, so the right one comes too late.
    let challenge = guest.challenge(auth, &["signIn"]);
    let mut said = phone.said("webauthn.get", &challenge);
    said.forged = true;
    assert_eq!(
        guest.passkey(auth, "login", &[&phone.use_it(&said), "60"]),
        REFUSED
    );
    assert_eq!(
        guest.passkey(auth, "login", &[&answer(&challenge), "60"]),
        REFUSED
    );

    // Another purpose, another browser, another account, and one changed bit.
    let mut wrong = vec![
        guest.challenge(auth, &["signUp"]),
        owner.challenge(auth, &["confirm"]),
        Page::guest(auth).challenge(auth, &["signIn"]),
        String::new(),
        url().encode([0; 68]),
        challenge[..90].into(),
    ];
    let sound = url().decode(guest.challenge(auth, &["signIn"])).unwrap();
    for at in 0..sound.len() {
        let mut changed = sound.clone();
        changed[at] ^= 1;
        wrong.push(url().encode(changed));
    }
    wrong.push(url().encode([sound.as_slice(), &[0]].concat()));
    let before = store.count("spent_challenges");
    for (n, challenge) in wrong.iter().enumerate() {
        assert_eq!(
            guest.passkey(auth, "login", &[&answer(challenge), "60"]),
            REFUSED,
            "{n}"
        );
    }
    // One that is not ours uses nothing up, so nobody can spend it for another.
    assert_eq!(store.count("spent_challenges"), before);
    let spent = guest.passkey(auth, "login", &[&answer(&url().encode(&sound)), "60"]);
    assert!(spent.is_ok());

    // The end is in it. One from a clock that was ahead does not count either.
    let guest = Page::guest(auth);
    let now = super::seconds().unwrap();
    for (end, ok) in [
        (now - 1, false),
        (now, false),
        (now + 1000, false),
        (now + 200, true),
    ] {
        let mut challenge = [[9; 32].as_slice(), &(end as u32).to_be_bytes()].concat();
        let tag = auth
            .passkeys()
            .unwrap()
            .mac(Use::SignIn, &guest.secret, "", &challenge)
            .unwrap();
        challenge.extend(tag.finalize().into_bytes());
        let done = guest.passkey(auth, "login", &[&answer(&url().encode(challenge)), "60"]);
        assert_eq!(done.is_ok(), ok, "{end}");
    }

    // Two workers get the same answer at once: one of them takes it.
    let guest = Page::guest(auth);
    let sent = guest.show(auth, &phone, "signIn");
    let done: Vec<_> = std::thread::scope(|scope| {
        let each: Vec<_> = (0..4)
            .map(|_| {
                scope.spawn(|| {
                    guest
                        .passkey(&mut store.shop(), "login", &[&sent, "60"])
                        .is_ok()
                })
            })
            .collect();
        each.into_iter().map(|one| one.join().unwrap()).collect()
    });
    assert_eq!(done.iter().filter(|ok| **ok).count(), 1);

    // What was used up goes away again.
    store.sql("UPDATE spent_challenges SET expires_at=1");
    sign_in(auth, &phone).unwrap();
    assert_eq!(store.count("spent_challenges"), 1);

    // Without a form's proof there is no answer at all.
    let page = Page::guest(auth);
    let sent = page.show(auth, &phone, "signIn");
    for csrf in ["", &"0".repeat(64), &owner.csrf] {
        assert_eq!(
            call(
                auth,
                &["auth.passkey.login", &page.secret, csrf, &sent, "60"]
            ),
            REFUSED
        );
    }
}

#[test]
fn a_person_keeps_several_passkeys_and_never_loses_the_last() {
    // Changes session rows. `kept_sessions` covers the same in Redis.
    if crate::identity::testing::sessions() {
        return;
    }
    let store = Store::new();
    let auth = &mut store.shop();
    let (mut phone, mut laptop) = (Device::new(), Device::new());
    let page = sign_up(auth, &mut phone, JO);
    let list = |auth: &mut Identity, page: &Page| -> Vec<Vec<String>> {
        let all = call(auth, &["auth.passkey.list", &page.secret]).unwrap();
        all.chunks(5).map(<[String]>::to_vec).collect()
    };
    // The device that has one already must not make a second.
    let options = page.options(auth, &["add"]).unwrap();
    assert_eq!(
        options["create"]["excludeCredentials"],
        json!([{"type": "public-key", "id": url().encode(&phone.id)}])
    );
    assert_eq!(options["create"]["user"]["name"], JO);
    let first = phone.handle.clone();
    let answer = page.make(auth, &mut laptop, &["add"]);
    assert_eq!(laptop.handle, first);
    page.passkey(auth, "add", &[&answer, "Laptop", ""]).unwrap();
    let held = list(auth, &page);
    assert_eq!((held.len(), held[1][1].as_str()), (2, "Laptop"));
    // Nobody confirmed the address, so its mailbox may be a stranger's.
    assert!(store.mails("passkey-added-v1").is_empty());
    store.sql("UPDATE users SET verified_at=1");

    for wrong in [
        "a".repeat(41),
        " ".into(),
        "a\nb".into(),
        "a\u{202e}b".into(),
        "\u{2066}".into(),
        "\0".into(),
    ] {
        assert_eq!(
            page.passkey(auth, "rename", &[&held[1][0], &wrong, ""]),
            Err("input"),
            "{wrong:?}"
        );
    }
    page.passkey(auth, "rename", &[&held[1][0], &"\u{fc}".repeat(40), ""])
        .unwrap();
    assert_eq!(list(auth, &page)[1][1].chars().count(), 40);
    // One of somebody else is not there.
    let mut other = Device::new();
    let stranger = sign_up(auth, &mut other, "al@example.test");
    assert_eq!(
        stranger.passkey(auth, "rename", &[&held[0][0], "Mine", ""]),
        Err("missing")
    );
    assert_eq!(
        stranger.passkey(auth, "remove", &[&held[0][0], ""]),
        Err("missing")
    );

    page.passkey(auth, "remove", &[&held[1][0], ""]).unwrap();
    assert_eq!(sign_in(auth, &laptop).err(), Some("credentials"));
    // A refused change must not take the message about the first one back.
    assert_eq!(
        page.passkey(auth, "remove", &[&held[0][0], ""]),
        Err("input")
    );
    assert_eq!(list(auth, &page).len(), 1);
    assert_eq!(store.mails("passkey-removed-v1").len(), 1);
    assert_eq!(
        page.passkey(auth, "remove", &[&held[0][0], ""]),
        Err("input")
    );
    assert!(store.mails("passkey-removed-v1").is_empty());

    // After ten minutes the cookie alone changes nothing.
    store.sql("UPDATE browsers SET passkey_at=passkey_at-601");
    assert_eq!(proof(auth, &page), "passkey");
    assert_eq!(page.options(auth, &["add"]).err(), Some("credentials"));
    for (op, args) in [("rename", vec!["1", "x", ""]), ("remove", vec!["1", ""])] {
        assert_eq!(page.passkey(auth, op, &args), REFUSED);
    }
    assert_eq!(page.post(auth, "auth.deleteAccount", &[""]), REFUSED);
    assert_eq!(
        page.post(auth, "auth.token.create", &["a", "", ""]),
        REFUSED
    );
    assert_eq!(
        page.post(
            auth,
            "auth.requestCode",
            &["address", "new@example.test", ""]
        ),
        REFUSED
    );
    // Somebody else's passkey does not confirm this account.
    let asked = page.options(auth, &["confirm"]).unwrap();
    assert_eq!(
        asked["get"]["allowCredentials"].as_array().unwrap().len(),
        1
    );
    let theirs = page.show(auth, &other, "confirm");
    assert_eq!(page.passkey(auth, "confirm", &[&theirs]), REFUSED);
    let mine = page.show(auth, &phone, "confirm");
    let next = page.passkey(auth, "confirm", &[&mine]).unwrap();
    assert!(next[1].parse::<i64>().unwrap() <= 3600);
    assert_eq!(call(auth, &["auth.browser", &page.secret]), REFUSED);
    let page = Page::with(auth, &next[0]);
    assert_eq!(proof(auth, &page), "none");
    page.post(auth, "auth.token.create", &["a", "", ""])
        .unwrap();

    // Twenty, and no more. The device is not asked for a passkey nobody keeps.
    store.sql(
        "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<18)
         INSERT INTO passkeys(credential,user_id,key,counter,eligible,backed_up,name,created_at)
         SELECT 'x'||i,1,(SELECT key FROM passkeys LIMIT 1),0,FALSE,FALSE,'x',1 FROM n",
    );
    let answer = page.make(auth, &mut laptop, &["add"]);
    page.passkey(auth, "add", &[&answer, "", ""]).unwrap();
    assert_eq!(store.mails("passkey-added-v1").len(), 1);
    let answer = page.make(auth, &mut Device::new(), &["add"]);
    assert_eq!(page.passkey(auth, "add", &[&answer, "", ""]), Err("full"));
    // A passkey goes with its account.
    page.post(auth, "auth.deleteAccount", &[""]).unwrap();
    assert_eq!(store.count("passkeys"), 1);
    assert_eq!(sign_in(auth, &phone).err(), Some("credentials"));
}

#[test]
fn an_account_with_a_password_asks_for_it_first() {
    let store = Store::new();
    let auth = &mut store.shop();
    let secret = phrase();
    call(auth, &["auth.register", JO, &secret]).unwrap();
    let guest = Page::guest(auth);
    let cookie = guest
        .post(auth, "auth.browserLogin", &[JO, &secret, "3600"])
        .unwrap()
        .remove(0);
    let page = Page::with(auth, &cookie);
    assert_eq!(proof(auth, &page), "password");
    let mut phone = Device::new();
    for wrong in ["", "wrong"] {
        let answer = page.make(auth, &mut phone, &["add"]);
        assert_eq!(page.passkey(auth, "add", &[&answer, "", wrong]), REFUSED);
    }
    let answer = page.make(auth, &mut phone, &["add"]);
    page.passkey(auth, "add", &[&answer, "", &secret]).unwrap();
    // This one is not the only way in, so it can go. The passkey is as good as
    // the password for ten minutes.
    let page = sign_in(auth, &phone).unwrap();
    assert_eq!(proof(auth, &page), "none");
    let id = call(auth, &["auth.passkey.list", &page.secret])
        .unwrap()
        .remove(0);
    page.passkey(auth, "remove", &[&id, ""]).unwrap();
    assert_eq!(page.options(auth, &["confirm"]).err(), Some("credentials"));
}

#[test]
fn whoever_proves_the_address_ends_the_passkeys_of_a_squatter() {
    let secret = phrase();
    for by_link in [true, false] {
        let store = Store::new();
        let auth = &mut store.shop();
        call(auth, &["auth.register", JO, &secret]).unwrap();
        let guest = Page::guest(auth);
        let cookie = guest
            .post(auth, "auth.browserLogin", &[JO, &secret, "3600"])
            .unwrap()
            .remove(0);
        let squatter = Page::with(auth, &cookie);
        let mut phone = Device::new();
        let answer = squatter.make(auth, &mut phone, &["add"]);
        squatter
            .passkey(auth, "add", &[&answer, "", &secret])
            .unwrap();
        let owner = Page::guest(auth);
        if by_link {
            owner
                .post(auth, "auth.requestCode", &["signIn", JO])
                .unwrap();
            let code = store.mails("sign-in-v1")[0]["code"]
                .as_str()
                .unwrap()
                .to_owned();
            owner
                .post(auth, "auth.redeemCode", &["signIn", &code, "60"])
                .unwrap();
        } else {
            owner.post(auth, "auth.requestRecovery", &[JO]).unwrap();
            let code = store.mails("password-reset-v1")[0]["code"]
                .as_str()
                .unwrap()
                .to_owned();
            owner
                .post(
                    auth,
                    "auth.resetPassword",
                    &[&code, &(secret.clone() + "!")],
                )
                .unwrap();
        }
        assert_eq!(
            sign_in(auth, &phone).err(),
            Some("credentials"),
            "{by_link}"
        );
        assert_eq!(store.count("passkeys"), 0);
    }
}

/// The two codes of the mail for a lost passkey.
fn asked(store: &Store, auth: &mut Identity, address: &str) -> (Page, Option<(String, String)>) {
    let guest = Page::guest(auth);
    asked_by(&guest, store, auth, address)
}

fn asked_by(
    guest: &Page,
    store: &Store,
    auth: &mut Identity,
    address: &str,
) -> (Page, Option<(String, String)>) {
    let next = guest.passkey(auth, "ask", &[address]).unwrap();
    // The new session outlives the wait and the day after it.
    assert!(next[1].parse::<i64>().unwrap() > 48 * 3600);
    let page = Page::with(auth, &next[0]);
    let mut mails = store.mails("recover-account-v1");
    assert!(mails.len() < 2);
    let codes = mails.pop().map(|mail| {
        let stop = mail["stop"].as_str().unwrap().split_once("=").unwrap().1;
        assert!(
            mail["link"]
                .as_str()
                .unwrap()
                .starts_with("https://shop.example/recover-account?code=")
        );
        assert!(
            mail["text"]
                .as_str()
                .unwrap()
                .contains(mail["stop"].as_str().unwrap())
        );
        (mail["code"].as_str().unwrap().to_owned(), stop.to_owned())
    });
    (page, codes)
}

const LATER: &str = "UPDATE passkey_recoveries SET created_at=created_at-86400,opens_at=opens_at-86400,expires_at=expires_at-86400";

#[test]
fn a_lost_passkey_needs_the_mailbox_the_browser_and_a_day() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut lost = Device::new();
    let thief = sign_up(auth, &mut lost, JO);
    let bearer = thief
        .post(auth, "auth.token.create", &["a", "", ""])
        .unwrap()
        .remove(1);
    // Nobody confirmed the address, and nobody has the other one.
    for address in [JO, "nobody@example.test"] {
        assert!(asked(&store, auth, address).1.is_none());
    }
    store.sql("UPDATE users SET verified_at=1");
    let (page, codes) = asked(&store, auth, JO);
    let (code, _) = codes.unwrap();
    // The first question keeps its time, and the mailbox stays quiet.
    let (second, none) = asked(&store, auth, JO);
    assert!(none.is_none());

    let wait = |auth: &mut Identity, page: &Page, code: &str| {
        call(auth, &["auth.passkey.wait", &page.secret, code])
    };
    let left: i64 = wait(auth, &page, &code).unwrap()[0].parse().unwrap();
    assert!((86_390..=86_400).contains(&left));
    for (page, code) in [
        (&second, code.as_str()),
        (&page, "x"),
        (&page, &"0".repeat(64)),
    ] {
        assert_eq!(wait(auth, page, code), Err("missing"));
    }
    assert_eq!(
        page.options(auth, &["recover", &code]).err(),
        Some("credentials")
    );
    store.sql(LATER);
    assert_eq!(wait(auth, &page, &code).unwrap(), ["0"]);
    assert_eq!(
        second.options(auth, &["recover", &code]).err(),
        Some("credentials")
    );

    // The link does nothing but add a passkey, and everybody else is out.
    let mut found = Device::new();
    let answer = page.make(auth, &mut found, &["recover", &code]);
    assert_eq!(found.handle, lost.handle);
    assert_eq!(
        second.passkey(auth, "recover", &[&code, &answer, ""]),
        REFUSED
    );
    assert_eq!(
        page.passkey(auth, "recover", &[&code, &answer, "New"]),
        Ok(vec![])
    );
    assert_eq!(call(auth, &["auth.browser", &thief.secret]), REFUSED);
    assert_eq!(call(auth, &["auth.user", &bearer]), Err("missing"));
    assert_eq!(store.mails("passkey-recovered-v1").len(), 1);
    assert_eq!(
        page.passkey(auth, "recover", &[&code, &answer, ""]),
        REFUSED
    );
    let page = sign_in(auth, &found).unwrap();
    assert_eq!(
        call(auth, &["auth.passkey.list", &page.secret])
            .unwrap()
            .len(),
        10
    );

    // A day after it opened it has ended.
    let (page, codes) = asked(&store, auth, JO);
    let (code, _) = codes.unwrap();
    store.sql(LATER);
    store.sql(LATER);
    assert_eq!(wait(auth, &page, &code), Err("missing"));
    assert_eq!(
        page.options(auth, &["recover", &code]).err(),
        Some("credentials")
    );
}

#[test]
fn the_owner_stops_a_recovery() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    let mine = sign_up(auth, &mut phone, JO);
    store.sql("UPDATE users SET verified_at=1");
    let dead = |auth: &mut Identity, page: &Page, code: &str| {
        store.sql(LATER);
        page.options(auth, &["recover", code]).is_err()
    };
    // By signing in, or by showing the passkey at a signed-in page.
    for confirm in [false, true] {
        let (page, codes) = asked(&store, auth, JO);
        let code = codes.unwrap().0;
        if confirm {
            let answer = mine.show(auth, &phone, "confirm");
            mine.passkey(auth, "confirm", &[&answer]).unwrap();
        } else {
            sign_in(auth, &phone).unwrap();
        }
        assert!(dead(auth, &page, &code));
        assert_eq!(store.count("passkey_recoveries"), 0);
    }
    // By signing out everywhere, or with a new address.
    let (page, codes) = asked(&store, auth, JO);
    sign_in(auth, &phone)
        .unwrap()
        .post(auth, "auth.browserLogout", &["everywhere"])
        .unwrap();
    assert!(dead(auth, &page, &codes.unwrap().0));

    // By the other link, from any browser. Then nobody can ask again at once.
    let (page, codes) = asked(&store, auth, JO);
    let (code, stop) = codes.unwrap();
    let anywhere = Page::guest(auth);
    for wrong in [code.as_str(), "x", ""] {
        assert_eq!(anywhere.passkey(auth, "stop", &[wrong]), REFUSED);
    }
    anywhere.passkey(auth, "stop", &[&stop]).unwrap();
    assert_eq!(anywhere.passkey(auth, "stop", &[&stop]), REFUSED);
    assert!(page.options(auth, &["recover", &code]).is_err());
    assert!(asked(&store, auth, JO).1.is_none());
    sign_in(auth, &phone).unwrap();
    assert!(asked(&store, auth, JO).1.is_none());
    store.sql(LATER);
    store.sql(LATER);
    assert!(asked(&store, auth, JO).1.is_some());
}

#[test]
fn a_stranger_who_asks_first_does_not_keep_the_owner_out() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut lost = Device::new();
    sign_up(auth, &mut lost, JO);
    store.sql("UPDATE users SET verified_at=1");
    let (stranger, codes) = asked(&store, auth, JO);
    let (theirs, stop) = codes.unwrap();
    let owner = Page::guest(auth);
    owner.passkey(auth, "stop", &[&stop]).unwrap();
    // The stranger has to wait, also in the browser that asked first.
    assert!(asked_by(&stranger, &store, auth, JO).1.is_none());
    assert!(asked(&store, auth, JO).1.is_none());
    // The owner proved the mailbox. It is a new question with its own day.
    let (page, codes) = asked_by(&owner, &store, auth, JO);
    let (code, stop) = codes.unwrap();
    let left = call(auth, &["auth.passkey.wait", &page.secret, &code]).unwrap();
    assert!(left[0].parse::<i64>().unwrap() > 86_300);
    assert!(page.options(auth, &["recover", &code]).is_err());
    assert!(asked(&store, auth, JO).1.is_none());
    // Whoever stops this one gets the turn, and nobody before.
    let next = Page::guest(auth);
    next.passkey(auth, "stop", &[&stop]).unwrap();
    assert!(asked_by(&page, &store, auth, JO).1.is_none());
    let (page, codes) = asked_by(&next, &store, auth, JO);
    let code = codes.unwrap().0;
    store.sql(LATER);
    assert!(page.options(auth, &["recover", &theirs]).is_err());
    assert!(page.options(auth, &["recover", &code]).is_ok());
}

#[test]
fn no_mailed_link_opens_a_confirmed_account_with_only_a_passkey() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    sign_up(auth, &mut phone, JO);
    // Both codes are asked for in time, and the address is confirmed after that.
    let (page, code) = by_mail(&store, auth, "sign-in-v1");
    let (other, reset) = by_mail(&store, auth, "password-reset-v1");
    store.sql("UPDATE users SET verified_at=1");
    assert_eq!(
        page.post(auth, "auth.redeemCode", &["signIn", &code, "60"]),
        REFUSED
    );
    assert_eq!(
        other.post(auth, "auth.resetPassword", &[&reset, &phrase()]),
        REFUSED
    );
    sign_in(auth, &phone).unwrap();

    for (op, args) in [
        ("auth.requestCode", vec!["signIn", JO]),
        ("auth.requestRecovery", vec![JO]),
    ] {
        let page = Page::guest(auth);
        assert_eq!(page.post(auth, op, &args), Ok(vec![]));
    }
    let hints = store.mails("passkey-hint-v1");
    assert_eq!(hints.len(), 2);
    for hint in hints {
        assert!(
            hint.get("code").is_none() && hint["link"] == "https://shop.example/recover-account"
        );
    }
    assert!(store.mails("sign-in-v1").is_empty() && store.mails("password-reset-v1").is_empty());
    assert_eq!(store.count("passkey_recoveries"), 0);

    // An account with a password that asks on the wrong page gets the usual link.
    call(auth, &["auth.register", "al@example.test", &phrase()]).unwrap();
    assert!(asked(&store, auth, "al@example.test").1.is_none());
    assert_eq!(store.mails("password-reset-v1").len(), 1);
    // Without a password and a passkey only a link opens it, on every page.
    store.sql("UPDATE users SET password_hash='!',verified_at=1 WHERE address='al@example.test'");
    assert!(asked(&store, auth, "al@example.test").1.is_none());
    assert_eq!(store.mails("sign-in-v1").len(), 1);
}

/// A browser that asked for a mail to `JO`, and the code in it.
fn by_mail(store: &Store, auth: &mut Identity, kind: &str) -> (Page, String) {
    let page = Page::guest(auth);
    let page = match kind {
        "password-reset-v1" => page
            .post(auth, "auth.requestRecovery", &[JO])
            .map(|_| page)
            .unwrap(),
        "sign-in-v1" => page
            .post(auth, "auth.requestCode", &["signIn", JO])
            .map(|_| page)
            .unwrap(),
        // The page for a lost passkey mails the same link as `sign-in-v1`.
        _ => {
            let next = page.passkey(auth, "ask", &[JO]).unwrap();
            Page::with(auth, &next[0])
        }
    };
    let kind = kind.strip_prefix("lost ").unwrap_or(kind);
    let mails = store.mails(kind);
    assert_eq!(mails.len(), 1, "{kind}");
    assert_eq!(mails[0]["address"], JO);
    (page, mails[0]["code"].as_str().unwrap().to_owned())
}

#[test]
fn a_mailed_link_gives_a_taken_address_to_its_owner() {
    for kind in ["sign-in-v1", "password-reset-v1", "lost sign-in-v1"] {
        let store = Store::new();
        let auth = &mut store.shop();
        // Somebody else, whose account must stay as it is.
        let mut watch = Device::new();
        sign_up(auth, &mut watch, "al@example.test");

        // Everything that a stranger can leave under the address.
        let (mut phone, mut tablet) = (Device::new(), Device::new());
        let stranger = sign_up(auth, &mut phone, JO);
        let added = stranger.make(auth, &mut tablet, &["add"]);
        stranger.passkey(auth, "add", &[&added, "", ""]).unwrap();
        let second = sign_in(auth, &tablet).unwrap();
        let named = second
            .post(auth, "auth.token.create", &["Laptop", "", ""])
            .unwrap()
            .remove(1);
        let bearer = token().unwrap();
        store.sql(&format!(
            "INSERT INTO sessions SELECT '{}',id,unixepoch()+60 FROM users WHERE address='{JO}'",
            digest(&bearer)
        ));
        for held in [&named, &bearer] {
            assert_eq!(call(auth, &["auth.user", held]).unwrap()[1], JO);
        }
        stranger
            .post(auth, "auth.requestCode", &["verify"])
            .unwrap();
        stranger
            .post(
                auth,
                "auth.requestCode",
                &["address", "evil@example.test", ""],
            )
            .unwrap();
        let moved = fs::read_dir(store.root.join("outbox"))
            .unwrap()
            .map(|entry| fs::read(entry.unwrap().path()).unwrap())
            .map(|bytes| serde_json::from_slice::<Value>(&bytes).unwrap())
            .find(|mail| mail["kind"] == "change-address-v1")
            .unwrap()["code"]
            .as_str()
            .unwrap()
            .to_owned();
        let begun = stranger.make(auth, &mut Device::new(), &["add"]);
        // The stranger asks for the same link first, and waits.
        let (waiting, theirs) = by_mail(&store, auth, "sign-in-v1");

        let (owner, code) = by_mail(&store, auth, kind);
        // Asking alone changes nothing, and the link works in one browser only.
        assert_eq!(store.count("passkeys"), 3);
        assert_eq!(
            Page::guest(auth).post(auth, "auth.redeemCode", &["signIn", &code, "60"]),
            REFUSED
        );
        sign_in(auth, &phone).unwrap();
        let page = if kind == "password-reset-v1" {
            owner
                .post(auth, "auth.resetPassword", &[&code, &phrase()])
                .unwrap();
            let guest = Page::guest(auth);
            let done = guest
                .post(auth, "auth.browserLogin", &[JO, &phrase(), "3600"])
                .unwrap();
            Page::with(auth, &done[0])
        } else {
            let done = owner
                .post(auth, "auth.redeemCode", &["signIn", &code, "3600"])
                .unwrap();
            Page::with(auth, &done[0])
        };

        // Nothing of the stranger opens the account.
        assert_eq!(
            store.count(
                "passkeys p JOIN users u ON u.id=p.user_id WHERE u.address='jo@example.test'"
            ),
            0
        );
        for device in [&phone, &tablet] {
            assert_eq!(sign_in(auth, device).err(), Some("credentials"));
        }
        for gone in [&stranger, &second] {
            assert_eq!(call(auth, &["auth.browser", &gone.secret]), REFUSED);
        }
        for gone in [&named, &bearer] {
            assert_eq!(call(auth, &["auth.user", gone]), Err("missing"));
        }
        assert!(stranger.passkey(auth, "add", &[&begun, "", ""]).is_err());
        assert!(
            stranger
                .post(auth, "auth.redeemCode", &["address", &moved])
                .is_err()
        );
        assert_eq!(
            waiting.post(auth, "auth.redeemCode", &["signIn", &theirs, "60"]),
            REFUSED
        );
        assert_eq!(
            store.count("tokens") + store.count("sessions") + store.count("password_resets"),
            0
        );
        assert_eq!(store.count("codes"), 0);
        assert_eq!(store.count("browsers WHERE user_id=2"), 1);
        assert!(store.mails("verify-address-v1").is_empty());
        assert!(store.mails("change-address-v1").is_empty());
        assert_eq!(
            store.count("users WHERE address='jo@example.test' AND verified_at IS NOT NULL"),
            1
        );
        // A code that was used is gone too.
        let again = Page::guest(auth);
        assert_eq!(
            again.post(auth, "auth.resetPassword", &[&code, &phrase()]),
            REFUSED
        );

        // The address is confirmed now. The owner's own passkey is safe from a
        // mailed link, and nobody else lost one.
        let mut mine = Device::new();
        let answer = page.make(auth, &mut mine, &["add"]);
        let proof = if kind == "password-reset-v1" {
            phrase()
        } else {
            String::new()
        };
        page.passkey(auth, "add", &[&answer, "", &proof]).unwrap();
        sign_in(auth, &mine).unwrap();
        if kind != "password-reset-v1" {
            let guest = Page::guest(auth);
            guest
                .post(auth, "auth.requestCode", &["signIn", JO])
                .unwrap();
            assert!(store.mails("sign-in-v1").is_empty());
            assert_eq!(store.mails("passkey-hint-v1").len(), 1);
        }
        sign_in(auth, &watch).unwrap();
    }
}

#[test]
fn a_link_reaches_an_address_in_any_letter_case_and_no_similar_one() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    sign_up(auth, &mut phone, "JO@example.test");
    let others = ["j.o@example.test", "jo+a@example.test", "jo@a.example.test"].map(|address| {
        let mut device = Device::new();
        sign_up(auth, &mut device, address);
        device
    });
    let owner = Page::guest(auth);
    owner
        .post(auth, "auth.requestCode", &["signIn", "jo@EXAMPLE.test"])
        .unwrap();
    let mails = store.mails("sign-in-v1");
    // The mail goes where the account says, not where the form says.
    assert_eq!(mails.len(), 1);
    assert_eq!(mails[0]["address"], "JO@example.test");
    let code = mails[0]["code"].as_str().unwrap();
    let done = owner
        .post(auth, "auth.redeemCode", &["signIn", code, "3600"])
        .unwrap();
    assert_eq!(sign_in(auth, &phone).err(), Some("credentials"));
    for device in &others {
        sign_in(auth, device).unwrap();
    }
    assert_eq!(store.count("users WHERE verified_at IS NOT NULL"), 1);

    // It is the owner's now, however somebody writes it.
    let page = Page::with(auth, &done[0]);
    let mut mine = Device::new();
    let answer = page.make(auth, &mut mine, &["add"]);
    page.passkey(auth, "add", &[&answer, "", ""]).unwrap();
    for address in [JO, "JO@example.test", "Jo@Example.TEST"] {
        let thief = Page::guest(auth);
        let mut device = Device::new();
        let answer = thief.make(auth, &mut device, &["signUp"]);
        let sent = [address, &answer, "Eve", "{}", "3600"];
        assert!(thief.passkey(auth, "register", &sent).is_err());
        let thief = Page::guest(auth);
        thief
            .post(auth, "auth.requestCode", &["signIn", address])
            .unwrap();
    }
    assert!(store.mails("sign-in-v1").is_empty());
    sign_in(auth, &mine).unwrap();
}

#[test]
fn what_a_stranger_began_before_the_link_ends_with_it() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    let stranger = sign_up(auth, &mut phone, JO);
    let (door, confirm) = (Page::guest(auth), stranger.show(auth, &phone, "confirm"));
    let sign_in = door.show(auth, &phone, "signIn");
    let again = Page::guest(auth);
    let sign_up = again.make(auth, &mut Device::new(), &["signUp"]);

    let (owner, code) = by_mail(&store, auth, "sign-in-v1");
    owner
        .post(auth, "auth.redeemCode", &["signIn", &code, "60"])
        .unwrap();
    assert!(stranger.passkey(auth, "confirm", &[&confirm]).is_err());
    assert!(door.passkey(auth, "login", &[&sign_in, "60"]).is_err());
    let sent = [JO, &sign_up, "Eve", "{}", "60"];
    assert!(again.passkey(auth, "register", &sent).is_err());
    assert_eq!(store.count("passkeys"), 0);
    assert_eq!(store.count("users"), 1);
    assert_eq!(store.count("browsers WHERE user_id IS NOT NULL"), 1);
}

#[test]
fn a_link_that_ended_or_was_replaced_changes_nothing() {
    for (kind, table) in [
        ("sign-in-v1", "codes"),
        ("password-reset-v1", "password_resets"),
    ] {
        let store = Store::new();
        let auth = &mut store.shop();
        let mut phone = Device::new();
        let stranger = sign_up(auth, &mut phone, JO);
        let redeem = |auth: &mut Identity, page: &Page, code: &str| match kind {
            "sign-in-v1" => page.post(auth, "auth.redeemCode", &["signIn", code, "60"]),
            _ => page.post(auth, "auth.resetPassword", &[code, &phrase()]),
        };
        if kind == "sign-in-v1" {
            // A code for something else, or one that went to another mailbox.
            for other in ["purpose='verify'", "address='al@example.test'"] {
                let (page, code) = by_mail(&store, auth, kind);
                store.sql(&format!("UPDATE codes SET {other}"));
                assert_eq!(redeem(auth, &page, &code), REFUSED);
            }
        }
        let (late, old) = by_mail(&store, auth, kind);
        store.sql(&format!("UPDATE {table} SET expires_at=unixepoch()"));
        assert_eq!(redeem(auth, &late, &old), REFUSED);
        assert_eq!(store.count("users WHERE verified_at IS NULL"), 1);
        sign_in(auth, &phone).unwrap();
        call(auth, &["auth.browser", &stranger.secret]).unwrap();

        // The next one works, and the one before it stays without a use.
        let (owner, code) = by_mail(&store, auth, kind);
        assert_eq!(redeem(auth, &late, &old), REFUSED);
        redeem(auth, &owner, &code).unwrap();
        assert_eq!(redeem(auth, &owner, &code), REFUSED);
        assert_eq!(store.count("passkeys"), 0);
    }
}

#[test]
fn one_of_several_links_at_once_takes_the_account() {
    for same in [true, false] {
        for _ in 0..5 {
            let store = Store::new();
            let auth = &mut store.shop();
            sign_up(auth, &mut Device::new(), JO);
            let first = by_mail(&store, auth, "sign-in-v1");
            let asked: Vec<_> = (0..4)
                .map(|_| match same {
                    true => (first.0.clone(), first.1.clone()),
                    false => by_mail(&store, auth, "sign-in-v1"),
                })
                .collect();
            // Each worker of a server has a provider of its own.
            let works: Vec<_> = asked
                .into_iter()
                .map(|(page, code)| {
                    let mut auth = store.shop();
                    std::thread::spawn(move || {
                        page.post(&mut auth, "auth.redeemCode", &["signIn", &code, "60"])
                    })
                })
                .collect();
            let done: Vec<_> = works.into_iter().map(|work| work.join().unwrap()).collect();
            assert_eq!(done.iter().filter(|one| one.is_ok()).count(), 1, "{done:?}");
            assert_eq!(store.count("browsers WHERE user_id IS NOT NULL"), 1);
            assert_eq!(store.count("passkeys") + store.count("codes"), 0);
        }
    }
}

#[test]
fn a_mailed_link_takes_nothing_from_a_confirmed_address() {
    let store = Store::new();
    let auth = &mut store.shop();
    let mut phone = Device::new();
    let first = sign_up(auth, &mut phone, JO);
    let made = first
        .post(auth, "auth.token.create", &["Laptop", "", ""])
        .unwrap()
        .remove(1);
    // With a password too, a mailed link is one of the ways in.
    let hash = crate::identity::crypto(&["crypto.hashPassword".into(), phrase()]).unwrap();
    store.sql(&format!(
        "UPDATE users SET verified_at=1,password_hash='{}'",
        hash[0]
    ));
    let (owner, code) = by_mail(&store, auth, "sign-in-v1");
    owner
        .post(auth, "auth.redeemCode", &["signIn", &code, "60"])
        .unwrap();
    sign_in(auth, &phone).unwrap();
    call(auth, &["auth.browser", &first.secret]).unwrap();
    call(auth, &["auth.user", &made]).unwrap();
    call(auth, &["auth.login", JO, &phrase(), "60"]).unwrap();

    // A new password ends the sessions and tokens, as it always did.
    let (owner, code) = by_mail(&store, auth, "password-reset-v1");
    owner
        .post(auth, "auth.resetPassword", &[&code, &phrase()])
        .unwrap();
    sign_in(auth, &phone).unwrap();
    assert_eq!(store.count("tokens"), 0);
}

#[test]
fn no_answer_says_whether_an_address_has_an_account() {
    let store = Store::new();
    let auth = &mut store.shop();
    sign_up(auth, &mut Device::new(), JO);
    sign_up(auth, &mut Device::new(), "al@example.test");
    store.sql("UPDATE users SET verified_at=1 WHERE id=2");
    let code = token().unwrap();
    for address in [JO, "al@example.test", "nobody@example.test"] {
        for (op, args) in [
            ("auth.requestCode", vec!["signIn", address]),
            ("auth.requestRecovery", vec![address]),
        ] {
            assert_eq!(Page::guest(auth).post(auth, op, &args), Ok(vec![]));
        }
        let asked = Page::guest(auth).passkey(auth, "ask", &[address]).unwrap();
        assert_eq!((asked.len(), asked[1].as_str()), (2, "176400"));
        for (op, args) in [
            ("auth.redeemCode", vec!["signIn", &code, "60"]),
            (
                "auth.resetPassword",
                vec![&code, "a new fixture passphrase"],
            ),
        ] {
            assert_eq!(Page::guest(auth).post(auth, op, &args), REFUSED);
        }
    }
}

#[test]
fn a_setting_that_would_never_work_stops_the_start() {
    let open = |passkeys: Value, site: Option<Value>| {
        Store::new()
            .open(passkeys, site)
            .map(|auth| auth.passkeys.unwrap())
    };
    let site = |site: &str| json!({"site": site});
    for (settings, domain) in [
        (
            json!({"site": "https://www.shop.example:8443"}),
            "www.shop.example",
        ),
        (
            json!({"site": "https://www.shop.example", "domain": "shop.example"}),
            "shop.example",
        ),
        (
            json!({"site": "http://localhost", "recoveryHours": 0}),
            "localhost",
        ),
        (json!({"site": "http://localhost:8000"}), "localhost"),
        (json!({"site": SITE, "recoveryHours": 168}), "shop.example"),
    ] {
        let made = open(settings.clone(), None).map(|made| made.place.domain);
        assert_eq!(made, Ok(domain.into()), "{settings}");
    }
    assert_eq!(
        open(json!({}), Some(mail(SITE))).ok().unwrap().place.site,
        SITE
    );
    for wrong in [
        json!({}),
        site("http://shop.example"),
        site("https://shop.example/"),
        site("https://192.0.2.1"),
        site("https://[::1]"),
        site("https://localhost"),
        site("https://intranet"),
        site("https://SHOP.example"),
        site("https://a@shop.example"),
        // The id of a passkey is a name, so these two never work.
        site("http://127.0.0.1"),
        site("http://[::1]:8000"),
        site("http://localhost.evil.example"),
        json!({"site": SITE, "domain": "example"}),
        json!({"site": SITE, "domain": "op.example"}),
        json!({"site": SITE, "domain": "www.shop.example"}),
        json!({"site": SITE, "domain": ""}),
        json!({"site": SITE, "domain": ".example"}),
        json!({"site": SITE, "name": ""}),
        json!({"site": SITE, "name": "a\nb"}),
        json!({"site": SITE, "recoveryHours": 0}),
        json!({"site": SITE, "recoveryHours": 169}),
        json!({"site": SITE, "more": 1}),
    ] {
        assert!(open(wrong.clone(), None).is_err(), "{wrong}");
    }
    // Two sites in one file, and one that mails strangers from this computer.
    assert!(open(site("https://other.example"), Some(mail(SITE))).is_err());
    assert!(open(site("http://localhost"), Some(mail(SITE))).is_err());

    // Each server on the computer has its own port, and only there.
    let place = |site: &str| Place {
        site: site.into(),
        domain: "localhost".into(),
    };
    let device = Device::new();
    for (site, origin, ok) in [
        ("http://localhost", "http://localhost:8000", true),
        ("http://localhost", "http://localhost", true),
        ("http://localhost", "http://localhost:08000", false),
        (
            "http://localhost",
            "http://localhost:8000.evil.example",
            false,
        ),
        ("http://localhost", "http://localhost.evil.example", false),
        ("http://localhost", "http://127.0.0.1:8000", false),
        ("http://localhost:8000", "http://localhost:8001", false),
        ("http://localhost:8000", "http://localhost:8000", true),
    ] {
        let mut said = device.said("webauthn.create", "AAAA");
        said.domain = "localhost".into();
        said.client.insert("origin".into(), json!(origin));
        let made = Registration::read(&device.register(&said)).unwrap();
        assert_eq!(made.check(&place(site)).is_ok(), ok, "{site} {origin}");
    }
}

#[test]
fn without_the_setting_there_are_no_passkeys() {
    let store = Store::new();
    let path = store.root.join("identity.sqlite");
    let auth = &mut Identity::open(path.to_str().unwrap(), Default::default()).unwrap();
    let page = Page::guest(auth);
    assert_eq!(page.options(auth, &["signIn"]).err(), Some("denied"));
    assert_eq!(page.passkey(auth, "login", &["{}", "60"]), Err("denied"));
}

#[test]
fn hostile_bytes_are_refused_and_never_stop_the_provider() {
    let device = Device::new();
    let sound = device.register(&device.said("webauthn.create", "AAAA"));
    let sound: Value = serde_json::from_str(&sound).unwrap();
    let object = url()
        .decode(sound["attestationObject"].as_str().unwrap())
        .unwrap();
    let client = url()
        .decode(sound["clientDataJSON"].as_str().unwrap())
        .unwrap();
    let with = |field: &str, bytes: &[u8]| {
        let mut answer = sound.clone();
        answer[field] = json!(url().encode(bytes));
        Registration::read(&answer.to_string())
            .and_then(|made| made.check(&PLACE()))
            .is_ok()
    };
    assert!(with("attestationObject", &object));
    for at in 0..object.len() {
        assert!(!with("attestationObject", &object[..at]), "{at}");
        // Any changed byte is read without a crash. Some do not matter, such as
        // the model of the device.
        for bit in 0..8 {
            let mut changed = object.clone();
            changed[at] ^= 1 << bit;
            with("attestationObject", &changed);
        }
    }
    for at in 0..client.len() {
        assert!(!with("clientDataJSON", &client[..at]), "{at}");
    }

    // The answer itself.
    let text = sound.to_string();
    let twice = text.replacen('{', &format!("{{\"id\":{},", sound["id"]), 1);
    let more = text.replacen('{', "{\"more\":1,", 1);
    let long = text.replacen('{', &format!("{{{}", " ".repeat(16 * 1024)), 1);
    let list = format!(
        "[{},{},{}]",
        sound["id"], sound["clientDataJSON"], sound["attestationObject"]
    );
    let padded = text.replace(
        sound["id"].as_str().unwrap(),
        &format!("{}=", sound["id"].as_str().unwrap()),
    );
    for wrong in ["", "{}", "null", "[]", "{", &twice, &more, &long, &list] {
        assert_eq!(
            Registration::read(wrong).err(),
            Some("answer"),
            "{}",
            &wrong[..wrong.len().min(80)]
        );
        assert_eq!(Assertion::read(wrong).err(), Some("answer"));
    }
    assert_eq!(Registration::read(&padded).err(), Some("credential"));

    // CBOR: only the shortest form, no open end, no tag, no key twice.
    for wrong in [
        &b""[..],
        b"\x18\x17",
        b"\x19\x00\xff",
        b"\x1a\x00\x00\xff\xff",
        b"\x1b\x00\x00\x00\x00\xff\xff\xff\xff",
        b"\x5f\x41\x00\xff",
        b"\x9f\xff",
        b"\xbf\xff",
        b"\xc0\x00",
        b"\x1c",
        b"\x62\xff\xff",
        b"\x42\x00",
        b"\x5b\xff\xff\xff\xff\xff\xff\xff\xff",
        b"\x9b\xff\xff\xff\xff\xff\xff\xff\xff",
        b"\xa2\x01\x00\x01\x00",
        b"\xa1\x40\x00",
        b"\xf8\x20",
        b"\xff",
        b"\x81\x81\x81\x81\x81\x00",
        b"\x00\x00",
    ] {
        assert_eq!(cbor::whole(wrong), None, "{wrong:x?}");
    }
    assert_eq!(cbor::whole(&[vec![0x98, 65], vec![0; 65]].concat()), None);
    assert!(cbor::whole(&[vec![0x98, 64], vec![0; 64]].concat()).is_some());
    assert_eq!(
        cbor::whole(b"\x3b\xff\xff\xff\xff\xff\xff\xff\xff"),
        Some(Cbor::Int(-1 - i128::from(u64::MAX)))
    );
}

/// A signature of Windows Hello's kind, made once with tests/authenticator.py. Nobody has the private key.
#[test]
fn an_rsa_signature_is_checked_with_the_stored_key() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../tests/fixtures/identity/rs256.json"
    );
    let vector: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
    let known = Known {
        key: url().decode(vector["key"].as_str().unwrap()).unwrap(),
        counter: 0,
        eligible: false,
    };
    let answer = vector["answer"].to_string();
    assert!(
        Assertion::read(&answer)
            .unwrap()
            .check(&PLACE(), &known)
            .is_ok()
    );
    let mut forged = vector["answer"].clone();
    let mut proof = url().decode(forged["signature"].as_str().unwrap()).unwrap();
    proof[100] ^= 1;
    forged["signature"] = json!(url().encode(proof));
    assert_eq!(
        Assertion::read(&forged.to_string())
            .unwrap()
            .check(&PLACE(), &known)
            .err(),
        Some("signature")
    );
}
