//! One transaction over many requests, for `atomic` in kscript/sql. The
//! library says when it begins and ends. A deadline ends it too, and so does
//! the host when the run that began it is over.
use super::{INVALID, Result};
use std::time::{Duration, Instant};

pub(super) const EXPIRED: &str = "transaction_expired";
pub(super) const LOST: &str = "transaction_lost";
/// The commit was sent and nobody knows what became of it.
pub(super) const UNKNOWN: &str = "unknown_outcome";
/// Longer than this and other people wait for its locks.
const LONGEST: u64 = 30_000;
const DEEPEST: usize = 8;

pub(super) enum Control {
    Begin(Duration),
    Commit(usize),
    Undo(usize),
}

impl Control {
    pub(super) fn parse(op: &str, field: &str) -> Result<Self> {
        let number: u64 = field
            .parse()
            .ok()
            .filter(|n: &u64| *n > 0 && n.to_string() == field)
            .ok_or(INVALID)?;
        let depth = || {
            usize::try_from(number)
                .ok()
                .filter(|n| *n <= DEEPEST)
                .ok_or(INVALID)
        };
        match op {
            "sql.begin" if number <= LONGEST => Ok(Self::Begin(Duration::from_millis(number))),
            "sql.commit" => depth().map(Self::Commit),
            "sql.undo" => depth().map(Self::Undo),
            _ => Err(INVALID),
        }
    }
}

/// What a database does with the levels. A level above the first is a savepoint.
pub(super) trait Levels {
    fn begin(&mut self, limit: Duration) -> Result<()>;
    /// Nothing is left open, whatever it answers.
    fn commit(&mut self) -> Result<()>;
    /// Forgets everything. The connection may go with it.
    fn abandon(&mut self);
    fn mark(&mut self, level: usize) -> Result<()>;
    fn keep(&mut self, level: usize) -> Result<()>;
    fn forget(&mut self, level: usize) -> Result<()>;
    /// Whether the database still has the transaction.
    fn alive(&self) -> bool;
}

pub(super) struct Open {
    depth: usize,
    pub(super) until: Instant,
    /// Why nothing more can be done in it. It is already rolled back.
    over: Option<&'static str>,
    /// What the program asked for that no rollback takes back. It can hide
    /// that failure, so nothing is saved and the library names the call.
    refused: Option<String>,
}

impl Open {
    pub(super) fn refuse(&mut self, op: &str) {
        self.refused.get_or_insert_with(|| op.into());
    }

    pub(super) fn waiting(&self) -> Option<Instant> {
        self.over.is_none().then_some(self.until)
    }

    pub(super) fn end(&mut self, db: &mut impl Levels, code: &'static str) {
        if self.over.is_none() {
            db.abandon();
            self.over = Some(code);
        }
    }

    pub(super) fn check(&mut self, db: &mut impl Levels) -> Result<()> {
        if self.over.is_none() && Instant::now() >= self.until {
            self.end(db, EXPIRED);
        }
        self.over.map_or(Ok(()), Err)
    }

    /// After a request in it. A conflict cannot be repaired from inside: the
    /// whole function has to run again.
    pub(super) fn settle<T>(&mut self, db: &mut impl Levels, result: Result<T>) -> Result<T> {
        if !db.alive() {
            self.over = Some(LOST);
            return result.map_err(|code| if code == "cancelled" { code } else { LOST });
        }
        if let Err(code @ "sql_busy") = result {
            self.end(db, code);
        }
        result
    }

    /// `slot` is empty again after the first level ends.
    pub(super) fn control(
        slot: &mut Option<Self>,
        db: &mut impl Levels,
        step: Control,
    ) -> Result<Vec<String>> {
        let Some(open) = slot else {
            let Control::Begin(limit) = step else {
                return Err(INVALID);
            };
            db.begin(limit)?;
            *slot = Some(Self {
                depth: 1,
                until: Instant::now() + limit,
                over: None,
                refused: None,
            });
            return Ok(vec!["1".into()]);
        };
        let depth = open.depth;
        match step {
            // The outer limit counts for all of it.
            Control::Begin(_) => {
                if depth == DEEPEST {
                    return Err("transaction_depth");
                }
                open.check(db)?;
                let marked = db.mark(depth + 1);
                open.settle(db, marked)?;
                open.depth += 1;
                Ok(vec![open.depth.to_string()])
            }
            Control::Commit(level) | Control::Undo(level) if level != depth => Err(INVALID),
            Control::Commit(_) if open.refused.is_some() => Err(super::OPEN),
            Control::Commit(1) => {
                open.check(db)?;
                match db.commit() {
                    Ok(()) => {
                        *slot = None;
                        Ok(vec!["0".into()])
                    }
                    Err(code) => {
                        open.over = Some(code);
                        Err(code)
                    }
                }
            }
            Control::Commit(_) => {
                open.check(db)?;
                let kept = db.keep(depth);
                open.settle(db, kept)?;
                open.depth -= 1;
                Ok(vec![open.depth.to_string()])
            }
            Control::Undo(_) => {
                if depth == 1 {
                    if open.over.is_none() {
                        db.abandon();
                    }
                } else if open.check(db).is_ok() {
                    let undone = db.forget(depth);
                    let _ = open.settle(db, undone);
                }
                let reply = vec![
                    (depth - 1).to_string(),
                    open.over.unwrap_or("").into(),
                    open.refused.clone().unwrap_or_default(),
                ];
                open.depth -= 1;
                if open.depth == 0 {
                    *slot = None;
                }
                Ok(reply)
            }
        }
    }
}
