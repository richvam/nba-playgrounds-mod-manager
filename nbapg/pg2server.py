"""Shorten NBA 2K Playgrounds 2's wait for its closed servers.

After the title screen PG2 signs in to its own server. That server is gone and
does not answer. The packaged settings give each try 100 seconds and allow two
more, on top of Windows' own slow connection retries: five minutes of "Please
wait". The game then goes on offline.

All of those limits are read from `Engine.ini`, so the user's own copy of that
file can lower them. Timed from the title screen to the main menu, in game:
over 300 s as shipped, 26 s with only `[HTTP]` lowered, 15 s with the sign-in
limits too, and 10 s with everything in `QUICK`. This is not a mod: it is no
part of the store, of profiles or of Restore everything, and it is written at
once instead of at Save.

PG2 saves `Engine.ini` again as it runs and drops comments, so nothing marks
these lines. They are recognised by section, key and value.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import pg2config

QUICK: dict[str, dict[str, str]] = {
    "/Script/KrakenInterface.KrakenConfig": {
        "_RequestTimeoutSeconds": "1", "_MaxNumRetries": "0", "_RetryTimeoutSeconds": "0"},
    "HTTP": {
        "HttpConnectionTimeout": "1", "HttpTimeout": "1", "HttpReceiveTimeout": "1",
        "HttpSendTimeout": "1"},
    "PGGeoIPInfoManager": {
        "InitialRetrySeconds": "1", "RetryCount": "0", "PingTimeoutSeconds": "1"},
}


def engine_ini() -> Path:
    return pg2config.user_config_path().with_name("Engine.ini")


def _decode(data: bytes) -> tuple[str, str]:
    codec = pg2config._codec(data)
    try:
        return data.decode(codec), codec
    except UnicodeDecodeError as exc:
        raise pg2config.ConfigError(f"Engine.ini is not readable text: {exc}") from exc


def _header(line: str) -> str:
    text = line.strip().lstrip("\ufeff\ufffe\u00ef\u00bb\u00bf")
    return text[1:-1] if text.startswith("[") and text.endswith("]") else ""


def _values(text: str) -> dict[tuple[str, str], str]:
    out, section = {}, ""
    for line in text.splitlines():
        if _header(line):
            section = _header(line)
        elif "=" in line:
            key, _, value = line.partition("=")
            out[section, key.strip()] = value.strip()
    return out


def is_quick(path: Path | None = None) -> bool:
    target = path or engine_ini()
    if not target.is_file():
        return False
    found = _values(_decode(target.read_bytes())[0])
    return all(pg2config._same_setting(found.get((section, key), ""), value)
               for section, keys in QUICK.items() for key, value in keys.items())


def merge(data: bytes, quick: bool) -> bytes:
    """`data` with the short wait put in or taken out; the rest stays as it is."""
    text, codec = _decode(data)
    eol = "\n" if "\n" in text and "\r\n" not in text else "\r\n"
    blocks: list[list[str]] = [[]]
    for line in text.splitlines(keepends=True):
        if _header(line):
            blocks.append([])
        blocks[-1].append(line)
    todo = dict(QUICK) if quick else {}
    for i, lines in enumerate(blocks):
        section = _header(lines[0]) if lines else ""
        if section not in QUICK:
            continue
        kept = []
        for line in lines:
            key, _, value = line.partition("=")
            want = QUICK[section].get(key.strip())
            if want is None or not (quick or pg2config._same_setting(value, want)):
                kept.append(line)
        ours = todo.pop(section, None)
        if ours:
            if not kept[0].endswith(("\n", "\r")):
                kept[0] += eol
            kept[1:1] = [f"{k}={v}{eol}" for k, v in ours.items()]
        elif len(kept) < len(lines) and not "".join(kept[1:]).strip():
            kept = []                       # nothing but our lines was in it
        blocks[i] = kept
    text = "".join("".join(lines) for lines in blocks)
    for section, keys in todo.items():
        if text and not text.endswith(("\n", "\ufeff", "\ufffe")):
            text += eol
        text += f"[{section}]{eol}" + "".join(f"{k}={v}{eol}" for k, v in keys.items())
    return text.encode(codec)


def set_quick(quick: bool, path: Path | None = None) -> bool:
    """Turn the short wait on or off. True if the file changed.

    The game must be closed: it writes this file itself.
    """
    target = path or engine_ini()
    try:
        old = target.read_bytes() if target.is_file() else b""
        new = merge(old, quick)
        if new == old:
            return False
        if not new:
            target.unlink()
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".ini.tmp")
        tmp.write_bytes(new)
        os.replace(tmp, target)
    except OSError as exc:
        raise pg2config.ConfigError(f"could not update {target}: {exc}") from exc
    return True
