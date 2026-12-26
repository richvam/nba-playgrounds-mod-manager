"""Switches for features that are built but not offered yet.

PG2_IMPORT: the first way of importing NBA Playgrounds 2 players, which borrowed a
PG1 head and kit. Switched off 2026-11-14 because the results needed curating.
The "Import from PG2" tab (`ui/importer.py`) has replaced it; this one stays only
for mod packs made with it. Set to True to see its tab. Players already imported stay
installed either way.
"""

PG2_IMPORT = False
