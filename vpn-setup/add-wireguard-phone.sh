#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 || -z ${SUDO_USER:-} || $SUDO_USER == root ]]; then
    echo "Run this script with sudo from your normal user account."
    exit 1
fi
if [[ $# -ne 1 ]]; then
    echo "Usage: sudo bash $0 PUBLIC_IPV4"
    exit 1
fi
endpoint=$(python3 -c 'import ipaddress, sys; print(ipaddress.IPv4Address(sys.argv[1]))' "$1")
home=$(getent passwd "$SUDO_USER" | cut -d: -f6)
profile="$home/Home-New-Phone.conf"
config=/etc/wireguard/wg0.conf
umask 077

exec 9>/run/lock/wireguard-phone.lock
flock -x 9
if [[ -e "$profile" || -L "$profile" ]]; then
    echo "Profile already exists at $profile. Move it to a safe location before creating another."
    exit 1
fi

server_key=$(wg show wg0 public-key)
active_ips=$(wg show wg0 allowed-ips)
address=$(python3 - "$config" "$active_ips" <<'PY'
import ipaddress
import sys

networks = []
with open(sys.argv[1]) as config:
    for line in config:
        key, _, value = line.partition("=")
        if key.strip().lower() == "allowedips":
            networks.extend(ipaddress.ip_network(item.strip(), strict=False)
                            for item in value.split("#", 1)[0].split(","))
for line in sys.argv[2].splitlines():
    for item in line.split()[1:]:
        if item != "(none)":
            networks.append(ipaddress.ip_network(item.rstrip(","), strict=False))
for address in ipaddress.IPv4Network("10.77.0.0/24").hosts():
    if str(address) != "10.77.0.1" and not any(address in net for net in networks):
        print(address)
        break
else:
    sys.exit("No free phone address in the WireGuard subnet.")
PY
)

private_key=$(wg genkey)
public_key=$(printf '%s\n' "$private_key" | wg pubkey)
backup=$(mktemp /etc/wireguard/wg0.conf.backup.XXXXXXXX)
cp -p "$config" "$backup"
updated=$(mktemp /etc/wireguard/wg0.conf.new.XXXXXXXX)
trap 'rm -f "$updated"' EXIT
cp -p "$config" "$updated"
printf '\n[Peer]\n# Phone added %s\nPublicKey = %s\nAllowedIPs = %s/32\n' "$(date +%F)" "$public_key" "$address" >> "$updated"

# Create the private client file as the requesting user, without overwriting files.
sudo -u "$SUDO_USER" bash -c 'umask 077; set -o noclobber; cat > "$1"' _ "$profile" <<CONFIG
[Interface]
PrivateKey = $private_key
Address = $address/32
DNS = 1.1.1.1

[Peer]
PublicKey = $server_key
Endpoint = $endpoint:51821
AllowedIPs = 0.0.0.0/0
PersistentKeepalive = 25
CONFIG
unset private_key

if ! wg set wg0 peer "$public_key" allowed-ips "$address/32"; then
    rm -f "$profile"
    exit 1
fi
if ! mv -f "$updated" "$config"; then
    wg set wg0 peer "$public_key" remove
    rm -f "$profile"
    exit 1
fi

echo "Added phone peer $address/32. Private profile: $profile"
if command -v qrencode >/dev/null; then
    echo "Scan this private QR code with the WireGuard mobile app:"
    qrencode -t ANSIUTF8 < "$profile"
fi
