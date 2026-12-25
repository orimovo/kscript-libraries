//! Reaching a file of the project as `build.files` of kscript-lang does (`Place`
//! in src/system.rs and src/built_files.rs there). The project folder is held
//! and every file is reached from it, folder by folder, never through a link. A
//! file is taken only when what is open is what was looked at. It stops what was
//! measured; it is not a proof for every change.
use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::Arc,
};

/// How files and folders are opened, in the numbers of each system. Nothing here
/// follows a link, and nothing waits, as opening a pipe does for its other end.
#[cfg(target_os = "linux")]
mod flags {
    const ARM: bool = cfg!(any(target_arch = "aarch64", target_arch = "arm"));
    const NO_LINK: i32 = if ARM { 0o100_000 } else { 0o400_000 };
    pub const FILE: i32 = NO_LINK | 0o4000;
    /// Only to start from, so a folder that may not be listed is one too.
    pub const FOLDER: i32 = NO_LINK | if ARM { 0o40_000 } else { 0o200_000 } | 0o10_000_000;
    /// A pipe or a socket, and a link, where the check saw a file.
    pub const OTHER: [i32; 2] = [6, 40];
}

#[cfg(all(unix, not(target_os = "linux")))]
mod flags {
    pub const FILE: i32 = 0x104;
    pub const FOLDER: i32 = 0x4010_0100;
    pub const OTHER: [i32; 3] = [6, 62, 102];
}

/// Why a file is not taken.
#[derive(Debug)]
pub enum Stop {
    /// A link, a second name, or it cannot be looked at.
    Link,
    /// It is not what was looked at any more.
    Changed,
    Read,
}

/// A name in the project. The folder it is in stays open and the path starts
/// there, so a folder on the way that is swapped for a link after its check
/// leads nowhere else. Windows holds none, and asks the open file where it is.
#[derive(Clone)]
pub struct Place {
    path: PathBuf,
    folder: Option<Arc<fs::File>>,
}

impl std::ops::Deref for Place {
    type Target = Path;
    fn deref(&self) -> &Path {
        &self.path
    }
}

impl Place {
    pub fn new(path: PathBuf) -> Self {
        Self { path, folder: None }
    }

    /// A name in this folder.
    pub fn below(&self, name: impl AsRef<Path>) -> Self {
        let (path, folder) = (self.path.join(name), self.folder.clone());
        Self { path, folder }
    }

    /// Goes into a folder and holds it, so that what is below does not go by
    /// its name. The look by number that this needs can fail while the name
    /// changes, and then the name is all there is: so it is asked more than once.
    pub fn enter(&mut self) -> Result<(), Stop> {
        let mut held = self.clone();
        for _ in 0..5 {
            held = self.clone();
            held.hold()?;
            if held.path != self.path {
                break;
            }
        }
        *self = held;
        Ok(())
    }

    /// Opens the folder with this name, never a link.
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    fn hold(&mut self) -> Result<(), Stop> {
        use std::os::unix::fs::OpenOptionsExt;
        let mut options = fs::OpenOptions::new();
        options.read(true).custom_flags(flags::FOLDER);
        let folder = options.open(&self.path).map_err(|_| Stop::Link)?;
        let meta = folder.metadata().map_err(|_| Stop::Link)?;
        let is = |now: io::Result<fs::Metadata>| now.is_ok_and(|now| same(&now, &meta));
        #[cfg(target_os = "linux")]
        let path = {
            use std::os::fd::AsRawFd;
            format!("/proc/self/fd/{}", folder.as_raw_fd())
        };
        #[cfg(target_os = "macos")]
        let path = {
            use std::os::unix::fs::MetadataExt;
            format!("/.vol/{}/{}", meta.dev(), meta.ino())
        };
        if is(fs::metadata(&path)) {
            self.path = path.into();
            self.folder = Some(Arc::new(folder));
            return Ok(());
        }
        // Without /proc, and on some disks, there is only the name.
        is(self.path.symlink_metadata())
            .then_some(())
            .ok_or(Stop::Link)
    }

    #[cfg(not(any(target_os = "linux", target_os = "macos")))]
    fn hold(&mut self) -> Result<(), Stop> {
        Ok(())
    }
}

#[cfg(unix)]
fn same(one: &fs::Metadata, other: &fs::Metadata) -> bool {
    use std::os::unix::fs::MetadataExt;
    (one.dev(), one.ino()) == (other.dev(), other.ino())
}

#[cfg(windows)]
fn reparse(meta: &fs::Metadata) -> bool {
    std::os::windows::fs::MetadataExt::file_attributes(meta) & 0x400 != 0
}

/// What is at a name itself, which is never a link.
pub fn look(at: &Place) -> Result<fs::Metadata, Stop> {
    let meta = fs::symlink_metadata(&**at).map_err(|_| Stop::Link)?;
    #[cfg(windows)]
    if reparse(&meta) {
        return Err(Stop::Link);
    }
    if meta.is_symlink() {
        return Err(Stop::Link);
    }
    Ok(meta)
}

/// Which file it is, how many names it has, and when they or its bytes last
/// changed (ctime).
#[cfg(unix)]
#[derive(PartialEq)]
pub struct State {
    file: (u64, u64),
    names: u64,
    changed: (i64, i64),
}

#[cfg(unix)]
pub fn state(file: &fs::Metadata) -> State {
    use std::os::unix::fs::MetadataExt;
    State {
        file: (file.dev(), file.ino()),
        names: file.nlink(),
        changed: (file.ctime(), file.ctime_nsec()),
    }
}

/// Opens the file that was looked at, with one name. `named` is its listed path
/// below the real folder of the project.
pub fn open(at: &Place, named: &Path, seen: &fs::Metadata) -> Result<fs::File, Stop> {
    // A second name can be outside the project.
    #[cfg(unix)]
    if state(seen).names != 1 {
        return Err(Stop::Link);
    }
    #[cfg(not(unix))]
    let _ = seen;
    let mut options = fs::OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::custom_flags(&mut options, flags::FILE);
    // Nothing takes the name away from a file that is open like this. A link is
    // opened itself, and found out below.
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const SHARE_READ_WRITE: u32 = 3;
        options.share_mode(SHARE_READ_WRITE).custom_flags(0x20_0000);
    }
    let file = options.open(&**at).map_err(|error| {
        #[cfg(unix)]
        let other = error.raw_os_error();
        #[cfg(unix)]
        let other = other.is_some_and(|code| flags::OTHER.contains(&code));
        #[cfg(not(unix))]
        let other = false;
        if other || error.kind() == io::ErrorKind::NotFound {
            Stop::Changed
        } else {
            Stop::Read
        }
    })?;
    let meta = file.metadata().map_err(|_| Stop::Read)?;
    #[cfg(windows)]
    if reparse(&meta) {
        return Err(Stop::Changed);
    }
    // The file that was looked at, and nothing about it has changed since.
    #[cfg(unix)]
    {
        let now = at.symlink_metadata().map_err(|_| Stop::Changed)?;
        if state(&meta) != state(seen) || state(&now) != state(seen) {
            return Err(Stop::Changed);
        }
    }
    if !meta.is_file() {
        return Err(Stop::Changed);
    }
    #[cfg(test)]
    super::OPEN.get()(named);
    // Asked of what is open and read below, never of a name: it has one name,
    // and that is the listed one inside the project.
    #[cfg(windows)]
    if super::links::links(&file) != Some(1) || super::links::path(&file).as_deref() != Some(named)
    {
        return Err(Stop::Link);
    }
    // Where a folder cannot be held there is only its name.
    if !fs::canonicalize(named).is_ok_and(|real| real == named) {
        return Err(Stop::Link);
    }
    Ok(file)
}

/// Whether the file is still as it was seen, asked after its last byte.
#[cfg(unix)]
pub fn unchanged(file: &fs::File, seen: &fs::Metadata) -> bool {
    file.metadata().is_ok_and(|now| state(&now) == state(seen))
}

#[cfg(windows)]
pub fn unchanged(_: &fs::File, _: &fs::Metadata) -> bool {
    true
}

/// Looks at a file by its name once more, from the held project folder. While a
/// name goes, the system can count one name fewer before the name is gone, and
/// then every answer above agrees.
#[cfg(unix)]
pub fn still(project: &Place, name: &str, then: &State) -> bool {
    let mut at = project.clone();
    let mut parts = name.split('/').peekable();
    while let Some(part) = parts.next() {
        at = at.below(part);
        if parts.peek().is_some() && at.enter().is_err() {
            return false;
        }
    }
    look(&at).is_ok_and(|now| state(&now) == *then)
}
