use super::{
    BIND, CACHE_SIZE, Driver, ERROR, INVALID, LIMIT, Request, Result, Rows, UNAVAILABLE, Value,
};
use postgres::{
    Client, Config, GenericClient, NoTls, Row, Statement,
    config::Host,
    fallible_iterator::FallibleIterator,
    types::{ToSql, Type},
};
use std::{collections::HashMap, net::IpAddr, time::Duration};

type Cache = HashMap<String, Statement>;

pub(super) struct Postgres {
    client: Client,
    cache: Cache,
}

struct Session<'a, C> {
    client: &'a mut C,
    cache: &'a mut Cache,
}

fn error(e: postgres::Error) -> &'static str {
    match e.code().map(|c| c.code()) {
        Some(code) if code.starts_with("23") => "sql_constraint",
        Some("55P03" | "40P01" | "40001") => "sql_busy",
        Some("57014") => LIMIT,
        _ if e.is_closed() => UNAVAILABLE,
        _ => ERROR,
    }
}

impl Postgres {
    pub(super) fn open(url: &str) -> Result<Self> {
        let mut config = url.parse::<Config>().map_err(|_| "invalid_database")?;
        // This adapter has no TLS client. Never send credentials to a remote
        // address or allow hostaddr to override a checked socket/host.
        if config.get_hosts().is_empty()
            || !config.get_hostaddrs().is_empty()
            || !config.get_hosts().iter().all(|host| match host {
                Host::Tcp(name) => name.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback()),
                #[cfg(unix)]
                Host::Unix(path) => path.is_absolute(),
            })
        {
            return Err("invalid_database");
        }
        let mut client = config
            .connect_timeout(Duration::from_secs(5))
            .connect(NoTls)
            .map_err(|_| UNAVAILABLE)?;
        client
            .batch_execute(
                "SET statement_timeout = '5s'; SET lock_timeout = '3s';
            SET search_path = public;",
            )
            .map_err(error)?;
        Ok(Self {
            client,
            cache: Cache::new(),
        })
    }

    pub(super) fn run(&mut self, request: Request<'_>) -> Result<Vec<String>> {
        let result = self.dispatch(request);
        // Invalidated result types must not poison future calls on this session.
        if result.is_err() {
            self.cache.clear();
        }
        result
    }

    fn dispatch(&mut self, request: Request<'_>) -> Result<Vec<String>> {
        if !request.atomic() {
            return request.apply(&mut Session {
                client: &mut self.client,
                cache: &mut self.cache,
            });
        }
        let mut tx = self.client.transaction().map_err(error)?;
        let mut temporary = Cache::new();
        let cache = if matches!(request, Request::Migrations(_)) {
            self.cache.clear();
            // Serialize the first migration too, before the history table exists.
            tx.query_one("SELECT pg_advisory_xact_lock(1263751500)", &[])
                .map_err(error)?;
            &mut temporary
        } else {
            &mut self.cache
        };
        let reply = request.apply(&mut Session {
            client: &mut tx,
            cache,
        })?;
        tx.commit().map_err(error)?;
        Ok(reply)
    }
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
}
