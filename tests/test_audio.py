"""Sound clip extraction, replacement and the audio queue, against the real install.

Parses every SoundWave the game ships, checks the decoded audio agrees with the
values the asset itself declares, and exercises queue / apply / restore. Creates
and then removes only the manager's own override pak. Run:

    python tests/test_audio.py
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import audio, gamepath, modmanager, upackage, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root)
    print(f"game root: {mm.game_root}")
    if mm.mod_count or mm.audio_queue_count or mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_count} mod(s), "
              f"{mm.audio_queue_count} queued.")
        return 2

    tmp = tempfile.mkdtemp(prefix="nbapg_audio_")
    try:
        print("\nparsing every sound asset")
        assets = sorted(n for n in mm.archive.names() if audio.is_sound_asset(n))
        waves = 0
        ogg = 0
        formats: set[str] = set()
        bad: list[str] = []
        for asset in assets:
            parsed = audio.parse_soundwave(mm.read_original(asset), asset)
            if parsed is None:
                continue                     # cues, sound classes and mixes
            waves += 1
            formats.add(parsed.fmt)
            if parsed.payload[:4] == b"OggS":
                ogg += 1
            else:
                bad.append(asset)
            if parsed.sample_rate <= 0 or parsed.channels <= 0:
                bad.append(asset)
        check("sound assets found", len(assets) > 2000, f"{len(assets)} assets")
        check("SoundWaves parsed", waves > 2000, f"{waves} clips")
        check("every payload is a real Ogg stream", ogg == waves and not bad,
              f"{ogg}/{waves}")
        check("only the OGG format is used", formats == {"OGG"}, str(formats))

        print("\ndecoded audio agrees with the asset's own numbers")
        sample = [a for a in assets if "COMMENT_ACTION_00" in a][:12]
        agreed = 0
        for asset in sample:
            parsed = audio.parse_soundwave(mm.read_original(asset), asset)
            if parsed is None:
                continue
            with wave.open(io.BytesIO(audio.payload_to_wav(parsed.payload))) as handle:
                frames = handle.getnframes()
                rate = handle.getframerate()
                channels = handle.getnchannels()
            same_rate = rate == parsed.sample_rate
            same_channels = channels == parsed.channels
            same_raw = frames * channels * 2 == parsed.raw_pcm_size
            same_duration = abs(frames / rate - parsed.duration) < 0.02
            if same_rate and same_channels and same_raw and same_duration:
                agreed += 1
        check("decoded rate, channels, size and duration all match",
              agreed == len(sample), f"{agreed}/{len(sample)} clips")

        print("\nlanguage guessing and tagging")
        music = next(a for a in assets if "/Music/MU_" in a)
        comment = next(a for a in assets if "COMMENT_ACTION_00_00" in a)
        check("music is not treated as speech",
              audio.guess_language(music) == "Not speech", audio.guess_language(music))
        check("commentary guesses a spoken language",
              audio.guess_language(comment) == "English", audio.guess_language(comment))
        check("a folder named Board is not read as Portuguese",
              audio.guess_language(
                  "NBAPlaygrounds/Content/Sounds/Board/x.uasset") == "Not speech")
        check("an explicit culture code wins",
              audio.guess_language(
                  "NBAPlaygrounds/Content/Sounds/Vocal/fr/line.uasset") == "French")

        check("untagged clip reports the guess", not mm.is_language_tagged(comment))
        mm.set_language(comment, "Spanish")
        check("manual tag is remembered",
              mm.language_of(comment) == "Spanish" and mm.is_language_tagged(comment))
        reopened = modmanager.ModManager(root)
        check("tag survives a restart", reopened.language_of(comment) == "Spanish",
              reopened.language_of(comment))
        reopened.close()
        mm.set_language(comment, None)
        check("tag clears back to the guess",
              mm.language_of(comment) == "English" and not mm.is_language_tagged(comment))

        print("\nWAV export")
        out = os.path.join(tmp, "clip.wav")
        mm.export_wav(comment, out)
        with wave.open(out) as handle:
            check("exported WAV is 16-bit PCM",
                  handle.getsampwidth() == 2 and handle.getnframes() > 0,
                  f"{handle.getnchannels()}ch {handle.getframerate()}Hz "
                  f"{handle.getnframes()} frames")

        print("\nqueueing a replacement")
        other = next(a for a in assets if "COMMENT_ACTION_01_00" in a)
        replacement = os.path.join(tmp, "replacement.wav")
        mm.export_wav(other, replacement)
        entry = mm.queue_audio(comment, replacement)
        check("queue records the source", entry["source_name"] == "replacement.wav")
        check("clip reports as queued", mm.is_queued(comment))
        check("queueing does not touch the game", not mm.mod_pak_path.exists())
        check("queueing is not an applied mod", mm.audio_mod_count == 0)

        original_wave = audio.parse_soundwave(mm.read_original(comment), comment)
        queued_wave = audio.parse_soundwave(
            mm._queue_file(comment).read_bytes(), comment)
        check("staged clip carries the new audio",
              abs(queued_wave.duration - entry["duration"]) < 0.01
              and queued_wave.duration != original_wave.duration,
              f"{queued_wave.duration:.2f}s vs original {original_wave.duration:.2f}s")
        check("staged package round-trips",
              upackage.read_package(mm._queue_file(comment).read_bytes()).to_bytes()
              == mm._queue_file(comment).read_bytes())

        print("\nlong clips encode without taking the process down")
        # libsndfile overflows its stack on a single large write - about 20
        # seconds of 44.1 kHz stereo - which killed the app outright rather
        # than raising. The encoder writes in blocks; this proves it holds for
        # a clip far past that threshold.
        long_clip = max((a for a in assets if "/Music/" in a),
                        key=lambda a: (audio.parse_soundwave(mm.read_original(a), a)
                                       or audio.SoundEntry("", "", "", 0, 0, 0, 0)).duration)
        long_wave = audio.parse_soundwave(mm.read_original(long_clip), long_clip)
        check("found a clip past the danger threshold", long_wave.duration > 30,
              f"{audio.display_name(long_clip)} {long_wave.duration:.1f}s")

        long_wav = os.path.join(tmp, "long.wav")
        mm.export_wav(long_clip, long_wav)
        payload, frames, rate, channels = audio.encode_file_to_vorbis(long_wav)
        check("a long clip encodes to Vorbis", payload[:4] == b"OggS",
              f"{len(payload)} bytes from {frames} frames")
        check("encoded length matches the source",
              abs(frames / rate - long_wave.duration) < 0.05,
              f"{frames / rate:.2f}s vs {long_wave.duration:.2f}s")

        long_entry = mm.queue_audio(long_clip, long_wav)
        staged = audio.parse_soundwave(mm._queue_file(long_clip).read_bytes(), long_clip)
        check("a long replacement queues and keeps its length",
              abs(staged.duration - long_wave.duration) < 0.05,
              f"{staged.duration:.2f}s")
        check("the long staged package round-trips",
              upackage.read_package(mm._queue_file(long_clip).read_bytes()).to_bytes()
              == mm._queue_file(long_clip).read_bytes())
        mm.unqueue_audio(long_clip)

        print("\nA/B against the original")
        played = mm.sound_wav(comment)
        true_original = mm.sound_wav(comment, modded=False)
        check("Play uses the queued replacement", played != true_original)
        check("Original stays the shipped clip",
              true_original == audio.payload_to_wav(original_wave.payload))

        print("\napplying")
        applied, errors = mm.apply_audio_mods()
        check("apply reported no errors", applied == 1 and not errors, str(errors))
        check("clip is now a mod", mm.audio_mod_count == 1 and mm.is_modded(comment))
        check("original was backed up first", mm._backup_file(comment).is_file(),
              f"{mm._backup_file(comment).stat().st_size} bytes")
        check("backup matches the shipped asset",
              mm._backup_file(comment).read_bytes() == mm.read_original(comment))
        check("override pak written", mm.mod_pak_path.is_file())

        combined = upak.PakArchive(mm.pak_paths + [str(mm.mod_pak_path)])
        check("mod pak wins for the clip",
              combined.source_pak(comment) == str(mm.mod_pak_path))
        in_game = audio.parse_soundwave(combined.read(comment), comment)
        check("the game sees the replacement audio",
              abs(in_game.duration - entry["duration"]) < 0.01,
              f"{in_game.duration:.2f}s")
        check("the game's copy is a valid Ogg", in_game.payload[:4] == b"OggS")
        check("untouched clips still come from the game",
              combined.source_pak(other) != str(mm.mod_pak_path))
        combined.close()

        print("\nrestoring keeps the queue")
        restored = mm.restore_audio()
        check("restore reported the clip", restored == 1, str(restored))
        check("no audio mods left", mm.audio_mod_count == 0)
        check("queued replacement is kept", mm.audio_queue_count == 1)
        check("override pak removed", not mm.mod_pak_path.exists())
        check("clip reads as the original again",
              mm.read_effective(comment) == mm.read_original(comment))

        again, _ = mm.apply_audio_mods()
        check("the kept queue can be applied again", again == 1, str(again))
        mm.restore_audio()

        print("\nremoving a queued replacement")
        check("remove drops it", mm.unqueue_audio(comment) and mm.audio_queue_count == 0)
        check("staged file deleted", not mm._queue_file(comment).is_file())

        print("\nrejecting bad input")
        junk = os.path.join(tmp, "junk.wav")
        with open(junk, "wb") as handle:
            handle.write(b"this is not audio")
        try:
            mm.queue_audio(comment, junk)
            check("a non-WAV file is rejected", False, "no error raised")
        except modmanager.ModManagerError:
            check("a non-WAV file is rejected", True)
        check("nothing was queued after the failure", mm.audio_queue_count == 0)

        cue = next((a for a in assets
                    if audio.parse_soundwave(mm.read_original(a), a) is None), None)
        if cue:
            try:
                mm.sound_payload(cue)
                check("a non-clip asset is rejected", False, "no error raised")
            except modmanager.ModManagerError:
                check("a non-clip asset is rejected", True, cue.rsplit("/", 1)[-1])

        print("\nstale override pak is cleaned up on start")
        mm.mod_pak_path.write_bytes(b"stale")
        fresh = modmanager.ModManager(root)
        check("a pak with no mods behind it is removed", not fresh.mod_pak_path.exists())
        fresh.close()

    finally:
        try:
            mm.restore_audio()
            mm.clear_audio_queue()
            if mm.mod_count or mm.mod_pak_path.exists():
                mm.restore_all()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    check("install left clean",
          mm.mod_count == 0 and mm.audio_queue_count == 0
          and not mm.mod_pak_path.exists())
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
