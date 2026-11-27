#!/usr/bin/env python3
"""Publish a static HTML app to https://<name>.<domain> via the Caddy WebDAV endpoint.

Usage: publish_app.py <name> <dir|file.html>
Env:   PUBLISH_URL   base URL of the upload endpoint, e.g. https://publish.ai.example.com
       PUBLISH_USER / PUBLISH_PASS   basic-auth credentials

A single file keeps its own name (the site root only serves index.html, so name it that
if the app should open at the bare URL). Hidden files and directories (.env, .git,
.DS_Store, ...) are skipped, because the app host is world-readable. Re-running
replaces files; stale files from earlier publishes are not deleted.
Standard library only.
"""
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


def main():
    if len(sys.argv) != 3:
        die("usage: publish_app.py <name> <dir|file.html>")
    name, src = sys.argv[1], sys.argv[2]

    try:
        base = os.environ["PUBLISH_URL"].rstrip("/")
        auth = base64.b64encode(f"{os.environ['PUBLISH_USER']}:{os.environ['PUBLISH_PASS']}".encode()).decode()
    except KeyError as e:
        die(f"set {e.args[0]} (PUBLISH_URL, PUBLISH_USER, PUBLISH_PASS)")

    if not NAME_RE.match(name):
        die(f"invalid name '{name}' (a-z, 0-9, -; max 40)")
    if name == "publish":
        die("'publish' is reserved")

    def request(method, rel, data=None, ok=(200, 201, 204)):
        url = f"{base}/{urllib.parse.quote(rel)}"
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Basic {auth}")
        try:
            with urllib.request.urlopen(req) as resp:
                code = resp.status
        except urllib.error.HTTPError as e:
            code = e.code
        except urllib.error.URLError as e:
            die(f"{method} {rel}: {e.reason}")
        if code not in ok:
            die(f"{method} {rel} failed: HTTP {code}")

    def mkcol(rel):  # 405 = already exists
        request("MKCOL", rel.rstrip("/") + "/", ok=(201, 405))

    def put(rel, path):
        with open(path, "rb") as f:
            request("PUT", rel, data=f.read())

    page = ""  # appended to the printed URL (single file not named index.html)
    if os.path.isfile(src):
        fname = os.path.basename(src)
        if fname.startswith("."):
            die(f"refusing to publish hidden file '{fname}'")
        mkcol(name)
        put(f"{name}/{fname}", src)
        page = "" if fname == "index.html" else urllib.parse.quote(fname)
    elif os.path.isdir(src):
        mkcol(name)
        for root, dirs, files in os.walk(src):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel_root = os.path.relpath(root, src).replace(os.sep, "/")
            prefix = name if rel_root == "." else f"{name}/{rel_root}"
            if rel_root != ".":
                mkcol(prefix)
            for f in sorted(f for f in files if not f.startswith(".")):
                put(f"{prefix}/{f}", os.path.join(root, f))
    else:
        die(f"not a file or directory: {src}")

    # https://publish.ai.example.com -> https://<name>.ai.example.com[/<file>]
    url = base.replace("//publish.", f"//{name}.", 1)
    print(f"{url}/{page}" if page else url)


if __name__ == "__main__":
    main()
