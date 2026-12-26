//! The helper checks for specific TLS alerts before any HTTP request is sent.
use super::{Builder, Client, http_client};
use std::{
    io::{BufRead, BufReader},
    process::{Command, Stdio},
};

#[test]
#[ignore = "requires Python 3, the OpenSSL CLI and a private loopback listener"]
fn https_certificate_validation() {
    let mut server = Command::new("python3")
        .args(["-I", "-B", "../tests/client_tls.py"])
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut line = String::new();
    BufReader::new(server.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let (port, pem): (u16, String) = serde_json::from_str(&line).expect("TLS fixture startup");
    let origin = format!("https://127.0.0.1:{port}");
    let request = ["http.request", "POST", &origin, "4000", "128", "fixture"].map(String::from);
    let origins = [origin];

    // First serve the very same valid leaf with the unmodified production trust store.
    let untrusted = Client::open(&origins).unwrap().call(&request);

    // Only this test client knows the disposable CA.
    let mut client = Client::open(&origins).unwrap();
    let runtime = Builder::new_current_thread().enable_all().build().unwrap();
    let transport = http_client()
        .add_root_certificate(reqwest::Certificate::from_pem(pem.as_bytes()).unwrap())
        .build()
        .unwrap();
    let transports = super::Transports {
        listed: Some(transport),
        open: None,
    };
    client.transport = Some((runtime, transports));
    let valid = client.call(&request);
    let mut named = request.to_vec();
    named.extend(["User-Agent", "Shop"].map(String::from));
    let named = client.call(&named);
    let rejected = ["wrong host", "expired", "future"].map(|case| (case, client.call(&request)));
    assert!(server.wait().unwrap().success(), "TLS fixture failed");
    assert_eq!(untrusted, Err("network"));
    // A request says who sends it, and a header of the caller wins.
    assert_eq!(&valid.unwrap()[..2], ["200", "KScript"]);
    assert_eq!(&named.unwrap()[..2], ["200", "Shop"]);
    for (case, result) in rejected {
        assert_eq!(result, Err("network"), "{case}");
    }
}
