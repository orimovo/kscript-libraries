//! The identity store is one SQLite file on one host, or one PostgreSQL schema
//! that several hosts share. Both answer the same statements, written for
//! SQLite with the names of rusqlite.
//!
//! What SQLite gives by having one writer at a time, PostgreSQL gets from one
//! advisory lock: every write transaction takes it, and a single statement
//! that writes runs in a transaction of its own. A statement that only reads
//! starts with `SELECT`.
use super::kept::Kept;
use crate::{
    storage::pg::Target,
    tables::{self, Fault},
};
use postgres::types::{IsNull, ToSql, Type, to_sql_checked};
use rusqlite::{Connection, ErrorCode, types::ValueRef};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    ops::Deref,
    time::Duration,
};

/// The first of the two numbers of the advisory lock, the schema is the other.
const LOCK: i32 = i32::from_be_bytes(*b"KSID");

#[derive(Clone, Debug, PartialEq)]
pub(crate) enum Value {
    Null,
    Int(i64),
    Real(f64),
    Bool(bool),
    Text(String),
    Blob(Vec<u8>),
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) enum Error {
    /// `query_row` found nothing.
    NoRows,
    /// Another writer held the lock for too long.
    Busy,
    Failed,
}

pub(crate) type Result<T> = std::result::Result<T, Error>;

pub(crate) trait OptionalExtension<T> {
    fn optional(self) -> Result<Option<T>>;
}

impl<T> OptionalExtension<T> for Result<T> {
    fn optional(self) -> Result<Option<T>> {
        match self {
            Ok(value) => Ok(Some(value)),
            Err(Error::NoRows) => Ok(None),
            Err(error) => Err(error),
        }
    }
}

pub(crate) trait ToValue {
    fn to_value(&self) -> Value;
}

impl<T: ToValue + ?Sized> ToValue for &T {
    fn to_value(&self) -> Value {
        (**self).to_value()
    }
}

impl<T: ToValue> ToValue for Option<T> {
    fn to_value(&self) -> Value {
        self.as_ref().map_or(Value::Null, ToValue::to_value)
    }
}

impl ToValue for str {
    fn to_value(&self) -> Value {
        Value::Text(self.to_owned())
    }
}

impl ToValue for String {
    fn to_value(&self) -> Value {
        Value::Text(self.clone())
    }
}

impl ToValue for bool {
    fn to_value(&self) -> Value {
        Value::Bool(*self)
    }
}

impl ToValue for Vec<u8> {
    fn to_value(&self) -> Value {
        Value::Blob(self.clone())
    }
}

impl ToValue for [u8] {
    fn to_value(&self) -> Value {
        Value::Blob(self.to_vec())
    }
}

impl<const N: usize> ToValue for [u8; N] {
    fn to_value(&self) -> Value {
        Value::Blob(self.to_vec())
    }
}

macro_rules! whole {
    ($($type:ty),*) => {$(
        impl ToValue for $type {
            fn to_value(&self) -> Value {
                // No setting or row comes near the end of an i64.
                Value::Int(i64::try_from(*self).unwrap_or(i64::MAX))
            }
        }
    )*};
}
whole!(i32, i64, u32, u64, usize);

pub(crate) trait Params {
    fn values(self) -> Vec<Value>;
}

impl Params for &[Value] {
    fn values(self) -> Vec<Value> {
        self.to_vec()
    }
}

impl Params for [&str; 0] {
    fn values(self) -> Vec<Value> {
        Vec::new()
    }
}

macro_rules! arrays {
    ($($n:literal),*) => {$(
        impl<T: ToValue> Params for [T; $n] {
            fn values(self) -> Vec<Value> {
                self.iter().map(ToValue::to_value).collect()
            }
        }
    )*};
}
arrays!(1, 2, 3, 4, 5, 6);

macro_rules! params {
    ($($value:expr),* $(,)?) => {
        &[$($crate::identity::db::ToValue::to_value(&$value)),*][..]
    };
}
pub(crate) use params;

pub(crate) trait FromValue: Sized {
    fn from_value(value: &Value) -> Result<Self>;
}

impl FromValue for i64 {
    fn from_value(value: &Value) -> Result<Self> {
        match value {
            Value::Int(n) => Ok(*n),
            Value::Bool(b) => Ok((*b).into()),
            _ => Err(Error::Failed),
        }
    }
}

macro_rules! narrow {
    ($($type:ty),*) => {$(
        impl FromValue for $type {
            fn from_value(value: &Value) -> Result<Self> {
                i64::from_value(value)?.try_into().map_err(|_| Error::Failed)
            }
        }
    )*};
}
narrow!(u8, u32, i32, usize);

#[cfg(test)]
impl FromValue for f64 {
    fn from_value(value: &Value) -> Result<Self> {
        match value {
            Value::Real(n) => Ok(*n),
            Value::Int(n) => Ok(*n as f64),
            _ => Err(Error::Failed),
        }
    }
}

impl FromValue for bool {
    fn from_value(value: &Value) -> Result<Self> {
        Ok(i64::from_value(value)? != 0)
    }
}

impl FromValue for String {
    fn from_value(value: &Value) -> Result<Self> {
        match value {
            Value::Text(text) => Ok(text.clone()),
            _ => Err(Error::Failed),
        }
    }
}

impl FromValue for Vec<u8> {
    fn from_value(value: &Value) -> Result<Self> {
        match value {
            Value::Blob(bytes) => Ok(bytes.clone()),
            _ => Err(Error::Failed),
        }
    }
}

impl<T: FromValue> FromValue for Option<T> {
    fn from_value(value: &Value) -> Result<Self> {
        match value {
            Value::Null => Ok(None),
            value => T::from_value(value).map(Some),
        }
    }
}

pub(crate) struct Row(Vec<Value>);

/// Only one type, so that a number written in a call is one.
pub(crate) trait At {
    fn at(self) -> usize;
}

impl At for usize {
    fn at(self) -> usize {
        self
    }
}

impl Row {
    pub(crate) fn get<I: At, T: FromValue>(&self, at: I) -> Result<T> {
        T::from_value(self.0.get(at.at()).ok_or(Error::Failed)?)
    }
}

/// Where a store on a server is, and what it takes to reach it.
pub(crate) struct Server<'a> {
    pub url: &'a str,
    pub ca: Option<&'a str>,
    pub name: Option<&'a str>,
    pub private: bool,
    /// The tables, in the order that an upgrade adds them.
    pub steps: &'static [&'static str],
}

struct Postgres {
    target: Target,
    client: Option<postgres::Client>,
    cache: HashMap<String, postgres::Statement>,
    /// The statements as PostgreSQL reads them.
    translated: HashMap<String, String>,
}

pub(crate) struct Db {
    kind: Kind,
    /// Where sessions are, when the settings name a Redis server for them.
    /// Without it they are rows of the store.
    kept: Option<Box<Kept>>,
    /// What waits until the write lock is free: see `later`.
    later: RefCell<Vec<Job>>,
    writing: Cell<bool>,
}

type Job = Box<dyn FnOnce(&Kept) -> std::result::Result<(), &'static str> + Send>;

enum Kind {
    File(Connection),
    Server {
        state: Box<RefCell<Postgres>>,
        /// Inside a transaction a lost connection is never replaced: what
        /// follows would run without the lock.
        open: Cell<bool>,
        /// A statement failed in this transaction. PostgreSQL keeps nothing
        /// of it, but answers its `COMMIT` without an error.
        failed: Cell<bool>,
    },
}

impl From<Connection> for Db {
    fn from(connection: Connection) -> Self {
        Self {
            kind: Kind::File(connection),
            kept: None,
            later: RefCell::default(),
            writing: Cell::new(false),
        }
    }
}

/// What SQLite calls `max` of two values, PostgreSQL calls `greatest`.
fn for_sqlite(sql: &str) -> std::borrow::Cow<'_, str> {
    if sql.contains("greatest(") {
        sql.replace("greatest(", "max(").into()
    } else {
        sql.into()
    }
}

/// The differences between the two that the statements of the store run into.
fn for_postgres(sql: &str) -> String {
    let mut text = sql
        .replace(
            "unixepoch('subsec')",
            "(extract(epoch FROM statement_timestamp())::float8)",
        )
        .replace(
            "unixepoch()",
            "floor(extract(epoch FROM statement_timestamp()))::bigint",
        )
        .replace("AS INTEGER)", "AS BIGINT)")
        .replace("INDEXED BY users_old_hash", "");
    // `?1` is `$1`. No statement has a `?` in a text.
    text = text.replace('?', "$");
    text
}

fn reads(sql: &str) -> bool {
    sql.trim_start().starts_with("SELECT")
}

impl rusqlite::ToSql for Value {
    fn to_sql(&self) -> rusqlite::Result<rusqlite::types::ToSqlOutput<'_>> {
        use rusqlite::types::ToSqlOutput;
        Ok(ToSqlOutput::Borrowed(match self {
            Value::Null => ValueRef::Null,
            Value::Int(n) => ValueRef::Integer(*n),
            Value::Real(n) => ValueRef::Real(*n),
            Value::Bool(b) => ValueRef::Integer((*b).into()),
            Value::Text(text) => ValueRef::Text(text.as_bytes()),
            Value::Blob(bytes) => ValueRef::Blob(bytes),
        }))
    }
}

impl ToSql for Value {
    fn to_sql(
        &self,
        ty: &Type,
        out: &mut postgres::types::private::BytesMut,
    ) -> std::result::Result<IsNull, Box<dyn std::error::Error + Sync + Send>> {
        match self {
            Value::Null => Ok(IsNull::Yes),
            Value::Int(n) if *ty == Type::INT8 => n.to_sql(ty, out),
            Value::Int(n) if *ty == Type::INT4 => i32::try_from(*n)?.to_sql(ty, out),
            Value::Int(n) if *ty == Type::FLOAT8 => (*n as f64).to_sql(ty, out),
            Value::Int(n) if *ty == Type::BOOL => (*n != 0).to_sql(ty, out),
            Value::Int(n) if <String as ToSql>::accepts(ty) => n.to_string().to_sql(ty, out),
            Value::Real(n) if *ty == Type::FLOAT8 => n.to_sql(ty, out),
            Value::Bool(b) if *ty == Type::BOOL => b.to_sql(ty, out),
            Value::Bool(b) if *ty == Type::INT8 => i64::from(*b).to_sql(ty, out),
            Value::Text(text) if <String as ToSql>::accepts(ty) => text.to_sql(ty, out),
            Value::Blob(bytes) if *ty == Type::BYTEA => bytes.to_sql(ty, out),
            _ => Err("a value of another type".into()),
        }
    }

    fn accepts(_: &Type) -> bool {
        true
    }

    to_sql_checked!();
}

fn read_row(row: &postgres::Row) -> Result<Row> {
    let mut values = Vec::with_capacity(row.len());
    for (at, column) in row.columns().iter().enumerate() {
        fn get<'a, T: postgres::types::FromSql<'a>>(
            row: &'a postgres::Row,
            at: usize,
        ) -> Result<Option<T>> {
            row.try_get(at).map_err(|_| Error::Failed)
        }
        let ty = column.type_();
        let value = if *ty == Type::INT8 {
            get::<i64>(row, at)?.map(Value::Int)
        } else if *ty == Type::INT4 {
            get::<i32>(row, at)?.map(|n| Value::Int(n.into()))
        } else if *ty == Type::INT2 {
            get::<i16>(row, at)?.map(|n| Value::Int(n.into()))
        } else if *ty == Type::FLOAT8 {
            get::<f64>(row, at)?.map(Value::Real)
        } else if *ty == Type::BOOL {
            get::<bool>(row, at)?.map(Value::Bool)
        } else if *ty == Type::BYTEA {
            get::<Vec<u8>>(row, at)?.map(Value::Blob)
        } else {
            get::<String>(row, at)?.map(Value::Text)
        };
        values.push(value.unwrap_or(Value::Null));
    }
    Ok(Row(values))
}

fn file_error(error: rusqlite::Error) -> Error {
    match error.sqlite_error_code() {
        Some(ErrorCode::DatabaseBusy) => Error::Busy,
        _ => Error::Failed,
    }
}

/// Read-only, as after a failover, or a server that is going away.
fn failed_over(error: &postgres::Error) -> bool {
    error
        .code()
        .is_some_and(|code| code.code() == "25006" || code.code().starts_with("57P"))
}

fn server_error(error: &postgres::Error) -> Error {
    match error.code().map(|code| code.code()) {
        Some("55P03") => Error::Busy,
        _ => Error::Failed,
    }
}

impl Db {
    /// Opens the schema of the store and brings it up to date, as `tables.rs`
    /// does for the queue and the shared state.
    pub(crate) fn server(server: &Server<'_>) -> std::result::Result<Self, &'static str> {
        let schema = tables::schema("identity", server.name)?;
        // The address column compares without case through `citext`, which
        // has to be on the search path, wherever it was put.
        let setup = format!(
            "SET statement_timeout = '4s'; SET lock_timeout = '3s';
             SET idle_in_transaction_session_timeout = '5s';
             SET default_transaction_isolation = 'read committed';
             SET application_name = '{schema}';
             SELECT set_config('search_path', '{schema}, ' || quote_ident(coalesce(
                 (SELECT n.nspname FROM pg_extension e JOIN pg_namespace n
                  ON n.oid=e.extnamespace WHERE e.extname='citext'), 'public'))
                 || ', pg_temp', false);"
        );
        let mut target = Target::new(server.url, server.ca, &setup, server.private)
            .map_err(|_| "configuration")?;
        let mut client = target.connect(None).map_err(|_| "unavailable")?;
        let installed = |client: &mut postgres::Client| -> std::result::Result<(), Fault> {
            let mut tx = client.transaction()?;
            // Another store of this database may be making it too.
            tx.query_one(
                "SELECT pg_advisory_xact_lock(1263751501, hashtext('citext'))",
                &[],
            )?;
            tx.batch_execute("CREATE EXTENSION IF NOT EXISTS citext SCHEMA public")
                .map_err(|_| "store_extension")?;
            tx.batch_execute(&setup)?;
            tables::install(&mut tx, &schema, server.steps)?;
            // Without its operators two addresses would compare with case, and
            // a Turkish locale does not take `I` and `i` for one letter.
            let folds: bool = tx
                .query_one("SELECT 'I'::citext = 'i'::citext", &[])?
                .get(0);
            if !folds {
                return Err("store_extension".into());
            }
            tx.commit()?;
            Ok(())
        };
        installed(&mut client).map_err(|fault| match fault {
            Fault::Code(code) => code,
            Fault::Sql(_) => "storage",
        })?;
        Ok(Self {
            kept: None,
            later: RefCell::default(),
            writing: Cell::new(false),
            kind: Kind::Server {
                state: Box::new(RefCell::new(Postgres {
                    target,
                    client: Some(client),
                    cache: HashMap::new(),
                    translated: HashMap::new(),
                })),
                open: Cell::new(false),
                failed: Cell::new(false),
            },
        })
    }

    pub(crate) fn keep_sessions(&mut self, kept: Kept) {
        self.kept = Some(Box::new(kept));
    }

    /// Does `job` in Redis, after the write lock is free: a server that hangs
    /// must not stop the writes of everybody. In a transaction that is when it
    /// is kept, and never if it is not.
    pub(crate) fn later(
        &self,
        job: impl FnOnce(&Kept) -> std::result::Result<(), &'static str> + Send + 'static,
    ) -> std::result::Result<(), &'static str> {
        let Some(kept) = self.kept() else {
            return Ok(());
        };
        if self.writing.get() {
            self.later.borrow_mut().push(Box::new(job));
            return Ok(());
        }
        job(kept)
    }

    /// Marks the write lock as held, so that Redis gets little time.
    fn locked(&self, held: bool) {
        self.writing.set(held);
        if let Some(kept) = self.kept() {
            kept.held(held);
        }
    }

    pub(crate) fn kept(&self) -> Option<&Kept> {
        self.kept.as_deref()
    }

    /// The file, for what only SQLite has: its upgrades and its journal.
    pub(crate) fn file(&self) -> Option<&Connection> {
        match &self.kind {
            Kind::File(connection) => Some(connection),
            Kind::Server { .. } => None,
        }
    }

    /// A connection to the server hung: the process has to end.
    pub(crate) fn lost(&self) -> bool {
        match &self.kind {
            Kind::File(_) => false,
            Kind::Server { state, .. } => state.borrow().target.lost,
        }
    }

    pub(crate) fn busy_timeout(&self, wait: Duration) {
        if let Kind::File(connection) = &self.kind {
            let _ = connection.busy_timeout(wait);
        }
    }

    pub(crate) fn execute(&self, sql: &str, params: impl Params) -> Result<usize> {
        let values = params.values();
        match &self.kind {
            Kind::File(connection) => connection
                .prepare_cached(&for_sqlite(sql))
                .and_then(|mut statement| statement.execute(rusqlite::params_from_iter(&values)))
                .map_err(file_error),
            Kind::Server { .. } => self.on_server(sql, |client, statement| {
                let count = client.execute(statement, &borrowed(&values))?;
                Ok(usize::try_from(count).unwrap_or(usize::MAX))
            }),
        }
    }

    pub(crate) fn query(&self, sql: &str, params: impl Params) -> Result<Vec<Row>> {
        let values = params.values();
        match &self.kind {
            Kind::File(connection) => {
                let text = for_sqlite(sql);
                let mut statement = connection.prepare_cached(&text).map_err(file_error)?;
                let columns = statement.column_count();
                let mut rows = statement
                    .query(rusqlite::params_from_iter(&values))
                    .map_err(file_error)?;
                let mut all = Vec::new();
                while let Some(row) = rows.next().map_err(file_error)? {
                    let mut read = Vec::with_capacity(columns);
                    for at in 0..columns {
                        read.push(match row.get_ref(at).map_err(file_error)? {
                            ValueRef::Null => Value::Null,
                            ValueRef::Integer(n) => Value::Int(n),
                            ValueRef::Real(n) => Value::Real(n),
                            ValueRef::Text(text) => Value::Text(
                                std::str::from_utf8(text)
                                    .map_err(|_| Error::Failed)?
                                    .to_owned(),
                            ),
                            ValueRef::Blob(bytes) => Value::Blob(bytes.to_vec()),
                        });
                    }
                    all.push(Row(read));
                }
                Ok(all)
            }
            Kind::Server { .. } => {
                let rows = self.on_server(sql, |client, statement| {
                    client.query(statement, &borrowed(&values))
                })?;
                rows.iter().map(read_row).collect()
            }
        }
    }

    pub(crate) fn query_row<T>(
        &self,
        sql: &str,
        params: impl Params,
        read: impl FnOnce(&Row) -> Result<T>,
    ) -> Result<T> {
        let rows = self.query(sql, params)?;
        read(rows.first().ok_or(Error::NoRows)?)
    }

    /// Several statements, for a test that prepares a store.
    #[cfg(test)]
    pub(crate) fn batch(&self, sql: &str) -> Result<()> {
        match &self.kind {
            Kind::File(connection) => connection
                .execute_batch(&for_sqlite(sql))
                .map_err(file_error),
            Kind::Server { state, .. } => state
                .borrow_mut()
                .connected()?
                .batch_execute(&for_postgres(sql))
                .map_err(|error| server_error(&error)),
        }
    }

    /// Takes the write lock at once.
    pub(crate) fn write(&self) -> Result<Tx<'_>> {
        self.begin(true)
    }

    /// Reads that all see the same moment.
    pub(crate) fn read(&self) -> Result<Tx<'_>> {
        self.begin(false)
    }

    fn begin(&self, write: bool) -> Result<Tx<'_>> {
        match &self.kind {
            Kind::File(connection) => connection
                .execute_batch(if write { "BEGIN IMMEDIATE" } else { "BEGIN" })
                .map_err(file_error)?,
            Kind::Server {
                state,
                open,
                failed,
            } => {
                if open.get() {
                    return Err(Error::Failed);
                }
                state.borrow_mut().send(&begin_text(write), true)?;
                open.set(true);
                failed.set(false);
            }
        }
        if write {
            self.locked(true);
        }
        Ok(Tx {
            db: self,
            done: false,
        })
    }

    /// One statement on the server. Outside a transaction a write gets one of
    /// its own, which holds the lock.
    fn on_server<T>(
        &self,
        sql: &str,
        work: impl Fn(
            &mut postgres::Client,
            &postgres::Statement,
        ) -> std::result::Result<T, postgres::Error>,
    ) -> Result<T> {
        let Kind::Server {
            state,
            open,
            failed,
        } = &self.kind
        else {
            return Err(Error::Failed);
        };
        if open.get() {
            let result = state.borrow_mut().statement(sql, false, &work);
            if result.is_err() {
                failed.set(true);
            }
            return result;
        }
        if reads(sql) {
            return state.borrow_mut().statement(sql, true, &work);
        }
        let tx = self.write()?;
        let value = self.on_server(sql, work)?;
        tx.commit()?;
        Ok(value)
    }

    /// Ends the transaction, and then does what waited for it.
    fn end(&self, keep: bool) -> Result<()> {
        let ended = self.close(keep);
        self.locked(false);
        let jobs = self.later.take();
        ended?;
        if let Some(kept) = self.kept().filter(|_| keep) {
            for job in jobs {
                job(kept).map_err(|_| Error::Failed)?;
            }
        }
        Ok(())
    }

    fn close(&self, keep: bool) -> Result<()> {
        match &self.kind {
            Kind::File(connection) => {
                let ended = connection
                    .execute_batch(if keep { "COMMIT" } else { "ROLLBACK" })
                    .map_err(file_error);
                // A commit that failed leaves the transaction open.
                if ended.is_err() && keep {
                    let _ = connection.execute_batch("ROLLBACK");
                }
                ended
            }
            Kind::Server {
                state,
                open,
                failed,
            } => {
                open.set(false);
                let keep_it = keep && !failed.get();
                let ended = state
                    .borrow_mut()
                    .send(if keep_it { "COMMIT" } else { "ROLLBACK" }, false);
                if keep && !keep_it {
                    return Err(Error::Failed);
                }
                ended
            }
        }
    }
}

fn begin_text(write: bool) -> String {
    match write {
        true => format!("BEGIN; SELECT pg_advisory_xact_lock({LOCK}, hashtext(current_schema()))"),
        false => "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY".to_owned(),
    }
}

impl Postgres {
    fn connected(&mut self) -> Result<&mut postgres::Client> {
        if self
            .client
            .as_ref()
            .is_some_and(postgres::Client::is_closed)
        {
            self.client = None;
        }
        if self.client.is_none() {
            self.cache.clear();
            self.client = Some(self.target.connect(None).map_err(|_| Error::Failed)?);
        }
        self.client.as_mut().ok_or(Error::Failed)
    }

    /// `BEGIN`, `COMMIT` or `ROLLBACK`. Only a begin may connect again: the
    /// others belong to the connection that began.
    fn send(&mut self, text: &str, begin: bool) -> Result<()> {
        for again in [begin, false] {
            let client = match begin {
                true => self.connected()?,
                false => self.client.as_mut().ok_or(Error::Failed)?,
            };
            match client.batch_execute(text) {
                Ok(()) => return Ok(()),
                // The connection ended while nothing was going on.
                Err(_) if again && client.is_closed() => {}
                Err(error) => {
                    let code = server_error(&error);
                    // A begin that waited too long for the lock is open and
                    // failed. What cannot be ended goes with its connection.
                    if client.batch_execute("ROLLBACK").is_err() || failed_over(&error) {
                        self.client = None;
                    }
                    return Err(code);
                }
            }
        }
        Err(Error::Failed)
    }

    fn statement<T>(
        &mut self,
        sql: &str,
        alone: bool,
        work: &impl Fn(
            &mut postgres::Client,
            &postgres::Statement,
        ) -> std::result::Result<T, postgres::Error>,
    ) -> Result<T> {
        let text = self
            .translated
            .entry(sql.to_owned())
            .or_insert_with(|| for_postgres(sql))
            .clone();
        for again in [alone, false] {
            // Connecting again empties the cache, so it comes first.
            if alone {
                self.connected()?;
            }
            let kept = self.cache.get(&text).cloned();
            let client = self.client.as_mut().ok_or(Error::Failed)?;
            let result = match kept {
                Some(statement) => work(client, &statement).map(|value| (value, statement)),
                None => client
                    .prepare(&text)
                    .and_then(|statement| Ok((work(client, &statement)?, statement))),
            };
            match result {
                Ok((value, statement)) => {
                    self.cache.insert(text, statement);
                    return Ok(value);
                }
                Err(_) if again && client.is_closed() => {}
                Err(error) => {
                    // The next request can reach the server that took over.
                    if failed_over(&error) {
                        self.client = None;
                    }
                    return Err(server_error(&error));
                }
            }
        }
        Err(Error::Failed)
    }
}

fn borrowed(values: &[Value]) -> Vec<&(dyn ToSql + Sync)> {
    values
        .iter()
        .map(|value| value as &(dyn ToSql + Sync))
        .collect()
}

/// A transaction that ends when it is dropped, without keeping anything.
pub(crate) struct Tx<'a> {
    db: &'a Db,
    done: bool,
}

impl Tx<'_> {
    pub(crate) fn commit(mut self) -> Result<()> {
        self.done = true;
        self.db.end(true)
    }
}

impl Deref for Tx<'_> {
    type Target = Db;

    fn deref(&self) -> &Db {
        self.db
    }
}

impl Drop for Tx<'_> {
    fn drop(&mut self) {
        if !self.done {
            let _ = self.db.end(false);
        }
    }
}
