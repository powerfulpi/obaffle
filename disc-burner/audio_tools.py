"""Preview the prepared CD image and compare it with an audio CD read-back."""

import json
import re
import subprocess
import shutil
import wave

RATE = 44100
FRAME = 4  # stereo 16-bit PCM
SPEEDS = (4, 8, 12, 16, 24, 32, 40, 48, 52)


def timestamp(value):
    match = re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])", value or "0:00")
    if not match:
        raise ValueError("Enter a time such as 1:23.")
    return int(match[1]) * 60 + int(match[2])


def preview(image, starts, track, seconds, destination):
    """Copy one track from the exact image, without overwriting existing files."""
    if not 1 <= track < len(starts):
        raise ValueError("Select a track in the write set.")
    start = starts[track - 1] + seconds * RATE
    remaining = starts[track] - start
    if seconds < 0 or remaining <= 0:
        raise ValueError("Preview time is outside this track.")
    with wave.open(str(image)) as source, destination.open("xb") as output:
        source.setpos(start)
        with wave.open(output, "wb") as clip:
            clip.setparams(source.getparams())
            clip.setnframes(remaining)
            while remaining:
                data = source.readframes(min(RATE, remaining))
                if not data:
                    raise ValueError("Incomplete preview image.")
                clip.writeframesraw(data)
                remaining -= len(data) // FRAME


def play_command(path):
    if not shutil.which("ffplay"):
        raise ValueError("Playback needs ffplay. Save a WAV instead.")
    return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", str(path)]


def check_layout(device, starts):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "libcdio", "-show_entries",
         "chapter=start_time,end_time", "-of", "json", device],
        capture_output=True, text=True, errors="replace", timeout=45,
    )
    if probe.returncode:
        raise ValueError(probe.stderr.strip() or "Cannot read audio CD track list.")
    tracks = json.loads(probe.stdout).get("chapters", [])
    if len(tracks) != len(starts) - 1:
        raise ValueError(f"Expected {len(starts) - 1} tracks, found {len(tracks)}.")
    for index, track in enumerate(tracks):
        bounds = [round(float(track.get(key, -1)) * RATE) for key in ("start_time", "end_time")]
        if bounds != starts[index:index + 2]:
            raise ValueError(f"Track {index + 1} timing differs. Check files and order.")


def read_command(device, output, frames):
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-stats",
            "-xerror", "-f", "libcdio", "-paranoia_mode", "verify+overlap", "-i", device,
            "-map", "0:a:0", "-t", f"{frames / RATE:.9f}", "-c:a", "pcm_s16le", "-f", "s16le", str(output)]


def drive_offset(source, actual):
    # Drive read/write offsets can shift the entire recording by a few sectors.
    # Only accept a unique, frame-aligned match, never re-sync after a glitch.
    margin = 4 * 588
    for fraction in (1, 3, 5, 7, 9):
        pos = source.getnframes() * fraction // 10
        if pos < margin or pos + margin + 4096 > source.getnframes():
            continue
        source.setpos(pos)
        sample = source.readframes(4096)
        actual.seek((pos - margin) * FRAME)
        window = actual.read(len(sample) + 2 * margin * FRAME)
        match = window.find(sample)
        if match >= 0 and match % FRAME == 0 and window.rfind(sample) == match:
            return match // FRAME - margin
    return 0


def compare(image, raw, starts):
    """Compare all overlapping PCM frames and report any unverified edges."""
    size = raw.stat().st_size
    if size != starts[-1] * FRAME:
        raise ValueError(f"Length mismatch: expected {starts[-1]} frames, read {size // FRAME}.")
    with wave.open(str(image)) as source, raw.open("rb") as actual:
        offset = drive_offset(source, actual)
        first = max(0, -offset)
        end = starts[-1] - max(0, offset)
        actual.seek((first + offset) * FRAME)
        source.setpos(first)
        for index, (start, stop) in enumerate(zip(starts, starts[1:]), 1):
            pos = max(start, first)
            while pos < min(stop, end):
                expected = source.readframes(min(RATE, min(stop, end) - pos))
                if not expected:
                    raise ValueError("Incomplete reference image.")
                got = actual.read(len(expected))
                if len(got) != len(expected):
                    raise ValueError("Incomplete disc read.")
                if got != expected:
                    diff = next(i for i, pair in enumerate(zip(expected, got)) if pair[0] != pair[1])
                    seconds = (pos - start + diff // FRAME) / RATE
                    raise ValueError(f"Track {index:02} at {int(seconds // 60)}:{seconds % 60:06.3f} differs.")
                pos += len(expected) // FRAME
    if offset:
        edge = "end" if offset > 0 else "start"
        return f"Matched except {abs(offset)} unchecked frames at {edge} (drive offset)."
    return "Verified: all audio samples match."


def verify(device, work, starts, run):
    raw = work / "readback.pcm"
    if shutil.disk_usage(work).free < starts[-1] * FRAME:
        raise ValueError("Not enough temporary space for CD read-back.")
    try:
        check_layout(device, starts)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Timed out reading the CD track list.") from exc
    if not run(read_command(device, raw, starts[-1])):
        raise ValueError("Read-back cancelled or failed. Audio unverified.")
    return compare(work / "disc.wav", raw, starts)
