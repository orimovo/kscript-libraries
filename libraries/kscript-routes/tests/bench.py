"""Compare generated handlers with direct calls on loopback. Use an optimized host CLI."""

import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from plans import PACKAGE, HOST, listening, send, verify


def source(scoped):
    lines = ['import "kscript/routes" as routes', 'fn dispatch(): bool {']
    if scoped:
        lines.append('    return routes {')
        for i in range(32):
            lines.append(f'        get(path: "/{i}") {{ return "hit{i}" }}')
        lines.append('    }')
    else:
        lines.append('    var state = routes.block()')
        for i in range(32):
            lines.append(f'    state = routes.get(state, "/{i}")')
            lines.append(f'    if routes.matches(state) {{ return routes.handle(state, "hit{i}") }}')
        lines.append('    return routes.finish(state)')
    return "\n".join([*lines, "}", "dispatch()", ""])


def benchmark(cli, root):
    deps = {}
    for slug in ("routes", "http", "middleware", "policy", "router", "web", "query", "component", "view", "html"):
        package = PACKAGE.parent / ("kscript-" + slug)
        shutil.copytree(package, root / package.name)
        deps["kscript/" + slug] = {"path": package.name}
    deps["kscript/routes"]["listen"] = True
    (root / "kscript.json").write_text(json.dumps({"schemaVersion": 1, "dependencies": deps}))
    os.environ.update(KSCRIPT_HOME=str(root / "config"), KSCRIPT_ENV="prod")
    for scoped in (False, True):
        site = root / ("block" if scoped else "direct")
        (root / "main.kscript").write_text(source(scoped))
        for args in (["lock", "main.kscript"], ["build", "main.kscript", "--out", site, "--locked"]):
            proc = subprocess.run([cli, *args], cwd=root, capture_output=True, timeout=120)
            if proc.returncode:
                raise RuntimeError(proc.stdout, proc.stderr)
        print("block" if scoped else "direct", site.stat().st_size, "bytes")
        for backend, command in [
            ("vm", [cli, "serve", "--port", "0", "--locked"]),
            ("native", [site, "--serve", "--listen", "127.0.0.1:0"]),
        ]:
            with listening(command, root) as (server, address):
                for i in (0, 31):
                    request = f"GET /{i} HTTP/1.1\r\n".encode() + HOST + b"\r\n"
                    samples = []
                    for _ in range(1050):
                        start = time.perf_counter_ns()
                        data = send(address, request)
                        samples.append((time.perf_counter_ns() - start) / 1000)
                        verify(data, 200, f"hit{i}".encode())
                    rss = Path(f"/proc/{server.pid}/status").read_text().split("VmHWM:")[1].splitlines()[0]
                    print(backend, i, "median us", round(statistics.median(samples[50:]), 2),
                          "peak RSS", rss.strip(), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        benchmark(Path(sys.argv[1]).resolve(strict=True), Path(tmp).resolve())
