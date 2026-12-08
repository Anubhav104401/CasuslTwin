#!/usr/bin/env bash
# One-shot setup for an Oracle Cloud Ubuntu 22.04/24.04 VM (Ampere A1 ARM or x86).
# Usage on the VM:
#   export DUCKDNS_SUBDOMAIN=causaltwin DUCKDNS_TOKEN=xxxxxxxx-xxxx REPO=https://github.com/<you>/causaltwin.git
#   bash setup_vm.sh
set -euo pipefail
: "${DUCKDNS_SUBDOMAIN:?set DUCKDNS_SUBDOMAIN (the part before .duckdns.org)}"
: "${DUCKDNS_TOKEN:?set DUCKDNS_TOKEN (from duckdns.org)}"
: "${REPO:?set REPO (your GitHub clone URL)}"
DOMAIN="${DUCKDNS_SUBDOMAIN}.duckdns.org"
APP_DIR="$HOME/causaltwin"

echo "==> 1/5 Docker"
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "==> 2/5 Open ports 80/443 in the VM firewall (Oracle images ship strict iptables rules)"
# Insert just above Oracle's catch-all REJECT rule (rules after it never match).
REJ=$(sudo iptables -L INPUT --line-numbers -n | awk '$2=="REJECT"{print $1; exit}'); REJ=${REJ:-1}
for p in 443 80; do
  sudo iptables -C INPUT -p tcp -m state --state NEW --dport $p -j ACCEPT 2>/dev/null || sudo iptables -I INPUT "$REJ" -m state --state NEW -p tcp --dport $p -j ACCEPT
done
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent >/dev/null
sudo netfilter-persistent save

echo "==> 3/5 DuckDNS: point $DOMAIN at this VM, refresh every 5 minutes"
mkdir -p "$HOME/duckdns"
cat > "$HOME/duckdns/duck.sh" <<EOF
#!/bin/sh
curl -fsS "https://www.duckdns.org/update?domains=${DUCKDNS_SUBDOMAIN}&token=${DUCKDNS_TOKEN}&ip=" -o "$HOME/duckdns/duck.log"
EOF
chmod 700 "$HOME/duckdns/duck.sh"
"$HOME/duckdns/duck.sh" && echo "DuckDNS says: $(cat "$HOME/duckdns/duck.log")"
( crontab -l 2>/dev/null | grep -v duck.sh; echo "*/5 * * * * $HOME/duckdns/duck.sh >/dev/null 2>&1" ) | crontab -

echo "==> 4/5 Code"
if [ -d "$APP_DIR/.git" ]; then git -C "$APP_DIR" pull --ff-only; else git clone "$REPO" "$APP_DIR"; fi
# Keep any tokens already in .env (copy yours with: scp .env ubuntu@IP:~/causaltwin/.env); fill the rest.
touch "$APP_DIR/.env"; chmod 600 "$APP_DIR/.env"; mkdir -p "$APP_DIR/secrets"
setkv() { grep -q "^$1=." "$APP_DIR/.env" || { sed -i "/^$1=/d" "$APP_DIR/.env"; echo "$1=$2" >> "$APP_DIR/.env"; }; }
rnd() { openssl rand -hex 24; }
setkv DOMAIN "$DOMAIN"; setkv DUCKDNS_SUBDOMAIN "$DUCKDNS_SUBDOMAIN"; setkv PUBLIC_URL "https://$DOMAIN"
setkv POSTGRES_PASSWORD "$(rnd)"; setkv API_KEY "$(rnd)"; setkv METRICS_TOKEN "$(rnd)"

echo "==> 5/5 Build and start (Caddy fetches a Let's Encrypt certificate automatically)"
cd "$APP_DIR"
sudo docker compose --profile edge up -d --build
sudo docker compose ps
echo
echo "Done. Open https://$DOMAIN in ~1 minute (first certificate takes a moment)."
