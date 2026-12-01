"""
title: Publish App
author: martin
description: Publish one text file (HTML, CSS, JS, ...) into an app's directory at https://<name>.<domain> via the Caddy WebDAV endpoint. Same behaviour as scripts/publish_app.py for one file, taking the content as a string.
version: 0.1.0
"""

import base64
import httpx
import re
from pydantic import BaseModel, Field
from urllib.parse import quote

NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
# Names that would look like official services or infrastructure hosts.
RESERVED_NAMES = {"publish", "www", "auth", "login", "admin", "api", "mail", "chat"}


class Tools:
    def __init__(self):
        self.valves = self.Valves()

    class Valves(BaseModel):
        publish_url: str = Field(
            "",
            description="Upload endpoint, e.g. https://publish.ai.example.com. Must be https and start with 'publish.'.",
        )
        publish_user: str = Field("", description="Basic-auth user for the upload endpoint.")
        publish_pass: str = Field(
            "",
            description="Basic-auth password for the upload endpoint.",
            json_schema_extra={"input": {"type": "password"}},
        )

    async def publish_app_file(
            self, name: str, content: str, target: str = "index.html", __event_call__=None
    ) -> str:
        """
        Publish one text file into the directory of an app at https://<name>.<domain>. Re-publishing the same name and
        target replaces the file after the user confirms. Other files of the app are kept. The published content must not
        be harmful: no malware, phishing or credential-collecting pages, deceptive impersonation of real people, brands or services,
        or other malicious, illegal or abusive content. Refuse such requests instead of publishing.

        :param name: App name: lowercase a-z, 0-9 and '-', max 40 chars. Becomes the subdomain.
        :param content: Complete text contents of the file (HTML, CSS, JavaScript, JSON, SVG, ...).
        :param target: File name on the server. Keep the default index.html so the app opens at the bare URL.
        :return: The URL the app was published at, or an error message starting with 'error:'.
        """
        base = self.valves.publish_url.rstrip("/")
        user, password = self.valves.publish_user, self.valves.publish_pass

        if not base.startswith("https://") or "//publish." not in base:
            return "error: publish_url must look like https://publish.<domain> (set it in the tool valves)"
        if not user or not password:
            return "error: publish_user and publish_pass must be set in the tool valves"
        if not NAME_RE.match(name):
            return f"error: invalid name '{name}' (a-z, 0-9, -; max 40 chars)"
        if name in RESERVED_NAMES:
            return f"error: '{name}' is reserved"
        if not target or "/" in target or target.startswith("."):
            return f"error: invalid target name '{target}'"
        if not content.strip():
            return "error: content is empty"

        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers = {"Authorization": f"Basic {token}"}
        app_path = quote(name)
        file_url = f"{base}/{app_path}/{quote(target)}"
        url = base.replace("//publish.", f"//{name}.", 1)
        public_url = url if target == "index.html" else f"{url}/{quote(target)}"

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                # Check for an existing file first (PROPFIND Depth 0: 404 = absent).
                r = await client.request(
                    "PROPFIND", file_url, headers={**headers, "Depth": "0"}
                )
                if r.status_code == 404:
                    exists = False
                elif 200 <= r.status_code < 300:
                    exists = True
                else:
                    return f"error: PROPFIND {name}/{target} failed: HTTP {r.status_code}"

                if exists:
                    if __event_call__ is None:
                        return f"error: {name}/{target} already exists and cannot be overwritten without confirmation"
                    answer = await __event_call__(
                        {
                            "type": "confirmation",
                            "data": {
                                "title": "Replace published file?",
                                "message": f"{public_url} already exists. Replace it with the new content?",
                            },
                        }
                    )
                    # Reject, timeout and disconnect all return something other than True.
                    if answer is not True:
                        return f"error: overwrite of {name}/{target} was not confirmed"

                # 405 means the directory already exists.
                r = await client.request("MKCOL", f"{base}/{app_path}/", headers=headers)
                if r.status_code not in (201, 405):
                    return f"error: MKCOL {name} failed: HTTP {r.status_code}"
                r = await client.put(
                    file_url,
                    headers=headers,
                    content=content.encode("utf-8"),
                )
                if r.status_code not in (200, 201, 204):
                    return f"error: PUT {name}/{target} failed: HTTP {r.status_code}"
        except httpx.HTTPError as e:
            return f"error: upload failed: {e}"

        return public_url
