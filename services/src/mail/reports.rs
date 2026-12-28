//! Failures by mail. The same one again is only counted, and all of them share
//! one letter for each period, so a broken site cannot flood an inbox.
use super::{Office, Outcome, note::Note, note::Person, note::Senders, store};
use crate::{
    state::{mark, now_ms, set_mark, storage, write},
    tasks::Stop,
};
use rusqlite::{Connection, OptionalExtension, params};
use serde::Deserialize;
use std::{
    sync::Arc,
    thread,
    time::{Duration, Instant},
};

type Result<T> = std::result::Result<T, &'static str>;

/// Different failures in one letter. The rest is counted together.
const MAX_GROUPS: i64 = 100;
const SEND: Duration = Duration::from_secs(30);

/// `mail.errors` in the configuration. Only the operator says who hears of
/// failures.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    to: Vec<String>,
    #[serde(default = "five_minutes")]
    every_seconds: i64,
}

fn five_minutes() -> i64 {
    300
}

pub(super) struct Report {
    kind: String,
    code: String,
    place: String,
    message: String,
}

pub(super) struct Group {
    report: Report,
    count: i64,
    first: i64,
    last: i64,
}

impl Settings {
    pub(super) fn every_seconds(&self) -> i64 {
        self.every_seconds
    }

    pub(super) fn check(&self, signed: bool) -> Result<()> {
        let known = |email: &String| crate::identity::address(email).is_ok();
        let sound = signed
            && (1..=20).contains(&self.to.len())
            && self.to.iter().all(known)
            && (1..=86_400).contains(&self.every_seconds);
        if sound { Ok(()) } else { Err("configuration") }
    }

    /// The subject has only numbers: a failure can carry what a visitor typed.
    pub(super) fn letter(&self, senders: &Senders, groups: &[Group]) -> Result<Note> {
        let total: i64 = groups.iter().map(|group| group.count).sum();
        let mut text = String::new();
        for Group {
            report,
            count,
            first,
            last,
        } in groups
        {
            let time = |ms: &i64| super::mime::date(ms / 1000);
            text += &format!("{} {}\n", report.kind, report.code);
            if !report.place.is_empty() {
                text += &format!("Where: {}\n", report.place);
            }
            text += &format!(
                "Times: {count}\nFirst: {}\nLast:  {}\n",
                time(first),
                time(last)
            );
            if !report.message.is_empty() {
                text += &format!("{}\n", report.message);
            }
            text.push('\n');
        }
        let person = |email: &String| Person {
            email: email.clone(),
            name: String::new(),
        };
        let mut note = Note {
            from: None,
            to: self.to.iter().map(person).collect(),
            cc: vec![],
            bcc: vec![],
            reply_to: None,
            subject: format!("{total} failures, {} different", groups.len()),
            text,
            html: String::new(),
            files: vec![],
        };
        note.check(senders)?;
        Ok(note)
    }
}

fn cut(text: &str, max: usize) -> String {
    text.chars().filter(|c| *c != '\0').take(max).collect()
}

impl Report {
    pub(super) fn new(kind: &str, code: &str, place: &str, message: &str) -> Result<Self> {
        let line = |text: &str| cut(text, 128).replace(super::note::hides, " ");
        Ok(Self {
            kind: line(kind),
            code: line(code),
            place: line(place),
            message: cut(message, 500),
        })
    }

    pub(super) fn alone(self) -> Group {
        let now = now_ms();
        Group {
            report: self,
            count: 1,
            first: now,
            last: now,
        }
    }
}

fn add(tx: &Connection, report: &Report) -> Result<()> {
    let now = now_ms();
    let more = |report: [&str; 3]| {
        tx.execute(
            "UPDATE reports SET count=count+1, last_ms=?4 WHERE type=?1 AND code=?2 AND place=?3",
            params![report[0], report[1], report[2], now],
        )
        .map(|changed| changed > 0)
        .map_err(storage)
    };
    if !more([&report.kind, &report.code, &report.place])? {
        let count: i64 = tx
            .query_row("SELECT count(*) FROM reports", [], |row| row.get(0))
            .map_err(storage)?;
        let full = count >= MAX_GROUPS;
        let (kind, code, place, message) = match full {
            true => ("other", "", "", ""),
            false => (
                report.kind.as_str(),
                report.code.as_str(),
                report.place.as_str(),
                report.message.as_str(),
            ),
        };
        if !full || !more([kind, code, place])? {
            tx.execute(
                "INSERT INTO reports(type,code,place,message,count,first_ms,last_ms)
                 VALUES(?1,?2,?3,?4,1,?5,?5)",
                params![kind, code, place, message, now],
            )
            .map_err(storage)?;
        }
    }
    Ok(())
}

/// Whoever moves the time of the next letter sends this one. The failures are
/// removed only after it was sent, so a worker that stops in between leaves
/// them for the next period.
fn claim(tx: &Connection, every: i64) -> Result<Vec<Group>> {
    let now = now_ms();
    let next = mark(tx, "mail.reports.next")?;
    if next > now && next <= now + every * 1000 {
        return Ok(vec![]);
    }
    let groups = {
        let mut query = tx
            .prepare_cached(
                "SELECT type, code, place, message, count, first_ms, last_ms FROM reports ORDER BY first_ms",
            )
            .map_err(storage)?;
        let rows = query
            .query_map([], |row| {
                let report = Report {
                    kind: row.get(0)?,
                    code: row.get(1)?,
                    place: row.get(2)?,
                    message: row.get(3)?,
                };
                Ok(Group {
                    report,
                    count: row.get(4)?,
                    first: row.get(5)?,
                    last: row.get(6)?,
                })
            })
            .map_err(storage)?;
        rows.collect::<rusqlite::Result<Vec<_>>>()
            .map_err(storage)?
    };
    if groups.is_empty() {
        return Ok(groups);
    }
    tx.execute("UPDATE reports SET taken=count", [])
        .map_err(storage)?;
    set_mark(tx, "mail.reports.next", now + every * 1000)?;
    Ok(groups)
}

/// Records a failure and, where a letter is due, takes it for the caller. Both
/// at once: between them the thread of `watch` could take it, and the caller
/// would hear that it was mailed while it is still on its way.
pub(super) fn add_and_claim(
    db: &mut Connection,
    report: &Report,
    every: i64,
) -> Result<Vec<Group>> {
    let tx = write(db)?;
    add(&tx, report)?;
    let groups = claim(&tx, every)?;
    tx.commit().map_err(storage)?;
    Ok(groups)
}

/// Gives back a letter that nobody can send now, so that it is due again.
pub(super) fn release(db: &mut Connection) -> Result<()> {
    let tx = write(db)?;
    tx.execute("UPDATE reports SET taken=0", [])
        .map_err(storage)?;
    set_mark(&tx, "mail.reports.next", 0)?;
    tx.commit().map_err(storage)
}

fn told(db: &mut Connection) -> Result<()> {
    let tx = write(db)?;
    tx.execute_batch(
        "DELETE FROM reports WHERE count<=taken;
         UPDATE reports SET count=count-taken, first_ms=last_ms, taken=0;",
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)
}

/// Sends what is due, if anything is.
fn pass(office: &Office, stop: &Stop) -> Result<()> {
    let Some(errors) = &office.errors else {
        return Ok(());
    };
    let mut db = office.state.open()?;
    let tx = write(&mut db)?;
    let groups = claim(&tx, errors.every_seconds)?;
    tx.commit().map_err(storage)?;
    if groups.is_empty() {
        return Ok(());
    }
    send(office, &mut db, &groups, stop)
}

/// Sends the letter that the caller took.
pub(super) fn deliver(office: &Office, groups: &[Group], stop: &Stop) -> Result<()> {
    send(office, &mut office.state.open()?, groups, stop)
}

fn send(office: &Office, db: &mut Connection, groups: &[Group], stop: &Stop) -> Result<()> {
    let Some(errors) = &office.errors else {
        return Ok(());
    };
    let note = errors.letter(&office.senders, groups)?;
    match office.route("")? {
        Some((_, mailer)) => {
            if mailer.send(&note, Instant::now() + SEND, stop)? != Outcome::Accepted {
                return Err("refused");
            }
        }
        None => store::caught(db, "", &note)?,
    }
    told(db)
}

/// Every worker looks now and then, so that the last failures of a busy minute
/// are not left until the next one.
pub(super) fn watch(office: &Arc<Office>) -> Result<()> {
    let office = Arc::downgrade(office);
    thread::Builder::new()
        .spawn(move || {
            loop {
                let Some(office) = office.upgrade() else {
                    return;
                };
                let every = office.errors.as_ref().map_or(300, |e| e.every_seconds);
                if pending(&office).unwrap_or(false) {
                    let _ = pass(&office, &Stop::default());
                }
                drop(office);
                thread::sleep(Duration::from_secs(every.clamp(2, 60) as u64 / 2));
            }
        })
        .map(|_| ())
        .map_err(|_| "unavailable")
}

fn pending(office: &Office) -> Result<bool> {
    let found = office
        .state
        .open()?
        .query_row("SELECT 1 FROM reports LIMIT 1", [], |_| Ok(()))
        .optional();
    found.map(|found| found.is_some()).map_err(storage)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state::State;

    /// The request that records a failure takes the letter with it, so that
    /// the thread of `watch` cannot take it in between.
    #[test]
    fn the_one_who_records_a_failure_takes_its_letter() {
        // A path through no link: the store takes no other, and macOS has one
        // on the way to its temporary folder.
        let folder = crate::lab::folder("claim");
        let mut db = State::new(folder.join("state.sqlite")).open().unwrap();
        let report = Report::new("Payment", "declined", "checkout", "No money").unwrap();
        let taken = add_and_claim(&mut db, &report, 300).unwrap();
        assert_eq!(taken.len(), 1);
        // Nobody else finds it due, and the next one is only counted.
        let tx = write(&mut db).unwrap();
        assert!(claim(&tx, 300).unwrap().is_empty());
        drop(tx);
        assert!(add_and_claim(&mut db, &report, 300).unwrap().is_empty());
        // Given back, it is due with both.
        release(&mut db).unwrap();
        let again = add_and_claim(&mut db, &report, 300).unwrap();
        assert_eq!(again.iter().map(|group| group.count).sum::<i64>(), 3);
        // Windows removes no file that is open.
        drop(db);
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
