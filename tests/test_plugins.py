"""Game plugins: installing the loader and plugins - in a temporary fake game folder.

    python tools/build_plugins.py      # needs: python -m pip install ziglang
    python tests/test_plugins.py

Nothing here touches the real game folder.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import plugins  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def raises(fn) -> bool:
    try:
        fn()
    except plugins.PluginError:
        return True
    return False


def main() -> int:
    if not plugins.loader_built():
        print("plugins not built (python tools/build_plugins.py); skipped.")
        return 0
    root = Path(tempfile.mkdtemp(prefix="nbapg_plugins_"))
    bins = plugins.binaries_dir(root)
    bins.mkdir(parents=True)
    try:
        print("\nthe built loader")
        data = (plugins.build_dir() / plugins.LOADER_NAME).read_bytes()
        check("it carries the marker", plugins.MARKER in data)
        check("it exports CreateFX, the one function the game imports", b"CreateFX" in data)
        names = [p.name for p in plugins.available()]
        check("the example plugin is available, the loader is not listed",
              "hello" in names and "XAPOFX1_5" not in names, str(names))
        hello = next(p for p in plugins.available() if p.name == "hello")
        check("plugins carry a description", "loader.log" in hello.description)

        print("\ninstall and remove")
        check("nothing installed yet", plugins.loader_state(root) == "none"
              and plugins.enabled(root) == [])
        plugins.set_enabled(root, "hello", True)
        check("turning a plugin on installs the loader", plugins.loader_state(root) == "ours"
              and (bins / plugins.LOADER_NAME).read_bytes() == data)
        check("and the plugin", plugins.enabled(root) == ["hello"])
        check("an unknown plugin is refused",
              raises(lambda: plugins.set_enabled(root, "nope", True)))
        (plugins.plugin_dir(root) / plugins.LOG_NAME).write_text("one\ntwo\nthree\n")
        check("the log tail reads back", plugins.last_log(root, 2) == "two\nthree")
        plugins.set_enabled(root, "hello", False)
        check("turning it off removes just the plugin", plugins.enabled(root) == []
              and plugins.loader_state(root) == "ours")
        plugins.set_enabled(root, "hello", True)
        check("remove_all reports work done", plugins.remove_all(root))
        check("and leaves nothing of ours", plugins.loader_state(root) == "none"
              and not plugins.plugin_dir(root).exists())
        check("a second remove_all has nothing to do", not plugins.remove_all(root))

        print("\nthe camera plugins")
        cams = {p.name: p for p in plugins.available() if p.exclusive == "camera"}
        check("both camera plugins ship, in one exclusive group",
              set(cams) == {"camera_behind", "camera_side"}, str(sorted(cams)))
        check("their description is the first line only",
              all("\n" not in p.description and p.description for p in cams.values()))
        plugins.set_enabled(root, "camera_behind", True)
        plugins.set_enabled(root, "camera_side", True)
        check("turning one on turns the other off", plugins.enabled(root) == ["camera_side"])
        plugins.set_enabled(root, "hello", True)
        check("plugins outside the group are not affected",
              plugins.enabled(root) == ["camera_side", "hello"])
        plugins.remove_all(root)
        check("the loader probes memory instead of asking Windows for each read",
              b"AddVectoredExceptionHandler" in data)

        print("\nmod packs name plugins, never switch them on")
        from nbapg import modpack

        class FakeManager:
            game_root = root
            archive = ()
            _mods = {}

            def taken_slots(self):
                return set()

        pack = modpack.Pack(name="t", entries=[
            modpack.Entry("plugin:hello", modpack.PLUGIN, "hello", {"plugin": "hello"}),
            modpack.Entry("plugin:evil", modpack.PLUGIN, "evil", {"plugin": "evil"})])
        rows = {e.id: (what, ok) for e, what, ok in modpack.preview(FakeManager(), pack)}
        check("a shipped plugin is offered but not installable",
              not rows["plugin:hello"][1] and "yourself" in rows["plugin:hello"][0])
        check("an unknown plugin is skipped", not rows["plugin:evil"][1]
              and "does not have" in rows["plugin:evil"][0])

        print("\nsomeone else's XAPOFX1_5.dll")
        foreign = b"MZ another tool"
        (bins / plugins.LOADER_NAME).write_bytes(foreign)
        check("is recognised as foreign", plugins.loader_state(root) == "foreign")
        check("installing over it is refused", raises(lambda: plugins.install_loader(root)))
        check("so is turning a plugin on", raises(lambda: plugins.set_enabled(root, "hello", True)))
        plugins.remove_all(root)
        check("remove_all leaves it alone",
              (bins / plugins.LOADER_NAME).read_bytes() == foreign)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
