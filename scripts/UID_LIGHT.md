# ProLiant UID status light

The blue UID LED flashes at half-second on and off intervals while ATM10 is
starting, stopping, or restarting. Once the server settles, it flashes at
one-second on and off intervals if an OpenSSH login with a terminal is open. Otherwise, it
is solid blue while ATM10 is running and off when it is stopped.

## Check the LED from the host

Run these before enabling the watcher. Verify that blue stays on with the first
command and turns off with the second.

```sh
sudo apt install ipmitool
sudo ipmitool -I open chassis identify force
sudo ipmitool -I open chassis identify 0
```

## Select a service and enable the watcher

From the repository root, install root-owned copies of the watcher and unit.

```sh
sudo install -D -o root -g root -m 0644 scripts/uid-light.py /usr/local/lib/obaffle/uid-light.py
sudo install -o root -g root -m 0644 scripts/uid-light.service /etc/systemd/system/uid-light.service
sudo install -o root -g root -m 0644 scripts/uid-light.env /etc/default/uid-light
```

The included configuration watches `obaffle-mc-atm10.service` under
`aidensmith`'s user service manager. To change what the light tracks, edit
`UID_LIGHT_UNIT` in `/etc/default/uid-light`. Set `UID_LIGHT_USER` for a user
service or omit it for a system service. Remove `UID_LIGHT_ATM10_PANEL_DB`
when switching away from ATM10. It enables Minecraft readiness tracking from
the current service invocation's journal and tracks panel-initiated restarts.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now uid-light.service
sudo journalctl -u uid-light.service -n 30
```

After changing the selected service, run `sudo systemctl restart uid-light.service`.
To return to manual UID control, run `sudo systemctl disable --now uid-light.service`.
