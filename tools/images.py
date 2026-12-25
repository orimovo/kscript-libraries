#!/usr/bin/env python3
"""The images that `provide(postgres)` of kscript/run starts, each with its digest.

  --check          form only, without the network
  --check --online each digest is still there, for both platforms
  --renew          the newest version of the same line, with today's date

It asks the registry for tags and manifests. It never downloads an image.
"""

import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.request

FILE = Path(__file__).resolve().parents[1] / "libraries/kscript-run/src/images.kscript"
PLATFORMS = {("linux", "amd64"), ("linux", "arm64")}
OLD = 60
MOST = 4 << 20
INDEX = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"
# One line of versions for each provider. Another line can need another data
# folder, so a person changes it here.
LINES = {
    "mySql": ("library/mysql", r"8\.4\.\d+"),
    "mariaDb": ("library/mariadb", r"11\.8\.\d+"),
    "postgres": ("library/postgres", r"17\.\d+-alpine"),
    "redis": ("library/redis", r"8\.\d+\.\d+-alpine"),
    "valkey": ("valkey/valkey", r"9\.\d+\.\d+-alpine"),
    "mailpit": ("axllent/mailpit", r"v1\.\d+\.\d+"),
    "rustFs": ("rustfs/rustfs", r"1\.\d+\.\d+"),
    # Its data opens only in the version that wrote it, apart from the last number.
    "meilisearch": ("getmeili/meilisearch", r"v1\.60\.\d+"),
}
ROW = re.compile(
    r'/// (?P<version>[A-Za-z0-9.-]+), read on (?P<read>\d{4}-\d{2}-\d{2})\.\n'
    r'export const (?P<name>[A-Za-z]+)Image: string = "docker\.io/(?P<image>[a-z0-9/-]+)@(?P<digest>sha256:[0-9a-f]{64})"\n')
HEAD = """// The image that `provide` starts for each provider, pinned by its digest.
// `tools/images.py --renew` writes this file.

"""


class Refused(Exception):
    pass


def read(text):
    """The rows of the table. Every character of the file has to be a part of it."""
    body = text.removeprefix(HEAD)
    if body == text:
        raise Refused("The table does not have its form. Run --renew")
    rows, at = {}, 0
    for row in ROW.finditer(body):
        if row.start() != at or row["name"] in rows:
            raise Refused(f"The table is broken before {row['name']}")
        rows[row["name"]], at = row.groupdict(), row.end()
    if body[at:]:
        raise Refused("The table has a line that is no image")
    return rows


def write(rows):
    return HEAD + "".join(f'/// {r["version"]}, read on {r["read"]}.\n'
                          f'export const {name}Image: string = "docker.io/{r["image"]}@{r["digest"]}"\n'
                          for name, r in rows.items())


def check(rows, today):
    if list(rows) != list(LINES):
        raise Refused("The table has other providers than tools/images.py")
    for name, row in rows.items():
        image, line = LINES[name]
        if row["image"] != image or not re.fullmatch(line, row["version"]):
            raise Refused(f"{name} left its line of versions")
        try:
            read_on = datetime.date.fromisoformat(row["read"])
        except ValueError:
            raise Refused(f"{name} has no date") from None
        if read_on > today:
            raise Refused(f"{name} was read in the future")


def old(rows, today):
    limit = today - datetime.timedelta(days=OLD)
    return [name for name, row in rows.items() if datetime.date.fromisoformat(row["read"]) < limit]


class Registry:
    """Docker Hub, without an account."""

    def __init__(self, auth="https://auth.docker.io", home="https://registry-1.docker.io"):
        self.auth, self.home, self.tokens = auth, home, {}

    def ask(self, url, headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as answer:
                body = answer.read(MOST + 1)
                if len(body) > MOST:
                    raise Refused("The registry sent too much")
                return body, answer.headers
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None, {}
            raise Refused(f"The registry answered {error.code}") from None
        except OSError:
            raise Refused("The registry did not answer") from None

    def get(self, image, path, accept="application/json"):
        if image not in self.tokens:
            url = f"{self.auth}/token?service=registry.docker.io&scope=repository:{image}:pull"
            token = self.parsed(self.ask(url, {})[0]).get("token")
            if not token or not isinstance(token, str):
                raise Refused("The registry gave no access")
            self.tokens[image] = token
        return self.ask(self.home + path, {"Authorization": "Bearer " + self.tokens[image], "Accept": accept})

    @staticmethod
    def parsed(body):
        try:
            answer = json.loads(body or b"{}")
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise Refused("The registry sent something else than an object")
        return answer

    def newest(self, image, line):
        path, found = f"/v2/{image}/tags/list?n=1000", []
        for _ in range(100):
            body, headers = self.get(image, path)
            tags = self.parsed(body).get("tags") or []
            found += [tag for tag in tags if isinstance(tag, str) and re.fullmatch(line, tag)]
            following = re.match(r"<(/v2/[^>]+)>", headers.get("Link") or "")
            if not following:
                break
            path = following[1]
        if not found:
            raise Refused(f"There is no version of {image} in this line")
        return max(found, key=lambda tag: [int(number) for number in re.findall(r"\d+", tag)])

    def digest(self, image, reference):
        """The digest of an index with both platforms. None: it is not there."""
        body, headers = self.get(image, f"/v2/{image}/manifests/{reference}", INDEX)
        if body is None:
            return None
        # Docker compares the sum of the content, so the header alone proves nothing.
        digest = "sha256:" + sha256(body).hexdigest()
        if headers.get("Docker-Content-Digest", digest) != digest or reference.startswith("sha256:") and reference != digest:
            raise Refused(f"{image} {reference} has another content than its digest")
        listed = self.parsed(body).get("manifests")
        platforms = [m.get("platform") for m in listed if isinstance(m, dict)] if isinstance(listed, list) else []
        there = {(str(p.get("os")), str(p.get("architecture"))) for p in platforms if isinstance(p, dict)}
        if not PLATFORMS <= there:
            raise Refused(f"{image} {reference} is not an image for linux/amd64 and linux/arm64")
        return digest


def renew(registry, today):
    """All rows or none: a registry that stops halfway leaves the table as it was."""
    rows = {}
    for name, (image, line) in LINES.items():
        version = registry.newest(image, line)
        digest = registry.digest(image, version)
        if digest is None:
            raise Refused(f"{image} {version} is gone")
        rows[name] = {"image": image, "version": version, "read": today.isoformat(), "digest": digest}
    return rows


def online(registry, rows):
    for row in rows.values():
        if registry.digest(row["image"], row["digest"]) != row["digest"]:
            raise Refused(f"{row['image']} {row['version']} is no longer in the registry. Run --renew")


def main(arguments, registry=None, file=FILE, today=None):
    today = today or datetime.date.today()
    registry = registry or Registry()
    if arguments == ["--renew"]:
        rows = renew(registry, today)
        check(rows, today)
        file.write_text(write(rows))
    elif arguments in (["--check"], ["--check", "--online"]):
        rows = read(file.read_text())
        check(rows, today)
        if write(rows) != file.read_text():
            raise Refused("The table does not have its form. Run --renew")
        if "--online" in arguments:
            online(registry, rows)
        for name in old(rows, today):
            print(f"::warning::The image of {name} was read more than {OLD} days ago. Run tools/images.py --renew")
    else:
        raise Refused(__doc__.strip())
    print(f"{len(rows)} images")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Refused as problem:
        sys.exit(str(problem))
