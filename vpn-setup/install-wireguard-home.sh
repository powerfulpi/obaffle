#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo."
    exit 1
fi

phone_public_key=${1:-}
if [[ ! "$phone_public_key" =~ ^[A-Za-z0-9+/]{43}=$ ]]; then
    echo "Usage: sudo bash $0 PHONE_PUBLIC_KEY"
    exit 1
fi
config=/etc/wireguard/wg0.conf
if [[ -e "$config" ]]; then
    echo "Existing $config found. Inspect it before replacing it."
    exit 1
fi

umask 077
install -d -m 700 /etc/wireguard
private_key=$(wg genkey)
cat > "$config" <<CONFIG
[Interface]
Address = 10.77.0.1/24
ListenPort = 51820
PrivateKey = $private_key
PostUp = iptables -I FORWARD -i %i -o eno1 -s 10.77.0.0/24 -j ACCEPT; iptables -I FORWARD -i eno1 -o %i -d 10.77.0.0/24 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT; iptables -t nat -A POSTROUTING -s 10.77.0.0/24 -o eno1 -j MASQUERADE
PostDown = iptables -D FORWARD -i %i -o eno1 -s 10.77.0.0/24 -j ACCEPT; iptables -D FORWARD -i eno1 -o %i -d 10.77.0.0/24 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT; iptables -t nat -D POSTROUTING -s 10.77.0.0/24 -o eno1 -j MASQUERADE

[Peer]
PublicKey = $phone_public_key
AllowedIPs = 10.77.0.2/32
CONFIG
unset private_key
printf 'net.ipv4.ip_forward = 1\n' > /etc/sysctl.d/90-wireguard-home.conf
sysctl -p /etc/sysctl.d/90-wireguard-home.conf
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    ufw allow 51820/udp
fi
systemctl enable --now wg-quick@wg0
echo "Server public key:"
wg show wg0 public-key
wg show wg0 listen-port
