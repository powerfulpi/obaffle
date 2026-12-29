#!/usr/bin/env python3
"""Audit video libraries and create verified AAC-LC stereo playback versions."""

import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request


VIDEO_SUFFIXES = {'.mkv', '.mp4', '.m4v', '.avi', '.mov', '.ts', '.m2ts', '.webm'}
VERSION_SUFFIX = ' - Stereo AAC.mkv'
EPISODE = re.compile(r'(?<![A-Za-z0-9])S\d+E\d+(?:E\d+)*', re.IGNORECASE)
ROOTS = [
    Path('/srv2/MediaArchive/Managed/media/tv'),
    Path('/srv2/MediaArchive/Managed/media/movies'),
    Path('/srv2/MediaArchive/Jellyfin'),
]
STAGING = Path('/srv2/MediaArchive/.jellyfin-stereo-work')
JELLYFIN_DB = Path.home() / 'obaffle/jellyfin/config/data/jellyfin.db'
JELLYFIN_URL = 'http://127.0.0.1:8096'


def probe(path):
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def audio_streams(info):
    return [stream for stream in info['streams'] if stream['codec_type'] == 'audio']


def stereo_aac(stream):
    return stream.get('codec_name') == 'aac' and stream.get('profile') == 'LC' and stream.get('channels') == 2


def preferred_audio(streams):
    return next((stream for stream in streams if stream.get('disposition', {}).get('default')), streams[0])


def has_compatible_audio(streams):
    preferred = preferred_audio(streams)
    language = preferred.get('tags', {}).get('language', 'und')
    for stream in streams:
        if not stereo_aac(stream):
            continue
        if stream == preferred:
            return True
        tags = stream.get('tags', {})
        if stream.get('disposition', {}).get('comment') or 'commentary' in tags.get('title', '').lower():
            continue
        if language == 'und' or tags.get('language', 'und') in (language, 'und'):
            return True
    return False


def stream_duration(stream):
    timestamp = stream.get('tags', {}).get('DURATION')
    if timestamp:
        hours, minutes, seconds = timestamp.split(':')
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if stream.get('duration') not in (None, 'N/A'):
        return float(stream['duration'])
    return None


def main_video(info):
    return next(stream for stream in info['streams']
                if stream['codec_type'] == 'video' and not stream.get('disposition', {}).get('attached_pic'))


def fallback_for(path):
    target = path.with_name(path.stem + VERSION_SUFFIX)
    if target.exists():
        return target
    episode = EPISODE.search(path.stem)
    if episode:
        for candidate in path.parent.glob('*' + VERSION_SUFFIX):
            match = EPISODE.search(candidate.stem)
            if match and match.group().casefold() == episode.group().casefold():
                return candidate
    return target


def audit(path):
    info = probe(path)
    streams = audio_streams(info)
    if not streams:
        return 'no audio', None
    if has_compatible_audio(streams):
        return 'compatible', None
    target = fallback_for(path)
    if target.exists():
        verify(info, probe(target))
        return 'existing stereo version', None
    preferred = preferred_audio(streams)
    return 'needs stereo version', (path, target, info, preferred)


def verify(source, converted):
    streams = audio_streams(converted)
    if len(streams) != 1 or not stereo_aac(streams[0]):
        raise ValueError('fallback does not contain exactly one AAC-LC stereo stream')
    for kind in ('video', 'subtitle', 'attachment'):
        original_codecs = [
            'subrip' if kind == 'subtitle' and s['codec_name'] == 'mov_text' else s['codec_name']
            for s in source['streams'] if s['codec_type'] == kind
        ]
        converted_codecs = [s['codec_name'] for s in converted['streams'] if s['codec_type'] == kind]
        if original_codecs != converted_codecs:
            raise ValueError(f'{kind} streams differ')
    if abs(float(source['format']['duration']) - float(converted['format']['duration'])) > 2:
        # Alternate language tracks can outlast the actual video. Check the
        # retained video and selected audio rather than the container maximum.
        source_video = stream_duration(main_video(source))
        output_video = stream_duration(main_video(converted))
        source_audio = stream_duration(preferred_audio(audio_streams(source)))
        output_audio = stream_duration(streams[0])
        durations = [(source_video, output_video), (source_audio, output_audio)]
        if any(a is None or b is None or abs(a - b) > 2 for a, b in durations):
            raise ValueError('fallback video or selected audio duration differs from source')


def create(job):
    path, target, info, audio = job
    before = path.stat()
    if target.exists():
        verify(info, probe(target))
        return target
    if before.st_dev != STAGING.stat().st_dev:
        raise ValueError('staging and library must be on the same filesystem')
    with tempfile.TemporaryDirectory(prefix='encode-', dir=STAGING) as temporary:
        output = Path(temporary) / 'stereo.mkv'
        args = [
            'nice', '-n', '10', 'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-i', str(path), '-map', '0:v?', '-map', f"0:{audio['index']}",
            '-map', '0:s?', '-map', '0:t?', '-map_metadata', '0',
            '-map_chapters', '0', '-c', 'copy', '-c:a', 'aac', '-profile:a', 'aac_low',
            '-aac_coder', 'fast', '-ac', '2', '-b:a', '192k',
            '-metadata:s:a:0', 'title=Stereo AAC', '-disposition:a:0', 'default',
        ]
        subtitles = [stream for stream in info['streams'] if stream['codec_type'] == 'subtitle']
        for index, subtitle in enumerate(subtitles):
            if subtitle['codec_name'] == 'mov_text':
                args.extend([f'-c:s:{index}', 'srt'])
        args.append(str(output))
        subprocess.run(args, check=True)
        verify(info, probe(output))
        after = path.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
            raise ValueError('source changed during encoding')
        output.chmod(before.st_mode & 0o777)
        os.link(output, target)
    return target


def server_path(path):
    for root, mount in ((ROOTS[0], '/managed/tv'), (ROOTS[1], '/managed/movies'), (ROOTS[2], '/media')):
        if path.is_relative_to(root):
            return mount + '/' + str(path.relative_to(root))
    raise ValueError(f'path is outside the video libraries: {path}')


def jellyfin_request(path, method='GET'):
    with sqlite3.connect(JELLYFIN_DB.as_uri() + '?mode=ro', uri=True) as connection:
        row = connection.execute('SELECT AccessToken FROM ApiKeys WHERE Name = ?', ('SoulSync',)).fetchone()
    if not row:
        raise ValueError('Jellyfin local integration API key is unavailable')
    token = row[0]
    headers = {
        'X-Emby-Token': token,
        'Authorization': (
            'MediaBrowser Client="Stereo compatibility", Device="Server", '
            'DeviceId="jellyfin-stereo-compat", Version="1.0.0", '
            f'Token="{token}"'
        ),
    }
    request = urllib.request.Request(JELLYFIN_URL + path, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response) if method == 'GET' else response.status


def indexed_versions():
    with sqlite3.connect(JELLYFIN_DB.as_uri() + '?mode=ro', uri=True) as connection:
        return {
            path: (item_id, primary or item_id, kind, parent)
            for path, item_id, primary, kind, parent in connection.execute(
                'SELECT Path, Id, PrimaryVersionId, Type, ParentId FROM BaseItems '
                "WHERE Path LIKE '/managed/tv/%' OR Path LIKE '/managed/movies/%' OR Path LIKE '/media/%'"
            )
        }


def refresh_library(paths):
    pairs = [(server_path(path), server_path(fallback_for(path)))
             for path in paths if fallback_for(path).exists()]
    expected = {path for pair in pairs for path in pair}
    indexed = indexed_versions()
    if expected - indexed.keys():
        task = next(task for task in jellyfin_request('/ScheduledTasks') if task['Name'] == 'Scan Media Library')
        for _ in range(60):
            if task['State'] == 'Idle':
                status = jellyfin_request('/ScheduledTasks/Running/' + task['Id'], 'POST')
                print(f'Library scan requested: {status}', flush=True)
                break
            time.sleep(10)
            task = next(task for task in jellyfin_request('/ScheduledTasks') if task['Name'] == 'Scan Media Library')
        else:
            raise ValueError('existing Jellyfin library scan did not finish')
        for _ in range(60):
            time.sleep(10)
            indexed = indexed_versions()
            task = next(task for task in jellyfin_request('/ScheduledTasks') if task['Name'] == 'Scan Media Library')
            if not expected - indexed.keys() and task['State'] == 'Idle':
                break
        else:
            raise ValueError(f'{len(expected - indexed.keys())} video versions are still missing from Jellyfin')
    for source, fallback in pairs:
        original_id, original_group, original_kind, original_parent = indexed[source]
        fallback_id, fallback_group, fallback_kind, fallback_parent = indexed[fallback]
        if original_group == fallback_group:
            continue
        if original_kind != fallback_kind or original_parent != fallback_parent:
            raise ValueError(f'Jellyfin indexed the fallback under a different item: {fallback}')
        query = urllib.parse.urlencode({'ids': ','.join((original_id, fallback_id))})
        jellyfin_request('/Videos/MergeVersions?' + query, 'POST')
        print(f'Grouped stereo version: {fallback}', flush=True)
        indexed = indexed_versions()
        if indexed[source][1] != indexed[fallback][1]:
            raise ValueError(f'Jellyfin did not group the stereo version: {fallback}')
    print(f'Indexed and grouped stereo versions: {len(pairs)}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='create missing stereo versions (default: audit only)')
    parser.add_argument('--jobs', type=int, default=2, choices=range(1, 5))
    parser.add_argument('--refresh', action='store_true', help='refresh and verify Jellyfin alternate versions after applying')
    args = parser.parse_args()
    if args.refresh and not args.apply:
        parser.error('--refresh requires --apply')
    if not Path('/srv2').is_mount():
        parser.error('/srv2 is not mounted')
    for root in ROOTS:
        if not root.is_dir():
            parser.error(f'library missing: {root}')
    paths = sorted(
        (path for root in ROOTS for path in root.rglob('*')
         if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES and not path.name.endswith(VERSION_SUFFIX)),
        key=lambda path: ('Supernatural' not in path.parts, str(path)),
    )
    counts = {}
    jobs = []
    refresh_paths = []
    failures = []
    for path in paths:
        try:
            status, job = audit(path)
            counts[status] = counts.get(status, 0) + 1
            print(f'{status}: {path}', flush=True)
            if job:
                jobs.append(job)
            elif status == 'existing stereo version':
                refresh_paths.append(path)
        except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as error:
            failures.append(path)
            print(f'AUDIT ERROR: {path}: {error}', flush=True)
    print(f'Audit: {len(paths)} original files, {counts}, {len(failures)} errors', flush=True)
    if args.apply and jobs:
        STAGING.mkdir(mode=0o700, exist_ok=True)
        estimate = sum(job[0].stat().st_size for job in jobs) * 1.3
        if shutil.disk_usage(STAGING).free < estimate:
            parser.error('insufficient free space for estimated fallback copies')
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(create, job): job[0] for job in jobs}
            for completed, future in enumerate(concurrent.futures.as_completed(futures), 1):
                try:
                    print(f'[{completed}/{len(jobs)}] VERIFIED: {future.result()}', flush=True)
                    refresh_paths.append(futures[future])
                except (OSError, ValueError, KeyError, StopIteration, subprocess.SubprocessError) as error:
                    failures.append(futures[future])
                    print(f'[{completed}/{len(jobs)}] ENCODE ERROR: {futures[future]}: {error}', flush=True)
        print(f'Conversion finished: {len(jobs)} requested, {len(failures)} total errors', flush=True)
    if args.refresh:
        try:
            refresh_library(refresh_paths)
        except (OSError, ValueError, KeyError, StopIteration, sqlite3.Error) as error:
            print(f'LIBRARY REFRESH ERROR: {error}', flush=True)
            failures.append(JELLYFIN_DB)
    return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
