#!/usr/bin/env python3
"""Publish a static HTML app to https://<name>.<domain> via the Caddy WebDAV endpoint.

Usage: publish_app.py <name> <dir|file> [target]
       publish_app.py <name> foo.html            -> served as foo.html
       publish_app.py <name> foo.html index.html -> served as index.html (bare URL)
Env:   PUBLISH_URL   base URL of the upload endpoint, e.g. https://publish.ai.example.com
       PUBLISH_USER / PUBLISH_PASS   basic-auth credentials

A single file keeps its own name unless a target name is given (the site root only
serves index.html, so name it that if the app should open at the bare URL). Hidden
files and directories (.env, .git, .DS_Store, ...) are skipped, because the app host
is world-readable. Symlinks are skipped too, so nothing outside the published tree
gets uploaded. Re-running replaces files; stale files from earlier publishes are
not deleted. Standard library only.
"""
import argparse
import base64
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")


def die(msg):
    sys.exit(f"error: {msg}")


def warn(msg):
    print(f"warning: {msg}", file=sys.stderr)


def is_under(path, base):
    """True if path's real location (symlinks resolved) is base or inside it."""
    real = os.path.realpath(path)
    return real == base or real.startswith(base + os.sep)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Publish a static HTML app to https://<name>.<domain> via the Caddy WebDAV endpoint.",
        epilog="env: PUBLISH_URL, PUBLISH_USER, PUBLISH_PASS (basic-auth upload endpoint)",
    )
    parser.add_argument("name", help="app name: a-z, 0-9, '-'; max 40 chars")
    parser.add_argument("src", help="directory to publish, or a single file")
    parser.add_argument(
        "target",
        nargs="?",
        help="file name on the server when src is a single file (default: its own name)",
    )
    args = parser.parse_args(argv)

    if not NAME_RE.match(args.name):
        parser.error(f"invalid name '{args.name}' (a-z, 0-9, -; max 40)")
    if args.name == "publish":
        parser.error("'publish' is reserved")
    if not os.path.exists(args.src):
        parser.error(f"no such file or directory: '{args.src}'")

    if args.target is not None:
        if not os.path.isfile(args.src):
            parser.error("target name is only allowed when src is a single file")
        if not args.target or "/" in args.target or args.target.startswith("."):
            parser.error(f"invalid target name '{args.target}'")
    return args


class Uploader:
    """Sends WebDAV requests to the upload endpoint with basic auth."""

    def __init__(self, base, user, password):
        self.base = base
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.auth = f"Basic {token}"

    def request(self, method, rel, data=None, ok=(200, 201, 204)):
        url = f"{self.base}/{urllib.parse.quote(rel)}"
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", self.auth)
        try:
            with urllib.request.urlopen(req) as resp:
                code = resp.status
        except urllib.error.HTTPError as e:
            code = e.code
        except urllib.error.URLError as e:
            die(f"{method} {rel}: {e.reason}")
        if code not in ok:
            die(f"{method} {rel} failed: HTTP {code}")

    def mkcol(self, rel):  # 405 = already exists
        self.request("MKCOL", rel.rstrip("/") + "/", ok=(201, 405))

    def put_file(self, rel, path):
        with open(path, "rb") as f:
            data = f.read()
        self.request("PUT", rel, data=data)
        print(f"uploaded {rel} ({len(data)} bytes)")


def uploader_from_env():
    try:
        base = os.environ["PUBLISH_URL"].rstrip("/")
        user, password = os.environ["PUBLISH_USER"], os.environ["PUBLISH_PASS"]
    except KeyError as e:
        die(f"set {e.args[0]} (PUBLISH_URL, PUBLISH_USER, PUBLISH_PASS)")
    if "//publish." not in base:  # the app URL is derived by swapping this prefix
        die(f"PUBLISH_URL must look like https://publish.<domain>, got '{base}'")
    return Uploader(base, user, password)


def app_url(base, name):
    """https://publish.ai.example.com -> https://<name>.ai.example.com"""
    return base.replace("//publish.", f"//{name}.", 1)


def publish_file(up, name, src, target):
    """Upload one file. Returns the path suffix for the printed URL ("" for index.html)."""
    if os.path.basename(src).startswith("."):
        die(f"refusing to publish hidden file '{os.path.basename(src)}'")
    if os.path.islink(src):
        die(f"refusing to publish symlink '{src}' (publish the target file directly)")
    fname = target or os.path.basename(src)
    up.mkcol(name)
    up.put_file(f"{name}/{fname}", src)
    return "" if fname == "index.html" else urllib.parse.quote(fname)


def keep_subdirs(root, dirs):
    """Filter a walk's subdirectory list: drop hidden ones, skip (and warn about) symlinks."""
    kept = []
    for d in sorted(dirs):
        path = os.path.join(root, d)
        if d.startswith("."):
            continue
        if os.path.islink(path):
            warn(f"skipping symlink '{path}'")
            continue
        kept.append(d)
    return kept


def remote_dir(name, src, root):
    """Server path for a local directory inside the tree being published."""
    rel = os.path.relpath(root, src).replace(os.sep, "/")
    return name if rel == "." else f"{name}/{rel}"


def publish_dir(up, name, src):
    """Upload every visible, non-symlink file under src. Returns "" (the root index is the page)."""
    up.mkcol(name)
    real_src = os.path.realpath(src)

    def walk_error(err):
        warn(f"cannot read '{err.filename}': {err.strerror}")

    for root, dirs, files in os.walk(src, onerror=walk_error):
        dirs[:] = keep_subdirs(root, dirs)
        prefix = remote_dir(name, src, root)
        if prefix != name:
            up.mkcol(prefix)
        for f in sorted(files):
            if f.startswith("."):
                continue
            path = os.path.join(root, f)
            if os.path.islink(path) or not is_under(path, real_src):
                warn(f"skipping symlink or outside-tree file '{path}'")
                continue
            up.put_file(f"{prefix}/{f}", path)
    return ""


def main():
    args = parse_args()
    up = uploader_from_env()
    if os.path.isfile(args.src):
        page = publish_file(up, args.name, args.src, args.target)
    else:
        page = publish_dir(up, args.name, args.src)
    url = app_url(up.base, args.name)
    print(f"{url}/{page}" if page else url)


if __name__ == "__main__":
    main()
