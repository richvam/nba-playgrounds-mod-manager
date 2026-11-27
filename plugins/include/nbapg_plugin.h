/* NBA Playgrounds Mod Manager - game plugin interface, version 1.

   A plugin is a 64-bit DLL placed in <game>/NBAPlaygrounds/Binaries/Win64/
   nbapg_plugins/. The loader (installed by the manager as XAPOFX1_5.dll beside
   the game's exe) waits until the engine's name table and object list exist,
   then loads every plugin DLL in that folder and calls its exported

       int nbapg_plugin_init(const NbapgApi *api);

   once, on the loader's own thread. Return 0 on success. A plugin that needs
   to keep working starts its own thread from there. The API pointer stays
   valid for the life of the process.

   Everything here is read from the running game (Unreal Engine 4.14): objects
   are UObject pointers, names are the engine's FNames. Nothing is written to
   the game's files. Treat every pointer as the game's own memory: read it,
   write a property only when you know its type, and never free anything. */

#ifndef NBAPG_PLUGIN_H
#define NBAPG_PLUGIN_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NBAPG_API_VERSION 1

typedef struct NbapgApi {
    int version;                       /* NBAPG_API_VERSION */

    /* Append a line to nbapg_plugins/loader.log (printf-style). */
    void (*log)(const char *fmt, ...);

    /* The engine's object list. */
    int (*object_count)(void);
    void *(*object_at)(int index);     /* NULL for an empty slot */

    /* Names. Both write into buf and return it ("" when unknown). */
    const char *(*name_of)(void *object, char *buf, int len);    /* "NBSideCamera" */
    const char *(*full_name)(void *object, char *buf, int len);  /* "Class /Script/X.Y" */
    const char *(*fname)(int32_t index, char *buf, int len);     /* an FName by index */

    void *(*class_of)(void *object);
    void *(*outer_of)(void *object);

    /* The first object whose full name is exactly this, or NULL. */
    void *(*find_object)(const char *full_name);

    /* Reflection: the byte offset of a property declared on `cls` or one of
       its parents, or -1. Use it with the object pointer to read or write. */
    int (*property_offset)(void *cls, const char *property);

    /* Is `object` an instance of `cls` (or a subclass)? */
    int (*is_a)(void *object, void *cls);

    /* Can `len` bytes at `p` be read right now? Check before following any
       pointer the game may have freed - a ball holder, a camera between
       matches. A bad read kills the plugin's thread. */
    int (*readable)(const void *p, size_t len);
} NbapgApi;

typedef int (*nbapg_plugin_init_fn)(const NbapgApi *api);

#ifdef __cplusplus
}
#endif

#endif
