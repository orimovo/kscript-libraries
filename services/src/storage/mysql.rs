//! MySQL and MariaDB. The driver is asynchronous, so each worker runs its one
//! connection on a runtime of its own and nothing happens between requests. A
//! statement that takes too long, or whose reader is gone, ends with its
//! session: the server rolls back what that session had not saved.
use super::open::{Levels, UNKNOWN};
use super::{BIND, CACHE_SIZE, ERROR, INVALID, LIMIT, Request, Result, Rows, UNAVAILABLE, Value};
use crate::flight::Flight;
use mysql_async::{
    Column, Conn, Error, Opts, OptsBuilder, PoolOpts, Row, SslOpts, Value as Cell,
    consts::{ColumnFlags, ColumnType},
    prelude::Queryable,
};
use std::{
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
    "SET SESSION sql_mode = 'ANSI,STRICT_ALL_TABLES,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION'",
    "SET SESSION time_zone = '+00:00'",
    "SET SESSION innodb_lock_wait_timeout = 3, lock_wait_timeout = 3",
];

pub(super) struct Mysql {
    /// None after a session was ended, until the next request connects again.
    conn: Option<Conn>,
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

async fn connect(opts: Opts, near: Option<(String, u16)>) -> Result<Conn> {
    let opts = match near {
        None => opts,
        Some(place) => {
            let found = tokio::task::spawn_blocking(move || {
                let found = (place.0.as_str(), place.1).to_socket_addrs();
                found.map_or(vec![], |all| all.map(|one| one.ip()).collect())
            });
            let addresses = nearest(&found.await.map_err(|_| UNAVAILABLE)?)?;
            OptsBuilder::from_opts(opts)
                .resolved_ips(Some(addresses))
                .into()
        }
    };
    Conn::new(opts).await.map_err(|e| {
        super::said::keep(&e.to_string());
        UNAVAILABLE
    })
}

fn error(e: Error) -> &'static str {
    super::said::keep(&e.to_string());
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
async fn end(opts: Opts, id: u32) {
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
            self.conn = Some(self.runtime.block_on(async move {
                timeout(STARTUP, connect(opts, near))
                    .await
                    .unwrap_or(Err(UNAVAILABLE))
            })?);
        }
        Ok(())
    }

    /// Ends the session, and with it all that it had not saved.
    fn drop_session(&mut self, conn: Conn) {
        let (mut opts, id) = (self.target.opts.clone(), conn.id());
        if let Some(near) = self.target.near.clone() {
            let found = (near.0.as_str(), near.1).to_socket_addrs();
            let found = found.map_or(vec![], |all| all.map(|one| one.ip()).collect::<Vec<_>>());
            match nearest(&found) {
                Ok(addresses) => {
                    opts = OptsBuilder::from_opts(opts)
                        .resolved_ips(Some(addresses))
                        .into();
                }
                Err(_) => return,
            }
        }
        self.runtime.block_on(async move {
            drop(conn);
            end(opts, id).await;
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
                self.drop_session(conn);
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
        let mut until = Instant::now() + STATEMENT;
        if let Some(open) = open {
            until = until.min(open);
        }
        if let Some(flight) = flight {
            flight.check()?;
            until = until.min(Instant::now() + flight.left());
        }
        let mut conn = self.conn.take().ok_or(UNAVAILABLE)?;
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
                // A read that was cancelled after its answer keeps the session.
                self.conn = Some(conn);
                result
            }
            Err(code) => {
                self.drop_session(conn);
                Err(code)
            }
        }
    }
}

/// `inside` an open transaction, which is what undoes a failure of the whole.
async fn dispatch(conn: &mut Conn, request: Request<'_>, inside: bool) -> Result<Vec<String>> {
    // The statements of migrations are not written for these databases yet.
    if matches!(request, Request::Migrations(_) | Request::Describe) {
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
        _ => conn.query_drop(end).await.map_err(|e| {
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
            let rows = query(conn, s.text, &s.args).await?;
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
    let statement = conn.prep(text).await.map_err(error)?;
    if !statement.columns().is_empty() {
        return Err(INVALID);
    }
    let params = bind(statement.num_params(), args)?;
    conn.exec_drop(&statement, params).await.map_err(error)?;
    Ok(conn.affected_rows())
}

async fn query(conn: &mut Conn, text: &str, args: &[Value<'_>]) -> Result<Rows> {
    let statement = conn.prep(text).await.map_err(error)?;
    let columns: Vec<Column> = statement.columns().to_vec();
    let names: Vec<String> = columns.iter().map(|c| c.name_str().into_owned()).collect();
    // A statement without columns is refused before it runs.
    let mut out = Rows::new(names.iter().map(String::as_str))?;
    let params = bind(statement.num_params(), args)?;
    let mut rows = conn.exec_iter(&statement, params).await.map_err(error)?;
    let mut failed = None;
    while let Some(row) = rows.next().await.map_err(error)? {
        if failed.is_none() {
            failed = push(&mut out, &columns, row).err();
        }
    }
    drop(rows);
    failed.map_or(Ok(out), Err)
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
        result.map_err(|code| if code == UNAVAILABLE { UNKNOWN } else { code })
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
