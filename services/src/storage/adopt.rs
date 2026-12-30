//! A SQLite file that something else made, such as the C# KScript. Nothing
//! reads or writes it until a person asks for `kscript db adopt`. That keeps a
//! copy, and changes no table and no row.
use super::sqlite::{ID, STATEMENT, error, guard};
use super::{Driver, ERROR, INVALID, Result, Rows, UNAVAILABLE};
use rusqlite::{Connection, OpenFlags, TransactionBehavior, backup::Backup};
use std::collections::BTreeSet;
use std::path::Path;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

/// It has tables, and no KScript marked it.
pub(super) const FOREIGN: &str = "not_adopted";
/// Other people of this machine can open the file.
pub(super) const MODE: &str = "file_mode";
const TABLES: usize = 256;
const COLUMNS: [&str; 12] = [
    "table", "part", "name", "type", "flag", "value", "place", "columns", "to", "keys", "rule",
    "sql",
];

/// Copies the file beside itself, with `copy` after its name, and marks it.
pub(super) fn adopt(path: &str, copy: &str) -> Result<Vec<String>> {
    let plain = |c: char| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_');
    if copy.is_empty() || copy.len() > 200 || copy.starts_with('.') || !copy.chars().all(plain) {
        return Err(INVALID);
    }
    let mut name = Path::new(path).file_name().ok_or(INVALID)?.to_owned();
    name.push(".");
    name.push(copy);
    let copy = Path::new(path).with_file_name(name);
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let meta = std::fs::symlink_metadata(path).map_err(|_| UNAVAILABLE)?;
        if meta.mode() & 0o077 != 0 {
            return Err(MODE);
        }
    }
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NOFOLLOW;
    let mut db = Connection::open_with_flags(path, flags).map_err(|_| UNAVAILABLE)?;
    db.busy_timeout(Duration::from_secs(3)).map_err(error)?;
    db.execute_batch("PRAGMA trusted_schema=OFF")
        .map_err(error)?;
    // Nobody writes from here until it is marked, so the copy misses nothing.
    let tx = db
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(error)?;
    let text = |sql: &str| tx.query_row(sql, [], |row| row.get::<_, String>(0));
    let number = |sql: &str| tx.query_row(sql, [], |row| row.get::<_, i32>(0));
    if number("PRAGMA application_id").map_err(error)? != 0 {
        return Err("invalid_database");
    }
    if text("PRAGMA integrity_check(1)").map_err(error)? != "ok" {
        return Err("damaged");
    }
    if broken(&tx)? {
        return Err("sql_constraint");
    }
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    options.open(&copy).map_err(|_| "copy_exists")?;
    let copied = || -> Result<()> {
        let source = Connection::open_with_flags(path, flags).map_err(error)?;
        let mut target = Connection::open_with_flags(&copy, flags).map_err(error)?;
        let backup = Backup::new(&source, &mut target).map_err(error)?;
        backup
            .run_to_completion(1024, Duration::ZERO, None)
            .map_err(error)
    };
    if let Err(code) = copied() {
        let _ = std::fs::remove_file(&copy);
        return Err(code);
    }
    tx.pragma_update(None, "application_id", ID)
        .map_err(error)?;
    tx.commit().map_err(error)?;
    Ok(vec![])
}

/// Whether a row points to one that is not there.
pub(super) fn broken(db: &Connection) -> Result<bool> {
    let mut check = db.prepare("PRAGMA foreign_key_check").map_err(error)?;
    check.exists([]).map_err(error)
}

struct Part {
    table: String,
    part: &'static str,
    name: String,
    kind: String,
    flag: bool,
    value: Option<String>,
    place: i64,
    /// One name on each line.
    columns: String,
    to: String,
    keys: String,
    rule: String,
    sql: String,
}

impl Part {
    fn new(table: &str, part: &'static str, name: String) -> Self {
        Self {
            table: table.into(),
            part,
            name,
            kind: String::new(),
            flag: false,
            value: None,
            place: 0,
            columns: String::new(),
            to: String::new(),
            keys: String::new(),
            rule: String::new(),
            sql: String::new(),
        }
    }

    fn cells(self) -> Vec<String> {
        let text = |value: String| format!("t{value}");
        vec![
            text(self.table),
            text(self.part.into()),
            text(self.name),
            text(self.kind),
            if self.flag { "b1" } else { "b0" }.into(),
            self.value.map_or("n".into(), text),
            format!("i{}", self.place),
            text(self.columns),
            text(self.to),
            text(self.keys),
            text(self.rule),
            text(self.sql),
        ]
    }
}

fn quoted(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

/// Every row of a statement of this file, through `read`.
fn all<T>(
    db: &Connection,
    sql: &str,
    read: impl FnMut(&rusqlite::Row<'_>) -> rusqlite::Result<T>,
) -> Result<Vec<T>> {
    let mut statement = db.prepare(sql).map_err(error)?;
    let rows = statement.query_map([], read).map_err(error)?;
    rows.collect::<rusqlite::Result<_>>().map_err(error)
}

fn parts(db: &Connection) -> Result<Vec<Part>> {
    let made = all(
        db,
        "SELECT type, name, tbl_name, coalesce(sql, '') FROM sqlite_schema
        WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\' AND name <> '_kscript_migrations'
        ORDER BY type DESC, name",
        |row| {
            let get = |at| row.get::<_, String>(at);
            Ok((get(0)?, get(1)?, get(2)?, get(3)?))
        },
    )?;
    let mut parts = vec![];
    for (kind, name, table, sql) in &made {
        if matches!(kind.as_str(), "view" | "trigger") {
            let mut part = Part::new(table, "other", name.clone());
            part.kind.clone_from(kind);
            part.sql.clone_from(sql);
            parts.push(part);
        }
    }
    let tables: Vec<_> = made.iter().filter(|made| made.0 == "table").collect();
    if tables.len() > TABLES {
        return Err(super::LIMIT);
    }
    for (_, table, _, sql) in tables {
        let mut part = Part::new(table, "table", table.clone());
        part.flag = words(sql).iter().any(|word| word == "AUTOINCREMENT");
        part.sql.clone_from(sql);
        parts.push(part);
        let of = quoted(table);
        parts.extend(all(db, &format!("PRAGMA table_xinfo({of})"), |row| {
            let mut part = Part::new(table, "column", row.get(1)?);
            part.kind = row.get(2)?;
            part.place = row.get(5)?;
            part.flag = row.get::<_, i64>(3)? == 0 && part.place == 0;
            part.value = row.get(4)?;
            if row.get::<_, i64>(6)? != 0 {
                part.rule = "computed".into();
            }
            Ok(part)
        })?);
        let list = all(db, &format!("PRAGMA index_list({of})"), |row| {
            let mut part = Part::new(table, "index", row.get(1)?);
            part.flag = row.get::<_, i64>(2)? != 0;
            part.kind = row.get(3)?;
            if row.get::<_, i64>(4)? != 0 {
                part.rule = "partial".into();
            }
            Ok(part)
        })?;
        for mut index in list {
            let name = quoted(&index.name);
            let columns = all(db, &format!("PRAGMA index_xinfo({name})"), |row| {
                let key = row.get::<_, i64>(5)? != 0;
                let column = row.get::<_, Option<String>>(2)?;
                let plain = row.get::<_, i64>(3)? == 0;
                Ok(key.then_some((column, plain)))
            })?;
            let columns: Vec<_> = columns.into_iter().flatten().collect();
            if columns.iter().any(|(name, plain)| name.is_none() || !plain) {
                index.rule = "expression".into();
            }
            let names: Vec<_> = columns.into_iter().filter_map(|(name, _)| name).collect();
            index.columns = names.join("\n");
            let sql = made.iter().find(|m| m.0 == "index" && m.1 == index.name);
            index.sql = sql.map(|made| made.3.clone()).unwrap_or_default();
            parts.push(index);
        }
        let keys = all(db, &format!("PRAGMA foreign_key_list({of})"), |row| {
            let get = |at| row.get::<_, Option<String>>(at);
            Ok((
                row.get::<_, i64>(0)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                get(4)?.unwrap_or_default(),
                get(5)?.unwrap_or_default(),
                get(6)?.unwrap_or_default(),
            ))
        })?;
        for (id, to, from, key, update, delete) in keys {
            if let Some(last) = parts.last_mut()
                && last.part == "reference"
                && last.table == *table
                && last.place == id
            {
                last.columns += &format!("\n{from}");
                last.keys += &format!("\n{key}");
                continue;
            }
            let mut part = Part::new(table, "reference", String::new());
            part.place = id;
            part.columns = from;
            part.to = to;
            part.keys = key;
            part.kind = update;
            part.rule = delete;
            parts.push(part);
        }
    }
    Ok(parts)
}

/// Every table as rows, for the first migration of an adopted file.
pub(super) fn describe(db: &Connection) -> Result<Vec<String>> {
    let mut rows = Rows::new(COLUMNS.into_iter())?;
    for part in parts(db)? {
        for cell in part.cells() {
            rows.push(cell)?;
        }
    }
    Ok(rows.fields)
}

/// The words of a statement outside names and texts, in capitals.
pub(super) fn words(sql: &str) -> Vec<String> {
    let mut out = vec![];
    let mut word = String::new();
    let mut end = None;
    for c in sql.chars().chain([' ']) {
        if let Some(close) = end {
            if c == close {
                end = None;
            }
            continue;
        }
        if c.is_ascii_alphanumeric() || c == '_' {
            word.push(c.to_ascii_uppercase());
            continue;
        }
        if !word.is_empty() {
            out.push(std::mem::take(&mut word));
        }
        end = match c {
            '"' | '\'' | '`' => Some(c),
            '[' => Some(']'),
            _ => None,
        };
    }
    out
}

/// How SQLite treats a declared type. A bool is a number to it.
fn affinity(kind: &str) -> &'static str {
    let kind = kind.to_ascii_uppercase();
    let has = |part: &str| kind.contains(part);
    if has("INT") {
        "NUMBER"
    } else if has("CHAR") || has("CLOB") || has("TEXT") {
        "TEXT"
    } else if kind.is_empty() || has("BLOB") {
        "BLOB"
    } else if has("REAL") || has("FLOA") || has("DOUB") {
        "REAL"
    } else {
        "NUMBER"
    }
}

/// What has to be the same for two tables to hold the same rows.
fn shape(parts: Vec<Part>) -> BTreeSet<(String, String)> {
    let mut out = BTreeSet::new();
    for part in parts {
        let about = match part.part {
            "table" => {
                let rules = ["CHECK", "COLLATE", "GENERATED", "STRICT", "ROWID"];
                let mut found = words(&part.sql);
                found.retain(|word| rules.contains(&word.as_str()));
                found.sort();
                format!("table {} {found:?}", part.flag)
            }
            "column" => {
                let value =
                    part.value
                        .map(|value| match value.trim().to_ascii_uppercase().as_str() {
                            "TRUE" => "1".into(),
                            "FALSE" => "0".into(),
                            "NULL" => String::new(),
                            _ => value.trim().to_owned(),
                        });
                format!(
                    "column {:?} {} {} {:?} {} {}",
                    part.name,
                    affinity(&part.kind),
                    part.flag,
                    value.filter(|value| !value.is_empty()),
                    part.place,
                    part.rule
                )
            }
            // SQLite names the index of a UNIQUE or PRIMARY KEY itself.
            "index" => format!(
                "index {:?} {} {:?} {}",
                if part.kind == "c" { &part.name } else { "" },
                part.flag,
                part.columns,
                part.rule
            ),
            "reference" => {
                let rule = |rule: &str| rule.replace("RESTRICT", "NO ACTION");
                format!(
                    "reference {:?} {:?} {:?} {} {}",
                    part.columns,
                    part.to,
                    part.keys,
                    rule(&part.kind),
                    rule(&part.rule)
                )
            }
            _ => continue,
        };
        out.insert((part.table, about));
    }
    out
}

pub(super) fn differs(db: &Connection, statements: &[&str]) -> Result<Vec<String>> {
    let made = Connection::open_in_memory().map_err(|_| ERROR)?;
    made.execute_batch("PRAGMA trusted_schema=OFF")
        .map_err(error)?;
    // Each runs as a statement of a migration does: one, under the same rules,
    // but a table of another program can call any function. Nothing that is
    // made here is kept.
    let (_, migrating) = guard(&made, true)?;
    migrating.store(true, Ordering::Relaxed);
    let until = Instant::now() + STATEMENT;
    made.progress_handler(10000, Some(move || Instant::now() >= until));
    for text in statements {
        Driver::execute(&mut &made, text, &[])?;
    }
    let (now, then) = (shape(parts(db)?), shape(parts(&made)?));
    let tables: BTreeSet<_> = now
        .symmetric_difference(&then)
        .map(|(table, _)| table.clone())
        .collect();
    Ok(tables.into_iter().collect())
}
