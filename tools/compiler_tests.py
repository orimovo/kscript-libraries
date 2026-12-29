"""Start the long MCP resource scan alongside the other compiler tests."""
import shutil
import subprocess
import sys
import tempfile


SCAN = "mcp::server::every_listed_resource_can_be_read"


def run(command):
    start = command.index("--") + 1
    # Libtest includes and skips by substring. Every scan match also matches
    # mcp::, so even newly added names run on exactly one side.
    if "mcp::" not in command[start:]:
        raise ValueError("Expected the MCP tests in the compiler suite")
    # Cargo locks the build directory while compiling. Both invocations use
    # the same executable. Keep each harness's per-test records on whole lines.
    with tempfile.TemporaryFile() as log:
        with subprocess.Popen([*command[:start], SCAN], stdout=log, stderr=subprocess.STDOUT) as scan:
            rest = subprocess.run([*command, "--skip", SCAN])
        log.seek(0)
        shutil.copyfileobj(log, sys.stdout.buffer)
    return rest.returncode or scan.returncode


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
