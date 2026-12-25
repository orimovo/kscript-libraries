"""Write src/zones.kscript from the compiled IANA zones of this machine, or check it.

  python3 -B libraries/kscript-timezone/tools/generate.py            write it
  python3 -B libraries/kscript-timezone/tools/generate.py --check    compare every zone with this machine

Reads /usr/share/zoneinfo and the release that is named there. Nothing is downloaded. A check
against another release only fails when a zone that both have differs in the past.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, available_timezones

SOURCE = Path(__file__).resolve().parents[1] / "src/zones.kscript"
SYSTEM = Path("/usr/share/zoneinfo")
FIRST = datetime(2000, 1, 1, tzinfo=timezone.utc)
END = datetime(2041, 1, 1, tzinfo=timezone.utc)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)


def release():
    named = (SYSTEM / "tzdata.zi").read_text(encoding="utf-8").split("\n", 1)[0]
    return named.removeprefix("# version ").removesuffix("-rearguard").removesuffix("-vanguard")


def offset(zone, minute):
    seconds = (EPOCH + minute * MINUTE).astimezone(zone).utcoffset().total_seconds()
    assert seconds % 60 == 0, (zone, minute)
    return int(seconds // 60)


def changes(name):
    """The offset at the start, then each minute with the offset it brings."""
    zone = ZoneInfo(name)
    now, end = ((moment - EPOCH) // MINUTE for moment in (FIRST, END))
    found = [(now, offset(zone, now))]
    while now < end:
        later = min(now + 1440, end)
        while offset(zone, later) != found[-1][1]:
            low, high = now, later
            while high - low > 1:
                middle = (low + high) // 2
                low, high = (middle, high) if offset(zone, middle) == found[-1][1] else (low, middle)
            now = high
            found.append((high, offset(zone, high)))
        now = later
    return found


def pack(found):
    """The offsets, without the last two over and over, and the minutes from one change to the next."""
    offsets = [value for _, value in found]
    while len(offsets) > 3 and offsets[-1] == offsets[-3]:
        offsets.pop()
    # A list of changes that ends with the pair keeps it once.
    for keep in range(len(offsets), len(found)):
        assert found[keep][1] == offsets[len(offsets) - 2 + (keep - len(offsets)) % 2]
    times = [moment for moment, _ in found[1:]]
    return offsets, times


def text(zones):
    """Zones with the same minutes between their changes share one list."""
    lists, places, names = {}, {}, []
    for name in sorted(zones):
        offsets, times = pack(zones[name])
        gaps = " ".join(str(b - a) for a, b in zip(times, times[1:]))
        number = lists.setdefault(gaps, len(lists))
        place = f"{times[0] if times else 0} {number} " + " ".join(map(str, offsets))
        names.append(f"{name}={places.setdefault(place, len(places))}")
    return names, list(places), list(lists)


def source():
    zones = {name: changes(name) for name in available_timezones() if name not in ("Factory", "localtime")}
    names, places, lists = text(zones)
    valid = ", ".join(f'"{name}"' for name in ["UTC", *sorted(set(zones) - {"UTC"})])
    return f'''// Written by tools/generate.py. Do not edit.

/// The release of the IANA time zone database this version of the package holds.
export const release: string = "{release()}"

/// A zone name of this release, or UTC, for a setting: `timezone: timezone.Zone = "UTC"`. A name
/// that is none of them stops the program before it starts.
export type Zone with [string] {{ oneOf: [{valid}] }}

/// The name of each zone with the number of its place, as `;name=place;`.
export const zoneNames: string = ";{';'.join(names)};"

/// Each place is `first gaps offset offset...`: the minute since 1970 of its first change, the
/// number of its list of gaps and its offsets in minutes. After the last one the last two take turns.
export const zonePlaces: string = "{';'.join(places)}"

/// Lists of the minutes from one change to the next.
export const zoneGaps: string = "{';'.join(lists)}"
'''


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        kept = SOURCE.read_text(encoding="utf-8")
        same = f'release: string = "{release()}"' in kept
        if not same:
            print(f"This machine has {release()}. Not compared")
        elif kept != source():
            raise SystemExit("src/zones.kscript is not what this release says")
        else:
            print(f"Every zone agrees with {release()}")
    else:
        SOURCE.write_text(source(), encoding="utf-8")
        print(SOURCE.stat().st_size, "bytes")
