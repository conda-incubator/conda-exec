"""Download scripts that are given as a URL."""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from conda.base.context import context
from conda.exceptions import OfflineError
from conda.gateways.connection.session import get_session

from .exceptions import RemoteScriptError
from .script import MAX_SCRIPT_SIZE

if TYPE_CHECKING:
    from pathlib import Path


def download_script(url: str, directory: Path) -> Path:
    """Download a script to a directory and return its path."""
    if not url.lower().startswith("https://"):
        raise RemoteScriptError("only https is supported")

    content = bytearray()
    try:
        session = get_session(url)
        timeout = context.remote_connect_timeout_secs, context.remote_read_timeout_secs
        with session.get(
            url, stream=True, proxies=session.proxies, timeout=timeout
        ) as response:
            if not response.ok:
                raise RemoteScriptError(f"HTTP status {response.status_code}")
            hops = [*response.history, response]
            if not all(hop.url.lower().startswith("https://") for hop in hops):
                raise RemoteScriptError("it redirects to a URL without https")
            if response.headers.get("Content-Type", "").startswith("text/html"):
                raise RemoteScriptError(
                    "it's a web page", ["use the link to the raw file"]
                )
            for chunk in response.iter_content(64 * 1024):
                content += chunk
                if len(content) > MAX_SCRIPT_SIZE:
                    raise RemoteScriptError("the file is too large")

        # Keep the name, because the extension can tell which language it is.
        name = re.sub(r"[^\w.-]", "_", PurePosixPath(urlsplit(url).path).name)
        path = directory / (name.strip(".") or "script")
        path.write_bytes(content)
    # All errors of requests are OSErrors or ValueErrors. Their messages can have
    # URLs with tokens, which conda or a redirect added.
    except (OfflineError, OSError, ValueError) as exc:
        raise RemoteScriptError(type(exc).__name__) from exc
    return path
