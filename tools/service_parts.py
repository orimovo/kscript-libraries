"""Place the slowest service checks first on the lightest of six Linux runners."""

from pathlib import Path

WORKERS = 6


def plan(lines):
    costs = {}
    groups = {}
    for line in lines:
        seconds, name = line.split(" ", 1)
        if name in groups:
            raise ValueError(f"Duplicate service timing for {name}")
        # Keep both checks on the runner that downloads Meilisearch.
        group = "images" if name.split()[0] in ("tests/real_images.py", "tests/search_server.py") else name
        costs[group] = costs.get(group, 0) + max(int(seconds), 1)
        groups[name] = group
    loads = [0] * WORKERS
    assignments = {}
    for group in sorted(costs, key=lambda key: (-costs[key], key)):
        index = loads.index(min(loads))
        assignments[group] = index + 1
        loads[index] += costs[group]
    return {name: assignments[group] for name, group in groups.items()}


if __name__ == "__main__":
    # Seconds from run 52124000496. Only test_services.sh selects the checks to run.
    times = Path(__file__).with_name("service_times.txt").read_text(encoding="utf-8")
    for name, worker in plan(times.splitlines()).items():
        print(worker, name)
