#!/bin/bash
set -euo pipefail
umask 022
target=/data/hx-v11-office
socket=hx-v11-office.socket
service=hx-v11-office@.service
test "$(id -u)" = 0
test "$(uname -m)" = x86_64
id hxapp >/dev/null
df -h /data
du -sh /data/huaxin/backups /data/huaxin/private
test "$(df -B1 --output=avail /data | tail -1)" -gt 4294967296
test ! -e "$target"
test ! -e /run/hx-v11-office.sock
for unit in "$socket" "$service"; do test ! -e "/etc/systemd/system/$unit"; done
if id hxconvert >/dev/null 2>&1; then echo 'account exists, inspect first'; exit 1; fi
before=$(systemctl show hx-platform-api hx-platform-gateway hx-platform-web hx-platform-postgres huaxin-ai@llm huaxin-ai@embedding huaxin-ai@reranker nginx -p MainPID --value)
useradd -r -M -d /nonexistent -s /usr/sbin/nologin hxconvert
mkdir -m755 "$target" "$target/root"
tar --no-same-owner -xzf office-root.tar.gz -C "$target/root"
cd "$target/root"
mkdir -p proc dev run tmp var/tmp
find usr -type f -perm /6000 -exec chmod ug-s {} +
cd - >/dev/null
install -m644 worker.py "$target/root/"
install -m644 "$socket" "$service" /etc/systemd/system/
install -d -m755 "$target/probe"
install -m644 W P X probe.py "$target/probe"
systemctl daemon-reload
systemctl start "$socket"
runuser -u hxapp -- python3 -I -B "$target/probe/probe.py" "$target/probe"
systemctl show "$socket" -p NConnections -p NAccepted -p ActiveState
test "$before" = "$(systemctl show hx-platform-api hx-platform-gateway hx-platform-web hx-platform-postgres huaxin-ai@llm huaxin-ai@embedding huaxin-ai@reranker nginx -p MainPID --value)"
echo "independent office OK, PIDs unchanged, socket not enabled at boot"
