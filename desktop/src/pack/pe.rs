//! Gives the program for Windows the name, the version and the icon of an app.
//! They stand in a section of their own at the end, so nothing in it moves.
type Result<T> = std::result::Result<T, String>;

const ICON: u32 = 3;
const ICONS: u32 = 14;
const VERSION: u32 = 16;
/// English, as every program that names no language has it.
const LANGUAGE: u32 = 0x0409;

fn broken() -> String {
    "The window program for Windows is not one that can carry an icon".into()
}

fn u16_at(file: &[u8], at: usize) -> Result<u16> {
    let bytes = file.get(at..at + 2).and_then(|b| b.try_into().ok());
    bytes.map(u16::from_le_bytes).ok_or_else(broken)
}

fn u32_at(file: &[u8], at: usize) -> Result<u32> {
    let bytes = file.get(at..at + 4).and_then(|b| b.try_into().ok());
    bytes.map(u32::from_le_bytes).ok_or_else(broken)
}

struct Resource {
    kind: u32,
    name: u32,
    data: Vec<u8>,
}

/// `sizes` has the icon as PNG pictures, each with its side.
pub fn named(exe: &[u8], name: &str, version: &str, sizes: &[(u32, Vec<u8>)]) -> Result<Vec<u8>> {
    let mut all = vec![];
    let mut group = [0u16, 1, sizes.len() as u16].map(u16::to_le_bytes).concat();
    for (at, (side, data)) in sizes.iter().enumerate() {
        // 256 is written as 0.
        let side = *side as u8;
        group.extend([side, side, 0, 0]);
        group.extend([1u16, 32].map(u16::to_le_bytes).concat());
        group.extend((data.len() as u32).to_le_bytes());
        group.extend((at as u16 + 1).to_le_bytes());
        all.push(Resource {
            kind: ICON,
            name: at as u32 + 1,
            data: data.clone(),
        });
    }
    all.push(Resource {
        kind: ICONS,
        name: 1,
        data: group,
    });
    all.push(Resource {
        kind: VERSION,
        name: 1,
        data: details(name, version),
    });
    with(exe, &all)
}

fn wide(text: &str) -> Vec<u8> {
    let units = text.encode_utf16().chain([0]);
    units.flat_map(u16::to_le_bytes).collect()
}

fn aligned(bytes: &mut Vec<u8>, to: usize) {
    bytes.resize(bytes.len().next_multiple_of(to), 0);
}

/// Length, length of the value, whether it is text, key, value and what is in it.
fn block(key: &str, value: &[u8], length: u16, text: u16, inner: &[Vec<u8>]) -> Vec<u8> {
    let mut out = [0, length, text].map(u16::to_le_bytes).concat();
    out.extend(wide(key));
    aligned(&mut out, 4);
    out.extend(value);
    for child in inner {
        aligned(&mut out, 4);
        out.extend(child);
    }
    let size = out.len() as u16;
    out[..2].copy_from_slice(&size.to_le_bytes());
    out
}

/// What Explorer and the Task Manager show.
fn details(name: &str, version: &str) -> Vec<u8> {
    let mut parts = version
        .split('.')
        .map(|part| part.parse::<u32>().unwrap_or(0));
    let mut next = || parts.next().unwrap_or(0);
    let (high, low) = (next() << 16 | next(), next() << 16);
    let fixed = [
        0xFEEF_04BD,
        0x0001_0000,
        high,
        low,
        high,
        low,
        0x3F,
        0,
        0x0004_0004,
        1,
        0,
        0,
        0u32,
    ];
    let fixed = fixed.map(u32::to_le_bytes).concat();
    let file = format!("{name}.exe");
    let texts = [
        ("CompanyName", name),
        ("FileDescription", name),
        ("FileVersion", version),
        ("InternalName", name),
        ("OriginalFilename", &file),
        ("ProductName", name),
        ("ProductVersion", version),
    ];
    let texts = texts.map(|(key, text)| {
        let value = wide(text);
        block(key, &value, (value.len() / 2) as u16, 1, &[])
    });
    let table = block("040904b0", &[], 0, 1, &texts);
    let strings = block("StringFileInfo", &[], 0, 1, &[table]);
    let language = block("Translation", &[0x09, 0x04, 0xB0, 0x04], 4, 0, &[]);
    let languages = block("VarFileInfo", &[], 0, 1, &[language]);
    block(
        "VS_VERSION_INFO",
        &fixed,
        fixed.len() as u16,
        0,
        &[strings, languages],
    )
}

/// Three levels of directories by kind, name and language, then the data.
fn section(all: &[Resource], base: u32) -> Vec<u8> {
    let mut kinds: Vec<(u32, Vec<&Resource>)> = vec![];
    for one in all {
        match kinds.iter_mut().find(|(kind, _)| *kind == one.kind) {
            Some((_, group)) => group.push(one),
            None => kinds.push((one.kind, vec![one])),
        }
    }
    kinds.sort_by_key(|(kind, _)| *kind);
    let head = |count: usize| {
        let mut out = vec![0; 12];
        out.extend([0, count as u16].map(u16::to_le_bytes).concat());
        out
    };
    const DOWN: u32 = 1 << 31;
    let mut names = 16 + 8 * kinds.len();
    let mut languages = names
        + kinds
            .iter()
            .map(|(_, group)| 16 + 8 * group.len())
            .sum::<usize>();
    let mut entries = languages + 24 * all.len();
    let mut data = entries + 16 * all.len();
    let (mut first, mut second, mut third, mut fourth, mut rest) =
        (head(kinds.len()), vec![], vec![], vec![], vec![]);
    let pair =
        |out: &mut Vec<u8>, a: u32, b: u32| out.extend([a, b].map(u32::to_le_bytes).concat());
    for (kind, group) in &kinds {
        pair(&mut first, *kind, names as u32 | DOWN);
        names += 16 + 8 * group.len();
        second.extend(head(group.len()));
        for one in group {
            pair(&mut second, one.name, languages as u32 | DOWN);
            languages += 24;
            third.extend(head(1));
            pair(&mut third, LANGUAGE, entries as u32);
            entries += 16;
            pair(&mut fourth, base + data as u32, one.data.len() as u32);
            pair(&mut fourth, 0, 0);
            let before = rest.len();
            rest.extend(&one.data);
            aligned(&mut rest, 8);
            data += rest.len() - before;
        }
    }
    [first, second, third, fourth, rest].concat()
}

fn with(exe: &[u8], all: &[Resource]) -> Result<Vec<u8>> {
    let head = u32_at(exe, 0x3C)? as usize;
    let optional = head + 24;
    let known =
        exe.starts_with(b"MZ") && u32_at(exe, head)? == 0x4550 && u16_at(exe, optional)? == 0x20B;
    let directory = |at: usize| optional + 112 + at * 8;
    // One that has resources already would lose them.
    if !known || u32_at(exe, directory(2))? != 0 {
        return Err(broken());
    }
    let count = usize::from(u16_at(exe, head + 6)?);
    let sections = optional + usize::from(u16_at(exe, head + 20)?);
    let (mut raw, mut virt, mut first) = (0, 0, u32_at(exe, optional + 60)?);
    for at in (0..count).map(|at| sections + at * 40) {
        let [size, address, stored, offset] = [8, 12, 16, 20].map(|field| u32_at(exe, at + field));
        let (stored, offset) = (stored?, offset?);
        raw = raw.max(offset.checked_add(stored).ok_or_else(broken)?);
        virt = virt.max(address?.checked_add(size?.max(stored)).ok_or_else(broken)?);
        if offset > 0 {
            first = first.min(offset);
        }
    }
    let new = sections + count * 40;
    if new + 40 > first as usize || raw as usize > exe.len() {
        return Err(broken());
    }
    let (pages, blocks) = (u32_at(exe, optional + 32)?, u32_at(exe, optional + 36)?);
    if pages == 0 || blocks == 0 {
        return Err(broken());
    }
    let (raw, virt) = (raw.next_multiple_of(blocks), virt.next_multiple_of(pages));
    let data = section(all, virt);
    let stored = (data.len() as u32).next_multiple_of(blocks);
    let mut out = exe[..exe.len().min(raw as usize)].to_vec();
    out.resize(raw as usize, 0);
    out.extend(&data);
    out.resize((raw + stored) as usize, 0);
    let mut put = |at: usize, bytes: &[u8]| out[at..at + bytes.len()].copy_from_slice(bytes);
    put(new, b".rsrc\0\0\0");
    // Data that can be read and not changed.
    for (at, number) in [
        (8, data.len() as u32),
        (12, virt),
        (16, stored),
        (20, raw),
        (24, 0),
        (28, 0),
        (32, 0),
        (36, 0x4000_0040),
    ] {
        put(new + at, &number.to_le_bytes());
    }
    put(head + 6, &(count as u16 + 1).to_le_bytes());
    let size = u32_at(exe, optional + 8)? + stored;
    let image = (virt + data.len() as u32).next_multiple_of(pages);
    for (at, number) in [
        (optional + 8, size),
        (optional + 56, image),
        // Windows checks this sum for drivers only.
        (optional + 64, 0),
        (directory(2), virt),
        (directory(2) + 4, data.len() as u32),
        // A signature would no longer hold.
        (directory(4), 0),
        (directory(4) + 4, 0),
    ] {
        put(at, &number.to_le_bytes());
    }
    Ok(out)
}

#[cfg(test)]
pub fn sample() -> Vec<u8> {
    let mut exe = vec![0; 0x600];
    let mut put = |at: usize, bytes: &[u8]| exe[at..at + bytes.len()].copy_from_slice(bytes);
    put(0, b"MZ");
    put(0x3C, &0x80u32.to_le_bytes());
    put(0x80, b"PE\0\0");
    put(0x86, &1u16.to_le_bytes());
    put(0x94, &240u16.to_le_bytes());
    let optional = 0x98;
    put(optional, &0x20Bu16.to_le_bytes());
    for (at, number) in [(32, 0x1000u32), (36, 0x200), (56, 0x2000), (60, 0x400)] {
        put(optional + at, &number.to_le_bytes());
    }
    let section = optional + 240;
    put(section, b".text");
    for (at, number) in [(8, 0x10u32), (12, 0x1000), (16, 0x200), (20, 0x400)] {
        put(section + at, &number.to_le_bytes());
    }
    exe
}

#[test]
fn a_program_gets_one_more_section_and_what_is_broken_is_refused() {
    let sizes = [(16, vec![1, 2, 3]), (256, vec![4])];
    let out = named(&sample(), "Notes", "1.2.3", &sizes).unwrap();
    assert_eq!(u16_at(&out, 0x86).unwrap(), 2);
    let section = 0x98 + 240 + 40;
    let [virt, raw] = [12, 20].map(|at| u32_at(&out, section + at).unwrap());
    assert_eq!((virt, raw), (0x2000, 0x600));
    assert_eq!(u32_at(&out, 0x98 + 112 + 16).unwrap(), virt);
    // Every entry leads to data inside the section.
    let base = raw as usize;
    assert_eq!(u16_at(&out, base + 14).unwrap(), 3);
    let first = u32_at(&out, base + 20).unwrap() as usize & 0x7FFF_FFFF;
    let second = u32_at(&out, base + first + 20).unwrap() as usize & 0x7FFF_FFFF;
    let entry = base + u32_at(&out, base + second + 20).unwrap() as usize;
    let data = (u32_at(&out, entry).unwrap() - virt + raw) as usize;
    assert_eq!(&out[data..data + 3], [1, 2, 3]);
    // One that has an icon, and one that is something else.
    assert!(named(&out, "Notes", "1.2.3", &sizes).is_err());
    for size in [0, 1, 0x40, 0x100, 0x1C0] {
        assert!(named(&sample()[..size], "Notes", "1.2.3", &sizes).is_err());
    }
}
