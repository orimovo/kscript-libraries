use super::*;
use std::io::{PipeReader, PipeWriter, pipe};
use std::net::{TcpListener, TcpStream};
use std::time::Duration;

/// How long a step may take before it counts as waiting on a store.
const SOON: Duration = Duration::from_secs(5);

fn send(input: &mut PipeWriter, field: &str) {
    let mut data = (field.len() as u32).to_le_bytes().to_vec();
    data.extend(field.as_bytes());
    input.write_all(&(data.len() as u32).to_le_bytes()).unwrap();
    input.write_all(&data).unwrap();
}

/// The error code and the values of the next reply.
fn reply(output: &mut PipeReader) -> Vec<String> {
    wire::read(output).unwrap().unwrap().0
}

fn started(
    config: Config,
) -> (
    PipeWriter,
    PipeReader,
    mpsc::Receiver<Result<(), &'static str>>,
) {
    let (input, to_provider) = pipe().unwrap();
    let (from_provider, output) = pipe().unwrap();
    let (end, ended) = mpsc::channel();
    thread::spawn(move || {
        let _ = end.send(start(input, output, config));
    });
    (to_provider, from_provider, ended)
}

/// A server that takes a connection and never says anything.
fn silent() -> (TcpListener, String) {
    let server = TcpListener::bind("127.0.0.1:0").unwrap();
    server.set_nonblocking(true).unwrap();
    let port = server.local_addr().unwrap().port();
    (server, format!("postgres://app@127.0.0.1:{port}/app"))
}

fn connection(server: &TcpListener, wait: Duration) -> Option<TcpStream> {
    let until = Instant::now() + wait;
    loop {
        match server.accept() {
            Ok((stream, _)) => return Some(stream),
            Err(_) if Instant::now() < until => thread::sleep(Duration::from_millis(10)),
            Err(_) => return None,
        }
    }
}

#[test]
fn a_store_is_connected_after_the_first_frame() {
    let (server, url) = silent();
    let folder =
        std::env::temp_dir().join(format!("kscript-services-start-{}", std::process::id()));
    std::fs::create_dir_all(&folder).unwrap();
    let identity = folder.canonicalize().unwrap().join("accounts.sqlite");
    let (mut input, mut output, ended) = started(Config {
        database: Some(url),
        identity: Some(identity.display().to_string()),
        password_minimum: Some(8),
        ..Config::default()
    });
    assert!(connection(&server, Duration::from_millis(300)).is_none());
    let asked = Instant::now();
    send(&mut input, "features");
    let said = reply(&mut output);
    assert!(asked.elapsed() < SOON);
    assert_eq!(said[0], "");
    assert!(
        said.iter().any(|value| value.starts_with("say:")),
        "{said:?}"
    );
    // Now it connects, and a store that fails still ends the provider.
    let stream = connection(&server, SOON).expect("no connection");
    drop((stream, server));
    assert!(ended.recv_timeout(SOON * 3).unwrap().is_err());
    let _ = std::fs::remove_dir_all(folder);
}

#[test]
fn a_first_frame_that_needs_the_stores_is_kept() {
    let (mut input, mut output, ended) = started(Config::default());
    send(&mut input, "no.such");
    send(&mut input, "features");
    assert_ne!(reply(&mut output)[0], "");
    assert_eq!(reply(&mut output)[0], "");
    drop(input);
    assert_eq!(ended.recv_timeout(SOON).unwrap(), Ok(()));
}

#[test]
fn a_store_that_cannot_be_opened_fails_also_without_a_frame() {
    let (server, url) = silent();
    drop(server);
    let (input, _output, ended) = started(Config {
        database: Some(url),
        ..Config::default()
    });
    drop(input);
    assert!(ended.recv_timeout(SOON * 3).unwrap().is_err());
}

#[test]
fn without_settings_every_request_is_told_why() {
    let folder =
        std::env::temp_dir().join(format!("kscript-services-unready-{}", std::process::id()));
    let _ = fs::remove_dir_all(&folder);
    fs::create_dir_all(&folder).unwrap();
    let file = folder.join("kscript-services.json");
    let (input, mut to_provider) = pipe().unwrap();
    let (mut from_provider, output) = pipe().unwrap();
    let path = file.clone();
    let served = thread::spawn(move || refuse(input, output, &path));
    send(&mut to_provider, "features");
    assert_eq!(reply(&mut from_provider)[0], "");
    for operation in ["sql.query", "redis.ping", "done"] {
        send(&mut to_provider, operation);
        assert_eq!(reply(&mut from_provider), ["settings_missing"]);
    }
    fs::write(&file, "{}").unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        send(&mut to_provider, "sql.query");
        assert_eq!(reply(&mut from_provider), ["settings_open"]);
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
    }
    // The mistake is gone: it ends, so that the host starts one that reads the file.
    send(&mut to_provider, "sql.query");
    assert_eq!(served.join().unwrap(), Ok(()));
    assert_eq!(from_provider.read(&mut [0]).unwrap(), 0);
    fs::remove_dir_all(folder).unwrap();
}
