//! Requests that take longer than a page or a call has. Each runs once, on a
//! thread of its own. The answer waits in the state file, so that a later
//! request finds it, also in another worker. What was sent is never stored.
use super::{Ask, Checked, Client, MAX_BYTES, exchange, number};
use crate::{
    Answer,
    flight::Flight,
    identity::{bound, token},
    state::{State, now_ms, storage, write},
    tasks::LONGEST_WAIT,
};
use rusqlite::{Connection, OptionalExtension, params};
use std::{
    pin::pin,
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    thread,
    time::{Duration, Instant},
};
use tokio::{runtime::Builder, time::timeout};

type Result<T> = std::result::Result<T, &'static str>;

const LONGEST: usize = 900_000;
const MAX_RUNNING: usize = 8;
/// Who runs a request says so every second. Without a word for this long its
/// process has ended.
const HOLD_MS: i64 = 10_000;
/// For an answer that nobody has read, and for one that somebody has.
const KEEP_MS: i64 = 3_600_000;
const READ_MS: i64 = 60_000;
const KEEP_BYTES: i64 = 64 << 20;
const BEAT: Duration = Duration::from_secs(1);
const LOOK_AGAIN: Duration = Duration::from_millis(40);
/// What can go wrong after the start, as `code` in the file.
const CODES: [&str; 9] = [
    "denied",
    "timeout",
    "network",
    "limit",
    "protocol",
    "encoding",
    "unavailable",
    "storage",
    "lost",
];
const TABLE: &str = "CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY, code TEXT, head TEXT NOT NULL, body BLOB NOT NULL,
    made_ms INTEGER NOT NULL, until_ms INTEGER NOT NULL
) STRICT;";

pub(crate) struct Later {
    state: State,
    db: Option<Connection>,
    running: Arc<AtomicUsize>,
}

/// One of the few that run at the same time in this process.
struct Place(Arc<AtomicUsize>);

impl Place {
    fn new(running: &Arc<AtomicUsize>) -> Result<Self> {
        let place = Self(Arc::clone(running));
        if running.fetch_add(1, SeqCst) < MAX_RUNNING {
            Ok(place)
        } else {
            Err("busy")
        }
    }
}

impl Drop for Place {
    fn drop(&mut self) {
        self.0.fetch_sub(1, SeqCst);
    }
}

impl Later {
    pub(crate) fn new(state: State) -> Self {
        Self {
            state,
            db: None,
            running: Arc::default(),
        }
    }

    /// Nobody finds a file who never started a request.
    fn open(&mut self) -> Result<&mut Connection> {
        if self.db.is_none() {
            let db = self.state.open()?;
            db.execute_batch(TABLE).map_err(storage)?;
            self.db = Some(db);
        }
        self.db.as_mut().ok_or("storage")
    }

    /// Checked as `http.requestBytes`, with a time of up to 15 minutes. The
    /// answer is a name for `http.wait`.
    pub(crate) fn start(&mut self, client: &Client, fields: &[String], body: Vec<u8>) -> Answer {
        let [_, method, url, time, limit, text, headers @ ..] = fields else {
            return Err("input");
        };
        if !text.is_empty() {
            return Err("input");
        }
        let ask = Ask {
            method,
            url,
            timeout: time,
            limit: number(limit, MAX_BYTES)?,
            body,
            headers,
        };
        let Checked {
            method,
            url,
            headers,
            duration,
            open,
        } = client.checked(&ask, LONGEST)?;
        let place = Place::new(&self.running)?;
        let builder = client.builder(open)?;
        let transport = builder.build().map_err(|_| "unavailable")?;
        let request = transport
            .request(method, url)
            .headers(headers)
            .body(ask.body);
        let limit = ask.limit;
        let id = add(self.open()?)?;
        let (state, name) = (self.state.clone(), id.clone());
        let work = move || {
            let _place = place;
            // When the file fails there is nobody to tell. The hold runs out.
            let _ = run(&state, &name, duration, request, limit);
        };
        if thread::Builder::new().spawn(work).is_err() {
            end(self.open()?, &id, Err("unavailable"))?;
        }
        Ok((vec!["running".into(), id], None))
    }

    /// The answer as `http.requestBytes` gives it, or `running` when there is
    /// none after `millis`. It stays for a minute after it was read, so that
    /// a lost reply or a page that is loaded again costs nothing.
    pub(crate) fn wait(&mut self, fields: &[String], flight: Option<&Arc<Flight>>) -> Answer {
        let [_, id, millis] = fields else {
            return Err("input");
        };
        let millis = bound(millis, 0, LONGEST_WAIT.as_millis() as i64)?;
        let until = Instant::now() + Duration::from_millis(millis as u64);
        if self.db.is_none() && !self.state.exists() {
            return Err("gone");
        }
        let db = self.open()?;
        loop {
            if let Some(answer) = look(db, id)? {
                return answer;
            }
            if let Some(flight) = flight {
                flight.check()?;
            }
            if Instant::now() >= until {
                return Ok((vec!["running".into(), id.clone()], None));
            }
            thread::sleep(LOOK_AGAIN);
        }
    }
}

/// A new request without an answer.
fn add(db: &mut Connection) -> Result<String> {
    let id = token()?;
    let tx = write(db)?;
    // Read once nothing else can be written: an answer that ended while this
    // waited for the file would otherwise look as if it came from the future.
    let now = now_ms();
    // Also one of a clock that ran far ahead.
    tx.execute(
        "DELETE FROM calls WHERE until_ms<?1 AND code IS NOT NULL OR until_ms>?1+?2 OR made_ms<?1-2*?2",
        [now, KEEP_MS],
    )
    .map_err(storage)?;
    // Each open request may bring a whole answer.
    let used = "SELECT coalesce(sum(CASE WHEN code IS NULL THEN ?1 ELSE length(head)+length(body) END),0) FROM calls";
    while tx
        .query_row(used, [MAX_BYTES as i64], |row| row.get::<_, i64>(0))
        .map_err(storage)?
        > KEEP_BYTES - MAX_BYTES as i64
    {
        // The oldest answer goes. Open requests stay.
        let gone = tx.execute(
            "DELETE FROM calls WHERE id=(SELECT id FROM calls WHERE code IS NOT NULL ORDER BY made_ms LIMIT 1)",
            [],
        );
        if gone.map_err(storage)? == 0 {
            return Err("full");
        }
    }
    tx.execute(
        "INSERT INTO calls VALUES(?1,NULL,'',x'',?2,?3)",
        params![id, now, now + HOLD_MS],
    )
    .map_err(storage)?;
    tx.commit().map_err(storage)?;
    Ok(id)
}

fn run(
    state: &State,
    id: &str,
    duration: Duration,
    request: reqwest::RequestBuilder,
    limit: usize,
) -> Result<()> {
    let db = state.open()?;
    let result = Builder::new_current_thread()
        .enable_all()
        .max_blocking_threads(1)
        .build()
        .map_err(|_| "unavailable")
        .and_then(|runtime| {
            let result = runtime.block_on(async {
                let work = async { timeout(duration, exchange(request, limit)).await };
                let mut work = pin!(work);
                loop {
                    if let Ok(done) = timeout(BEAT, &mut work).await {
                        return done.map_err(|_| "timeout")?;
                    }
                    // A beat that finds the file locked is made up by the next.
                    let _ = db.execute(
                        "UPDATE calls SET until_ms=?2 WHERE id=?1 AND code IS NULL",
                        params![id, now_ms() + HOLD_MS],
                    );
                }
            });
            // An OS resolver call may outlive its deadline.
            runtime.shutdown_background();
            result
        });
    end(&db, id, result)
}

fn end(db: &Connection, id: &str, result: Result<(Vec<String>, Vec<u8>)>) -> Result<()> {
    let (code, head, body) = match result {
        Ok((values, body)) => (
            "",
            serde_json::to_string(&values).map_err(|_| "storage")?,
            body,
        ),
        Err(code) => (code, String::new(), Vec::new()),
    };
    db.execute(
        "UPDATE calls SET code=?2, head=?3, body=?4, until_ms=?5 WHERE id=?1 AND code IS NULL",
        params![id, code, head, body, now_ms() + KEEP_MS],
    )
    .map(|_| ())
    .map_err(storage)
}

/// Nothing while the request runs.
fn look(db: &Connection, id: &str) -> Result<Option<Answer>> {
    let now = now_ms();
    let row = db
        .query_row(
            "SELECT code, until_ms FROM calls WHERE id=?1",
            [id],
            |row| Ok((row.get::<_, Option<String>>(0)?, row.get::<_, i64>(1)?)),
        )
        .optional()
        .map_err(storage)?;
    let (code, until) = match row {
        None => return Err("gone"),
        Some((None, until)) if until >= now => return Ok(None),
        // Nobody knows whether the server did what was asked, so it is not
        // sent again.
        Some((None, _)) => {
            end(db, id, Err("lost"))?;
            return Ok(Some(Err("lost")));
        }
        Some((Some(_), until)) if until < now => return Err("gone"),
        Some((Some(code), until)) => (code, until),
    };
    let answer = if code.is_empty() {
        let (head, body): (String, Vec<u8>) = db
            .query_row("SELECT head, body FROM calls WHERE id=?1", [id], |row| {
                Ok((row.get(0)?, row.get(1)?))
            })
            .map_err(storage)?;
        let values = serde_json::from_str(&head).map_err(|_| "storage")?;
        Ok((values, Some(body)))
    } else {
        let known = CODES.iter().find(|known| **known == code);
        Err(*known.unwrap_or(&"unavailable"))
    };
    if until > now + READ_MS {
        db.execute(
            "UPDATE calls SET until_ms=?2 WHERE id=?1",
            params![id, now + READ_MS],
        )
        .map_err(storage)?;
    }
    Ok(Some(answer))
}

#[cfg(test)]
#[path = "../../../tests/client_later.rs"]
mod tests;
