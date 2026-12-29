"""Configure both clients and all three managers without changing unrelated settings."""

from connect import ET, api, json, keys, kinds, secret, session, state
from guard import BASE, MAPPINGS, qbit, setup
from media_scan import BLOCK, version


def mappings(app, configure=False):
    keys[app] = ET.parse(state / app / "config.xml").findtext("ApiKey")
    existing = api(app, "remotepathmapping")
    for client, sub in MAPPINGS.items():
        desired = {
            "host": client,
            "remotePath": "/data/" + sub + "/",
            "localPath": "/data/approved/" + sub + "/",
        }
        matches = [m for m in existing if m["host"] == client]
        if not matches and configure:
            matches = [api(app, "remotepathmapping", desired)]
        if len(matches) != 1 or any(
            matches[0][k].rstrip("/") != v.rstrip("/") for k, v in desired.items()
        ):
            raise RuntimeError(app + " mapping needs review for " + client)
    print(app, "both scan paths configured")


def exclusions():
    with qbit() as client:
        try:
            current = client.get(BASE + "app/preferences", timeout=10).json()
            patterns = set(current["excluded_file_names"].splitlines())
            patterns.update("*." + suffix for suffix in BLOCK)
            desired = {
                "excluded_file_names_enabled": True,
                "excluded_file_names": "\n".join(sorted(patterns)),
            }
            client.post(
                BASE + "app/setPreferences",
                data={"json": json.dumps(desired)},
                timeout=12,
            ).raise_for_status()
            saved = client.get(BASE + "app/preferences", timeout=10).json()
            if not saved["excluded_file_names_enabled"] or not patterns.issubset(
                saved["excluded_file_names"].splitlines()
            ):
                raise RuntimeError("qBittorrent exclusions not active")
            print("qBittorrent exclusions:", len(patterns))
        finally:
            client.post(BASE + "auth/logout", timeout=8)
    url = "http://127.0.0.1:8081/api"

    def sab(mode, **params):
        res = session.post(
            url,
            data=dict(
                mode=mode,
                output="json",
                section="misc",
                apikey=secret("sabnzbd-key"),
                **params,
            ),
            timeout=12,
        )
        res.raise_for_status()
        return res.json()

    def settings():
        return sab("get_config")["config"]["misc"]

    cfg = settings()
    # SAB action 1 pauses the job for review. Never select abort/delete.
    unsafe = set(cfg["unwanted_extensions"]) | {
        "exe",
        "com",
        "scr",
        "cmd",
        "bat",
        "lnk",
        "vbs",
        "ps1",
        "msi",
        "js",
        "jar",
        "hta",
        "pif",
        "dll",
        "sh",
    }
    sab("set_config", keyword="unwanted_extensions", value=",".join(sorted(unsafe)))
    sab("set_config", keyword="action_on_unwanted_extensions", value="1")
    cfg = settings()
    if (
        not unsafe.issubset(cfg["unwanted_extensions"])
        or int(cfg["action_on_unwanted_extensions"]) != 1
    ):
        raise RuntimeError("SABnzbd exclusions need review")
    print("SABnzbd pause list:", len(unsafe))


if __name__ == "__main__":
    setup()
    print(version())
    for app in kinds:
        mappings(app, True)
    exclusions()
