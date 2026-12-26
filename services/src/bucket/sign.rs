//! AWS Signature Version 4 for S3, as far as this provider uses it.
use hmac::{Hmac, KeyInit, Mac};
use sha2::{Digest, Sha256};

const ALGORITHM: &str = "AWS4-HMAC-SHA256";
const UNSIGNED: &str = "UNSIGNED-PAYLOAD";

/// Who signs, and for which region.
pub struct Signer<'a> {
    pub key_id: &'a str,
    pub secret: &'a str,
    pub region: &'a str,
    /// `20130524T000000Z`
    pub time: &'a str,
}

/// Percent-encodes all but the unreserved characters. A path keeps its slashes.
pub fn encode(text: &str, path: bool) -> String {
    let mut out = String::with_capacity(text.len());
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~".contains(&byte) || (path && byte == b'/') {
            out.push(byte.into());
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

pub fn hex(data: &[u8]) -> String {
    data.iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn sha256(data: &[u8]) -> String {
    hex(&Sha256::digest(data))
}

fn mac(key: &[u8], message: &str) -> Result<Vec<u8>, &'static str> {
    let mut mac = Hmac::<hmac_sha2::Sha256>::new_from_slice(key).map_err(|_| "unavailable")?;
    mac.update(message.as_bytes());
    Ok(mac.finalize().into_bytes().to_vec())
}

/// The query in the order and spelling that is signed.
pub fn query(pairs: &[(&str, &str)]) -> String {
    let mut encoded: Vec<_> = pairs
        .iter()
        .map(|(name, value)| (encode(name, false), encode(value, false)))
        .collect();
    encoded.sort();
    let joined: Vec<_> = encoded.iter().map(|(n, v)| format!("{n}={v}")).collect();
    joined.join("&")
}

impl Signer<'_> {
    fn scope(&self) -> String {
        format!("{}/{}/s3/aws4_request", &self.time[..8], self.region)
    }

    fn signature(&self, request: &str) -> Result<String, &'static str> {
        let text = format!(
            "{ALGORITHM}\n{}\n{}\n{}",
            self.time,
            self.scope(),
            sha256(request.as_bytes())
        );
        let start = format!("AWS4{}", self.secret);
        let mut key = mac(start.as_bytes(), &self.time[..8])?;
        for part in [self.region, "s3", "aws4_request"] {
            key = mac(&key, part)?;
        }
        Ok(hex(&mac(&key, &text)?))
    }

    /// The headers that let a request in, as name and value pairs. `path` and
    /// `query` are encoded already. `extra` headers have lower case names.
    pub fn headers(
        &self,
        method: &str,
        host: &str,
        path: &str,
        query: &str,
        extra: &[(&str, &str)],
        body: &[u8],
    ) -> Result<Vec<String>, &'static str> {
        let digest = sha256(body);
        let mut signed = vec![
            ("host", host),
            ("x-amz-content-sha256", digest.as_str()),
            ("x-amz-date", self.time),
        ];
        signed.extend_from_slice(extra);
        signed.sort();
        let lines: String = signed
            .iter()
            .map(|(name, value)| format!("{name}:{}\n", value.trim()))
            .collect();
        let names: Vec<_> = signed.iter().map(|(name, _)| *name).collect();
        let names = names.join(";");
        let request = format!("{method}\n{path}\n{query}\n{lines}\n{names}\n{digest}");
        let authorization = format!(
            "{ALGORITHM} Credential={}/{},SignedHeaders={names},Signature={}",
            self.key_id,
            self.scope(),
            self.signature(&request)?
        );
        let mut headers = vec![];
        for (name, value) in signed.iter().filter(|(name, _)| *name != "host") {
            headers.extend([name.to_string(), value.to_string()]);
        }
        headers.extend(["authorization".to_string(), authorization]);
        Ok(headers)
    }

    /// The query of an address that lets its holder in for `seconds`.
    pub fn link(
        &self,
        method: &str,
        host: &str,
        path: &str,
        seconds: u64,
    ) -> Result<String, &'static str> {
        let credential = format!("{}/{}", self.key_id, self.scope());
        let seconds = seconds.to_string();
        let asked = query(&[
            ("X-Amz-Algorithm", ALGORITHM),
            ("X-Amz-Credential", &credential),
            ("X-Amz-Date", self.time),
            ("X-Amz-Expires", &seconds),
            ("X-Amz-SignedHeaders", "host"),
        ]);
        let request = format!("{method}\n{path}\n{asked}\nhost:{host}\n\nhost\n{UNSIGNED}");
        Ok(format!(
            "{asked}&X-Amz-Signature={}",
            self.signature(&request)?
        ))
    }
}

/// `20130524T000000Z` for seconds since 1970.
pub fn stamp(seconds: u64) -> String {
    let (days, rest) = (seconds / 86_400, seconds % 86_400);
    // Days to a date of the Gregorian calendar, counted from 1 March of year 0.
    let z = days + 719_468;
    let era = z / 146_097;
    let day_of_era = z % 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month + 2) / 5 + 1;
    let month = if month < 10 { month + 3 } else { month - 9 };
    let year = year_of_era + era * 400 + u64::from(month <= 2);
    format!(
        "{year:04}{month:02}{day:02}T{:02}{:02}{:02}Z",
        rest / 3600,
        rest / 60 % 60,
        rest % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    // The published examples of the S3 API reference, with its example key.
    const EXAMPLE: Signer<'static> = Signer {
        key_id: "AKIAIOSFODNN7EXAMPLE",
        secret: "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region: "us-east-1",
        time: "20130524T000000Z",
    };
    const HOST: &str = "examplebucket.s3.amazonaws.com";

    #[test]
    fn a_request_has_the_signature_of_the_reference() {
        let headers = EXAMPLE
            .headers("GET", HOST, "/test.txt", "", &[("range", "bytes=0-9")], b"")
            .unwrap();
        assert!(headers.last().unwrap().ends_with(
            "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,\
             Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
        ));
        let listed = EXAMPLE
            .headers(
                "GET",
                HOST,
                "/",
                &query(&[("prefix", "J"), ("max-keys", "2")]),
                &[],
                b"",
            )
            .unwrap();
        assert!(listed.last().unwrap().ends_with(
            "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
        ));
    }

    #[test]
    fn a_link_has_the_signature_of_the_reference() {
        let link = EXAMPLE.link("GET", HOST, "/test.txt", 86400).unwrap();
        assert!(link.ends_with(
            "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
        ));
    }

    #[test]
    fn times_and_encodings() {
        assert_eq!(stamp(0), "19700101T000000Z");
        assert_eq!(stamp(1_369_353_600), "20130524T000000Z");
        assert_eq!(stamp(951_827_199), "20000229T122639Z");
        assert_eq!(stamp(4_102_444_799), "20991231T235959Z");
        assert_eq!(encode("a b/ü~%.", true), "a%20b/%C3%BC~%25.");
        assert_eq!(encode("a/b", false), "a%2Fb");
        assert_eq!(query(&[("b", "2"), ("a", "1 2")]), "a=1%202&b=2");
    }
}
