//! Tables of the provider in a PostgreSQL schema of their own, made and
//! changed when a program opens them. The queue and the shared state use them.
//! Every statement reads the clock of the server.
use crate::{jobs::slug, storage::pg::Target};
use postgres::{Client, Row, Statement, Transaction, types::ToSql};
use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

/// Raised only by a change that an older program could not work beside.
const FORMAT: i32 = 1;

pub(crate) type Args<'a> = &'a [&'a (dyn ToSql + Sync)];

/// Why an operation did not happen: a reply code, or the server's error.
pub(crate) enum Fault {
    Code(&'static str),
    Sql(postgres::Error),
}

impl From<&'static str> for Fault {
    fn from(code: &'static str) -> Self {
        Self::Code(code)
    }
}

impl From<postgres::Error> for Fault {
    fn from(error: postgres::Error) -> Self {
        Self::Sql(error)
    }
}

/// `kscript_<store>`, with a name `kscript_<store>_<name>`. A slug has no
/// underscore, so two names never meet in one schema.
pub(crate) fn schema(store: &str, name: Option<&str>) -> Result<String, &'static str> {
    match name {
        Some(name) if !slug(name, 32) => Err("configuration"),
        Some(name) => Ok(format!("kscript_{store}_{}", name.replace('-', "_"))),
        None => Ok(format!("kscript_{store}")),
    }
}

pub(crate) struct Tables {
    target: Target,
    client: Option<Client>,
    /// Prepared on `client`.
    cache: HashMap<&'static str, Statement>,
    /// When the server last answered.
    heard: Option<Instant>,
}

enum Link<'a> {
    Transaction(Transaction<'a>),
    /// Each statement is kept at once.
    Direct(&'a mut Client),
}

/// One transaction and the statements its connection knows.
pub(crate) struct Step<'a> {
    link: Link<'a>,
    cache: &'a mut HashMap<&'static str, Statement>,
}

impl Step<'_> {
    fn prepare(&mut self, sql: &'static str) -> Result<Statement, Fault> {
        if let Some(statement) = self.cache.get(sql) {
            return Ok(statement.clone());
        }
        let statement = match &mut self.link {
            Link::Transaction(tx) => tx.prepare(sql)?,
            Link::Direct(client) => client.prepare(sql)?,
        };
        self.cache.insert(sql, statement.clone());
        Ok(statement)
    }

    pub(crate) fn rows(&mut self, sql: &'static str, args: Args<'_>) -> Result<Vec<Row>, Fault> {
        let statement = self.prepare(sql)?;
        Ok(match &mut self.link {
            Link::Transaction(tx) => tx.query(&statement, args)?,
            Link::Direct(client) => client.query(&statement, args)?,
        })
    }

    pub(crate) fn row(&mut self, sql: &'static str, args: Args<'_>) -> Result<Option<Row>, Fault> {
        Ok(self.rows(sql, args)?.into_iter().next())
    }

    pub(crate) fn change(&mut self, sql: &'static str, args: Args<'_>) -> Result<i64, Fault> {
        let statement = self.prepare(sql)?;
        Ok(match &mut self.link {
            Link::Transaction(tx) => tx.execute(&statement, args)?,
            Link::Direct(client) => client.execute(&statement, args)?,
        } as i64)
    }
}

/// What became of a request, and whether its connection can be used again.
enum After {
    Again,
    Broken,
    Done(&'static str),
}

fn after(fault: &Fault) -> After {
    let error = match fault {
        Fault::Code(code) => return After::Done(code),
        Fault::Sql(error) => error,
    };
    match error.code().map(|code| code.code()) {
        // Nothing was committed: a deadlock or two transactions in each
        // other's way.
        Some("40001" | "40P01") => After::Again,
        // It took too long, or waited too long for another one.
        Some("57014" | "55P03") => After::Done("unavailable"),
        // The server ends the connection.
        Some(code) if code.starts_with("57P") || code.starts_with("08") => After::Broken,
        // Read-only, as after a failover. The next connection can reach the
        // server that took over.
        Some("25006") => After::Broken,
        Some(_) => After::Done("storage"),
        None => After::Broken,
    }
}

impl Tables {
    /// Opens `schema` and brings it up to date with `steps`, which only add.
    /// A program that finds more steps than it knows works on.
    pub(crate) fn open(
        url: &str,
        (ca, private): (Option<&str>, bool),
        schema: &str,
        steps: &'static [&'static str],
    ) -> Result<Self, &'static str> {
        // A host that stops in a transaction cannot keep its locks.
        let setup = format!(
            "SET statement_timeout = '4s'; SET lock_timeout = '2s';
             SET idle_in_transaction_session_timeout = '5s';
             SET default_transaction_isolation = 'read committed';
             SET search_path = {schema}, pg_temp; SET application_name = '{schema}';"
        );
        let mut tables = Self {
            target: Target::new(url, ca, &setup, private).map_err(|_| "configuration")?,
            client: None,
            cache: HashMap::new(),
            heard: None,
        };
        tables.run(|step| match &mut step.link {
            Link::Transaction(tx) => install(tx, schema, steps),
            Link::Direct(_) => Err("storage".into()),
        })?;
        Ok(tables)
    }

    /// See `Target::lost`: the process has to end.
    pub(crate) fn lost(&self) -> bool {
        self.target.lost
    }

    /// One transaction. It is repeated only when the server says that nothing
    /// of it was kept.
    pub(crate) fn run<T>(
        &mut self,
        work: impl Fn(&mut Step<'_>) -> Result<T, Fault>,
    ) -> Result<T, &'static str> {
        self.attempt(false, work)
    }

    /// The same for a single statement, which needs no transaction around it.
    /// That takes one round trip and not three, but a transaction finds out
    /// that an idle connection is gone before anything depends on it. So do
    /// without only right after another answer.
    pub(crate) fn single<T>(
        &mut self,
        work: impl Fn(&mut Step<'_>) -> Result<T, Fault>,
    ) -> Result<T, &'static str> {
        self.attempt(true, work)
    }

    /// `run`, or `single` for work that turns out to be one statement.
    pub(crate) fn attempt<T>(
        &mut self,
        single: bool,
        work: impl Fn(&mut Step<'_>) -> Result<T, Fault>,
    ) -> Result<T, &'static str> {
        let recent = |heard: Instant| heard.elapsed() < Duration::from_secs(1);
        let direct = single && self.heard.is_some_and(recent);
        for tries in 1.. {
            let used = self.client.is_some();
            let mut client = match self.client.take() {
                Some(client) => client,
                None => {
                    self.cache.clear();
                    self.target.connect(None).map_err(|_| "unavailable")?
                }
            };
            let direct = direct && used;
            let fault = match once(&mut client, &mut self.cache, direct, &work) {
                Ok(Ok(value)) => {
                    self.client = Some(client);
                    self.heard = Some(Instant::now());
                    return Ok(value);
                }
                Ok(Err(fault)) => fault,
                // The connection ended while nothing was going on.
                Err(_) if used => continue,
                Err(_) => return Err("unavailable"),
            };
            let code = match after(&fault) {
                After::Broken => return Err("unavailable"),
                After::Again if tries < 4 => None,
                After::Again => Some("unavailable"),
                After::Done(code) => Some(code),
            };
            self.client = Some(client);
            if let Some(code) = code {
                return Err(code);
            }
        }
        Err("unavailable")
    }
}

/// The outer error says that the transaction did not begin. An inner one has
/// rolled it back.
fn once<T>(
    client: &mut Client,
    cache: &mut HashMap<&'static str, Statement>,
    direct: bool,
    work: &impl Fn(&mut Step<'_>) -> Result<T, Fault>,
) -> Result<Result<T, Fault>, postgres::Error> {
    let link = if direct {
        Link::Direct(client)
    } else {
        Link::Transaction(client.transaction()?)
    };
    let mut step = Step { link, cache };
    let value = match work(&mut step) {
        Ok(value) => value,
        Err(fault) => return Ok(Err(fault)),
    };
    Ok(match step.link {
        Link::Transaction(tx) => tx.commit().map(|()| value).map_err(Fault::Sql),
        Link::Direct(_) => Ok(value),
    })
}

/// Under one lock for the schema, so that a second program that starts at the
/// same moment waits and finds everything done.
pub(crate) fn install(
    tx: &mut Transaction<'_>,
    schema: &str,
    steps: &'static [&'static str],
) -> Result<(), Fault> {
    let denied = |error: postgres::Error| match error.code().map(|code| code.code()) {
        Some("42501") => Fault::Code("store_schema"),
        _ => Fault::Sql(error),
    };
    tx.query_one(
        "SELECT pg_advisory_xact_lock(1263751501, hashtext($1))",
        &[&schema],
    )?;
    let encoding: String = tx.query_one("SHOW server_encoding", &[])?.get(0);
    if encoding != "UTF8" {
        return Err("storage".into());
    }
    let found = tx.query_one(
        "SELECT (SELECT count(*) FROM pg_namespace WHERE nspname=$1),
                (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname=$1),
                (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                 WHERE n.nspname=$1 AND c.relname='meta')",
        &[&schema],
    )?;
    let (present, objects, meta): (i64, i64, i64) = (found.get(0), found.get(1), found.get(2));
    if present == 0 {
        tx.batch_execute(&format!("CREATE SCHEMA {schema}"))
            .map_err(denied)?;
    }
    // Without the right to use it the server passes over the schema, and new
    // tables would be temporary ones.
    let used: Option<String> = tx.query_one("SELECT current_schema()::text", &[])?.get(0);
    if used.as_deref() != Some(schema) {
        return Err("store_schema".into());
    }
    let mut done = 0;
    if meta == 0 {
        // Never build over the tables of somebody else.
        if objects != 0 {
            return Err("storage".into());
        }
        tx.batch_execute(&format!(
            "CREATE TABLE meta (format integer NOT NULL, step integer NOT NULL);
             INSERT INTO meta VALUES ({FORMAT}, 0);"
        ))
        .map_err(denied)?;
    } else {
        let row = tx
            .query_one("SELECT format, step FROM meta", &[])
            .map_err(denied)?;
        if row.get::<_, i32>(0) != FORMAT {
            return Err("store_format".into());
        }
        done = row.get::<_, i32>(1).max(0) as usize;
    }
    for sql in steps.iter().skip(done) {
        tx.batch_execute(sql).map_err(denied)?;
    }
    if done < steps.len() {
        tx.execute("UPDATE meta SET step=$1", &[&(steps.len() as i32)])
            .map_err(denied)?;
    }
    Ok(())
}
