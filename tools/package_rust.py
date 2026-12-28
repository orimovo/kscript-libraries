"""Install the pinned native compiler for the package CLI, without CI cross-targets."""
import os
from pathlib import Path
import re
import subprocess
import tomllib


def setup(pin, output):
    if not pin.exists():
        return  # Older custom compiler checkouts rely on rustup's default.
    toolchain = tomllib.loads(pin.read_text(encoding="utf-8"))["toolchain"]
    channel = toolchain.get("channel", "")
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", channel):
        return  # Let rustup resolve nonstandard checkouts as before.
    subprocess.run(["rustup", "toolchain", "install", channel, "--profile", "minimal",
                    "--no-self-update"], check=True)
    with output.open("a", encoding="utf-8") as stream:
        print(f"RUSTUP_TOOLCHAIN={channel}", file=stream)


if __name__ == "__main__":
    setup(Path("toolchain/rust-toolchain.toml"), Path(os.environ["GITHUB_ENV"]))
