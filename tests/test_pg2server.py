"""The short server wait: what it writes to Engine.ini and takes out again."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nbapg import pg2server  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def main() -> int:
    head = "[/Script/KrakenInterface.KrakenConfig]"
    core = "[Core.System]\r\nPaths=../../../Engine/Content\r\nPaths=%GAMEDIR%Content\r\n"
    cases = {
        "empty": b"", "as PG2 leaves it": (core + "\r\n\r\n").encode(),
        "no last line break": core.rstrip().encode(),
        "unix line ends": core.replace("\r\n", "\n").encode(),
        "UTF-16": b"\xff\xfe" + core.encode("utf-16-le"),
        "UTF-8 with BOM": b"\xef\xbb\xbf" + core.encode(),
        "section with another key": (core + head + "\r\n_ServerZone=EU\r\n[Z]\r\na=1\r\n").encode()}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Config" / "Engine.ini"
        for name, old in cases.items():
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(old)
            on = pg2server.set_quick(True, path) and pg2server.is_quick(path)
            again = pg2server.set_quick(True, path)
            off = pg2server.set_quick(False, path) and not pg2server.is_quick(path)
            now = path.read_bytes() if path.exists() else b""
            same = now == old or now == old + b"\r\n"       # a last line may gain its break
            check(f"{name}: on, still on, off", on and not again and off and same, now)
        path.unlink(missing_ok=True)
        check("no file yet: off", not pg2server.is_quick(path))
        check("no file yet: on makes it", pg2server.set_quick(True, path) and path.is_file())
        check("off removes a file that held nothing else",
              pg2server.set_quick(False, path) and not path.exists())
    theirs = f"{head}\r\n_RequestTimeoutSeconds=30\r\n".encode()
    check("another value is replaced, not doubled",
          pg2server.merge(theirs, True).count(b"_RequestTimeoutSeconds") == 1)
    check("turning it off leaves a value that is not ours",
          pg2server.merge(theirs, False) == theirs)
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
