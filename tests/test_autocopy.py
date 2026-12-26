"""Automatic progress copies: when one is made, and which are deleted.

Everything written is in a temporary folder; the PG2 part reads the installed
game and a copy of the real save.

    python tests/test_autocopy.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

_REAL = Path(os.environ.get("LOCALAPPDATA", ""))
_TMP = Path(tempfile.mkdtemp(prefix="nbapg_autocopy_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import autocopy, pg2, pg2manager, pg2save, progressfile  # noqa: E402
from nbapg.restorepoints import RestorePoints  # noqa: E402
from pg2_save_copy import copy_save  # noqa: E402

ROOT = pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")
from ui import progress as ui_progress  # noqa: E402

FAILURES: list[str] = []
DAY = 86400
NOON = time.mktime((2026, 3, 1, 12, 0, 0, 0, 0, -1))


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    save, store, out = _TMP / "s.sav", _TMP / "mods", _TMP / "copies"
    points = RestorePoints(_TMP / "points", store, _TMP / "no.ini", lambda: save)
    out.mkdir()
    store.mkdir()
    busy = [False]

    def run(now=NOON, game=progressfile.PG1):
        return autocopy.check(game, points, lambda p: progressfile.write(
            p, game, points, _TMP, {}), lambda: busy[0], now)

    def copies():
        return sorted(out.glob("*.pgsave"))

    print("when")
    save.write_bytes(b"one")
    check("off until a folder is picked", run() is None and not copies())
    autocopy.set_folder(out)
    first = run()
    check("the first copy", first in copies() and progressfile.read(first).save == b"one")
    check("nothing new, no copy", run() is None and len(copies()) == 1)
    os.utime(save, (1, 1))
    check("touched but the same, no copy", run() is None and len(copies()) == 1)
    save.write_bytes(b"two!")
    busy[0] = True
    check("not while the game runs", run() is None)
    busy[0] = False
    second = run()
    check("but after it", second and progressfile.read(second).save == b"two!")
    check("two in one second are two files", second != first and first.is_file())
    (store / "mods.json").write_text("{}")
    check("a change to the mods counts", run(NOON + 60) is not None)

    print("failing")
    save.write_bytes(b"three")
    hidden = out.rename(_TMP / "away")
    try:
        run(NOON + 120)
        check("a missing folder is an error", False)
    except OSError:
        check("a missing folder is an error", autocopy.state("pg1").get("error"))
    check("and is not made", not out.exists())
    hidden.rename(out)
    check("the next try works and clears it", run(NOON + 180)
          and not autocopy.state("pg1").get("error"))

    print("deleting")
    foreign = out / "NBA Playgrounds progress 2020-01-01 00-00-00.pgsave"
    foreign.write_bytes(b"from before the reinstall")
    for i in range(1, 100):
        for hour in (0, 1):
            save.write_bytes(b"day %d %d" % (i, hour))
            run(NOON + i * DAY + hour * 3600)
    made = [r[0] for r in autocopy.state("pg1")["made"]]
    last = NOON + 99 * DAY + 3600
    check("the newest ten are kept", set(made) >= {
        NOON + i * DAY + h * 3600 for i in range(95, 100) for h in (0, 1)})
    check("the last of each of 14 days", set(made) >= {last - i * DAY for i in range(14)})
    months = {time.strftime("%Y-%m", time.localtime(t)) for t in made}
    check("one of every month", len(months) == 4, sorted(months))
    check("and no more", len(made) == 10 + 9 + 2, len(made))    # May 31 is among the days
    check("the list is what is there", len(copies()) == len(made) + 1)
    check("a copy it did not make stays", foreign.is_file())
    before = len(copies())
    autocopy._state_path().unlink()                 # a reinstall
    for i in range(30):
        save.write_bytes(b"fresh %d" % i)
        run(last + DAY + i)
    check("after a reinstall the old ones all stay", len(copies()) == before + 10, len(copies()))

    if ROOT and (_REAL / pg2save.SAVE_DIR / pg2save.SAVE_NAME).is_file():
        print("PG2, not opened in the app")
        autocopy.set_folder(out)
        live = pg2save.default_path()
        live.parent.mkdir(parents=True)
        copy_save(_REAL / pg2save.SAVE_DIR / pg2save.SAVE_NAME, live, keep=40)
        pg2.resolve_pg2_root = lambda *a: ROOT
        pg2manager.game_running = lambda: False
        app = types.SimpleNamespace(manager=None, pg2_view=types.SimpleNamespace(manager=None))
        job = ui_progress.Copies(app)
        start = time.time()
        problems = job.run()
        found = list(out.glob("NBA 2K*.pgsave"))
        check("is copied all the same", not problems and len(found) == 1
              and progressfile.read(found[0]).save == live.read_bytes(),
              problems or f"{time.time() - start:.1f} s")
        start = time.time()
        check("once", not job.run() and len(list(out.glob("NBA 2K*.pgsave"))) == 1,
              f"{time.time() - start:.2f} s")
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
