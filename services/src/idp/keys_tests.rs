use super::*;
use std::{fs, os::unix::fs::PermissionsExt, path::PathBuf};

fn ask(fields: &[&str]) -> Vec<String> {
    let fields: Vec<String> = fields.iter().map(ToString::to_string).collect();
    identity::crypto(&fields).unwrap()
}

/// A new private key in a file of its own, as `crypto.keyPair()` prints it.
struct Held(PathBuf);

impl Held {
    fn new(name: &str, text: &str, mode: u32) -> Self {
        let path = std::env::temp_dir().join(format!("kscript-idp-{}-{name}", std::process::id()));
        fs::write(&path, text).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(mode)).unwrap();
        Self(path)
    }

    fn path(&self) -> &str {
        self.0.to_str().unwrap()
    }
}

impl Drop for Held {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

fn part(text: &str) -> Value {
    serde_json::from_slice(&identity::from_base64url(text).unwrap()).unwrap()
}

#[test]
fn a_token_verifies_under_the_published_key_of_its_kid() {
    let (old, new) = (ask(&["crypto.es256KeyPair"]), ask(&["crypto.es256KeyPair"]));
    let current = Held::new("current", &new[1], 0o600);
    let previous = Held::new("previous", &old[1], 0o400);
    let keys = Keys::open(current.path(), Some(previous.path())).unwrap();

    let token = keys
        .sign("JWT", &json!({"iss": "https://id.example.com"}))
        .unwrap();
    let parts: Vec<&str> = token.split('.').collect();
    let (header, published) = (part(parts[0]), keys.jwks());
    assert_eq!(header["alg"], "ES256");
    assert_eq!(header["typ"], "JWT");
    assert_eq!(part(parts[1])["iss"], "https://id.example.com");

    let listed = published["keys"].as_array().unwrap();
    assert_eq!(listed.len(), 2);
    assert_eq!(listed[0]["kid"], header["kid"]);
    // The kid is the thumbprint of RFC 7638, as `crypto.thumbprint` gives it.
    assert_eq!(listed[0]["kid"], ask(&["crypto.thumbprint", &new[0]])[0]);
    assert_eq!(listed[1]["kid"], ask(&["crypto.thumbprint", &old[0]])[0]);
    let message = format!("{}.{}", parts[0], parts[1]);
    assert_eq!(ask(&["crypto.verify", &new[0], &message, parts[2]])[0], "1");
    assert_eq!(ask(&["crypto.verify", &old[0], &message, parts[2]])[0], "0");

    // Public members only, and nothing of either file.
    for key in listed {
        let names: Vec<&String> = key.as_object().unwrap().keys().collect();
        assert_eq!(names, ["alg", "crv", "kid", "kty", "use", "x", "y"]);
    }
    assert!(!published.to_string().contains("PRIVATE"));
}

#[test]
fn one_key_given_twice_is_listed_once() {
    let pair = ask(&["crypto.es256KeyPair"]);
    let file = Held::new("twice", &pair[1], 0o600);
    let keys = Keys::open(file.path(), Some(file.path())).unwrap();
    assert_eq!(keys.jwks()["keys"].as_array().unwrap().len(), 1);
}

#[test]
fn a_file_that_others_read_and_other_text_are_refused() {
    let pair = ask(&["crypto.es256KeyPair"]);
    let open = Held::new("open", &pair[1], 0o640);
    let public = Held::new("public", &pair[0], 0o600);
    let text = Held::new("text", "not a key", 0o600);
    let good = Held::new("good", &pair[1], 0o600);
    for path in [
        open.path(),
        public.path(),
        text.path(),
        "relative.pem",
        "/no/such/key.pem",
    ] {
        assert_eq!(
            Keys::open(path, None).err(),
            Some("configuration"),
            "{path}"
        );
        assert_eq!(
            Keys::open(good.path(), Some(path)).err(),
            Some("configuration")
        );
    }
    let keys = Keys::open(good.path(), None).unwrap();
    assert_eq!(keys.sign("", &json!({})), Err("input"));
    assert_eq!(keys.sign("JWT", &json!("text")), Err("input"));
}

#[test]
fn a_new_key_file_opens_and_nothing_is_overwritten() {
    let path = std::env::temp_dir().join(format!("kscript-idp-{}-new", std::process::id()));
    let path = path.to_str().unwrap();
    let _ = fs::remove_file(path);
    let kid = create(path).unwrap();
    let file = Held(PathBuf::from(path));
    assert_eq!(fs::metadata(path).unwrap().permissions().mode() & 0o077, 0);
    let keys = Keys::open(file.path(), None).unwrap();
    assert_eq!(keys.jwks()["keys"][0]["kid"], kid.as_str());

    let before = fs::read(path).unwrap();
    assert_eq!(create(path), Err("file"));
    assert_eq!(fs::read(path).unwrap(), before);
    assert_eq!(create("relative.pem"), Err("arguments"));
}
