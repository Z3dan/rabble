#!/bin/sh
# Installs or updates the agents' own command-line tools, each from its maker, at every start.
get() {
  echo "Getting $1. The first time takes a few minutes."
  if curl -fsSL --retry 3 "$2" -o "/tmp/$1.sh" && CODEX_NON_INTERACTIVE=1 bash "/tmp/$1.sh" >"/tmp/$1.log" 2>&1 </dev/null; then
    echo "$1 is ready."
  else
    echo "$1 could not be installed or updated:"; tail -n 5 "/tmp/$1.log" 2>/dev/null
  fi
}
export PATH="$HOME/.local/bin:$PATH"
for tool in $RABBLE_TOOLS; do
  case $tool in
    claude) get claude https://claude.ai/install.sh ;;
    codex) get codex https://chatgpt.com/codex/install.sh ;;
    agy) get agy https://antigravity.google/cli/install.sh ;;
    *) echo "RABBLE_TOOLS: $tool is unknown. Use claude, codex and agy." ;;
  esac
done
