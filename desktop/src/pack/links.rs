//! How many names an open file has and where it is, on Windows. Rust's standard
//! library has no stable call that asks an open file either of these. The code is
//! that of meter/src/links.rs in kscript-lang; tests/app_files.py compares them.
use std::{
    ffi::OsString,
    fs::File,
    os::windows::{ffi::OsStringExt, io::AsRawHandle},
    path::PathBuf,
};

/// `BY_HANDLE_FILE_INFORMATION`: attributes, three times of two numbers each,
/// volume, size in two, links and index in two. All have 32 bits.
type Information = [u32; 13];
const LINKS: usize = 10;

unsafe extern "system" {
    fn GetFileInformationByHandle(file: *mut std::ffi::c_void, to: *mut Information) -> i32;
    fn GetFinalPathNameByHandleW(
        file: *mut std::ffi::c_void,
        to: *mut u16,
        room: u32,
        form: u32,
    ) -> u32;
}

/// The longest path of Windows, with the number that ends it.
const ROOM: u32 = 32_768;

/// The path that the system has for the open file, in the form of
/// `std::fs::canonicalize`. `None` when the system does not say.
pub fn path(file: &File) -> Option<PathBuf> {
    let mut to = vec![0_u16; ROOM as usize];
    // SAFETY: `file` is borrowed, so its handle stays open during the call.
    // The call writes at most `ROOM` numbers of 16 bits, which is what `to`
    // holds, and keeps no pointer to it. Form 0 is the path with a drive letter.
    let length =
        unsafe { GetFinalPathNameByHandleW(file.as_raw_handle(), to.as_mut_ptr(), ROOM, 0) };
    // 0 is a failure. `ROOM` or more says that the path did not fit.
    (1..ROOM)
        .contains(&length)
        .then(|| OsString::from_wide(&to[..length as usize]).into())
}

/// `None` when the system does not say.
pub fn links(file: &File) -> Option<u32> {
    let mut information: Information = [0; 13];
    // SAFETY: `file` is borrowed, so its handle stays open during the call.
    // The call writes one structure of 13 numbers of 32 bits without gaps, which
    // `information` has room and alignment for, and keeps no pointer to it.
    let done = unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut information) };
    (done != 0).then_some(information[LINKS])
}
