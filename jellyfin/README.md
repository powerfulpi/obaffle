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
