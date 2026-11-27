# Game plugins

Plugins are small 64-bit DLLs that run inside NBA Playgrounds. They can read
and change what the data files cannot reach. An example is a camera that
follows the ball handler: `bundled/camera_behind` and `bundled/camera_side`,
both built from `shared/camera.c`.

## How it works

- **The loader** (`loader/nbapg_loader.c`) is built as `XAPOFX1_5.dll`. The
  game imports that DLL for a single function, `CreateFX`, and Windows looks
  in the exe's own folder first. The manager therefore installs the loader in
  `NBAPlaygrounds/Binaries/Win64/`.
- **What the loader does:**
  - It forwards `CreateFX` to the real DLL in the system folder.
  - On its own thread it finds the engine's name table and object list. It
    does this by scanning the exe's data section for structures that read back
    correctly, because the exe on disk is DRM-wrapped and fixed byte patterns
    won't do.
  - It works out where reflected properties keep their offsets.
  - It loads every DLL in `nbapg_plugins/` beside it.
- **The log:** everything is written to `nbapg_plugins/loader.log`. Home >
  **Show plugin log** shows its tail.
- **Safety:** the shipped paks are never touched. The manager recognises its
  own loader by a marker string inside it and never replaces or deletes an
  `XAPOFX1_5.dll` that another tool put there. **Restore everything** takes
  the loader and every plugin out.

## Writing a plugin

Include `include/nbapg_plugin.h` and export one function:

```c
#include "nbapg_plugin.h"

__declspec(dllexport) int nbapg_plugin_init(const NbapgApi *api) {
    char buf[512];
    void *cls = api->find_object("Class /Script/NBAPlaygrounds.NBSideCamera");
    api->log("camera FOV lives at +0x%x", api->property_offset(cls, "FieldOfView"));
    return 0;
}
```

It is called once, on the loader's thread, after the engine's native classes
exist, which is a few seconds into start-up. Live game objects such as the
match camera or the ball only exist later. A plugin that works on them starts
a thread of its own and looks for them, for example by walking
`object_count()` / `object_at()` for instances of a class with `is_a()`.

| Call | Gives |
|---|---|
| `log(fmt, ...)` | a line in `loader.log` |
| `object_count()`, `object_at(i)` | the engine's object list |
| `name_of(obj)`, `full_name(obj)`, `fname(index)` | names: `NBSideCamera`, `Class /Script/NBAPlaygrounds.NBSideCamera` |
| `class_of(obj)`, `outer_of(obj)`, `is_a(obj, cls)` | an object's type and owner |
| `find_object(full_name)` | an object by its full name |
| `property_offset(cls, name)` | where a reflected property sits inside an instance, or -1 |
| `readable(ptr, len)` | whether memory can be read right now; check before following any pointer the game may free |

Add a `plugin.txt` with one line describing the plugin; the Home tab shows it
beside the plugin's switch. Put the plugin in its own folder under `bundled/`
to ship it with the app, or under `examples/` for samples.

## Building

```bash
python -m pip install ziglang     # once: a self-contained C compiler
python tools/build_plugins.py     # writes plugins/build/
```

Release builds run the same script and ship `plugins/build/` with the app.

## Ground rules

- **Offline only.** Don't use plugins in online matches.
- **Packs never carry plugins.** A mod pack can name plugins that ship with
  this app, but it never carries a DLL and never turns one on. The person
  installing the pack decides.
- **Check before you follow a pointer.** Live objects such as the ball, a
  player or the match camera come and go. Use `readable()` on any pointer you
  follow, and confirm an object is still in the object list (its index at
  +0x0C should give back the same pointer from `object_at`) before you write
  to it. A bad read kills the plugin's thread. The loader's own walks are
  capped, and `readable()` probes memory instead of asking Windows each time.
  The first version asked Windows, and a scan of the object list during a
  match took minutes.
- **Take as little as possible.** Read freely. Write only a property whose
  type you know, never free anything, and keep working if an object you look
  for isn't there yet.
