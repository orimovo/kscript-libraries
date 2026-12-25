//! What happens when a person opens a packaged app.
use crate::{Program, run, serve};
use kscript_desktop::{
    app::{self, App, Here, Places, SYSTEM, Stopped},
    desk::Desk,
    note, wire,
};
use std::{
    ffi::OsString,
    fs,
    io::{Read, Write},
    path::Path,
    process::{Child, Command, Stdio},
    sync::Arc,
    thread::{self, JoinHandle},
};

/// How much a person sees of what the script said last.
const KEPT: usize = 8 * 1024;

pub fn start() {
    let words: Vec<OsString> = std::env::args_os().skip(1).collect();
    if let Err(stopped) = open(&words) {
        eprintln!("{}\n{}", stopped.title, stopped.text);
        tell(&stopped);
        std::process::exit(1);
    }
}

fn open(words: &[OsString]) -> Result<(), Stopped> {
    let failed =
        |error: std::io::Error| Stopped::new("This app could not start", error.to_string());
    let exe = std::env::current_exe()
        .and_then(fs::canonicalize)
        .map_err(failed)?;
    let here = Here::find(&exe)?;
    // One word of its own. With more, all of them are the script's.
    if let [word] = words {
        match word.to_str() {
            Some("--about") => {
                println!("{}", note::lines(&here.app).join("\n"));
                return Ok(());
            }
            Some(change @ ("--add-launcher" | "--remove-launcher")) if SYSTEM == "linux" => {
                return launcher(&here.app, &exe, change == "--add-launcher").map_err(failed);
            }
            _ => {}
        }
    }
    let script = here.checked()?;
    let name = here.app.name.clone();
    let lost = || {
        Stopped::new(
            format!("{name} could not start"),
            "Your home folder was not found.",
        )
    };
    let places = Places::of(&here.app.id).ok_or_else(lost)?;
    let flags = here.prepare(&places)?;
    let mut command = Command::new(script);
    command
        .args(flags)
        // Nothing after this can be a right.
        .arg("--")
        .args(words)
        .current_dir(&places.data)
        .env("KSCRIPT_STDIN", "frames")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(app::HIDDEN);
    }
    let mut child = command
        .spawn()
        .map_err(|error| Stopped::new(format!("{name} could not start"), error.to_string()))?;
    let program = Arc::new(Program {
        icon: here
            .icon()
            .and_then(|bytes| eframe::icon_data::from_png_bytes(&bytes).ok())
            .map(Arc::new),
        app: Some(here.app),
        ..Program::default()
    });
    let said = said(&mut child);
    let (Some(input), Some(output)) = (child.stdout.take(), child.stdin.take()) else {
        return Ok(());
    };
    *program
        .script
        .lock()
        .unwrap_or_else(|broken| broken.into_inner()) = Some(child);
    let desk = Desk::default();
    let shared = desk.clone();
    let opened = serve(&desk, input, output, move || shared.end());
    run(&desk, &opened, &program);
    let failed = program.last().is_some_and(|status| !status.success());
    if !failed {
        return Ok(());
    }
    let text = said.and_then(|said| said.join().ok()).unwrap_or_default();
    let text = match text.trim() {
        "" => "It ended with an error and did not say why.",
        text => text,
    };
    Err(Stopped::new(format!("{name} stopped"), text))
}

/// Keeps the end of what the script says, which is where an error stands.
fn said(child: &mut Child) -> Option<JoinHandle<String>> {
    let mut from = child.stderr.take()?;
    Some(thread::spawn(move || {
        let mut kept = vec![];
        let mut part = [0; 4096];
        while let Ok(count @ 1..) = from.read(&mut part) {
            let _ = std::io::stderr().write_all(&part[..count]);
            kept.extend_from_slice(&part[..count]);
            let more = kept.len().saturating_sub(KEPT);
            kept.drain(..more);
        }
        String::from_utf8_lossy(&kept)
            .trim_start_matches('\u{FFFD}')
            .into()
    }))
}

/// Shows why the app stopped. This program is the script of that window.
fn tell(stopped: &Stopped) {
    let desk = Desk::default();
    let (Ok((asks, mut asked)), Ok((mut answered, answers))) = (std::io::pipe(), std::io::pipe())
    else {
        return;
    };
    let shared = desk.clone();
    let opened = serve(&desk, asks, answers, move || shared.end());
    let window = note::stopped(&stopped.title, &stopped.text);
    let copied = format!("{}\n{}", stopped.title, stopped.text);
    let context = desk.clone();
    thread::spawn(move || {
        let mut ask = |fields: &[&str]| -> Option<Vec<String>> {
            wire::ask(&mut asked, fields).ok()?;
            let reply = wire::read(&mut answered)?.fields;
            let (code, values) = reply.split_first()?;
            code.is_empty().then(|| values.to_vec())
        };
        ask(&["window.open", &window])?;
        loop {
            let event = ask(&["window.next"])?;
            let event: serde_json::Value = serde_json::from_str(event.first()?).ok()?;
            if event["kind"] == "closed" {
                return Some(());
            }
            let pressed = event["path"]
                .as_array()
                .and_then(|path| path.last()?["key"].as_str());
            match pressed {
                Some("Close") => {
                    ask(&["window.close"])?;
                    return Some(());
                }
                Some("Copy") => {
                    if let Some(context) = &context.lock().context {
                        context.copy_text(copied.clone());
                    }
                }
                _ => {}
            }
        }
    });
    let shown = run(&desk, &opened, &Arc::default());
    // Without OpenGL, as over some remote desktops, only the system has windows.
    #[cfg(windows)]
    if !shown {
        plain(&stopped.title, &stopped.text);
    }
    #[cfg(not(windows))]
    let _ = shown;
}

/// The message window of the system, which needs nothing from this program.
#[cfg(windows)]
#[allow(unsafe_code)]
fn plain(title: &str, text: &str) {
    #[link(name = "user32")]
    unsafe extern "system" {
        fn MessageBoxW(owner: isize, text: *const u16, title: *const u16, kind: u32) -> i32;
    }
    let wide = |text: &str| text.encode_utf16().chain([0]).collect::<Vec<u16>>();
    let (title, text) = (wide(title), wide(text));
    const ERROR_ICON: u32 = 0x10;
    // SAFETY: both texts end in a zero and live until the call returns.
    unsafe { MessageBoxW(0, text.as_ptr(), title.as_ptr(), ERROR_ICON) };
}

/// Puts the app into the menu of a Linux desktop, or takes it out.
fn launcher(app: &App, exe: &Path, add: bool) -> std::io::Result<()> {
    let folder =
        Places::of(&app.id).and_then(|places| Some(places.data.parent()?.join("applications")));
    let folder = folder.ok_or(std::io::ErrorKind::NotFound)?;
    let path = folder.join(format!("{}.desktop", app.id));
    if add {
        fs::create_dir_all(&folder)?;
        fs::write(&path, app::launcher(app, exe.parent())?)?;
    } else if path.exists() {
        fs::remove_file(&path)?;
    }
    println!("{}", path.display());
    Ok(())
}
