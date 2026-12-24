//! Each worker owns a connection and its prepared statements. No database URL,
//! SQL error text, transaction handle or prepared statement crosses the wire.
mod migrations;
pub(crate) mod pg;
mod sqlite;

use crate::flight::Flight;
use std::path::Path;
use std::slice::Iter;
use std::sync::Arc;

const INVALID: &str = "invalid_sql";
const BIND: &str = "sql_bind";
const LIMIT: &str = "sql_limit";
const ERROR: &str = "sql_error";
const UNAVAILABLE: &str = "database_unavailable";
const MAX_PARAMS: usize = 256;
const MAX_SQL: usize = 65536;
const CACHE_SIZE: usize = 64;
type Result<T> = std::result::Result<T, &'static str>;

pub struct Storage(Backend);

enum Backend {
    Sqlite(sqlite::Sqlite),
    Postgres(Box<pg::Postgres>),
}

impl Storage {
    #[cfg(test)]
    fn open(url: &str) -> Result<Self> {
        Self::open_with(url, None)
    }

    /// `ca` names the only authority to trust for a PostgreSQL TLS connection.
    pub fn open_with(url: &str, ca: Option<&str>) -> Result<Self> {
        if url.starts_with("postgres://") || url.starts_with("postgresql://") {
            Ok(Self(Backend::Postgres(Box::new(pg::Postgres::open(
                url, ca,
            )?))))
        } else if ca.is_none() && Path::new(url).is_absolute() {
            Ok(Self(Backend::Sqlite(sqlite::Sqlite::open(url)?)))
        } else {
            Err("invalid_database")
        }
    }

    #[cfg(test)]
    fn call(&mut self, fields: &[String]) -> Result<Vec<String>> {
        self.run(fields, None)
    }

    /// The process has to end: see `pg::Target::lost`.
    pub fn lost(&self) -> bool {
        matches!(&self.0, Backend::Postgres(db) if db.target.lost)
    }

    pub fn run(&mut self, fields: &[String], flight: Option<&Arc<Flight>>) -> Result<Vec<String>> {
        let request = Request::parse(fields)?;
        match &mut self.0 {
            Backend::Sqlite(db) => match flight {
                Some(flight) => db.read(request, flight),
                None => db.run(request),
            },
            Backend::Postgres(db) => db.run(request, flight.map(Arc::as_ref)),
        }
    }
}

enum Value<'a> {
    Null,
    Text(&'a str),
    Int(i64),
    Float(f64),
    Bool(bool),
}

fn value(field: &str) -> Result<Value<'_>> {
    match field {
        "n" => Ok(Value::Null),
        "b0" => Ok(Value::Bool(false)),
        "b1" => Ok(Value::Bool(true)),
        _ if field.starts_with('t') => Ok(Value::Text(&field[1..])),
        _ if field.starts_with('i') => field[1..].parse().map(Value::Int).map_err(|_| BIND),
        _ if field.starts_with('f') => field[1..]
            .parse::<f64>()
            .ok()
            .filter(|n| n.is_finite())
            .map(Value::Float)
            .ok_or(BIND),
        _ => Err(BIND),
    }
}

// Reserve space for the transport's reply header and reject an oversized result
// as a whole. In particular a missing final row must never look like success.
struct Rows {
    fields: Vec<String>,
    bytes: usize,
}

impl Rows {
    fn new<'a>(names: impl ExactSizeIterator<Item = &'a str>) -> Result<Self> {
        if names.len() == 0 || names.len() > 128 {
            return Err(INVALID);
        }
        let mut rows = Self {
            fields: vec![names.len().to_string()],
            bytes: 64,
        };
        for name in names {
            if name.is_empty() || rows.fields[1..].iter().any(|s| s == name) {
                return Err("sql_columns");
            }
            rows.push(name.to_string())?;
        }
        Ok(rows)
    }

    fn push(&mut self, field: String) -> Result<()> {
        self.bytes += 4 + field.len();
        if self.fields.len() >= 8190 || self.bytes > 1 << 20 {
            return Err(LIMIT);
        }
        self.fields.push(field);
        Ok(())
    }

    /// A script holds these rows as `{name: value, ...}` objects, repeating
    /// every name, and its values are capped by their printed size. A write
    /// must fail here, inside the transaction, and not in the script after it.
    fn fits_script(&self) -> Result<()> {
        // The cap less room for the enclosing result object.
        const PRINTED: usize = (1 << 20) - 64;
        let width = self.fields[0].parse::<usize>().unwrap();
        // Braces, separators and every `name: `.
        let names: usize = self.fields[1..=width].iter().map(|n| n.len() + 4).sum();
        let mut total = 0;
        for row in self.cells().chunks(width) {
            total += names + 2;
            for cell in row {
                total += match cell.as_bytes()[0] {
                    b'n' => 4,
                    b'b' => 5,
                    // Scripts print floats without an exponent: 1e300 is long.
                    b'f' => cell[1..].parse::<f64>().map_or(0, |n| n.to_string().len() + 2),
                    _ => cell.len() - 1,
                };
            }
            if total > PRINTED {
                return Err(LIMIT);
            }
        }
        Ok(())
    }

    fn cells(&self) -> &[String] {
        &self.fields[1 + self.fields[0].parse::<usize>().unwrap()..]
    }
}

trait Driver {
    fn execute(&mut self, text: &str, args: &[Value<'_>]) -> Result<u64>;
    fn query(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows>;
    /// A write that yields rows. Callers run it inside a transaction.
    fn returning(&mut self, text: &str, args: &[Value<'_>]) -> Result<Rows>;
    fn schema(&mut self) -> Result<Rows>;
}

struct Statement<'a> {
    text: &'a str,
    args: Vec<Value<'a>>,
}

enum Request<'a> {
    Query(Statement<'a>),
    Execute(Statement<'a>),
    Returning(Statement<'a>),
    Transaction(Vec<Statement<'a>>),
    Migrations(migrations::Plan<'a>),
}

fn count(fields: &mut Iter<'_, String>, max: usize) -> Result<usize> {
    fields
        .next()
        .and_then(|n| n.parse().ok())
        .filter(|n| *n <= max)
        .ok_or(INVALID)
}

// Accept one application-authored statement. Neither SQL comments nor a quoted
// literal can be used to smuggle in a second statement. Bind all data separately.
fn sql<'a>(source: &'a str, allowed: &[&str]) -> Result<&'a str> {
    let text = source.trim().strip_suffix(';').unwrap_or(source.trim());
    let verb = text.split_ascii_whitespace().next().ok_or(INVALID)?;
    let lower = text.to_ascii_lowercase();
    if text.len() > MAX_SQL
        || text.contains([';', '\0'])
        || !allowed.iter().any(|v| verb.eq_ignore_ascii_case(v))
        || lower.contains("_kscript_migrations")
        // PostgreSQL's escaped identifiers can spell any name.
        || lower.contains("u&\"")
    {
        return Err(INVALID);
    }
    Ok(text)
}

fn statement<'a>(fields: &mut Iter<'a, String>, verbs: &[&str]) -> Result<Statement<'a>> {
    let text = sql(fields.next().ok_or(INVALID)?, verbs)?;
    let len = count(fields, MAX_PARAMS)?;
    if len > fields.len() {
        return Err(BIND);
    }
    let args = fields
        .take(len)
        .map(|f| value(f))
        .collect::<Result<Vec<_>>>()?;
    Ok(Statement { text, args })
}

impl<'a> Request<'a> {
    fn parse(fields: &'a [String]) -> Result<Self> {
        const WRITE: &[&str] = &["INSERT", "UPDATE", "DELETE"];
        let mut fields = fields.iter();
        let op = fields.next().ok_or(INVALID)?.as_str();
        let request = match op {
            "sql.query" => Self::Query(statement(&mut fields, &["SELECT"])?),
            "sql.execute" => Self::Execute(statement(&mut fields, WRITE)?),
            "sql.executeReturning" => Self::Returning(statement(
                &mut fields,
                &["INSERT", "UPDATE", "DELETE", "WITH"],
            )?),
            "sql.transaction" if fields.len() > 0 => {
                let mut batch = Vec::new();
                while fields.len() > 0 {
                    if batch.len() >= 128 {
                        return Err(LIMIT);
                    }
                    batch.push(statement(&mut fields, WRITE)?);
                }
                Self::Transaction(batch)
            }
            "sql.migrate" | "sql.rollback" | "sql.verify" => {
                Self::Migrations(migrations::Plan::parse(op, &mut fields)?)
            }
            _ => return Err(INVALID),
        };
        if fields.len() != 0 {
            return Err(INVALID);
        }
        Ok(request)
    }

    fn atomic(&self) -> bool {
        // Returned rows can exceed a limit after the write. Roll back then.
        matches!(
            self,
            Self::Returning(_) | Self::Transaction(_) | Self::Migrations(_)
        )
    }

    fn apply(self, db: &mut impl Driver) -> Result<Vec<String>> {
        let affected = match self {
            Self::Query(s) => return Ok(db.query(s.text, &s.args)?.fields),
            Self::Returning(s) => {
                let rows = db.returning(s.text, &s.args)?;
                rows.fits_script()?;
                return Ok(rows.fields);
            }
            Self::Execute(s) => db.execute(s.text, &s.args)?,
            Self::Transaction(batch) => {
                let mut total = 0_u64;
                for s in batch {
                    total = total
                        .checked_add(db.execute(s.text, &s.args)?)
                        .ok_or(LIMIT)?;
                }
                total
            }
            Self::Migrations(plan) => plan.apply(db)?,
        };
        Ok(vec![affected.to_string()])
    }
}

#[cfg(test)]
mod tests;
