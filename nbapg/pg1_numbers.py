"""The number printed on each PG1 player's jersey, by the index his file starts with.

The game keeps it nowhere else: it is part of the picture. Read off the sheets by eye.
"""

from __future__ import annotations

_ROWS = """
001 3 33 1 3 30 40 6 32 1 17 22 44 50 30 10 55 21 15 22 11 20 44 33 34 11 42 2 44 4 17 3 12
033 6 32
036 32 33 2 10 2
042 1 1 33 7 34
048 24 33 34 4 4 13 10 1 19 13 11 00 42 7 0 22 23 32 3 11 7 25 1 3 0 8 6 0 25 41 23 8 3 0 2 3 20 15 21 4 13 44 21 13 6 2 6 2 35 0 11
100 6 7 2 12 23 33 36 11 3 5 9 16 13 4 1 9 34 8 27 0 30 21 15 8 25 14 7 35 3 24 27 0 42 7
136 10 4 11 1 7 40 12 21 43 4 9 13 24 22 9 14
153 22 2 9 5
158 9 23 11 33 7 11
165 3 1 5 17 8 15 1 44 30 34 28 4 8 11 34 7 17 0 11 30 20 32 15 35 5 22 26 20 7 3 11 42 0 15 8 9 30 12 20 9 1 33 13 10 8 32 4 50 7 2 53 11 32 14 16 9 24 4 16 36 22 33 3 99 15 32 7 22 19 25 10 44 00 24 12 31 15 7 15
245 10 41 32 5 10 40 23 24 3 90 5 15 34 0 14 21 2 4
264 46
266 21 8 2 12 13 99 6 46 13 43 6 5 14 30 17 5 23 24 20 44 10
289 18 5
296 24
300 32 32 32 33 36 2 11 22 33 5 5 00 33 1
315 23 4 3
319 2 8 24 20 0 2 11 5 1 1 1
342 6 3 13 35 3 1 15 20 40 9 15 20 9 91 10 33 12 1 31 32 33 12 15 13 15
369 12 10 12 32 16 4 11 1 55 44 8 1 2 22 14 44 00 13 7
"""                                         # the first index, then one number each


def _numbers() -> dict[str, str]:
    out = {}
    for row in _ROWS.split("\n"):
        first, *numbers = row.split() or [""]
        out.update({f"{int(first) + k:03d}": n for k, n in enumerate(numbers)})
    return out


PRINTED: dict[str, str] = _numbers()
