#!/bin/sh
# Tests the page with stand-ins for both agents (tests/bin), so nothing is sent and no allowance is used.
# Two runs at once need different ports: PORT=8670 tests/run.sh. Needs Node with Playwright and Chromium. The tests run side by side, two for each processor. Screenshots go to $SHOTS, or /tmp.
cd "$(dirname "$0")" || exit 1

one() {
  dir=$(mktemp -d); cp -r ../*.py ../*.html ../icon.svg ../gemini "$dir"; mkdir -p "$dir/chats" "$dir/home/.local/bin"; cp bin/* "$dir/home/.local/bin"
  [ "$1" = settings ] || touch "$dir/home/in"
  case $1 in settings|gemini|open) ;; *) rm "$dir/home/.local/bin/agy";; esac
  idle=1800; [ "$1" = keep ] && idle=4
  sed "s/^LOOK = [0-9]*/LOOK = 1/; s/^IDLE = [0-9]*/IDLE = $idle/" ../rabble.py > "$dir/rabble.py"
  echo "{\"name\": \"Sam\", \"port\": $2}" > "$dir/config.json"
  echo '{"messages": [{"who": "User", "text": "@claude What is in this folder?", "kind": "message", "at": 1700000000, "to": ["Claude"]}, {"who": "Claude", "text": "A **readme** and two scripts.", "kind": "message", "at": 1700000005, "took": 5, "steps": [["read", "README.md"]]}]}' > "$dir/chats/first.json"
  (cd "$dir" && PATH="$(dirname "$(command -v python3)"):/usr/bin:/bin" HOME="$dir/home" CODEX_HOME= exec python3 rabble.py >/dev/null) & server=$!
  for i in $(seq 40); do sleep .25; curl -sf -o /dev/null "http://localhost:$2/" && break; done
  if PORT=$2 ROOM="$dir" node "$1.js" > "$dir/out" 2>&1; then echo "$1: ok"; result=0; else echo "$1: FAILED"; grep -v '^ok' "$dir/out"; result=1; fi
  kill $server; wait $server 2>/dev/null
  # nothing the server started may outlive it
  sleep 1; if pgrep -f "$dir/home/.local/bin/" >/dev/null; then echo "$1: LEFT RUNNING"; pgrep -af "$dir/home/.local/bin/"; result=1; fi
  rm -r "$dir"
  return $result
}

port=${PORT:-8470} jobs='' failed=0 room=$(($(getconf _NPROCESSORS_ONLN) * 2)) running=0
finish() { for j in $jobs; do wait "$j" || failed=1; done; jobs='' running=0; }
for t in ${*:-chats list commands buttons names notes rename edit settings files delete heavy gemini keep open transcript faults login links guard guess trouble page}; do
  [ $running -lt $room ] || finish
  port=$((port + 1)) running=$((running + 1)); one "$t" $port & jobs="$jobs $!"
done
finish
exit $failed
