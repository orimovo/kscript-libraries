//! Plain text from the HTML of a letter, for readers that show no HTML. One
//! pass from left to right. It reads the letters of the program itself and is
//! no filter: what comes out is only shown as text.

const ENTITIES: [(&str, &str); 28] = [
    ("amp", "&"),
    ("lt", "<"),
    ("gt", ">"),
    ("quot", "\""),
    ("apos", "'"),
    ("nbsp", " "),
    ("ensp", " "),
    ("emsp", " "),
    ("shy", ""),
    ("zwnj", ""),
    ("copy", "©"),
    ("reg", "®"),
    ("trade", "™"),
    ("hellip", "…"),
    ("mdash", "—"),
    ("ndash", "–"),
    ("lsquo", "‘"),
    ("rsquo", "’"),
    ("ldquo", "“"),
    ("rdquo", "”"),
    ("laquo", "«"),
    ("raquo", "»"),
    ("bull", "•"),
    ("middot", "·"),
    ("euro", "€"),
    ("pound", "£"),
    ("times", "×"),
    ("deg", "°"),
];

/// Tags that start a new line. `true` leaves an empty line too.
const LINES: [(&str, bool); 31] = [
    ("p", true),
    ("h1", true),
    ("h2", true),
    ("h3", true),
    ("h4", true),
    ("h5", true),
    ("h6", true),
    ("ul", true),
    ("ol", true),
    ("dl", true),
    ("table", true),
    ("pre", true),
    ("blockquote", true),
    ("hr", true),
    ("div", false),
    ("section", false),
    ("article", false),
    ("header", false),
    ("footer", false),
    ("main", false),
    ("nav", false),
    ("aside", false),
    ("address", false),
    ("form", false),
    ("tr", false),
    ("dt", false),
    ("dd", false),
    ("figure", false),
    ("figcaption", false),
    ("center", false),
    ("body", false),
];

/// Nothing in these is for reading.
const HIDDEN: [&str; 6] = ["style", "script", "head", "title", "template", "noscript"];

#[derive(Default)]
struct Text {
    out: String,
    /// Line breaks and a space that the next word needs before it.
    breaks: usize,
    space: bool,
}

impl Text {
    fn line(&mut self, count: usize) {
        self.breaks = self.breaks.max(count);
        self.space = false;
    }

    fn put(&mut self, c: char) {
        if !self.out.is_empty() {
            for _ in 0..self.breaks {
                self.out.push('\n');
            }
            if self.space && self.breaks == 0 {
                self.out.push(' ');
            }
        }
        (self.breaks, self.space) = (0, false);
        self.out.push(c);
    }

    /// After the label of a link, where it leads.
    fn leads(&mut self, link: Option<(String, usize)>) {
        let Some((address, start)) = link else {
            return;
        };
        let label = self.out[start.min(self.out.len())..].trim();
        if label.is_empty() {
            self.words(&address);
        } else if label != address {
            self.space = true;
            self.words(&format!("({address})"));
        }
    }

    fn words(&mut self, text: &str) {
        for c in text.chars() {
            if c.is_whitespace() {
                self.space = true;
            } else if !super::note::hides(c) {
                self.put(c);
            }
        }
    }
}

pub(super) fn text(html: &str) -> String {
    let mut text = Text::default();
    let mut rest = html;
    // No tag starts after the last one that ends.
    let last = html.rfind('>');
    // The address of the open link, and where its label starts.
    let mut link: Option<(String, usize)> = None;
    while !rest.is_empty() {
        let at = html.len() - rest.len();
        let tags = last.is_some_and(|last| at < last);
        let Some(open) = rest.find('<').filter(|_| tags) else {
            text.words(&decoded(rest));
            break;
        };
        text.words(&decoded(&rest[..open]));
        rest = &rest[open..];
        if rest.starts_with("<!--") {
            rest = rest.find("-->").map_or("", |end| &rest[end + 3..]);
            continue;
        }
        let Some((tag, after)) = tag(rest) else {
            // A lone `<` is a character like any other.
            text.words("<");
            rest = &rest[1..];
            continue;
        };
        rest = after;
        let name = tag.name.as_str();
        if HIDDEN.contains(&name) {
            if !tag.closes {
                rest = past(rest, name);
            }
            continue;
        }
        match name {
            "br" => {
                let count = text.breaks + 1;
                text.line(count.min(2));
            }
            "li" if !tag.closes => {
                text.line(1);
                text.words("- ");
            }
            "li" => text.line(1),
            "td" | "th" => text.space = true,
            "img" => text.words(&tag.value("alt").unwrap_or_default()),
            "a" => {
                text.leads(link.take());
                if !tag.closes
                    && let Some(address) = tag.value("href").and_then(|to| readable(&to))
                {
                    link = Some((address, text.out.len()));
                }
            }
            _ => {
                if let Some((_, empty)) = LINES.iter().find(|(tag, _)| *tag == name) {
                    text.line(1 + usize::from(*empty));
                }
            }
        }
    }
    // One that nobody closed leads there too.
    text.leads(link);
    text.out
}

/// An address that a person can use from the text. `mailto:` is shown as the
/// address itself.
fn readable(address: &str) -> Option<String> {
    let address = address.trim();
    if address.is_empty() || address.contains(|c: char| c.is_whitespace() || super::note::hides(c))
    {
        return None;
    }
    let lower = address.to_ascii_lowercase();
    if lower.starts_with("https://") || lower.starts_with("http://") {
        return Some(address.to_owned());
    }
    let mail = lower
        .starts_with("mailto:")
        .then(|| &address["mailto:".len()..])?;
    let mail = mail.split('?').next().unwrap_or_default();
    (!mail.is_empty()).then(|| mail.to_owned())
}

struct Tag<'a> {
    name: String,
    closes: bool,
    values: &'a str,
}

/// The tag at the start of `text`, and what follows it.
fn tag(text: &str) -> Option<(Tag<'_>, &str)> {
    let body = &text[1..];
    let closes = body.starts_with('/');
    let body = &body[usize::from(closes)..];
    if !body.starts_with(|c: char| c.is_ascii_alphabetic() || matches!(c, '!' | '?')) {
        return None;
    }
    // A `>` inside a quoted value does not end the tag.
    let mut quote = None;
    let end = body.char_indices().find_map(|(at, c)| {
        match (quote, c) {
            (Some(open), _) if open == c => quote = None,
            (Some(_), _) => {}
            (None, '"' | '\'') => quote = Some(c),
            (None, '>') => return Some(at),
            (None, _) => {}
        }
        None
    });
    let end = end.or_else(|| body.find('>'))?;
    let inside = &body[..end];
    let stop = inside.find(|c: char| c.is_whitespace() || c == '/');
    let (name, values) = inside.split_at(stop.unwrap_or(inside.len()));
    let name = name.to_ascii_lowercase();
    let tag = Tag {
        name,
        closes,
        values,
    };
    Some((tag, &body[end + 1..]))
}

impl Tag<'_> {
    fn value(&self, wanted: &str) -> Option<String> {
        let mut rest = self.values;
        loop {
            rest = rest.trim_start_matches(|c: char| c.is_whitespace() || c == '/');
            if rest.is_empty() {
                return None;
            }
            let end = rest.find(|c: char| c.is_whitespace() || c == '=');
            // A value without a name, such as `=x`, is passed over.
            let end = end
                .unwrap_or(rest.len())
                .max(usize::from(rest.starts_with('=')));
            let (name, after) = rest.split_at(end);
            let after = after.trim_start();
            let Some(after) = after.strip_prefix('=') else {
                rest = after;
                continue;
            };
            let after = after.trim_start();
            let quote = after.chars().next().filter(|c| matches!(c, '"' | '\''));
            let (value, after) = match quote {
                Some(quote) => after[1..].split_once(quote).unwrap_or((&after[1..], "")),
                None => after.split_at(after.find(char::is_whitespace).unwrap_or(after.len())),
            };
            if name.eq_ignore_ascii_case(wanted) {
                return Some(decoded(value));
            }
            rest = after;
        }
    }
}

/// What follows the end tag of `name`.
fn past<'a>(text: &'a str, name: &str) -> &'a str {
    let mut rest = text;
    while let Some(at) = rest.find("</") {
        rest = &rest[at + 2..];
        let ends = rest
            .get(..name.len())
            .is_some_and(|found| found.eq_ignore_ascii_case(name));
        let word = |c: char| c.is_ascii_alphanumeric() || c == '-';
        if ends && !rest[name.len()..].starts_with(word) {
            return rest.find('>').map_or("", |end| &rest[end + 1..]);
        }
    }
    ""
}

fn decoded(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at..];
        // The longest name has six characters, the longest number eight.
        let end = rest.char_indices().take(12).find(|(_, c)| *c == ';');
        let found = end.and_then(|(end, _)| entity(&rest[1..end]).map(|text| (text, end)));
        match found {
            Some((text, end)) => {
                out.push_str(&text);
                rest = &rest[end + 1..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

fn entity(name: &str) -> Option<String> {
    if let Some(number) = name.strip_prefix('#') {
        let hex = number.strip_prefix(['x', 'X']);
        let (digits, base) = hex.map_or((number, 10), |hex| (hex, 16));
        if !digits.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        return u32::from_str_radix(digits, base)
            .ok()
            .and_then(char::from_u32)
            .map(String::from);
    }
    let known = ENTITIES.iter().find(|(known, _)| *known == name)?;
    Some(known.1.to_owned())
}

#[cfg(test)]
mod tests {
    use super::text;

    #[test]
    fn html_becomes_text_that_a_person_can_read() {
        for (html, expected) in [
            ("<p>Hi Joan,</p><p>Thanks.</p>", "Hi Joan,\n\nThanks."),
            ("<p>One<br>Two<br/>\n Three</p>", "One\nTwo\nThree"),
            (
                "<h1>Sale</h1>\n<ul><li>Tea</li><li> Cups </li></ul>Bye",
                "Sale\n\n- Tea\n- Cups\n\nBye",
            ),
            (
                "Read <a href=\"https://a.test/x?b=1&amp;c=2\">the guide</a>.",
                "Read the guide (https://a.test/x?b=1&c=2).",
            ),
            (
                "<a href='https://a.test'>https://a.test</a>",
                "https://a.test",
            ),
            (
                "<a href=https://a.test><img src=x alt='Our logo'></a>",
                "Our logo (https://a.test)",
            ),
            ("<a href='https://a.test'><img src=x></a>", "https://a.test"),
            (
                "Ask <a href='MAILTO:hi@a.test?subject=x'>us</a>",
                "Ask us (hi@a.test)",
            ),
            (
                "<a href='javascript:alert(1)'>go</a> <a href='data:text/html,x'>on</a>",
                "go on",
            ),
            (
                "<a href='java&#115;cript:x'>go</a><a href='/local'>here</a>",
                "gohere",
            ),
            (
                "<head><title>No</title></head><style>p > a {}</style><script>if (1<2) {}</script >Yes",
                "Yes",
            ),
            (
                "<table><tr><td>Tea</td><td>£3</td></tr><tr><td>Cup</td><td>&euro;4</td></tr></table>",
                "Tea £3\nCup €4",
            ),
            (
                "5 &lt; 6 &amp;amp; 7 &#x2014; &#8364; &unknown; &#xD800; &",
                "5 < 6 &amp; 7 — € &unknown; &#xD800; &",
            ),
            (
                "a<!-- <p>no</p> -->b <img alt=\"x > y\"> 1 < 2",
                "ab x > y 1 < 2",
            ),
            ("<p title='</p>'>In</p>", "In"),
            (
                "<a href='https://b.test'>https://a.test",
                "https://a.test (https://b.test)",
            ),
            ("&#8238;evil&#0;", "evil"),
            ("", ""),
            ("<p> </p><style>", ""),
        ] {
            assert_eq!(text(html), expected, "{html}");
        }
    }

    #[test]
    fn broken_html_ends_quickly() {
        let many = |part: &str| part.repeat(400_000 / part.len());
        for html in [
            many("<"),
            many("</"),
            many("<a href='"),
            many("<a href=https://a.test>"),
            many("<style>"),
            many("&"),
            many("&#"),
            many("<!--"),
            many("<p a=\""),
            many("<br>x"),
            format!("<img {}>", many("a=b ")),
        ] {
            let start = std::time::Instant::now();
            text(&html);
            assert!(start.elapsed().as_secs() < 5, "{}", &html[..12]);
        }
    }
}
