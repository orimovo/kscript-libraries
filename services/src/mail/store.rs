//! Letters in the state file: those that a queue sends later and those that a
//! test caught.
use super::note::Note;
use crate::{
    Reply,
    state::{mark, now_ms, set_mark, storage, write},
};
use rusqlite::{Connection, OptionalExtension, params};
use std::time::Duration;

type Result<T> = std::result::Result<T, &'static str>;

/// Of the letters that wait.
#[derive(Clone, Copy)]
pub(super) struct Limits {
    pub days: i64,
    pub bytes: i64,
}

const MAX_CAUGHT: i64 = 1000;
const MAX_CAUGHT_BYTES: i64 = 64 << 20;
/// How long a test catches letters when the default is `log`. Without an end,
/// somebody who wonders later why no letter is shown would search for long.
const CATCH_MS: i64 = 3_600_000;
/// After its own limit a worker that sends has stopped, or its machine has.
const HOLD: Duration = Duration::from_secs(30);

/// Tells whether the letter is new. Its days begin after `due` milliseconds, or
/// one for much later would be gone before its job runs. The same one again changes nothing, unless it
/// was sent: then it is to be sent once more.
pub(super) fn keep(
    db: &mut Connection,
    id: &str,
    mailer: &str,
    note: &Note,
    body: &str,
    due: i64,
    limits: Limits,
) -> Result<bool> {
    let tx = write(db)?;
    let now = now_ms();
    let oldest = now - limits.days * 86_400_000;
    tx.execute("DELETE FROM kept WHERE at_ms<?1", [oldest])
        .map_err(storage)?;
    let used: i64 = tx
        .query_row("SELECT coalesce(sum(size),0) FROM kept", [], |row| {
            row.get(0)
        })
        .map_err(storage)?;
    tx.execute("DELETE FROM kept WHERE id=?1 AND sent=1", [id])
        .map_err(storage)?;
    let new = tx
        .execute(
            "INSERT OR IGNORE INTO kept(id,mailer,people,body,size,at_ms) VALUES(?1,?2,?3,?4,?5,?6)",
            params![id, mailer, note.index(), body, body.len() as i64, now + due],
        )
        .map_err(storage)?
        > 0;
    if new && used + body.len() as i64 > limits.bytes {
        return Err("full");
    }
    tx.commit().map_err(storage)?;
    Ok(new)
}

pub(super) fn forget(db: &mut Connection, id: &str) -> Result<()> {
    let sql = "DELETE FROM kept WHERE id=?1 AND held_until_ms<=?2";
    db.execute(sql, params![id, now_ms()])
        .map(|_| ())
        .map_err(storage)
}

/// A letter that belongs to one worker for a while.
pub(super) struct Claim {
    pub id: String,
    pub mailer: String,
    pub body: String,
    until: i64,
}

/// `None` when it was sent already.
pub(super) fn claim(db: &mut Connection, id: &str, limit: Duration) -> Result<Option<Claim>> {
    let tx = write(db)?;
    let (mailer, body, sent, held): (String, String, bool, i64) = tx
        .query_row(
            "SELECT mailer, body, sent, held_until_ms FROM kept WHERE id=?1",
            [id],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
        )
        .optional()
        .map_err(storage)?
        .ok_or("gone")?;
    if sent {
        return Ok(None);
    }
    let now = now_ms();
    let until = now + (limit + HOLD).as_millis() as i64;
    // Not further ahead than a claim reaches, or the clock was set back.
    if held > now && held <= now + 400_000 {
        return Err("busy");
    }
    tx.execute(
        "UPDATE kept SET held_until_ms=?2 WHERE id=?1",
        params![id, until],
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)?;
    let id = id.to_owned();
    Ok(Some(Claim {
        id,
        mailer,
        body,
        until,
    }))
}

impl Claim {
    /// Gives it back, unless somebody else has it by now.
    pub(super) fn release(&self, db: &Connection) -> Result<()> {
        let sql = "UPDATE kept SET held_until_ms=0 WHERE id=?1 AND held_until_ms=?2";
        db.execute(sql, params![self.id, self.until])
            .map(|_| ())
            .map_err(storage)
    }
}

/// The letter goes, its name stays until the end of the days: a queue can ask
/// again after a worker stopped at the wrong moment.
pub(super) fn sent(db: &Connection, id: &str) -> Result<()> {
    let sql = "UPDATE kept SET sent=1, body='', people='', size=0, held_until_ms=0 WHERE id=?1";
    db.execute(sql, [id]).map_err(storage)?;
    // Until then the log beside the file still has it. Another worker may be
    // reading there, and then the next letter does this.
    let _ = db.query_row("PRAGMA wal_checkpoint(TRUNCATE)", [], |_| Ok(()));
    Ok(())
}

/// Starts over: no caught letters, and none that were queued before.
pub(super) fn catch(db: &mut Connection) -> Result<()> {
    let tx = write(db)?;
    tx.execute("DELETE FROM caught", []).map_err(storage)?;
    let last: i64 = tx
        .query_row("SELECT coalesce(max(seq),0) FROM kept", [], |row| {
            row.get(0)
        })
        .map_err(storage)?;
    set_mark(&tx, "mail.queued.after", last)?;
    set_mark(&tx, "mail.catch.until", now_ms() + CATCH_MS)?;
    tx.commit().map_err(storage)
}

pub(super) fn catching(db: &Connection) -> Result<bool> {
    let until = mark(db, "mail.catch.until")?;
    let now = now_ms();
    Ok(until > now && until <= now + CATCH_MS)
}

pub(super) fn caught(db: &mut Connection, mailer: &str, note: &Note) -> Result<()> {
    let body = note.json()?;
    let tx = write(db)?;
    let (count, size): (i64, i64) = tx
        .query_row(
            "SELECT count(*), coalesce(sum(size),0) FROM caught",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .map_err(storage)?;
    let more = body.len() as i64;
    if count >= MAX_CAUGHT || size + more > MAX_CAUGHT_BYTES {
        return Err("full");
    }
    tx.execute(
        "INSERT INTO caught(mailer,people,body,size) VALUES(?1,?2,?3,?4)",
        params![mailer, note.index(), body, more],
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)
}

/// The first letter after `after`: its number, the mailer and the fields of the
/// letter. Nothing when there is none.
pub(super) fn next(db: &Connection, which: &str, address: &str, after: i64) -> Reply {
    let (sql, after) = match which {
        "sent" => (
            "SELECT seq, mailer, body FROM caught
             WHERE seq>?1 AND (?2='' OR instr(people, char(10)||?2||char(10))) ORDER BY seq LIMIT 1",
            after,
        ),
        "queued" => (
            "SELECT seq, mailer, body FROM kept
             WHERE seq>?1 AND sent=0 AND (?2='' OR instr(people, char(10)||?2||char(10))) ORDER BY seq LIMIT 1",
            after.max(mark(db, "mail.queued.after")?),
        ),
        _ => return Err("input"),
    };
    let found: Option<(i64, String, String)> = db
        .query_row(sql, params![after, address.to_ascii_lowercase()], |row| {
            Ok((row.get(0)?, row.get(1)?, row.get(2)?))
        })
        .optional()
        .map_err(storage)?;
    let Some((seq, mailer, body)) = found else {
        return Ok(vec![]);
    };
    let note: Note = serde_json::from_str(&body).map_err(|_| "storage")?;
    let mut fields = vec![seq.to_string(), mailer];
    fields.extend(note.fields()?);
    Ok(fields)
}
