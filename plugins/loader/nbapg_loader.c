/* NBA Playgrounds Mod Manager - game plugin loader.

   Built as XAPOFX1_5.dll and installed by the manager beside the game's exe.
   The game imports XAPOFX1_5.dll (one function, CreateFX) and Windows looks in
   the exe's own folder first, so this DLL is loaded at start-up. CreateFX is
   forwarded to the real DLL in the system folder; nothing else of the game's
   is touched.

   On a thread of its own the loader then waits for the engine to come up,
   finds its name table (GNames) and object list (GUObjectArray) by scanning
   the exe's data section for structures that read back correctly - the
   on-disk exe is DRM-wrapped, so fixed byte patterns are not an option - and
   loads every DLL in nbapg_plugins/, handing each the NbapgApi table.

   Everything it learns or does is written to nbapg_plugins/loader.log. */

#include <windows.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "../include/nbapg_plugin.h"

#define LOADER_VERSION "1.1"

/* How the manager recognises this file as its own, and never touches an
   XAPOFX1_5.dll it did not install. Exported so the linker keeps it. */
__declspec(dllexport) const char nbapg_loader_marker[] = "NBAPG-PLUGIN-LOADER/" LOADER_VERSION;
#define NAME_CHUNK 16384

/* ------------------------------------------------------------------ CreateFX */

typedef HRESULT(__cdecl *CreateFXFn)(REFCLSID, void **, const void *, UINT32);
static CreateFXFn real_create_fx;

__declspec(dllexport) HRESULT __cdecl CreateFX(REFCLSID clsid, void **effect,
                                               const void *init, UINT32 size) {
    if (!real_create_fx) {
        char path[MAX_PATH];
        UINT n = GetSystemDirectoryA(path, MAX_PATH);
        if (n == 0 || n > MAX_PATH - 20) return E_FAIL;
        strcat(path, "\\XAPOFX1_5.dll");
        HMODULE real = LoadLibraryA(path);
        if (!real) return E_FAIL;
        real_create_fx = (CreateFXFn)GetProcAddress(real, "CreateFX");
        if (!real_create_fx) return E_FAIL;
    }
    return real_create_fx(clsid, effect, init, size);
}

/* ----------------------------------------------------------------------- log */

static char plugin_dir[MAX_PATH];
static CRITICAL_SECTION log_lock;

static void log_line(const char *fmt, ...) {
    char path[MAX_PATH + 32];
    snprintf(path, sizeof path, "%s\\loader.log", plugin_dir);
    EnterCriticalSection(&log_lock);
    FILE *f = fopen(path, "a");
    if (f) {
        SYSTEMTIME t;
        GetLocalTime(&t);
        fprintf(f, "%02d:%02d:%02d.%03d  ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds);
        va_list ap;
        va_start(ap, fmt);
        vfprintf(f, fmt, ap);
        va_end(ap);
        fputc('\n', f);
        fclose(f);
    }
    LeaveCriticalSection(&log_lock);
}

/* --------------------------------------------------------- safe memory reads */

/* Asking Windows about every pointer (VirtualQuery) is correct but, during a
   match, so slow that a scan of the object list took minutes: the game holds
   the address-space lock while it allocates. So memory is probed instead: a
   one-byte read in the routine below, and if that exact instruction faults,
   the exception handler moves execution to the "no" exit. No other fault in
   the process is touched. A guard page the probe trips is put back. */
int nbapg_probe1(const void *p);
extern char nbapg_probe1_load[], nbapg_probe1_fault[];
__asm__(".intel_syntax noprefix\n"
        ".globl nbapg_probe1\n"
        ".globl nbapg_probe1_load\n"
        ".globl nbapg_probe1_fault\n"
        "nbapg_probe1:\n"
        "nbapg_probe1_load:\n"
        "    movzx eax, byte ptr [rcx]\n"
        "    mov eax, 1\n"
        "    ret\n"
        "nbapg_probe1_fault:\n"
        "    xor eax, eax\n"
        "    ret\n"
        ".att_syntax\n");

static LONG CALLBACK probe_fault(EXCEPTION_POINTERS *e) {
    if ((char *)e->ContextRecord->Rip != nbapg_probe1_load) return EXCEPTION_CONTINUE_SEARCH;
    DWORD code = e->ExceptionRecord->ExceptionCode;
    if (code == STATUS_GUARD_PAGE_VIOLATION) {
        /* The read consumed the guard; put it back and report "unreadable". */
        void *page = (void *)e->ExceptionRecord->ExceptionInformation[1];
        MEMORY_BASIC_INFORMATION mbi;
        DWORD old;
        if (VirtualQuery(page, &mbi, sizeof mbi))
            VirtualProtect(page, 1, mbi.Protect | PAGE_GUARD, &old);
    } else if (code != EXCEPTION_ACCESS_VIOLATION) {
        return EXCEPTION_CONTINUE_SEARCH;
    }
    e->ContextRecord->Rip = (DWORD64)nbapg_probe1_fault;
    return EXCEPTION_CONTINUE_EXECUTION;
}

static int readable(const void *p, size_t n) {
    uintptr_t a = (uintptr_t)p;
    if (a < 0x10000 || a > 0x7FFFFFFEFFFFULL || n == 0) return 0;
    uintptr_t last = a + n - 1;
    for (uintptr_t page = a & ~(uintptr_t)0xFFF; page <= last; page += 0x1000)
        if (!nbapg_probe1((const void *)(page < a ? a : page))) return 0;
    return 1;
}

static void *rd_ptr(const void *p) { return readable(p, 8) ? *(void *const *)p : NULL; }
static int32_t rd_i32(const void *p) { return readable(p, 4) ? *(const int32_t *)p : 0; }

/* ------------------------------------------------------------ engine layout */

/* UE 4.14, 64-bit. Checked against the running game by the scans below. */
enum {
    OBJ_CLASS = 0x10, OBJ_INDEX = 0x0C, OBJ_NAME = 0x18, OBJ_OUTER = 0x20,
    FIELD_NEXT = 0x28, STRUCT_SUPER = 0x30, STRUCT_CHILDREN = 0x38,
    ITEM_SIZE = 24,
};

static uint8_t *gnames;        /* TNameEntryArray: chunk pointers first */
static int name_offset;        /* where the ANSI text sits in an FNameEntry */
static uint8_t *obj_items;     /* FUObjectItem array */
static int32_t *obj_num;       /* its element count, live */
static int prop_offset_at = -1;/* where UProperty keeps Offset_Internal */

static const char *raw_name(int32_t index) {
    if (!gnames || index < 0) return NULL;
    uint8_t *chunk = rd_ptr(gnames + 8 * (index / NAME_CHUNK));
    uint8_t *entry = chunk ? rd_ptr(chunk + 8 * (index % NAME_CHUNK)) : NULL;
    if (!entry || !readable(entry + name_offset, 2)) return NULL;
    return (const char *)entry + name_offset;
}

static const char *api_fname(int32_t index, char *buf, int len) {
    const char *s = raw_name(index);
    snprintf(buf, len, "%s", s ? s : "");
    return buf;
}

static int api_object_count(void) { return obj_num ? *obj_num : 0; }

static void *api_object_at(int i) {
    if (!obj_items || i < 0 || i >= api_object_count()) return NULL;
    return rd_ptr(obj_items + (size_t)i * ITEM_SIZE);
}

static void *api_class_of(void *o) { return o ? rd_ptr((uint8_t *)o + OBJ_CLASS) : NULL; }
static void *api_outer_of(void *o) { return o ? rd_ptr((uint8_t *)o + OBJ_OUTER) : NULL; }

static const char *api_name_of(void *o, char *buf, int len) {
    buf[0] = 0;
    if (!o || !readable((uint8_t *)o + OBJ_NAME, 8)) return buf;
    int32_t idx = *(int32_t *)((uint8_t *)o + OBJ_NAME);
    int32_t num = *(int32_t *)((uint8_t *)o + OBJ_NAME + 4);
    const char *s = raw_name(idx);
    if (!s) return buf;
    if (num > 0) snprintf(buf, len, "%s_%d", s, num - 1);
    else snprintf(buf, len, "%s", s);
    return buf;
}

static const char *api_full_name(void *o, char *buf, int len) {
    char part[256], path[1024] = "";
    buf[0] = 0;
    if (!o) return buf;
    /* outer chain, innermost last */
    void *chain[32];
    int n = 0;
    for (void *x = o; x && n < 32; x = api_outer_of(x)) chain[n++] = x;
    for (int i = n - 1; i >= 0; i--) {
        api_name_of(chain[i], part, sizeof part);
        if (path[0]) strncat(path, ".", sizeof path - strlen(path) - 1);
        strncat(path, part, sizeof path - strlen(path) - 1);
    }
    char cls[256];
    api_name_of(api_class_of(o), cls, sizeof cls);
    snprintf(buf, len, "%s %s", cls, path);
    return buf;
}

static void *api_find_object(const char *full) {
    char buf[1024];
    int n = api_object_count();
    for (int i = 0; i < n; i++) {
        void *o = api_object_at(i);
        if (o && strcmp(api_full_name(o, buf, sizeof buf), full) == 0) return o;
    }
    return NULL;
}

/* Every chain walk is capped: an object list slot can hold an object the
   engine is freeing, whose class pointers lead in a circle (seen in game - a
   plugin thread hung in an uncapped walk). */
#define MAX_SUPERS 64
#define MAX_FIELDS 4096

static int api_is_a(void *o, void *cls) {
    int depth = 0;
    for (void *c = api_class_of(o); c && depth < MAX_SUPERS;
         c = rd_ptr((uint8_t *)c + STRUCT_SUPER), depth++)
        if (c == cls) return 1;
    return 0;
}

static int api_property_offset(void *cls, const char *prop) {
    char buf[256];
    if (prop_offset_at < 0) return -1;
    int depth = 0;
    for (void *c = cls; c && depth < MAX_SUPERS;
         c = rd_ptr((uint8_t *)c + STRUCT_SUPER), depth++) {
        int n = 0;
        for (void *f = rd_ptr((uint8_t *)c + STRUCT_CHILDREN); f && n < MAX_FIELDS;
             f = rd_ptr((uint8_t *)f + FIELD_NEXT), n++)
            if (strcmp(api_name_of(f, buf, sizeof buf), prop) == 0)
                return rd_i32((uint8_t *)f + prop_offset_at);
    }
    return -1;
}

static NbapgApi api = {
    NBAPG_API_VERSION, log_line, api_object_count, api_object_at, api_name_of,
    api_full_name, api_fname, api_class_of, api_outer_of, api_find_object,
    api_property_offset, api_is_a, readable,
};

/* ------------------------------------------------------------------ scanning */

static int data_section(uint8_t **start, size_t *size) {
    uint8_t *base = (uint8_t *)GetModuleHandleA(NULL);
    IMAGE_NT_HEADERS *nt = (IMAGE_NT_HEADERS *)(base + ((IMAGE_DOS_HEADER *)base)->e_lfanew);
    IMAGE_SECTION_HEADER *s = IMAGE_FIRST_SECTION(nt);
    for (int i = 0; i < nt->FileHeader.NumberOfSections; i++, s++)
        if (memcmp(s->Name, ".data", 6) == 0) {
            *start = base + s->VirtualAddress;
            *size = s->Misc.VirtualSize;
            return 1;
        }
    return 0;
}

static int text_is(const uint8_t *entry, int off, const char *want) {
    size_t n = strlen(want) + 1;
    return readable(entry + off, n) && memcmp(entry + off, want, n) == 0;
}

/* GNames: a pointer to a TNameEntryArray whose first chunk starts with the
   entries "None" and "ByteProperty", in that order, as in every UE4 build. */
static int find_gnames(uint8_t *data, size_t size) {
    static const int offs[] = {0x10, 0x0C, 0x14, 0x08};
    for (size_t i = 0; i + 8 <= size; i += 8) {
        uint8_t *arr = *(uint8_t **)(data + i);
        uint8_t *chunk = rd_ptr(arr);
        uint8_t *e0 = chunk ? rd_ptr(chunk) : NULL;
        uint8_t *e1 = chunk ? rd_ptr(chunk + 8) : NULL;
        if (!e0 || !e1) continue;
        for (int k = 0; k < 4; k++)
            if (text_is(e0, offs[k], "None") && text_is(e1, offs[k], "ByteProperty")) {
                gnames = arr;
                name_offset = offs[k];
                log_line("GNames: pointer at exe+0x%llx, name text at entry+0x%x",
                         (unsigned long long)(data + i - (uint8_t *)GetModuleHandleA(NULL)),
                         name_offset);
                return 1;
            }
    }
    return 0;
}

/* GUObjectArray: an FFixedUObjectArray {items, max, num} whose first items
   are objects that know their own index. */
static int find_gobjects(uint8_t *data, size_t size) {
    for (size_t i = 0; i + 16 <= size; i += 8) {
        uint8_t *items = *(uint8_t **)(data + i);
        int32_t max = *(int32_t *)(data + i + 8), num = *(int32_t *)(data + i + 12);
        if (num < 1000 || num > max || max > 8 * 1024 * 1024) continue;
        if (!readable(items, ITEM_SIZE * 16)) continue;
        int ok = 1;
        for (int k = 1; k < 16 && ok; k++) {
            uint8_t *o = rd_ptr(items + k * ITEM_SIZE);
            ok = o && rd_i32(o + OBJ_INDEX) == k;
        }
        if (!ok) continue;
        obj_items = items;
        obj_num = (int32_t *)(data + i + 12);
        log_line("GUObjectArray: at exe+0x%llx, %d of %d objects",
                 (unsigned long long)(data + i - (uint8_t *)GetModuleHandleA(NULL)), num, max);
        return 1;
    }
    return 0;
}

/* Where UProperty keeps Offset_Internal is not fixed across engine builds,
   so find it: over many classes, pick the field whose values rise from one
   property to the next and stay inside a plausible object size. */
static void calibrate_property_offsets(void) {
    char buf[128];
    int best = -1, best_score = 0;
    for (int cand = 0x38; cand <= 0x70; cand += 4) {
        int score = 0, n = api_object_count();
        for (int i = 0; i < n && score < 400; i++) {
            void *o = api_object_at(i);
            if (!o || strcmp(api_name_of(api_class_of(o), buf, sizeof buf), "Class") != 0)
                continue;
            int last = -1, good = 1, count = 0;
            for (void *f = rd_ptr((uint8_t *)o + STRUCT_CHILDREN); f && count < 64;
                 f = rd_ptr((uint8_t *)f + FIELD_NEXT)) {
                api_name_of(api_class_of(f), buf, sizeof buf);
                if (!strstr(buf, "Property")) continue;
                int v = rd_i32((uint8_t *)f + cand);
                if (v < 0x28 || v > 0x100000 || v < last) { good = 0; break; }
                last = v;
                count++;
            }
            if (good && count >= 3) score++;
        }
        if (score > best_score) { best_score = score; best = cand; }
    }
    prop_offset_at = best;
    log_line("UProperty offset field: +0x%x (%d classes agree)", best, best_score);
}

/* ------------------------------------------------------------------ plugins */

static void load_plugins(void) {
    char pattern[MAX_PATH + 8], path[MAX_PATH * 2];
    snprintf(pattern, sizeof pattern, "%s\\*.dll", plugin_dir);
    WIN32_FIND_DATAA fd;
    HANDLE h = FindFirstFileA(pattern, &fd);
    if (h == INVALID_HANDLE_VALUE) {
        log_line("no plugins in %s", plugin_dir);
        return;
    }
    do {
        snprintf(path, sizeof path, "%s\\%s", plugin_dir, fd.cFileName);
        HMODULE m = LoadLibraryA(path);
        if (!m) {
            log_line("%s: could not load (error %lu)", fd.cFileName, GetLastError());
            continue;
        }
        nbapg_plugin_init_fn init = (nbapg_plugin_init_fn)GetProcAddress(m, "nbapg_plugin_init");
        if (!init) {
            log_line("%s: no nbapg_plugin_init, skipped", fd.cFileName);
            continue;
        }
        int rc = init(&api);
        log_line("%s: started (%d)", fd.cFileName, rc);
    } while (FindNextFileA(h, &fd));
    FindClose(h);
}

static DWORD WINAPI loader_thread(LPVOID unused) {
    (void)unused;
    log_line("loader %s started in pid %lu", LOADER_VERSION, GetCurrentProcessId());
    uint8_t *data;
    size_t size;
    if (!data_section(&data, &size)) {
        log_line("no .data section; giving up");
        return 0;
    }
    /* The engine fills its tables during start-up. Its native classes - all a
       plugin needs to find its way - are registered in the first seconds, so
       plugins start once the object count has held still for two seconds
       (or after two minutes, whatever it is then). */
    int last = -1, still = 0;
    for (int tries = 0; tries < 240; tries++) {
        if (!gnames) find_gnames(data, size);
        if (gnames && !obj_items) find_gobjects(data, size);
        if (gnames && obj_items) {
            int now = *obj_num;
            still = (now == last) ? still + 1 : 0;
            last = now;
            if (now > 1000 && still >= 4) break;
        }
        Sleep(500);
    }
    if (!gnames || !obj_items) {
        log_line("engine tables not found (names %s, objects %s); plugins not loaded",
                 gnames ? "yes" : "no", obj_items ? "yes" : "no");
        return 0;
    }
    calibrate_property_offsets();
    load_plugins();
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE self, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(self);
        InitializeCriticalSection(&log_lock);
        AddVectoredExceptionHandler(1, probe_fault);
        char exe[MAX_PATH];
        GetModuleFileNameA(NULL, exe, MAX_PATH);
        char *slash = strrchr(exe, '\\');
        if (slash) *slash = 0;
        snprintf(plugin_dir, sizeof plugin_dir, "%s\\nbapg_plugins", exe);
        CreateDirectoryA(plugin_dir, NULL);
        HANDLE t = CreateThread(NULL, 0, loader_thread, NULL, 0, NULL);
        if (t) CloseHandle(t);
    }
    return TRUE;
}
