/* Camera plugins: steer the match camera by feeding it targets.

   NBSideCamera reads its settings every frame and eases towards them itself -
   its base yaw (InitYaw) at MaxYawSpeed - so a plugin never fights the
   camera's own movement: it only keeps writing where the camera should aim.
   Seen in game (2026-11-27): InitYaw, DistanceToTarget and FieldOfView all
   take effect live.

   NBA Playgrounds is played half-court: both teams attack one hoop and check
   the ball after a change of possession. So the attack direction is always
   "towards that hoop", and the two modes are:

     CAMERA_BEHIND  A 2K-style camera behind the ball handler, aimed from him
                    at the hoop, swinging round as he moves along the arc.
     CAMERA_SIDE    The broadcast side view, panning a little towards the
                    play and tightening when the ball handler nears the rim.

   Built twice (plugins/bundled/camera_behind, camera_side) with CAMERA_MODE
   set; only one can run, and whichever starts first keeps the camera.

   Safety: the camera and ball are re-checked against the engine's object list
   before every write, so nothing is touched after a match ends and its
   objects are freed. When no match is on, the plugin only looks. */

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>

#include "../include/nbapg_plugin.h"

#define CAMERA_BEHIND 1
#define CAMERA_SIDE 2
#ifndef CAMERA_MODE
#error define CAMERA_MODE
#endif

#define OBJ_INDEX 0x0C
#define TICK_MS 33
#define PI 3.14159265f

static const NbapgApi *A;
static void *cam_cls, *ball_cls, *basket_cls;
static int o_inityaw, o_dist, o_fov, o_maxyawspeed, o_ball, o_owner, o_root, o_loc;

static const char *MUTEX = "nbapg-camera-plugin";
static DWORD worker_tid;
static HMODULE self_module;

/* Log any fault in this plugin's own thread before Windows deals with it. */
static LONG CALLBACK on_fault(EXCEPTION_POINTERS *e) {
    if (GetCurrentThreadId() != worker_tid) return EXCEPTION_CONTINUE_SEARCH;
    DWORD code = e->ExceptionRecord->ExceptionCode;
    if (code == 0x406D1388 || code < 0xC0000000) return EXCEPTION_CONTINUE_SEARCH;
    A->log("camera: fault 0x%08lx at module+0x%llx", code,
           (unsigned long long)((uint8_t *)e->ExceptionRecord->ExceptionAddress -
                                (uint8_t *)self_module));
    return EXCEPTION_CONTINUE_SEARCH;
}

/* Is `o` still the live object at its own slot in the object list? */
static int alive(void *o) {
    if (!o || !A->readable((uint8_t *)o + OBJ_INDEX, 4)) return 0;
    int32_t idx = *(int32_t *)((uint8_t *)o + OBJ_INDEX);
    return A->object_at(idx) == o;
}

static void *find_live(void *cls) {
    char n[128];
    for (int i = 0, c = A->object_count(); i < c; i++) {
        void *o = A->object_at(i);
        if (!o || !A->is_a(o, cls)) continue;
        A->name_of(o, n, sizeof n);
        if (strncmp(n, "Default__", 9)) return o;
    }
    return NULL;
}

static int location(void *actor, float out[3]) {
    if (!alive(actor)) return 0;
    if (!A->readable((uint8_t *)actor + o_root, 8)) return 0;
    uint8_t *root = *(uint8_t **)((uint8_t *)actor + o_root);
    if (!alive(root) || !A->readable(root + o_loc, 12)) return 0;
    memcpy(out, root + o_loc, 12);
    return 1;
}

/* The hoop in play: of the live baskets, the one nearest the ball. A basket
   actor also sits at the world origin (seen in game), never the one in play. */
static int hoop_near(const float ball[3], float out[3]) {
    float best = 1e30f, p[3];
    int found = 0;
    for (int i = 0, c = A->object_count(); i < c; i++) {
        void *o = A->object_at(i);
        if (!o || !A->is_a(o, basket_cls) || !location(o, p)) continue;
        if (p[0] * p[0] + p[1] * p[1] < 500.0f * 500.0f) continue;
        float d = (p[0] - ball[0]) * (p[0] - ball[0]) + (p[1] - ball[1]) * (p[1] - ball[1]);
        if (d < best) { best = d; memcpy(out, p, 12); found = 1; }
    }
    return found;
}

static float yaw_to(const float from[3], const float to[3]) {
    return atan2f(to[1] - from[1], to[0] - from[0]) * 180.0f / PI;
}

static float clampf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }

static DWORD WINAPI run(LPVOID unused) {
    (void)unused;
    worker_tid = GetCurrentThreadId();
    uint8_t *cam = NULL;
    float stock_yaw = 0, stock_dist = 0, stock_fov = 0, stock_speed = 0, fov = 0;
    float hoop[3] = {0}, focus[3];
    (void)stock_speed;
    int have_hoop = 0, ticks = 0;

    for (;;) {
        Sleep(TICK_MS);
        ticks++;
        if (!alive(cam)) {
            cam = NULL;
            have_hoop = 0;
            if (ticks % 30) continue;               /* look for a match once a second */
            cam = find_live(cam_cls);
            if (!cam) continue;
            stock_yaw = *(float *)(cam + o_inityaw);
            stock_dist = *(float *)(cam + o_dist);
            stock_fov = fov = *(float *)(cam + o_fov);
            stock_speed = *(float *)(cam + o_maxyawspeed);
            A->log("camera: match camera found (yaw %.0f, distance %.0f, fov %.0f)",
                   stock_yaw, stock_dist, stock_fov);
#if CAMERA_MODE == CAMERA_BEHIND
            *(float *)(cam + o_maxyawspeed) = stock_speed * 6.0f;   /* follow the arc */
            *(float *)(cam + o_dist) = stock_dist * 0.6f;
            fov = stock_fov * 1.5f;
#endif
        }
        void *ball = *(void **)(cam + o_ball);
        if (!alive(ball) || !A->readable((uint8_t *)ball + o_owner, 8)) continue;
        void *owner = *(void **)((uint8_t *)ball + o_owner);
        if (!location(alive(owner) ? owner : ball, focus)) continue;
        if (!have_hoop || ticks % 300 == 0) {
            have_hoop = hoop_near(focus, hoop);
            if (!have_hoop) continue;
        }
        float to_hoop = sqrtf((hoop[0] - focus[0]) * (hoop[0] - focus[0]) +
                              (hoop[1] - focus[1]) * (hoop[1] - focus[1]));
        float want_fov;
#if CAMERA_MODE == CAMERA_BEHIND
        /* Aim from the ball handler at the hoop; a loose ball keeps the last aim
           unless it is far from the hoop. */
        if (to_hoop > 120.0f && (alive(owner) || to_hoop > 400.0f)) {
            /* Never more than 50 degrees off straight down the court, or the
               camera swings out into the stands on the wings. */
            float centre[3] = {0, 0, 0};
            float down = yaw_to(centre, hoop), off = yaw_to(focus, hoop) - down;
            while (off > 180) off -= 360;
            while (off < -180) off += 360;
            float aim = down + clampf(off, -50.0f, 50.0f);
            if (aim > 180) aim -= 360;
            if (aim <= -180) aim += 360;
            *(float *)(cam + o_inityaw) = aim;
        }
        want_fov = stock_fov * 1.5f;
#else
        /* Pan towards the play: aim at a point between the ball and the hoop,
           no more than 20 degrees off the stock side view. */
        float mid[3] = {(focus[0] * 2 + hoop[0]) / 3, (focus[1] * 2 + hoop[1]) / 3, 0};
        float camloc[3];
        if (location(cam, camloc)) {
            float off = yaw_to(camloc, mid) - stock_yaw;
            while (off > 180) off -= 360;
            while (off < -180) off += 360;
            *(float *)(cam + o_inityaw) = stock_yaw + clampf(off, -20.0f, 20.0f);
        }
        /* Tighten near the rim, open up out at the arc. */
        want_fov = stock_fov * (to_hoop < 450.0f ? 0.8f : to_hoop > 900.0f ? 1.1f : 1.0f);
#endif
        fov += (want_fov - fov) * 0.05f;            /* ease the zoom */

        *(float *)(cam + o_fov) = fov;
    }
    return 0;
}

__declspec(dllexport) int nbapg_plugin_init(const NbapgApi *api) {
    A = api;
    HANDLE m = CreateMutexA(NULL, TRUE, MUTEX);
    if (m && GetLastError() == ERROR_ALREADY_EXISTS) {
        api->log("camera: another camera plugin already has the camera; this one stays off");
        return 1;
    }
    cam_cls = api->find_object("Class /Script/NBAPlaygrounds.NBSideCamera");
    ball_cls = api->find_object("Class /Script/NBAPlaygrounds.NBBall");
    basket_cls = api->find_object("Class /Script/NBAPlaygrounds.NBBasket");
    void *actor = api->find_object("Class /Script/Engine.Actor");
    void *scene = api->find_object("Class /Script/Engine.SceneComponent");
    o_inityaw = api->property_offset(cam_cls, "InitYaw");
    o_dist = api->property_offset(cam_cls, "DistanceToTarget");
    o_fov = api->property_offset(cam_cls, "FieldOfView");
    o_maxyawspeed = api->property_offset(cam_cls, "MaxYawSpeed");
    o_ball = api->property_offset(cam_cls, "TargetBall");
    o_owner = api->property_offset(ball_cls, "OwnerCharacter");
    o_root = api->property_offset(actor, "RootComponent");
    o_loc = api->property_offset(scene, "RelativeLocation");
    if (!cam_cls || !ball_cls || !basket_cls || o_inityaw < 0 || o_dist < 0 || o_fov < 0 ||
        o_maxyawspeed < 0 || o_ball < 0 || o_owner < 0 || o_root < 0 || o_loc < 0) {
        api->log("camera: the game's camera is not where this plugin expects; staying off");
        return 2;
    }
    api->log("camera: %s mode ready", CAMERA_MODE == CAMERA_BEHIND ? "behind-the-ball" : "side");
    GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                       GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                       (LPCSTR)&nbapg_plugin_init, &self_module);
    AddVectoredExceptionHandler(1, on_fault);
    CloseHandle(CreateThread(NULL, 0, run, NULL, 0, NULL));
    return 0;
}
