//! A letter as a program hands it over. Any package with the `service` right
//! can send this frame, so everything is checked here again.
use super::plain;
use crate::identity;
use base64::{Engine, engine::general_purpose::STANDARD as BASE64};
use serde::{Deserialize, Serialize};

/// All fields of a letter together. They fit in one frame.
pub(super) const MAX_NOTE: usize = 1_000_000;
/// Set aside for the subject and the people.
const MAX_HEAD: usize = 64 * 1024;
const MAX_MADE: usize = 100 * 1024;
pub(super) const MAX_PEOPLE: usize = 50;
const MAX_FILES: usize = 8;
const MAX_FILE_BYTES: usize = 716_800;

#[derive(Deserialize, Serialize, Clone, PartialEq, Debug)]
#[serde(deny_unknown_fields)]
pub struct Person {
    pub email: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub name: String,
}

#[derive(Deserialize, Serialize, Clone)]
#[serde(deny_unknown_fields)]
pub(crate) struct File {
    pub name: String,
    #[serde(rename = "type")]
    pub kind: String,
    /// In base64.
    #[serde(default)]
    pub data: String,
}

#[derive(Deserialize, Serialize, Clone)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct Note {
    #[serde(default)]
    pub from: Option<Person>,
    pub to: Vec<Person>,
    #[serde(default)]
    pub cc: Vec<Person>,
    #[serde(default)]
    pub bcc: Vec<Person>,
    #[serde(default)]
    pub reply_to: Option<Person>,
    pub subject: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub html: String,
    #[serde(default)]
    pub files: Vec<File>,
}

/// Nobody sees it, or it turns the text around, so that a name could look like
/// another one.
pub(crate) fn hides(c: char) -> bool {
    c.is_control()
        || matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

impl Person {
    pub(super) fn check(&mut self) -> Result<(), &'static str> {
        self.email = identity::address(&self.email)?;
        let bad = |c| hides(c) || matches!(c, '<' | '>' | '"');
        if self.name.chars().count() > 128 || self.name.contains(bad) {
            return Err("input");
        }
        Ok(())
    }
}

/// What is known of the sender: the address without a name, and all that are
/// allowed. Both empty means that the operator named none.
#[derive(Default)]
pub(super) struct Senders {
    pub default: Option<Person>,
    /// An address, or `@` and a domain.
    pub allowed: Vec<String>,
}

impl Senders {
    fn allow(&self, email: &str) -> bool {
        let domain = &email[email.find('@').unwrap_or(0)..];
        let same = |one: &str| {
            one.eq_ignore_ascii_case(email)
                || (one.starts_with('@') && one.eq_ignore_ascii_case(domain))
        };
        match &self.default {
            None if self.allowed.is_empty() => true,
            Some(person) if same(&person.email) => true,
            _ => self.allowed.iter().any(|one| same(one)),
        }
    }
}

impl Note {
    /// A short letter of the provider itself.
    pub(crate) fn plain(from: Person, to: Person, subject: String, text: String) -> Self {
        Self {
            from: Some(from),
            to: vec![to],
            cc: vec![],
            bcc: vec![],
            reply_to: None,
            subject,
            text,
            html: String::new(),
            files: vec![],
        }
    }

    /// Everything short as JSON, the text, the HTML and the data of each file.
    pub(super) fn parse(fields: &[String], senders: &Senders) -> Result<Self, &'static str> {
        let [head, text, html, files @ ..] = fields else {
            return Err("input");
        };
        if fields.iter().map(String::len).sum::<usize>() > MAX_NOTE {
            return Err("size");
        }
        let mut note: Self = serde_json::from_str(head).map_err(|_| "input")?;
        if note.files.len() != files.len() {
            return Err("input");
        }
        note.text.clone_from(text);
        note.html.clone_from(html);
        for (file, data) in note.files.iter_mut().zip(files) {
            file.data.clone_from(data);
        }
        note.check(senders)?;
        Ok(note)
    }

    /// The fields of `parse` again.
    pub(super) fn fields(mut self) -> Result<Vec<String>, &'static str> {
        use std::mem::take;
        let (text, html) = (take(&mut self.text), take(&mut self.html));
        let files: Vec<_> = self
            .files
            .iter_mut()
            .map(|file| take(&mut file.data))
            .collect();
        let mut fields = vec![self.json()?, text, html];
        fields.extend(files);
        Ok(fields)
    }

    /// A letter from the state file. The sender may not be allowed any more.
    pub(super) fn stored(json: &str, senders: &Senders) -> Result<Self, &'static str> {
        let mut note: Self = serde_json::from_str(json).map_err(|_| "storage")?;
        note.check(senders)?;
        Ok(note)
    }

    /// Fills in the sender and the plain text, and refuses the rest.
    pub(super) fn check(&mut self, senders: &Senders) -> Result<(), &'static str> {
        if self.from.is_none() {
            self.from.clone_from(&senders.default);
        }
        let from = self.from.as_mut().ok_or("from")?;
        from.check()?;
        if !senders.allow(&from.email) {
            return Err("sender");
        }
        if let Some(person) = &mut self.reply_to {
            person.check()?;
        }
        // Everybody gets the letter once. Who is named openly stays named.
        let mut seen: Vec<String> = vec![];
        for list in [&mut self.to, &mut self.cc, &mut self.bcc] {
            if list.len() > MAX_PEOPLE {
                return Err("size");
            }
            for person in list.iter_mut() {
                person.check()?;
            }
            list.retain(|person| {
                let email = person.email.to_ascii_lowercase();
                let new = !seen.contains(&email);
                if new {
                    seen.push(email);
                }
                new
            });
        }
        if self.to.is_empty() {
            return Err("input");
        }
        if seen.len() > MAX_PEOPLE {
            return Err("size");
        }
        let blank = |text: &str| text.trim().is_empty();
        if blank(&self.subject)
            || self.subject.chars().count() > 256
            || self.subject.contains(hides)
            || self.text.contains('\0')
            || self.html.contains('\0')
        {
            return Err("input");
        }
        if blank(&self.text) {
            self.text = self.made();
        }
        if blank(&self.text) && blank(&self.html) {
            return Err("input");
        }
        self.check_files()
    }

    /// The text of a letter that has only HTML. Of a very long one it is the
    /// start, so that the letter still fits in one frame.
    fn made(&self) -> String {
        let files: usize = self.files.iter().map(|file| file.data.len()).sum();
        let room = MAX_NOTE.saturating_sub(self.html.len() + files + MAX_HEAD);
        let mut text = plain::text(&self.html);
        let mut end = room.min(MAX_MADE);
        if text.len() > end {
            while !text.is_char_boundary(end) {
                end -= 1;
            }
            text.truncate(end);
            text.push('…');
        }
        text
    }

    fn check_files(&self) -> Result<(), &'static str> {
        if self.files.len() > MAX_FILES {
            return Err("size");
        }
        let mut total = 0;
        for file in &self.files {
            let bad = |c| hides(c) || "/\\\":*?<>|".contains(c);
            let name = &file.name;
            let long = name.chars().count() > 128;
            if name.trim().is_empty() || long || name.starts_with('.') || name.contains(bad) {
                return Err("input");
            }
            let word = |text: &str| {
                (1..=100).contains(&text.len())
                    && text
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"!#$&^_.+-".contains(&b))
            };
            // A letter inside a letter could not be sent as base64.
            let kind = file.kind.split_once('/').ok_or("input")?;
            if !word(kind.0) || !word(kind.1) || ["multipart", "message"].contains(&kind.0) {
                return Err("input");
            }
            total += BASE64.decode(&file.data).map_err(|_| "input")?.len();
        }
        if total > MAX_FILE_BYTES {
            return Err("size");
        }
        Ok(())
    }

    pub(super) fn json(&self) -> Result<String, &'static str> {
        serde_json::to_string(self).map_err(|_| "input")
    }

    /// Everybody who gets it, each address once.
    pub(super) fn people(&self) -> impl Iterator<Item = &str> {
        let lists = [&self.to, &self.cc, &self.bcc];
        lists
            .into_iter()
            .flatten()
            .map(|person| person.email.as_str())
    }

    /// `people` for a search: one address on each line, in small letters.
    pub(super) fn index(&self) -> String {
        let mut text = "\n".to_owned();
        for email in self.people() {
            text.push_str(&email.to_ascii_lowercase());
            text.push('\n');
        }
        text
    }

    pub(super) fn sender(&self) -> &str {
        self.from.as_ref().map_or("", |person| &person.email)
    }

    /// What the log shows instead of sending: who, the subject and the start
    /// of the text.
    pub(super) fn shown(&self) -> [String; 3] {
        let people: Vec<_> = self.people().collect();
        let text = self.text.chars().take(2000).collect();
        [people.join(", "), self.subject.clone(), text]
    }
}
