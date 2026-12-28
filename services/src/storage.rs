//! Each worker owns a connection and its prepared statements. No database URL,
//! SQL error text, transaction handle or prepared statement crosses the wire.
//! An operator can have the error text written to a file: see `log`.
mod adopt;
mod log;
mod migrations;
mod mysql;
mod open;
pub(crate) mod pg;
mod sqlite;

use crate::flight::Flight;
pub use log::Log;
use open::{Control, Open};
use std::collections::VecDeque;
use std::path::Path;
use std::slice::Iter;
use std::sync::Arc;
use std::time::Instant;

const INVALID: &str = "invalid_sql";
/// Changing a large table takes a while. The host ends it sooner when the
/// program that asked has less time.
const LONG: std::time::Duration = std::time::Duration::from_secs(900);
const BIND: &str = "sql_bind";
const LIMIT: &str = "sql_limit";
const ERROR: &str = "sql_error";
const UNAVAILABLE: &str = "database_unavailable";
/// Refused until the open transaction is over: nothing could undo it.
pub const OPEN: &str = "transaction_open";
/// The first field of a reply after which everything is undone.
const UNDONE: [&str; 3] = ["refused", "dry", "failed"];
const MAX_PARAMS: usize = 256;
const MAX_SQL: usize = 65536;
const CACHE_SIZE: usize = 64;
/// The statements that `sql.sent` gives, and how much of each.
const KEPT: usize = 100;
const KEPT_CHARS: usize = 300;
type Result<T> = std::result::Result<T, &'static str>;

pub struct Storage {
    backend: Backend,
    /// `atomic` in kscript/sql began it and nothing has ended it yet.
    open: Option<Open>,
    log: Option<Log>,
    sent: Sent,
}

/// What this worker has sent to the database, so that a test can count the
/// queries of a page. Statement texts only, never their values.
#[derive(Default)]
struct Sent {
    count: u64,
    last: VecDeque<String>,
}

impl Sent {
    fn keep(&mut self, statement: &Statement) {
        self.count += 1;
        if self.last.len() == KEPT {
            self.last.pop_front();
        }
        self.last
            .push_back(statement.text.chars().take(KEPT_CHARS).collect());
    }

    fn reply(&self) -> Vec<String> {
        std::iter::once(self.count.to_string())
            .chain(self.last.iter().cloned())
            .collect()
    }
}

enum Backend {
    /// A SQLite file with tables that KScript did not make, or that other
    /// people of this machine can open. Only `sql.adopt` reads it.
    Closed(String),
    Sqlite(sqlite::Sqlite),
    Postgres(Box<pg::Postgres>),
    Mysql(Box<mysql::Mysql>),
}

impl Storage {
    #[cfg(test)]
    fn open(url: &str) -> Result<Self> {
        Self::open_with(url, None, false)
    }

    /// As the host marks the provider of `kscript db`.
    #[cfg(test)]
    pub(super) fn by_operator(&mut self) {
        match &mut self.backend {
            Backend::Sqlite(db) => db.operator = true,
            Backend::Postgres(db) => db.operator = true,
            _ => (),
        }
    }

    /// `ca` names the only authority to trust for a PostgreSQL TLS connection.
    pub fn open_with(url: &str, ca: Option<&str>, private: bool) -> Result<Self> {
        Self::open_logged(url, ca, private, None)
    }

    /// As `open_with`, with the file for what the driver says.
    pub fn open_logged(
        url: &str,
        ca: Option<&str>,
        private: bool,
        log: Option<Log>,
    ) -> Result<Self> {
        said::start();
        let backend = Self::backend(url, ca, private);
        if let (Some(log), Err(_)) = (&log, &backend) {
            said::heard().iter().for_each(|text| log.add("open", text));
        }
        Ok(Self {
            backend: backend?,
            open: None,
            log,
            sent: Sent::default(),
        })
    }

    fn backend(url: &str, ca: Option<&str>, private: bool) -> Result<Backend> {
        let backend = if url.starts_with("postgres://") || url.starts_with("postgresql://") {
            Backend::Postgres(Box::new(pg::Postgres::open(url, ca, private)?))
        } else if url.starts_with("mysql://") || url.starts_with("mariadb://") {
            Backend::Mysql(Box::new(mysql::Mysql::open(url, ca, private)?))
        } else if ca.is_none() && Path::new(url).is_absolute() {
            match sqlite::Sqlite::open(url) {
                Ok(db) => Backend::Sqlite(db),
                Err(adopt::FOREIGN | adopt::MODE) => Backend::Closed(url.into()),
                Err(code) => return Err(code),
            }
        } else {
            return Err("invalid_database");
        };
        Ok(backend)
    }

    #[cfg(test)]
    fn call(&mut self, fields: &[String]) -> Result<Vec<String>> {
        self.run(fields, None)
    }

    /// The process has to end: see `pg::Target::lost`.
    pub fn lost(&self) -> bool {
        matches!(&self.backend, Backend::Postgres(db) if db.target.lost)
    }

    /// When an open transaction ends by itself.
    pub fn deadline(&self) -> Option<Instant> {
        self.open.as_ref().and_then(Open::waiting)
    }

    /// Whether `op` has to wait until the open transaction is over.
    pub fn refuses(&mut self, op: &str) -> bool {
        self.open.as_mut().map(|open| open.refuse(op)).is_some()
    }

    /// The deadline passed and nobody asked for anything.
    pub fn expire(&mut self) {
        if let Some(open) = &mut self.open {
            match &mut self.backend {
                Backend::Closed(_) => (),
                Backend::Sqlite(db) => open.end(db, open::EXPIRED),
                Backend::Postgres(db) => open.end(&mut **db, open::EXPIRED),
                Backend::Mysql(db) => open.end(&mut **db, open::EXPIRED),
            }
        }
    }

    /// The run or request that used this worker is over.
    pub fn done(&mut self) {
        self.expire();
        self.open = None;
    }

    pub fn run(&mut self, fields: &[String], flight: Option<&Arc<Flight>>) -> Result<Vec<String>> {
        said::start();
        let reply = self.answer(fields, flight);
        // Also the reply of a migration that stopped at a statement. What
        // was tried again and then worked is no failure.
        let failed = match &reply {
            Ok(reply) => reply.first().is_some_and(|first| first == "failed"),
            Err(_) => true,
        };
        if let (Some(log), true) = (&self.log, failed) {
            said::heard()
                .iter()
                .for_each(|text| log.add(&fields[0], text));
        }
        self.tell(fields, reply)
    }

    fn answer(&mut self, fields: &[String], flight: Option<&Arc<Flight>>) -> Result<Vec<String>> {
        // It reads this worker's memory, so it needs no database.
        if fields.first().is_some_and(|op| op == "sql.sent") {
            return match fields.len() {
                1 => Ok(self.sent.reply()),
                _ => Err(INVALID),
            };
        }
        let request = Request::parse(fields)?;
        if let Backend::Closed(path) = &self.backend {
            if let Request::Adopt(copy) = request {
                let reply = adopt::adopt(path, copy)?;
                self.backend = Backend::Sqlite(sqlite::Sqlite::open(path)?);
                return Ok(reply);
            }
            // Another worker may have opened it since.
            let opened = sqlite::Sqlite::open(path)?;
            self.backend = Backend::Sqlite(opened);
        }
        let request = match request {
            Request::Control(step) => {
                return match &mut self.backend {
                    Backend::Closed(_) => Err(adopt::FOREIGN),
                    Backend::Sqlite(db) => Open::control(&mut self.open, db, step),
                    Backend::Postgres(db) => Open::control(&mut self.open, &mut **db, step),
                    Backend::Mysql(db) => Open::control(&mut self.open, &mut **db, step),
                };
            }
            Request::Adopt(_) => return Err("adopted"),
            request => request,
        };
        match &request {
            Request::Query(s) | Request::Execute(s) | Request::Returning(s) => self.sent.keep(s),
            Request::Transaction(batch) => batch.iter().for_each(|s| self.sent.keep(s)),
            _ => {}
        }
        if let Some(open) = &mut self.open {
            // Its own history belongs to no other transaction.
            if matches!(request, Request::Migrations(_)) {
                open.refuse(&fields[0]);
                return Err(OPEN);
            }
            return match &mut self.backend {
                Backend::Closed(_) => Err(adopt::FOREIGN),
                Backend::Sqlite(db) => {
                    open.check(db)?;
                    let result = db.inside(request, flight, open.until);
                    open.settle(db, result)
                }
                Backend::Postgres(db) => {
                    open.check(&mut **db)?;
                    let result = db.run(request, flight.map(Arc::as_ref), Some(open.until));
                    open.settle(&mut **db, result)
                }
                Backend::Mysql(db) => {
                    open.check(&mut **db)?;
                    let result = db.run(request, flight.map(Arc::as_ref), Some(open.until));
                    open.settle(&mut **db, result)
                }
            };
        }
        match &mut self.backend {
            Backend::Closed(_) => Err(adopt::FOREIGN),
            Backend::Sqlite(db) => match flight {
                Some(flight) => db.read(request, flight),
                None => db.run(request),
            },
            Backend::Postgres(db) => db.run(request, flight.map(Arc::as_ref), None),
            Backend::Mysql(db) => db.run(request, flight.map(Arc::as_ref), None),
        }
    }

    /// What a reply says beside what the request gave.
    fn tell(&self, fields: &[String], reply: Result<Vec<String>>) -> Result<Vec<String>> {
        let about = match &self.backend {
            Backend::Closed(_) => return reply,
            Backend::Sqlite(_) => ["sqlite", "local"],
            Backend::Postgres(db) => ["postgres", if db.target.local { "local" } else { "remote" }],
            Backend::Mysql(db) => ["mysql", if db.local() { "local" } else { "remote" }],
        };
        let Some(op) = fields.first() else {
            return reply;
        };
        let status = op == "sql.status";
        // The names that `Request::Migrations` is made from.
        let migration = matches!(
            op.as_str(),
            "sql.migrate"
                | "sql.rollback"
                | "sql.verify"
                | "sql.status"
                | "sql.change"
                | "sql.apply"
        );
        let failed = |reply: &Vec<String>| reply.first().is_some_and(|first| first == "failed");
        if migration && reply.as_ref().is_ok_and(failed) {
            let developing = std::env::var_os("KSCRIPT_DEVELOPING").is_some_and(|v| v == "1");
            if let Some(text) = said::shown(developing, about[1] == "local") {
                crate::wire::note(format!("the database says: {text}"));
            }
        }
        if !status {
            return reply;
        }
        let about = about.map(str::to_owned).into_iter();
        reply.map(|reply| about.chain(reply).collect())
    }
}

/// What the database said about the statement of a migration that failed. It
/// can quote a row, so it is only written for a person who develops against a
/// database on this machine.
mod said {
    use std::{cell::RefCell, sync::Mutex};

    static LAST: Mutex<String> = Mutex::new(String::new());

    /// What the thread of this request heard, for the log.
    const HEARD: usize = 4;
    thread_local! {
        static LINES: RefCell<Vec<String>> = const { RefCell::new(Vec::new()) };
    }

    pub(super) fn start() {
        LINES.with_borrow_mut(Vec::clear);
    }

    pub(super) fn heard() -> Vec<String> {
        LINES.with_borrow_mut(std::mem::take)
    }

    /// Cleaned as the host cleans what it prints.
    pub(super) fn keep(text: &str) {
        let hidden = |c: char| {
            c.is_control()
                || matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
        };
        let text = text.chars().take(500);
        let text: String = text
            .map(|c| if hidden(c) { '\u{fffd}' } else { c })
            .collect();
        LINES.with_borrow_mut(|lines| {
            if !text.is_empty() && lines.len() < HEARD && lines.last() != Some(&text) {
                lines.push(text.clone());
            }
        });
        *LAST.lock().unwrap_or_else(|e| e.into_inner()) = text;
    }

    pub(super) fn forget() {
        keep("");
    }

    pub(super) fn shown(developing: bool, local: bool) -> Option<String> {
        let text = std::mem::take(&mut *LAST.lock().unwrap_or_else(|e| e.into_inner()));
        (developing && local && !text.is_empty()).then_some(text)
    }

    #[cfg(test)]
    #[test]
    fn only_a_person_who_develops_on_this_machine_is_told() {
        for (developing, local) in [(false, true), (true, false), (false, false), (true, true)] {
            keep("no such\ntable\u{1b}\u{202e}\u{2028}\u{2029}\u{2066}");
            let expected = (developing && local)
                .then(|| format!("no such{0}table{0}{0}{0}{0}{0}", '\u{fffd}'));
            assert_eq!(shown(developing, local), expected);
            assert_eq!(shown(true, true), None);
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum Value<'a> {
    Null,
    Text(&'a str),
    Int(i64),
    Float(f64),
    Bool(bool),
}

fn value(field: &str) -> Result<Value<'_>> {
    match field {
        "n" => Ok(Value::Null),
        "b0" => Ok(Value::Bool(false)),
        "b1" => Ok(Value::Bool(true)),
        // PostgreSQL has no text with this character, and SQLite ends a text
        // there when it compares.
        _ if field.starts_with('t') && !field.contains('\0') => Ok(Value::Text(&field[1..])),
        _ if field.starts_with('i') => field[1..].parse().map(Value::Int).map_err(|_| BIND),
        _ if field.starts_with('f') => field[1..]
            .parse::<f64>()
            .ok()
            .filter(|n| n.is_finite())
            .map(Value::Float)
            .ok_or(BIND),
        _ => Err(BIND),
    }
}

// Reserve space for the transport's reply header and reject an oversized result
// as a whole. In particular a missing final row must never look like success.
struct Rows {
    fields: Vec<String>,
    bytes: usize,
}

impl Rows {
    fn new<'a>(names: impl ExactSizeIterator<Item = &'a str>) -> Result<Self> {
        if names.len() == 0 || names.len() > 128 {
            return Err(INVALID);
        }
        let mut rows = Self {
            fields: vec![names.len().to_string()],
            bytes: 64,
        };
        for name in names {
            if name.is_empty() || rows.fields[1..].iter().any(|s| s == name) {
                return Err("sql_columns");
            }
            rows.push(name.to_string())?;
        }
        Ok(rows)
    }

    fn push(&mut self, field: String) -> Result<()> {
        self.bytes += 4 + field.len();
        if self.fields.len() >= 8190 || self.bytes > 1 << 20 {
            return Err(LIMIT);
        }
        self.fields.push(field);
        Ok(())
    }

    /// A script holds these rows as `{name: value, ...}` objects, repeating
    /// every name, and its values are capped by their printed size. A write
    /// must fail here, inside the transaction, and not in the script after it.
    fn fits_script(&self) -> Result<()> {
        // The cap less room for the enclosing result object.
        const PRINTED: usize = (1 << 20) - 64;
        let width = self.fields[0].parse::<usize>().unwrap();
        // Braces, separators and every `name: `.
        let names: usize = self.fields[1..=width].iter().map(|n| n.len() + 4).sum();
        let mut total = 0;
        for row in self.cells().chunks(width) {
            total += names + 2;
            for cell in row {
                total += match cell.as_bytes()[0] {
                    b'n' => 4,
                    b'b' => 5,
                    // Scripts print floats without an exponent: 1e300 is long.
                    b'f' => cell[1..]
                        .parse::<f64>()
                        .map_or(0, |n| n.to_string().len() + 2),
                    _ => cell.len() - 1,
                };
            }
            if total > PRINTED {
                return Err(LIMIT);
            }
        }
        Ok(())
    }

    fn cells(&self) -> &[String] {
        &self.fields[1 + self.fields[0].parse::<usize>().unwrap()..]
    }
}

trait Driver {
    fn execute(&mut self, text: &str, args: &[Value<'_>]) -> Result<u64>;
    /// Whether a change of tables can be taken back. MySQL saves each at once,
    /// so what has to be refused is refused before it runs.
    fn undoable(&self) -> bool {
        true
    }
    fn query(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows>;
    /// A write that yields rows. Callers run it inside a transaction.
    fn returning(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows>;
    fn schema(&mut self) -> Result<Rows>;
    /// The names of every table, the history too.
    fn tables(&mut self) -> Result<Rows>;
    /// Whether a migration ever ran here.
    fn recorded(&mut self) -> Result<bool>;
    /// Replace `table` with a copy that `statements` make and `rename` names:
    /// see `migrations::REBUILD`. `dropped` holds the columns it leaves out.
    fn rebuild(
        &mut self,
        table: &str,
        dropped: &str,
        statements: &[&str],
        rename: &str,
    ) -> Result<()>;
    fn drop_table(&mut self, quoted: &str) -> Result<()>;
    /// Drops the views that one of these statements makes, before a fresh
    /// start makes them again. A view of somebody else stays.
    fn drop_views(&mut self, statements: &[&str]) -> Result<()>;
    /// Every table in detail.
    fn describe(&mut self) -> Result<Vec<String>>;
    /// The tables that would not be as they are now if these statements had
    /// made them.
    fn differs(&mut self, statements: &[&str]) -> Result<Vec<String>>;
}

struct Statement<'a> {
    text: &'a str,
    args: Vec<Value<'a>>,
}

enum Request<'a> {
    Query(Statement<'a>),
    Execute(Statement<'a>),
    Returning(Statement<'a>),
    Transaction(Vec<Statement<'a>>),
    Migrations(migrations::Plan<'a>),
    Control(Control),
    /// What stands after the name of the file in the name of its copy.
    Adopt(&'a str),
    Describe,
}

fn count(fields: &mut Iter<'_, String>, max: usize) -> Result<usize> {
    fields
        .next()
        .and_then(|n| n.parse().ok())
        .filter(|n| *n <= max)
        .ok_or(INVALID)
}

// Accept one application-authored statement. Neither SQL comments nor a quoted
// literal can be used to smuggle in a second statement. Bind all data separately.
/// The next word, name in quotes or sign of a statement, without its quotes,
/// and the text after it. Comments are no words.
fn word(mut text: &str) -> (String, &str) {
    loop {
        text = text.trim_start();
        let (end, skip) = match text.get(..2) {
            Some("--") => ('\n'.to_string(), 2),
            Some("/*") => ("*/".into(), 2),
            _ => break,
        };
        let rest = &text[skip..];
        text = rest.find(&end).map_or("", |at| &rest[at + end.len()..]);
    }
    let Some(first) = text.chars().next() else {
        return (String::new(), "");
    };
    let close = match first {
        '"' | '\'' | '`' => first,
        '[' => ']',
        _ => {
            let plain = |c: char| c.is_alphanumeric() || c == '_' || c == '$';
            let end = text.find(|c| !plain(c)).unwrap_or(text.len());
            let end = if end == 0 { first.len_utf8() } else { end };
            return (text[..end].into(), &text[end..]);
        }
    };
    let mut name = String::new();
    let mut rest = text[1..].chars();
    while let Some(c) = rest.next() {
        // Twice is the sign itself.
        if c == close && (close == ']' || !rest.as_str().starts_with(close)) {
            break;
        }
        if c == close {
            rest.next();
        }
        name.push(c);
    }
    (name, rest.as_str())
}

/// Whether the statement is `CREATE VIEW` of this name, in any schema.
fn makes_view(text: &str, name: &str) -> bool {
    let (create, rest) = word(text);
    let (view, mut rest) = word(rest);
    if !create.eq_ignore_ascii_case("CREATE") || !view.eq_ignore_ascii_case("VIEW") {
        return false;
    }
    let (mut made, mut after) = word(rest);
    if made.eq_ignore_ascii_case("IF") && word(after).0.eq_ignore_ascii_case("NOT") {
        rest = word(word(after).1).1;
        (made, after) = word(rest);
    }
    let (dot, after) = word(after);
    if dot == "." {
        made = word(after).0;
    }
    made.eq_ignore_ascii_case(name)
}

fn sql<'a>(source: &'a str, allowed: &[&str]) -> Result<&'a str> {
    let text = source.trim().strip_suffix(';').unwrap_or(source.trim());
    checked(text, allowed, false)
}

/// Whether the text begins with these words.
fn begins(text: &str, words: &[&str]) -> bool {
    let mut found = text.split_ascii_whitespace();
    words
        .iter()
        .all(|word| found.next().is_some_and(|w| w.eq_ignore_ascii_case(word)))
}

/// The next word of a statement as the server reads it, where a comment is a
/// space. Empty where something else comes.
fn next_word(text: &str) -> (&str, &str) {
    let space = |c: char| c.is_ascii_whitespace() || c == '\x0b';
    let mut rest = text.trim_start_matches(space);
    loop {
        if let Some(comment) = rest.strip_prefix("--") {
            let end = comment.find(['\n', '\r']).unwrap_or(comment.len());
            rest = comment[end..].trim_start_matches(space);
        } else if rest.starts_with("/*") {
            // PostgreSQL counts one comment inside another.
            let (mut deep, mut at) = (0_u32, 0);
            let bytes = rest.as_bytes();
            while at < bytes.len() {
                match bytes.get(at..at + 2) {
                    Some(b"/*") => (deep, at) = (deep + 1, at + 2),
                    Some(b"*/") => (deep, at) = (deep - 1, at + 2),
                    _ => at += 1,
                }
                if deep == 0 {
                    break;
                }
            }
            rest = rest.get(at..).unwrap_or("").trim_start_matches(space);
        } else {
            break;
        }
    }
    let end = rest
        .find(|c: char| !c.is_ascii_alphanumeric() && c != '_')
        .unwrap_or(rest.len());
    rest.split_at(end)
}

/// Whether the statement makes a function or a procedure.
fn creates_routine(text: &str) -> bool {
    let (create, rest) = next_word(text);
    let (mut kind, rest) = next_word(rest);
    if kind.eq_ignore_ascii_case("OR") {
        kind = next_word(next_word(rest).1).0;
    }
    create.eq_ignore_ascii_case("CREATE")
        && ["FUNCTION", "PROCEDURE"]
            .iter()
            .any(|routine| kind.eq_ignore_ascii_case(routine))
}

/// A function that may have `;` in its body: `OR REPLACE`, so that a fresh
/// start can make it again, as it drops no function.
fn makes_function(text: &str) -> bool {
    begins(text, &["CREATE", "OR", "REPLACE", "FUNCTION"])
}

/// A statement of a migration. The bodies of a trigger of SQLite and of a
/// function of PostgreSQL have `;` inside. Each database runs one statement of
/// a text and no more.
fn step<'a>(source: &'a str, allowed: &[&str]) -> Result<&'a str> {
    let body = begins(source, &["CREATE", "TRIGGER"]) || makes_function(source);
    let text = source.trim().strip_suffix(';').unwrap_or(source.trim());
    checked(text, allowed, body)
}

fn checked<'a>(text: &'a str, allowed: &[&str], body: bool) -> Result<&'a str> {
    let verb = text.split_ascii_whitespace().next().ok_or(INVALID)?;
    let lower = text.to_ascii_lowercase();
    if text.len() > MAX_SQL
        || text.contains('\0')
        || (!body && text.contains(';'))
        || !allowed.iter().any(|v| verb.eq_ignore_ascii_case(v))
        || lower.contains("_kscript_migrations")
        // PostgreSQL's escaped identifiers can spell any name.
        || lower.contains("u&\"")
    {
        return Err(INVALID);
    }
    Ok(text)
}

fn statement<'a>(fields: &mut Iter<'a, String>, verbs: &[&str]) -> Result<Statement<'a>> {
    let text = sql(fields.next().ok_or(INVALID)?, verbs)?;
    let len = count(fields, MAX_PARAMS)?;
    if len > fields.len() {
        return Err(BIND);
    }
    let args = fields
        .take(len)
        .map(|f| value(f))
        .collect::<Result<Vec<_>>>()?;
    Ok(Statement { text, args })
}

impl<'a> Request<'a> {
    fn parse(fields: &'a [String]) -> Result<Self> {
        const WRITE: &[&str] = &["INSERT", "UPDATE", "DELETE"];
        let mut fields = fields.iter();
        let op = fields.next().ok_or(INVALID)?.as_str();
        let request = match op {
            "sql.query" => Self::Query(statement(&mut fields, &["SELECT"])?),
            "sql.execute" => Self::Execute(statement(&mut fields, WRITE)?),
            "sql.executeReturning" => Self::Returning(statement(
                &mut fields,
                &["INSERT", "UPDATE", "DELETE", "WITH"],
            )?),
            "sql.transaction" if fields.len() > 0 => {
                let mut batch = Vec::new();
                while fields.len() > 0 {
                    if batch.len() >= 128 {
                        return Err(LIMIT);
                    }
                    batch.push(statement(&mut fields, WRITE)?);
                }
                Self::Transaction(batch)
            }
            "sql.begin" | "sql.commit" | "sql.undo" => {
                Self::Control(Control::parse(op, fields.next().ok_or(INVALID)?)?)
            }
            "sql.describe" => Self::Describe,
            "sql.adopt" => Self::Adopt(fields.next().ok_or(INVALID)?),
            "sql.migrate" | "sql.rollback" | "sql.verify" | "sql.status" | "sql.change"
            | "sql.apply" => Self::Migrations(migrations::Plan::parse(op, &mut fields)?),
            _ => return Err(INVALID),
        };
        if fields.len() != 0 {
            return Err(INVALID);
        }
        Ok(request)
    }

    fn atomic(&self) -> bool {
        // Returned rows can exceed a limit after the write. Roll back then.
        matches!(
            self,
            Self::Returning(_) | Self::Transaction(_) | Self::Migrations(_) | Self::Describe
        )
    }

    /// Whether a reply means that nothing may be saved.
    fn tentative(&self) -> bool {
        matches!(self, Self::Migrations(_))
    }

    fn apply(self, db: &mut impl Driver) -> Result<Vec<String>> {
        let affected = match self {
            Self::Query(s) => return Ok(db.query(s.text, &s.args)?.fields),
            Self::Returning(s) => {
                let rows = db.returning(s.text, &s.args)?;
                rows.fits_script()?;
                return Ok(rows.fields);
            }
            Self::Execute(s) => db.execute(s.text, &s.args)?,
            Self::Transaction(batch) => {
                let mut total = 0_u64;
                for s in batch {
                    total = total
                        .checked_add(db.execute(s.text, &s.args)?)
                        .ok_or(LIMIT)?;
                }
                total
            }
            Self::Migrations(plan) => return plan.answer(db),
            Self::Describe => return db.describe(),
            Self::Control(_) | Self::Adopt(_) => return Err(INVALID),
        };
        Ok(vec![affected.to_string()])
    }
}

#[cfg(test)]
mod tests;
