"""Switches for features that are built but not offered yet.

PG2_IMPORT: importing NBA Playgrounds 2 players. Switched off 2026-11-14: the
imports need curating (kits, numbers, skin tone, card art) before they are
offered again. The code stays in place (`nbapg/pg2*.py`, `ui_pg2.py`); set
this to True to bring the PG2 Import tab back. Players already imported stay
installed either way.
"""

PG2_IMPORT = False
