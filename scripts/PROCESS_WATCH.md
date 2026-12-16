# Process watcher

The [Obaffle server dashboard](../server-panel/README.md) now owns monitoring
and phone alerts on this host. Use **Processes** at `https://panel.shantry.com`
to manage watches. The original topic and selections were imported, and the
standalone service is disabled to prevent duplicate alerts. The commands below
remain available for a separate standalone installation; they do not change
the dashboard's database.

This server's process watcher sends an ntfy phone notification when a selected
service or process is down for two consecutive 15-second checks, and another
notification when it comes back. It keeps the last reported state across
watcher restarts so an outage does not create repeated alerts. It uses only
Python's standard library.

## Phone setup

1. Install the **ntfy** app on your phone.
2. Run `python3 scripts/process-watch.py init` from the repository root.
3. In the app, subscribe to the URL printed by `init`. Treat that URL as a
   private link: anyone who knows the topic can read its alerts.
4. Run `python3 scripts/process-watch.py test` and confirm the alert arrives.

The topic is saved in `~/.config/obaffle-process-watch/config.json`, with file
permissions limited to your user. The ntfy public service receives alert text
and may cache it; use a private ntfy server if you need different data handling.

## Choose what to watch

```sh
python3 scripts/process-watch.py add-service radio.service
python3 scripts/process-watch.py add-service docker.service --system
python3 scripts/process-watch.py add-process '/path/to/my/program' --name 'My program'
python3 scripts/process-watch.py list
python3 scripts/process-watch.py remove 2
```

User systemd services are the default. Use `--system` for a system service.
For an ordinary process, use a distinctive fragment of its command line that
will still match when it restarts. Only processes owned by your user are
searched. A process with a generic fragment such as `python` can match an
unrelated program and hide an outage, so use its script or executable path.

New choices are read on the next check. `list` shows their live status. A
service that is meant to run only on a schedule should not be watched as an
always-running target.

## Run continuously

```sh
mkdir -p ~/.config/systemd/user
ln -s /home/aidensmith/obaffle/scripts/process-watch.service ~/.config/systemd/user/process-watch.service
systemctl --user daemon-reload
systemctl --user enable --now process-watch.service
journalctl --user -u process-watch.service -f
```

This host already has user lingering enabled, so the user service continues
after logout. To run a single check manually, use
`python3 scripts/process-watch.py check`. State is stored in
`~/.local/state/obaffle-process-watch/state.json`. Delivery failures are logged
and retried on the next check. If this machine, its network, or the watcher
itself is down, it cannot send an alert; an external monitor is needed to
detect a complete host outage.
