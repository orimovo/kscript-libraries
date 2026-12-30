use super::open::{Levels, UNKNOWN};
use super::{
    BIND, CACHE_SIZE, Driver, ERROR, INVALID, LIMIT, LONG, Request, Result, Rows, UNAVAILABLE,
    UNDONE, Value, makes_view,
};
use crate::flight::Flight;
use postgres::{
    CancelToken, Client, Config, GenericClient, NoTls, Row, Statement, Transaction,
    config::{ChannelBinding, Host, SslMode},
    fallible_iterator::FallibleIterator,
    types::{ToSql, Type},
};
use std::{
    collections::HashMap,
    net::{IpAddr, ToSocketAddrs},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering::SeqCst},
        mpsc,
    },
    thread,
    time::{Duration, Instant},
};
use tokio_postgres_rustls::MakeRustlsConnect;

type Cache = HashMap<String, Statement>;

pub(super) struct Postgres {
    /// None after a cancelled read, until the next request connects again.
    client: Option<Client>,
    pub(super) target: Target,
    cache: Cache,
    /// As `Sqlite::operator`.
    pub(super) operator: bool,
}

/// A checked address, the authority it needs and the settings of its sessions.
/// The queue and the shared state keep their tables behind one too.
pub(crate) struct Target {
    config: Config,
    tls: Option<MakeRustlsConnect>,
    setup: String,
    /// At most one, so that short reads cannot pile up connections.
    attempt: Option<Attempt>,
    /// An attempt hung. Only a new process gets rid of it.
    pub(crate) lost: bool,
    /// On this machine, so not the database that other people use.
    pub(super) local: bool,
    /// Looked up at each connection: every address of it has to be private.
    near: Option<(String, u16)>,
}

struct Session<'a, C> {
    client: &'a mut C,
    cache: &'a mut Cache,
    /// This process serves `kscript db`: a program cannot say so.
    operator: bool,
}

const STARTUP: Duration = Duration::from_secs(10);
const POLL: Duration = Duration::from_millis(25);
const STATEMENT: Duration = Duration::from_secs(5);

/// Trusts only the certificates in the configured file, never the public roots.
/// The file follows the same ownership rules as the service configuration.
fn connector(path: &str) -> Result<MakeRustlsConnect> {
    crate::private::authority(path)
        .and_then(crate::private::tls)
        .map(MakeRustlsConnect::new)
        .ok_or("invalid_database")
}

/// More time for a migration, if the server notices within a second that this
/// process is gone. One that cannot (some systems) keeps the usual limit.
fn patient(tx: &mut postgres::Transaction<'_>) -> Result<()> {
    let mut look = tx.transaction().map_err(error)?;
    let set = format!(
        "SET LOCAL client_connection_check_interval = '1s'; SET LOCAL statement_timeout = {}",
        LONG.as_millis()
    );
    if look.batch_execute(&set).is_ok() {
        look.commit().map_err(error)?;
    }
    Ok(())
}

fn start(config: &Config, tls: Option<MakeRustlsConnect>, setup: &str) -> Result<Client> {
    let mut client = match tls {
        Some(tls) => config.connect(tls),
        None => config.connect(NoTls),
    }
    .map_err(|e| {
        super::said::keep(&why(&e));
        UNAVAILABLE
    })?;
    client.batch_execute(setup).map_err(error)?;
    Ok(client)
}

/// A connection on its way. The connect timeout ends once TCP does, so the
/// handshake can hang for good and nothing can end it but this process.
struct Attempt {
    ready: mpsc::Receiver<(Result<Client>, Vec<String>)>,
    until: Instant,
}

impl Attempt {
    fn new(target: &Target) -> Self {
        let (done, ready) = mpsc::sync_channel(1);
        let (config, tls) = (target.config.clone(), target.tls.clone());
        let (setup, near) = (target.setup.clone(), target.near.clone());
        thread::spawn(move || {
            let mut config = config;
            let client = match near {
                Some(place) => nearest(&mut config, &place.0, &resolve(&place))
                    .and_then(|()| start(&config, tls, &setup)),
                None => start(&config, tls, &setup),
            };
            // What the driver said goes to the thread of the request.
            let _ = done.send((client, super::said::heard()));
        });
        Self {
            ready,
            until: Instant::now() + STARTUP,
        }
    }

    fn left(&self) -> Duration {
        self.until.saturating_duration_since(Instant::now())
    }

    /// Fails when the flight ends first. The attempt is then still going.
    fn wait(&self, flight: Option<&Flight>) -> Result<Option<Result<Client>>> {
        loop {
            let left = self.left();
            let wait = match flight {
                Some(flight) => {
                    flight.check()?;
                    left.min(POLL)
                }
                None => left,
            };
            match self.ready.recv_timeout(wait) {
                Ok((client, said)) => {
                    said.iter().for_each(|text| super::said::keep(text));
                    return Ok(Some(client));
                }
                Err(mpsc::RecvTimeoutError::Timeout) if !left.is_zero() => (),
                Err(_) => return Ok(None),
            }
        }
    }
}

/// Asks the server to cancel until `over`. One request is not enough: it does
/// nothing between two statements of the read. The session is dropped after
/// it, so a request that is late finds no other statement.
fn cancel(token: CancelToken, tls: Option<MakeRustlsConnect>, over: Arc<AtomicBool>) {
    thread::spawn(move || {
        while !over.load(SeqCst) {
            let _ = match &tls {
                Some(tls) => token.cancel_query(tls.clone()),
                None => token.cancel_query(NoTls),
            };
            thread::sleep(POLL);
        }
    });
}

/// What the server said, or else what the driver did. Neither holds the
/// password of the connection.
fn why(e: &postgres::Error) -> String {
    match e.as_db_error() {
        Some(db) => match db.detail() {
            Some(detail) => format!("{}: {detail}", db.message()),
            None => db.message().to_owned(),
        },
        // Its own display leaves out the cause.
        None => std::iter::successors(std::error::Error::source(e), |e| e.source())
            .fold(e.to_string(), |said, cause| format!("{said}: {cause}")),
    }
}

fn error(e: postgres::Error) -> &'static str {
    super::said::keep(&why(&e));
    match e.code().map(|c| c.code()) {
        Some(code) if code.starts_with("23") => "sql_constraint",
        Some("55P03" | "40P01" | "40001") => "sql_busy",
        Some("57014") => LIMIT,
        Some("42P01") => "sql_no_table",
        Some("42703") => "sql_no_column",
        Some("42601") => "sql_syntax",
        _ if e.is_closed() => UNAVAILABLE,
        _ => ERROR,
    }
}

fn resolve(place: &(String, u16)) -> Vec<IpAddr> {
    let found = (place.0.as_str(), place.1).to_socket_addrs();
    found.map_or(vec![], |all| all.map(|one| one.ip()).collect())
}

/// The connection goes to the addresses that were looked at, and to no other.
fn nearest(config: &mut Config, name: &str, addresses: &[IpAddr]) -> Result<()> {
    if addresses.is_empty() || !addresses.iter().all(|ip| crate::redis::near(*ip, true)) {
        return Err(UNAVAILABLE);
    }
    for (index, address) in addresses.iter().take(8).enumerate() {
        // It takes one name for each address, and tries them in turn.
        if index > 0 {
            config.host(name);
        }
        config.hostaddr(*address);
    }
    Ok(())
}

impl Target {
    /// `private` is `privateNetwork` of the configuration: one name or address
    /// of a private network may be reached without TLS.
    pub(crate) fn new(url: &str, ca: Option<&str>, setup: &str, private: bool) -> Result<Self> {
        let mut config = url.parse::<Config>().map_err(|_| "invalid_database")?;
        // Never let hostaddr override a checked socket or host.
        if config.get_hosts().is_empty()
            || !config.get_hostaddrs().is_empty()
            || !config.get_hosts().iter().all(|host| match host {
                // An unencoded `@` in a password lands here. Never resolve it.
                Host::Tcp(name) => !name.contains('@'),
                #[cfg(unix)]
                Host::Unix(path) => path.is_absolute(),
            })
        {
            return Err("invalid_database");
        }
        // Without TLS, credentials may only reach this machine.
        let local = config.get_hosts().iter().all(|host| match host {
            Host::Tcp(name) => name.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback()),
            #[cfg(unix)]
            Host::Unix(_) => true,
        });
        let near = match (config.get_hosts(), config.get_ports()) {
            ([Host::Tcp(name)], ports) if private && ca.is_none() && !local => {
                let literal = name.parse::<IpAddr>();
                if literal.is_ok_and(|ip| !crate::redis::near(ip, true))
                    || config.get_ssl_mode() == SslMode::Require
                {
                    return Err("invalid_database");
                }
                Some((name.clone(), ports.first().copied().unwrap_or(5432)))
            }
            _ => None,
        };
        let tls = match ca {
            None if !local && near.is_none() => return Err("invalid_database"),
            None => None,
            // A configured authority means TLS. Refuse any form that could
            // connect without it: another sslmode, or a socket.
            Some(path) => {
                if config.get_ssl_mode() != SslMode::Require
                    || !config
                        .get_hosts()
                        .iter()
                        .all(|host| matches!(host, Host::Tcp(_)))
                {
                    return Err("invalid_database");
                }
                config.channel_binding(ChannelBinding::Require);
                Some(connector(path)?)
            }
        };
        config.connect_timeout(Duration::from_secs(5));
        Ok(Self {
            local,
            near,
            config,
            tls,
            setup: setup.to_owned(),
            attempt: None,
            lost: false,
        })
    }

    /// A read that ends first leaves the attempt to the next request.
    pub(crate) fn connect(&mut self, flight: Option<&Flight>) -> Result<Client> {
        if self.attempt.is_none() {
            self.attempt = Some(Attempt::new(self));
        }
        let result = self.attempt.as_ref().unwrap().wait(flight)?;
        self.attempt = None;
        self.lost = result.is_none();
        result.unwrap_or(Err(UNAVAILABLE))
    }
}

/// Whether both name the same user of the same database, so that one can read
/// the other's tables. An address written in another way is not noticed.
pub(crate) fn same(one: &str, other: &str) -> bool {
    let place = |url: &str| {
        let config = url.parse::<Config>().ok()?;
        let ports = match config.get_ports() {
            [] => vec![5432],
            ports => ports.to_vec(),
        };
        let user = config.get_user()?.to_owned();
        let name = config.get_dbname().unwrap_or(&user).to_owned();
        Some((config.get_hosts().to_vec(), ports, user, name))
    };
    place(one).is_some_and(|one| Some(one) == place(other))
}

impl Postgres {
    pub(super) fn open(url: &str, ca: Option<&str>, private: bool) -> Result<Self> {
        let mut target = Target::new(
            url,
            ca,
            "SET statement_timeout = '5s'; SET lock_timeout = '3s';
            SET search_path = public;",
            private,
        )?;
        Ok(Self {
            client: Some(target.connect(None)?),
            target,
            cache: Cache::new(),
            operator: super::sqlite::marked(),
        })
    }

    pub(super) fn run(
        &mut self,
        request: Request<'_>,
        flight: Option<&Flight>,
        open: Option<Instant>,
    ) -> Result<Vec<String>> {
        let mut client = match self.client.take() {
            Some(client) => client,
            // A new session would not have the transaction.
            None if open.is_some() => return Err(UNAVAILABLE),
            None => self.target.connect(flight)?,
        };
        let mut clean = true;
        let result = if let Some(flight) = flight {
            let over = Arc::new(AtomicBool::new(false));
            let stop = {
                let (token, tls, over) = (
                    client.cancel_token(),
                    self.target.tls.clone(),
                    Arc::clone(&over),
                );
                move || cancel(token, tls, over)
            };
            let work = || self.dispatch(&mut client, request, Some(flight), open, &mut clean);
            let done = flight.during(stop, work);
            over.store(true, SeqCst);
            match done {
                Ok((result, true)) => {
                    self.cache.clear();
                    return result;
                }
                Ok((result, false)) => result,
                // Cancelled before anything was sent.
                Err(code) => Err(code),
            }
        } else {
            self.dispatch(&mut client, request, None, open, &mut clean)
        };
        // A failed rollback leaves a session that refuses the next request.
        if clean {
            self.client = Some(client);
        }
        // Invalidated result types must not poison future calls on this session.
        if result.is_err() {
            self.cache.clear();
        }
        result
    }

    fn dispatch(
        &mut self,
        client: &mut Client,
        request: Request<'_>,
        flight: Option<&Flight>,
        open: Option<Instant>,
        clean: &mut bool,
    ) -> Result<Vec<String>> {
        if let Some(until) = open {
            return self.inside(client, request, flight, until, clean);
        }
        if matches!(request, Request::Query(_)) {
            // A SELECT can call functions that write. The database refuses
            // them here, and rolling back undoes any session setting.
            let mut tx = client
                .build_transaction()
                .read_only(true)
                .start()
                .map_err(error)?;
            let reply = limit(&mut tx, flight).and_then(|()| {
                request.apply(&mut Session {
                    client: &mut tx,
                    cache: &mut self.cache,
                    operator: self.operator,
                })
            });
            *clean = false;
            tx.rollback().map_err(error)?;
            // Session locks survive a rollback and could block migrations.
            client
                .batch_execute("SELECT pg_advisory_unlock_all()")
                .map_err(error)?;
            *clean = true;
            return reply;
        }
        if !request.atomic() {
            return request.apply(&mut Session {
                client,
                cache: &mut self.cache,
                operator: self.operator,
            });
        }
        let mut tx = client.transaction().map_err(error)?;
        let mut temporary = Cache::new();
        let cache = if matches!(request, Request::Migrations(_)) {
            self.cache.clear();
            // Serialize the first migration too, before the history table exists.
            tx.query_one("SELECT pg_advisory_xact_lock(1263751500)", &[])
                .map_err(error)?;
            if matches!(&request, Request::Migrations(plan) if plan.patient()) {
                patient(&mut tx)?;
            }
            &mut temporary
        } else {
            &mut self.cache
        };
        let tentative = request.tentative();
        let reply = request.apply(&mut Session {
            client: &mut tx,
            cache,
            operator: self.operator,
        })?;
        // Dropping it rolls it back.
        if !(tentative && UNDONE.contains(&reply[0].as_str())) {
            tx.commit().map_err(error)?;
        }
        Ok(reply)
    }
}

impl Postgres {
    /// A request in the open transaction. PostgreSQL gives up on the whole of
    /// it after one failure, so each request can be undone by itself.
    fn inside(
        &mut self,
        client: &mut Client,
        request: Request<'_>,
        flight: Option<&Flight>,
        until: Instant,
        clean: &mut bool,
    ) -> Result<Vec<String>> {
        let query = matches!(request, Request::Query(_));
        let mut left = until
            .saturating_duration_since(Instant::now())
            .min(STATEMENT);
        if let Some(flight) = flight {
            flight.check()?;
            left = left.min(flight.left());
        }
        let left = left.as_millis() + 1;
        // A SELECT can call functions that write. Undoing the savepoint gives
        // the setting back.
        let only = if query {
            "SET LOCAL transaction_read_only = on;"
        } else {
            ""
        };
        *clean = false;
        client
            .batch_execute(&format!(
                "SAVEPOINT _kscript; {only} SET LOCAL statement_timeout = {left}"
            ))
            .map_err(error)?;
        let result = request.apply(&mut Session {
            client,
            cache: &mut self.cache,
            operator: self.operator,
        });
        let end = if query || result.is_err() {
            "ROLLBACK TO _kscript; RELEASE _kscript"
        } else {
            "RELEASE _kscript"
        };
        let ended = client.batch_execute(end).map_err(error);
        *clean = ended.is_ok();
        result.and_then(|reply| ended.map(|()| reply))
    }

    fn control(&mut self, text: &str) -> Result<()> {
        let client = self.client.as_mut().ok_or(UNAVAILABLE)?;
        let result = client.batch_execute(text).map_err(error);
        if result.is_err() {
            self.client = None;
            self.cache.clear();
        }
        result
    }
}

impl Levels for Postgres {
    fn begin(&mut self, limit: Duration) -> Result<()> {
        if self.client.is_none() {
            self.client = Some(self.target.connect(None)?);
        }
        // The server ends it too, should this process be stopped.
        self.control(&format!(
            "BEGIN ISOLATION LEVEL SERIALIZABLE; \
             SET LOCAL idle_in_transaction_session_timeout = {}",
            limit.as_millis() + 1000
        ))
    }

    fn commit(&mut self) -> Result<()> {
        let result = self.control("COMMIT");
        // Session locks survive it and could block migrations.
        let _ = self.control("SELECT pg_advisory_unlock_all()");
        result.map_err(|code| if code == UNAVAILABLE { UNKNOWN } else { code })
    }

    fn abandon(&mut self) {
        self.cache.clear();
        if self.control("ROLLBACK").is_ok() {
            let _ = self.control("SELECT pg_advisory_unlock_all()");
        }
    }

    fn mark(&mut self, level: usize) -> Result<()> {
        self.control(&format!("SAVEPOINT _kscript{level}"))
    }

    fn keep(&mut self, level: usize) -> Result<()> {
        self.control(&format!("RELEASE _kscript{level}"))
    }

    fn forget(&mut self, level: usize) -> Result<()> {
        self.control(&format!(
            "ROLLBACK TO _kscript{level}; RELEASE _kscript{level}"
        ))
    }

    fn alive(&self) -> bool {
        self.client.is_some()
    }
}

/// The database stops at the deadline of the read even if this process is gone.
/// The rollback restores the limit of the session.
fn limit(tx: &mut Transaction<'_>, flight: Option<&Flight>) -> Result<()> {
    let Some(flight) = flight else {
        return Ok(());
    };
    flight.check()?;
    // Rounded up: zero would mean no limit.
    let left = flight.left().as_millis() + 1;
    tx.batch_execute(&format!("SET LOCAL statement_timeout = {left}"))
        .map_err(error)
}

impl<C: GenericClient> Session<'_, C> {
    fn prepare(&mut self, text: &str) -> Result<Statement> {
        if let Some(statement) = self.cache.get(text) {
            return Ok(statement.clone());
        }
        let statement = self.client.prepare(text).map_err(error)?;
        if self.cache.len() >= CACHE_SIZE {
            self.cache.clear();
        }
        self.cache.insert(text.to_owned(), statement.clone());
        Ok(statement)
    }
}

type Param<'a> = Box<dyn ToSql + Sync + 'a>;

fn bind<'a>(statement: &Statement, args: &'a [Value<'a>]) -> Result<Vec<Param<'a>>> {
    if statement.params().len() != args.len() {
        return Err(BIND);
    }
    statement
        .params()
        .iter()
        .zip(args)
        .map(|(ty, arg)| -> Result<Param<'a>> {
            Ok(match (ty, arg) {
                (&Type::BOOL, Value::Bool(v)) => Box::new(v),
                (&Type::INT2, Value::Int(v)) => Box::new(i16::try_from(*v).map_err(|_| BIND)?),
                (&Type::INT4, Value::Int(v)) => Box::new(i32::try_from(*v).map_err(|_| BIND)?),
                (&Type::INT8, Value::Int(v)) => Box::new(v),
                (&Type::FLOAT4, Value::Float(v)) if (*v as f32).is_finite() => Box::new(*v as f32),
                (&Type::FLOAT8, Value::Float(v)) => Box::new(v),
                (&Type::TEXT | &Type::VARCHAR | &Type::BPCHAR | &Type::NAME, Value::Text(v)) => {
                    Box::new(*v)
                }
                (&Type::BOOL, Value::Null) => Box::new(None::<bool>),
                (&Type::INT2, Value::Null) => Box::new(None::<i16>),
                (&Type::INT4, Value::Null) => Box::new(None::<i32>),
                (&Type::INT8, Value::Null) => Box::new(None::<i64>),
                (&Type::FLOAT4, Value::Null) => Box::new(None::<f32>),
                (&Type::FLOAT8, Value::Null) => Box::new(None::<f64>),
                (&Type::TEXT | &Type::VARCHAR | &Type::BPCHAR | &Type::NAME, Value::Null) => {
                    Box::new(None::<&str>)
                }
                _ => return Err(BIND),
            })
        })
        .collect()
}

fn encode(row: &Row, index: usize, ty: &Type) -> Result<String> {
    macro_rules! read {
        ($kind:ty) => {
            match row.try_get::<_, Option<$kind>>(index).map_err(error)? {
                Some(v) => v,
                None => return Ok("n".into()),
            }
        };
    }
    Ok(match ty {
        &Type::BOOL => {
            if read!(bool) {
                "b1".into()
            } else {
                "b0".into()
            }
        }
        &Type::INT2 => format!("i{}", read!(i16)),
        &Type::INT4 => format!("i{}", read!(i32)),
        &Type::INT8 => format!("i{}", read!(i64)),
        &Type::FLOAT4 | &Type::FLOAT8 => {
            let n = if *ty == Type::FLOAT4 {
                f64::from(read!(f32))
            } else {
                read!(f64)
            };
            if !n.is_finite() {
                return Err("sql_type");
            }
            format!("f{n:?}")
        }
        &Type::TEXT | &Type::VARCHAR | &Type::BPCHAR | &Type::NAME => {
            let text = read!(&str);
            if text.len() >= 1 << 20 {
                return Err(LIMIT);
            }
            format!("t{text}")
        }
        _ => return Err("sql_type"),
    })
}

impl<C: GenericClient> Driver for Session<'_, C> {
    fn execute(&mut self, text: &str, args: &[Value<'_>]) -> Result<u64> {
        // A function or a procedure comes from the operator, whatever it holds.
        if !self.operator && super::creates_routine(text) {
            return Err(INVALID);
        }
        // A text of several statements is refused by the protocol too: only one
        // is prepared. Only the body of a function has `;`.
        if text.contains(';') && !(self.operator && super::makes_function(text)) {
            return Err(INVALID);
        }
        let statement = self.prepare(text)?;
        if !statement.columns().is_empty() {
            return Err(INVALID);
        }
        let params = bind(&statement, args)?;
        let refs: Vec<_> = params.iter().map(|p| p.as_ref()).collect();
        self.client.execute(&statement, &refs).map_err(error)
    }

    fn query(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        let statement = self.prepare(text)?;
        let mut out = Rows::new(statement.columns().iter().map(|c| c.name()))?;
        let params = bind(&statement, args)?;
        let refs = params.iter().map(|p| p.as_ref());
        let mut stream = self.client.query_raw(&statement, refs).map_err(error)?;
        while let Some(row) = stream.next().map_err(error)? {
            for (index, column) in statement.columns().iter().enumerate() {
                out.push(encode(&row, index, column.type_())?)?;
            }
        }
        Ok(out)
    }

    // PostgreSQL has no readonly flag to check, and `Rows` rejects a statement
    // without columns before it runs.
    fn returning(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        self.query(text, args)
    }

    fn schema(&mut self) -> Result<Rows> {
        self.query("SELECT table_name::text, column_name::text, ordinal_position::int AS position,
                data_type::text, is_nullable::text, column_default::text, character_maximum_length::int AS max_length
            FROM information_schema.columns WHERE table_schema = 'public'
            UNION ALL
            SELECT tablename::text, indexname::text, 0, 'index', NULL, indexdef, NULL
            FROM pg_indexes WHERE schemaname = 'public' AND tablename <> '_kscript_migrations'
            UNION ALL
            SELECT rel.relname::text, con.conname::text, 0, 'constraint', NULL,
                pg_get_constraintdef(con.oid), NULL
            FROM pg_constraint con JOIN pg_class rel ON con.conrelid = rel.oid
            JOIN pg_namespace ns ON ns.oid = rel.relnamespace
            WHERE ns.nspname = 'public' AND rel.relname <> '_kscript_migrations'
            ORDER BY 1, 3, 2, 4", &[])
    }

    fn tables(&mut self) -> Result<Rows> {
        self.query(
            "SELECT tablename::text AS name FROM pg_tables WHERE schemaname = 'public' ORDER BY 1",
            &[],
        )
    }

    fn recorded(&mut self) -> Result<bool> {
        let found = self.query(
            "SELECT to_regclass('public._kscript_migrations') IS NOT NULL AS found",
            &[],
        )?;
        Ok(found.cells() == ["b1"])
    }

    // PostgreSQL changes a table in its place.
    fn rebuild(&mut self, _: &str, _: &str, _: &[&str], _: &str) -> Result<()> {
        Err(INVALID)
    }

    // A view goes with the table that it reads: see `drop_table`. One that
    // reads no table stays, so each that a migration makes is dropped by name.
    fn drop_views(&mut self, statements: &[&str]) -> Result<()> {
        let views = self.query(
            "SELECT viewname::text AS name FROM pg_views WHERE schemaname = 'public'",
            &[],
        )?;
        for cell in views.cells() {
            let name = &cell[1..];
            if statements.iter().any(|text| makes_view(text, name)) {
                let quoted = name.replace('"', "\"\"");
                // Another view that reads it can have taken it along.
                self.execute(&format!("DROP VIEW IF EXISTS \"{quoted}\" CASCADE"), &[])?;
            }
        }
        Ok(())
    }

    // Tables that point to each other cannot go in any order.
    fn drop_table(&mut self, quoted: &str) -> Result<()> {
        self.execute(&format!("DROP TABLE {quoted} CASCADE"), &[])
            .map(|_| ())
    }

    fn describe(&mut self) -> Result<Vec<String>> {
        Err(INVALID)
    }

    fn differs(&mut self, _: &[&str]) -> Result<Vec<String>> {
        Err(INVALID)
    }
}

#[cfg(test)]
#[path = "../../../tests/postgres_tls.rs"]
mod tls;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_password_leaves_this_machine_without_tls_only_on_a_private_network() {
        let new = |url: &str, ca: Option<&str>, private: bool| Target::new(url, ca, "", private);
        for url in [
            "postgresql://app:x@database/shop",
            "postgresql://app:x@database:5433/shop?sslmode=disable",
            "postgresql://app:x@10.1.2.3/shop",
        ] {
            assert!(new(url, None, false).is_err(), "{url}");
            let target = new(url, None, true).unwrap_or_else(|code| panic!("{url} {code}"));
            assert!(target.near.is_some() && !target.local);
        }
        for url in [
            "postgresql://app:x@8.8.8.8/shop",
            "postgresql://app:x@one,two/shop",
            // Whoever asks for TLS has to get it.
            "postgresql://app:x@database/shop?sslmode=require",
        ] {
            assert!(new(url, None, true).is_err(), "{url}");
        }
        assert!(
            new("postgresql://app:x@127.0.0.1/shop", None, true).is_ok_and(|t| t.near.is_none())
        );

        let looked = |addresses: &[&str]| {
            let all: Vec<IpAddr> = addresses.iter().map(|a| a.parse().unwrap()).collect();
            let mut config = "postgresql://app@database".parse::<Config>().unwrap();
            nearest(&mut config, "database", &all).map(|()| config.get_hostaddrs().to_vec())
        };
        let two = ["172.18.0.2", "fd00::2"];
        assert_eq!(looked(&two), Ok(two.map(|a| a.parse().unwrap()).to_vec()));
        for bad in [
            &[][..],
            &["8.8.8.8"],
            &["172.18.0.2", "8.8.8.8"],
            &["::ffff:8.8.8.8"],
        ] {
            assert_eq!(looked(bad), Err(UNAVAILABLE), "{bad:?}");
        }
    }

    /// The name of this machine leads to an address that is near.
    #[test]
    fn a_name_of_the_private_network_reaches_the_server() {
        let Ok(url) = std::env::var("KSCRIPT_TEST_POSTGRES") else {
            return;
        };
        let named = url.replace("127.0.0.1", "localhost");
        assert!(Postgres::open(&named, None, false).is_err());
        assert!(Postgres::open(&named, None, true).is_ok());
    }
}
