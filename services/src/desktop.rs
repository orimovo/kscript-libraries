//! Short, synchronous native dialogs. Only operator configuration selects a
//! display. Neither the application nor the caller selects an executable.
use crate::Reply;
use serde::Deserialize;
use std::{
    io::Write,
    path::Path,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

#[derive(Deserialize)]
#[serde(tag = "backend", rename_all = "lowercase", deny_unknown_fields)]
pub enum Desktop {
    X11 { display: String, xauthority: String },
    Wayland { socket: String },
}

struct Dialog {
    confirm: bool,
    text: String,
    seconds: u64,
}

impl Dialog {
    fn parse(args: &[String]) -> Result<Self, &'static str> {
        let [op, title, message, timeout] = args else {
            return Err("input");
        };
        let confirm = match op.as_str() {
            "desktop.alert" => false,
            "desktop.confirm" => true,
            _ => return Err("input"),
        };
        if title.len() > 128 || message.len() > 2048 {
            return Err("limit");
        }
        if title.trim().is_empty()
            || message.trim().is_empty()
            || title.chars().any(char::is_control)
            || message.chars().any(|c| c.is_control() && c != '\n')
            || !matches!(timeout.as_str(), "1" | "2" | "3" | "4")
        {
            return Err("input");
        }
        Ok(Self {
            confirm,
            text: format!("{title}\n\n{message}"),
            seconds: timeout.parse().map_err(|_| "input")?,
        })
    }
}

impl Desktop {
    fn command(&self, dialog: &Dialog) -> Result<Command, &'static str> {
        let mut command = match self {
            Self::X11 {
                display,
                xauthority,
            } => {
                let number = display.strip_prefix(':').ok_or("configuration")?;
                if number.is_empty()
                    || number.len() > 5
                    || !number.bytes().all(|b| b.is_ascii_digit())
                    || !Path::new(xauthority).is_absolute()
                {
                    return Err("configuration");
                }
                // xmessage parses X toolkit options anywhere on its command
                // line. Read *all* display text from a bounded private pipe.
                let mut cmd = Command::new("/usr/bin/xmessage");
                cmd.env_clear()
                    .env("DISPLAY", display)
                    .env("XAUTHORITY", xauthority)
                    .args(["-center", "-title", "KScript", "-timeout"])
                    .arg(dialog.seconds.to_string())
                    .arg("-buttons")
                    .arg(if dialog.confirm {
                        "Cancel:101,OK:100"
                    } else {
                        "OK:100"
                    })
                    .args(["-file", "-"])
                    .stdin(Stdio::piped());
                cmd
            }
            Self::Wayland { socket } => {
                let path = Path::new(socket);
                if !path.is_absolute() || path.file_name().is_none() {
                    return Err("configuration");
                }
                let mut cmd = Command::new("/usr/bin/zenity");
                cmd.env_clear()
                    .env("GDK_BACKEND", "wayland")
                    .env("XDG_RUNTIME_DIR", path.parent().ok_or("configuration")?)
                    .env("WAYLAND_DISPLAY", socket)
                    .arg(if dialog.confirm {
                        "--question"
                    } else {
                        "--info"
                    })
                    .args(["--title=KScript", "--no-markup"])
                    .arg(format!("--timeout={}", dialog.seconds))
                    .arg(format!("--text={}", dialog.text))
                    .stdin(Stdio::null());
                if dialog.confirm {
                    cmd.arg("--default-cancel");
                }
                cmd
            }
        };
        command
            .current_dir("/")
            .env("LANG", "C.UTF-8")
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        Ok(command)
    }

    fn answer(&self, status: Option<i32>) -> Reply {
        let answer = match (self, status) {
            (Self::X11 { .. }, Some(100)) | (Self::Wayland { .. }, Some(0)) => "accepted",
            (Self::X11 { .. }, Some(101)) | (Self::Wayland { .. }, Some(1)) => "cancelled",
            (Self::X11 { .. }, Some(0)) | (Self::Wayland { .. }, Some(5)) => "timeout",
            _ => return Err("unavailable"),
        };
        Ok(vec![answer.to_owned()])
    }

    pub fn call(&self, args: &[String]) -> Reply {
        let dialog = Dialog::parse(args)?;
        if !cfg!(target_os = "linux") {
            return Err("unavailable");
        }
        // Leave margin for framing and process teardown inside the host's
        // five second call budget, even if a display server is unresponsive.
        let deadline = Instant::now() + Duration::from_millis(dialog.seconds * 1000 + 300);
        let mut child = self.command(&dialog)?.spawn().map_err(|_| "unavailable")?;
        let result = (|| {
            if let Some(mut input) = child.stdin.take() {
                // The entire payload fits in one Linux pipe buffer.
                input
                    .write_all(dialog.text.as_bytes())
                    .map_err(|_| "unavailable")?;
            }
            loop {
                if let Some(status) = child.try_wait().map_err(|_| "unavailable")? {
                    return self.answer(status.code());
                }
                let remaining = deadline
                    .checked_duration_since(Instant::now())
                    .ok_or("timeout")?;
                thread::sleep(remaining.min(Duration::from_millis(10)));
            }
        })();
        if result.is_err() {
            let _ = child.kill();
            let _ = child.wait();
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> Vec<String> {
        [
            "desktop.confirm",
            "-xrm",
            "--file=/etc/passwd\n<big>雪</big> $(id) ' \" \\",
            "4",
        ]
        .map(String::from)
        .to_vec()
    }

    #[test]
    fn raw_fields_are_bounded_and_checked() {
        for (slot, value) in [
            (0, "desktop.exec"),
            (1, "\n"),
            (1, "bad\0title"),
            (2, ""),
            (2, "x\r"),
            (3, "0"),
            (3, "5"),
            (3, "01"),
            (3, "--help"),
        ] {
            let mut args = request();
            args[slot] = value.into();
            assert!(matches!(Dialog::parse(&args), Err("input")));
        }
        let mut args = request();
        args[2] = "雪".repeat(683);
        assert!(matches!(Dialog::parse(&args), Err("limit")));
        args.push("extra".into());
        assert!(matches!(Dialog::parse(&args), Err("input")));
    }

    #[cfg(unix)]
    #[test]
    fn dialog_text_is_never_an_option_or_script() {
        let dialog = Dialog::parse(&request()).unwrap();
        let x11 = Desktop::X11 {
            display: ":42".into(),
            xauthority: "/home/user/auth".into(),
        };
        let x = x11.command(&dialog).unwrap();
        assert_eq!(x.get_program(), "/usr/bin/xmessage");
        assert!(x.get_args().eq([
            "-center",
            "-title",
            "KScript",
            "-timeout",
            "4",
            "-buttons",
            "Cancel:101,OK:100",
            "-file",
            "-"
        ]));
        assert_eq!(dialog.text, format!("-xrm\n\n{}", request()[2]));
        assert_eq!(x11.answer(Some(100)).unwrap(), ["accepted"]);
        assert_eq!(x11.answer(Some(101)).unwrap(), ["cancelled"]);
        assert_eq!(x11.answer(Some(0)).unwrap(), ["timeout"]);
        assert_eq!(x11.answer(None), Err("unavailable"));

        let wayland = Desktop::Wayland {
            socket: "/run/user/1000/wayland-0".into(),
        };
        let z = wayland.command(&dialog).unwrap();
        assert_eq!(z.get_program(), "/usr/bin/zenity");
        assert!(z.get_args().eq([
            "--question",
            "--title=KScript",
            "--no-markup",
            "--timeout=4",
            &format!("--text={}", dialog.text),
            "--default-cancel"
        ]));
        assert_eq!(wayland.answer(Some(1)).unwrap(), ["cancelled"]);
        assert_eq!(wayland.answer(Some(5)).unwrap(), ["timeout"]);
        assert_eq!(wayland.answer(Some(255)), Err("unavailable"));
    }

    #[test]
    fn configuration_rejects_ambient_or_remote_displays() {
        let dialog = Dialog::parse(&request()).unwrap();
        for bad in [
            r#"{"backend":"x11","display":"remote:0","xauthority":"/dev/null"}"#,
            r#"{"backend":"x11","display":":0","xauthority":"relative"}"#,
            r#"{"backend":"wayland","socket":"relative"}"#,
        ] {
            let desktop: Desktop = serde_json::from_str(bad).unwrap();
            assert!(matches!(desktop.command(&dialog), Err("configuration")));
        }
        let extra = r#"{"backend":"wayland","socket":"/tmp/s","program":"sh"}"#;
        assert!(serde_json::from_str::<Desktop>(extra).is_err());
    }
}
