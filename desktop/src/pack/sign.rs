//! Signs programs for macOS with no identity, as Apple's linker does. Without
//! that an Apple Silicon Mac starts nothing. It names nobody, and it works on
//! every system, so that an app for macOS can be built anywhere.
use super::escaped;
use crate::app::App;
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

const PAGE: usize = 4096;
const HASH: usize = 32;
const SEGMENT: u32 = 0x19;
const SIGNATURE: u32 = 0x1D;

type Result<T> = std::result::Result<T, String>;

/// What the signature of a bundle also covers.
pub struct Seal {
    info: Vec<u8>,
    resources: Vec<u8>,
}

fn broken() -> String {
    "The program for macOS is not one that can be signed".into()
}

struct File(Vec<u8>);

impl File {
    fn part<const N: usize>(&self, at: usize) -> Result<[u8; N]> {
        let bytes = self.0.get(at..at + N).and_then(|b| b.try_into().ok());
        bytes.ok_or_else(broken)
    }
    fn u32(&self, at: usize) -> Result<u32> {
        self.part(at).map(u32::from_le_bytes)
    }
    fn u64(&self, at: usize) -> Result<u64> {
        self.part(at).map(u64::from_le_bytes)
    }
    fn put(&mut self, at: usize, bytes: &[u8]) {
        self.0[at..at + bytes.len()].copy_from_slice(bytes);
    }
}

struct Commands {
    text: usize,
    linkedit: usize,
    signature: Option<usize>,
    end: usize,
    count: u32,
    /// Where the first section starts, which is as far as the commands can go.
    first: usize,
}

fn commands(file: &File) -> Result<Commands> {
    if file.u32(0)? != 0xFEED_FACF {
        return Err(broken());
    }
    let (count, mut at) = (file.u32(16)?, 32);
    let (mut text, mut linkedit, mut signature, mut first) = (None, None, None, usize::MAX);
    for _ in 0..count {
        let size = file.u32(at + 4)? as usize;
        match file.u32(at)? {
            SEGMENT => {
                match &file.part::<16>(at + 8)? {
                    b"__TEXT\0\0\0\0\0\0\0\0\0\0" => text = Some(at),
                    b"__LINKEDIT\0\0\0\0\0\0" => linkedit = Some(at),
                    _ => {}
                }
                for section in 0..file.u32(at + 64)? as usize {
                    let offset = file.u32(at + 72 + section * 80 + 48)? as usize;
                    if offset > 0 {
                        first = first.min(offset);
                    }
                }
            }
            SIGNATURE => signature = Some(at),
            _ => {}
        }
        if size < 8 {
            return Err(broken());
        }
        at += size;
    }
    Ok(Commands {
        text: text.ok_or_else(broken)?,
        linkedit: linkedit.ok_or_else(broken)?,
        signature,
        end: at,
        count,
        first,
    })
}

fn blob(magic: u32, body: &[u8]) -> Vec<u8> {
    let mut all = magic.to_be_bytes().to_vec();
    all.extend((body.len() as u32 + 8).to_be_bytes());
    all.extend(body);
    all
}

/// The program with a new signature in place of the one it had.
pub fn code(bytes: Vec<u8>, id: &str, seal: Option<&Seal>) -> Result<Vec<u8>> {
    let mut file = File(bytes);
    let known = commands(&file)?;
    let command = match known.signature {
        Some(at) => {
            let start = file.u32(at + 8)? as usize;
            if start < known.end || start > file.0.len() {
                return Err(broken());
            }
            file.0.truncate(start);
            at
        }
        None => {
            let free = file.0.get(known.end..known.end + 16);
            if known.end + 16 > known.first || free.is_none_or(|free| free.iter().any(|b| *b != 0))
            {
                return Err(broken());
            }
            file.put(known.end, &SIGNATURE.to_le_bytes());
            file.put(known.end + 4, &16u32.to_le_bytes());
            file.put(16, &(known.count + 1).to_le_bytes());
            file.put(20, &((known.end + 16 - 32) as u32).to_le_bytes());
            known.end
        }
    };
    let limit = file.0.len().next_multiple_of(16);
    file.0.resize(limit, 0);

    let requirements = blob(0xFADE_0C01, &[0; 4]);
    // From the last to the first, as they stand before the hashes of the code.
    let special = match seal {
        Some(seal) => vec![
            Sha256::digest(&seal.resources).to_vec(),
            Sha256::digest(&requirements).to_vec(),
            Sha256::digest(&seal.info).to_vec(),
        ],
        None => vec![Sha256::digest(&requirements).to_vec(), vec![0; HASH]],
    };
    let hashes = 88 + id.len() + 1 + special.len() * HASH;
    let pages = limit.div_ceil(PAGE);
    let directory = hashes + pages * HASH;
    let size = 28 + directory + requirements.len();
    let room = size.next_multiple_of(16);
    file.put(command + 8, &(limit as u32).to_le_bytes());
    file.put(command + 12, &(room as u32).to_le_bytes());
    let from = file.u64(known.linkedit + 40)?;
    let linkedit = (limit + room) as u64 - from;
    file.put(known.linkedit + 48, &linkedit.to_le_bytes());
    let whole = linkedit.next_multiple_of(0x4000);
    file.put(known.linkedit + 32, &whole.to_le_bytes());

    let mut body = vec![];
    for number in [
        0x20400,
        // Signed by nobody.
        2,
        hashes as u32,
        88,
        special.len() as u32,
        pages as u32,
        limit as u32,
        // SHA-256 of 32 bytes, over pages of 4096.
        u32::from_be_bytes([HASH as u8, 2, 0, 12]),
    ] {
        body.extend(number.to_be_bytes());
    }
    body.extend([0; 24]);
    body.extend(file.u64(known.text + 40)?.to_be_bytes());
    body.extend(file.u64(known.text + 48)?.to_be_bytes());
    // The main program of its bundle, or of itself.
    body.extend(1u64.to_be_bytes());
    body.extend(id.as_bytes());
    body.push(0);
    body.extend(special.concat());
    for page in file.0.chunks(PAGE) {
        body.extend(Sha256::digest(page));
    }
    let mut parts = 2u32.to_be_bytes().to_vec();
    for (slot, at) in [(0u32, 28), (2, 28 + directory)] {
        parts.extend(slot.to_be_bytes());
        parts.extend((at as u32).to_be_bytes());
    }
    parts.extend(blob(0xFADE_0C02, &body));
    parts.extend(requirements);
    file.0.extend(blob(0xFADE_0CC0, &parts));
    file.0.resize(limit + room, 0);
    Ok(file.0)
}

/// The first bytes of the digest of the signature, which name a program.
fn name_of(program: Vec<u8>) -> Result<[u8; 20]> {
    let file = File(program);
    let command = commands(&file)?.signature.ok_or_else(broken)?;
    let start = file.u32(command + 8)? as usize + 28;
    let size = u32::from_be_bytes(file.part(start + 4)?) as usize;
    let directory = file.0.get(start..start + size).ok_or_else(broken)?;
    let hash = Sha256::digest(directory);
    hash[..20].try_into().map_err(|_| broken())
}

fn base64(bytes: &[u8]) -> String {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for part in bytes.chunks(3) {
        let bits =
            part.iter().fold(0u32, |all, b| all << 8 | u32::from(*b)) << (8 * (3 - part.len()));
        for at in 0..4 {
            let letter = LETTERS[(bits >> (18 - 6 * at) & 63) as usize];
            out.push(if at <= part.len() {
                letter as char
            } else {
                '='
            });
        }
    }
    out
}

/// Every file below, by its path with `/`, in order.
fn files(folder: &Path, above: &str, all: &mut Vec<(String, Vec<u8>)>) -> std::io::Result<()> {
    let mut entries = fs::read_dir(folder)?.collect::<std::io::Result<Vec<_>>>()?;
    entries.sort_by_key(fs::DirEntry::file_name);
    for entry in entries {
        let name = format!("{above}{}", entry.file_name().to_string_lossy());
        if entry.file_type()?.is_dir() {
            files(&entry.path(), &format!("{name}/"), all)?;
        } else {
            all.push((name, fs::read(entry.path())?));
        }
    }
    Ok(())
}

/// What codesign writes for a bundle without exceptions of its own.
const RULES: &str = r#"	<key>rules</key>
	<dict>
		<key>^Resources/</key>
		<true/>
		<key>^version.plist$</key>
		<true/>
	</dict>
	<key>rules2</key>
	<dict>
		<key>^(Frameworks|SharedFrameworks|PlugIns|Plug-ins|XPCServices|Helpers|MacOS|Library/(Automator|Spotlight|LoginItems))/</key>
		<dict>
			<key>nested</key>
			<true/>
			<key>weight</key>
			<real>10</real>
		</dict>
		<key>^.*</key>
		<true/>
		<key>^Info\.plist$</key>
		<dict>
			<key>omit</key>
			<true/>
			<key>weight</key>
			<real>20</real>
		</dict>
		<key>^Resources/</key>
		<dict>
			<key>weight</key>
			<real>20</real>
		</dict>
	</dict>
"#;

/// Signs an app with everything in it, and puts `window` in as its program.
pub fn bundle(at: &Path, app: &App, window: Vec<u8>) -> Result<()> {
    let contents = at.join("Contents");
    let failed = |error: std::io::Error| format!("The app for macOS could not be signed: {error}");
    let mut all = vec![];
    files(&contents, "", &mut all).map_err(failed)?;
    let mut listed = String::new();
    for (name, bytes) in all {
        if name == "Info.plist" {
            continue;
        }
        listed += &format!("\t\t<key>{}</key>\n\t\t<dict>\n", escaped(&name));
        if name.starts_with("MacOS/") {
            let hash = name_of(bytes)?;
            let hex: String = hash.iter().map(|b| format!("{b:02x}")).collect();
            listed += &format!(
                "\t\t\t<key>cdhash</key>\n\t\t\t<data>{}</data>\n\t\t\t<key>requirement</key>\n\t\t\t<string>cdhash H\"{hex}\"</string>\n",
                base64(&hash)
            );
        } else {
            let hash = base64(&Sha256::digest(&bytes));
            listed += &format!("\t\t\t<key>hash2</key>\n\t\t\t<data>{hash}</data>\n");
        }
        listed += "\t\t</dict>\n";
    }
    let resources = format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\">\n<dict>\n\t<key>files</key>\n\t<dict/>\n\t<key>files2</key>\n\t<dict>\n{listed}\t</dict>\n{RULES}</dict>\n</plist>\n"
    );
    let seal = Seal {
        info: fs::read(contents.join("Info.plist")).map_err(failed)?,
        resources: resources.into_bytes(),
    };
    let program = code(window, &app.id, Some(&seal))?;
    super::write(
        &contents.join("_CodeSignature/CodeResources"),
        &seal.resources,
    )?;
    super::program(
        &contents.join("MacOS").join(super::runs(&app.name)),
        &program,
    )
}

#[test]
fn text_of_bytes_is_that_of_every_other_tool() {
    let sides = [
        ("", ""),
        ("f", "Zg=="),
        ("fo", "Zm8="),
        ("foo", "Zm9v"),
        ("foob", "Zm9vYg=="),
    ];
    for (plain, coded) in sides {
        assert_eq!(base64(plain.as_bytes()), coded);
    }
}

/// macOS itself says whether the signature is sound.
#[cfg(target_os = "macos")]
#[test]
fn macos_accepts_a_program_signed_here() {
    use std::process::Command;
    let own = fs::read(std::env::current_exe().unwrap()).unwrap();
    let path = std::env::temp_dir().join(format!("kscript-signed-{}", std::process::id()));
    let signed = code(own, "app.kscript.test", None).unwrap();
    // A second one takes the place of the first.
    let again = code(signed.clone(), "app.kscript.test", None).unwrap();
    assert!(signed == again);
    super::program(&path, &again).unwrap();
    let verify = || {
        let done = Command::new("/usr/bin/codesign")
            .args(["--verify", "--strict"])
            .arg(&path)
            .output();
        done.unwrap().status.success()
    };
    assert!(verify());
    let listed = Command::new(&path).arg("--list").output().unwrap();
    assert!(listed.status.success());
    let mut changed = again;
    changed[8192] ^= 1;
    super::program(&path, &changed).unwrap();
    assert!(!verify());
    fs::remove_file(&path).unwrap();
}
