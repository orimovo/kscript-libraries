//! The address of a server: written in the settings, or `{"variable": NAME}`
//! for one that a platform hands over, such as `DATABASE_URL`. A variable is
//! read only where the settings name it and `passVariables` lists it.
use serde::{Deserialize, Deserializer, de::Error};

/// Starts a name that still has to be read. No written address may hold it.
const NAMED: char = '\0';

/// What the address of a setting may be.
pub(crate) const DATABASE: &[&str] = &["postgresql://", "postgres://", "mysql://", "mariadb://"];
pub(crate) const POSTGRES: &[&str] = &["postgresql://", "postgres://"];
pub(crate) const REDIS: &[&str] = &["redis://", "rediss://", "valkey://", "valkeys://"];
pub(crate) const STORE: &[&str] = &[
    "postgresql://",
    "postgres://",
    "redis://",
    "rediss://",
    "valkey://",
    "valkeys://",
];

/// An address as the settings have it, until `resolve`.
pub(crate) struct Address(pub(crate) String);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Variable {
    variable: String,
}

impl<'de> Deserialize<'de> for Address {
    fn deserialize<D: Deserializer<'de>>(input: D) -> Result<Self, D::Error> {
        match serde_json::Value::deserialize(input)? {
            serde_json::Value::String(text) if !text.contains(NAMED) => Ok(Self(text)),
            value @ serde_json::Value::Object(_) => {
                let found: Variable = serde_json::from_value(value).map_err(D::Error::custom)?;
                Ok(Self(format!("{NAMED}{}", found.variable)))
            }
            _ => Err(D::Error::custom("an address or a variable that has it")),
        }
    }
}

pub(crate) fn optional<'de, D: Deserializer<'de>>(input: D) -> Result<Option<String>, D::Error> {
    Ok(Option::<Address>::deserialize(input)?.map(|address| address.0))
}

/// Puts the value of a named variable in its place. It has to be the address
/// of a server of one of `kinds`: any other text would be taken for a file.
pub(crate) fn resolve(
    address: &mut String,
    kinds: &[&str],
    passed: &[String],
    read: impl Fn(&str) -> Option<String>,
) -> Result<(), &'static str> {
    let Some(name) = address.strip_prefix(NAMED) else {
        return Ok(());
    };
    if !passed.iter().any(|one| one == name) {
        return Err("configuration");
    }
    let value = read(name).ok_or("configuration")?;
    let server = kinds.iter().any(|kind| value.starts_with(kind));
    if !server || value.len() > 4096 || value.chars().any(char::is_control) {
        return Err("configuration");
    }
    *address = value;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn address(json: &str) -> Option<String> {
        serde_json::from_str::<Address>(json).ok().map(|found| found.0)
    }

    fn read(json: &str, passed: &[&str], value: Option<&str>) -> Result<String, &'static str> {
        let mut found = address(json).ok_or("parse")?;
        let passed: Vec<_> = passed.iter().map(|name| (*name).to_owned()).collect();
        resolve(&mut found, DATABASE, &passed, |name| {
            value
                .filter(|_| name == "DATABASE_URL")
                .map(str::to_owned)
        })?;
        Ok(found)
    }

    #[test]
    fn a_variable_is_read_only_where_the_settings_name_it() {
        let named = r#"{"variable": "DATABASE_URL"}"#;
        let server = "postgresql://app@db/shop";
        let listed = &["DATABASE_URL"];
        assert_eq!(read(named, listed, Some(server)).unwrap(), server);
        // A written address stays, whatever the variable holds.
        let written = read(r#""/srv/shop.db""#, listed, Some(server));
        assert_eq!(written.unwrap(), "/srv/shop.db");
        // Not listed, not there, or empty.
        assert!(read(named, &[], Some(server)).is_err());
        assert!(read(named, &["OTHER"], Some(server)).is_err());
        assert!(read(named, listed, None).is_err());
        assert!(read(named, listed, Some("")).is_err());
        // Not a database server: never a file that the value names.
        for value in [
            "/etc/passwd",
            "shop.db",
            "sqlite://shop.db",
            "redis://cache",
            "postgresql://app@db/shop\n",
        ] {
            assert!(read(named, listed, Some(value)).is_err(), "{value}");
        }
    }

    #[test]
    fn a_name_cannot_be_written_as_an_address() {
        for json in [
            r#""\u0000DATABASE_URL""#,
            r#"{"variable": "DATABASE_URL", "url": "x"}"#,
            r#"{}"#,
            r#"["DATABASE_URL"]"#,
            r#"7"#,
        ] {
            assert!(address(json).is_none(), "{json}");
        }
    }

    /// Every place that takes a variable refuses one that is not listed, and
    /// one that is listed but not set.
    #[test]
    fn no_provider_starts_on_a_variable_that_it_was_not_given() {
        let name = r#"{"variable": "KS_TEST_NOT_SET_ANYWHERE"}"#;
        for place in [
            r#""database": NAMED"#,
            r#""identity": NAMED"#,
            r#""jobs": NAMED"#,
            r#""shared": {"url": NAMED}"#,
            r#""databases": {"reports": NAMED}"#,
            r#""redisNamed": {"second": NAMED}"#,
            r#""jobsNamed": {"mail": NAMED}"#,
        ] {
            for passed in [r#"[]"#, r#"["KS_TEST_NOT_SET_ANYWHERE"]"#] {
                let place = place.replace("NAMED", name);
                let json = format!(r#"{{{place}, "passVariables": {passed}}}"#);
                let config = serde_json::from_str::<crate::Config>(&json).unwrap();
                assert!(crate::Services::open(config).is_err(), "{json}");
            }
        }
    }
}
