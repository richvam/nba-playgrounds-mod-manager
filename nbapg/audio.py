"""Cooked USoundWave assets - the game's music, commentary and effects.

Every clip is a `SoundWave` export holding tagged properties (sample rate,
channel count, duration) followed by a format container with one entry. This
title cooks everything to **Ogg Vorbis**, so the payload is a complete `.ogg`
file that can be pulled out and played as-is.

The bytes between the property terminator and the format container are not fully
identified, so rather than assume a fixed offset this module scans a short window
for a layout that validates: a plausible format count, a known format name, and a
bulk-data header whose recorded file offset lands exactly on the payload it
describes. That check is strong enough that a wrong guess cannot pass, and it is
run against every sound asset in the game by the test suite.

Replacements re-encode the user's WAV to Vorbis and patch the payload back in,
updating `SampleRate`, `NumChannels`, `Duration` and `RawPCMDataSize` to match.
Everything before the payload is preserved byte-for-byte, and `upackage` repairs
the offsets the resize moves.
"""

from __future__ import annotations

import io
import os
import re
import struct
import wave
from dataclasses import dataclass

from . import roster, upackage

SOUNDS_DIR = "NBAPlaygrounds/Content/Sounds/"
SOUNDWAVE_CLASS = "SoundWave"

# Formats UE can cook audio to. This title only uses OGG, but recognising the
# others keeps the parser honest if a patch ever introduces one.
KNOWN_FORMATS = ("OGG", "OPUS", "ADPCM", "PCM", "XMA")

BULKDATA_PAYLOAD_AT_END_OF_FILE = 0x0001
BULKDATA_FORCE_INLINE_PAYLOAD = 0x0040

MAX_SCAN = 64            # bytes to search after the property terminator

# Frames handed to the Vorbis encoder at a time. libsndfile overflows its stack
# on a single large write - about 20 seconds of 44.1 kHz stereo is enough to
# take the whole process down with no catchable error - so every write is kept
# well inside the size it is safe at. 65536 frames is ~1.5s at 44.1 kHz.
ENCODE_BLOCK = 65536


class AudioError(ValueError):
    pass


@dataclass
class SoundWave:
    asset: str
    package: upackage.Package
    export_index: int
    blob: bytes
    names: list[str]
    properties: list[roster.Property]
    by_name: dict[str, roster.Property]
    fmt: str
    payload_at: int          # blob offset of the audio payload
    payload_size: int
    header_at: int           # blob offset of the bulk-data header
    bulk_flags: int

    @property
    def payload(self) -> bytes:
        return self.blob[self.payload_at:self.payload_at + self.payload_size]

    @property
    def sample_rate(self) -> int:
        return int(self._value("SampleRate") or 0)

    @property
    def channels(self) -> int:
        return int(self._value("NumChannels") or 0)

    @property
    def duration(self) -> float:
        return float(self._value("Duration") or 0.0)

    @property
    def raw_pcm_size(self) -> int:
        return int(self._value("RawPCMDataSize") or 0)

    @property
    def looping(self) -> bool:
        return bool(self._value("bLooping"))

    def _value(self, key: str):
        prop = self.by_name.get(key)
        return None if prop is None else roster.read_value(self.blob, prop, self.names)


def _class_name(package: upackage.Package, export) -> str:
    if export.class_index < 0:
        entry = package.import_at(export.class_index)
        return package.name_text(entry.object_name[0]) if entry else ""
    return ""


def parse_soundwave(data: bytes, asset: str = "") -> SoundWave | None:
    """Parse a cooked SoundWave, or None if this asset is not one."""
    try:
        package = upackage.read_package(data)
    except (upackage.PackageError, ValueError, struct.error):
        return None

    export_index = -1
    for i, export in enumerate(package.exports):
        if _class_name(package, export) == SOUNDWAVE_CLASS:
            export_index = i
            break
    if export_index < 0:
        return None

    export = package.exports[export_index]
    blob = package.export_blobs[export_index]
    names = package.name_list()
    properties = roster.walk_properties(blob, names, 0)
    if properties is None:
        return None
    by_name = {p.name: p for p in properties if p.array_index == 0}

    end = properties[-1].value_at + properties[-1].size if properties else 0
    end += 8                                    # the terminating "None" FName

    found = _find_format_container(blob, names, end, export.serial_offset)
    if found is None:
        return None
    fmt, header_at, flags, payload_at, payload_size = found

    return SoundWave(asset, package, export_index, blob, names, properties, by_name,
                     fmt, payload_at, payload_size, header_at, flags)


def _find_format_container(blob: bytes, names: list[str], start: int,
                           serial_offset: int):
    """Locate the single-entry format container by validating candidates."""
    limit = min(start + MAX_SCAN, len(blob) - 28)
    for at in range(start, max(start, limit) + 1):
        if at + 4 > len(blob):
            break
        count = struct.unpack_from("<i", blob, at)[0]
        if not 1 <= count <= 8:
            continue
        p = at + 4
        if p + 8 > len(blob):
            continue
        index, number = struct.unpack_from("<ii", blob, p)
        if number != 0 or not 0 <= index < len(names):
            continue
        fmt = names[index]
        if fmt not in KNOWN_FORMATS:
            continue
        p += 8
        if p + 20 > len(blob):
            continue
        flags, elements, size_on_disk = struct.unpack_from("<iii", blob, p)
        offset_in_file = struct.unpack_from("<q", blob, p + 12)[0]
        header_at = p
        p += 20
        if flags & BULKDATA_PAYLOAD_AT_END_OF_FILE:
            continue                            # payload lives outside the export
        if elements != size_on_disk or not 0 < size_on_disk <= len(blob) - p:
            continue
        # The header records where the payload sits in the file; if that does
        # not land exactly on the bytes that follow, this is not the container.
        if offset_in_file != serial_offset + p:
            continue
        if fmt == "OGG" and blob[p:p + 4] != b"OggS":
            continue
        return fmt, header_at, flags, p, size_on_disk
    return None


# --------------------------------------------------------------------------
# decoding and encoding
# --------------------------------------------------------------------------

def _soundfile():
    try:
        import soundfile
    except ImportError as exc:                  # pragma: no cover - env dependent
        raise AudioError(
            "Reading and writing audio needs the 'soundfile' package.\n"
            "Install it with:  pip install soundfile") from exc
    return soundfile


def decode_to_pcm(payload: bytes) -> tuple[bytes, int, int]:
    """Decode compressed audio to 16-bit PCM. Returns (frames, rate, channels)."""
    sf = _soundfile()
    try:
        with sf.SoundFile(io.BytesIO(payload)) as handle:
            rate = handle.samplerate
            channels = handle.channels
            frames = handle.read(dtype="int16", always_2d=True)
    except Exception as exc:
        raise AudioError(f"could not decode the clip: {exc}") from exc
    return frames.tobytes(), rate, channels


def payload_to_wav(payload: bytes) -> bytes:
    """Decode a clip and wrap it as a 16-bit PCM WAV file."""
    pcm, rate, channels = decode_to_pcm(payload)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def read_wav(path: str | os.PathLike) -> tuple:
    """Read any WAV the user supplies. Returns (samples, rate, channels)."""
    sf = _soundfile()
    try:
        samples, rate = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception as exc:
        raise AudioError(f"could not read {os.path.basename(str(path))}: {exc}") from exc
    if samples.size == 0:
        raise AudioError("that file contains no audio")
    return samples, rate, samples.shape[1]


def _open_vorbis_writer(buffer, rate: int, channels: int, quality: float):
    sf = _soundfile()
    out = sf.SoundFile(buffer, "w", samplerate=int(rate), channels=int(channels),
                       format="OGG", subtype="VORBIS")
    try:
        out.set_compression_level(quality)
    except Exception:
        pass                                    # older libsndfile: use the default
    return out


def encode_vorbis(samples, rate: int, quality: float = 0.6) -> bytes:
    """Encode float samples to an Ogg Vorbis stream."""
    buffer = io.BytesIO()
    try:
        with _open_vorbis_writer(buffer, rate, samples.shape[1], quality) as out:
            # Written in blocks: see ENCODE_BLOCK.
            for start in range(0, len(samples), ENCODE_BLOCK):
                out.write(samples[start:start + ENCODE_BLOCK])
    except Exception as exc:
        raise AudioError(f"could not encode the replacement: {exc}") from exc
    return buffer.getvalue()


def encode_file_to_vorbis(path: str | os.PathLike, quality: float = 0.6
                          ) -> tuple[bytes, int, int, int]:
    """Stream a WAV straight into Vorbis.

    Returns (payload, frames, sample rate, channels). Streaming keeps memory
    flat regardless of how long the clip is, and keeps every write inside the
    block size the encoder is safe at.
    """
    sf = _soundfile()
    buffer = io.BytesIO()
    frames = 0
    try:
        with sf.SoundFile(str(path)) as source:
            rate, channels = source.samplerate, source.channels
            if channels < 1 or rate <= 0:
                raise AudioError("that file has no usable audio format")
            with _open_vorbis_writer(buffer, rate, channels, quality) as out:
                for block in source.blocks(blocksize=ENCODE_BLOCK, dtype="float32",
                                           always_2d=True):
                    if len(block) == 0:
                        break
                    out.write(block)
                    frames += len(block)
    except AudioError:
        raise
    except Exception as exc:
        raise AudioError(
            f"could not read {os.path.basename(str(path))}: {exc}") from exc
    if frames == 0:
        raise AudioError("that file contains no audio")
    return buffer.getvalue(), frames, rate, channels


# --------------------------------------------------------------------------
# rebuilding
# --------------------------------------------------------------------------

def build_replacement(original: bytes, wav_path: str | os.PathLike,
                      asset: str = "", quality: float = 0.6) -> tuple[bytes, dict]:
    """Return a rebuilt SoundWave whose audio comes from `wav_path`.

    Returns (asset bytes, info) where info describes the encoded clip.
    """
    wave_asset = parse_soundwave(original, asset)
    if wave_asset is None:
        raise AudioError(f"{asset or 'asset'} is not a sound clip")
    if wave_asset.fmt != "OGG":
        raise AudioError(f"replacing {wave_asset.fmt} clips is not supported")

    payload, frames, rate, channels = encode_file_to_vorbis(wav_path, quality)

    blob = bytearray(wave_asset.blob)

    # Patch the properties that describe the audio, then splice the payload in.
    updates = {
        "SampleRate": int(rate),
        "NumChannels": int(channels),
        "RawPCMDataSize": int(frames * channels * 2),
        "Duration": float(frames) / float(rate) if rate else 0.0,
    }
    applied = {}
    for key, value in updates.items():
        prop = wave_asset.by_name.get(key)
        if prop is None:
            continue
        if prop.type == "IntProperty" and prop.size == 4:
            struct.pack_into("<i", blob, prop.value_at, int(value))
            applied[key] = int(value)
        elif prop.type == "FloatProperty" and prop.size == 4:
            struct.pack_into("<f", blob, prop.value_at, float(value))
            applied[key] = float(value)

    struct.pack_into("<ii", blob, wave_asset.header_at + 4, len(payload), len(payload))
    new_blob = bytes(blob[:wave_asset.payload_at]) + payload + \
        bytes(blob[wave_asset.payload_at + wave_asset.payload_size:])

    package = wave_asset.package
    package.set_export_blob(wave_asset.export_index, new_blob)
    rebuilt = package.to_bytes()

    info = {
        "sample_rate": int(rate),
        "channels": int(channels),
        "frames": int(frames),
        "duration": updates["Duration"],
        "encoded_bytes": len(payload),
        "original_bytes": wave_asset.payload_size,
        "properties_updated": applied,
    }
    return rebuilt, info


# --------------------------------------------------------------------------
# language guessing
# --------------------------------------------------------------------------

LANGUAGES = ("English", "French", "German", "Italian", "Spanish", "Portuguese",
             "Russian", "Japanese", "Korean", "Chinese", "Polish", "Dutch",
             "Turkish", "Arabic", "Not speech", "Unknown")

# Culture codes and words that appear in cooked asset paths.
_LANGUAGE_CODES = {
    "en": "English", "eng": "English", "us": "English", "gb": "English",
    "fr": "French", "fra": "French", "fre": "French",
    "de": "German", "deu": "German", "ger": "German",
    "it": "Italian", "ita": "Italian",
    "es": "Spanish", "esp": "Spanish", "spa": "Spanish", "mx": "Spanish",
    "pt": "Portuguese", "por": "Portuguese", "br": "Portuguese",
    "ru": "Russian", "rus": "Russian",
    "ja": "Japanese", "jp": "Japanese", "jpn": "Japanese",
    "ko": "Korean", "kor": "Korean",
    "zh": "Chinese", "cn": "Chinese", "chi": "Chinese", "zho": "Chinese",
    "pl": "Polish", "pol": "Polish",
    "nl": "Dutch", "nld": "Dutch",
    "tr": "Turkish", "tur": "Turkish",
    "ar": "Arabic", "ara": "Arabic",
}

_LANGUAGE_WORDS = {
    "english": "English", "french": "French", "francais": "French",
    "german": "German", "deutsch": "German", "italian": "Italian",
    "italiano": "Italian", "spanish": "Spanish", "espanol": "Spanish",
    "portuguese": "Portuguese", "brazilian": "Portuguese", "russian": "Russian",
    "japanese": "Japanese", "korean": "Korean", "chinese": "Chinese",
    "mandarin": "Chinese", "polish": "Polish", "dutch": "Dutch",
    "turkish": "Turkish", "arabic": "Arabic",
}

# Folders that are music, crowd noise or effects rather than spoken lines.
_NON_SPEECH_FOLDERS = ("Music", "Ambient", "Ball", "Footsteps", "Board",
                       "Feedback", "Interface", "Body", "Contest", "CrazyEvents")
# Folders that are spoken lines.
_SPEECH_FOLDERS = ("Narrator", "Vocal", "Crowd")


def guess_language(asset: str) -> str:
    """Best-effort language for a clip, from its folder and file name.

    Explicit culture markers win; otherwise clips in obviously non-vocal
    folders are reported as "Not speech" and the rest fall back to the game's
    shipped commentary language.
    """
    relative = asset[len(SOUNDS_DIR):] if asset.startswith(SOUNDS_DIR) else asset
    relative = relative.removesuffix(".uasset")
    parts = [p for p in relative.split("/") if p]
    folder = parts[0] if parts else ""
    stem = parts[-1] if parts else ""

    tokens = [t.lower() for t in re.split(r"[^A-Za-z]+", relative) if t]
    for token in tokens:
        if token in _LANGUAGE_WORDS:
            return _LANGUAGE_WORDS[token]
    # Only trust short codes when they stand alone as a path or name segment,
    # so "Board" does not read as Portuguese.
    segments = [s.lower() for s in re.split(r"[/_.\-]+", relative) if s]
    for segment in segments:
        if segment in _LANGUAGE_CODES:
            return _LANGUAGE_CODES[segment]

    if folder in _NON_SPEECH_FOLDERS:
        return "Not speech"
    if folder in _SPEECH_FOLDERS or stem.upper().startswith("COMMENT"):
        return "English"
    return "Unknown"


@dataclass
class SoundEntry:
    """One clip, as listed in the Audio tab."""
    asset: str
    name: str
    category: str
    sample_rate: int
    channels: int
    duration: float
    payload_bytes: int
    looping: bool = False
    fmt: str = "OGG"

    @property
    def sort_key(self) -> str:
        return self.name.lower()

    @property
    def channel_text(self) -> str:
        return {1: "mono", 2: "stereo"}.get(self.channels, f"{self.channels}ch")


def describe_sound(data: bytes, asset: str) -> SoundEntry | None:
    wave_asset = parse_soundwave(data, asset)
    if wave_asset is None:
        return None
    return SoundEntry(
        asset=asset,
        name=display_name(asset),
        category=category_of(asset),
        sample_rate=wave_asset.sample_rate,
        channels=wave_asset.channels,
        duration=wave_asset.duration,
        payload_bytes=wave_asset.payload_size,
        looping=wave_asset.looping,
        fmt=wave_asset.fmt,
    )


def is_sound_asset(asset: str) -> bool:
    return asset.startswith(SOUNDS_DIR) and asset.endswith(".uasset")


def display_name(asset: str) -> str:
    return asset.rsplit("/", 1)[-1].removesuffix(".uasset")


def category_of(asset: str) -> str:
    relative = asset[len(SOUNDS_DIR):] if asset.startswith(SOUNDS_DIR) else asset
    parts = [p for p in relative.split("/") if p]
    return parts[0] if len(parts) > 1 else "General"


def format_duration(seconds: float) -> str:
    if not seconds or seconds < 0:
        return ""
    minutes, rest = divmod(float(seconds), 60)
    if minutes:
        return f"{int(minutes)}:{rest:04.1f}"
    return f"{rest:.2f}s"
