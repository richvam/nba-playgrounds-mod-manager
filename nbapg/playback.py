"""WAV playback with pause and resume, using Windows' built-in MCI.

`winsound` can only start and stop a clip, and the Audio tab needs pause and
resume, so this drives the multimedia layer already present in Windows through
`winmm.dll`. No extra dependency, and the transport controls come for free.

Clips are decoded to a temporary WAV and handed to MCI by path. Two files are
rotated so that starting a new clip never has to delete the one still open.
"""

from __future__ import annotations

import ctypes
import os
import tempfile
import threading
import uuid

IDLE = "idle"
PLAYING = "playing"
PAUSED = "paused"
STOPPED = "stopped"


class PlaybackError(RuntimeError):
    pass


class _MCI:
    """Thin wrapper over mciSendStringW."""

    def __init__(self):
        self._winmm = ctypes.WinDLL("winmm.dll")
        self._send = self._winmm.mciSendStringW
        self._send.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
                               ctypes.c_void_p)
        self._send.restype = ctypes.c_uint
        self._error = self._winmm.mciGetErrorStringW
        self._error.argtypes = (ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint)

    def send(self, command: str, expect: bool = False) -> str:
        buffer = ctypes.create_unicode_buffer(512)
        code = self._send(command, buffer, 512, None)
        if code:
            if expect:
                return ""
            raise PlaybackError(f"{self.describe(code)} ({command.split()[0]})")
        return buffer.value

    def describe(self, code: int) -> str:
        buffer = ctypes.create_unicode_buffer(512)
        self._error(code, buffer, 512)
        return buffer.value or f"MCI error {code}"


class AudioPlayer:
    """Plays WAV data, one clip at a time."""

    def __init__(self, scratch_dir: str | os.PathLike | None = None):
        self._mci: _MCI | None = None
        self._alias: str | None = None
        self._lock = threading.RLock()
        self._label = ""
        self._files: list[str] = []
        self._dir = str(scratch_dir) if scratch_dir else tempfile.mkdtemp(
            prefix="nbapg_audio_")
        os.makedirs(self._dir, exist_ok=True)
        self._available: bool | None = None

    # ------------------------------------------------------------- lifecycle

    @property
    def available(self) -> bool:
        if self._available is None:
            try:
                self._mci = _MCI()
                self._available = True
            except Exception:
                self._available = False
        return bool(self._available)

    @property
    def label(self) -> str:
        return self._label

    def _close_locked(self) -> None:
        if self._alias and self._mci:
            self._mci.send(f"close {self._alias}", expect=True)
        self._alias = None

    def close(self) -> None:
        with self._lock:
            self._close_locked()
            self._label = ""
            for path in self._files:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            self._files.clear()
            try:
                os.rmdir(self._dir)
            except OSError:
                pass

    # ---------------------------------------------------------------- volume

    def play_wav(self, data: bytes, label: str = "") -> None:
        """Start playing WAV bytes, replacing whatever was playing."""
        if not self.available:
            raise PlaybackError("Windows audio playback is not available here.")
        with self._lock:
            self._close_locked()
            path = os.path.join(self._dir, f"clip_{uuid.uuid4().hex[:8]}.wav")
            with open(path, "wb") as handle:
                handle.write(data)
            # Keep the previous file around until the next swap; MCI may still
            # hold a handle briefly after close.
            self._files.append(path)
            while len(self._files) > 2:
                stale = self._files.pop(0)
                try:
                    os.unlink(stale)
                except OSError:
                    self._files.append(stale)
                    break

            alias = f"nbapg{uuid.uuid4().hex[:8]}"
            self._mci.send(f'open "{path}" type waveaudio alias {alias}')
            self._alias = alias
            self._label = label
            try:
                self._mci.send(f"play {alias}")
            except PlaybackError:
                self._close_locked()
                raise

    def pause(self) -> None:
        with self._lock:
            if self._alias and self.state == PLAYING:
                self._mci.send(f"pause {self._alias}", expect=True)

    def resume(self) -> None:
        with self._lock:
            if self._alias and self.state == PAUSED:
                self._mci.send(f"resume {self._alias}", expect=True)

    def toggle_pause(self) -> str:
        state = self.state
        if state == PLAYING:
            self.pause()
        elif state == PAUSED:
            self.resume()
        return self.state

    def stop(self) -> None:
        with self._lock:
            if self._alias:
                self._mci.send(f"stop {self._alias}", expect=True)
                self._mci.send(f"seek {self._alias} to start", expect=True)

    # ----------------------------------------------------------------- state

    @property
    def state(self) -> str:
        with self._lock:
            if not self._alias or not self._mci:
                return IDLE
            mode = self._mci.send(f"status {self._alias} mode", expect=True)
            if mode == "playing":
                return PLAYING
            if mode == "paused":
                return PAUSED
            if mode in ("stopped", "ready"):
                return STOPPED
            return IDLE

    def position(self) -> tuple[int, int]:
        """(position, length) in milliseconds; (0, 0) when nothing is loaded."""
        with self._lock:
            if not self._alias or not self._mci:
                return 0, 0
            self._mci.send(f"set {self._alias} time format milliseconds", expect=True)
            try:
                at = int(self._mci.send(f"status {self._alias} position", expect=True) or 0)
                length = int(self._mci.send(f"status {self._alias} length",
                                            expect=True) or 0)
            except ValueError:
                return 0, 0
            return at, length
