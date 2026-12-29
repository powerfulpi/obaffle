# Obaffle server room

A phone-friendly Minecraft and process dashboard at **https://panel.shantry.com**.
It runs locally on `127.0.0.1:3010` through the existing Cloudflare Tunnel and
starts with the `server-panel.service` user service.

## First visit

1. Open the dashboard and sign in with the generated password in
   `~/.local/share/obaffle-panel/admin-password.txt`. Settings lets you change
   it; changing it signs out existing sessions and removes the initial password file.
2. Add the page to your phone's home screen. On iPhone, use Safari's Share menu,
   choose **Add to Home Screen**, and open the installed app.
3. Under **Settings**, select **Enable notifications**, allow the browser prompt,
   then **Send test**. A real phone subscription is needed to verify delivery.
   Web Push needs HTTPS. The previous ntfy topic is also carried over as a fallback.
   Alerts now arrive as **Jedediah**, using informal messages that retain the
   affected server/process name and event. The activity log keeps factual wording.
   For ntfy, Settings provides a copyable **topic name**: subscribe to that name
   on server `https://ntfy.sh` in the ntfy phone app. Use **Send ntfy test** to test
   that channel separately. Delivery status confirms acceptance by ntfy, not
   receipt by the phone.
4. Under **Processes**, select services to watch or enter a distinctive command
   fragment for a process owned by this account. Checks run every 15 seconds;
   two down checks trigger an alert, followed by a recovery alert. Watches can
   be muted for one hour. The imported watch list starts empty if no targets
   were previously selected.

The old standalone `process-watch.service` should be disabled after migration;
the dashboard owns monitoring and alert delivery. Its original configuration
is retained, but future edits belong in the dashboard.

## Minecraft controls

Use the Stop button to track a graceful shutdown. The panel reads the Minecraft
log and systemd output for registered servers.

**Add a server** can register another existing systemd-managed Minecraft
directory containing `server.properties`. System services require the operating
system to grant the dashboard account permission; the app does not escalate to
root. For generic servers, console access requires a configured tmux socket and
target. Imported services need a graceful `ExecStop` hook before Stop, Restart,
or backups can run. Managed ATM10 uses a private Unix socket to its stdin wrapper.

The panel serializes administrative operations. Console commands and server
configuration changes are blocked while an operation is running. Long jobs
continue when you close the page. Planned jobs temporarily suppress watches
for that server's service; use the explicit mute control for other related
processes. The activity feed records actions without storing command arguments.

## Installing ATM10

ATM10 has its own slot in the panel. On this host, it listens on port **25565**.
The first installation is initiated from **Updates → Review installation**.
It requires your explicit review and Minecraft EULA acceptance. Until then,
no ATM10 world or game process is created.

A checksum-verified Eclipse Temurin Java 21 runtime is installed under
`~/.local/share/obaffle-panel/runtime/java21`. Server Settings lets you select
another Java home, set initial memory allocation (2 GiB minimum / 8 GiB maximum
by default), and choose custom files to preserve. Once installed, memory is
controlled by the server's `user_jvm_args.txt`, which is retained across updates.

The official pack's `startserver.sh` is run with `ATM10_INSTALL_ONLY=true` in a
new directory to prepare NeoForge. The managed runner uses `ATM10_RESTART=false`
so stopping Minecraft does not trigger the pack script's restart loop. Its
systemd unit is `obaffle-mc-atm10.service`, with a five-minute graceful stop
timeout. The dashboard waits up to 15 minutes for a fresh Minecraft `Done (...)!`
log message, and reports a failure if readiness cannot be confirmed.

Managed servers are started explicitly through the dashboard; to also start
ATM10 at machine boot after installation, run
`systemctl --user enable obaffle-mc-atm10.service`.

## Updates and preservation

Every six hours the panel checks stable ATM10 releases with server files on
CurseForge. It shows release notes and the installed/available versions and sends
an alert when a new server file is discovered. By default it uses CurseForge's
public website endpoints, which are undocumented and may change. An optional
CurseForge API key in Settings selects the documented API. A failed check is
shown on the Updates page; it does not replace the last known release.

Approval is tied to the exact server file ID displayed. The update workflow:

1. Checks free space, downloads the official pack over HTTPS, checks its declared
   size and any available official checksums, and validates ZIP paths, CRCs,
   expansion limits, and expected pack layout.
2. Installs the loader in a new release directory while the current server stays
   available. Installer output is available in Console.
3. Gracefully stops the old server. A stop timeout or failed stop prevents copying
   potentially live world files.
4. Creates a full independent snapshot, labeled with the **old version**, date,
   time in UTC, and a unique suffix. Snapshot files get SHA-256 hashes.
5. Copies the world named by `level-name`, Paper dimension folders when present,
   `local`, `journeymap`, server icon, properties, EULA, player/ban/allow lists,
   JVM arguments, and your selected custom paths into the new release.
6. Retains the new pack's config, mods, KubeJS, and loader defaults. Only individual
   custom paths you explicitly selected override them; broad pack directories
   cannot be selected as overrides. Review migration requirements in the release
   notes before approving.
7. Atomically switches the live directory symlink and checks startup. The previous
   release and independent snapshot remain available. A startup failure is shown
   for review; it does **not** automatically roll back a potentially migrated world.

The public website metadata has no cryptographic file checksum; HTTPS, declared
length, and ZIP integrity are checked in that mode. The documented API provides
checksums when available. Download failure does not stop the existing server.

## Backups and rollback

**Backups** lists full snapshots by server/version/date/size. Manual snapshots
stop the server during the copy and bring it back if it was running. Restoring
first verifies the chosen snapshot, stops the current server, creates a separate
`before-restore` snapshot, and copies the selected backup into a new live
directory. Restoring never consumes or edits the original backup. No snapshots
or previous release directories are automatically deleted.

ATM10's inspected 8.6 server archive did not include SimpleBackups. If you add
that mod, the panel detects it, lists ZIP archives under `simplebackups/` or
`backups/`, and can request `simplebackups backup start`. Those archives are
world backups, not complete rollback installations; their restore is left to
the mod's documented procedure. Full snapshots remain available for pack updates.

Snapshot folders are published only after the complete copy and hash inventory
finish. Symbolic links or special files inside server data are rejected for
manual review rather than followed outside the server directory. A panel restart
marks unfinished jobs interrupted instead of replaying an update automatically.
If release activation happened just before a restart, its embedded version record
reconciles the displayed version to the live directory.

## Host files and operations

Private state lives outside Git under `~/.local/share/obaffle-panel/`. On lordgranglebits, its `backups` directory is a symlink to `/srv/MediaArchive/MinecraftBackups` on the dedicated storage disk. Keep the mount and symlink available before starting the panel. Manual world ZIP exports are stored separately under `/srv/MediaArchive/MinecraftExports`.

| Path | Contents |
| --- | --- |
| `panel.sqlite3` | Server/watch configuration, sessions' signing secret, password hash, subscriptions, jobs, audit history, notification queue |
| `vapid.pem` | Web Push private signing key |
| `admin-password.txt` | Initial/recovery login password; removed after password change |
| `backups/<server>/<old-version>-<UTC timestamp>-<id>/` | Full snapshot and hash manifest, physically in `/srv/MediaArchive/MinecraftBackups` on this host |
| `servers/atm10/releases/` | Independent pack installations |
| `servers/atm10/current` | Symlink to the active installation |
| `servers/atm10/installer.log` | Most recent loader setup output |
| `servers/atm10/runner.json` | Managed server configuration |
| `runtime/java21/` | Local Java runtime |

Back up this private state separately. The parent directory is accessible only
to the current user. Login cookies are Secure, HttpOnly, and SameSite=Strict;
write APIs require a session CSRF token and reject foreign origins. Notifications
are queued durably and retried with backoff for up to two days. Endpoint tokens,
passwords, and ntfy topics are not written to the activity feed.

```sh
systemctl --user status server-panel.service
journalctl --user -u server-panel.service -f
systemctl --user restart server-panel.service

# Reset login if necessary; invalidates old sessions.
server-panel/.venv/bin/python server-panel/app.py --reset-password
```

To install dependencies on a replacement host, create `server-panel/.venv` with
Python 3.11+ and install `requirements.txt`. Adjust paths in the unit, run
`app.py --init`, link the unit into `~/.config/systemd/user/`, and enable it.
Set `PANEL_PUBLIC_URL` to the HTTPS address. Bind remains loopback; the tunnel
routes the hostname to `http://127.0.0.1:3010`. Java 21 and tmux are required for
their respective server adapters. User lingering keeps the dashboard running
after logout.

## Verification

```sh
cd server-panel
.venv/bin/python -m unittest -v test_panel.py test_metrics.py
node --check static/app.js
node --check static/sw.js
```

Tests use disposable worlds and cover backup separation, pack-default preservation,
rollback safety snapshots, failed downloads, corrupt backups, archive traversal,
operation locking, pinned approvals, authentication/CSRF, alert retries, and the
real stdin/socket runner. Desktop and mobile browser flows are also checked.
An actual ATM10 installation/update and delivery to your phone require your
installation approval and phone subscription, respectively.

## References

- [Official ATM server and update guide](https://allthemods.github.io/alltheguides/help/server/)
- [Official ATM backup guide](https://allthemods.github.io/alltheguides/help/backups/)
- [ATM10 on CurseForge](https://www.curseforge.com/minecraft/modpacks/all-the-mods-10)
- [CurseForge REST API](https://docs.curseforge.com/rest-api/)
- [Apple home-screen Web Push](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
- [Adoptium archive verification](https://adoptium.net/installation/archives/)

### Dashboard statistics and release notes

While the Servers view is visible, the panel checks the selected running service every five seconds. RAM is systemd MemoryCurrent, including service overhead. CPU uses the change in CPUUsageNSec, with 100% representing one core. Allow two refreshes for the first readings.

The panel checks TPS about every 15 seconds even when the dashboard is closed. It shares each `neoforge tps` query (or `tps` for imported servers) with the dashboard and adds `list` when the server is being viewed. These commands appear in the console. Player counts and TPS require a connected console and supported English responses in `logs/latest.log`. A dash indicates unavailable data.

Jedediah sends one low TPS alert per server after five continuous minutes below 18 TPS. The alert includes the server name and latest reading. A reading of 18 TPS or higher silently rearms the alert. Missing or stale responses break the five-minute streak. Timing starts over after a restart. Minecraft debug mode and active panel jobs pause polling and clear the observations. See `TPS_LIMIT`, `TPS_DURATION` and `QUERY_INTERVAL` in `metrics.py`.

Only registered, running servers with a managed or tmux console and a readable local log can report TPS here. A game running on a separate host needs its own metrics connection.

The shared admin login uses browser storage for the theme and last displayed changelog. For a significant panel release, edit `#changes` in `static/index.html` and assign a new unique `changelogId` in `static/app.js`. Leave it unchanged for routine deployments and modpack updates.
