"""The shared notes of one chat: .md files in one folder, and nothing outside it.
Both agents get this as a small MCP server (python3 notes.py FOLDER), so they need no write access of their own."""
import fcntl, json, os, re, sys, time
from pathlib import Path

LIMIT = 200_000  # characters in one note
MOST = 200  # notes the agents can make in one chat
OLD = 20  # texts kept of a note that an agent wrote anew


def path(folder, name):
    """The file of a note, or None when the name is not a plain one."""
    name = str(name).strip()
    name = name if name.lower().endswith(".md") else name + ".md"
    return Path(folder) / name if re.fullmatch(r"\w[\w .-]{0,80}\.md", name, re.I) else None


def listing(folder):
    files = [f for f in Path(folder).glob("*") if path(folder, f.name) == f and f.is_file() and not f.is_symlink()]
    return sorted(({"name": f.name, "at": f.stat().st_mtime} for f in files), key=lambda n: -n["at"])


def sync_dir(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(f, text):
    if len(text) > LIMIT:
        raise ValueError(f"Too long: a note holds {LIMIT} characters.")
    part = f.with_name("." + f.name + ".part")
    with part.open("w") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    part.replace(f)
    sync_dir(f.parent)
    sync_dir(f.parent.parent)  # the note's folder may be new too


def type_in(folder, name, text, base):
    """What someone typed on the page. base is the text they started from: if the note says something else by now, nothing is
    written and that text comes back, for the page to bring together. base None: a new note."""
    f = path(folder, name)
    if not f or f.is_symlink():
        raise ValueError("Use a plain name such as plan.md.")
    Path(folder).mkdir(parents=True, exist_ok=True)
    with open(Path(folder) / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = f.read_text() if f.is_file() else None
        if now is None and base is not None:
            raise ValueError("this note was renamed or deleted meanwhile.")
        if now is not None and now != base:
            return now
        if now != text:
            save(f, text)
    return None


def rename(folder, name, new):
    """Give a note another name, never the name of another note. Only the page does this."""
    f, to = path(folder, name), path(folder, " ".join(str(new).split()))
    if not to:
        raise ValueError("A name takes letters, digits, spaces, dots and dashes, up to 80.")
    if not f or f.is_symlink() or not f.is_file():
        raise ValueError("This note is gone.")
    with open(Path(folder) / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if to.is_symlink() or to.exists() and not to.samefile(f):
            raise ValueError(f"There is already a note called {to.name}.")
        f.rename(to)
    return to.name


def remove(folder, name):
    """Take a note out of the list. It moves to .deleted in the same folder, so undo can bring it back. Only the page does this."""
    f = path(folder, name)
    if not f or f.is_symlink() or not f.is_file():
        raise ValueError("This note is already gone.")
    bin_ = Path(folder) / ".deleted"
    bin_.mkdir(exist_ok=True)
    with open(Path(folder) / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        gone = f"{time.time_ns()} {f.name}"
        f.rename(bin_ / gone)
    return gone


def restore(folder, gone):
    n, _, name = str(gone).partition(" ")
    f = path(folder, name)
    old = Path(folder) / ".deleted" / f"{n} {name}"
    if not n.isdigit() or not f or f.name != name or not old.is_file():
        raise ValueError("This note can't be brought back.")
    with open(Path(folder) / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if f.exists():
            raise ValueError(f"There is a new {name} by now, so the old one stays deleted.")
        old.rename(f)


def keep_old(f):
    """An agent writes a note anew: its old text stays in .replaced beside it, for the same 30 days as a deleted one."""
    aside = f.parent / ".replaced"
    aside.mkdir(exist_ok=True)
    (aside / f"{time.time_ns()} {f.name}").write_bytes(f.read_bytes())
    for old in sorted(x for x in aside.iterdir() if x.name.partition(" ")[2] == f.name)[:-OLD]:
        old.unlink()


def use(folder, tool, a):
    if tool == "list_notes":
        return "\n".join(n["name"] for n in listing(folder)) or "No notes yet."
    f = path(folder, a["name"])
    if not f or f.is_symlink():
        raise ValueError("Use a plain name such as plan.md, without a folder.")
    if tool != "write_note" and not f.is_file():
        raise ValueError(f"There is no note called {f.name}.")
    if tool == "read_note":
        return f.read_text()
    if tool == "write_note":
        if f.exists() and not a.get("replace"):
            raise ValueError(f"{f.name} exists. Use edit_note to change a part, or replace=true to write all of it anew.")
        if not f.exists() and len(listing(folder)) >= MOST:
            raise ValueError(f"This chat has {MOST} notes, more don't fit. Change one that exists.")
        if f.exists() and len(a["text"]) <= LIMIT:
            keep_old(f)
        save(f, a["text"])
    else:
        text, old = f.read_text(), a.get("old", "")
        if old and text.count(old) != 1:
            raise ValueError(f"The old text is in the note {text.count(old)} times, it has to be there once. Read the note again.")
        save(f, text.replace(old, a["new"]) if old else text.rstrip("\n") + "\n" + a["new"] + "\n")
    return f"Saved {f.name}."


TEXT = {"type": "string"}
TOOLS = [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r},
          "annotations": {"readOnlyHint": n in ("list_notes", "read_note"), "destructiveHint": False, "openWorldHint": False}} for n, d, p, r in (
    ("list_notes", "List the shared notes of this chat, newest first.", {}, []),
    ("read_note", "Read a shared note.", {"name": TEXT}, ["name"]),
    ("write_note", "Write a new shared note (Markdown, a plain name such as plan.md). People type in the notes too: to change one that exists, use edit_note.", {"name": TEXT, "text": TEXT, "replace": {"type": "boolean"}}, ["name", "text"]),
    ("edit_note", "Change a shared note: replace the text old, which is in it once, with new. Without old, new is added at the end.",
     {"name": TEXT, "old": TEXT, "new": TEXT}, ["name", "new"]))]


def call(folder, tool, a):
    """One use of a tool: its answer, and whether it went wrong."""
    try:
        if tool not in [t["name"] for t in TOOLS]:
            raise ValueError("No such tool.")
        Path(folder).mkdir(parents=True, exist_ok=True)
        with open(Path(folder) / ".lock", "w") as lock:  # several agents can write at the same moment
            fcntl.flock(lock, fcntl.LOCK_EX)
            return use(folder, tool, a), False
    except KeyError as e:
        return f"Missing: {e}", True
    except (ValueError, OSError, TypeError, AttributeError) as e:
        return str(e), True


def serve(folder):
    for line in sys.stdin:
        d = json.loads(line)
        if "id" not in d or "method" not in d:
            continue
        out, p = {"jsonrpc": "2.0", "id": d["id"]}, d.get("params") or {}
        if d["method"] == "initialize":
            out["result"] = {"protocolVersion": p.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "room_notes", "version": "1"}}
        elif d["method"] == "tools/list":
            out["result"] = {"tools": TOOLS}
        elif d["method"] == "ping":
            out["result"] = {}
        elif d["method"] == "tools/call":
            text, bad = call(folder, p.get("name"), p.get("arguments") or {})
            out["result"] = {"content": [{"type": "text", "text": text}], "isError": bad}
        else:
            out["error"] = {"code": -32601, "message": "not available"}
        print(json.dumps(out), flush=True)


if __name__ == "__main__":
    os.umask(0o077)  # for this user alone, like all of Rabble's files
    serve(sys.argv[1])
