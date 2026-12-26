//! `logDatabaseErrors`: what the driver said about a request that failed, in a
//! file of this provider. Off unless the settings turn it on. Nothing of it
//! reaches the program. The text can quote rows and values.
use super::Result;
use crate::state::now_ms;
use std::{
    fs::{self, File, OpenOptions},
    io::{ErrorKind, Write},
    path::PathBuf,
};

/// A file of this size starts again.
const FULL: u64 = 1 << 20;

pub struct Log(PathBuf);

impl Log {
    /// Fails at the start, when a person still looks, if the file cannot be
    /// used.
    pub fn open(path: PathBuf) -> Result<Self> {
        let log = Self(path);
        log.file().ok_or("configuration")?;
        Ok(log)
    }

    /// The file, only if it is a plain one that nobody else can open.
    fn file(&self) -> Option<File> {
        let mut options = OpenOptions::new();
        options.create(true).append(true);
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        match fs::symlink_metadata(&self.0) {
            Ok(meta) => {
                if !meta.is_file() {
                    return None;
                }
                #[cfg(unix)]
                {
                    use std::os::unix::fs::MetadataExt;
                    if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
                        return None;
                    }
                }
                #[cfg(windows)]
                {
                    use std::os::windows::fs::MetadataExt;
                    if meta.file_attributes() & 0x400 != 0 {
                        return None;
                    }
                }
                if meta.len() >= FULL {
                    options.append(false).write(true).truncate(true);
                }
            }
            Err(e) if e.kind() == ErrorKind::NotFound => (),
            Err(_) => return None,
        }
        options.open(&self.0).ok()
    }

    /// One line. A log that cannot be written fails no request.
    pub(super) fn add(&self, op: &str, said: &str) {
        let now = now_ms();
        let line = format!("{}.{:03} {op} {said}\n", now / 1000, now % 1000);
        if let Some(mut file) = self.file() {
            let _ = file.write_all(line.as_bytes());
        }
    }
}
