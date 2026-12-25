//! One letter as the lines that a mail server takes. Only ASCII, and no line
//! longer than a server must accept: everything a person wrote is base64.
use super::note::{File, Note, Person};
use crate::identity::token;
use base64::{Engine, engine::general_purpose::STANDARD as BASE64};
use std::fmt::Write;

/// One encoded word takes 75 characters. 45 bytes are 60 of them.
const WORD: usize = 45;
const LINE: usize = 76;

/// Without the hidden recipients: nobody else learns of them.
pub(super) fn letter(note: &Note, seconds: i64) -> Result<String, &'static str> {
    let from = note.from.as_ref().ok_or("from")?;
    let domain = from.email.rsplit('@').next().unwrap_or("localhost");
    let mut out = format!(
        "Date: {}\r\nMessage-ID: <{}@{domain}>\r\nFrom: {}\r\n",
        date(seconds),
        &token()?[..32],
        person(from)
    );
    for (name, list) in [("To", &note.to), ("Cc", &note.cc)] {
        if !list.is_empty() {
            let list: Vec<_> = list.iter().map(person).collect();
            out += &format!("{name}: {}\r\n", list.join(",\r\n "));
        }
    }
    if let Some(reply) = &note.reply_to {
        out += &format!("Reply-To: {}\r\n", person(reply));
    }
    let subject = simple(&note.subject).map_or_else(|| words(&note.subject), str::to_owned);
    out += &format!("Subject: {subject}\r\nMIME-Version: 1.0\r\n");
    let text = (!note.text.trim().is_empty()).then(|| part("plain", &note.text));
    let html = (!note.html.trim().is_empty()).then(|| part("html", &note.html));
    let mut body = match (text, html) {
        (Some(text), Some(html)) => several("alternative", &[text, html])?,
        (text, html) => text.or(html).ok_or("input")?,
    };
    if !note.files.is_empty() {
        let mut parts = vec![body];
        parts.extend(note.files.iter().map(file));
        body = several("mixed", &parts)?;
    }
    Ok(out + &body)
}

fn part(kind: &str, text: &str) -> String {
    let text = text
        .replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n");
    format!(
        "Content-Type: text/{kind}; charset=utf-8\r\nContent-Transfer-Encoding: base64\r\n\r\n{}",
        folded(&BASE64.encode(text))
    )
}

fn several(kind: &str, parts: &[String]) -> Result<String, &'static str> {
    // Base64 holds no `=_`, so no part can end the letter early.
    let mark = format!("=_{}", &token()?[..32]);
    let mut out = format!("Content-Type: multipart/{kind}; boundary=\"{mark}\"\r\n\r\n");
    for part in parts {
        out += &format!("--{mark}\r\n{part}");
    }
    Ok(out + &format!("--{mark}--\r\n"))
}

fn file(file: &File) -> String {
    format!(
        "Content-Type: {}\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment;\r\n {}\r\n\r\n{}",
        file.kind,
        file_name(&file.name),
        folded(&file.data)
    )
}

/// `filename=`, in pieces when it is long or not ASCII (RFC 2231).
fn file_name(name: &str) -> String {
    if let Some(name) = simple(name)
        && !name.contains('"')
    {
        return format!("filename=\"{name}\"");
    }
    let mut pieces = vec![String::new()];
    for byte in name.bytes() {
        let last = pieces.last_mut().expect("there is always one");
        if last.len() >= 57 {
            pieces.push(String::new());
        }
        let last = pieces.last_mut().expect("there is always one");
        if byte.is_ascii_alphanumeric() || b"-._".contains(&byte) {
            last.push(byte.into());
        } else {
            write!(last, "%{byte:02X}").expect("writing to a String cannot fail");
        }
    }
    let piece = |(index, text): (usize, String)| {
        let start = if index == 0 { "UTF-8''" } else { "" };
        format!("filename*{index}*={start}{text}")
    };
    let pieces: Vec<_> = pieces.into_iter().enumerate().map(piece).collect();
    pieces.join(";\r\n ")
}

fn folded(base64: &str) -> String {
    let mut out = String::with_capacity(base64.len() + base64.len() / LINE * 2 + 2);
    let mut rest = base64;
    while !rest.is_empty() {
        let (line, tail) = rest.split_at(rest.len().min(LINE));
        out.push_str(line);
        out.push_str("\r\n");
        rest = tail;
    }
    out
}

fn person(person: &Person) -> String {
    if person.name.is_empty() {
        return person.email.clone();
    }
    let name = match simple(&person.name) {
        Some(name) => format!("\"{}\"", name.replace('\\', "\\\\")),
        None => words(&person.name),
    };
    format!("{name} <{}>", person.email)
}

/// Text that can stand in a header as it is. `=?` would start an encoded word.
fn simple(text: &str) -> Option<&str> {
    let plain = text.len() <= 60
        && text.bytes().all(|b| (b' '..=b'~').contains(&b))
        && text.trim().len() == text.len()
        && !text.contains("=?");
    plain.then_some(text)
}

/// Encoded words (RFC 2047), each on its own line and with whole characters.
fn words(text: &str) -> String {
    let mut words = vec![];
    let mut rest = text;
    while !rest.is_empty() {
        let mut end = rest.len().min(WORD);
        while !rest.is_char_boundary(end) {
            end -= 1;
        }
        let (word, tail) = rest.split_at(end);
        words.push(format!("=?UTF-8?B?{}?=", BASE64.encode(word)));
        rest = tail;
    }
    words.join("\r\n ")
}

/// As `Thu, 24 Dec 2026 09:30:00 +0000`.
pub(super) fn date(seconds: i64) -> String {
    const DAYS: [&str; 7] = ["Thu", "Fri", "Sat", "Sun", "Mon", "Tue", "Wed"];
    const MONTHS: [&str; 12] = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let (days, second) = (seconds.div_euclid(86_400), seconds.rem_euclid(86_400));
    // Years that start in March, so that the leap day is the last one.
    let shifted = days + 719_468;
    let era = shifted.div_euclid(146_097);
    let of_era = shifted.rem_euclid(146_097);
    let year = (of_era - of_era / 1460 + of_era / 36_524 - of_era / 146_096) / 365;
    let of_year = of_era - (365 * year + year / 4 - year / 100);
    let shifted_month = (5 * of_year + 2) / 153;
    let day = of_year - (153 * shifted_month + 2) / 5 + 1;
    let month = (shifted_month + 2) % 12;
    let year = year + era * 400 + i64::from(month < 2);
    format!(
        "{}, {day:02} {} {year} {:02}:{:02}:{:02} +0000",
        DAYS[days.rem_euclid(7) as usize],
        MONTHS[month as usize],
        second / 3600,
        second / 60 % 60,
        second % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn note(value: serde_json::Value) -> Note {
        let mut note: Note = serde_json::from_value(value).unwrap();
        note.check(&Default::default()).unwrap();
        note
    }

    #[test]
    fn dates_are_those_of_the_calendar() {
        for (seconds, text) in [
            (0, "Thu, 01 Jan 1970 00:00:00 +0000"),
            (951_782_399, "Mon, 28 Feb 2000 23:59:59 +0000"),
            (951_782_400, "Tue, 29 Feb 2000 00:00:00 +0000"),
            (1_798_104_605, "Thu, 24 Dec 2026 09:30:05 +0000"),
            (4_107_542_400, "Mon, 01 Mar 2100 00:00:00 +0000"),
        ] {
            assert_eq!(date(seconds), text);
        }
    }

    #[test]
    fn every_line_is_short_ascii_and_no_name_makes_a_header() {
        let long = "雪 =?UTF-8?B?eA==?= \"x\" ".repeat(9);
        let name = "Zoë, \\ (Shop); x@y.test";
        let letter = letter(
            &note(json!({
                "from": {"email": "shop@books.test", "name": name},
                "to": [{"email": "ann@books.test", "name": "Ann, \\ B"}, {"email": "bo@books.test"}],
                "cc": [{"email": "cy@books.test"}],
                "bcc": [{"email": "hidden@books.test", "name": "Hidden"}],
                "replyTo": {"email": "help@books.test"},
                "subject": long.trim(),
                "text": ".\r\n.\nFrom here\r--=_x\r\n",
                "html": "<p>".to_owned() + &"x".repeat(5000),
                "files": [
                    {"name": "Rechnung März 1.pdf", "type": "application/pdf", "data": "JVBERg=="},
                    {"name": "a".repeat(128), "type": "text/plain", "data": "YQ=="},
                    {"name": "b; x=1.txt", "type": "text/plain", "data": "Yg=="}
                ]
            })),
            0,
        )
        .unwrap();
        assert!(letter.is_ascii() && !letter.contains("hidden@") && !letter.contains("Hidden"));
        for line in letter.split("\r\n") {
            assert!(line.len() <= 998 && !line.contains(['\r', '\n']), "{line}");
            assert!(!line.starts_with('.'));
        }
        let (head, _) = letter.split_once("\r\n\r\n").unwrap();
        let names: Vec<_> = head
            .split("\r\n")
            .filter(|line| !line.starts_with(' '))
            .map(|line| line.split_once(": ").unwrap().0)
            .collect();
        assert_eq!(
            names,
            [
                "Date",
                "Message-ID",
                "From",
                "To",
                "Cc",
                "Reply-To",
                "Subject",
                "MIME-Version",
                "Content-Type"
            ]
        );
        assert!(head.contains("\"Ann, \\\\ B\" <ann@books.test>,\r\n bo@books.test"));
        assert_eq!(
            letter
                .matches("filename*0*=UTF-8''Rechnung%20M%C3%A4rz%201.pdf")
                .count(),
            1
        );
        assert_eq!(letter.matches("filename=\"b; x=1.txt\"").count(), 1);
        assert!(letter.contains("filename*2*="));
        // An encoded word holds whole characters.
        let subject = head.split("Subject: ").nth(1).unwrap();
        let subject: String = subject
            .split("\r\n")
            .map_while(|line| {
                line.trim_start()
                    .strip_prefix("=?UTF-8?B?")?
                    .strip_suffix("?=")
            })
            .map(|word| String::from_utf8(BASE64.decode(word).unwrap()).unwrap())
            .collect();
        assert_eq!(subject, long.trim());
    }
}
