//! Questions that are open or answered, where every worker of this host finds
//! them, and the script of a test.
use super::talk::Talk;
use crate::{
    identity::token,
    state::{mark, now_ms, set_mark, storage, write},
};
use rusqlite::{Connection, OptionalExtension, Row, params};
use serde_json::{Value, json};

type Result<T> = std::result::Result<T, &'static str>;

/// Who answers a question says so every second. Without a word for this long,
/// another process may start over.
const HOLD_MS: i64 = 10_000;
/// For the program that runs the tools of one step.
const TOOLS_MS: i64 = 60_000;
const MOST_TAKEN: i64 = 3;
const KEEP_MS: i64 = 24 * 3600 * 1000;
const KEEP_BYTES: i64 = 256 << 20;
/// `ai.fake` counts for this long where nothing is configured.
const FAKE_MS: i64 = 3600 * 1000;
const MOST_FAKES: i64 = 1000;
const FAKE_BYTES: i64 = 64 << 20;
const FAKE_UNTIL: &str = "ai.fake.until";

#[derive(PartialEq, Debug)]
pub(super) enum Look {
    /// Somebody works on it.
    Running,
    /// Nobody does any more, and this caller has it now, under this name.
    Taken(String),
    /// Over, in one of `tools`, `done` and `failed`.
    Ready(String, String),
}

/// Removes what is older than a day, or from a clock that ran far ahead.
pub(super) fn forget(db: &Connection, now: i64) -> Result<()> {
    db.execute(
        "DELETE FROM asks WHERE made_ms<?1 OR made_ms>?2",
        [now - KEEP_MS, now + KEEP_MS],
    )
    .map(|_| ())
    .map_err(storage)
}

/// Keeps a new question and gives its name and the one of who works on it.
pub(super) fn add(db: &mut Connection, talk: &Talk) -> Result<(String, String)> {
    let (id, holder) = (token()?, token()?);
    let text = talk.json()?;
    let size = text.len() as i64;
    let tx = write(db)?;
    let now = now_ms();
    forget(&tx, now)?;
    loop {
        let used: i64 = tx
            .query_row("SELECT coalesce(sum(size),0) FROM asks", [], |row| {
                row.get(0)
            })
            .map_err(storage)?;
        if used + size <= KEEP_BYTES {
            break;
        }
        // Answers that nobody took yet go, the oldest first. Open questions stay.
        let gone = tx.execute(
            "DELETE FROM asks WHERE id=(SELECT id FROM asks WHERE state IN ('done','failed') ORDER BY made_ms LIMIT 1)",
            [],
        );
        if gone.map_err(storage)? == 0 {
            return Err("full");
        }
    }
    tx.execute(
        "INSERT INTO asks VALUES(?1,?2,'running',?3,'',?4,1,?5,?6,?7,?8)",
        params![
            id,
            talk.entry,
            text,
            size,
            now,
            now + talk.timeout_ms,
            holder,
            now + HOLD_MS
        ],
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)?;
    Ok((id, holder))
}

/// Says that the work goes on. False when it is not wanted any more.
pub(super) fn hold(db: &Connection, id: &str, holder: &str) -> Result<bool> {
    db.execute(
        "UPDATE asks SET held_until_ms=?3 WHERE id=?1 AND holder=?2 AND state='running'",
        params![id, holder, now_ms() + HOLD_MS],
    )
    .map(|count| count == 1)
    .map_err(storage)
}

/// Ends a step. An answer needs its conversation no longer.
pub(super) fn end(
    db: &Connection,
    id: &str,
    holder: &str,
    state: &str,
    talk: Option<&Talk>,
    reply: &str,
) -> Result<()> {
    let talk = talk.map(Talk::json).transpose()?.unwrap_or_default();
    db.execute(
        "UPDATE asks SET state=?3, talk=?4, reply=?5, size=?6, held_until_ms=0 WHERE id=?1 AND holder=?2 AND state='running'",
        params![id, holder, state, talk, reply, (talk.len() + reply.len()) as i64],
    )
    .map(|_| ())
    .map_err(storage)
}

pub(super) fn talk(db: &Connection, id: &str) -> Result<(Talk, i64)> {
    let row: (String, i64) = db
        .query_row("SELECT talk, until_ms FROM asks WHERE id=?1", [id], |row| {
            Ok((row.get(0)?, row.get(1)?))
        })
        .optional()
        .map_err(storage)?
        .ok_or("gone")?;
    Ok((serde_json::from_str(&row.0).map_err(|_| "storage")?, row.1))
}

/// How it goes with a question. The calls of a step go to one caller at a time.
pub(super) fn look(db: &mut Connection, id: &str) -> Result<Look> {
    // Most looks find it still running, and need no lock.
    let found = peek(db, id)?;
    let now = now_ms();
    let state = found.state.as_str();
    let held = found.held_until > now && found.held_until <= now + TOOLS_MS;
    if state == "done" || state == "failed" {
        return Ok(Look::Ready(found.state, found.reply));
    }
    if held {
        return Ok(Look::Running);
    }
    let tx = write(db)?;
    let again = peek(&tx, id)?;
    if again != found {
        return Ok(Look::Running);
    }
    let look = if state == "tools" {
        tx.execute(
            "UPDATE asks SET held_until_ms=?2 WHERE id=?1",
            params![id, now + TOOLS_MS],
        )
        .map_err(storage)?;
        Look::Ready(found.state, found.reply)
    } else if found.taken < MOST_TAKEN {
        let holder = token()?;
        tx.execute(
            "UPDATE asks SET taken=taken+1, holder=?2, held_until_ms=?3 WHERE id=?1",
            params![id, holder, now + HOLD_MS],
        )
        .map_err(storage)?;
        Look::Taken(holder)
    } else {
        let reply = json!({"code": "lost", "attempts": found.taken}).to_string();
        tx.execute(
            "UPDATE asks SET state='failed', talk='', reply=?2, size=?3 WHERE id=?1",
            params![id, reply, reply.len() as i64],
        )
        .map_err(storage)?;
        Look::Ready("failed".into(), reply)
    };
    tx.commit().map_err(storage)?;
    Ok(look)
}

#[derive(PartialEq)]
struct Found {
    state: String,
    reply: String,
    taken: i64,
    held_until: i64,
}

fn peek(db: &Connection, id: &str) -> Result<Found> {
    let found = |row: &Row<'_>| {
        Ok(Found {
            state: row.get(0)?,
            reply: row.get(1)?,
            taken: row.get(2)?,
            held_until: row.get(3)?,
        })
    };
    db.query_row(
        "SELECT state, reply, taken, held_until_ms FROM asks WHERE id=?1 AND made_ms>=?2",
        params![id, now_ms() - KEEP_MS],
        found,
    )
    .optional()
    .map_err(storage)?
    .ok_or("gone")
}

/// The next step of a question that waited for its tools. False when another
/// caller was first.
pub(super) fn go_on(db: &mut Connection, id: &str, talk: &Talk) -> Result<Option<String>> {
    let (text, holder) = (talk.json()?, token()?);
    let now = now_ms();
    let count = db
        .execute(
            "UPDATE asks SET state='running', talk=?2, reply='', size=?3, taken=1, until_ms=?4, holder=?5, held_until_ms=?6
             WHERE id=?1 AND state='tools'",
            params![id, text, text.len() as i64, now + talk.timeout_ms, holder, now + HOLD_MS],
        )
        .map_err(storage)?;
    Ok((count == 1).then_some(holder))
}

pub(super) fn waits(db: &Connection, id: &str) -> Result<bool> {
    Ok(peek(db, id)?.state == "tools")
}

pub(super) fn release(db: &Connection, id: &str) -> Result<()> {
    db.execute(
        "UPDATE asks SET held_until_ms=0 WHERE id=?1 AND state='tools'",
        [id],
    )
    .map(|_| ())
    .map_err(storage)
}

pub(super) fn remove(db: &Connection, id: &str) -> Result<()> {
    db.execute("DELETE FROM asks WHERE id=?1", [id])
        .map(|_| ())
        .map_err(storage)
}

// ---- The script of a test ----

/// Whether `ai.fake` was called where no model is configured.
pub(super) fn faking(db: &Connection) -> Result<bool> {
    let (until, now) = (mark(db, FAKE_UNTIL)?, now_ms());
    Ok(until > now && until <= now + FAKE_MS)
}

pub(super) fn script(db: &mut Connection, answers: &[Value]) -> Result<()> {
    if answers.len() as i64 > MOST_FAKES {
        return Err("full");
    }
    let tx = write(db)?;
    tx.execute("DELETE FROM fakes", []).map_err(storage)?;
    for answer in answers {
        keep(&tx, "answer", answer)?;
    }
    set_mark(&tx, FAKE_UNTIL, now_ms() + FAKE_MS)?;
    tx.commit().map_err(storage)
}

/// One more answer for the next question, beside those of the script.
pub(super) fn one_more(db: &mut Connection, answer: &Value) -> Result<()> {
    let tx = write(db)?;
    keep(&tx, "answer", answer)?;
    set_mark(&tx, FAKE_UNTIL, now_ms() + FAKE_MS)?;
    tx.commit().map_err(storage)
}

fn keep(db: &Connection, kind: &str, body: &Value) -> Result<()> {
    let text = body.to_string();
    let (count, size): (i64, i64) = db
        .query_row(
            "SELECT count(*), coalesce(sum(size),0) FROM fakes WHERE kind=?1",
            [kind],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .map_err(storage)?;
    let more = text.len() as i64;
    if count >= MOST_FAKES || size + more > FAKE_BYTES {
        return Err("full");
    }
    db.execute(
        "INSERT INTO fakes(kind,body,size) VALUES(?1,?2,?3)",
        params![kind, text, more],
    )
    .map(|_| ())
    .map_err(storage)
}

/// Keeps what was asked and takes an answer: the first one that waits for these
/// words, or else the first one for any question.
pub(super) fn play(db: &mut Connection, asked: &Value, last: &str) -> Result<Option<Value>> {
    let tx = write(db)?;
    keep(&tx, "asked", asked)?;
    let mut found = None;
    {
        let mut rows = tx
            .prepare("SELECT seq, body FROM fakes WHERE kind='answer' ORDER BY seq")
            .map_err(storage)?;
        let mut rows = rows.query([]).map_err(storage)?;
        while let Some(row) = rows.next().map_err(storage)? {
            let (seq, body): (i64, String) =
                (row.get(0).map_err(storage)?, row.get(1).map_err(storage)?);
            let answer: Value = serde_json::from_str(&body).map_err(|_| "storage")?;
            match answer["when"].as_str() {
                Some(when) if last.contains(when) => {
                    found = Some((seq, answer));
                    break;
                }
                None if found.is_none() => found = Some((seq, answer)),
                _ => {}
            }
        }
    }
    if let Some((seq, _)) = &found {
        tx.execute("DELETE FROM fakes WHERE seq=?1", [seq])
            .map_err(storage)?;
    }
    tx.commit().map_err(storage)?;
    Ok(found.map(|(_, answer)| answer))
}

/// The next question after `after`, with its number.
pub(super) fn asked(db: &Connection, after: i64) -> Result<Vec<String>> {
    let row = db
        .query_row(
            "SELECT seq, body FROM fakes WHERE kind='asked' AND seq>?1 ORDER BY seq LIMIT 1",
            [after],
            |row| Ok(vec![row.get::<_, i64>(0)?.to_string(), row.get(1)?]),
        )
        .optional()
        .map_err(storage)?;
    Ok(row.unwrap_or_default())
}
