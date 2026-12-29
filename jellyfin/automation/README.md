# Private media automation on lordgranglebits

Run `./start` as aidensmith with /srv2 mounted for the initial deployment. It pulls the automation images and requires sudo for Docker. The Jellyfin step uses the installed image and may briefly interrupt playback. Keep both Compose files when recreating Jellyfin from this directory.

```sh
sudo docker compose -f ../compose.yaml -f ../compose.media.yaml up -d --pull never jellyfin
sudo docker compose up -d
sudo docker compose ps
```

After startup, run `python3 connect.py` to set up the new services. After signing into Jellyfin through Seerr, run `python3 libraries.py` once. It uses the configured connection to add the three managed libraries and enable movie and TV scanning in Seerr. The original Movies library is independent. Manage the stack here so Portainer and Compose don't compete over configuration.

## Private access

On your home network or connected to the Home WireGuard VPN, open [Lord Granglebits](http://192.168.1.222:8010/) → Media for direct browser links. The dashboards use HTTPS and their existing application sign-ins. On a new device, download and trust the public Home Hub HTTPS certificate from the launcher. Jellyfin is available directly on port 8096. Seerr also has its existing remote link behind Cloudflare Access.

The Compose backends remain bound to loopback. `Caddyfile.lan` is imported by `~/personal-services/Caddyfile` and served by the enabled `personal-services-lan.service` on 192.168.1.222, restricted to clients on the home LAN (192.168.1.0/24) or existing WireGuard VPN (10.77.0.0/24). The same local CA serves Syncthing. SoulSync is also proxied on port 8008. Portainer uses its self-signed TLS backend on loopback. The four Arr services need their login redirects rewritten to HTTPS. qBittorrent permits the LAN IP in its Web UI Server domains list with host and CSRF protection still enabled.

Validate proxy changes and restart only the proxy:

```sh
cd ~/personal-services
XDG_DATA_HOME="$PWD/state/caddy-data" XDG_CONFIG_HOME="$PWD/state/caddy-config" bin/caddy validate --config Caddyfile --adapter caddyfile
systemctl --user restart personal-services-lan.service
```

For initial Seerr setup, open https://192.168.1.222:5055 and choose Jellyfin. Use HTTP, hostname `jellyfin`, port 8096, no base path. Sign in with your own Jellyfin administrator account, select the managed movie and TV libraries and finish setup. Skip manual service setup, then rerun `python3 connect.py` and `python3 check.py` here. Verify both default services before requesting a title. Add music directly in Lidarr.

| Interface | LAN HTTPS port |
| --- | --- |
| Seerr | 5055 |
| Portainer CE | 9443 |
| Prowlarr / Jackett | 9696 / 9117 |
| Radarr / Sonarr / Lidarr | 7878 / 8989 / 8686 |
| qBittorrent / SABnzbd | 8080 / 8081 |

Each dashboard opens at `https://192.168.1.222:<port>/`. Initial admin username is `admin` for services with a corresponding private `state/<service>-password` file. Inspect it only in a private terminal. Portainer has root-equivalent access to Docker. Keep the socket and its UI private. Jackett uses its administrator password without a username. Use Prowlarr for indexers. Use Jackett for missing or failing integrations, adding the individual Torznab feed to Prowlarr with host jackett and port 9117. Avoid duplicate feeds.

Internet Archive is configured through Jackett because the native Prowlarr test timed out. To restore this connection, enable Internet Archive in Jackett and run `python3 jackett_feed.py`. Prowlarr syncs the feed to all three managers. Archive naming varies and some entries will need manual matching. For Usenet, configure a provider in SABnzbd's Servers settings and add an NZB indexer in Prowlarr. Torrent peer ports are unpublished. Cloudflare does not proxy or anonymize outgoing downloads. Only use material you have permission to download and share.

## Rotating dashboard passwords

From an interactive server terminal, run `python3 rotate_passwords.py` in this directory. The password and confirmation are entered with hidden input. The script checks the existing saved sign-ins, changes the eight dashboard credentials, updates the private password files and the six Arr downloader connections, and verifies sign-ins. It uses the existing guard lock to avoid a scan during rotation. Run `python3 rotate_passwords.py --check` for a credential check without rotation. Jellyfin and Seerr use the Jellyfin account; change that account through Jellyfin separately. SoulSync has its own account settings.

## FlareSolverr

FlareSolverr runs on the private Compose network with no published port. Prowlarr has a separate proxy entry for it. Assign the proxy tag to indexers that require it, and save only after the indexer passes validation. An application connection test can pass while indexer synchronization fails if the indexer returns no results in the application’s configured categories. Verify readiness with `sudo docker compose exec -T prowlarr curl -fsS http://flaresolverr:8191/`. Keep the API off the LAN and Cloudflare Tunnel. It provides no outbound VPN protection.

## Adding torrent indexers

In Prowlarr choose Indexers → Add Indexer. Filter Protocol to Torrent and select a source you are authorized to use that covers Movies or TV. Supply required credentials privately in the indexer form. Leave the Standard sync profile and no tags for the existing full-sync apps. Test, save, then select Sync App Indexers. Verify the source under Settings → Indexers in Radarr or Sonarr according to its categories. Configure changes in Prowlarr so the next sync preserves them.

For a title you can download and share, request in Seerr and approve if prompted. Check Activity → Queue in the corresponding manager and the movies or tv category in qBittorrent. The manager imports completed files into its library. If a request stays missing, use Interactive Search in the manager to inspect rejected releases and check for a match with the HD-1080p profile.

## Torrent completion

qBittorrent stops completed torrents with global share limits of ratio 0 and seeding time 0. Leave individual torrent share limits set to inherit the global defaults. Keep indexer-specific seed requirements unset in Prowlarr so the managers inherit this behavior. The initial setup script `connect.py` reapplies the global limits. The managers can still remove completed downloads after successful import, and the media guard accepts stopped completed torrents. BitTorrent can upload pieces during an active download.

## Owner-only Cloudflare Access

Seerr is live at https://requests.shantry.com behind Cloudflare Access. Keep one Allow rule for the owner's exact email across all paths. Use email OTP or your existing identity provider. Do not use Bypass. Keep the published application on the existing tunnel pointing to http://127.0.0.1:5055. Verify a signed-out private window is challenged by Access before Seerr appears, then test your own sign-in. Remove the published route first if rolling back. Leave all other routes and the connector service alone.

## Media scanning

The ClamAV container runs FreshClam and clamd with a persistent signature volume and a loopback-only port (3310). It receives streams over a private local connection and has no media or Docker socket mount. Keep this port private. FreshClam updates signatures independently of container engine updates.

The user timer `media-guard.timer` runs `guard.py` 30 seconds after each completed run. The guard processes completed qBittorrent and SABnzbd jobs in the movies, tv and music categories. Each of Radarr, Sonarr and Lidarr has both remote path mappings below. Preserve the download client hostnames, case and mappings.

| Client host | Reported path | Import path |
| --- | --- | --- |
| qbittorrent | /data/torrents/ | /data/approved/torrents/ |
| sabnzbd | /data/usenet/complete/ | /data/approved/usenet/complete/ |

These mappings control automated imports. Managers still mount /data, so do not manually import from raw download folders. Direct writes, unmanaged clients, disc imports and other libraries are outside this gate. The guard does not rescan every library file on each signature change.

* The guard checks filenames, file types and signatures. It rejects links, special files, unrecognized extensions and executable headers. Only approved media and selected subtitle types are published. Metadata is scanned but left out. A rejected file blocks the whole job. The downloader exclusion lists provide additional filtering.
* Staged copies reach the import folder in a single rename after validation. The service waits on errors or signature databases over seven days old. Files larger than 24 MiB are streamed in overlapping windows (256 KiB overlap), counted as segmented in each report. This covers the bytes but cannot provide complete whole-file analysis of container structures. No scan guarantees a file is safe.
* Plan for an additional copy before import and download cleanup. The approved copy may be hardlinked to the library, but it is independent of raw downloads. No automatic purge of approved files or quarantined data is configured. Monitor /srv2 space. Avoid reusing paths across jobs.
* Private scan records, scratch space and quarantine live under /srv2/MediaArchive/MediaGuard/{reports,work,quarantine}. A rejection blocks publication, requests a stop for the affected torrent and records the report ID in the service journal. The guard retains the raw original and stores an isolated copy when safe to do so. It never follows a rejected link. Do not open flagged originals. Review the JSON report locally, including the reason and quarantine status. The timer retries incomplete scans. Blocked imports and scan failures stay local in the reports and service journal. Neither sends a panel notification.
* When reinstalling, start the ClamAV service with `sudo docker compose up -d clamav`. Wait for the database to load. With /srv2 mounted, run `python3 install_guard.py`, then `install -m644 media-guard.{service,timer} ~/.config/systemd/user/`, `systemctl --user daemon-reload` and `systemctl --user enable --now media-guard.timer`. The guard uses Python requests and the file utility. Keep the timer enabled when downloads are running.

From this directory, run `python3 guard_status.py` for live checks, `python3 -m unittest test_guard.py` for isolated tests and `journalctl --user -u media-guard.service -n 30` for recent runs. The service is normally inactive between checks. If restoring a backup, preserve the client and manager settings, all scan reports and the signature volume. Recheck both remote path mappings on every manager before resuming jobs.

## ChatGPT review of flagged imports

The personal ChatGPT task **Review flagged media on lordgranglebits** checks hourly. Its instructions allow up to two retries for transient connection failures and one warning per continuous outage. A successful read resets the warning, even when there are no new blocks. Check the scheduled run history to verify recovery. It needs this connected server workspace attached to the scheduled task. Confirm the task can run the local command before relying on alerts. If the workspace is inaccessible, the check fails. The task asks for a decision on new Media Guard blocks and leaves files in place. Existing panel and ntfy alerts remain off for media. This covers managed movie, TV and music imports from the two clients above. Drop Zone uploads and direct library writes are outside this check.

Run `python3 review_flags.py` to preview outstanding alerts. It reads private JSON reports without opening downloads. For file-specific blocks, new reports record the first rejected file's basename in `flagged_file`. A blocked extension alone does not establish a malware detection. A pending isolation status means publication is blocked and the quarantine step has not completed.

The task calls `python3 review_flags.py --seen REPORT_ID [REPORT_ID ...]` only for the alerts it prepares. This records report IDs and original timestamps in `/srv2/MediaArchive/MediaGuard/chatgpt-seen.json` under a separate lock. It does not approve an import or confirm delivery to a phone. Preserve that file with the reports to prevent repeat prompts. The original scan records, including any previously acknowledged blocks, remain available under `reports/`. Manage the schedule in ChatGPT independently of the scanning timer.

## Storage

Back up private state/ and the Portainer named volume along with Jellyfin configuration. Media under /srv2/MediaArchive/Managed/media is read-only in Jellyfin at /managed. The managers share the /data mount to allow hardlinks. Each downloader can only see its own subtree under /data. Preserve downloads until successful import. Avoid deleting volumes on upgrades.
