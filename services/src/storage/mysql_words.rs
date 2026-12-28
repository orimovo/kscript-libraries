//! What SQLite and PostgreSQL share and MySQL writes another way, so that one
//! text serves all three:
//!
//! - `$1`, `$2` name the values. MySQL takes `?` in the order of the text.
//! - `CAST(x AS BIGINT)`, `AS DOUBLE PRECISION)` and `AS TEXT)`.
//! - `length(x)` counts characters, not bytes.
//! - `a IS NOT DISTINCT FROM b`.
//! - `INSERT INTO t DEFAULT VALUES`.
//! - `ORDER BY x DESC NULLS LAST`.
//! - `utf8mb4_bin` and `utf8mb4_general_ci`, which take a space at the end for
//!   nothing and, the second, `é` for `e`. Each server has names of its own for
//!   the collations that do neither.
//!
//! Quoted text, quoted names and comments stay as they are.
use super::{BIND, Result, Value};
use std::cell::Cell;
use std::ops::Range;

thread_local! {
    /// The session of this worker is with MariaDB.
    static MARIA: Cell<bool> = const { Cell::new(false) };
}

/// The collation that compares text byte for byte, and as SQLite's `NOCASE`
/// and `lower()` do, on the server that `version` names.
pub(super) fn meet(version: &str) -> &'static str {
    MARIA.set(version.contains("MariaDB"));
    collation("utf8mb4_bin").unwrap_or_default()
}

fn collation(written: &str) -> Option<&'static str> {
    let maria = MARIA.get();
    if written.eq_ignore_ascii_case("utf8mb4_bin") {
        Some(if maria {
            "utf8mb4_nopad_bin"
        } else {
            "utf8mb4_0900_bin"
        })
    } else if written.eq_ignore_ascii_case("utf8mb4_general_ci") {
        let folded = "utf8mb4_uca1400_nopad_as_ci";
        Some(if maria { folded } else { "utf8mb4_0900_as_ci" })
    } else {
        None
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Word,
    /// A name in quotes.
    Name,
    /// `$1`.
    Value,
    Other,
}

#[derive(Clone)]
struct Token {
    kind: Kind,
    at: Range<usize>,
}

/// Words, names and signs. Spaces, comments and quoted text are left between
/// them, apart from quoted text being one token of its own.
fn tokens(text: &str) -> Vec<Token> {
    let bytes = text.as_bytes();
    let mut found = Vec::new();
    let mut at = 0;
    // Where the part that starts at `from` ends, after its closing sign.
    let after = |from: usize, end: &str| {
        text[from..]
            .find(end)
            .map_or(text.len(), |place| from + place + end.len())
    };
    let plain = |b: u8| b.is_ascii_alphanumeric() || b == b'_' || b >= 0x80;
    while at < bytes.len() {
        let next = bytes.get(at + 1).copied();
        let (kind, end) = match bytes[at] {
            // A doubled quote closes one part and opens the next. A backslash
            // takes the sign after it, as MySQL reads a text.
            b'\'' => {
                let mut end = at + 1;
                while end < bytes.len() && bytes[end] != b'\'' {
                    end += 1 + usize::from(bytes[end] == b'\\');
                }
                (Some(Kind::Other), (end + 1).min(bytes.len()))
            }
            b'"' => (Some(Kind::Name), after(at + 1, "\"")),
            b'`' => (Some(Kind::Name), after(at + 1, "`")),
            b'#' => (None, after(at, "\n")),
            b'-' if next == Some(b'-') && bytes.get(at + 2).is_none_or(u8::is_ascii_whitespace) => {
                (None, after(at, "\n"))
            }
            b'/' if next == Some(b'*') => (None, after(at + 2, "*/")),
            b'$' if next.is_some_and(|b| b.is_ascii_digit()) => {
                let digits = bytes[at + 1..].iter().take_while(|b| b.is_ascii_digit());
                (Some(Kind::Value), at + 1 + digits.count())
            }
            b if plain(b) => {
                let word = bytes[at..].iter().take_while(|b| plain(**b));
                (Some(Kind::Word), at + word.count())
            }
            b if b.is_ascii_whitespace() => (None, at + 1),
            _ => (Some(Kind::Other), at + 1),
        };
        if let Some(kind) = kind {
            found.push(Token { kind, at: at..end });
        }
        at = end;
    }
    found
}

struct Text<'a> {
    text: &'a str,
    tokens: Vec<Token>,
}

impl Text<'_> {
    fn says(&self, index: usize, word: &str) -> bool {
        self.tokens
            .get(index)
            .is_some_and(|t| self.text[t.at.clone()].eq_ignore_ascii_case(word))
    }

    fn all(&self, index: usize, words: &[&str]) -> bool {
        words
            .iter()
            .enumerate()
            .all(|(n, word)| self.says(index + n, word))
    }

    /// The first token of what ends at `last`: a name, `a.name`, a group in
    /// brackets or a call.
    fn term(&self, last: usize) -> Option<usize> {
        let mut first = last;
        if self.says(last, ")") {
            let mut depth = 0_usize;
            loop {
                if self.says(first, ")") {
                    depth += 1;
                } else if self.says(first, "(") {
                    depth -= 1;
                    if depth == 0 {
                        break;
                    }
                }
                first = first.checked_sub(1)?;
            }
            // The name of a call, which `BY` is none.
            let call = first
                .checked_sub(1)
                .filter(|&at| self.tokens[at].kind == Kind::Word && !self.says(at, "BY"));
            return Some(call.unwrap_or(first));
        }
        if !matches!(self.tokens.get(first)?.kind, Kind::Name | Kind::Word) {
            return None;
        }
        while first >= 2 && self.says(first - 1, ".") {
            first -= 2;
        }
        Some(first)
    }
}

/// The changes, as parts of the text and what takes their place.
fn changes(text: &Text<'_>) -> Vec<(Range<usize>, String)> {
    let span = |from: usize, to: usize| text.tokens[from].at.start..text.tokens[to].at.end;
    let mut changes = Vec::new();
    for index in 0..text.tokens.len() {
        let token = &text.tokens[index];
        if token.kind == Kind::Word
            && let Some(name) = collation(&text.text[token.at.clone()])
        {
            changes.push((token.at.clone(), name.to_owned()));
        } else if text.says(index, "AS") {
            for (words, name) in [
                (&["BIGINT", ")"][..], "SIGNED"),
                (&["DOUBLE", "PRECISION", ")"], "DOUBLE"),
                (&["TEXT", ")"], "CHAR"),
            ] {
                if text.all(index + 1, words) {
                    changes.push((span(index + 1, index + words.len() - 1), name.to_owned()));
                }
            }
        } else if text.says(index, "length") && text.says(index + 1, "(") {
            changes.push((span(index, index), "char_length".to_owned()));
        } else if text.all(index, &["DEFAULT", "VALUES"]) {
            changes.push((span(index, index + 1), "() VALUES ()".to_owned()));
        } else if text.all(index, &["IS", "NOT", "DISTINCT", "FROM"]) {
            changes.push((span(index, index + 3), "<=>".to_owned()));
        } else if text.all(index, &["NULLS", "LAST"]) && index > 0 {
            let down = text.says(index - 1, "DESC");
            let last = if down || text.says(index - 1, "ASC") {
                index.checked_sub(2)
            } else {
                Some(index - 1)
            };
            let Some((last, first)) = last.and_then(|last| Some((last, text.term(last)?))) else {
                continue;
            };
            let term = &text.text[span(first, last)];
            // Written twice, a `?` would take two values.
            if term.contains('?') {
                continue;
            }
            let order = if down { " DESC" } else { "" };
            changes.push((
                text.tokens[first].at.start..text.tokens[index + 1].at.end,
                format!("{term} IS NULL, {term}{order}"),
            ));
        }
    }
    changes
}

/// The text in MySQL's words. A later change inside an earlier one goes first.
fn spoken(text: &str) -> String {
    let mut out = text.to_owned();
    // `NULLS LAST` repeats its term, so the term is changed before it.
    for _ in 0..2 {
        let parsed = Text {
            tokens: tokens(&out),
            text: &out,
        };
        let mut found = changes(&parsed);
        if found.is_empty() {
            break;
        }
        // Those inside another one wait for the next round.
        found.sort_by_key(|(at, _)| (at.start, std::cmp::Reverse(at.end)));
        let mut end = 0;
        found.retain(|(at, _)| {
            let apart = at.start >= end;
            end = end.max(at.end);
            apart
        });
        let mut next = String::with_capacity(out.len());
        let mut copied = 0;
        for (at, word) in &found {
            next.push_str(&out[copied..at.start]);
            next.push_str(word);
            copied = at.end;
        }
        next.push_str(&out[copied..]);
        out = next;
    }
    out
}

/// Whether the statement says that it gives rows back.
pub(super) fn gives_back(text: &str) -> bool {
    let text = Text {
        tokens: tokens(text),
        text,
    };
    (0..text.tokens.len()).any(|at| text.says(at, "RETURNING"))
}

/// The statement as MySQL takes it, with its values in the order of its `?`. A
/// text without numbers keeps its `?`.
pub(super) fn said<'a>(text: &str, args: &[Value<'a>]) -> Result<(String, Vec<Value<'a>>)> {
    let text = spoken(text);
    let mut out = String::with_capacity(text.len());
    let mut ordered = Vec::new();
    let mut used = vec![false; args.len()];
    let mut copied = 0;
    for token in tokens(&text) {
        if token.kind != Kind::Value {
            continue;
        }
        let number: usize = text[token.at.start + 1..token.at.end]
            .parse()
            .map_err(|_| BIND)?;
        let index = number.checked_sub(1).ok_or(BIND)?;
        ordered.push(*args.get(index).ok_or(BIND)?);
        used[index] = true;
        out.push_str(&text[copied..token.at.start]);
        out.push('?');
        copied = token.at.end;
    }
    if ordered.is_empty() {
        return Ok((text, args.to_vec()));
    }
    if used.contains(&false) || ordered.len() > usize::from(u16::MAX) {
        return Err(BIND);
    }
    out.push_str(&text[copied..]);
    Ok((out, ordered))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbered_values_become_the_marks_of_mysql() {
        let args = [Value::Int(1), Value::Text("two")];
        // The text ends after the quote that no backslash takes.
        let escaped = said("SELECT 'a\\'$2', $1", &args[..1]).unwrap().0;
        assert_eq!(escaped, "SELECT 'a\\'$2', ?");
        let text =
            "SELECT '$1', \"$2\", `$3`, $2, $1, $2 -- $4\n# $5\n/* $6 */ FROM t WHERE a = 'x''$7'";
        let (out, values) = said(text, &args).unwrap();
        assert_eq!(
            out,
            "SELECT '$1', \"$2\", `$3`, ?, ?, ? -- $4\n# $5\n/* $6 */ FROM t WHERE a = 'x''$7'"
        );
        assert_eq!(values, [args[1], args[0], args[1]]);
        // `--x` is a sign twice, so what follows counts.
        assert_eq!(said("SELECT 1 --$1", &args[..1]).unwrap().0, "SELECT 1 --?");
        let (out, values) = said("SELECT ?, ?", &args).unwrap();
        assert_eq!((out.as_str(), values.len()), ("SELECT ?, ?", 2));
        for (text, args) in [
            ("SELECT $0", &args[..1]),
            ("SELECT $2", &args[..1]),
            ("SELECT $1", &args[..]),
            ("SELECT $99999999999999999999", &args[..1]),
        ] {
            assert_eq!(said(text, args).unwrap_err(), BIND, "{text}");
        }
    }

    #[test]
    fn a_collation_has_the_name_of_the_server() {
        let text = "a TEXT COLLATE utf8mb4_bin, b TEXT COLLATE utf8mb4_general_ci, 'utf8mb4_bin'";
        for (version, bin, folded) in [
            ("8.4.0", "utf8mb4_0900_bin", "utf8mb4_0900_as_ci"),
            (
                "11.8.2-MariaDB",
                "utf8mb4_nopad_bin",
                "utf8mb4_uca1400_nopad_as_ci",
            ),
        ] {
            assert_eq!(meet(version), bin);
            assert_eq!(
                said(text, &[]).unwrap().0,
                format!("a TEXT COLLATE {bin}, b TEXT COLLATE {folded}, 'utf8mb4_bin'")
            );
        }
    }

    #[test]
    fn what_mysql_writes_another_way() {
        for (given, expected) in [
            (
                "SELECT CAST(a AS BIGINT), CAST(b AS DOUBLE PRECISION), cast($1 as text) FROM t",
                "SELECT CAST(a AS SIGNED), CAST(b AS DOUBLE), cast(? as CHAR) FROM t",
            ),
            ("INSERT INTO t DEFAULT VALUES", "INSERT INTO t () VALUES ()"),
            (
                "SELECT Length(a), lengths(a), a.length FROM \"length(\" WHERE b = 'length($1)'",
                "SELECT char_length(a), lengths(a), a.length FROM \"length(\" WHERE b = 'length($1)'",
            ),
            ("SELECT (a IS NOT DISTINCT FROM $1)", "SELECT (a <=> ?)"),
            (
                "x ORDER BY \"a\" NULLS LAST, t.\"b\" DESC NULLS LAST, \"c\" ASC NULLS LAST",
                "x ORDER BY \"a\" IS NULL, \"a\", t.\"b\" IS NULL, t.\"b\" DESC, \"c\" IS NULL, \"c\"",
            ),
            (
                "ORDER BY length(\"a\") DESC NULLS LAST, (b + 1) NULLS LAST",
                "ORDER BY char_length(\"a\") IS NULL, char_length(\"a\") DESC, (b + 1) IS NULL, (b + 1)",
            ),
            (
                "SELECT 'NULLS LAST', CAST(a AS BIGINT UNSIGNED), TEXT, AS_TEXT",
                "SELECT 'NULLS LAST', CAST(a AS BIGINT UNSIGNED), TEXT, AS_TEXT",
            ),
        ] {
            let args = [Value::Null];
            let args = if given.contains("($1") || given.contains("FROM $1") {
                &args[..]
            } else {
                &args[..0]
            };
            let args = if given.contains("'length($1)'") {
                &args[..0]
            } else {
                args
            };
            assert_eq!(said(given, args).unwrap().0, expected, "{given}");
        }
    }
}
