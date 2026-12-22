"""NBA Playgrounds 2 sound clips: list, decode, replace.

PG2 cooks every clip the way PG1 does, to one inline Ogg Vorbis stream, so the
decoder and the encoder in `audio` are used as they are. What differs is the
wrapping: a split 4.20 package, and a fixed header between the tagged
properties and the audio that is the same in all 5,867 clips:

    i32 0            no object guid
    i32 1            bCooked
    i32 1            one cooked format
    FName "OGG"
    i32 0x48         bulk flags: inline, single element
    i32 size, i32 size, i64 file offset
    <Ogg Vorbis stream>
    FGuid            CompressedDataGuid

No clip keeps audio in a `.ubulk`. `CompressedDataGuid` keys the editor's
derived data cache; it is left alone when a clip is replaced.

`RawPCMDataSize` is not a measure of the cooked audio here: most clips were
resampled for cooking (commentary to 32 kHz) and the property still records the
44.1 kHz original. `Duration`, `SampleRate` and `NumChannels` do match the
stream.
"""

from __future__ import annotations

import os
import struct
from dataclasses import asdict, dataclass
from pathlib import Path

from . import audio, pg2, pg2media, upak

SOUNDWAVE_CLASS = "SoundWave"
CACHE_VERSION = 1
HEAD_BYTES = 4096                # properties and the format header fit well inside
_CONTAINER = struct.Struct("<iiiiiiiiq")
_GUID_SIZE = 16

AudioError = audio.AudioError
format_duration = audio.format_duration
LANGUAGES = audio.LANGUAGES

# Leading folders that say which release a clip came in, not what it is.
_PACKS = {"_DLC1": "DLC 1", "_DLC2": "DLC 2", "_DLC3": "DLC 3",
          "_DLC_PG1": "Playgrounds 1 courts"}


@dataclass
class PG2Sound:
    """One clip as listed. `path` is a content path without extension."""
    path: str
    name: str
    category: str            # Narrator, Music, Interface, ...
    group: str               # the folder below that, "" when there is none
    pack: str                # "" for the base game
    language: str            # a guess, see `guess_language`
    duration: float
    channels: int
    sample_rate: int
    codec: str
    payload_bytes: int
    looping: bool = False

    @property
    def sort_key(self) -> str:
        return self.name.lower()

    @property
    def channel_text(self) -> str:
        return {1: "mono", 2: "stereo"}.get(self.channels, f"{self.channels}ch")


@dataclass
class ParsedSound:
    """Where the audio sits inside a SoundWave export."""
    codec: str
    properties: dict
    header_at: int           # blob offset of the bulk flags
    payload_at: int
    payload_size: int


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

def _parse(names: list[str], blob: bytes, serial_offset: int) -> ParsedSound:
    """Read an export's head. `blob` may be cut short after the header."""
    pkg = pg2.Package420(names, [], [], b"", b"", 0, 0, 0)
    properties: dict = {}
    try:
        end = pg2._parse_tags(pkg, blob, 0, properties)
        (guid, cooked, formats, name, number,
         flags, elements, size, offset) = _CONTAINER.unpack_from(blob, end)
    except (struct.error, IndexError, pg2.PG2Error) as exc:
        raise AudioError(f"the sound does not parse: {exc}") from exc
    payload_at = end + _CONTAINER.size
    codec = names[name] if 0 <= name < len(names) else ""
    if (guid, cooked, formats, number) != (0, 1, 1, 0) or codec not in audio.KNOWN_FORMATS:
        raise AudioError("the sound's format header is not the expected one")
    if (flags & (pg2.BULKDATA_PAYLOAD_AT_END_OF_FILE | pg2.BULKDATA_PAYLOAD_IN_SEPARATE_FILE)
            or elements != size or size <= 0 or offset != serial_offset + payload_at):
        raise AudioError("the sound's audio is not stored inline")
    return ParsedSound(codec, properties, end + 20, payload_at, size)


def _locate(uasset: bytes) -> tuple[pg2media.Header420, int]:
    found = pg2media.find_export(uasset, (SOUNDWAVE_CLASS,))
    if found is None:
        raise AudioError("this asset is not a sound clip")
    return pg2media.header_of(uasset), found[0]


def _blob_of(uasset: bytes, uexp: bytes) -> tuple[pg2media.Header420, int, bytes, int]:
    header, index = _locate(uasset)
    size, offset = header.exports[index][3:]
    start = offset - header.total_header_size
    return header, index, uexp[start:start + size], offset


def parse_sound(uasset: bytes, uexp: bytes) -> tuple[ParsedSound, bytes]:
    """(description, compressed audio) of a SoundWave package."""
    header, _index, blob, offset = _blob_of(uasset, uexp)
    parsed = _parse(header.names, blob, offset)
    payload = blob[parsed.payload_at:parsed.payload_at + parsed.payload_size]
    if len(payload) != parsed.payload_size \
            or (parsed.codec == "OGG" and payload[:4] != b"OggS"):
        raise AudioError("the sound's audio is damaged")
    return parsed, payload


def sound_payload(archive: pg2.PG2Archive, path: str) -> bytes:
    """The clip's own compressed file (a complete `.ogg`)."""
    uasset, uexp, _ = pg2media.read_split(archive, path)
    return parse_sound(uasset, uexp)[1]


def files_to_wav(files: dict[str, bytes]) -> bytes:
    """WAV of a package given as `{".uasset": ..., ".uexp": ...}`."""
    return audio.payload_to_wav(parse_sound(files[".uasset"], files[".uexp"])[1])


def sound_wav(archive: pg2.PG2Archive, path: str) -> bytes:
    """The shipped clip as a 16-bit WAV, for `playback.AudioPlayer.play_wav`."""
    return audio.payload_to_wav(sound_payload(archive, path))


def export_wav(archive: pg2.PG2Archive, path: str, destination: str | os.PathLike) -> Path:
    destination = Path(destination)
    data = sound_wav(archive, path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return destination


# --------------------------------------------------------------------------
# listing
# --------------------------------------------------------------------------

def _place(path: str) -> tuple[str, str, str]:
    """(category, group, pack) from a content path."""
    parts = path.split("/")
    pack = _PACKS.get(parts[0], "")
    if pack:
        parts = parts[1:]
    if parts and parts[0] in ("Audio", "Sounds"):
        parts = parts[1:]
    folders = parts[:-1]
    return (folders[0] if folders else "General",
            "/".join(folders[1:]), pack)


def guess_language(path: str) -> str:
    """Best guess at a clip's language.

    PG2 ships one set of recordings and no culture folders, so this comes down
    to whether the folder holds speech. Unlike the PG1 guess it never looks at
    the file name: commentary names players, and "Alex_English" or a stray
    "it" says nothing about the language.
    """
    category, group, _pack = _place(path)
    for folder in [category, *group.split("/")]:
        word = audio._LANGUAGE_WORDS.get(folder.lower())
        if word:
            return word
    if category in ("Narrator", "Vocal"):
        return "English"
    return "Not speech"


def _read_head(archive: pg2.PG2Archive, rel: str, limit: int) -> bytes:
    """The start of a pak file, without inflating the rest of it."""
    pak, entry = archive.files[rel]
    handle = archive._handles.get(pak)
    if handle is None:
        handle = archive._handles[pak] = open(pak, "rb")
    return upak.read_entry(handle, entry, limit)


def describe(archive: pg2.PG2Archive, path: str) -> PG2Sound:
    """List entry for one clip, reading only the head of its `.uexp`."""
    header, index = _locate(archive.read_file(path + ".uasset"))
    _size, offset = header.exports[index][3:]
    start = offset - header.total_header_size
    head = _read_head(archive, path + ".uexp", start + HEAD_BYTES)[start:]
    parsed = _parse(header.names, head, offset)
    category, group, pack = _place(path)
    return PG2Sound(
        path=path, name=path.rsplit("/", 1)[-1], category=category, group=group,
        pack=pack, language=guess_language(path),
        duration=float(parsed.properties.get("Duration") or 0.0),
        channels=int(parsed.properties.get("NumChannels") or 0),
        sample_rate=int(parsed.properties.get("SampleRate") or 0),
        codec=parsed.codec, payload_bytes=parsed.payload_size,
        looping=bool(parsed.properties.get("bLooping")))


def build_index(archive: pg2.PG2Archive, progress=None) -> list[PG2Sound]:
    """Every sound clip in the game, sorted by name.

    `progress(done, total)` may return False to stop (raises KeyboardInterrupt).
    """
    paths = pg2media.paths_of_class(archive, (SOUNDWAVE_CLASS,))
    sounds = []
    for i, path in enumerate(paths):
        try:
            sounds.append(describe(archive, path))
        except AudioError:
            pass                        # not a clip this module can play
        if progress is not None and (i % 200 == 0 or i == len(paths) - 1):
            if progress(i + 1, len(paths)) is False:
                raise KeyboardInterrupt("sound scan cancelled")
    sounds.sort(key=lambda s: s.sort_key)
    return sounds


def get_index(archive: pg2.PG2Archive, cache: str | os.PathLike | None = None,
              progress=None) -> list[PG2Sound]:
    """`build_index`, reusing the JSON file `cache` until the paks change."""
    if cache:
        rows = pg2media.load_cache(Path(cache), CACHE_VERSION, archive)
        if rows is not None:
            try:
                return [PG2Sound(**row) for row in rows]
            except TypeError:
                pass
    sounds = build_index(archive, progress)
    if cache:
        pg2media.save_cache(Path(cache), CACHE_VERSION, archive, [asdict(s) for s in sounds])
    return sounds


# --------------------------------------------------------------------------
# replacing
# --------------------------------------------------------------------------

def build_replacement(uasset: bytes, uexp: bytes, wav_path: str | os.PathLike,
                      quality: float = 0.6) -> tuple[dict[str, bytes], dict]:
    """Rebuild a SoundWave around the audio in `wav_path`.

    Returns (`{".uasset": ..., ".uexp": ...}`, info). The clip may have any
    length and sample rate, mono or stereo. Volume, looping, sound class and
    everything else about the clip stay as shipped.
    """
    header, index, blob, offset = _blob_of(uasset, uexp)
    parsed = _parse(header.names, blob, offset)
    if parsed.codec != "OGG":
        raise AudioError(f"replacing {parsed.codec} clips is not supported")

    payload, frames, rate, channels = audio.encode_file_to_vorbis(wav_path, quality)
    if channels > 2:
        raise AudioError(f"the file has {channels} channels; use a mono or stereo one")

    duration = frames / rate
    values = {"SampleRate": int(rate), "NumChannels": int(channels),
              "RawPCMDataSize": int(frames * channels * 2), "Duration": float(duration)}
    out = bytearray(blob[:parsed.payload_at])
    applied = {}
    for tag in pg2media.walk_tags(header.names, blob)[0]:
        if tag.name in values and tag.size == 4:
            struct.pack_into("<f" if tag.type == "FloatProperty" else "<i",
                             out, tag.value_at, values[tag.name])
            applied[tag.name] = values[tag.name]
    struct.pack_into("<ii", out, parsed.header_at + 4, len(payload), len(payload))
    new_blob = bytes(out) + payload + blob[parsed.payload_at + parsed.payload_size:]

    new_uasset, new_uexp = pg2media.rebuild(
        uasset, uexp, index, new_blob, [(parsed.header_at + 12, parsed.payload_at)])
    parse_sound(new_uasset, new_uexp)          # never hand back something unreadable
    info = {"sample_rate": rate, "channels": channels, "frames": frames,
            "duration": duration, "encoded_bytes": len(payload),
            "original_bytes": parsed.payload_size, "properties_updated": applied}
    return {".uasset": new_uasset, ".uexp": new_uexp}, info


def replace_sound(archive: pg2.PG2Archive, path: str, wav_path: str | os.PathLike,
                  quality: float = 0.6) -> tuple[dict[str, bytes], dict]:
    """`build_replacement` starting from the shipped clip."""
    uasset, uexp, _ = pg2media.read_split(archive, path)
    return build_replacement(uasset, uexp, wav_path, quality)
