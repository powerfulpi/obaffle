# Jellyfin disc library

This setup serves locally imported video discs to Jellyfin apps on TVs, phones, browsers, and other supported devices. It uses MakeMKV to copy video titles from an inserted DVD or Blu-ray into MKV files. Keep the original disc and import only media you have the right to copy. Encrypted discs may require extra MakeMKV setup and may not import.

## Setup

1. Install MakeMKV so `makemkvcon` is on `PATH`. The importer requires access to `/dev/sr0` and the `cdrom` group.
2. Run `mkdir -p jellyfin/config jellyfin/cache jellyfin/library/Movies` from the repository root.
3. Run `docker compose -f jellyfin/compose.yaml up -d`. Your user needs access to the Docker daemon. Visit `http://SERVER-IP:8096`, complete Jellyfin's first-run setup, and add a **Movies** library at `/media/Movies`.
4. For automatic imports after each insertion, copy `jellyfin/disc-import.service` to `/etc/systemd/system/`, edit its user and paths if needed, then run `sudo systemctl daemon-reload && sudo systemctl enable --now disc-import.service`. The watcher ignores a disc already inserted when it starts; remove and reinsert it, or import it manually.

For interactive imports, open [CD Wizard 69](../disc-burner/README.md) and press uppercase `J`. For the command line, run `python3 jellyfin/import_disc.py --name "Movie Title"` for MakeMKV, add `--mode dvd` for an unencrypted DVD's first title via FFmpeg, or add `--mode files` to copy a data disc. Use `--device` to select another drive. Each import creates a new folder. A folder with the same name is never overwritten. To see watcher errors, run `journalctl -u disc-import.service -f`.

The automatic name comes from the disc label and can be vague. Rename the resulting folder and files for accurate Jellyfin matching. Multi-title discs create numbered MKVs in one folder; review extras and episodes manually. The importer stages files outside the Movies library on the same filesystem and moves the finished folder into place. Jellyfin discovers it on its next library scan.

Jellyfin's web interface is exposed on port 8096 of this server. For access away from home, use a trusted VPN or configured HTTPS reverse proxy rather than forwarding port 8096 directly. Device playback and transcoding depend on the codecs supported by each client and the server hardware.

## Managed libraries on lordgranglebits

The private [automation stack](automation/README.md) uses a second read-only mount at `/managed` for movies, TV and music. On this host, preserve it when recreating Jellyfin with `sudo docker compose -f compose.yaml -f compose.media.yaml up -d --pull never jellyfin` from this directory. Check that /srv2 is mounted first. The disc library at `/media` mounts `/srv2/MediaArchive/Jellyfin` read-only. The original `jellyfin/library` path is a compatibility symlink to that folder, so CD Wizard and the importer continue to publish new discs to the same library.

## Stereo AAC compatibility for TVs

Some Roku devices can direct-play HE-AAC surround streams without audible sound. A standard AAC-LC stereo version resolved this on the Roku Ultra. On an episode in the Roku season list, press `*` and choose the **Stereo AAC** version. The original version remains available for surround sound and other languages.

From the Jellyfin directory, run `python3 stereo_compat.py` to audit the mounted disc, managed movie and managed TV libraries. The audit inspects every original video file with FFprobe and checks existing stereo versions. `python3 stereo_compat.py --apply --jobs 2 --refresh` generates missing versions, copying the original video, supported subtitles and attachments. MP4 text subtitles are converted to SRT if needed for the Matroska container. It downmixes the default audio track to 192 kbps AAC-LC stereo, verifies the streams and duration, and publishes a sibling ` - Stereo AAC.mkv` file only after conversion succeeds. Existing originals and approved download hardlinks are preserved. Files with no audio are reported because there is no source audio to convert.

The enabled user timer `jellyfin-stereo-maintenance.timer` runs the compatibility audit every 30 minutes and creates missing versions with two low-priority encoders. The service uses a lock to avoid overlapping conversions, and `--refresh` uses the existing local Jellyfin integration credential to scan and verify that versions are indexed and grouped. Check `systemctl --user list-timers jellyfin-stereo-maintenance.timer` and `journalctl --user -u jellyfin-stereo-maintenance.service -n 100 --no-pager`. The repository unit files can be installed in `~/.config/systemd/user/`. To run the automatic workflow on demand, use `systemctl --user start jellyfin-stereo-maintenance.service`.

The private staging directory `/srv2/MediaArchive/.jellyfin-stereo-work` is outside all Jellyfin libraries and must remain on the same filesystem. Conversions use additional disk space and can take a while. The original remains available with all source tracks, including any alternative-language tracks whose duration extends beyond the primary video. The verifier checks the retained video and selected audio independently in that case. The compatible version becomes available in Jellyfin after successful verification and indexing. Refresh the episode or movie options in the client to select it.

## SoulSync integration

The host’s active SoulSync music library is physically stored at `/srv2/MediaArchive/SoulSync/Transfer` and mounted read-only in Jellyfin at `/soulsync-music` by `compose.media.yaml`. The original `/home/aidensmith/SoulSync/Transfer` path is a compatibility symlink to preserve existing catalogue and radio paths. Music Assistant mounts the same physical directory read-only at `/media/soulsync`. Jellyfin's **SoulSync Music** library points to that mount. SoulSync owns the source files and continues to import into the same folder. Its local downloads, podcasts and Staging paths also link into `/srv2/MediaArchive/SoulSync/`. The existing `/srv2/SoulSync` archive stays separate. Jellyfin is the active music server in SoulSync, with **SoulSync Music** selected. Real-time monitoring is enabled in Jellyfin, and the music library uses local and embedded metadata maintained by SoulSync. The dedicated Jellyfin API key named `SoulSync` is stored in SoulSync's encrypted settings, with server URL `http://127.0.0.1:8096`. Keep the key private.

SoulSync's video source is Jellyfin, with Movies and Managed Movies enabled for movies and Managed TV for television. Its folder overrides map container paths to host paths:

| Jellyfin path | SoulSync host path |
|---|---|
| `/soulsync-music` | `/home/aidensmith/SoulSync/Transfer` |
| `/media/Movies` | `/home/aidensmith/obaffle/jellyfin/library/Movies` |
| `/managed/movies` | `/srv2/MediaArchive/Managed/media/movies` |
| `/managed/tv` | `/srv2/MediaArchive/Managed/media/tv` |
| `/managed/music` | `/srv2/MediaArchive/Managed/media/music` |

The existing managed media automation continues to own its downloads and imports. Use SoulSync Settings → Connections to test the Jellyfin connection and select libraries, and Settings → Library → Folders for path overrides. Run a Jellyfin library scan after adding files if they are not discovered automatically. Verify the local services at `http://127.0.0.1:8096/System/Info/Public` and `http://127.0.0.1:8008/` before troubleshooting the LAN proxy.
