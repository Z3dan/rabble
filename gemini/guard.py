"""Asked by Gemini's command-line tool before every tool call. Only what is listed here runs: the shared notes, web search and the files of this chat."""
import json, signal, sys
from pathlib import Path

FILES = Path(__file__).resolve().parent.parent / "files"


def allowed(d):
    name, args = d["toolCall"]["name"], d["toolCall"].get("args") or {}
    if name == "search_web" or name.startswith("mcp_room_notes_"):
        return True
    if name == "read_file" and args.get("Path"):
        here = [w for w in (Path(w).resolve() for w in d.get("workspacePaths") or []) if FILES in w.parents]
        return any(w in Path(args["Path"]).resolve().parents for w in here)
    return False


signal.alarm(60)  # ends it if it hangs, and the hook then refuses
try:
    ok = allowed(json.load(sys.stdin))
except Exception:
    ok = False
print(json.dumps({"decision": "allow"} if ok else {"decision": "deny", "reason": "Not available in this room. You can talk, search the web, use the room_notes tools and read the files attached to this chat. Go on without it."}))
