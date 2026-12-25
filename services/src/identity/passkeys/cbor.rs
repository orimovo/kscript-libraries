//! A strict reader for the CBOR of passkeys. It takes the canonical form of
//! CTAP2 only: shortest lengths, no open end, no tag, no key twice. The one
//! rule it leaves out is the order of keys, because browsers differ there.

/// Four in the standard, and no answer of an authenticator needs more.
const MAX_DEPTH: usize = 4;
/// Entries of one map or list. It also keeps the search for a second key short.
const MAX_ITEMS: u64 = 64;

#[derive(Clone, Debug, PartialEq)]
pub(super) enum Value<'a> {
    Int(i128),
    Bytes(&'a [u8]),
    Text(&'a str),
    List(Vec<Value<'a>>),
    Map(Vec<(Value<'a>, Value<'a>)>),
    /// True, false, null or a fraction. Nothing here reads one.
    Other,
}

impl<'a> Value<'a> {
    pub fn bytes(&self) -> Option<&'a [u8]> {
        match self {
            Self::Bytes(bytes) => Some(bytes),
            _ => None,
        }
    }

    pub fn int(&self) -> Option<i128> {
        match self {
            Self::Int(number) => Some(*number),
            _ => None,
        }
    }

    pub fn map(&self) -> Option<&[(Value<'a>, Value<'a>)]> {
        match self {
            Self::Map(entries) => Some(entries),
            _ => None,
        }
    }
}

/// The value of a key in a map.
pub(super) fn get<'v, 'a>(
    entries: &'v [(Value<'a>, Value<'a>)],
    key: &Value<'_>,
) -> Option<&'v Value<'a>> {
    entries
        .iter()
        .find_map(|(name, value)| (name == key).then_some(value))
}

/// One value from the front, and the bytes after it.
pub(super) fn first(bytes: &[u8]) -> Option<(Value<'_>, &[u8])> {
    let mut reader = Reader { rest: bytes };
    let value = reader.value(0)?;
    Some((value, reader.rest))
}

/// One value and nothing after it.
pub(super) fn whole(bytes: &[u8]) -> Option<Value<'_>> {
    first(bytes).and_then(|(value, rest)| rest.is_empty().then_some(value))
}

struct Reader<'a> {
    rest: &'a [u8],
}

impl<'a> Reader<'a> {
    fn take(&mut self, length: usize) -> Option<&'a [u8]> {
        let (taken, rest) = self.rest.split_at_checked(length)?;
        self.rest = rest;
        Some(taken)
    }

    /// The number of a head. A longer form than needed is refused.
    fn number(&mut self, info: u8) -> Option<u64> {
        let (width, least) = match info {
            0..=23 => return Some(info.into()),
            24 => (1, 24),
            25 => (2, 1 << 8),
            26 => (4, 1 << 16),
            27 => (8, 1 << 32),
            _ => return None,
        };
        let number = self
            .take(width)?
            .iter()
            .fold(0, |n: u64, byte| n << 8 | u64::from(*byte));
        (number >= least).then_some(number)
    }

    fn items(&mut self, info: u8) -> Option<u64> {
        self.number(info).filter(|count| *count <= MAX_ITEMS)
    }

    fn value(&mut self, depth: usize) -> Option<Value<'a>> {
        let head = self.take(1)?[0];
        let (kind, info) = (head >> 5, head & 31);
        if (kind == 4 || kind == 5) && depth == MAX_DEPTH {
            return None;
        }
        Some(match kind {
            0 => Value::Int(self.number(info)?.into()),
            1 => Value::Int(-1 - i128::from(self.number(info)?)),
            2 | 3 => {
                let length = usize::try_from(self.number(info)?).ok()?;
                let bytes = self.take(length)?;
                if kind == 2 {
                    Value::Bytes(bytes)
                } else {
                    Value::Text(std::str::from_utf8(bytes).ok()?)
                }
            }
            4 => {
                let mut list = vec![];
                for _ in 0..self.items(info)? {
                    list.push(self.value(depth + 1)?);
                }
                Value::List(list)
            }
            5 => {
                let mut entries: Vec<(Value, Value)> = vec![];
                for _ in 0..self.items(info)? {
                    let key = self.value(depth + 1)?;
                    if !matches!(key, Value::Int(_) | Value::Text(_))
                        || get(&entries, &key).is_some()
                    {
                        return None;
                    }
                    let value = self.value(depth + 1)?;
                    entries.push((key, value));
                }
                Value::Map(entries)
            }
            7 => {
                let width = match info {
                    20..=22 => 0,
                    25 => 2,
                    26 => 4,
                    27 => 8,
                    _ => return None,
                };
                self.take(width)?;
                Value::Other
            }
            // A tag.
            _ => return None,
        })
    }
}
