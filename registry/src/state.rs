//! A separate, durable high-water mark for each release channel.
use super::{Result, assets};
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, File},
    io::Write,
    path::Path,
};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    tag: String,
    sha256: String,
}

pub fn version(tag: &str) -> Result<(u64, u64)> {
    let (run, attempt) = tag
        .strip_prefix("catalog/")
        .and_then(|s| s.split_once('.'))
        .ok_or("invalid catalogue tag")?;
    let pair = (run.parse()?, attempt.parse()?);
    if pair.0 == 0 || pair.1 == 0 || format!("catalog/{}.{}", pair.0, pair.1) != tag {
        return Err("invalid catalogue tag".into());
    }
    Ok(pair)
}

pub fn record(root: &Path, staging: &Path, channel: &str, tag: &str, sha256: String) -> Result<()> {
    fs::create_dir_all(root)?;
    if root.canonicalize()?.starts_with(staging.canonicalize()?) {
        return Err("keep trusted state outside the download directory".into());
    }

    // Lock a stable inode while replacing the receipt, including on concurrent updates.
    let lock = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(root.join(format!("{channel}.lock")))?;
    lock.lock()?;
    let path = root.join(format!("{channel}.json"));
    match fs::symlink_metadata(&path) {
        Ok(_) => {
            let previous: Receipt = serde_json::from_slice(&assets::read(&path, 1024)?)?;
            if !previous.sha256.bytes().all(|b| b.is_ascii_hexdigit())
                || previous.sha256.len() != 64
            {
                return Err("invalid registry receipt".into());
            }
            if version(tag)? < version(&previous.tag)? {
                return Err("catalogue rollback rejected".into());
            }
            if tag == previous.tag {
                if sha256 != previous.sha256 {
                    return Err("catalogue changed at the same tag".into());
                }
                return Ok(());
            }
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => (),
        Err(error) => return Err(error.into()),
    }
    let next = Receipt {
        tag: tag.into(),
        sha256,
    };
    let tmp = root.join(format!("{channel}.{}.tmp", std::process::id()));
    let mut output = File::create_new(&tmp)?;
    output.write_all(&serde_json::to_vec(&next)?)?;
    output.sync_all()?;
    drop(output);
    fs::rename(tmp, path)?;
    Ok(())
}
