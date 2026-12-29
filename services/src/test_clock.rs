//! The time of a test. Only a build with the `test-clock` feature, which no
//! release has, reads it: `kscript test` names a file in
//! `KSCRIPT_TEST_CLOCK_FILE` and writes there the time that a case holds.
//! SQLite's `unixepoch` and the service's own reads give that time.
//! PostgreSQL and Redis keep their own clocks.

#[cfg(all(feature = "test-clock", not(debug_assertions)))]
compile_error!("the test-clock feature is for a debug build: a release must keep its own time");

use rusqlite::Connection;
use std::time::SystemTime;

/// The held time in milliseconds, when a test holds one.
#[cfg(feature = "test-clock")]
fn held() -> Option<i64> {
    let file = std::env::var_os("KSCRIPT_TEST_CLOCK_FILE")?;
    std::fs::read_to_string(file).ok()?.trim().parse().ok()
}

/// What the service takes for the time now.
pub(crate) fn now() -> SystemTime {
    #[cfg(feature = "test-clock")]
    if let Some(at) = held().and_then(|at| u64::try_from(at).ok()) {
        return SystemTime::UNIX_EPOCH + std::time::Duration::from_millis(at);
    }
    SystemTime::now()
}

/// Makes `unixepoch()` of this connection give the same time.
#[cfg_attr(not(feature = "test-clock"), allow(unused_variables))]
pub(crate) fn apply(db: &Connection) {
    #[cfg(feature = "test-clock")]
    {
        use rusqlite::functions::FunctionFlags;
        let _ = db.create_scalar_function("unixepoch", -1, FunctionFlags::SQLITE_UTF8, |call| {
            let since = now()
                .duration_since(SystemTime::UNIX_EPOCH)
                .unwrap_or_default();
            Ok(match call.len() {
                0 => rusqlite::types::Value::Integer(since.as_secs() as i64),
                _ => rusqlite::types::Value::Real(since.as_secs_f64()),
            })
        });
    }
}
