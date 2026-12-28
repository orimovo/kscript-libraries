//! MySQL and MariaDB. The driver is asynchronous, so each worker runs its one
//! connection on a runtime of its own and nothing happens between requests. A
//! statement that takes too long, or whose reader is gone, ends with its
//! session: the server rolls back what that session had not saved.
use super::open::{Levels, UNKNOWN};
use super::{
    BIND, CACHE_SIZE, Driver, ERROR, INVALID, LIMIT, LONG, Request, Result, Rows, UNAVAILABLE,
    Value, makes_view, migrations,
};
use crate::flight::Flight;
use mysql_async::{
    Column, Conn, Error, Opts, OptsBuilder, PoolOpts, Row, SslOpts, Value as Cell,
    consts::{ColumnFlags, ColumnType},
    prelude::Queryable,
};
use std::{
    cell::Cell as Flag,
    future::Future,
    net::{IpAddr, ToSocketAddrs},
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::{
    runtime::{Builder, Runtime},
    sync::Notify,
    time::timeout,
};

const STARTUP: Duration = Duration::from_secs(10);
const STATEMENT: Duration = Duration::from_secs(5);
/// How long the server has to hear that a session is over.
const GOODBYE: Duration = Duration::from_secs(2);
/// The character set of bytes that are no text.
const BINARY: u16 = 63;
/// Standard quoting and joining, and no value is changed to make it fit.
const SESSION: &[&str] = &[
    "SET SESSION sql_mode = 'ANSI,STRICT_ALL_TABLES,NO_BACKSLASH_ESCAPES,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION'",
    "SET SESSION time_zone = '+00:00'",
    "SET SESSION innodb_lock_wait_timeout = 3, lock_wait_timeout = 3",
];

pub(super) struct Mysql {
    /// None after a session was ended, until the next request connects again.
    conn: Option<Conn>,
    /// Where `conn` went, when a name led there: see `end`.
    address: Option<IpAddr>,
    target: Target,
    runtime: Runtime,
}

/// A checked address and the authority it needs.
pub(super) struct Target {
    opts: Opts,
    /// On this machine, so not the database that other people use.
    pub(super) local: bool,
    /// Looked up at each connection: every address of it has to be private.
    near: Option<(String, u16)>,
}

impl Target {
    /// The same rules as for PostgreSQL: without TLS a password reaches this
    /// machine only, or with `private` one name of a private network. `ca`
    /// means TLS that trusts its certificates and no others.
    fn new(url: &str, ca: Option<&str>, private: bool) -> Result<Self> {
        const BAD: &str = "invalid_database";
        let rest = url
            .strip_prefix("mysql://")
            .or_else(|| url.strip_prefix("mariadb://"))
            .ok_or(BAD)?;
        // A setting in the address could turn a check off.
        if rest.contains(['?', '#']) || rest.contains(|c: char| c.is_control() || c == ' ') {
            return Err(BAD);
        }
        let parsed = reqwest::Url::parse(&format!("mysql://{rest}")).map_err(|_| BAD)?;
        let name = parsed.host_str().filter(|n| !n.is_empty()).ok_or(BAD)?;
        let database = parsed.path().strip_prefix('/').unwrap_or("");
        if database.is_empty() || database.contains('/') || parsed.username().is_empty() {
            return Err(BAD);
        }
        let bare = name.strip_prefix('[').and_then(|n| n.strip_suffix(']'));
        let literal = bare.unwrap_or(name).parse::<IpAddr>().ok();
        let local = literal.is_some_and(|ip| ip.is_loopback());
        let port = parsed.port().unwrap_or(3306);
        let near = if private && ca.is_none() && !local {
            if literal.is_some_and(|ip| !crate::redis::near(ip, true)) {
                return Err(BAD);
            }
            Some((bare.unwrap_or(name).to_owned(), port))
        } else {
            None
        };
        let ssl = match ca {
            None if !local && near.is_none() => return Err(BAD),
            None => None,
            Some(path) => {
                // Read as the authority of PostgreSQL is.
                let pem = crate::private::pem(path).ok_or(BAD)?;
                Some(
                    SslOpts::default()
                        .with_root_certs(vec![pem.into()])
                        .with_disable_built_in_roots(true),
                )
            }
        };
        let opts = Opts::from_url(&format!("mysql://{rest}")).map_err(|_| BAD)?;
        let opts = OptsBuilder::from_opts(opts)
            .ssl_opts(ssl)
            // A socket would be another way in than the one that was checked.
            .prefer_socket(false)
            // Rows that matched, as the other databases count them.
            .client_found_rows(true)
            .stmt_cache_size(CACHE_SIZE)
            .max_allowed_packet(Some(4 << 20))
            .wait_timeout(Some(28_800))
            .pool_opts(PoolOpts::default())
            .setup(SESSION.to_vec());
        Ok(Self {
            opts: opts.into(),
            local,
            near,
        })
    }
}

/// The connection goes to the addresses that were looked at, and to no other.
fn nearest(addresses: &[IpAddr]) -> Result<Vec<IpAddr>> {
    if addresses.is_empty() || !addresses.iter().all(|ip| crate::redis::near(*ip, true)) {
        return Err(UNAVAILABLE);
    }
    Ok(addresses.iter().take(8).copied().collect())
}

/// Also gives the address that answered, when the server has a name.
async fn connect(opts: Opts, near: Option<(String, u16)>) -> Result<(Conn, Option<IpAddr>)> {
    let name = opts.ip_or_hostname().trim_matches(['[', ']']).to_owned();
    let said = |e: Error| {
        super::said::keep(&e.to_string());
        UNAVAILABLE
    };
    if near.is_none() && name.parse::<IpAddr>().is_ok() {
        return Conn::new(opts).await.map(|c| (c, None)).map_err(said);
    }
    let port = opts.tcp_port();
    let found = tokio::task::spawn_blocking(move || {
        let found = (name.as_str(), port).to_socket_addrs();
        found.map_or(vec![], |all| all.map(|one| one.ip()).collect::<Vec<_>>())
    });
    let mut addresses = found.await.map_err(|_| UNAVAILABLE)?;
    if near.is_some() {
        addresses = nearest(&addresses)?;
    }
    // One at a time, to know which one it was. TLS still checks the name.
    for address in addresses.into_iter().take(8) {
        let one = OptsBuilder::from_opts(opts.clone()).resolved_ips(Some(vec![address]));
        match Conn::new(one).await {
            Ok(conn) => return Ok((conn, Some(address))),
            Err(e) => {
                said(e);
            }
        }
    }
    Err(UNAVAILABLE)
}

thread_local! {
    /// The session of this worker can take no more requests.
    static BROKEN: Flag<bool> = const { Flag::new(false) };
    /// A `COMMIT` was sent and not yet answered.
    static COMMITTING: Flag<bool> = const { Flag::new(false) };
}

fn error(e: Error) -> &'static str {
    super::said::keep(&e.to_string());
    // Whatever the server did not say about a statement leaves the session in
    // doubt, and so does what it says when it ends one.
    match &e {
        Error::Server(e) if !matches!(e.code, 1053 | 1927 | 4031) => (),
        _ => BROKEN.set(true),
    }
    match e {
        Error::Server(e) => match e.code {
            1048 | 1062 | 1364 | 1451 | 1452 | 3819 | 4025 => "sql_constraint",
            1205 | 1213 => "sql_busy",
            1146 => "sql_no_table",
            1054 => "sql_no_column",
            1064 => "sql_syntax",
            1317 | 1969 | 3024 => LIMIT,
            _ => ERROR,
        },
        Error::Io(_) => UNAVAILABLE,
        _ => ERROR,
    }
}

/// Runs `work` until `until`, or until `stop` says that the reader is gone.
/// The outer failure means that the work was left in the middle.
async fn watched<T>(
    work: impl Future<Output = Result<T>>,
    until: Instant,
    stop: &Notify,
) -> std::result::Result<Result<T>, &'static str> {
    let left = until.saturating_duration_since(Instant::now());
    tokio::select! {
        done = timeout(left, work) => done.map_err(|_| LIMIT),
        () = stop.notified() => Err(crate::flight::CANCELLED),
    }
}

/// Closing the socket is not enough: the server notices it only when it next
/// writes, and holds its locks until then.
async fn end(opts: Opts, address: Option<IpAddr>, id: u32) {
    // The same number is another session on another server, so it goes to the
    // address that the session went to, and no name is looked up again.
    let opts = match address {
        Some(address) => OptsBuilder::from_opts(opts)
            .resolved_ips(Some(vec![address]))
            .into(),
        None => opts,
    };
    let _ = timeout(GOODBYE, async {
        let mut other = Conn::new(opts).await?;
        other.query_drop(format!("KILL CONNECTION {id}")).await?;
        other.disconnect().await
    })
    .await;
}

impl Mysql {
    pub(super) fn open(url: &str, ca: Option<&str>, private: bool) -> Result<Self> {
        let target = Target::new(url, ca, private)?;
        let runtime = Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| UNAVAILABLE)?;
        let mut mysql = Self {
            conn: None,
            address: None,
            target,
            runtime,
        };
        mysql.connect()?;
        Ok(mysql)
    }

    pub(super) fn local(&self) -> bool {
        self.target.local
    }

    fn connect(&mut self) -> Result<()> {
        if self.conn.is_none() {
            let (opts, near) = (self.target.opts.clone(), self.target.near.clone());
            let (conn, address) = self.runtime.block_on(async move {
                timeout(STARTUP, connect(opts, near))
                    .await
                    .unwrap_or(Err(UNAVAILABLE))
            })?;
            (self.conn, self.address) = (Some(conn), address);
        }
        Ok(())
    }

    /// Closes a session that the server or the connection ended, or that
    /// answered. Closing it takes back what it had not saved. No `KILL`: after
    /// a restart its number can be that of another worker's new session.
    fn close_session(&mut self, conn: Conn) {
        self.runtime.block_on(async move { drop(conn) });
    }

    /// Ends a session that was left in the middle of a statement, and with it
    /// all that it had not saved.
    fn drop_session(&mut self, conn: Conn) {
        let (opts, address, id) = (self.target.opts.clone(), self.address, conn.id());
        self.runtime.block_on(async move {
            drop(conn);
            end(opts, address, id).await;
        });
    }

    /// One statement of the transaction itself. A failure ends the session.
    fn control(&mut self, text: &str) -> Result<()> {
        let mut conn = self.conn.take().ok_or(UNAVAILABLE)?;
        let done = self.runtime.block_on(async {
            timeout(STATEMENT, conn.query_drop(text))
                .await
                .map(|done| done.map_err(error))
        });
        match done {
            Ok(Ok(())) => {
                self.conn = Some(conn);
                Ok(())
            }
            Ok(Err(code)) => {
                self.close_session(conn);
                Err(code)
            }
            Err(_) => {
                self.drop_session(conn);
                Err(LIMIT)
            }
        }
    }

    pub(super) fn run(
        &mut self,
        request: Request<'_>,
        flight: Option<&Flight>,
        open: Option<Instant>,
    ) -> Result<Vec<String>> {
        // A new session would not have the transaction.
        if self.conn.is_none() && open.is_some() {
            return Err(UNAVAILABLE);
        }
        self.connect()?;
        let request = match request {
            Request::Migrations(plan) => return self.migrate(&plan),
            request => request,
        };
        let mut until = Instant::now() + STATEMENT;
        if let Some(open) = open {
            until = until.min(open);
        }
        if let Some(flight) = flight {
            flight.check()?;
            until = until.min(Instant::now() + flight.left());
        }
        let mut conn = self.conn.take().ok_or(UNAVAILABLE)?;
        BROKEN.set(false);
        COMMITTING.set(false);
        let stop = Arc::new(Notify::new());
        let runtime = &self.runtime;
        let work = || {
            runtime.block_on(watched(
                dispatch(&mut conn, request, open.is_some()),
                until,
                &stop,
            ))
        };
        let done = match flight {
            Some(flight) => {
                let told = Arc::clone(&stop);
                match flight.during(move || told.notify_one(), work) {
                    Ok((done, false)) => done,
                    // The reader gave up while it ran.
                    Ok((done, true)) => done.and(Err(crate::flight::CANCELLED)),
                    // Cancelled before anything was sent.
                    Err(code) => Ok(Err(code)),
                }
            }
            None => work(),
        };
        match done {
            Ok(result) => {
                // The next request connects again after a session that broke.
                if BROKEN.get() {
                    self.close_session(conn);
                } else {
                    self.conn = Some(conn);
                }
                result
            }
            Err(code) => {
                self.drop_session(conn);
                // Nobody knows whether it was saved.
                Err(if COMMITTING.get() { UNKNOWN } else { code })
            }
        }
    }
}

impl Mysql {
    /// Each statement that changes tables is saved at once, so there is no
    /// transaction around them: see `Driver::undoable`. One plan at a time.
    fn migrate(&mut self, plan: &migrations::Plan<'_>) -> Result<Vec<String>> {
        const LOCK: &str = "SELECT GET_LOCK(CONCAT('_kscript_', MD5(DATABASE())), 10) AS held";
        let limit = if plan.patient() { LONG } else { STATEMENT };
        let conn = self.conn.take().ok_or(UNAVAILABLE)?;
        let mut session = Session {
            runtime: &self.runtime,
            conn,
            // The lock itself may take longer than a statement.
            limit: STARTUP + GOODBYE,
            lost: false,
        };
        BROKEN.set(false);
        let held = session.query(LOCK, &[]).map(|rows| rows.cells() == ["i1"]);
        session.limit = limit;
        let reply = match held {
            Ok(true) => {
                let reply = plan.answer(&mut session);
                let _ = session.text("DO RELEASE_ALL_LOCKS()");
                reply
            }
            Ok(false) => Err("sql_busy"),
            Err(code) => Err(code),
        };
        if session.lost {
            let conn = session.conn;
            self.drop_session(conn);
        } else if BROKEN.get() {
            let conn = session.conn;
            self.close_session(conn);
        } else {
            self.conn = Some(session.conn);
        }
        reply
    }
}

/// The connection of one plan, statement by statement.
struct Session<'a> {
    runtime: &'a Runtime,
    conn: Conn,
    limit: Duration,
    /// A statement was left in the middle: the session is of no more use.
    lost: bool,
}

macro_rules! timed {
    ($session:ident, $conn:ident, $work:expr) => {{
        if $session.lost {
            return Err(UNAVAILABLE);
        }
        let limit = $session.limit;
        let $conn = &mut $session.conn;
        match $session
            .runtime
            .block_on(async { timeout(limit, $work).await })
        {
            Ok(done) => done,
            Err(_) => {
                $session.lost = true;
                Err(LIMIT)
            }
        }
    }};
}

impl Session<'_> {
    /// A statement that takes no prepared form.
    fn text(&mut self, text: &str) -> Result<()> {
        timed!(self, conn, async {
            conn.query_drop(text).await.map_err(error)
        })
    }

    fn names(&mut self, text: &str) -> Result<Vec<String>> {
        let rows = self.query(text, &[])?;
        Ok(rows
            .cells()
            .iter()
            .map(|cell| cell[1..].to_owned())
            .collect())
    }
}

/// Every name is made text: MySQL gives some of these as bytes.
const COLUMNS: &str = "SELECT CAST(table_name AS CHAR) AS t, CAST(column_name AS CHAR) AS n, \
    CAST(ordinal_position AS CHAR) AS p, CAST(column_type AS CHAR) AS k, \
    CAST(is_nullable AS CHAR) AS o, CAST(column_default AS CHAR) AS d, \
    CAST(CONCAT_WS(' ', extra, collation_name) AS CHAR) AS e \
    FROM information_schema.columns \
    WHERE table_schema = DATABASE() AND table_name <> '_kscript_migrations'";
const INDEXES: &str = "SELECT CAST(table_name AS CHAR), CAST(index_name AS CHAR), \
    CAST(seq_in_index AS CHAR), CAST(column_name AS CHAR), CAST(non_unique AS CHAR), \
    CAST(sub_part AS CHAR), CAST(index_type AS CHAR) \
    FROM information_schema.statistics \
    WHERE table_schema = DATABASE() AND table_name <> '_kscript_migrations'";
const REFERENCES: &str = "SELECT CAST(k.table_name AS CHAR), CAST(k.constraint_name AS CHAR), \
    CAST(k.ordinal_position AS CHAR), CAST(k.column_name AS CHAR), \
    CAST(CONCAT(k.referenced_table_name, '.', k.referenced_column_name) AS CHAR), \
    CAST(r.delete_rule AS CHAR), CAST(r.update_rule AS CHAR) \
    FROM information_schema.key_column_usage k JOIN information_schema.referential_constraints r \
    ON r.constraint_schema = k.constraint_schema AND r.constraint_name = k.constraint_name \
    AND r.table_name = k.table_name WHERE k.table_schema = DATABASE()";
const CHECKS: &str = "SELECT CAST(t.table_name AS CHAR), CAST(t.constraint_name AS CHAR), \
    '0', CAST(c.check_clause AS CHAR), NULL, NULL, NULL \
    FROM information_schema.table_constraints t JOIN information_schema.check_constraints c \
    ON c.constraint_schema = t.constraint_schema AND c.constraint_name = t.constraint_name \
    WHERE t.table_schema = DATABASE() AND t.constraint_type = 'CHECK'";

impl Driver for Session<'_> {
    fn execute(&mut self, text: &str, args: &[Value<'_>]) -> Result<u64> {
        timed!(self, conn, execute(conn, text, args))
    }

    fn undoable(&self) -> bool {
        false
    }

    fn query(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        timed!(self, conn, query(conn, text, args))
    }

    fn returning(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        timed!(self, conn, returning(conn, text, args))
    }

    fn schema(&mut self) -> Result<Rows> {
        // One list, so that one digest covers it. Views count by their columns.
        self.query(
            &format!(
                "{COLUMNS} UNION ALL {INDEXES} UNION ALL {REFERENCES} UNION ALL {CHECKS} \
                 ORDER BY 1, 2, 3, 4"
            ),
            &[],
        )
    }

    fn tables(&mut self) -> Result<Rows> {
        self.query(
            "SELECT CAST(table_name AS CHAR) AS name FROM information_schema.tables \
             WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' ORDER BY 1",
            &[],
        )
    }

    fn recorded(&mut self) -> Result<bool> {
        let tables = self.names(
            "SELECT CAST(table_name AS CHAR) AS name FROM information_schema.tables \
             WHERE table_schema = DATABASE() AND table_name = '_kscript_migrations'",
        )?;
        Ok(!tables.is_empty())
    }

    // MySQL changes a table in its place.
    fn rebuild(&mut self, _: &str, _: &str, _: &[&str], _: &str) -> Result<()> {
        Err(INVALID)
    }

    fn drop_views(&mut self, statements: &[&str]) -> Result<()> {
        let views = self.names(
            "SELECT CAST(table_name AS CHAR) AS name FROM information_schema.views \
             WHERE table_schema = DATABASE()",
        )?;
        for name in views {
            if statements.iter().any(|text| makes_view(text, &name)) {
                let quoted = name.replace('"', "\"\"");
                self.text(&format!("DROP VIEW IF EXISTS \"{quoted}\""))?;
            }
        }
        Ok(())
    }

    // Tables that point to each other cannot go in any order.
    fn drop_table(&mut self, quoted: &str) -> Result<()> {
        self.text("SET SESSION foreign_key_checks = 0")?;
        let dropped = self.text(&format!("DROP TABLE {quoted}"));
        self.text("SET SESSION foreign_key_checks = 1")?;
        dropped
    }

    fn describe(&mut self) -> Result<Vec<String>> {
        Err("sql_unsupported")
    }

    fn differs(&mut self, _: &[&str]) -> Result<Vec<String>> {
        Err("sql_unsupported")
    }
}

/// `inside` an open transaction, which is what undoes a failure of the whole.
async fn dispatch(conn: &mut Conn, request: Request<'_>, inside: bool) -> Result<Vec<String>> {
    // Not written for these databases yet.
    if matches!(request, Request::Describe) {
        return Err("sql_unsupported");
    }
    let query = matches!(request, Request::Query(_));
    let atomic = request.atomic();
    let (begin, undo, keep) = match (inside, query, atomic) {
        // A SELECT can call functions that write. Undoing the savepoint
        // undoes what they did.
        (true, true, _) => ("SAVEPOINT _kscript", UNDO, UNDO),
        (true, false, _) => ("SAVEPOINT _kscript", UNDO, "RELEASE SAVEPOINT _kscript"),
        (false, true, _) => ("START TRANSACTION READ ONLY", "ROLLBACK", "ROLLBACK"),
        (false, false, true) => ("START TRANSACTION", "ROLLBACK", "COMMIT"),
        (false, false, false) => ("", "", ""),
    };
    if !begin.is_empty() {
        conn.query_drop(begin).await.map_err(error)?;
    }
    let result = answer(conn, request).await;
    let end = if result.is_err() { undo } else { keep };
    let ended = match end {
        "" => Ok(()),
        _ => {
            COMMITTING.set(end == "COMMIT");
            let ended = conn.query_drop(end).await;
            COMMITTING.set(false);
            ended
        }
        .map_err(|e| {
            let code = error(e);
            // Nobody knows whether it was saved.
            if end == "COMMIT" && code == UNAVAILABLE {
                UNKNOWN
            } else {
                code
            }
        }),
    };
    // A lock of this kind outlives the transaction.
    if query && !inside {
        conn.query_drop("DO RELEASE_ALL_LOCKS()")
            .await
            .map_err(error)?;
    }
    result.and_then(|reply| ended.map(|()| reply))
}

const UNDO: &str = "ROLLBACK TO SAVEPOINT _kscript";

async fn answer(conn: &mut Conn, request: Request<'_>) -> Result<Vec<String>> {
    let affected = match request {
        Request::Query(s) => return Ok(query(conn, s.text, &s.args).await?.fields),
        Request::Returning(s) => {
            let rows = returning(conn, s.text, &s.args).await?;
            rows.fits_script()?;
            return Ok(rows.fields);
        }
        Request::Execute(s) => execute(conn, s.text, &s.args).await?,
        Request::Transaction(batch) => {
            let mut total = 0_u64;
            for s in batch {
                total = total
                    .checked_add(execute(conn, s.text, &s.args).await?)
                    .ok_or(LIMIT)?;
            }
            total
        }
        _ => return Err(INVALID),
    };
    Ok(vec![affected.to_string()])
}

/// SQLite and PostgreSQL number their values, `$1`. MySQL takes `?` in the
/// order of the text, so each number becomes one, with its value. Quoted text,
/// names and comments stay as they are. A text without numbers keeps its `?`.
fn marked<'a>(text: &str, args: &[Value<'a>]) -> Result<(String, Vec<Value<'a>>)> {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut ordered = Vec::new();
    let mut used = vec![false; args.len()];
    let (mut at, mut copied) = (0, 0);
    // Where the part that starts at `from` ends, after its closing sign.
    let after = |from: usize, end: &str| {
        text[from..]
            .find(end)
            .map_or(text.len(), |found| from + found + end.len())
    };
    while at < bytes.len() {
        let next = bytes.get(at + 1).copied();
        match bytes[at] {
            // A doubled quote closes one part and opens the next.
            quote @ (b'\'' | b'"' | b'`') => {
                at = after(at + 1, &char::from(quote).to_string());
            }
            b'#' => at = after(at, "\n"),
            b'-' if next == Some(b'-') && bytes.get(at + 2).is_none_or(u8::is_ascii_whitespace) => {
                at = after(at, "\n");
            }
            b'/' if next == Some(b'*') => at = after(at + 2, "*/"),
            b'$' if next.is_some_and(|b| b.is_ascii_digit()) => {
                let digits = bytes[at + 1..]
                    .iter()
                    .take_while(|b| b.is_ascii_digit())
                    .count();
                let end = at + 1 + digits;
                let number: usize = text[at + 1..end].parse().map_err(|_| BIND)?;
                let index = number.checked_sub(1).ok_or(BIND)?;
                ordered.push(*args.get(index).ok_or(BIND)?);
                used[index] = true;
                out.push_str(&text[copied..at]);
                out.push('?');
                (at, copied) = (end, end);
            }
            _ => at += 1,
        }
    }
    if ordered.is_empty() {
        return Ok((text.to_owned(), args.to_vec()));
    }
    if used.contains(&false) || ordered.len() > usize::from(u16::MAX) {
        return Err(BIND);
    }
    out.push_str(&text[copied..]);
    Ok((out, ordered))
}

fn bind(wanted: u16, args: &[Value<'_>]) -> Result<Vec<Cell>> {
    if usize::from(wanted) != args.len() {
        return Err(BIND);
    }
    Ok(args
        .iter()
        .map(|arg| match arg {
            Value::Null => Cell::NULL,
            Value::Bool(v) => Cell::Int(i64::from(*v)),
            Value::Int(v) => Cell::Int(*v),
            Value::Float(v) => Cell::Double(*v),
            Value::Text(v) => Cell::Bytes(v.as_bytes().to_vec()),
        })
        .collect())
}

async fn execute(conn: &mut Conn, text: &str, args: &[Value<'_>]) -> Result<u64> {
    // Only a trigger of SQLite may have a body.
    if text.contains(';') {
        return Err(INVALID);
    }
    let (text, args) = marked(text, args)?;
    let statement = conn.prep(text.as_str()).await.map_err(error)?;
    if !statement.columns().is_empty() {
        return Err(INVALID);
    }
    let params = bind(statement.num_params(), &args)?;
    conn.exec_drop(&statement, params).await.map_err(error)?;
    Ok(conn.affected_rows())
}

/// A read. A statement without columns is refused before it runs.
async fn query(conn: &mut Conn, text: &str, args: &[Value<'_>]) -> Result<Rows> {
    fetch(conn, text, args, true).await
}

/// A write that yields rows. MariaDB names their columns only once it has run,
/// so a statement without any is refused after it, and the caller takes it
/// back.
async fn returning(conn: &mut Conn, text: &str, args: &[Value<'_>]) -> Result<Rows> {
    fetch(conn, text, args, false).await
}

async fn fetch(conn: &mut Conn, text: &str, args: &[Value<'_>], read: bool) -> Result<Rows> {
    fn named(columns: &[Column]) -> Result<Rows> {
        let names: Vec<String> = columns.iter().map(|c| c.name_str().into_owned()).collect();
        Rows::new(names.iter().map(String::as_str))
    }
    let (text, args) = marked(text, args)?;
    let statement = conn.prep(text.as_str()).await.map_err(error)?;
    if read {
        named(&statement.columns())?;
    }
    let params = bind(statement.num_params(), &args)?;
    let mut rows = conn.exec_iter(&statement, params).await.map_err(error)?;
    let columns: Vec<Column> = rows.columns_ref().to_vec();
    let mut out = named(&columns);
    // The answer is read to its end whatever is wrong with it.
    while let Some(row) = rows.next().await.map_err(error)? {
        if let Ok(taken) = &mut out
            && let Err(code) = push(taken, &columns, row)
        {
            out = Err(code);
        }
    }
    drop(rows);
    out
}

fn push(out: &mut Rows, columns: &[Column], row: Row) -> Result<()> {
    for (column, cell) in columns.iter().zip(row.unwrap()) {
        out.push(encode(column, cell)?)?;
    }
    Ok(())
}

fn encode(column: &Column, cell: Cell) -> Result<String> {
    use ColumnType::*;
    const TYPE: &str = "sql_type";
    // `BOOLEAN` is a name for a small number that is one digit wide.
    let boolean = column.column_type() == MYSQL_TYPE_TINY
        && column.column_length() == 1
        && !column.flags().contains(ColumnFlags::UNSIGNED_FLAG);
    let number = matches!(
        column.column_type(),
        MYSQL_TYPE_TINY
            | MYSQL_TYPE_SHORT
            | MYSQL_TYPE_INT24
            | MYSQL_TYPE_LONG
            | MYSQL_TYPE_LONGLONG
            | MYSQL_TYPE_YEAR
    );
    let float = matches!(column.column_type(), MYSQL_TYPE_FLOAT | MYSQL_TYPE_DOUBLE);
    let text = matches!(
        column.column_type(),
        MYSQL_TYPE_VARCHAR
            | MYSQL_TYPE_VAR_STRING
            | MYSQL_TYPE_STRING
            | MYSQL_TYPE_TINY_BLOB
            | MYSQL_TYPE_BLOB
            | MYSQL_TYPE_MEDIUM_BLOB
            | MYSQL_TYPE_LONG_BLOB
    ) && column.character_set() != BINARY;
    Ok(match cell {
        Cell::NULL => "n".into(),
        Cell::Int(v) if boolean && (v == 0 || v == 1) => format!("b{v}"),
        Cell::Int(v) if number => format!("i{v}"),
        Cell::UInt(v) if number => format!("i{}", i64::try_from(v).map_err(|_| TYPE)?),
        Cell::Float(v) if float && v.is_finite() => format!("f{:?}", f64::from(v)),
        Cell::Double(v) if float && v.is_finite() => format!("f{v:?}"),
        Cell::Bytes(v) if text => {
            if v.len() >= 1 << 20 {
                return Err(LIMIT);
            }
            format!("t{}", String::from_utf8(v).map_err(|_| TYPE)?)
        }
        _ => return Err(TYPE),
    })
}

impl Levels for Mysql {
    fn begin(&mut self, limit: Duration) -> Result<()> {
        self.connect()?;
        // The server ends it too, should this process be stopped. MySQL has no
        // such limit for a transaction alone, so it is one for the session.
        let seconds = limit.as_secs() + 2;
        self.control(&format!("SET SESSION wait_timeout = {seconds}"))?;
        self.control("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")?;
        self.control("START TRANSACTION")
    }

    fn commit(&mut self) -> Result<()> {
        let result = self.control("COMMIT");
        // Session locks survive it and could block others.
        let _ = self.control("DO RELEASE_ALL_LOCKS()");
        let _ = self.control("SET SESSION wait_timeout = 28800");
        result.map_err(|code| match code {
            UNAVAILABLE | LIMIT => UNKNOWN,
            code => code,
        })
    }

    fn abandon(&mut self) {
        if self.control("ROLLBACK").is_ok() {
            let _ = self.control("DO RELEASE_ALL_LOCKS()");
            let _ = self.control("SET SESSION wait_timeout = 28800");
        }
    }

    fn mark(&mut self, level: usize) -> Result<()> {
        self.control(&format!("SAVEPOINT _kscript{level}"))
    }

    fn keep(&mut self, level: usize) -> Result<()> {
        self.control(&format!("RELEASE SAVEPOINT _kscript{level}"))
    }

    fn forget(&mut self, level: usize) -> Result<()> {
        self.control(&format!("ROLLBACK TO SAVEPOINT _kscript{level}"))?;
        self.control(&format!("RELEASE SAVEPOINT _kscript{level}"))
    }

    fn alive(&self) -> bool {
        self.conn.is_some()
    }
}

#[cfg(test)]
#[path = "tests_mysql.rs"]
mod tests;
