//! The frames every KScript provider speaks: a little-endian byte count, then
//! UTF-8 fields that each carry their own. A reply starts with an empty field,
//! or with an error code and nothing else.
use std::io::{Read, Write};

const LIMIT: usize = 1 << 20;
const FIELDS: usize = 16;

pub fn read(input: &mut impl Read) -> Option<Vec<String>> {
    let mut size = [0; 4];
    input.read_exact(&mut size).ok()?;
    let size = u32::from_le_bytes(size) as usize;
    if !(4..=LIMIT).contains(&size) {
        return None;
    }
    let mut data = vec![0; size];
    input.read_exact(&mut data).ok()?;
    let mut rest = data.as_slice();
    let mut fields = vec![];
    while !rest.is_empty() {
        let (size, tail) = rest.split_first_chunk::<4>()?;
        let (text, tail) = tail.split_at_checked(u32::from_le_bytes(*size) as usize)?;
        if fields.len() == FIELDS {
            return None;
        }
        fields.push(std::str::from_utf8(text).ok()?.to_owned());
        rest = tail;
    }
    Some(fields)
}

pub fn write(output: &mut impl Write, reply: Result<Vec<String>, &str>) -> std::io::Result<()> {
    let (code, values) = match reply {
        Ok(values) => ("", values),
        Err(code) => (code, vec![]),
    };
    let mut frame = vec![0; 4];
    for text in std::iter::once(code).chain(values.iter().map(String::as_str)) {
        frame.extend_from_slice(&(text.len() as u32).to_le_bytes());
        frame.extend_from_slice(text.as_bytes());
    }
    let size = (frame.len() - 4) as u32;
    frame[..4].copy_from_slice(&size.to_le_bytes());
    output.write_all(&frame)?;
    output.flush()
}

#[test]
fn a_broken_frame_ends_the_conversation() {
    for mut data in [
        &[1u8][..],
        &[0xff; 4],
        &[4, 0, 0, 0, 1, 0, 0, 0],
        &[5, 0, 0, 0, 1, 0, 0, 0, 255],
    ] {
        assert!(read(&mut data).is_none());
    }
    let mut bytes = vec![];
    write(&mut bytes, Ok(vec!["a\n雪".into()])).unwrap();
    assert_eq!(read(&mut bytes.as_slice()).unwrap(), ["", "a\n雪"]);
}
