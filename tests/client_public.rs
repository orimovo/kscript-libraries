//! `anyPublicOrigin`, against loopback listeners of the test.
use super::{Client, Later};
use crate::{lab, state::State};
use std::{
    io::Read,
    net::TcpListener,
    sync::mpsc::{Receiver, channel},
    thread,
    time::Duration,
};

/// A port that records the start of each connection.
fn port() -> (u16, Receiver<Vec<u8>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let (send, seen) = channel();
    thread::spawn(move || {
        for mut stream in listener.incoming().flatten() {
            let mut data = vec![0; 4096];
            let count = stream.read(&mut data).unwrap_or(0);
            data.truncate(count);
            let _ = send.send(data);
        }
    });
    (port, seen)
}

fn get(client: &mut Client, url: &str) -> Result<(), &'static str> {
    let fields = ["http.request", "GET", url, "2000", "128", ""].map(str::to_owned);
    client.call(&fields).map(drop)
}

fn nothing(seen: &Receiver<Vec<u8>>) -> bool {
    seen.recv_timeout(Duration::from_millis(200)).is_err()
}

#[test]
fn an_unlisted_origin_is_refused_unless_the_settings_say_otherwise() {
    let client = Client::open(&[]).unwrap();
    for url in ["https://example.com/", "https://8.8.8.8/"] {
        assert_eq!(client.allowed(url).map(drop), Err("denied"), "{url}");
    }
}

#[test]
fn any_public_origin_is_https_to_public_addresses_only() {
    let listed = "http://127.0.0.1:4100".to_owned();
    let client = Client::open(std::slice::from_ref(&listed))
        .unwrap()
        .any_public()
        .unwrap();
    let open = |url: &str| client.allowed(url).map(|(_, open)| open);
    assert_eq!(open("http://127.0.0.1:4100/a"), Ok(false));
    assert_eq!(open("https://example.com/a"), Ok(true));
    assert_eq!(open("https://8.8.8.8:8443/a"), Ok(true));
    assert_eq!(open("https://[2606:4700:4700::1111]/"), Ok(true));
    for url in [
        "http://example.com/",
        "http://8.8.8.8/",
        "http://127.0.0.1:4101/",
        "https://127.0.0.1/",
        "https://10.1.2.3/",
        "https://192.168.0.1:8443/",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.100.100.200/",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://[fd00:ec2::254]/",
        "https://0.0.0.0/",
    ] {
        assert!(open(url).is_err(), "{url}");
    }
    // Other spellings of an address do not get past the check.
    for url in [
        "https://2130706433/",
        "https://127.1/",
        "https://0x7f000001/",
    ] {
        assert!(open(url).is_err(), "{url}");
    }
}

#[test]
fn a_name_with_a_local_address_is_refused_before_a_connection() {
    let (port, seen) = port();
    let url = format!("https://localhost:{port}/");
    let mut client = Client::open(&[]).unwrap().any_public().unwrap();
    assert_eq!(get(&mut client, &url), Err("denied"));
    assert!(nothing(&seen));
}

#[test]
fn a_request_connects_to_the_address_that_was_checked() {
    let (port, seen) = port();
    let url = format!("https://localhost:{port}/");
    let mut client = Client::open(&[]).unwrap().any_public().unwrap();
    // A check that lets loopback pass, so that this test needs no network.
    client.anywhere = Some(|_| true);
    // The listener speaks no TLS, so the request fails after it connected.
    assert_eq!(get(&mut client, &url), Err("network"));
    let hello = seen.recv_timeout(Duration::from_secs(5)).unwrap();
    assert_eq!(hello.first(), Some(&22), "a TLS handshake");
}

#[test]
fn a_request_for_later_is_checked_the_same_way() {
    let (port, seen) = port();
    let url = format!("https://localhost:{port}/");
    let client = Client::open(&[]).unwrap().any_public().unwrap();
    let dir = lab::folder("public");
    let mut later = Later::new(State::new(dir.join("state.sqlite")));
    let fields = ["http.start", "GET", &url, "2000", "128", ""].map(str::to_owned);
    let (values, _) = later.start(&client, &fields, vec![]).unwrap();
    let wait = ["http.wait", &values[1], "4000"].map(str::to_owned);
    assert_eq!(later.wait(&wait, None).map(drop), Err("denied"));
    assert!(nothing(&seen));
}

#[test]
fn only_the_settings_file_turns_it_on() {
    let open = |settings: serde_json::Value| {
        let config: crate::Config = serde_json::from_value(settings).map_err(|_| "json")?;
        crate::Services::open(config)
            .map(|services| services.client.map(|client| client.anywhere.is_some()))
    };
    assert_eq!(open(serde_json::json!({})), Ok(None));
    let off = serde_json::json!({ "anyPublicOrigin": false });
    assert_eq!(open(off), Ok(None));
    let on = serde_json::json!({ "anyPublicOrigin": true });
    assert_eq!(open(on), Ok(Some(true)));
    let null = serde_json::json!({ "anyPublicOrigin": null });
    assert_eq!(open(null), Err("json"));
}
