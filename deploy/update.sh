#!/usr/bin/env bash
# Redeploy after pushing new commits: ssh into the VM and run  bash ~/causaltwin/deploy/update.sh
set -euo pipefail
cd "$HOME/causaltwin"
git pull --ff-only
sudo docker compose --profile edge up -d --build
sudo docker image prune -f >/dev/null
sudo docker compose ps
