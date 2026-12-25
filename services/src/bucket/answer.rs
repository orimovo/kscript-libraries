//! The XML that an S3 server answers with. Text in it is always escaped, so a
//! `<` begins an element and nothing else.

/// The contents of each `<name>…</name>`, without going into one twice.
pub fn elements<'a>(xml: &'a str, name: &str) -> Vec<&'a str> {
    let (open, close) = (format!("<{name}>"), format!("</{name}>"));
    let mut rest = xml;
    let mut found = vec![];
    while let Some((_, after)) = rest.split_once(&open) {
        let Some((inside, after)) = after.split_once(&close) else {
            break;
        };
        found.push(inside);
        rest = after;
    }
    found
}

/// The text of the first `<name>`, with its entities resolved.
pub fn text(xml: &str, name: &str) -> Option<String> {
    elements(xml, name).first().and_then(|inside| plain(inside))
}

/// `None` for an entity that XML does not have.
fn plain(escaped: &str) -> Option<String> {
    let mut parts = escaped.split('&');
    let mut out = parts.next()?.to_owned();
    for part in parts {
        let (entity, rest) = part.split_once(';')?;
        out.push(match entity {
            "amp" => '&',
            "lt" => '<',
            "gt" => '>',
            "quot" => '"',
            "apos" => '\'',
            _ => {
                let number = entity.strip_prefix('#')?;
                let code = match number.strip_prefix('x') {
                    Some(hex) => u32::from_str_radix(hex, 16).ok()?,
                    None => number.parse().ok()?,
                };
                char::from_u32(code)?
            }
        });
        out.push_str(rest);
    }
    Some(out)
}

/// What a refusal means for the program.
pub fn refusal(status: u16, body: &str) -> &'static str {
    match text(body, "Code").as_deref() {
        Some("NoSuchKey") => "missing",
        Some("NoSuchBucket") => "bucket",
        Some("NoSuchUpload") => "gone",
        Some("InvalidAccessKeyId" | "SignatureDoesNotMatch" | "ExpiredToken" | "InvalidToken") => {
            "key"
        }
        Some("AccessDenied" | "AllAccessDisabled" | "AccountProblem") => "denied",
        Some("RequestTimeTooSkewed") => "clock",
        Some("BucketAlreadyExists") => "taken",
        Some("AuthorizationHeaderMalformed" | "PermanentRedirect" | "TemporaryRedirect") => {
            "region"
        }
        Some("SlowDown" | "ServiceUnavailable" | "InternalError") => "busy",
        Some("EntityTooLarge" | "EntityTooSmall") => "limit",
        Some("KeyTooLongError" | "InvalidArgument" | "InvalidBucketName") => "input",
        _ => match status {
            301 | 307 => "region",
            403 => "denied",
            404 => "missing",
            429 | 500..=599 => "busy",
            _ => "refused",
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn elements_and_entities() {
        let xml = "<?xml version=\"1.0\"?><R xmlns=\"x\"><K>a&amp;b &lt;c&gt; &#34;&#x41;</K>\
                   <C><Key>1</Key></C><C><Key>2</Key></C></R>";
        assert_eq!(text(xml, "K").unwrap(), "a&b <c> \"A");
        assert_eq!(elements(xml, "C"), ["<Key>1</Key>", "<Key>2</Key>"]);
        assert_eq!(text(xml, "Missing"), None);
        for bad in ["<K>&nbsp;</K>", "<K>&amp</K>", "<K>&#xZ;</K>", "<K>open"] {
            assert_eq!(text(bad, "K"), None, "{bad}");
        }
    }

    #[test]
    fn a_refusal_has_a_name() {
        for (status, code, means) in [
            (404, "NoSuchKey", "missing"),
            (404, "NoSuchBucket", "bucket"),
            (403, "SignatureDoesNotMatch", "key"),
            (403, "AccessDenied", "denied"),
            (503, "SlowDown", "busy"),
        ] {
            let body = format!("<Error><Code>{code}</Code></Error>");
            assert_eq!(refusal(status, &body), means);
        }
        assert_eq!(refusal(403, ""), "denied");
        assert_eq!(refusal(502, "<html>"), "busy");
        assert_eq!(refusal(418, ""), "refused");
    }
}
