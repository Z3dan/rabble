#!/bin/sh
# Starts as root to hand /data to PUID:PGID. Everything after that runs as that user.
set -eu
password=${RABBLE_PASSWORD:-}
unset RABBLE_PASSWORD # the agents could read it there
[ -n "$password" ] || { echo "Set RABBLE_PASSWORD, at least 8 characters. Whoever opens the page can use your accounts."; exit 1; }
[ "$PUID" != 0 ] || { echo "PUID 0 is root. Pick an ordinary user."; exit 1; }
getent passwd "$PUID" >/dev/null || echo "rabble:x:$PUID:$PGID::/data:/bin/sh" >>/etc/passwd
mkdir -p /data/rabble
chown "$PUID:$PGID" /data /data/rabble
export HOME=/data
as_user="setpriv --reuid=$PUID --regid=$PGID --clear-groups --inh-caps=-all --no-new-privs"
($as_user sh /app/docker/tools.sh &) # from a subshell, so tini reaps it, not the room
exec $as_user python3 /app/rabble.py --data /data/rabble --listen 0.0.0.0 --password <<END
$password
END
