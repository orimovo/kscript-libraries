//! `anyPublicOrigin` and `proxy`, against loopback listeners of the test.
use super::{Client, Later};
use crate::{lab, private::Secret, state::State};
use std::{
    io::{Read, Write},
    net::TcpListener,
    sync::mpsc::{Receiver, channel},
    thread,
    time::Duration,
};

/// A port that records the start of each connection and answers it with `reply`.
fn port(reply: &'static str) -> (u16, Receiver<Vec<u8>>) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let (send, seen) = channel();
    thread::spawn(move || {
        for mut stream in listener.incoming().flatten() {
            let mut data = vec![0; 4096];
            let count = stream.read(&mut data).unwrap_or(0);
            data.truncate(count);
            let _ = send.send(data);
            let _ = stream.write_all(reply.as_bytes());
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
    let (port, seen) = port("");
    let url = format!("https://localhost:{port}/");
    let mut client = Client::open(&[]).unwrap().any_public().unwrap();
    assert_eq!(get(&mut client, &url), Err("denied"));
    assert!(nothing(&seen));
}

#[test]
fn a_request_connects_to_the_address_that_was_checked() {
    let (port, seen) = port("");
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
    let (port, seen) = port("");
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
fn https_goes_through_the_proxy_with_its_sign_in() {
    let (port, seen) = port("HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n");
    let origins = ["https://api.example.invalid".to_owned()];
    let secret = Secret::Value("desk:pa:ss".to_owned());
    let mut client = Client::open(&origins)
        .unwrap()
        .through(&format!("http://127.0.0.1:{port}"), Some(secret))
        .unwrap();
    let url = "https://api.example.invalid/orders?id=7";
    assert_eq!(get(&mut client, url), Err("network"));
    let asked = seen.recv_timeout(Duration::from_secs(5)).unwrap();
    let asked = String::from_utf8(asked).unwrap();
    // Only the host and port: the path and query stay inside TLS.
    assert!(asked.starts_with("CONNECT api.example.invalid:443 HTTP/1.1\r\n"));
    assert!(!asked.contains("orders"));
    let sign_in = asked.lines().find_map(|line| {
        let (name, value) = line.split_once(": ")?;
        name.eq_ignore_ascii_case("proxy-authorization")
            .then_some(value)
    });
    assert_eq!(sign_in, Some("Basic ZGVzazpwYTpzcw=="));
    // An unlisted origin never reaches the proxy.
    assert_eq!(get(&mut client, "https://other.invalid/"), Err("denied"));
    assert!(nothing(&seen));
}

#[test]
fn this_machine_is_not_behind_the_proxy() {
    let (proxy, through) = port("");
    let (api, direct) = port("HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n");
    let origins = [format!("http://127.0.0.1:{api}")];
    let mut client = Client::open(&origins)
        .unwrap()
        .through(&format!("http://127.0.0.1:{proxy}"), None)
        .unwrap();
    assert_eq!(get(&mut client, &origins[0]), Ok(()));
    assert!(direct.recv_timeout(Duration::from_secs(5)).is_ok());
    assert!(nothing(&through));
}

#[test]
fn a_proxy_address_holds_no_more_than_a_host_and_port() {
    let through = |address: &str, secret: Option<&str>| {
        let secret = secret.map(|s| Secret::Value(s.to_owned()));
        let client = Client::open(&[]).unwrap();
        client.through(address, secret).map(drop)
    };
    assert_eq!(through("http://proxy.corp:3128", None), Ok(()));
    for address in [
        "proxy.corp:3128",
        "https://proxy.corp:3128",
        "socks5://proxy.corp:1080",
        "http://desk:secret@proxy.corp:3128",
        "http://proxy.corp:3128/path",
        "http://proxy.corp:3128/?a=1",
    ] {
        assert_eq!(through(address, None), Err("configuration"), "{address}");
    }
    // The sign-in is a name and a password.
    let bad = through("http://proxy.corp:3128", Some("nopassword"));
    assert_eq!(bad, Err("configuration"));
}

#[test]
fn a_proxy_and_any_public_origin_do_not_go_together() {
    let proxy = "http://127.0.0.1:3128";
    let client = Client::open(&[]).unwrap().any_public().unwrap();
    assert!(client.through(proxy, None).is_err());
    let client = Client::open(&[]).unwrap().through(proxy, None).unwrap();
    assert!(client.any_public().is_err());
}

#[test]
fn only_the_settings_file_turns_them_on_and_they_exclude_each_other() {
    let open = |settings: serde_json::Value| {
        let config: crate::Config = serde_json::from_value(settings).map_err(|_| "json")?;
        crate::Services::open(config).map(|services| {
            services
                .client
                .map(|client| (client.anywhere.is_some(), client.proxy.is_some()))
        })
    };
    let proxy = "http://127.0.0.1:3128";
    assert_eq!(open(serde_json::json!({})), Ok(None));
    assert_eq!(
        open(serde_json::json!({ "anyPublicOrigin": false })),
        Ok(None)
    );
    let any = serde_json::json!({ "anyPublicOrigin": true });
    assert_eq!(open(any), Ok(Some((true, false))));
    let through = serde_json::json!({ "proxy": proxy });
    assert_eq!(open(through), Ok(Some((false, true))));
    for wrong in [
        serde_json::json!({ "anyPublicOrigin": true, "proxy": proxy }),
        serde_json::json!({ "proxyAuthFile": "/run/secrets/PROXY" }),
    ] {
        assert_eq!(open(wrong.clone()), Err("configuration"), "{wrong}");
    }
    let null = serde_json::json!({ "anyPublicOrigin": null });
    assert_eq!(open(null), Err("json"));
}
