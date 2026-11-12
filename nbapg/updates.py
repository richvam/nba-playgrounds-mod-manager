"""Is a newer release on GitHub?

One unauthenticated request to the public releases API, with a short timeout
and no data about the user sent. Any failure means "don't know", never an error
on screen. Set NBAPG_NO_UPDATE_CHECK=1 to turn it off.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from . import __version__

REPO = "richvam/nba-playgrounds-mod-manager"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3); anything unparsable -> ()."""
    match = re.match(r"^\s*v?(\d+(?:\.\d+)*)", text or "")
    return tuple(int(p) for p in match.group(1).split(".")) if match else ()


def is_newer(remote: str, local: str = __version__) -> bool:
    r, l = parse_version(remote), parse_version(local)
    return bool(r) and bool(l) and r > l


def check(timeout: float = 4.0) -> dict | None:
    """{'version', 'url', 'newer'} for the latest release, or None."""
    if os.environ.get("NBAPG_NO_UPDATE_CHECK"):
        return None
    request = urllib.request.Request(LATEST_URL, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "nbapg-mod-manager"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            blob = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    tag = str(blob.get("tag_name", ""))
    return {"version": tag.lstrip("v"), "url": blob.get("html_url") or RELEASES_PAGE,
            "newer": is_newer(tag)}
