/* Example plugin: proves the chain works and writes what it sees to the log.

   It lists a few objects, then looks for the gameplay camera class the
   manager's camera presets edit through Game.ini, and reports where its
   properties live - the starting point for any plugin that changes them. */

#include <stdio.h>
#include <string.h>
#include <windows.h>

#include "../../include/nbapg_plugin.h"

__declspec(dllexport) int nbapg_plugin_init(const NbapgApi *api) {
    char buf[1024];
    int n = api->object_count();
    api->log("hello: %d objects", n);
    for (int i = 0; i < 8; i++) {
        void *o = api->object_at(i);
        if (o) api->log("hello:   #%d %s", i, api->full_name(o, buf, sizeof buf));
    }
    int shown = 0;
    for (int i = 0; i < n && shown < 12; i++) {
        void *o = api->object_at(i);
        if (!o) continue;
        api->name_of(o, buf, sizeof buf);
        if (strstr(buf, "SideCamera")) {
            api->log("hello: found %s", api->full_name(o, buf, sizeof buf));
            shown++;
        }
    }
    void *cls = api->find_object("Class /Script/NBAPlaygrounds.NBSideCamera");
    if (!cls) {
        api->log("hello: no NBSideCamera class by that name");
        return 0;
    }
    static const char *props[] = {"FieldOfView", "Rotation", "HeightOffset",
                                  "DistanceToTarget", "SideTeamOffset"};
    for (int k = 0; k < 5; k++)
        api->log("hello: NBSideCamera.%s at +0x%x", props[k],
                 api->property_offset(cls, props[k]));
    return 0;
}
