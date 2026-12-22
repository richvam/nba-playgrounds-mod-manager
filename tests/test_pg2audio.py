"""NBA Playgrounds 2 sound clips: listing, decoding and replacing.

Run: python tests/test_pg2audio.py
Needs the NBA Playgrounds 2 install (auto-detected), which is only read. No mod
manager is built, nothing is played, and all output goes to a temporary folder
(set NBAPG_TEST_TMP to choose where).

Coverage: every clip's header is parsed and compared with its own Vorbis
stream; every 60th clip, plus all the music, is decoded in full; one clip per
category is replaced.
"""

from __future__ import annotations

import collections
import io
import os
import shutil
import struct
import sys
import tempfile
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2, pg2audio, pg2media, pg2pkg, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def stream_facts(ogg: bytes) -> tuple[int, int, int]:
    """(channels, rate, frames) straight from the Ogg pages."""
    channels = ogg[39]
    rate = struct.unpack_from("<I", ogg, 40)[0]
    frames = struct.unpack_from("<q", ogg, ogg.rfind(b"OggS") + 6)[0]
    return channels, rate, frames


def wav_facts(data: bytes) -> tuple[int, int, int]:
    with wave.open(io.BytesIO(data)) as handle:
        return handle.getnchannels(), handle.getframerate(), handle.getnframes()


def write_tone(path: str, seconds: float, rate: int, channels: int, hz: float) -> None:
    t = np.arange(int(seconds * rate)) / rate
    pcm = (np.sin(2 * np.pi * hz * t) * 12000).astype("<i2")
    with wave.open(path, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(np.repeat(pcm[:, None], channels, axis=1).tobytes())


def loudest_hz(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as handle:
        rate = handle.getframerate()
        pcm = np.frombuffer(handle.readframes(handle.getnframes()), "<i2")
        pcm = pcm.reshape(-1, handle.getnchannels())[:, 0].astype(float)
    spectrum = np.abs(np.fft.rfft(pcm * np.hanning(len(pcm))))
    return float(np.argmax(spectrum) * rate / len(pcm))


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; cannot run verification.")
        return 2
    archive = pg2.PG2Archive(root)
    tmp = tempfile.mkdtemp(prefix="pg2audio_", dir=os.environ.get("NBAPG_TEST_TMP"))
    try:
        print("\nlisting every clip")
        paths = pg2media.paths_of_class(archive, ("SoundWave",))
        sounds = pg2audio.build_index(archive)
        check("every SoundWave in the paks is listed",
              len(sounds) == len(paths) > 5800, f"{len(sounds)} of {len(paths)}")
        check("every clip is Ogg Vorbis", {s.codec for s in sounds} == {"OGG"})
        print("      ", dict(collections.Counter(s.category for s in sounds)))

        wrong = []
        for sound in sounds:
            channels, rate, frames = stream_facts(pg2audio.sound_payload(archive, sound.path))
            if (channels, rate) != (sound.channels, sound.sample_rate) \
                    or abs(frames / rate - sound.duration) > 0.03:
                wrong.append(sound.path)
        check("listed channels, rate and duration match every stream", not wrong,
              f"{len(sounds) - len(wrong)}/{len(sounds)} {wrong[:3]}")

        cache = os.path.join(tmp, "sounds.json")
        first = pg2audio.get_index(archive, cache)
        check("the cached index reads back the same",
              os.path.isfile(cache) and pg2audio.get_index(archive, cache) == first == sounds)

        print("\nlanguage guesses")
        by_name = {s.name: s for s in sounds}
        check("music is not speech", by_name["MU_Menu"].language == "Not speech")
        check("commentary is English",
              all(s.language == "English" for s in sounds if s.category == "Narrator"))

        print("\ndecoding")
        chosen = {s.path: s for s in sounds[::60] + [s for s in sounds if s.category == "Music"]}
        bad = []
        for path, sound in chosen.items():
            facts = wav_facts(pg2audio.sound_wav(archive, path))
            if facts[:2] != (sound.channels, sound.sample_rate) \
                    or abs(facts[2] / facts[1] - sound.duration) > 0.03:
                bad.append(path)
        check("sampled clips and all music decode at full length", not bad,
              f"{len(chosen) - len(bad)}/{len(chosen)} {bad[:3]}")
        out = pg2audio.export_wav(archive, by_name["Accept"].path if "Accept" in by_name
                                  else sounds[0].path, os.path.join(tmp, "out", "clip.wav"))
        check("export writes a 16-bit WAV", wave.open(str(out)).getsampwidth() == 2)

        print("\nthe package writer")
        same = 0
        for sound in sounds[::60]:
            uasset, uexp, _ = pg2media.read_split(archive, sound.path)
            header = pg2media.header_of(uasset)
            size, offset = header.exports[0][3:]
            start = offset - header.total_header_size
            blob = uexp[start:start + size]
            parsed, _ = pg2audio.parse_sound(uasset, uexp)
            same += pg2media.rebuild(uasset, uexp, 0, blob, [
                (parsed.header_at + 12, parsed.payload_at)]) == (uasset, uexp)
        check("putting a clip's own bytes back changes nothing",
              same == len(sounds[::60]), f"{same}/{len(sounds[::60])}")

        print("\nreplacing")
        one_each = {s.category: s for s in reversed(sounds)}
        tone = os.path.join(tmp, "tone.wav")
        write_tone(tone, 2.5, 44100, 1, 880.0)
        problems = []
        for category, sound in sorted(one_each.items()):
            before = archive.package(sound.path)
            files, _info = pg2audio.replace_sound(archive, sound.path, tone)
            after = pg2.read_package_420(files[".uasset"], files[".uexp"])
            old, new = (pg2.read_properties(p, 0) for p in (before, after))
            audio_keys = ("SampleRate", "NumChannels", "Duration", "RawPCMDataSize")
            facts = wav_facts(pg2audio.files_to_wav(files))
            if facts[:2] != (1, 44100) or abs(facts[2] / 44100 - 2.5) > 0.03:
                problems.append(f"{category}: audio {facts}")
            if (new["SampleRate"], new["NumChannels"]) != (44100, 1) \
                    or abs(new["Duration"] - 2.5) > 0.01:
                problems.append(f"{category}: properties")
            if {k: v for k, v in old.items() if k not in audio_keys} \
                    != {k: v for k, v in new.items() if k not in audio_keys}:
                problems.append(f"{category}: another property changed")
            if after.bulk_data_start + 4 != len(after.data) \
                    or after.data[-4:] != before.data[-4:] \
                    or after.data[-20:] != before.data[-20:]:
                problems.append(f"{category}: the end of the file moved wrongly")
            if (after.names, after.imports) != (before.names, before.imports):
                problems.append(f"{category}: tables changed")
        check("one clip per category replaced, everything else kept", not problems,
              f"{len(one_each)} categories {problems[:3]}")

        menu = by_name["MU_Menu"].path
        files, info = pg2audio.replace_sound(archive, menu, tone)
        hz = loudest_hz(pg2audio.files_to_wav(files))
        check("the replacement is the sound that was asked for", abs(hz - 880) < 3, f"{hz:.1f} Hz")

        write_tone(tone, 200.0, 48000, 2, 440.0)
        files, info = pg2audio.replace_sound(archive, menu, tone)
        check("a 200 second stereo replacement works",
              abs(info["duration"] - 200) < 0.01
              and wav_facts(pg2audio.files_to_wav(files)) == (2, 48000, 200 * 48000),
              f"{info['encoded_bytes']} bytes")

        pak = os.path.join(tmp, "check_P.pak")
        pg2pkg.write_pak(pak, {menu + ext: data for ext, data in files.items()})
        with upak.PakArchive([pak]) as made:
            back = {ext: made.read(pg2pkg.pak_path(menu + ext)[len(made.mount):])
                    for ext in files}
        check("it survives a trip through a pak", back == files)

        print("\nrefusing bad input")
        junk = os.path.join(tmp, "junk.wav")
        with open(junk, "wb") as handle:
            handle.write(b"this is not audio")
        write_tone(tone, 0.5, 44100, 4, 440.0)
        for label, path, source in (("a file that is not audio", menu, junk),
                                    ("a four-channel file", menu, tone),
                                    ("an asset that is not a clip",
                                     "Audio/Music/MU_Menu_Cue", junk)):
            try:
                pg2audio.replace_sound(archive, path, source)
                check(f"{label} is refused", False)
            except pg2audio.AudioError as exc:
                check(f"{label} is refused", True, str(exc)[:70])
    finally:
        archive.close()
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed: {FAILURES}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
