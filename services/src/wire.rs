use std::io::{Read, Write};
const LIMIT: usize = 1 << 20;
const FIELDS: usize = 8192;

// A frame is a little-endian u32 byte count then length-prefixed UTF-8
// fields. The first response field is an empty string or a stable error code.
pub(super) fn read(input: &mut impl Read) -> Result<Option<Vec<String>>, &'static str> {
    let mut header = [0; 4];
    if input.read(&mut header[..1]).map_err(|_| "io")? == 0 {
        return Ok(None);
    }
    input.read_exact(&mut header[1..]).map_err(|_| "frame")?;
    let count = u32::from_le_bytes(header) as usize;
    if !(4..=LIMIT).contains(&count) {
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
        let (s, tail) = tail
            .split_at_checked(u32::from_le_bytes(*n) as usize)
            .ok_or("frame")?;
        fields.push(std::str::from_utf8(s).map_err(|_| "frame")?.to_owned());
        rest = tail;
    }
    Ok(Some(fields))
}

pub(super) fn write(output: &mut impl Write, response: super::Reply) -> Result<(), &'static str> {
    let (code, values) = match response {
        Ok(values)
            if values.len() <= FIELDS
                && values.iter().map(|v| 4 + v.len()).sum::<usize>() <= LIMIT - 4 =>
        {
            ("", values)
        }
        Ok(_) => ("limit", vec![]),
        Err(code) => (code, vec![]),
    };
    let mut message = vec![0_u8; 4];
    for s in std::iter::once(code).chain(values.iter().map(String::as_str)) {
        message.extend_from_slice(&(s.len() as u32).to_le_bytes());
        message.extend_from_slice(s.as_bytes());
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
        ] {
            assert!(read(&mut data).is_err());
        }
    }
    #[test]
    fn preserve_fields_and_frame_boundaries() {
        let mut bytes = vec![];
        write(&mut bytes, Ok(vec!["a\0b\n雪".to_string(), String::new()])).unwrap();
        write(&mut bytes, Err("denied")).unwrap();
        let mut input = bytes.as_slice();
        assert_eq!(read(&mut input).unwrap().unwrap(), ["", "a\0b\n雪", ""]);
        assert_eq!(read(&mut input).unwrap().unwrap(), ["denied"]);
        assert!(read(&mut input).unwrap().is_none());
    }
}
