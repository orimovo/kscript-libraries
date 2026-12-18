use super::{
    BIND, CACHE_SIZE, Driver, ERROR, INVALID, LIMIT, Request, Result, Rows, UNAVAILABLE, Value,
};
use postgres::{
    Client, Config, GenericClient, NoTls, Row, Statement,
    config::{ChannelBinding, Host, SslMode},
    fallible_iterator::FallibleIterator,
    types::{ToSql, Type},
};
use rustls::{
    ClientConfig, RootCertStore,
    crypto::ring,
    pki_types::{CertificateDer, pem::PemObject},
};
use std::{
    collections::HashMap,
    fs,
    io::Read,
    net::IpAddr,
    path::Path,
    sync::{Arc, mpsc},
    thread,
    time::Duration,
};
use tokio_postgres_rustls::MakeRustlsConnect;

type Cache = HashMap<String, Statement>;

pub(super) struct Postgres {
    client: Client,
    cache: Cache,
}

struct Session<'a, C> {
    client: &'a mut C,
    cache: &'a mut Cache,
}

const MAX_CA: u64 = 65536;
const STARTUP: Duration = Duration::from_secs(10);

/// Trusts only the certificates in the configured file, never the public roots.
/// The file follows the same ownership rules as the service configuration.
fn connector(path: &str) -> Result<MakeRustlsConnect> {
    const BAD: &str = "invalid_database";
    let path = Path::new(path);
    let meta = path.symlink_metadata().map_err(|_| BAD)?;
    if !path.is_absolute() || !meta.is_file() || meta.len() > MAX_CA {
        return Err(BAD);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if meta.mode() & 0o077 != 0 || meta.nlink() != 1 {
            return Err(BAD);
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return Err(BAD);
        }
    }
    let mut pem = vec![];
    fs::File::open(path)
        .and_then(|f| f.take(MAX_CA + 1).read_to_end(&mut pem))
        .map_err(|_| BAD)?;
    if pem.len() as u64 > MAX_CA {
        return Err(BAD);
    }
    let mut roots = RootCertStore::empty();
    for certificate in CertificateDer::pem_slice_iter(&pem) {
        roots.add(certificate.map_err(|_| BAD)?).map_err(|_| BAD)?;
    }
    if roots.is_empty() {
        return Err(BAD);
    }
    // Deprecated for lacking post-quantum key exchange. It is the provider the
    // HTTP client already links, and builds on every release platform.
    #[allow(deprecated)]
    let provider = ring::default_provider();
    let tls = ClientConfig::builder_with_provider(Arc::new(provider))
        .with_safe_default_protocol_versions()
        .map_err(|_| BAD)?
        .with_root_certificates(roots)
        .with_no_client_auth();
    Ok(MakeRustlsConnect::new(tls))
}

fn start(config: &Config, tls: Option<MakeRustlsConnect>) -> Result<Client> {
    let mut client = match tls {
        Some(tls) => config.connect(tls),
        None => config.connect(NoTls),
    }
    .map_err(|_| UNAVAILABLE)?;
    client
        .batch_execute(
            "SET statement_timeout = '5s'; SET lock_timeout = '3s';
            SET search_path = public;",
        )
        .map_err(error)?;
    Ok(client)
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
    pub(super) fn open(url: &str, ca: Option<&str>) -> Result<Self> {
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
        let tls = match ca {
            None if !local => return Err("invalid_database"),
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
        // The connect timeout ends once TCP does. Bound the handshake,
        // authentication and session setup too.
        let (done, ready) = mpsc::sync_channel(1);
        thread::spawn(move || {
            let _ = done.send(start(&config, tls));
        });
        let client = ready.recv_timeout(STARTUP).map_err(|_| UNAVAILABLE)??;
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
        if matches!(request, Request::Query(_)) {
            // A SELECT can call functions that write. The database refuses
            // them here, and rolling back undoes any session setting.
            let mut tx = self
                .client
                .build_transaction()
                .read_only(true)
                .start()
                .map_err(error)?;
            let reply = request.apply(&mut Session {
                client: &mut tx,
                cache: &mut self.cache,
            });
            tx.rollback().map_err(error)?;
            // Session locks survive a rollback and could block migrations.
            self.client
                .batch_execute("SELECT pg_advisory_unlock_all()")
                .map_err(error)?;
            return reply;
        }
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
}

#[cfg(test)]
#[path = "../../../tests/postgres_tls.rs"]
mod tls;
