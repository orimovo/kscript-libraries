use std::io::{Read, Write};
const LIMIT: usize = 1 << 20;
/// A frame that ends with bytes holds a full value and the fields beside it.
const WITH_BYTES: usize = LIMIT + 64 * 1024;
const FIELDS: usize = 8192;
/// On the length of a field: it holds bytes and is the last one.
const BYTES: u32 = 1 << 31;
/// On the length of a field: a note for the person who develops, which is no
/// value of the reply. A host knows it only if it set `KSCRIPT_DEVELOPING`.
const NOTE: u32 = 1 << 30;
thread_local! {
    static NOTED: std::cell::Cell<String> = const { std::cell::Cell::new(String::new()) };
}

/// The next reply that this thread writes takes this note with it.
pub(super) fn note(text: String) {
    NOTED.set(text);
}

/// The fields of a frame, and the bytes at its end if it has any.
pub(super) type Frame = (Vec<String>, Option<Vec<u8>>);

// A frame is a little-endian u32 byte count then length-prefixed UTF-8
// fields. The first response field is an empty string or a stable error code.
pub(super) fn read(input: &mut impl Read) -> Result<Option<Frame>, &'static str> {
    let mut header = [0; 4];
    if input.read(&mut header[..1]).map_err(|_| "io")? == 0 {
        return Ok(None);
    }
    input.read_exact(&mut header[1..]).map_err(|_| "frame")?;
    let count = u32::from_le_bytes(header) as usize;
    if !(4..=WITH_BYTES).contains(&count) {
        return Err("frame");
    }
    let mut data = vec![0; count];
    input.read_exact(&mut data).map_err(|_| "frame")?;
    let mut fields = Vec::new();
    let mut rest = data.as_slice();
    while !rest.is_empty() {
        if fields.len() == FIELDS {
            return Err("frame");
        }
        let (n, tail) = rest.split_first_chunk::<4>().ok_or("frame")?;
        let size = u32::from_le_bytes(*n);
        let (s, tail) = tail
            .split_at_checked((size & !BYTES) as usize)
            .ok_or("frame")?;
        if size & BYTES != 0 {
            let whole = tail.is_empty() && s.len() <= LIMIT && !fields.is_empty();
            return if whole {
                Ok(Some((fields, Some(s.to_vec()))))
            } else {
                Err("frame")
            };
        }
        fields.push(std::str::from_utf8(s).map_err(|_| "frame")?.to_owned());
        rest = tail;
    }
    if count > LIMIT {
        return Err("frame");
    }
    Ok(Some((fields, None)))
}

pub(super) fn write(output: &mut impl Write, response: super::Answer) -> Result<(), &'static str> {
    let (mut code, (mut values, mut data)) = match response {
        Ok(answer) => ("", answer),
        Err(code) => (code, (vec![], None)),
    };
    let text = values.iter().map(|v| 4 + v.len()).sum::<usize>();
    let most = match &data {
        Some(data) if data.len() <= LIMIT => WITH_BYTES - 4 - data.len(),
        Some(_) => 0,
        None => LIMIT,
    };
    if values.len() >= FIELDS || text + 4 > most {
        (code, values, data) = ("limit", vec![], None);
    }
    let mut message = vec![0_u8; 4];
    for s in std::iter::once(code).chain(values.iter().map(String::as_str)) {
        message.extend_from_slice(&(s.len() as u32).to_le_bytes());
        message.extend_from_slice(s.as_bytes());
    }
    let note = NOTED.take();
    let text = values.iter().map(|v| 4 + v.len()).sum::<usize>();
    if code.is_empty() && !note.is_empty() && text + 8 + note.len() <= most {
        message.extend_from_slice(&(note.len() as u32 | NOTE).to_le_bytes());
        message.extend_from_slice(note.as_bytes());
    }
    if let Some(data) = &data {
        message.extend_from_slice(&(data.len() as u32 | BYTES).to_le_bytes());
        message.extend_from_slice(data);
    }
    let size = (message.len() - 4) as u32;
    message[..4].copy_from_slice(&size.to_le_bytes());
    output
        .write_all(&message)
        .and_then(|_| output.flush())
        .map_err(|_| "io")
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reject_truncated_oversize_or_malformed_frames() {
        for mut data in [
            &[0u8][..],
            &[0xff; 4],
            &[3, 0, 0, 0, 0, 0, 0],
            &[4, 0, 0, 0, 1, 0, 0, 0],
            &[5, 0, 0, 0, 1, 0, 0, 0, 255],
            // Bytes in front, before another field, and shorter than they say.
            &[5, 0, 0, 0, 1, 0, 0, 128, 255],
            &[13, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 128, 255, 0, 0, 0, 0],
            &[9, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 128, 255],
        ] {
            assert!(read(&mut data).is_err());
        }
    }
    #[test]
    fn preserve_fields_and_frame_boundaries() {
        let mut bytes = vec![];
        let values = vec!["a\0b\n雪".to_string(), String::new()];
        write(&mut bytes, Ok((values, None))).unwrap();
        write(&mut bytes, Err("denied")).unwrap();
        write(&mut bytes, Ok((vec!["a".into()], Some(vec![0, 255])))).unwrap();
        write(&mut bytes, Ok((vec![], Some(vec![])))).unwrap();
        let mut input = bytes.as_slice();
        let mut next = || read(&mut input).unwrap();
        assert_eq!(next().unwrap().0, ["", "a\0b\n雪", ""]);
        assert_eq!(next().unwrap().0, ["denied"]);
        assert_eq!(
            next(),
            Some((vec!["".into(), "a".into()], Some(vec![0, 255])))
        );
        assert_eq!(next(), Some((vec!["".into()], Some(vec![]))));
        assert!(next().is_none());
    }

    // A note is beside the values of an answer: no error has one, and it is
    // dropped before it makes a reply too large.
    #[test]
    fn a_note_goes_with_the_next_answer_only() {
        let sent = |answer| {
            let mut bytes = vec![];
            write(&mut bytes, answer).unwrap();
            bytes[4..].to_vec()
        };
        note("hi".into());
        let marked = (2 | NOTE).to_le_bytes();
        let expected = [&[0, 0, 0, 0, 1, 0, 0, 0, b'v'][..], &marked, b"hi"].concat();
        assert_eq!(sent(Ok((vec!["v".into()], None))), expected);
        let plain = vec![0, 0, 0, 0, 1, 0, 0, 0, b'v'];
        assert_eq!(sent(Ok((vec!["v".into()], None))), plain);
        note("hi".into());
        assert_eq!(sent(Err("denied")).len(), 4 + "denied".len());
        note("hi".into());
        let large = vec!["a".repeat(LIMIT - 8)];
        assert_eq!(sent(Ok((large, None))).len(), LIMIT);
    }

    // An older host reads frames of up to 1 MiB, and only asks for bytes if
    // it knows them.
    #[test]
    fn only_bytes_make_a_frame_larger() {
        let sent = |answer| {
            let mut bytes = vec![];
            write(&mut bytes, answer).unwrap();
            read(&mut bytes.as_slice()).unwrap().unwrap()
        };
        let limited = (vec!["limit".to_string()], None);
        let text = |size| vec!["a".repeat(size)];
        assert_eq!(sent(Ok((text(LIMIT - 8), None))).0[1].len(), LIMIT - 8);
        assert_eq!(sent(Ok((text(LIMIT - 7), None))), limited);
        let (fields, data) = sent(Ok((text(32 * 1024), Some(vec![0; LIMIT]))));
        assert_eq!((fields[1].len(), data.unwrap().len()), (32 * 1024, LIMIT));
        assert_eq!(sent(Ok((text(64 * 1024), Some(vec![0; LIMIT])))), limited);
        assert_eq!(sent(Ok((vec![], Some(vec![0; LIMIT + 1])))), limited);
        let mut large = ((LIMIT + 4) as u32).to_le_bytes().to_vec();
        large.extend((LIMIT as u32).to_le_bytes());
        large.extend(vec![b'a'; LIMIT]);
        assert!(read(&mut large.as_slice()).is_err());
    }
}
