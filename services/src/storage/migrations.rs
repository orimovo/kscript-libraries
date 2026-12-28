use super::adopt::words;
use super::{Driver, INVALID, Iter, Result, UNAVAILABLE, Value, count, sql, step};
use sha2::{Digest, Sha256};

const STALE: &str = "stale_schema";
const HISTORY: &str =
    "SELECT version, checksum, schema_hash FROM _kscript_migrations ORDER BY version";
/// How many statements one direction of a migration may have.
const STATEMENTS: usize = 256;
/// In place of a statement: the ones after it replace a SQLite table with a
/// copy, up to the one that gives the copy its name. Then come the columns
/// that the copy leaves out, as in `REBUILD note,age`.
const REBUILD: &str = "REBUILD";
const RENAME: &str = "ALTER TABLE \"_kscript_new\" RENAME TO ";
const RECORD: &str =
    "INSERT INTO _kscript_migrations (version, checksum, schema_hash) VALUES ($1, $2, $3)";

struct Migration<'a> {
    up: Vec<&'a str>,
    down: Vec<&'a str>,
}

pub(super) struct Plan<'a> {
    op: &'a str,
    steps: Vec<Migration<'a>>,
    change: Option<Change<'a>>,
}

/// `sql.change`: what a person asked for on the command line.
struct Change<'a> {
    action: Action,
    dry: bool,
    /// The version the person saw. `losses` was made for that one.
    from: usize,
    /// How many versions to undo.
    take: usize,
    /// A query that finds a row when this version would lose data, unless the
    /// person said yes to it.
    losses: Vec<(usize, &'a str)>,
    /// `sql.apply`: a statement that fails is named in the reply.
    told: bool,
}

/// The place of the statement that stopped a version, from 1, and why.
type Stopped = (usize, &'static str);

impl Change<'_> {
    /// `sql.apply` says which statement stopped the change, in a reply that
    /// the caller undoes. A database that is busy or gone answers with its
    /// code, as for any request: it is tried again.
    fn stopped(&self, version: usize, (step, code): Stopped) -> Result<Vec<String>> {
        if !self.told || matches!(code, "sql_busy" | UNAVAILABLE) {
            return Err(code);
        }
        let failed = ["failed", &version.to_string(), &step.to_string(), code];
        Ok(failed.map(str::to_owned).to_vec())
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Action {
    Up,
    Down,
    /// Drops every table first.
    Fresh,
    /// The tables are there already. Records the versions and runs nothing.
    Baseline,
}

impl<'a> Change<'a> {
    fn parse(fields: &mut Iter<'a, String>, told: bool) -> Result<Self> {
        let action = match fields.next().map(String::as_str) {
            Some("up") => Action::Up,
            Some("down") => Action::Down,
            Some("fresh") => Action::Fresh,
            Some("baseline") => Action::Baseline,
            _ => return Err(INVALID),
        };
        let dry = count(fields, 1)? == 1;
        let from = count(fields, 256)?;
        let take = count(fields, 256)?;
        let len = count(fields, 1024)?;
        let losses = (0..len)
            .map(|_| {
                let version = count(fields, 256)?;
                Ok((version, sql(fields.next().ok_or(INVALID)?, &["SELECT"])?))
            })
            .collect::<Result<_>>()?;
        Ok(Self {
            action,
            dry,
            from,
            take,
            losses,
            told,
        })
    }
}

fn statements<'a>(fields: &mut Iter<'a, String>) -> Result<Vec<&'a str>> {
    let len = count(fields, STATEMENTS)?;
    if len == 0 || len > fields.len() {
        return Err(INVALID);
    }
    let list = fields
        .take(len)
        .map(|source| {
            if rebuilt(source).is_some() {
                return Ok(source.as_str());
            }
            step(
                source,
                &["CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE"],
            )
        })
        .collect::<Result<Vec<_>>>()?;
    for (at, text) in list.iter().enumerate() {
        if rebuilt(text).is_some() && !list[at..].iter().any(|text| text.starts_with(RENAME)) {
            return Err(INVALID);
        }
    }
    Ok(list)
}

/// The columns that a copy leaves out, when this stands for a copy.
fn rebuilt(text: &str) -> Option<&str> {
    let rest = text.strip_prefix(REBUILD)?;
    if rest.is_empty() {
        return Some(rest);
    }
    let plain = |c: char| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '_' | ',');
    rest.strip_prefix(' ')
        .filter(|names| names.chars().all(plain))
}

fn digest<'a>(values: impl Iterator<Item = &'a str>) -> String {
    let mut hash = Sha256::new();
    for value in values {
        hash.update((value.len() as u64).to_be_bytes());
        hash.update(value.as_bytes());
    }
    format!("{:x}", hash.finalize())
}

impl Migration<'_> {
    fn checksum(&self) -> String {
        // Empty SQL is prohibited. The empty field separates up from down.
        digest(
            self.up
                .iter()
                .copied()
                .chain([""])
                .chain(self.down.iter().copied()),
        )
    }
}

fn schema(db: &mut impl Driver) -> Result<String> {
    Ok(digest(db.schema()?.cells().iter().map(String::as_str)))
}

fn record(db: &mut impl Driver, version: usize, checksum: &str) -> Result<()> {
    let hash = schema(db)?;
    db.execute(
        RECORD,
        &[
            Value::Int(version as i64),
            Value::Text(checksum),
            Value::Text(&hash),
        ],
    )?;
    Ok(())
}

/// The tables as they are now are those of `version`.
fn place(db: &mut impl Driver, version: usize) -> Result<()> {
    let hash = schema(db)?;
    db.execute(
        "UPDATE _kscript_migrations SET schema_hash = $1 WHERE version = $2",
        &[Value::Text(&hash), Value::Int(version as i64)],
    )?;
    Ok(())
}

fn run(db: &mut impl Driver, statements: &[&str]) -> std::result::Result<(), Stopped> {
    let mut at = 0;
    while let Some(text) = statements.get(at) {
        at += 1;
        let step = at;
        // Only what this statement says is told.
        super::said::forget();
        let here = |code| (step, code);
        let Some(dropped) = rebuilt(text) else {
            db.execute(text, &[]).map_err(here)?;
            continue;
        };
        let rest = &statements[at..];
        let len = rest.iter().position(|text| text.starts_with(RENAME));
        let len = len.ok_or(INVALID).map_err(here)?;
        let table = rest[len][RENAME.len()..].trim_matches('"');
        db.rebuild(table, dropped, &rest[..len], rest[len])
            .map_err(here)?;
        at += len + 1;
    }
    Ok(())
}

fn quoted(name: &str) -> String {
    format!("\"{}\"", name.replace('"', "\"\""))
}

/// The tables of the application.
fn tables(db: &mut impl Driver) -> Result<Vec<String>> {
    let names = db.tables()?;
    let names = names.cells().iter().map(|cell| cell[1..].to_owned());
    Ok(names.filter(|name| name != "_kscript_migrations").collect())
}

impl<'a> Plan<'a> {
    pub(super) fn parse(op: &'a str, fields: &mut Iter<'a, String>) -> Result<Self> {
        let change = match op {
            "sql.change" | "sql.apply" => Some(Change::parse(fields, op == "sql.apply")?),
            _ => None,
        };
        let mut steps = Vec::new();
        while fields.len() > 0 {
            let version = count(fields, 256)?;
            if version != steps.len() + 1 {
                return Err(INVALID);
            }
            steps.push(Migration {
                up: statements(fields)?,
                down: statements(fields)?,
            });
        }
        // A project without migrations has a status too.
        if steps.is_empty() && op != "sql.status" {
            return Err(INVALID);
        }
        Ok(Self { op, steps, change })
    }

    /// Whether it may take longer than a usual statement.
    pub(super) fn patient(&self) -> bool {
        self.change.is_some()
    }

    /// Whether SQLite has to look away from foreign keys while this runs on a
    /// database of version `now`, and look at all of them at the end. Dropping
    /// a table would else delete the rows that point to it, or empty them.
    pub(super) fn rebuilds(&self, now: usize) -> bool {
        let apart = |list: &[&str]| {
            list.iter().any(|text| {
                rebuilt(text).is_some() || (self.change.is_some() && words(text)[0] == "DROP")
            })
        };
        let up = || self.steps.iter().skip(now).any(|step| apart(&step.up));
        let down = |take: usize| {
            let done = &self.steps[..now.min(self.steps.len())];
            done.iter().rev().take(take).any(|step| apart(&step.down))
        };
        match (&self.change, self.op) {
            (Some(change), _) => match change.action {
                Action::Up => up(),
                Action::Down => down(change.take),
                Action::Fresh => true,
                Action::Baseline => false,
            },
            (None, "sql.migrate") => up(),
            (None, "sql.rollback") => down(1),
            _ => false,
        }
    }

    pub(super) fn answer(&self, db: &mut impl Driver) -> Result<Vec<String>> {
        match &self.change {
            Some(change) => self.change(db, change),
            None if self.op == "sql.status" => self.status(db),
            None => Ok(vec![self.apply(db)?.to_string()]),
        }
    }

    /// What ran, compared with the migrations of the project. For each version
    /// that ran: which of them it is, or 0.
    fn status(&self, db: &mut impl Driver) -> Result<Vec<String>> {
        let tables = tables(db)?.len().to_string();
        let new = |tables| Ok(vec!["new".into(), tables]);
        if !db.recorded()? {
            return new(tables);
        }
        let history = db.query(HISTORY, &[])?;
        let rows = history.cells();
        let Some(last) = rows.chunks_exact(3).last() else {
            return new(tables);
        };
        let same = last[2] == format!("t{}", schema(db)?);
        let known: Vec<_> = self
            .steps
            .iter()
            .map(|step| format!("t{}", step.checksum()))
            .collect();
        let mut reply = vec![if same { "same" } else { "changed" }.into(), tables];
        for row in rows.chunks_exact(3).skip(1) {
            let at = known.iter().position(|checksum| *checksum == row[1]);
            reply.push(at.map_or(0, |at| at + 1).to_string());
        }
        Ok(reply)
    }

    /// Answers `done`, `dry` or `refused` and the version the database has.
    /// After `refused` come the losses nobody agreed to, by their number, or
    /// the names of the tables. The caller undoes all but `done`.
    fn change(&self, db: &mut impl Driver, change: &Change<'_>) -> Result<Vec<String>> {
        let atomic = db.undoable();
        // A dry run that nothing could undo runs no statement of a migration.
        let look = change.dry && !atomic;
        if !look {
            db.execute(
                "CREATE TABLE IF NOT EXISTS _kscript_migrations (
                version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, schema_hash TEXT NOT NULL)",
                &[],
            )?;
        }
        let mut refused = vec![];
        if change.action == Action::Fresh {
            let names = tables(db)?;
            // All are asked first: a search table may read the rows of another.
            for name in &names {
                let text = format!("SELECT 1 AS found FROM {} LIMIT 1", quoted(name));
                if change.take == 0 && !db.query(&text, &[])?.cells().is_empty() {
                    refused.push(name.clone());
                }
            }
            if atomic || (refused.is_empty() && !look) {
                let up: Vec<_> = self
                    .steps
                    .iter()
                    .flat_map(|step| &step.up)
                    .copied()
                    .collect();
                db.drop_views(&up)?;
                for name in &names {
                    db.drop_table(&quoted(name))?;
                }
                db.execute("DELETE FROM _kscript_migrations", &[])?;
            } else if !refused.is_empty() {
                let mut reply = vec!["refused".to_owned(), "0".into()];
                reply.append(&mut refused);
                return Ok(reply);
            }
        }
        // A fresh start that only looks begins at nothing.
        let empty = look && (change.action == Action::Fresh || !db.recorded()?);
        let mut current = if empty { None } else { self.current(db)? };
        // Whether this version has to be left out, and with it what follows.
        let mut lose = |db: &mut _, version: usize| -> Result<bool> {
            for (at, (_, text)) in change
                .losses
                .iter()
                .enumerate()
                .filter(|(_, (of, _))| *of == version)
            {
                match Driver::query(db, text, &[]) {
                    Ok(found) if found.cells().is_empty() => (),
                    Ok(_) => refused.push((at + 1).to_string()),
                    // What an earlier version makes is not there yet, so it
                    // holds nothing to lose.
                    Err("sql_no_table" | "sql_no_column") if look => (),
                    Err(code) => return Err(code),
                }
            }
            Ok(!atomic && !refused.is_empty())
        };
        match change.action {
            Action::Up | Action::Fresh => {
                if current.is_none() && !look {
                    // Store a baseline so the first rollback must restore the schema too.
                    record(db, 0, "")?;
                }
                let from = current.unwrap_or(0);
                // A fresh start may stop early, at a seeder. It still knows the
                // views that the later migrations make.
                let mut upto = self.steps.len();
                if change.action == Action::Fresh {
                    // `from` is one more than the number to run, and 0 is all.
                    if change.from > 0 {
                        upto = (change.from - 1).min(upto);
                    }
                } else if from < change.from {
                    // Somebody undid one that this person thinks is there.
                    return Err(STALE);
                }
                let mut reached = upto;
                for (index, step) in self.steps.iter().enumerate().take(upto).skip(from) {
                    if lose(db, index + 1)? && !look {
                        reached = index;
                        break;
                    }
                    if look {
                        continue;
                    }
                    if let Err(stopped) = run(db, &step.up) {
                        return change.stopped(index + 1, stopped);
                    }
                    record(db, index + 1, &step.checksum())?;
                }
                current = Some(reached);
            }
            Action::Down => {
                let from = current.unwrap_or(0);
                let to = from.checked_sub(change.take).ok_or(STALE)?;
                if to == from || from != change.from {
                    return Err(STALE);
                }
                let mut reached = to;
                for version in (to + 1..=from).rev() {
                    if lose(db, version)? && !look {
                        reached = version;
                        break;
                    }
                    if look {
                        continue;
                    }
                    if let Err(stopped) = run(db, &self.steps[version - 1].down) {
                        return change.stopped(version, stopped);
                    }
                    db.execute(
                        "DELETE FROM _kscript_migrations WHERE version = $1",
                        &[Value::Int(version as i64)],
                    )?;
                    // Each version is saved by itself, so the next request
                    // has to find the tables as this one left them.
                    if !atomic {
                        place(db, version - 1)?;
                    }
                }
                // A copy of a table, or a column that is back, is at another
                // place in the schema than before.
                if atomic {
                    place(db, to)?;
                }
                current = Some(reached);
            }
            Action::Baseline => {
                if current.is_some() {
                    return Err(STALE);
                }
                let all: Vec<_> = self.steps.iter().flat_map(|s| s.up.clone()).collect();
                refused = db.differs(&all)?;
                record(db, 0, "")?;
                for (index, step) in self.steps.iter().enumerate() {
                    record(db, index + 1, &step.checksum())?;
                }
                current = Some(self.steps.len());
            }
        }
        let word = match (refused.is_empty(), change.dry) {
            (false, _) => "refused",
            (true, true) => "dry",
            (true, false) => "done",
        };
        let mut reply = vec![word.to_owned(), current.unwrap_or(0).to_string()];
        reply.append(&mut refused);
        Ok(reply)
    }

    /// The version of the database, or none when nothing ran. The migrations
    /// that ran have to be the first ones of the plan, unchanged.
    fn current(&self, db: &mut impl Driver) -> Result<Option<usize>> {
        let history = db.query(HISTORY, &[])?;
        let rows = history.cells();
        let mut current = None;
        for (index, row) in rows.chunks_exact(3).enumerate() {
            let checksum = match index {
                0 => String::new(),
                _ => self.steps.get(index - 1).ok_or(STALE)?.checksum(),
            };
            if row[0] != format!("i{index}") || row[1] != format!("t{checksum}") {
                return Err(STALE);
            }
            current = Some(index);
        }
        if let Some(index) = current
            && rows[index * 3 + 2] != format!("t{}", schema(db)?)
        {
            return Err(STALE);
        }
        Ok(current)
    }

    fn apply(&self, db: &mut impl Driver) -> Result<u64> {
        if self.op == "sql.migrate" {
            db.execute(
                "CREATE TABLE IF NOT EXISTS _kscript_migrations (
                version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, schema_hash TEXT NOT NULL)",
                &[],
            )?;
        }
        let history = db.query(HISTORY, &[]).map_err(|_| STALE)?;
        let rows = history.cells();
        let mut current = 0;
        if rows.is_empty() {
            if self.op != "sql.migrate" {
                return Err(STALE);
            }
            // Store a baseline so the first rollback must restore the schema too.
            record(db, 0, "")?;
        } else {
            for (index, row) in rows.chunks_exact(3).enumerate() {
                let checksum = if index == 0 {
                    String::new()
                } else {
                    self.steps.get(index - 1).ok_or(STALE)?.checksum()
                };
                if row[0] != format!("i{index}") || row[1] != format!("t{checksum}") {
                    return Err(STALE);
                }
                current = index;
            }
            if rows[current * 3 + 2] != format!("t{}", schema(db)?) {
                return Err(STALE);
            }
        }
        match self.op {
            "sql.verify" if current != self.steps.len() => Err(STALE),
            "sql.verify" => Ok(current as u64),
            "sql.rollback" => {
                if current == 0 || current != self.steps.len() {
                    return Err(STALE);
                }
                run(db, &self.steps[current - 1].down).map_err(|(_, code)| code)?;
                if rows[(current - 1) * 3 + 2] != format!("t{}", schema(db)?) {
                    return Err(STALE);
                }
                db.execute(
                    "DELETE FROM _kscript_migrations WHERE version = $1",
                    &[Value::Int(current as i64)],
                )?;
                Ok((current - 1) as u64)
            }
            _ => {
                for (index, step) in self.steps.iter().enumerate().skip(current) {
                    run(db, &step.up).map_err(|(_, code)| code)?;
                    record(db, index + 1, &step.checksum())?;
                }
                Ok(self.steps.len() as u64)
            }
        }
    }
}
