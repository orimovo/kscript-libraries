"""Trial plan from service jobs of Actions run 52124000496."""
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).parent
PARTS = ["deaths", "generators", "queues", "rest"]
SHARDS = 6


def plan():
    costs = {}
    groups = {}
    for line in (ROOT / "times.txt").read_text().splitlines():
        seconds, name = line.split(" ", 1)
        if name in groups:
            raise ValueError(name)
        group = "images" if name.split()[0] in ("tests/real_images.py", "tests/search_server.py") else name
        costs[group] = costs.get(group, 0) + max(int(seconds), 1)
        groups[name] = group
    loads = [0] * SHARDS
    assignments = {}
    for group in sorted(costs, key=lambda x: (-costs[x], x)):
        index = loads.index(min(loads))
        assignments[group] = str(index + 1)
        loads[index] += costs[group]
    return {name: assignments[group] for name, group in groups.items()}


def verify():
    assignments = plan()
    expected = Counter(assignments.keys())
    for mode in ["current", "weighted", "warm"]:
        seen = Counter()
        for shard in PARTS if mode == "current" else map(str, range(1, SHARDS + 1)):
            file = Path(f"results/report-{mode}-{shard}/tests.tsv")
            rows = file.read_text().splitlines()
            if not rows:
                raise SystemExit(f"Empty result: {file}")
            for row in rows:
                result, elapsed, name = row.split("\t")
                if result != "pass" or not elapsed.isdecimal():
                    raise SystemExit(f"Failed: {row}")
                if mode != "current" and assignments.get(name, "1") != shard:
                    raise SystemExit(f"Wrong assignment: {name}")
                seen[name] += 1
        if mode == "current":
            if expected - seen or any(n != 1 for n in seen.values()):
                raise SystemExit(f"Control inventory changed: {expected - seen}")
            expected = seen
        if seen != expected:
            raise SystemExit(f"{mode}: missing {expected - seen}, extra {seen - expected}")
        print(mode, sum(seen.values()), "service invocations passed, inventory identical")


if __name__ == "__main__":
    if sys.argv[1] == "verify":
        verify()
    else:
        for name, shard in plan().items():
            print(shard, name, sep="\t")
