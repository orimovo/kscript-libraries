"""Balance the live Windows command list using timings from run 52163088701."""
from pathlib import Path
import json
import sys

WORKERS = 4


def plan(names, times):
    if len(set(names)) != len(names) or len(names) < WORKERS:
        raise ValueError("Incomplete or duplicate package list")
    groups = [[] for _ in range(WORKERS)]
    loads = [0] * WORKERS
    for name in sorted(names, key=lambda item: (-times.get(item, 1), item)):
        worker = loads.index(min(loads))
        groups[worker].append(name)
        loads[worker] += max(1, times.get(name, 1))
    return groups


def verify(expected, receipts):
    observed = [line.split("\t", 1)[1] for line in receipts]
    if sorted(observed) != sorted(expected):
        raise ValueError("Windows package results differ from the assignment")


if __name__ == "__main__":
    mode, index = sys.argv[1:]
    if not 0 <= int(index) < WORKERS:
        raise ValueError("Invalid worker")
    root = Path(".windows-packages")
    groups = plan((root / "inventory.txt").read_text().splitlines(),
                  json.loads(Path(".scurry/windows.json").read_text()))
    selected = groups[int(index)]
    if mode == "plan":
        # Git Bash grep reads LF, including on Windows.
        (root / "selected.txt").write_bytes("".join(name + "\n" for name in selected).encode())
    elif mode == "verify":
        verify(selected, (root / "timings.txt").read_text().splitlines())
        print(f"Verified {len(selected)} successful Windows package checks")
    else:
        raise ValueError("Unknown command")
