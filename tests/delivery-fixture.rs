// A disposable stand-in for the granted executable. It records Compose JSON
// only after validating argument boundaries and the selected environment.
use std::{
    env, fs,
    io::{self, Read},
};

fn main() {
    let args = env::args().skip(1).collect::<Vec<_>>();
    assert_eq!(
        args,
        [
            "compose",
            "--project-name",
            "stage",
            "--file",
            "-",
            "up",
            "--detach",
            "--no-build",
            "--wait"
        ]
    );
    assert!(env::var_os("NEVER_PASS").is_none());
    let key = env::var("APP_KEY").unwrap();
    assert_eq!(key, "fixture secret");
    let mut json = String::new();
    io::stdin().read_to_string(&mut json).unwrap();
    fs::write("received.json", json).unwrap();
    // The command host must suppress both of these.
    println!("{key}");
    eprintln!("{key}");
    if std::path::Path::new("fail").exists() {
        std::process::exit(7);
    }
}
