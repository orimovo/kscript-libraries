use super::migrations::Plan;
use super::open::Levels;
use super::{
    BIND, CACHE_SIZE, Driver, ERROR, INVALID, LIMIT, LONG, MAX_PARAMS, MAX_SQL, Request, Result,
    Rows, UNAVAILABLE, UNDONE, Value, makes_view,
};
use crate::flight::Flight;
use rusqlite::{
    CachedStatement, Connection, ErrorCode, OpenFlags, TransactionBehavior,
    config::DbConfig::{
        SQLITE_DBCONFIG_DEFENSIVE, SQLITE_DBCONFIG_DQS_DML, SQLITE_DBCONFIG_ENABLE_FKEY,
        SQLITE_DBCONFIG_LEGACY_ALTER_TABLE,
    },
    hooks::{AuthAction, AuthContext, Authorization},
    limits::Limit::*,
    types::ValueRef,
};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};
use std::time::{Duration, Instant};

const BUSY: Duration = Duration::from_secs(3);
/// Another worker ran a migration before the transaction began.
const MOVED: &str = "moved";
pub(super) const STATEMENT: Duration = Duration::from_secs(5);
/// How long a read that can be cancelled waits for a writer before it looks.
const LOOK: Duration = Duration::from_millis(20);

pub(super) struct Sqlite {
    db: Connection,
    internal: Arc<AtomicBool>,
    /// Set while the statements of an operator's migration are prepared and run.
    migrating: Arc<AtomicBool>,
    /// This process serves `kscript db`: see `marked`.
    pub(super) operator: bool,
}

/// The host sets this in the provider that serves `kscript db`, and in no
/// other. A program cannot: it sends frames, and the host clears the
/// environment of a provider that it starts.
pub(super) fn marked() -> bool {
    std::env::var_os("KSCRIPT_OPERATOR_MIGRATION").is_some_and(|v| v == "1")
}

/// Marks a file as a database of KScript: KSQL.
pub(super) const ID: i32 = 0x4b53514c;

/// The settings, the limits and the authorizer of every connection that runs a
/// statement of a program or of a migration. Gives the two switches that the
/// authorizer reads: our own statement, and a migration. `any_function` is for
/// a comparison, which makes the tables of another program again in memory.
pub(super) fn guard(
    db: &Connection,
    any_function: bool,
) -> Result<(Arc<AtomicBool>, Arc<AtomicBool>)> {
    // No statement writes the tables that a full-text table keeps for itself.
    db.set_db_config(SQLITE_DBCONFIG_DEFENSIVE, true)
        .map_err(error)?;
    // Else "note" is the text note when there is no column note, and a
    // condition on it finds every row.
    db.set_db_config(SQLITE_DBCONFIG_DQS_DML, false)
        .map_err(error)?;
    for (limit, max) in [
        (SQLITE_LIMIT_ATTACHED, 0),
        (SQLITE_LIMIT_LENGTH, 1 << 20),
        (SQLITE_LIMIT_SQL_LENGTH, MAX_SQL as i32),
        (SQLITE_LIMIT_COLUMN, 128),
        (SQLITE_LIMIT_VARIABLE_NUMBER, MAX_PARAMS as i32),
        (SQLITE_LIMIT_EXPR_DEPTH, 128),
    ] {
        db.set_limit(limit, max).map_err(error)?;
    }
    let internal = Arc::new(AtomicBool::new(false));
    let guard = internal.clone();
    let migrating = Arc::new(AtomicBool::new(false));
    let migration = migrating.clone();
    db.authorizer(Some(move |ctx: AuthContext<'_>| {
        if any_function && matches!(ctx.action, AuthAction::Function { .. }) {
            return Authorization::Allow;
        }
        authorize(
            ctx,
            guard.load(Ordering::Relaxed),
            migration.load(Ordering::Relaxed),
        )
    }));
    Ok((internal, migrating))
}

pub(super) fn error(e: rusqlite::Error) -> &'static str {
    match &e {
        rusqlite::Error::SqliteFailure(_, Some(text)) => super::said::keep(text),
        // Its own display adds the whole statement.
        rusqlite::Error::SqlInputError { msg, .. } => super::said::keep(msg),
        _ => super::said::keep(&e.to_string()),
    }
    match e.sqlite_error_code() {
        Some(ErrorCode::ConstraintViolation) => "sql_constraint",
        Some(ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked) => "sql_busy",
        Some(ErrorCode::TooBig | ErrorCode::OperationInterrupted) => LIMIT,
        Some(ErrorCode::AuthorizationForStatementDenied) => INVALID,
        _ => match &e {
            rusqlite::Error::SqliteFailure(_, Some(text)) => wrong(text),
            rusqlite::Error::SqlInputError { msg, .. } => wrong(msg),
            _ => ERROR,
        },
    }
}

/// SQLite has one code for a statement that is wrong. Only the fixed words of
/// its text are read, at the start or the end, and none of the text leaves.
fn wrong(text: &str) -> &'static str {
    if text.starts_with("no such table: ") {
        "sql_no_table"
    } else if text.starts_with("no such column: ")
        || (text.starts_with("table ") && text.contains(" has no column named "))
    {
        "sql_no_column"
    } else if text.ends_with(": syntax error")
        || text.starts_with("unrecognized token: ")
        || text == "incomplete input"
    {
        "sql_syntax"
    } else {
        ERROR
    }
}

// No extension loading, attachment, file functions, temporary objects or
// application-controlled transaction boundaries. Views, triggers and fts5
// tables are made and dropped only by the statements of a migration that the
// operator runs: see `marked`.
fn authorize(ctx: AuthContext<'_>, internal: bool, migrating: bool) -> Authorization {
    use AuthAction::*;
    // What is made there goes with the connection. SQLite's own ALTER TABLE
    // reads it, and nothing makes anything in it.
    let temporary = ctx.database_name == Some("temp")
        && matches!(
            ctx.action,
            CreateView { .. }
                | CreateTrigger { .. }
                | CreateVtable { .. }
                | CreateTable { .. }
                | CreateIndex { .. }
                // A trigger that is named there says so only as its row is written.
                | Insert { .. }
        );
    let allowed = match ctx.action {
        _ if temporary => false,
        CreateView { .. } | DropView { .. } | CreateTrigger { .. } | DropTrigger { .. } => {
            migrating
        }
        CreateVtable { module_name, .. } | DropVtable { module_name, .. } => {
            migrating && module_name.eq_ignore_ascii_case("fts5")
        }
        Select
        | Read { .. }
        | Insert { .. }
        | Update { .. }
        | Delete { .. }
        | CreateIndex { .. }
        | CreateTable { .. }
        | DropIndex { .. }
        | DropTable { .. }
        | AlterTable { .. }
        | Reindex { .. } => true,
        Transaction { .. } | Savepoint { .. } => internal,
        // These only tell how a table is made.
        Pragma { pragma_name, .. } => {
            internal
                || matches!(
                    pragma_name,
                    "table_xinfo"
                        | "index_list"
                        | "index_xinfo"
                        | "foreign_key_list"
                        | "foreign_key_check"
                        | "table_list"
                        // FTS5 asks whether another connection wrote.
                        | "data_version"
                )
        }
        Function { function_name } => matches!(
            function_name.to_ascii_lowercase().as_str(),
            "abs" | "avg" | "coalesce" | "count" | "date" | "datetime" | "glob" | "ifnull"
            | "length" | "like" | "lower" | "max" | "min" | "nullif" | "replace" | "round"
            | "strftime" | "substr" | "sum" | "trim" | "upper"
            // What FTS5 adds to a query.
            | "match" | "bm25" | "highlight" | "snippet"
            // SQLite's ALTER TABLE implementation. ADD COLUMN formats the new
            // definition with printf, a pure function.
            | "printf" | "sqlite_rename_column" | "sqlite_rename_table" | "sqlite_rename_test"
            | "sqlite_rename_quotefix" | "sqlite_drop_column"
        ),
        _ => false,
    };
    if allowed {
        Authorization::Allow
    } else {
        Authorization::Deny
    }
}

impl Sqlite {
    pub(super) fn open(path: &str) -> Result<Self> {
        let mut options = std::fs::OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        if let Err(e) = options.open(path)
            && e.kind() != std::io::ErrorKind::AlreadyExists
        {
            return Err(UNAVAILABLE);
        }
        let meta = std::fs::symlink_metadata(path).map_err(|_| UNAVAILABLE)?;
        if !meta.is_file() {
            return Err(UNAVAILABLE);
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            if meta.nlink() != 1 {
                return Err(UNAVAILABLE);
            }
            if meta.mode() & 0o077 != 0 {
                return Err(super::adopt::MODE);
            }
        }
        let mut db = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )
        .map_err(|_| UNAVAILABLE)?;
        crate::test_clock::apply(&db);
        db.busy_timeout(BUSY).map_err(error)?;
        db.execute_batch("PRAGMA foreign_keys=ON; PRAGMA trusted_schema=OFF;")
            .map_err(error)?;
        let tx = db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(error)?;
        match tx
            .query_row("PRAGMA application_id", [], |row| row.get::<_, i32>(0))
            .map_err(error)?
        {
            0 => {
                let empty: bool = tx
                    .query_row("SELECT NOT EXISTS(SELECT 1 FROM sqlite_schema)", [], |r| {
                        r.get(0)
                    })
                    .map_err(error)?;
                if !empty {
                    return Err(super::adopt::FOREIGN);
                }
                tx.pragma_update(None, "application_id", ID)
                    .map_err(error)?;
            }
            ID => (),
            _ => return Err("invalid_database"),
        }
        tx.commit().map_err(error)?;
        let (internal, migrating) = guard(&db, false)?;
        db.set_prepared_statement_cache_capacity(CACHE_SIZE);
        Ok(Self {
            db,
            internal,
            migrating,
            operator: marked(),
        })
    }

    pub(super) fn run(&mut self, request: Request<'_>) -> Result<Vec<String>> {
        let start = Instant::now();
        let limit = match &request {
            Request::Migrations(plan) if plan.patient() => LONG,
            _ => STATEMENT,
        };
        self.db
            .progress_handler(10000, Some(move || start.elapsed() > limit));
        self.internal.store(false, Ordering::Relaxed);
        if !request.atomic() {
            return request.apply(&mut &self.db);
        }
        if let Request::Migrations(plan) = &request {
            self.migrating.store(self.operator, Ordering::Relaxed);
            let result = self.migrate(plan);
            self.migrating.store(false, Ordering::Relaxed);
            // A statement kept from the migration would skip the check.
            self.db.flush_prepared_statement_cache();
            return result;
        }
        self.atomic(|db| request.apply(db))
    }

    fn migrate(&mut self, plan: &Plan<'_>) -> Result<Vec<String>> {
        // Migrations of before may have a text in double quotes.
        self.db
            .set_db_config(SQLITE_DBCONFIG_DQS_DML, true)
            .map_err(error)?;
        let result = loop {
            let now = version(&self.db);
            let unchecked = plan.rebuilds(now);
            // It has no effect inside a transaction.
            if unchecked {
                self.control("PRAGMA foreign_keys=OFF")?;
            }
            let result = self.atomic(|db| {
                if now != version(db) {
                    return Err(MOVED);
                }
                let reply = plan.answer(db)?;
                // One look at every foreign key at the end.
                if unchecked && !UNDONE.contains(&reply[0].as_str()) && super::adopt::broken(db)? {
                    return Err("sql_reference");
                }
                Ok(reply)
            });
            if unchecked {
                self.control("PRAGMA foreign_keys=ON")?;
            }
            if result != Err(MOVED) {
                break result;
            }
        };
        self.db.flush_prepared_statement_cache();
        self.db
            .set_db_config(SQLITE_DBCONFIG_DQS_DML, false)
            .map_err(error)?;
        result
    }

    /// Saves what `work` writes, unless it fails or its reply says otherwise.
    fn atomic(
        &mut self,
        work: impl FnOnce(&mut &Connection) -> Result<Vec<String>>,
    ) -> Result<Vec<String>> {
        self.internal.store(true, Ordering::Relaxed);
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(error)?;
        self.internal.store(false, Ordering::Relaxed);
        let result = work(&mut &*tx);
        self.internal.store(true, Ordering::Relaxed);
        // A failed statement or commit rolls back on drop.
        let reply = result?;
        if UNDONE.contains(&reply[0].as_str()) {
            return Ok(reply);
        }
        tx.commit().map_err(error)?;
        Ok(reply)
    }
}

impl Sqlite {
    /// A query that ends when its flight does. The progress handler belongs
    /// to this flight and the next request replaces it, so a late cancel
    /// cannot interrupt anything else.
    pub(super) fn read(
        &mut self,
        request: Request<'_>,
        flight: &Arc<Flight>,
    ) -> Result<Vec<String>> {
        let Request::Query(query) = request else {
            return Err(INVALID);
        };
        let watched = Arc::clone(flight);
        self.db
            .progress_handler(10000, Some(move || watched.check().is_err()));
        self.internal.store(false, Ordering::Relaxed);
        // SQLite does not look at the handler while it waits for a writer.
        self.db.busy_timeout(LOOK).map_err(error)?;
        let start = Instant::now();
        let result = loop {
            if let Err(code) = flight.check() {
                break Err(code);
            }
            // Busy means that no row was read yet.
            match (&mut &self.db).query(query.text, &query.args) {
                Err("sql_busy") if start.elapsed() < BUSY => (),
                other => break other.map(|rows| rows.fields),
            }
        };
        self.db.busy_timeout(BUSY).map_err(error)?;
        result
    }
}

impl Sqlite {
    fn control(&mut self, text: &str) -> Result<()> {
        self.internal.store(true, Ordering::Relaxed);
        let result = self.db.execute_batch(text).map_err(error);
        self.internal.store(false, Ordering::Relaxed);
        result
    }

    /// A request in the open transaction. One that fails leaves nothing of
    /// itself and everything before it.
    pub(super) fn inside(
        &mut self,
        request: Request<'_>,
        flight: Option<&Arc<Flight>>,
        until: Instant,
    ) -> Result<Vec<String>> {
        let until = until.min(Instant::now() + STATEMENT);
        let watched = flight.cloned();
        self.db.progress_handler(
            10000,
            Some(move || {
                Instant::now() >= until || watched.as_ref().is_some_and(|f| f.check().is_err())
            }),
        );
        if matches!(request, Request::Query(_)) {
            return request.apply(&mut &self.db);
        }
        self.control("SAVEPOINT _kscript")?;
        let result = request.apply(&mut &self.db);
        if self.alive() {
            self.db.progress_handler(0, None::<fn() -> bool>);
            self.control(if result.is_ok() {
                "RELEASE _kscript"
            } else {
                "ROLLBACK TO _kscript; RELEASE _kscript"
            })?;
        }
        result
    }
}

impl Levels for Sqlite {
    fn begin(&mut self, _: Duration) -> Result<()> {
        // The write lock from the start: nothing it reads changes under it.
        self.control("BEGIN IMMEDIATE")
    }

    fn commit(&mut self) -> Result<()> {
        let result = self.control("COMMIT");
        if result.is_err() {
            self.abandon();
        }
        result
    }

    fn abandon(&mut self) {
        self.db.progress_handler(0, None::<fn() -> bool>);
        if self.alive() {
            let _ = self.control("ROLLBACK");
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
        !self.db.is_autocommit()
    }
}

/// How many migrations ran. 0 when none did, or when nobody can tell.
fn version(db: &Connection) -> usize {
    let text = "SELECT max(version) FROM _kscript_migrations";
    let found = db.query_row(text, [], |row| row.get::<_, Option<i64>>(0));
    let found = found.ok().flatten().unwrap_or(0);
    usize::try_from(found).unwrap_or(0)
}

/// The names of the columns of a table.
fn columns(mut db: &Connection, table: &str) -> Result<Vec<String>> {
    let rows = db.query(&format!("PRAGMA table_xinfo(\"{table}\")"), &[])?;
    let width = rows.fields[0].parse::<usize>().unwrap();
    let names = rows.cells().chunks(width).map(|row| row[1][1..].to_owned());
    Ok(names.collect())
}

fn prepare<'a>(db: &'a Connection, text: &str, args: &[Value<'_>]) -> Result<CachedStatement<'a>> {
    let mut stmt = db.prepare_cached(text).map_err(error)?;
    if stmt.parameter_count() != args.len() {
        return Err(BIND);
    }
    // SQLite numbers names in encounter order. Use the $N name itself so
    // SELECT $2, $1 always agrees with PostgreSQL, including repeated names.
    for (i, arg) in args.iter().enumerate() {
        let name = format!("${}", i + 1);
        let slot = stmt.parameter_index(&name).map_err(error)?.ok_or(BIND)?;
        match arg {
            Value::Null => stmt.raw_bind_parameter(slot, rusqlite::types::Null),
            Value::Bool(v) => stmt.raw_bind_parameter(slot, v),
            Value::Int(v) => stmt.raw_bind_parameter(slot, v),
            Value::Text(v) => stmt.raw_bind_parameter(slot, v),
            Value::Float(v) => stmt.raw_bind_parameter(slot, v),
        }
        .map_err(error)?;
    }
    Ok(stmt)
}

/// Rejects a statement without columns before it runs.
fn collect(mut stmt: CachedStatement<'_>) -> Result<Rows> {
    let mut out = Rows::new(stmt.column_names().into_iter())?;
    let columns = stmt.column_count();
    let mut stream = stmt.raw_query();
    while let Some(row) = stream.next().map_err(error)? {
        for i in 0..columns {
            out.push(match row.get_ref(i).map_err(error)? {
                ValueRef::Null => "n".into(),
                ValueRef::Integer(n) => format!("i{n}"),
                ValueRef::Real(n) if n.is_finite() => format!("f{n:?}"),
                ValueRef::Text(s) => format!("t{}", std::str::from_utf8(s).map_err(|_| ERROR)?),
                _ => return Err("sql_type"),
            })?;
        }
    }
    Ok(out)
}

impl Driver for &Connection {
    fn execute(&mut self, text: &str, args: &[Value<'_>]) -> Result<u64> {
        let mut stmt = prepare(self, text, args)?;
        if stmt.column_count() != 0 {
            return Err(INVALID);
        }
        stmt.raw_execute().map(|n| n as u64).map_err(error)
    }

    fn query(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        let stmt = prepare(self, text, args)?;
        if !stmt.readonly() {
            return Err(INVALID);
        }
        collect(stmt)
    }

    fn returning(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows> {
        collect(prepare(self, text, args)?)
    }

    fn schema(&mut self) -> Result<Rows> {
        self.query(
            "SELECT type, name, sql FROM sqlite_schema
            WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY type, name",
            &[],
        )
    }

    // Not the tables that a search table keeps for itself: they go with it.
    fn tables(&mut self) -> Result<Rows> {
        self.query(
            "SELECT name FROM pragma_table_list
            WHERE schema = 'main' AND type IN ('table', 'virtual')
            AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name",
            &[],
        )
    }

    fn recorded(&mut self) -> Result<bool> {
        let found = self.query(
            "SELECT name FROM sqlite_schema WHERE name = '_kscript_migrations'",
            &[],
        )?;
        Ok(!found.cells().is_empty())
    }

    fn rebuild(
        &mut self,
        table: &str,
        dropped: &str,
        statements: &[&str],
        rename: &str,
    ) -> Result<()> {
        // `Sqlite::run` turned the keys off before the transaction began.
        if self.db_config(SQLITE_DBCONFIG_ENABLE_FKEY).map_err(error)? {
            return Err("sql_busy");
        }
        let triggers = self.query(
            "SELECT name FROM sqlite_schema WHERE type = 'trigger' AND tbl_name = $1 COLLATE NOCASE",
            &[Value::Text(table)],
        )?;
        if !triggers.cells().is_empty() {
            return Err(INVALID);
        }
        let before = columns(self, table)?;
        // Those that a statement() made too. They go with the table.
        let indexes = self.query(
            "SELECT sql FROM sqlite_schema
            WHERE type = 'index' AND tbl_name = $1 COLLATE NOCASE AND sql IS NOT NULL
            ORDER BY name",
            &[Value::Text(table)],
        )?;
        for text in statements {
            self.execute(text, &[])?;
        }
        // Else a view that reads this table stops it.
        self.set_db_config(SQLITE_DBCONFIG_LEGACY_ALTER_TABLE, true)
            .map_err(error)?;
        let renamed = self.execute(rename, &[]);
        self.set_db_config(SQLITE_DBCONFIG_LEGACY_ALTER_TABLE, false)
            .map_err(error)?;
        renamed?;
        let after = columns(self, table)?;
        let told: Vec<_> = dropped.split(',').collect();
        if before
            .iter()
            .any(|name| !after.contains(name) && !told.contains(&name.as_str()))
        {
            return Err("sql_column");
        }
        for text in indexes.cells() {
            self.execute(&text[1..], &[])?;
        }
        Ok(())
    }

    fn drop_table(&mut self, quoted: &str) -> Result<()> {
        self.execute(&format!("DROP TABLE {quoted}"), &[])
            .map(|_| ())
    }

    fn drop_views(&mut self, statements: &[&str]) -> Result<()> {
        let views = self.query("SELECT name FROM sqlite_schema WHERE type = 'view'", &[])?;
        for cell in views.cells() {
            let name = &cell[1..];
            if statements.iter().any(|text| makes_view(text, name)) {
                let quoted = name.replace('"', "\"\"");
                self.execute(&format!("DROP VIEW \"{quoted}\""), &[])?;
            }
        }
        Ok(())
    }

    fn describe(&mut self) -> Result<Vec<String>> {
        super::adopt::describe(self)
    }

    fn differs(&mut self, statements: &[&str]) -> Result<Vec<String>> {
        super::adopt::differs(self, statements)
    }
}
