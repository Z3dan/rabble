#!/bin/sh
# Installs the agents' own command-line tools that are missing, each from its maker. With "update" it gets the newest of all of them.
if [ "$(id -u)" = 0 ]; then
  unset RABBLE_PASSWORD # the installers have no use for it
  export HOME=/data
  exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups --inh-caps=-all --no-new-privs sh "$0" "$@"
fi
export PATH="$HOME/.local/bin:$PATH"
update=${1:-}
get() {
  [ "$update" = update ] || ! command -v "$1" >/dev/null || return 0
  echo "Getting $1. This can take a few minutes."
  if curl -fsSL --retry 3 "$2" -o "/tmp/$1.sh" && CODEX_NON_INTERACTIVE=1 bash "/tmp/$1.sh" >"/tmp/$1.log" 2>&1 </dev/null; then
    echo "$1 is ready."
  else
    echo "$1 could not be installed or updated:"; tail -n 5 "/tmp/$1.log" 2>/dev/null
  fi
}
for tool in $RABBLE_TOOLS; do
  case $tool in
    claude) get claude https://claude.ai/install.sh ;;
    codex) get codex https://chatgpt.com/codex/install.sh ;;
    agy) get agy https://antigravity.google/cli/install.sh ;;
    *) echo "RABBLE_TOOLS: $tool is unknown. Use claude, codex and agy." ;;
  esac
done
