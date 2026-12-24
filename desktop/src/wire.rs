//! The frames every KScript provider speaks: a little-endian byte count, then
//! UTF-8 fields that each carry their own. The last one can be marked, and holds
//! bytes. A reply starts with an empty field, or with an error code and nothing
//! else.
use std::io::{Read, Write};

const LIMIT: usize = (1 << 20) + (64 << 10);
const FIELDS: usize = 16;
const MARK: u32 = 1 << 31;

/// What the script asks for, with the bytes that came beside it.
#[derive(Debug, Default, PartialEq)]
pub struct Asked {
    pub fields: Vec<String>,
    pub data: Option<Vec<u8>>,
}

pub fn read(input: &mut impl Read) -> Option<Asked> {
    let mut size = [0; 4];
    input.read_exact(&mut size).ok()?;
    let size = u32::from_le_bytes(size) as usize;
    if !(4..=LIMIT).contains(&size) {
        return None;
    }
    let mut data = vec![0; size];
    input.read_exact(&mut data).ok()?;
    let mut rest = data.as_slice();
    let mut asked = Asked::default();
    while !rest.is_empty() {
        let (size, tail) = rest.split_first_chunk::<4>()?;
        let size = u32::from_le_bytes(*size);
        let (field, tail) = tail.split_at_checked((size & !MARK) as usize)?;
        if asked.fields.len() == FIELDS || asked.data.is_some() {
            return None;
        }
        if size & MARK == 0 {
            asked.fields.push(std::str::from_utf8(field).ok()?.into());
        } else {
            asked.data = Some(field.to_vec());
        }
        rest = tail;
    }
    Some(asked)
}

pub fn write(output: &mut impl Write, reply: Result<Vec<String>, String>) -> std::io::Result<()> {
    let (code, values) = match reply {
        Ok(values) => (String::new(), values),
        Err(code) => (code, vec![]),
    };
    let fields: Vec<&str> = std::iter::once(&code)
        .chain(&values)
        .map(String::as_str)
        .collect();
    ask(output, &fields)
}

/// One frame of text.
pub fn ask(output: &mut impl Write, fields: &[&str]) -> std::io::Result<()> {
    let mut frame = vec![0; 4];
    for text in fields {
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
        // Something after the bytes.
        &[8, 0, 0, 0, 0, 0, 0, 0x80, 0, 0, 0, 0],
    ] {
        assert!(read(&mut data).is_none());
    }
    let mut bytes = vec![];
    write(&mut bytes, Ok(vec!["a\n雪".into()])).unwrap();
    let asked = read(&mut bytes.as_slice()).unwrap();
    assert_eq!(
        (&asked.fields[..], asked.data),
        (&["".into(), "a\n雪".into()][..], None)
    );
    let icon = read(&mut &[10, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0x80, 255, 0][..]).unwrap();
    assert_eq!((icon.fields.len(), icon.data), (1, Some(vec![255, 0])));
}
