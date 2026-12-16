use super::{Driver, INVALID, Iter, Result, Value, count, sql};
use sha2::{Digest, Sha256};

const STALE: &str = "stale_schema";
const HISTORY: &str =
    "SELECT version, checksum, schema_hash FROM _kscript_migrations ORDER BY version";
const RECORD: &str =
    "INSERT INTO _kscript_migrations (version, checksum, schema_hash) VALUES ($1, $2, $3)";

struct Migration<'a> {
    up: Vec<&'a str>,
    down: Vec<&'a str>,
}

pub(super) struct Plan<'a> {
    op: &'a str,
    steps: Vec<Migration<'a>>,
}

fn statements<'a>(fields: &mut Iter<'a, String>) -> Result<Vec<&'a str>> {
    let len = count(fields, 64)?;
    if len == 0 || len > fields.len() {
        return Err(INVALID);
    }
    fields
        .take(len)
        .map(|source| {
            sql(
                source,
                &["CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE"],
            )
        })
        .collect()
}

fn digest<'a>(values: impl Iterator<Item = &'a str>) -> String {
    let mut hash = Sha256::new();
    for value in values {
        hash.update((value.len() as u64).to_be_bytes());
        hash.update(value.as_bytes());
    }
    format!("{:x}", hash.finalize())
}

impl Migration<'_> {
    fn checksum(&self) -> String {
        // Empty SQL is prohibited. The empty field separates up from down.
        digest(
            self.up
                .iter()
                .copied()
                .chain([""])
                .chain(self.down.iter().copied()),
        )
    }
}

fn schema(db: &mut impl Driver) -> Result<String> {
    Ok(digest(db.schema()?.cells().iter().map(String::as_str)))
}

fn record(db: &mut impl Driver, version: usize, checksum: &str) -> Result<()> {
    let hash = schema(db)?;
    db.execute(
        RECORD,
        &[
            Value::Int(version as i64),
            Value::Text(checksum),
            Value::Text(&hash),
        ],
    )?;
    Ok(())
}

impl<'a> Plan<'a> {
    pub(super) fn parse(op: &'a str, fields: &mut Iter<'a, String>) -> Result<Self> {
        let mut steps = Vec::new();
        while fields.len() > 0 {
            let version = count(fields, 256)?;
            if version != steps.len() + 1 {
                return Err(INVALID);
            }
            steps.push(Migration {
                up: statements(fields)?,
                down: statements(fields)?,
            });
        }
        if steps.is_empty() {
            return Err(INVALID);
        }
        Ok(Self { op, steps })
    }

    pub(super) fn apply(&self, db: &mut impl Driver) -> Result<u64> {
        if self.op == "sql.migrate" {
            db.execute(
                "CREATE TABLE IF NOT EXISTS _kscript_migrations (
                version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, schema_hash TEXT NOT NULL)",
                &[],
            )?;
        }
        let history = db.query(HISTORY, &[]).map_err(|_| STALE)?;
        let rows = history.cells();
        let mut current = 0;
        if rows.is_empty() {
            if self.op != "sql.migrate" {
                return Err(STALE);
            }
            // Store a baseline so the first rollback must restore the schema too.
            record(db, 0, "")?;
        } else {
            for (index, row) in rows.chunks_exact(3).enumerate() {
                let checksum = if index == 0 {
                    String::new()
                } else {
                    self.steps.get(index - 1).ok_or(STALE)?.checksum()
                };
                if row[0] != format!("i{index}") || row[1] != format!("t{checksum}") {
                    return Err(STALE);
                }
                current = index;
            }
            if rows[current * 3 + 2] != format!("t{}", schema(db)?) {
                return Err(STALE);
            }
        }
        match self.op {
            "sql.verify" if current != self.steps.len() => Err(STALE),
            "sql.verify" => Ok(current as u64),
            "sql.rollback" => {
                if current == 0 || current != self.steps.len() {
                    return Err(STALE);
                }
                for text in &self.steps[current - 1].down {
                    db.execute(text, &[])?;
                }
                if rows[(current - 1) * 3 + 2] != format!("t{}", schema(db)?) {
                    return Err(STALE);
                }
                db.execute(
                    "DELETE FROM _kscript_migrations WHERE version = $1",
                    &[Value::Int(current as i64)],
                )?;
                Ok((current - 1) as u64)
            }
            _ => {
                for (index, step) in self.steps.iter().enumerate().skip(current) {
                    for text in &step.up {
                        db.execute(text, &[])?;
                    }
                    record(db, index + 1, &step.checksum())?;
                }
                Ok(self.steps.len() as u64)
            }
        }
    }
}
