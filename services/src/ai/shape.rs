//! The form an answer must have: a small part of JSON Schema that the library
//! writes from the fields of a block. The answer is checked here, so that the
//! model can be asked again before the program hears of it.
use serde_json::{Map, Value, json};
use std::collections::BTreeSet;

const DEEPEST: usize = 6;
const MOST_NODES: usize = 512;
const LONGEST_PATTERN: usize = 1000;
/// A model that repeats itself must not keep the matcher busy.
const LONGEST_MATCHED: usize = 20_000;
const MOST_STEPS: usize = 2_000_000;

const KEYS: [&str; 13] = [
    "type",
    "description",
    "enum",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "anyOf",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "pattern",
];
/// How the language maps a text before it checks it: 1 trims it, 2 makes it
/// lower case and 4 upper case. No server sees this one.
const FOLD: &str = "fold";

/// Whether this is a schema of the kind that `check` understands completely.
pub(super) fn sound(schema: &Value) -> bool {
    sound_at(schema, 0, &mut 0)
}

fn sound_at(schema: &Value, depth: usize, seen: &mut usize) -> bool {
    *seen += 1;
    let Some(node) = schema.as_object() else {
        return false;
    };
    let whole = |name| node.get(name).is_none_or(Value::is_i64);
    if depth > DEEPEST
        || *seen > MOST_NODES
        || !node
            .keys()
            .all(|key| KEYS.contains(&key.as_str()) || key == FOLD)
        || !["minimum", "maximum", "minLength", "maxLength", FOLD]
            .into_iter()
            .all(whole)
        || !node.get("description").is_none_or(Value::is_string)
        || !node.get("enum").is_none_or(|all| {
            all.as_array().is_some_and(|all| {
                !all.is_empty() && all.iter().all(|one| one.is_string() || one.is_i64())
            })
        })
        || !node.get("pattern").is_none_or(|text| {
            text.as_str()
                .is_some_and(|text| Pattern::new(text).is_some())
        })
    {
        return false;
    }
    if let Some(choices) = node.get("anyOf") {
        // A value or nothing.
        return !node.contains_key("type")
            && choices.as_array().is_some_and(|all| {
                all.len() == 2
                    && all[1] == json!({"type": "null"})
                    && sound_at(&all[0], depth, seen)
            });
    }
    match node.get("type").and_then(Value::as_str) {
        Some("string" | "integer" | "number" | "boolean") => true,
        Some("array") => node
            .get("items")
            .is_some_and(|items| sound_at(items, depth + 1, seen)),
        Some("object") => {
            let fields = node.get("properties").and_then(Value::as_object);
            let needed = node.get("required").and_then(Value::as_array);
            let (Some(fields), Some(needed)) = (fields, needed) else {
                return false;
            };
            let names: BTreeSet<_> = needed.iter().filter_map(Value::as_str).collect();
            node.get("additionalProperties") == Some(&Value::Bool(false))
                && names.len() == needed.len()
                && names.len() == fields.len()
                && fields.iter().all(|(name, field)| {
                    names.contains(name.as_str()) && sound_at(field, depth + 1, seen)
                })
        }
        _ => false,
    }
}

/// Where the value differs from the schema: the name of the field, empty for
/// the whole. Never what was there.
pub(super) fn check(schema: &Value, value: &Value) -> Result<(), String> {
    check_at(schema, value, "")
}

fn check_at(schema: &Value, value: &Value, path: &str) -> Result<(), String> {
    let wrong = || Err(path.to_owned());
    if let Some(choices) = schema["anyOf"].as_array() {
        return if value.is_null() {
            Ok(())
        } else {
            check_at(&choices[0], value, path)
        };
    }
    let bound = |name: &str| schema[name].as_i64();
    let within = |size: i64, low: &str, high: &str| {
        bound(low).is_none_or(|low| size >= low) && bound(high).is_none_or(|high| size <= high)
    };
    let listed = |value: &Value| {
        schema["enum"]
            .as_array()
            .is_none_or(|all| all.contains(value))
    };
    let fits = match schema["type"].as_str() {
        Some("object") => {
            let (Some(fields), Some(found)) = (schema["properties"].as_object(), value.as_object())
            else {
                return wrong();
            };
            let inner = |name: &str| match path {
                "" => name.to_owned(),
                path => format!("{path}.{name}"),
            };
            for (name, field) in fields {
                let Some(value) = found.get(name) else {
                    return Err(inner(name));
                };
                check_at(field, value, &inner(name))?;
            }
            // The name of a field that nobody asked for is the model's text.
            found.len() == fields.len()
        }
        Some("array") => {
            let Some(items) = value.as_array() else {
                return wrong();
            };
            for (index, item) in items.iter().enumerate() {
                check_at(&schema["items"], item, &format!("{path}[{index}]"))?;
            }
            true
        }
        Some("integer") => {
            listed(value)
                && value
                    .as_i64()
                    .is_some_and(|n| within(n, "minimum", "maximum"))
        }
        Some("number") => value.is_number(),
        Some("boolean") => value.is_boolean(),
        Some("string") => value.as_str().is_some_and(|text| {
            let text = folded(text, bound(FOLD).unwrap_or(0));
            let size = text.chars().count() as i64;
            within(size, "minLength", "maxLength")
                && schema["pattern"].as_str().is_none_or(|pattern| {
                    Pattern::new(pattern).is_some_and(|pattern| pattern.matches(&text))
                })
                && listed(&Value::String(text))
        }),
        _ => false,
    };
    if fits { Ok(()) } else { wrong() }
}

fn folded(text: &str, how: i64) -> String {
    let text = if how & 1 != 0 { text.trim() } else { text };
    match how {
        how if how & 2 != 0 => text.to_lowercase(),
        how if how & 4 != 0 => text.to_uppercase(),
        _ => text.to_owned(),
    }
}

/// As a server takes it. Most refuse a schema with bounds, so those are said
/// in words and `check` holds the model to them.
pub(super) fn sent(schema: &Value) -> Value {
    let Some(node) = schema.as_object() else {
        return schema.clone();
    };
    let mut out = Map::new();
    let mut words = vec![];
    for (key, value) in node {
        let value = match key.as_str() {
            "properties" => {
                let fields = value.as_object().into_iter().flatten();
                Value::Object(
                    fields
                        .map(|(name, field)| (name.clone(), sent(field)))
                        .collect(),
                )
            }
            "items" => sent(value),
            "anyOf" => value.as_array().into_iter().flatten().map(sent).collect(),
            "pattern" => {
                let text = value.as_str().unwrap_or_default();
                let text = text.strip_prefix('^').unwrap_or(text);
                let text = text.strip_suffix('$').unwrap_or(text);
                json!(format!("^({text})$"))
            }
            "minimum" => {
                words.push(format!("At least {value}."));
                continue;
            }
            "maximum" => {
                words.push(format!("At most {value}."));
                continue;
            }
            "minLength" => {
                words.push(format!("At least {value} characters."));
                continue;
            }
            "maxLength" => {
                words.push(format!("At most {value} characters."));
                continue;
            }
            FOLD => continue,
            _ => value.clone(),
        };
        out.insert(key.clone(), value);
    }
    if !words.is_empty() {
        let said = out.get("description").and_then(Value::as_str);
        words.splice(0..0, said.map(str::to_owned));
        out.insert("description".into(), json!(words.join(" ")));
    }
    Value::Object(out)
}

/// The patterns of the language: always for the whole text, without anything
/// that would need to go back. It follows every reading at the same time.
struct Pattern(Node);

enum Node {
    One { not: bool, any: Vec<(char, char)> },
    All(Vec<Node>),
    Either(Vec<Node>),
    Again(Box<Node>, usize, Option<usize>),
}

impl Pattern {
    fn new(text: &str) -> Option<Self> {
        let text = text.strip_prefix('^').unwrap_or(text);
        // `\$` at the end is a dollar sign.
        let text = match text.strip_suffix('$') {
            Some(rest) if !rest.ends_with('\\') => rest,
            _ => text,
        };
        if text.len() > LONGEST_PATTERN {
            return None;
        }
        let letters: Vec<char> = text.chars().collect();
        let mut rest = letters.as_slice();
        let node = either(&mut rest, 0)?;
        rest.is_empty().then_some(Self(node))
    }

    fn matches(&self, text: &str) -> bool {
        let text: Vec<char> = text.chars().collect();
        let mut steps = 0;
        text.len() <= LONGEST_MATCHED
            && ends(&self.0, &text, &BTreeSet::from([0]), &mut steps)
                .is_some_and(|ends| ends.contains(&text.len()))
    }
}

/// Every place where `node` can end when it starts at one of `from`. `None`
/// when that takes too long.
fn ends(
    node: &Node,
    text: &[char],
    from: &BTreeSet<usize>,
    steps: &mut usize,
) -> Option<BTreeSet<usize>> {
    *steps += from.len() + 1;
    if *steps > MOST_STEPS {
        return None;
    }
    Some(match node {
        Node::One { not, any } => {
            let fits = |at: &&usize| {
                text.get(**at).is_some_and(|c| {
                    any.iter().any(|(low, high)| (low..=high).contains(&c)) != *not
                })
            };
            from.iter().filter(fits).map(|at| at + 1).collect()
        }
        Node::All(nodes) => {
            let mut at = from.clone();
            for node in nodes {
                at = ends(node, text, &at, steps)?;
            }
            at
        }
        Node::Either(nodes) => {
            let mut all = BTreeSet::new();
            for node in nodes {
                all.append(&mut ends(node, text, from, steps)?);
            }
            all
        }
        Node::Again(node, low, high) => {
            let mut at = from.clone();
            for _ in 0..*low {
                at = ends(node, text, &at, steps)?;
            }
            let mut all = at.clone();
            let mut count = *low;
            while !at.is_empty() && high.is_none_or(|high| count < high) {
                let next = ends(node, text, &at, steps)?;
                at = next.difference(&all).copied().collect();
                all.extend(&at);
                count += 1;
            }
            all
        }
    })
}

fn either(rest: &mut &[char], depth: usize) -> Option<Node> {
    let mut ways = vec![];
    if depth > 16 {
        return None;
    }
    loop {
        let mut parts = vec![];
        while let Some(&c) = rest.first()
            && !matches!(c, '|' | ')')
        {
            parts.push(part(rest, depth)?);
        }
        ways.push(Node::All(parts));
        match rest.first() {
            Some('|') => *rest = &rest[1..],
            _ => return Some(Node::Either(ways)),
        }
    }
}

fn part(rest: &mut &[char], depth: usize) -> Option<Node> {
    let (&c, tail) = rest.split_first()?;
    *rest = tail;
    let node = match c {
        '(' => {
            let node = either(rest, depth + 1)?;
            *rest = rest.strip_prefix(&[')'])?;
            node
        }
        '[' => set(rest)?,
        '.' => Node::One {
            not: true,
            any: vec![('\n', '\n')],
        },
        '\\' => Node::One {
            not: false,
            any: escaped(rest)?,
        },
        '*' | '+' | '?' | '{' | '}' | ']' | '^' | '$' => return None,
        c => Node::One {
            not: false,
            any: vec![(c, c)],
        },
    };
    let (low, high) = match rest.first() {
        Some('*') => (0, None),
        Some('+') => (1, None),
        Some('?') => (0, Some(1)),
        Some('{') => {
            let end = rest.iter().position(|&c| c == '}')?;
            let text: String = rest[1..end].iter().collect();
            *rest = &rest[end..];
            let (low, high) = match text.split_once(',') {
                None => (text.parse().ok()?, Some(text.parse().ok()?)),
                Some((low, "")) => (low.parse().ok()?, None),
                Some((low, high)) => (low.parse().ok()?, Some(high.parse().ok()?)),
            };
            if low > 1000 || high.is_some_and(|high: usize| high > 1000 || high < low) {
                return None;
            }
            (low, high)
        }
        _ => return Some(node),
    };
    *rest = &rest[1..];
    // `a*?` and `a**` are not in the language.
    if matches!(rest.first(), Some('*' | '+' | '?' | '{')) {
        return None;
    }
    Some(Node::Again(Box::new(node), low, high))
}

fn escaped(rest: &mut &[char]) -> Option<Vec<(char, char)>> {
    let (&c, tail) = rest.split_first()?;
    *rest = tail;
    Some(match c {
        'd' => vec![('0', '9')],
        'w' => vec![('0', '9'), ('A', 'Z'), ('a', 'z'), ('_', '_')],
        's' => vec![(' ', ' '), ('\t', '\r')],
        'n' => vec![('\n', '\n')],
        'r' => vec![('\r', '\r')],
        't' => vec![('\t', '\t')],
        c if c.is_ascii_punctuation() || c == ' ' => vec![(c, c)],
        _ => return None,
    })
}

fn set(rest: &mut &[char]) -> Option<Node> {
    let not = rest.first() == Some(&'^');
    if not {
        *rest = &rest[1..];
    }
    let mut any = vec![];
    loop {
        let (&c, tail) = rest.split_first()?;
        *rest = tail;
        match c {
            ']' if any.is_empty() => return None,
            ']' => return Some(Node::One { not, any }),
            '\\' => any.append(&mut escaped(rest)?),
            low => match *rest {
                &['-', high, ref tail @ ..] if high != ']' && high != '\\' => {
                    if high < low {
                        return None;
                    }
                    any.push((low, high));
                    *rest = tail;
                }
                _ => any.push((low, low)),
            },
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_pattern_covers_the_whole_text() {
        let table = [
            ("[a-z0-9_]+", vec!["a_1"], vec!["", "A", "a b", "a\n"]),
            ("^a|bc$", vec!["a", "bc"], vec!["ab", "abc"]),
            (
                "[A-Z]{1,2}[0-9][A-Z0-9]? ?[0-9][A-Z]{2}",
                vec!["SW1A 1AA", "E16AN"],
                vec!["SWW1 1AA", "SW1A  1AA"],
            ),
            (
                r"\d{3}-\w+\.\s?",
                vec!["123-ab. ", "123-ab."],
                vec!["12-ab.", "123-abx"],
            ),
            ("(ab|c)*[^x-z]{2,}", vec!["ababcqq", "qq"], vec!["x", "abx"]),
            ("a.c", vec!["abc", "aéc"], vec!["a\nc"]),
            (r"[\]\-a]+", vec!["]-a"], vec!["b"]),
            ("(a*)*b", vec!["aaab", "b"], vec!["aaa"]),
            (r"a\$", vec!["a$"], vec!["a"]),
        ];
        for (pattern, good, bad) in table {
            let made = Pattern::new(pattern).unwrap();
            assert!(good.iter().all(|text| made.matches(text)), "{pattern}");
            assert!(!bad.iter().any(|text| made.matches(text)), "{pattern}");
        }
        for bad in [
            "(", "a)", "[", "[]", "*a", "a**", "a{3,2}", "a{", r"\b", "a{9999}", "[z-a]", "^^a",
        ] {
            assert!(Pattern::new(bad).is_none(), "{bad}");
        }
        // Slow for a matcher that goes back.
        assert!(
            !Pattern::new("(a|a)*(a|a)*c")
                .unwrap()
                .matches(&"a".repeat(2000))
        );
    }

    fn ticket() -> Value {
        json!({"type": "object", "additionalProperties": false, "required": ["kind", "urgency", "who", "lines"], "properties": {
            "kind": {"type": "string", "enum": ["bug", "wish"], "fold": 3},
            "urgency": {"type": "integer", "minimum": 1, "maximum": 5, "description": "How soon."},
            "who": {"anyOf": [{"type": "string", "pattern": "[a-z]+", "maxLength": 4}, {"type": "null"}]},
            "lines": {"type": "array", "items": {"type": "object", "additionalProperties": false, "required": ["price"],
                "properties": {"price": {"type": "number"}}}}}})
    }

    #[test]
    fn the_wrong_field_is_named_and_not_its_value() {
        let schema = ticket();
        assert!(sound(&schema));
        let good = json!({"kind": " BUG", "urgency": 3, "who": null, "lines": [{"price": 2.5}, {"price": 1}]});
        assert_eq!(check(&schema, &good), Ok(()));
        let with = |name: &str, value: Value| {
            let mut other = good.clone();
            other[name] = value;
            check(&schema, &other)
        };
        for (name, value, path) in [
            ("kind", json!("secret"), "kind"),
            ("urgency", json!(6), "urgency"),
            ("urgency", json!("3"), "urgency"),
            ("urgency", json!(3.0), "urgency"),
            ("who", json!("abcde"), "who"),
            ("who", json!("A"), "who"),
            ("lines", json!([{"price": 1}, {}]), "lines[1].price"),
            ("lines", json!([{"price": 1, "secret": 1}]), "lines[0]"),
            ("lines", Value::Null, "lines"),
            ("secret", json!(1), ""),
        ] {
            assert_eq!(with(name, value), Err(path.to_owned()));
        }
        assert_eq!(check(&schema, &json!([])), Err(String::new()));
    }

    #[test]
    fn a_server_hears_the_bounds_in_words() {
        let sent = sent(&ticket());
        let text = sent.to_string();
        for word in ["minimum", "maximum", "maxLength", FOLD] {
            assert!(!text.contains(&format!("\"{word}\"")), "{word}");
        }
        let fields = &sent["properties"];
        assert_eq!(
            fields["urgency"]["description"],
            "How soon. At most 5. At least 1."
        );
        assert_eq!(fields["who"]["anyOf"][0]["pattern"], "^([a-z]+)$");
        assert_eq!(
            fields["kind"],
            json!({"type": "string", "enum": ["bug", "wish"]})
        );
    }

    #[test]
    fn only_a_schema_that_can_be_checked_is_taken() {
        for bad in [
            json!({"type": "string", "format": "email"}),
            json!({"type": "string", "pattern": "("}),
            json!({"type": "integer", "minimum": "1"}),
            json!({"type": "array"}),
            json!({"type": "object", "properties": {}, "required": []}),
            json!({"type": "object", "additionalProperties": false, "properties": {"a": {"type": "string"}}, "required": []}),
            json!({"anyOf": [{"type": "string"}, {"type": "string"}]}),
            json!({"type": ["string", "null"]}),
            json!({"enum": []}),
            json!(1),
        ] {
            assert!(!sound(&bad), "{bad}");
        }
        let mut deep = json!({"type": "string"});
        for _ in 0..=DEEPEST {
            deep = json!({"type": "array", "items": deep});
        }
        assert!(!sound(&deep));
    }
}
