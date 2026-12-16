#!/usr/bin/env python3
"""Burn a finalized Audio CD from audio files in the supplied order."""

import argparse
import audio_tools as tools
import re
import shutil
import subprocess
import tempfile
import unicodedata
import wave
from pathlib import Path


def blank_disc_capacity(wodim, device):
    properties = subprocess.check_output(
        ["udevadm", "info", "-q", "property", "-n", device], text=True, stderr=subprocess.PIPE
    ).splitlines()
    if "ID_CDROM_CD_R=1" not in properties:
        raise ValueError(f"{device} does not report CD-R writing support.")
    if not {"ID_CDROM_MEDIA_CD_R=1", "ID_CDROM_MEDIA_STATE=blank"} <= set(properties):
        raise ValueError(f"Insert a blank CD-R in {device}.")
    report = subprocess.check_output([wodim, f"dev={device}", "-atip"], text=True, stderr=subprocess.PIPE)
    lead_out = re.search(r"ATIP start of lead out:\s*(\d+)", report)
    if not lead_out:
        raise ValueError("Could not determine the CD-R capacity.")
    return int(lead_out[1])


def arrange_tracks(tracks):
    while True:
        for index, source in enumerate(tracks, start=1):
            print(f"{index:02}. {source.name}")
        order = input("Enter track numbers in the new order, or press Enter to keep this order: ").split()
        if not order:
            return tracks
        if all(number.isascii() and number.isdecimal() and len(number) <= 2 for number in order):
            indices = [int(number) for number in order]
            if sorted(indices) == list(range(1, len(tracks) + 1)):
                tracks = [tracks[index - 1] for index in indices]
                continue
        print("Use every track number exactly once, separated by spaces.")


def cue_title(source, index):
    title = "".join(character for character in source.stem if character.isprintable())
    title = title.replace('"', "'")
    # CD-Text written by wodim uses a single-byte character set.
    try:
        title.encode("latin-1")
    except UnicodeEncodeError:
        title = unicodedata.normalize("NFKD", title).encode("latin-1", errors="ignore").decode("latin-1")
    return title.strip() or f"Track {index:02}"


def wodim_path():
    bundled = Path.home() / ".local/opt/disc-burner/usr/bin/wodim"
    return shutil.which("wodim") or (str(bundled) if bundled.is_file() else None)


def convert_track(source, target):
    # Measure the exact stereo mix we'll quantize. Float PCM preserves overshoots.
    mix = target.with_suffix(".f32")
    scan = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info",
         "-i", str(source.resolve(strict=True)), "-map", "0:a:0",
         "-af", "aformat=sample_fmts=dbl:sample_rates=44100:channel_layouts=stereo,"
                "ebur128=peak=sample+true:framelog=verbose",
         "-f", "f32le", str(mix)],
        check=True, stderr=subprocess.PIPE, text=True, errors="replace",
    )
    summary = scan.stderr.rsplit("Summary:", 1)[-1]
    peaks = re.findall(r"(?:Sample|True) peak:\s+Peak:\s+(-?\d+(?:\.\d+)?|-inf) dBFS", summary)
    if len(peaks) != 2:
        raise ValueError("FFmpeg could not measure both sample and true peaks.")
    peak = max(map(float, peaks))
    # The meter rounds to tenths. Treat a reported 0.0 dB as full scale.
    reduction = peak + 1.0 if peak >= 0 else 0.0
    gain = ["-af", f"volume=-{reduction:.1f}dB"] if reduction else []
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", "44100",
         "-ac", "2", "-i", str(mix), *gain, "-c:a", "pcm_s16le", str(target)],
        check=True, stderr=subprocess.PIPE, text=True, errors="replace",
    )
    mix.unlink()
    return reduction


def prepare_tracks(sources, work, capacity, progress, *, names=None):
    cue = ['TITLE "Audio CD"', 'FILE "disc.wav" WAVE']
    sectors = 0
    corrections = []
    starts = [0]
    with wave.open(str(work / 'disc.wav'), 'wb') as disc:
        disc.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
        for index, source in enumerate(sources, start=1):
            progress(index, source)
            target = work / f"{index:02}.wav"
            name = names[index - 1] if names is not None else source.name
            reduction = convert_track(source, target)
            if reduction:
                corrections.append(f"{index:02}. Reduced by {reduction:.1f} dB  {name}")
            with wave.open(str(target)) as audio:
                frames = audio.getnframes()
                if frames < 4 * 44100:
                    raise ValueError(f"Track {index} must be at least four seconds long.")
                minutes, offset = divmod(sectors, 60 * 75)
                seconds, frame = divmod(offset, 75)
                title = cue_title(Path(name), index)
                cue.extend([f"  TRACK {index:02} AUDIO", f'    TITLE "{title}"',
                            f"    INDEX 01 {minutes:02}:{seconds:02}:{frame:02}"])
                sectors += (frames + 587) // 588
                starts.append(sectors * 588)
                if capacity is not None and sectors > capacity:
                    raise ValueError("These tracks exceed the capacity of the inserted CD-R.")
                while chunk := audio.readframes(44100):
                    disc.writeframesraw(chunk)
                disc.writeframesraw(bytes((-frames % 588) * 4))
            target.unlink()

    (work / "disc.cue").write_text("\n".join(cue) + "\n", encoding="latin-1")
    minutes, seconds = divmod((sectors + 74) // 75, 60)
    return sectors, f"{minutes}:{seconds:02}", corrections, starts


def burn_command(wodim, device, sectors, speed=None):
    if sectors > blank_disc_capacity(wodim, device):
        raise ValueError("These tracks exceed the capacity of the inserted CD-R.")
    # Leave room for wodim's SCSI allocations under an 8 MiB memlock limit.
    speed_args = [f"speed={speed}"] if speed else []
    return [wodim, "-v", f"dev={device}", "fs=2m", *speed_args, "-dao", "-text", "cuefile=disc.cue"]


def print_track(index, source):
    print(f"{index:02}. {source.name}  [CD-Text: {cue_title(source, index)}]", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="/dev/sr1", help="CD writer (default: /dev/sr1)")
    parser.add_argument("--speed", type=int, choices=tools.SPEEDS, help="requested write speed (default: auto)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verify", action="store_true", help="compare an existing CD with the supplied tracks")
    modes.add_argument("--preview", type=int, metavar="TRACK", help="preview a converted track without burning")
    parser.add_argument("--start", default="0:00", help="preview from M:SS")
    parser.add_argument("--output", type=Path, help="save preview as a new WAV instead of playing")
    modes.add_argument("--check", action="store_true", help="prepare and check tracks without burning")
    parser.add_argument("tracks", nargs="+", type=Path, help="audio files in playback order")
    args = parser.parse_args()
    if len(args.tracks) > 99:
        parser.error("An Audio CD can hold up to 99 tracks.")

    wodim = wodim_path()
    if args.preview is None and (args.output or args.start != "0:00"):
        parser.error("--output and --start require --preview")
    writing = not args.verify and args.preview is None and not args.check
    if not shutil.which("ffmpeg") or ((writing or args.check) and not wodim):
        parser.exit(1, "Audio CD burning requires wodim and ffmpeg.\n")

    try:
        capacity = blank_disc_capacity(wodim, args.device) if writing or args.check else None
        sources = arrange_tracks(args.tracks) if writing else args.tracks
        with tempfile.TemporaryDirectory(prefix="audio-cd-") as directory:
            work = Path(directory)
            sectors, duration, corrections, starts = prepare_tracks(sources, work, capacity, print_track)
            print("Peak protection applied:" if corrections else "Peak check: no correction needed.")
            for line in corrections:
                print(line)
            print(f"{len(sources)} track(s), {duration} total, burner {args.device}.")
            if args.preview is not None:
                path = args.output or work / "preview.wav"
                tools.preview(work / "disc.wav", starts, args.preview, tools.timestamp(args.start), path)
                if args.output:
                    print(f"Saved {path}")
                else:
                    subprocess.run(tools.play_command(path), check=True)
                return
            if args.check:
                return
            if writing:
                print(f"Requested speed: {str(args.speed) + 'x' if args.speed else 'auto'}")
                if input("Burn and finalize this Audio CD? [y/N] ").strip().lower() != "y":
                    return
                command = burn_command(wodim, args.device, sectors, args.speed)
                subprocess.run(command, cwd=work, check=True)
                print("CD finalized. Reading back audio...", flush=True)
            print(tools.verify(args.device, work, starts, lambda cmd: subprocess.run(cmd).returncode == 0))
    except (EOFError, OSError, ValueError, subprocess.CalledProcessError, wave.Error) as error:
        parser.exit(1, f"Audio CD: {getattr(error, 'stderr', None) or error}\n")


if __name__ == "__main__":
    main()
