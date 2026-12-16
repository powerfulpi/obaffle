#!/usr/bin/env python3
"""Import a video disc with MakeMKV into Jellyfin's movie library."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_LIBRARY = ROOT / "library" / "Movies"


def safe_name(value: str) -> str:
    value = re.sub(r"[\\/\x00-\x1f<>:\"|?*]+", " ", value)
    return re.sub(r"\s+", " ", value).strip(" .")[:120] or "Disc"


def disc_present(device: Path) -> bool:
    try:
        result = subprocess.run(["blkid", "-p", str(device)], capture_output=True, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def disc_label(device: Path) -> str:
    try:
        result = subprocess.run(["blkid", "-p", "-o", "value", "-s", "LABEL", str(device)],
                                capture_output=True, text=True, timeout=15)
        return safe_name(result.stdout) if result.returncode == 0 and result.stdout.strip() else "Disc"
    except (OSError, subprocess.TimeoutExpired):
        return "Disc"


def mounted_path(device: Path) -> Path | None:
    result = subprocess.run(
        ["findmnt", "--json", "--list", "--source", str(device), "--output", "TARGET"],
        capture_output=True, text=True, timeout=15,
    )
    if result.returncode:
        return None

    mounts = json.loads(result.stdout).get("filesystems") or []
    return Path(mounts[0]["target"]) if mounts else None


def copy_disc_files(device: Path, destination: Path, xorriso: str | None) -> None:
    source = mounted_path(device)
    mounted_here = False
    if source is None and shutil.which("udisksctl"):
        mount = subprocess.run(
            ["udisksctl", "mount", "--no-user-interaction", "-b", str(device), "-o", "ro,nosuid,nodev,noexec"],
            capture_output=True, text=True, timeout=30,
        )
        mounted_here = mount.returncode == 0
    try:
        if mounted_here:
            source = mounted_path(device)
        if source is not None:
            def ignore_special(folder: str, names: list[str]) -> list[str]:
                return [
                    name for name in names
                    if not (stat.S_ISREG(mode := (Path(folder) / name).lstat().st_mode) or stat.S_ISDIR(mode))
                ]

            shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore_special, copy_function=shutil.copyfile)
        elif xorriso:
            result = subprocess.run([
                xorriso, "-abort_on", "SORRY", "-indev", str(device),
                "-osirrox", "on:auto_chmod_on", "-extract", "/", str(destination),
            ])
            if result.returncode:
                raise RuntimeError("Could not read the data disc. Mount it read-only and try again.")
            for path in destination.rglob("*"):
                if not (stat.S_ISREG(mode := path.lstat().st_mode) or stat.S_ISDIR(mode)):
                    path.unlink()
        else:
            raise RuntimeError("Mount the data disc read-only or install xorriso for ISO 9660 discs.")
    finally:
        if mounted_here:
            unmount = subprocess.run(
                ["udisksctl", "unmount", "--no-user-interaction", "-b", str(device)],
                timeout=30,
            )
            if unmount.returncode:
                print(f"Could not unmount {device}. Unmount it before ejecting.", file=sys.stderr)


def import_disc(
    device: Path, library: Path, name: str | None = None, *,
    mode: str = "video", xorriso: str | None = None,
) -> list[Path]:
    if not device.exists():
        raise RuntimeError(f"Drive does not exist: {device}")
    if not disc_present(device):
        raise RuntimeError(f"No readable disc in {device}")
    title = safe_name(name or disc_label(device))
    destination = library / title
    if destination.exists():
        raise RuntimeError(f"Library folder already exists: {destination}. Use --name for a distinct import")
    library.mkdir(parents=True, exist_ok=True)
    # Keep partially written files outside the Jellyfin library until ripping succeeds.
    with tempfile.TemporaryDirectory(prefix=".disc-import-", dir=library.parent) as scratch:
        scratch_path = Path(scratch)
        content = scratch_path / "media"
        content.mkdir()
        print(f"Importing {title} from {device}. This may take a while.", flush=True)
        if mode == "files":
            copy_disc_files(device, content, xorriso or shutil.which("xorriso"))
        elif mode == "dvd":
            if not shutil.which("ffmpeg"):
                raise RuntimeError("FFmpeg with the dvdvideo demuxer is required for DVD import.")
            result = subprocess.run([
                "ffmpeg", "-hide_banner", "-nostdin", "-xerror", "-f", "dvdvideo", "-i", str(device),
                "-map", "0:v:0", "-map", "0:a?", "-map", "0:s?", "-c", "copy",
                str(content / f"{title}.mkv"),
            ], env={**os.environ, "DVDREAD_NOKEYS": "1"})
            if result.returncode:
                raise RuntimeError("DVD import failed. Check the log for the FFmpeg error.")
        else:
            if not shutil.which("makemkvcon"):
                raise RuntimeError("Install MakeMKV for all-title video imports, or choose DVD first title.")
            source = f"iso:{device.resolve()}" if device.is_file() else f"dev:{device}"
            result = subprocess.run([
                "makemkvcon", "--minlength=0", "mkv", source, "all", str(scratch_path),
            ])
            if result.returncode:
                raise RuntimeError(f"MakeMKV failed with exit status {result.returncode}")
            for index, source in enumerate(sorted(scratch_path.glob("*.mkv")), 1):
                source.rename(content / f"{title} - {index:02d}.mkv")
        files = sorted(path.relative_to(content) for path in content.rglob("*") if path.is_file())
        if not files:
            raise RuntimeError("The disc import produced no files.")
        # Atomic on this filesystem: Jellyfin only sees the complete folder.
        content.rename(destination)
        return [destination / path for path in files]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=Path, default=Path("/dev/sr0"))
    parser.add_argument("--library", type=Path, default=DEFAULT_LIBRARY)
    parser.add_argument("--name", help="Movie title or unique folder name")
    parser.add_argument("--mode", choices=("video", "dvd", "files"), default="video")
    parser.add_argument("--xorriso", help="Path to xorriso for unmounted ISO 9660 data discs")
    parser.add_argument("--watch", action="store_true", help="Import once per disc insertion")
    parser.add_argument("--interval", type=int, default=5)
    args = parser.parse_args()
    if args.interval < 1:
        parser.error("--interval must be positive")
    if not args.watch:
        try:
            for path in import_disc(args.device, args.library, args.name, mode=args.mode, xorriso=args.xorriso):
                print(path)
            return 0
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            print(f"Import failed: {exc}", file=sys.stderr)
            return 1
    seen = disc_present(args.device)  # Do not silently import a disc present at startup.
    print(f"Watching {args.device}; insert a video disc to import it.", flush=True)
    while True:
        present = disc_present(args.device)
        if present and not seen:
            try:
                for path in import_disc(args.device, args.library, args.name, mode=args.mode, xorriso=args.xorriso):
                    print(f"Imported {path}", flush=True)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                print(f"Import failed: {exc}", file=sys.stderr, flush=True)
        seen = present
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
