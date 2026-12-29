"""Fetches the pinned images of tests/real_images.py and tests/search_server.py, side by side.

    python3 -B tools/pull_images.py

tools/test_services.sh runs it beside the earlier tests. The references are the
tests' own, each with its digest. After a failure here a test fetches what is
missing as it does by itself.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from real_images import DOCKER, PROVIDERS, UBUNTU  # noqa: E402


def pull(image):
    try:
        subprocess.run([DOCKER, "pull", "--quiet", image], check=True, stdout=subprocess.DEVNULL, timeout=600)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Not fetched: {image}: {error}", file=sys.stderr)
        return False
    return True


def main(images=None):
    images = [image for _, image in PROVIDERS] + [UBUNTU] if images is None else images
    if not images or not all(re.fullmatch(r"[a-z0-9./-]+@sha256:[0-9a-f]{64}", image) for image in images):
        raise ValueError("Expected images pinned by their digest")
    with ThreadPoolExecutor(max_workers=len(images)) as pool:
        return 0 if all(list(pool.map(pull, images))) else 1


if __name__ == "__main__":
    sys.exit(main())
