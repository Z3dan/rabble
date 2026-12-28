#!/usr/bin/env python3
"""One page where you talk to Claude Code, Codex and your own local models together. It runs the command-line tools, signed in as you.
Listens only on this machine unless you start it with a password: see README.md."""
import argparse, base64, binascii, contextlib, functools, getpass, hashlib, hmac, itertools, json, os, re, secrets, shutil, signal, subprocess, sys, tempfile, threading, time, tomllib, weakref
from collections import defaultdict
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlparse

import local, notes

HERE = Path(__file__).resolve().parent
ARGS = argparse.ArgumentParser(description="One page to talk to Claude Code, Codex, Gemini and local models together.")
ARGS.add_argument("--data", type=Path, default=HERE, help="folder for chats, notes, files and config.json, instead of this app's own")
ARGS.add_argument("--password", action="store_true", help="ask for a password at the start, and on the page before it shows anything")
ARGS.add_argument("--listen", default="127.0.0.1", help="address to listen on, 0.0.0.0 for the whole network. Needs --password")
ARGS = ARGS.parse_args()
if ARGS.listen not in ("127.0.0.1", "::1", "localhost") and not ARGS.password:
    sys.exit("Anyone on your network could use your accounts: --listen needs --password.")
OPEN = os.umask(0o077)  # what is written here is for this user alone: chats, notes, files. The agents' tools keep the usual rights
DATA = ARGS.data.resolve()
DATA.mkdir(parents=True, exist_ok=True)
CONFIG = {"name": "the user",       # what the agents call you
          "folder": str(Path.cwd()),  # what they may read
          "port": 8460,
          "replies": 4,             # how often the agents may answer each other after one message from you
          "hosts": [],              # names this page is opened under, besides localhost
          "secure_cookies_only": False,  # behind an HTTPS-only proxy
          "codex_reads": None,      # whether Codex can open files here. None: find out, its sandbox doesn't work in every container
          "claude_chats": False,    # true: Claude may message your other Claude Code chats
          "models": [],             # local models: {"name": "Qwen", "url": "http://localhost:8080/v1", "key": "", "model": ""}
          "start": {}}              # model and effort a new chat starts with, e.g. {"Codex": {"model": "...", "effort": "medium"}}
if (DATA / "config.json").exists():
    try:
        CONFIG.update(json.loads((DATA / "config.json").read_text()))
    except (OSError, ValueError, TypeError) as e:
        sys.exit(f"{DATA / 'config.json'} can't be read: {e}. Correct it, or move it away to start with the standard settings.")
CONFIG["models"] = [{"name": "Local", "key": "", "model": "", **m} for m in CONFIG["models"]]  # typed by hand, some may be left out


def limit(n):
    """How many replies in a row, 1 to 50, or None if it isn't such a number."""
    try:
        return int(n) if 1 <= int(n) <= 50 else None
    except (TypeError, ValueError, OverflowError):
        return None


def colour_in(models, colours, renamed=()):
    """A number for the colour of each local model's name. A renamed one takes its colour along, and old names keep theirs, for the old messages."""
    colours, now = dict(colours), {m["name"] for m in models}
    for old, new in renamed:
        if old in colours and old not in now and new not in colours and colours[old] not in [colours.get(n) for n in now]:
            colours[new] = colours[old]
    for m in models:
        if m["name"] not in colours:
            taken = [colours.get(n) for n in now]
            colours[m["name"]] = next(i for i in range(len(models) + 1) if i not in taken)
    return colours


CONFIG["replies"] = limit(CONFIG["replies"]) or 4
CONFIG["colours"] = colour_in(CONFIG["models"], CONFIG.get("colours", {}))
FOLDER = str(Path(CONFIG["folder"]).expanduser().resolve())
if not Path(FOLDER).is_dir():
    sys.exit(f"The folder in config.json doesn't exist: {FOLDER}")
CHATS, NOTES, FILES, USED = DATA / "chats", DATA / "notes", DATA / "files", DATA / "allowance.json"
GONE = CHATS / "deleted"
GEMINI = DATA / "gemini"  # where Gemini works. guard.py finds this room's files beside it
if DATA != HERE:
    shutil.copytree(HERE / "gemini", GEMINI, dirs_exist_ok=True)
HIGH = 100_000  # tokens an agent carries in a chat before the page suggests shortening
DAYS = 30  # how long a deleted chat or note is kept
UPLOAD = 30_000_000  # bytes of files with one message
MANY = 100  # files with one message
AGAIN = 200_000  # characters of a chat that an agent reads again when its session is gone
INLINE = 60_000  # characters of a text file, for an agent that can't open files itself
BRIEF = ("You are {me} in a chat room with {name} and {others}. Lines below start with who wrote them. Answer the latest message from {name} "
         "directly, in a few short lines. Your answer appears in the room as it is; don't put your name in front. "
         "You can talk here{can}, but not change anything except the shared notes: .md files of this chat that everyone here "
         "sees, for plans and lists worth keeping. The room_notes tools read and write them. Write there when {name} asks or agrees, and say which note you changed. "
         "To ask another agent something, write @ and the name in your answer, for example @{first}: that one then "
         "answers next. Only do that when the answer adds something, not to be polite. The others see everything written here{note}. "
         "The room lets through {replies} such repl{ies} in a row, then it waits for {name}.")
REMIND = "(Room rule: another agent ({others}) only answers you if you write @ and the name. Write it when you ask or answer one and want a reply, else leave it out. Shared notes: the room_notes tools.)"
LOOK = 15  # seconds between two looks at which model servers run
IDLE = 1800  # seconds an agent stays running after the last message in its chat
WAITING = 6  # how many may wait like that, in all chats together
BUILT_IN = ("Claude", "Codex", "Gemini")
SIGN_INS = {"Claude": (["claude", "auth", "login"], ["claude", "auth", "status"], ["claude", "auth", "logout"]),
            "Codex": (["codex", "login", "--device-auth"], ["codex", "login", "status"], ["codex", "logout"]),
            "Gemini": (["agy", "login", "--no-browser"], ["agy", "login", "--status"], ["agy", "logout"])}  # how to sign in, how to ask whether you are, how to sign out
signed = {}  # {agent: signed in, as last checked}. One that isn't stays out of the room
up = {}  # {local model: its server answers}. One that doesn't stays out too
lock = threading.RLock()


def agents():
    return [*(a for a in BUILT_IN if signed.get(a) is not False), *dict.fromkeys(m["name"] for m in CONFIG["models"] if up.get(m["name"]))]


def names():
    """Everything that can stand behind an @, as a pattern."""
    return "|".join(["everyone", "both", "gpt", "all", *sorted(map(re.escape, {*BUILT_IN, *agents()}), key=len, reverse=True)])


def others(a):
    return [b for b in agents() if b != a]


class NotSynced(OSError):
    """The new file is in place, but the directory could not be flushed."""


def write(path, data, *, durable=False, **how):
    """Put the new file in place only after flushing its contents."""
    tmp = path.with_suffix(".part")
    tmp.unlink(missing_ok=True)  # one left over could have other rights
    with open(tmp, "w") as f:
        json.dump(data, f, **how)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    if durable:
        try:
            notes.sync_dir(path.parent)
        except OSError as e:
            raise NotSynced(e.errno, e.strerror or str(e)) from e


class Chat:
    """One chat: its messages, the agents' own sessions for it, and what they are doing in it now."""
    def __init__(self, id, room=None):
        self.id = id
        self.room = {"messages": [], "sessions": {}, "seen": {}, "size": {}, "from": {}, "hops": 0, "due": [], "set": {}, **(room or {})}
        self.live = defaultdict(lambda: {"state": "idle", "since": 0, "text": "", "steps": [], "proc": None, "stopped": False, "done": False})
        self.unsaved = False

    def save(self, *, required=False):
        """Background replies go on in memory after a disk error. For a user action, report the error instead."""
        try:
            notes.sync_dir(CHATS.parent)  # the chats and files directories may be new
            write(CHATS / f"{self.id}.json", self.room, durable=True)
            self.unsaved = False
        except OSError as e:
            if required:
                if isinstance(e, NotSynced):
                    self.unsaved = True
                raise
            if not self.unsaved:
                self.unsaved = True
                print(f"Chat {self.id} could not be saved: {e}", flush=True)
                self.room["messages"].append({"who": "Room", "kind": "note", "at": time.time(), "text": f"This chat could not be saved: {e.strerror or e}. "
                                              "Until that is fixed, a restart may lose what is new here. It is tried again with each message."})

    def say(self, who, text, kind="message", *, required=False, **more):
        self.room["messages"].append({"who": who, "text": text, "kind": kind, "at": time.time(), **more})
        try:
            self.save(required=required)
        except NotSynced:
            raise  # the new chat file already refers to this message and its files
        except OSError:
            self.room["messages"].pop()
            raise
        touch(self.id)

    def busy(self):
        return any(l["state"] != "idle" for l in list(self.live.values()))

    def name(self):
        first = next((m["text"] for m in self.room["messages"] if m["who"] == "User" and m["kind"] == "message"), "")
        return self.room.get("name") or " ".join(re.sub(rf"(^|\s)@({names()})\b", " ", first, flags=re.I).split())[:80] or "Chat"


def read_chat(f):
    """The chat in this file. ValueError if it is damaged."""
    room, c = json.loads(f.read_text()), Chat(f.stem)
    if not isinstance(room, dict) or any(k in room and type(room[k]) is not type(v) for k, v in c.room.items()):
        raise ValueError("not a chat")
    if not all(isinstance(m, dict) and isinstance(m.get("text"), str) and isinstance(m.get("at"), (int, float)) and "who" in m and "kind" in m for m in room.get("messages", [])):
        raise ValueError("a message in it is damaged")
    return Chat(f.stem, room)


def read_chats():
    """All of them. A damaged one is put aside under another name, so it neither stops the rest nor gets lost."""
    found = {}
    for f in CHATS.glob("*.json"):
        try:
            found[f.stem] = read_chat(f)
        except (OSError, ValueError) as e:
            print(f"Chat {f.stem} can't be read and is left out: {e}", flush=True)
            if isinstance(e, ValueError):
                with contextlib.suppress(OSError):
                    f.rename(f.with_name(f"{f.name}.damaged-{int(time.time())}"))
    return found


def read_used():
    try:
        d = json.loads(USED.read_text())
        return {a: u for a, u in d.items() if isinstance(u, dict)}
    except (OSError, ValueError, AttributeError):
        return {}  # none yet, or damaged: each agent tells it again with its next answer


for f in (CHATS, NOTES, FILES):
    f.mkdir(exist_ok=True)
    with contextlib.suppress(OSError):  # not every kind of disk knows rights
        f.chmod(0o700)  # once they were open to everyone on the machine
chats, used = read_chats(), read_used()


# What each engine offers, asked from the engine itself, so an update brings its new commands and models along.
# {agent: {"commands": [{name, hint, about, options}], "models": [{id, name, efforts}], "at": time}}
offers, asking, tried, failed = {}, set(), {}, {}


OWN_COMMANDS = [{"name": n, "hint": h, "about": t, "options": []} for n, h, t in (  # for engines that tell no list
    ("model", "<model>", "Change the model for this chat"), ("effort", "<level>", "Change how long it thinks, for this chat"),
    ("compact", "", "Shorten what it re-reads to a summary"), ("clear", "", "Make it forget this chat"))]



def ask_claude():
    p = spawn(["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--strict-mcp-config"])
    timer = threading.Timer(40, end, [p])
    timer.start()
    try:
        p.stdin.write('{"type":"control_request","request_id":"1","request":{"subtype":"initialize"}}\n')
        p.stdin.flush()
        for e in events(p):
            if e["type"] == "control_response":
                r = e["response"]["response"]
                models = [{"id": m["value"], "name": m["displayName"], "real": m.get("resolvedModel", ""), "efforts": m.get("supportedEffortLevels", [])}
                          for m in r["models"]]
                commands = []
                for x in r["commands"]:
                    hint = x.get("argumentHint") or ""
                    choice = re.match(r"^[<\[]([\w-]+(?:\|[\w-]+)+)[>\]]$", hint)
                    if not x["name"].startswith("__"):
                        commands.append({"name": x["name"], "hint": hint, "about": x.get("description") or "", "options": choice[1].split("|") if choice else []})
                return {"commands": commands, "models": models}
    finally:
        timer.cancel()
        with contextlib.suppress(OSError):  # it ended before it read the question
            p.stdin.close()
        end(p)


def codex_ask(method, wait, **params):
    """One question to Codex's app server, which uses no allowance. None if it gives no answer."""
    p = spawn(["codex", "app-server"])
    timer = threading.Timer(wait, end, [p])
    timer.start()
    try:
        p.stdin.write('{"id":1,"method":"initialize","params":{"clientInfo":{"name":"rabble","version":"1"}}}\n')
        p.stdin.flush()
        for e in events(p):
            if e.get("id") == 1:
                p.stdin.write('{"method":"initialized"}\n' + json.dumps({"id": 2, "method": method, "params": params}) + "\n")
                p.stdin.flush()
            elif e.get("id") == 2:
                return e.get("result")
    finally:
        timer.cancel()
        with contextlib.suppress(OSError):  # it ended before it read the question
            p.stdin.close()
        end(p)


def ask_codex():
    """Codex gives its models but no command list: these four are wired up here."""
    r = codex_ask("model/list", 40)
    own_effort = codex_config().get("model_reasoning_effort")
    return r and {"commands": OWN_COMMANDS, "models": [
        {"id": m["id"], "name": m["displayName"], "real": m["id"], "efforts": [x["reasoningEffort"] for x in m["supportedReasoningEfforts"]], "first": m.get("isDefault", False), "usual": own_effort or m.get("defaultReasoningEffort") or ""}
        for m in r["data"] if not m.get("hidden")]}


def ask_gemini():
    """Its models come as one line for each thinking level: gemini-x-high, tab, Gemini X (High). No command list that fits here."""
    text = tool_run(["agy", "models"], 40).stdout
    models = {}
    for id, level, name in re.findall(r"^(\S+)-([a-z]+)\t(.+?) \(\w+\)$", text, re.M):
        m = models.setdefault(id, {"id": id, "name": name.removeprefix("Gemini "), "real": id, "efforts": [], "first": not models, "usual": level})  # the level it uses by itself comes first
        m["efforts"].append(level)
    for m in models.values():
        m["efforts"].sort(key=lambda x: ["low", "medium", "high", "xhigh"].index(x) if x in ("low", "medium", "high", "xhigh") else 9)
    gemini_used()
    return models and {"models": list(models.values()), "commands": OWN_COMMANDS}


def gemini_used():
    """What is left of the weekly allowance. This asks no model, so it costs nothing."""
    try:
        d = json.loads(tool_run(["agy", "usage", "--json"], 40).stdout)
        top = {}
        for b in (b for g in d["command"]["data"]["groups"] for b in g["buckets"]):
            now = [round(100 - 100 * b.get("remaining_fraction", 0)), datetime.fromisoformat(b["reset_time"]).timestamp() if b.get("reset_time") else None]
            top[b.get("window")] = max(top.get(b.get("window"), [0, None]), now, key=lambda x: (x[0], x[1] or 0))
        week = top.pop("weekly", None)
        if week or top:
            allowance("Gemini", next(iter(top.values()), None), week)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass


def find_local(a):
    """The server behind a name and what it offers. Several servers can share a name: the first one that runs counts."""
    found = [m for m in CONFIG["models"] if m["name"] == a]
    if not found:
        raise OSError(f"{a} was removed in Settings.")
    for m in found:
        try:
            serving[a] = m, local.models(m)
            return serving[a]
        except OSError as e:
            error = e
    raise error if len(found) == 1 else OSError(f"None of the {len(found)} model servers behind {a} answers.")


serving = {}  # {name: (server, its models)}


def ask_local(a):
    m, known = find_local(a)
    return {"models": [{"id": x["id"], "name": x["id"], "real": x["id"], "efforts": [], "first": i == 0, "context": x["context"]} for i, x in enumerate(known)],
            "commands": [x for x in OWN_COMMANDS if x["name"] in ("model", "clear")]}


def local_model(a):
    found = [m for m in CONFIG["models"] if m["name"] == a]
    return next((m for m in found if a in serving and m == serving[a][0]), found[0] if found else None)


def look_at(a):
    """Is the server of a local model there, and does it still offer the same? One that is answering in a chat stays."""
    before = serving.get(a)
    try:
        now = find_local(a)
    except TimeoutError:  # connected, only too busy to say more
        return
    except Exception:
        now = None
    with lock:
        if not now and any(c.live[a]["state"] != "idle" for c in chats.values()):
            return
        new, up[a] = now and (not up.get(a) or now != before), bool(now)
        if not new:
            return
        offers.pop(a, None)
        tried.pop(a, None)
    ask_engines()


def look_at_all():
    names = {m["name"] for m in CONFIG["models"]}
    if names:
        with ThreadPoolExecutor() as pool:
            list(pool.map(look_at, names))


def every(seconds, *jobs):
    """Do these again and again. One that goes wrong must not end the others."""
    while True:
        time.sleep(seconds)
        for job in jobs:
            try:
                job()
            except Exception as e:
                print(f"{job.__name__} went wrong: {type(e).__name__}: {e}", flush=True)


def close_idle():
    with lock:
        for k in [k for k, v in kept.items() if time.time() - v["at"] > IDLE]:
            end(kept.pop(k)["p"])


def ask_engines():
    """Fetch the lists again in the background when they are older than ten minutes."""
    def fetch(a):
        try:
            new = ask_claude() if a == "Claude" else ask_codex() if a == "Codex" else ask_gemini() if a == "Gemini" else ask_local(a)
            if new:
                offers[a] = {**new, "at": time.time()}
                failed.pop(a, None)
        except Exception as e:
            why = f"{a}: no command list: {type(e).__name__}: {e}"
            if failed.get(a) != why:  # once, not every ten seconds
                print(why, flush=True)
            failed[a] = why
        finally:
            asking.discard(a)
    with lock:
        for a in agents():
            if a not in asking and time.time() - offers.get(a, {}).get("at", 0) > 600 and time.time() - tried.get(a, 0) > 10:
                asking.add(a)
                tried[a] = time.time()
                threading.Thread(target=fetch, args=(a,), daemon=True).start()


START = {a: {"model": "default", "effort": "", **CONFIG["start"].get(a, {})} for a in BUILT_IN}


def setting(c, a, name):
    m = local_model(a)
    return c.room["set"].get(a, {}).get(name, ({"model": m["model"] or "default", "effort": ""} if m else START[a])[name])


def model_of(c, a):
    want = setting(c, a, "model")
    m = next((m for m in offers.get(a, {}).get("models", []) if m["id"] == want), None)
    if a != "Claude" and want == "default":  # Codex has no entry for it, but marks one
        m = next((m for m in offers.get(a, {}).get("models", []) if m["first"]), None)
    if m and m["id"] == "default":  # say which one that is
        m = {**m, "name": next((x["name"] for x in offers[a]["models"] if x["real"] == m["real"] and x["id"] != "default"), m["name"])}
    return m or {"id": want, "name": want, "efforts": []}


def heavy(c, a):
    """The agent carries much in this chat: over 100k tokens, or most of what a smaller local model can hold."""
    return (c.room["size"].get(a) or 0) >= min(HIGH, (model_of(c, a).get("context") or HIGH * 2) * .7)


def effort_of(c, a):
    """What you set for this chat, else what the engine uses by itself for this model. Empty while that is not known."""
    m = model_of(c, a)
    if setting(c, a, "effort") or not m["efforts"]:
        return setting(c, a, "effort")
    if a == "Claude":
        found, at = usual.get(m["id"], ("", 0))
        if time.time() - at > 3600:
            usual[m["id"]] = found, time.time()
            threading.Thread(target=ask_usual, args=(m["id"],), daemon=True).start()
        return found
    return m.get("usual", "")


usual = {}  # {Claude model: (its own effort level, when asked)}


def ask_usual(model):
    """Claude Code tells it with a command of its own, which uses no allowance."""
    try:
        r = tool_run(["claude", "-p", "--strict-mcp-config", "--no-session-persistence", *(["--model", model] if model != "default" else []), "/effort status"], 30)
        level = re.search(r"currently (\w+)", r.stdout) or re.search(r"[Ee]ffort level: (?!auto)(\w+)", r.stdout)
        if level:
            usual[model] = level[1], time.time()
    except (OSError, subprocess.TimeoutExpired):
        pass


def choose(c, a, name, arg):
    """/model and /effort: kept per chat. A running engine that can't change them is started anew with the next message."""
    now, want = model_of(c, a), arg.lower()
    if name == "model":
        found = [m for m in offers[a]["models"] if want in (m["id"].lower(), m["name"].lower())] or \
                [m for m in offers[a]["models"] if want and (want in m["id"].lower() or want in m["name"].lower())]
        if not found:
            return (f"No model called {arg}. " if arg else f"Model: {now['name']}. ") + "Choices: " + ", ".join(f"`{m['id']}`" for m in offers[a]["models"])
        mine = c.room["set"].setdefault(a, {})
        mine["model"] = found[0]["id"]
        if not mine.get("effort"):
            mine.pop("effort", None)  # the one from the settings may fit again
        new = model_of(c, a)
        if setting(c, a, "effort") not in ("", *new["efforts"]):
            mine["effort"] = ""
        return f"Model for this chat: {new['name']}."
    if want not in now["efforts"]:
        return (f"{now['name']} has no effort level {arg}. " if arg else f"Effort: {effort_of(c, a) or 'as the engine decides'}. ") + "Choices: " + ", ".join(f"`{x}`" for x in now["efforts"])
    c.room["set"].setdefault(a, {})["effort"] = want
    return f"Effort for this chat: {want}."


def command_in(text):
    """'@claude /model sonnet' -> ('model', 'sonnet'). A path such as /home/x is no command."""
    m = re.match(rf"^(?:\s*@(?:{names()})\b)*\s*`?/([a-zA-Z][\w:-]*)(?:\s([^`]*))?`?$", text.strip(), re.I)  # one way to match only: else many spaces take hours
    return (m[1], (m[2] or "").strip()) if m else None


def show(c, a, state, step=None, more=""):
    """What an agent is doing. step: a new line in its work; more: text added to the last line."""
    with lock:
        l = c.live[a]
        l["state"] = state
        if step is not None:
            if l["text"]:  # it wrote something, then went on working
                l["steps"].append(["said", l["text"]])
                l["text"] = ""
            l["steps"].append([step, ""])
        if more and l["steps"]:
            l["steps"][-1][1] += more


def allowance(a, five, week):
    """How much of the 5-hour and weekly allowance is used: [percent, reset time] each, or None."""
    with lock:
        used[a] = {"five": five, "week": week, "at": time.time()}
        keep_used()


def keep_used():
    try:
        write(USED, used)
    except OSError as e:  # not worth an answer: the next one tells it again
        print(f"The allowances could not be saved: {e}", flush=True)


OTHERS = (" You can message {name}'s other Claude chats: ListAgents shows them, SendMessage sends. Do it when {name} asks, then say here in one "
          "line what you sent and to whom. Say it comes from Rabble and keep {name}'s own words apart from what you or Codex suggest. "
          "Their answers can't reach this room, so don't ask them to reply here.")


def brief(me):
    blind = [*(["Codex"] if not codex_reads() else []), *(b for b in agents() if b == "Gemini" or b not in BUILT_IN)]
    unseen = [b for b in blind if b != me and b in agents()]
    return (BRIEF.format(me=me, name=CONFIG["name"], replies=CONFIG["replies"], ies="y" if CONFIG["replies"] == 1 else "ies", others=", ".join(others(me)) or "no other agent yet", first=(others(me) or ["name"])[0], can=", search the web and open the files attached here" if me == "Gemini" else "" if me in blind else f" and read files in {FOLDER}",
                         note=f", but {' and '.join(unseen)} can't open files, so quote what matters" if unseen else "")
            + (OTHERS.format(name=CONFIG["name"]) if me == "Claude" and CONFIG["claude_chats"] else ""))


def notes_tool(c):
    return {"command": sys.executable, "args": [str(HERE / "notes.py"), str(NOTES / c.id)]}


def note_step(c, a, tool, i):
    word = {"write_note": "wrote", "edit_note": "wrote", "read_note": "read"}.get(tool, "searched")
    show(c, a, "writing a note" if word == "wrote" else "reading the notes", word, str(i.get("name") or "the shared notes"))


CODEX_HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def codex_config():
    f = CODEX_HOME / "config.toml"
    return tomllib.loads(f.read_text()) if f.exists() else {}


def codex_servers():
    """The MCP servers Codex would start here: from your own settings and from the folder's, if you trust it. Asked from Codex itself."""
    found = (codex_ask("config/read", 10, cwd=FOLDER) or {}).get("config")
    if found is not None:
        return found.get("mcp_servers") or {}
    if any((d / ".codex/config.toml").is_file() and d / ".codex" != CODEX_HOME for d in (Path(FOLDER), *Path(FOLDER).parents)):
        raise OSError("Codex didn't tell which MCP servers this folder would start, so it wasn't asked. Try again.")
    return codex_config().get("mcp_servers", {})


def picture(data):
    """The type of a picture all engines take, from its first bytes: the name can say anything."""
    return ("image/png" if data.startswith(b"\x89PNG\r\n") else "image/jpeg" if data.startswith(b"\xff\xd8\xff") else
            "image/gif" if data.startswith(b"GIF8") else "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)


def unpack(files):
    """What was attached to a message, as (name, bytes) each."""
    if len(files) > MANY:
        raise ValueError(f"One message takes {MANY} files at most.")
    ready = [(str(f["name"]), base64.b64decode(f["data"], validate=True)) for f in files]
    if sum(len(data) for _, data in ready) > UPLOAD:
        raise ValueError(f"Too big: one message takes {UPLOAD // 1_000_000} MB of files.")
    return ready


def keep(c, ready):
    """Save them in a folder of this chat. The first free name counts, nothing is overwritten."""
    kept, folder = [], FILES / c.id
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for name, data in ready:
            plain = Path(re.sub(r"[^\w .()-]", "_", re.split(r"[/\\]", name)[-1]).strip(" .") or "file")
            stem, end_, n = plain.stem[:80], plain.suffix[:12], 1
            while (folder / (now := f"{stem}{f' {n}' if n > 1 else ''}{end_}")).exists():
                n += 1
            kept.append({"name": now, "size": len(data), "type": picture(data)})
            with (folder / now).open("wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
        notes.sync_dir(folder)
        notes.sync_dir(FILES)  # this chat's folder may be new
    except OSError:
        discard_files(c, kept)
        raise
    return kept


def discard_files(c, kept):
    for f in kept:
        with contextlib.suppress(OSError):
            (FILES / c.id / f["name"]).unlink(missing_ok=True)


def told(c, a, m, limit=INLINE):
    """A message as this agent gets it. Whoever can open files gets the path of an attached one, the others its text."""
    parts = [m["text"]]
    for f in m.get("files", []):
        path = FILES / c.id / f["name"]
        if a == "Claude" or not f["type"] and (a == "Gemini" or a == "Codex" and codex_reads()):
            parts.append(f"[Attached file, open it to see it: {path}]")
        elif f["type"]:
            parts.append(f"[Attached picture: {f['name']}]")
        else:
            try:
                text = path.read_text()
                if "\0" in text:
                    raise ValueError
                cut = f", only the first {limit} of {len(text)} characters" if len(text) > limit else ""
                parts.append(f"[Attached file {f['name']}{cut}:]\n{text[:limit]}\n[End of {f['name']}]")
            except (ValueError, OSError):
                parts.append(f"[Attached file {f['name']}: neither a picture nor plain text, so you can't open it. Say so.]")
    return "\n".join(parts)


def pictures(c, m):
    return [(FILES / c.id / f["name"], f["type"]) for f in m.get("files", []) if f["type"]]


def claude(c, prompt, session, out):
    cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages", "--verbose", "--strict-mcp-config",
           "--tools", "Read,Grep,Glob,WebSearch" + (",ListAgents,SendMessage" if CONFIG["claude_chats"] else ""), "--settings", '{"showThinkingSummaries":true,"crossSessionInbound":"refuse"}', "--allowedTools", "mcp__room_notes,WebSearch",
           "--mcp-config", json.dumps({"mcpServers": {"room_notes": notes_tool(c)}}),
           *(["--add-dir", str(FILES / c.id)] if (FILES / c.id).is_dir() else []), "--append-system-prompt", brief("Claude")]
    model, effort = (setting(c, "Claude", x) for x in ("model", "effort"))
    cmd += (["--model", model] if model != "default" else []) + (["--effort", effort] if effort else [])
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    key = [cmd, changed(home / "settings.json", home / ".credentials.json")]
    had = take(c, "Claude", key, session)
    err = had["err"] if had else tempfile.TemporaryFile("w+")
    p = start(c, "Claude", cmd + (["--resume", session] if session else []), had=had and had["p"], err=err)
    # other chats' messages are refused (crossSessionInbound): one would start an answer nobody reads
    put(p, json.dumps({"type": "user", "message": {"role": "user", "content": prompt}}))
    heard = False
    for e in events(p):
        heard = True
        out["session"] = e.get("session_id") or out.get("session")
        if e["type"] == "stream_event":
            ev = e["event"]
            b, d = ev.get("content_block") or {}, ev.get("delta") or {}
            if b.get("type") == "thinking":
                show(c, "Claude", "thinking", "thought")
            elif b.get("type") == "text":
                show(c, "Claude", "writing", "" if c.live["Claude"]["text"] else None)
            elif d.get("type") == "thinking_delta":
                show(c, "Claude", "thinking", more=d["thinking"])
            elif d.get("type") == "text_delta":
                c.live["Claude"]["text"] += d["text"]
        elif e["type"] == "assistant":
            u = e["message"].get("usage") or {}
            out["size"] = sum(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
            for b in e["message"]["content"]:
                if b["type"] == "tool_use":
                    i = b["input"]
                    if b["name"].startswith("mcp__room_notes__"):
                        note_step(c, "Claude", b["name"].split("__")[-1], i)
                    elif b["name"] == "SendMessage":
                        show(c, "Claude", "messaging another chat", "sending", str(i.get("to")))
                    elif b["name"] == "ListAgents":
                        show(c, "Claude", "looking up your chats", "searched", "your other chats")
                    elif b["name"] == "WebSearch":
                        show(c, "Claude", "searching the web", "searched", str(i.get("query")))
                    else:
                        show(c, "Claude", "reading", "read", str(i.get("file_path") or i.get("pattern") or b["name"]))
        elif e["type"] == "rate_limit_event":
            w = (e.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            five, week = ([round(x["utilization"] * 100), x.get("resetsAt")] if x and x.get("utilization") is not None else None
                          for x in (w.get("five_hour"), w.get("seven_day")))
            if five or week:
                allowance("Claude", five, week)
        elif e["type"] == "result":
            out["error" if e.get("is_error") else "answer"] = e.get("result") or (" ".join(e.get("errors") or ["No answer came back."]) if e.get("is_error") else "")
            break
    else:
        if had and not heard and not c.live["Claude"]["stopped"]:  # the waiting one was gone and never got the message
            end(p)
            return claude(c, prompt, session, out)
        if p.wait() and "error" not in out:
            err.seek(0)
            out["error"] = (err.read().strip().splitlines() or ["Cause unknown."])[-1][:300]
    if prompt.startswith("/clear"):
        end(p)
    else:
        keep_on(c, "Claude", p, key, out, err=err)


# An agent's CLI takes seconds to start, so it stays running after an answer: one for each chat and agent.
kept = {}  # {(chat id, agent): {"p": process, "key": what it was started with, "session": its session, "at": the chat's last message, and what else its agent needs}}


def let_go(agent=None, chat=None):
    """Close waiting processes: of one agent, of one chat, both or all. The sessions are saved, the next message goes on in them."""
    with lock:
        for k in [k for k in kept if chat in (None, k[0]) and agent in (None, k[1])]:
            end(kept.pop(k)["p"])


def touch(chat):
    """Something was written in this chat: whatever waits for it gets its full time again."""
    with lock:
        for k, v in kept.items():
            if k[0] == chat:
                v["at"] = time.time()


def take(c, a, key, session):
    """The process waiting here, if it can go on. None: a new one is needed."""
    with lock:
        had = kept.get((c.id, a))
        if had and had["key"] == key and had["session"] == session and had["p"].poll() is None:
            return kept.pop((c.id, a))  # in use
        let_go(a, c.id)


def keep_on(c, a, p, key, out, **more):
    """After an answer: the process waits for the next one, unless something went wrong."""
    with lock:
        l = c.live[a]
        if "error" in out or l["stopped"]:
            end(p)
        else:
            kept[c.id, a] = {"p": p, "key": key, "session": out.get("session"), "at": time.time(), **more}
            l["proc"], l["done"] = None, True  # Stop has nothing to cut off any more
            while len(kept) > WAITING:  # only waiting ones are in here, never one that is answering
                end(kept.pop(min(kept, key=lambda k: kept[k]["at"]))["p"])


def put(p, line):
    """One line to an agent's process. One that is gone shows as the end of what it says, so no error here."""
    try:
        p.stdin.write(line + "\n")
        p.stdin.flush()
    except OSError:
        pass


def changed(*files):
    """When these last changed: a running process wouldn't notice."""
    return [f.stat().st_mtime if f.exists() else 0 for f in files]


def codex_reads():
    if CONFIG["codex_reads"] is None:
        if time.time() - tried.get("sandbox", 0) < 60:
            return False
        try:
            CONFIG["codex_reads"] = tool_run(["codex", "sandbox", "--", "true"], 10).returncode == 0
        except OSError:
            return False  # not installed yet: ask again next time
        except subprocess.TimeoutExpired:
            tried["sandbox"] = time.time()  # stuck, and everyone waits for this: ask again in a minute
            return False
    return CONFIG["codex_reads"]


def gpt(c, prompt, session, out, seen=()):
    """Codex's app server: unlike `codex exec` it sends the answer word by word."""
    cmd = ["codex", "app-server", "-c", 'project_doc_fallback_filenames=["CLAUDE.md"]']
    off = ", ".join(f"{json.dumps(x, ensure_ascii=False)} = {{enabled = false}}" for x in sorted(codex_servers()))
    cmd += ["-c", f"mcp_servers={{{off}}}"]  # your own ones stay off: this room only talks and reads
    for k, v in {**notes_tool(c), "enabled": True}.items():
        cmd += ["-c", f"mcp_servers.room_notes.{k}={json.dumps(v)}"]
    model, effort = (setting(c, "Codex", x) for x in ("model", "effort"))
    key = [cmd, brief("Codex"), model, effort, changed(CODEX_HOME / "config.toml", CODEX_HOME / "auth.json")]
    had = take(c, "Codex", key, session)
    p = start(c, "Codex", cmd, had=had and had["p"])

    def ask(n, method, **params):
        put(p, json.dumps({"id": n, "method": method, "params": params}))

    def open_thread():
        ask(2, "thread/resume", threadId=session, excludeTurns=True, **how) if session else ask(2, "thread/start", **how)

    def go(thread):
        out["session"] = thread
        if prompt.split()[0] == "/compact":
            out["answer"] = "Done."
            return ask(3, "thread/compact/start", threadId=thread)
        ask(3, "turn/start", threadId=thread, input=[{"type": "text", "text": prompt}, *({"type": "localImage", "path": str(f)} for f, _ in seen if f.is_file())], summary="auto", **pick, **({"effort": effort} if effort else {}))
    pick = {"model": model} if model != "default" else {}
    how = dict(cwd=FOLDER, sandbox="read-only", approvalPolicy="never", developerInstructions=key[1], **pick)
    if not had:
        ask(1, "initialize", clientInfo={"name": "rabble", "version": "1"})
    else:
        go(session)
    heard = False
    for e in events(p):
        heard = True
        m, d = e.get("method"), e.get("params") or {}
        if "error" in e:
            out["error"] = e["error"].get("message", "Cause unknown.")
            break
        if m and "id" in e:  # it asks for something: this room allows nothing
            p.stdin.write(json.dumps({"id": e["id"], "error": {"code": -32601, "message": "not available here"}}) + "\n")
            p.stdin.flush()
        elif e.get("id") == 1:
            p.stdin.write('{"method":"initialized"}\n')
            open_thread()
        elif e.get("id") == 2:
            go(e["result"]["thread"]["id"])
        elif m == "item/started":
            i = d["item"]
            if i["type"] == "reasoning":
                show(c, "Codex", "thinking", "thought")
            elif i["type"] == "commandExecution":
                show(c, "Codex", "working", "tried", i.get("command", ""))
            elif i["type"] == "mcpToolCall" and i.get("server") == "room_notes":
                note_step(c, "Codex", i.get("tool"), i.get("arguments") or {})
            elif i["type"] == "webSearch":
                show(c, "Codex", "searching the web", "searched", i.get("query", ""))
            elif i["type"] == "agentMessage":
                show(c, "Codex", "writing", "" if c.live["Codex"]["text"] else None)
        elif m == "item/reasoning/summaryTextDelta":
            show(c, "Codex", "thinking", more=d["delta"])
        elif m == "item/reasoning/summaryPartAdded":
            show(c, "Codex", "thinking", more="\n")
        elif m == "item/agentMessage/delta":
            c.live["Codex"]["text"] += d["delta"]
        elif m == "item/completed" and d["item"]["type"] == "agentMessage":
            out["answer"] = c.live["Codex"]["text"] = d["item"]["text"]
        elif m == "thread/tokenUsage/updated":
            out["size"] = d["tokenUsage"]["last"]["inputTokens"]
        elif m == "account/rateLimits/updated" and d["rateLimits"].get("limitId") in (None, "codex"):
            w = {x["windowDurationMins"]: [round(x["usedPercent"]), x.get("resetsAt")]
                 for x in (d["rateLimits"].get("primary"), d["rateLimits"].get("secondary")) if x}
            if w:
                allowance("Codex", w.get(300), w.get(10080))
        elif m == "turn/completed":
            if d["turn"].get("error"):
                out["error"] = d["turn"]["error"].get("message", "Cause unknown.")
            break
    else:
        if had and not heard and not c.live["Codex"]["stopped"]:
            end(p)
            return gpt(c, prompt, session, out, seen)
        out.setdefault("error", "Codex ended early.")
    keep_on(c, "Codex", p, key, out)


def gemini(c, prompt, session, out, seen=()):
    """Gemini through its Agent Client Protocol. It works in the folder GEMINI, where a hook asks guard.py before each tool call."""
    tool, own_files, known = notes_tool(c), FILES / c.id, set()
    key = [tool, brief("Gemini"), own_files.is_dir(), changed(Path.home() / ".gemini/antigravity-cli/antigravity-oauth-token-unified")]
    had = take(c, "Gemini", key, session)
    p = start(c, "Gemini", ["agy", "acp", "--disable-telemetry"], GEMINI, had and had["p"])

    def tell(**what):
        put(p, json.dumps({"jsonrpc": "2.0", **what}))

    def ask(n, method, **params):
        tell(id=n, method=method, params=params)
    model, effort = (setting(c, "Gemini", x) for x in ("model", "effort"))
    want = {"model": model if model != "default" else model_of(c, "Gemini")["id"], "thought_level": effort or effort_of(c, "Gemini")}
    chosen = {"model": model != "default", "thought_level": bool(effort)}
    # running: only what changed. Resumed: all of it. New: only what you chose.
    todo = [(k, v) for k, v in want.items() if v not in ("", "default") and (had["conf"].get(k) != v if had else session or chosen[k])]

    def go():
        if todo:
            name, value = todo.pop(0)
            ask(3, "session/set_config_option", sessionId=out["session"], configId=name, value=value)
        else:
            ask(4, "session/prompt", sessionId=out["session"], prompt=[{"type": "text", "text": prompt}, *(
                {"type": "image", "mimeType": kind, "data": base64.b64encode(f.read_bytes()).decode()} for f, kind in seen if f.is_file())])
    if had:
        out["session"] = session
        go()
    else:
        ask(1, "initialize", protocolVersion=1, clientCapabilities={}, clientInfo={"name": "rabble", "version": "1"})
        ask(2, "session/resume" if session else "session/new", cwd=str(GEMINI), mcpServers=[{"name": "room_notes", **tool, "env": []}],
            additionalDirectories=[str(own_files)] if own_files.is_dir() else [], **({"sessionId": session} if session else {}),
            _meta={"antigravity": {"systemPrompt": {"append": brief("Gemini")}, "eagerMcpServers": ["room_notes"]}})
    heard = False
    for e in events(p):
        heard = True
        m, d = e.get("method"), e.get("params") or {}
        if m == "session/request_permission":
            fine = str(d["toolCall"].get("name", "")).startswith("mcp_room_notes_")
            pick = next((x["optionId"] for x in d["options"] if x["kind"] == ("allow_once" if fine else "reject_once")), None)
            tell(id=e["id"], result={"outcome": {"outcome": "selected", "optionId": pick} if pick else {"outcome": "cancelled"}})
        elif m and "id" in e:
            tell(id=e["id"], error={"code": -32601, "message": "not available here"})
        elif "error" in e:
            text = e["error"].get("message", "Cause unknown.")
            out["error"] = "not signed in. Open Settings and sign in to Gemini." if e["error"].get("code") == -32000 else text
            break
        elif e.get("id") == 4:
            why = e["result"].get("stopReason")
            out["answer"] = re.sub(r"\[([^\]\n]+)\]\(file://[^)\n]*\)", r"\1", c.live["Gemini"]["text"]).strip()  # its links to files open nowhere
            if not out["answer"] and why != "end_turn":
                out["error"] = f"it stopped early ({str(why).replace('_', ' ')})."
            break
        elif e.get("id") in (2, 3):
            if e["id"] == 2:
                out["session"] = session or e["result"]["sessionId"]
            go()
        elif m == "session/update":
            u = d["update"]
            what, text = u["sessionUpdate"], (u.get("content") or {}).get("text", "") if isinstance(u.get("content"), dict) else ""
            if what == "agent_thought_chunk":
                l = c.live["Gemini"]
                show(c, "Gemini", "thinking", None if l["steps"] and l["steps"][-1][0] == "thought" and not l["text"] else "thought", text)
            elif what == "agent_message_chunk":
                if c.live["Gemini"]["state"] != "writing":
                    show(c, "Gemini", "writing", "" if c.live["Gemini"]["text"] else None)
                c.live["Gemini"]["text"] += text
            elif what == "tool_call" and u.get("toolCallId") not in known:
                known.add(u.get("toolCallId"))
                name, i = str(u.get("name") or ""), u.get("args") or u.get("rawInput") or {}
                if name.startswith("mcp_room_notes_"):
                    note_step(c, "Gemini", name.removeprefix("mcp_room_notes_"), i)
                elif name == "search_web":
                    show(c, "Gemini", "searching the web", "searched", str(i.get("query") or ""))
                elif name == "read_file":
                    file = str(i.get("Path") or "")  # guard.py refuses everything outside this chat's files
                    show(c, "Gemini", "reading", "read" if own_files.resolve() in Path(file).resolve().parents else "refused", file)
                else:
                    show(c, "Gemini", "working", "tried", str(u.get("title") or name))
            elif what == "usage_update" and u.get("used"):
                out["size"] = u["used"]
    else:
        if had and not heard and not c.live["Gemini"]["stopped"]:
            end(p)
            return gemini(c, prompt, session, out, seen)
        out.setdefault("error", "Gemini ended early.")
    keep_on(c, "Gemini", p, key, out, conf=want)
    threading.Thread(target=gemini_used, daemon=True).start()


def own(c, a, prompt, upto, out):
    """An answer from a local model. It has no memory of its own: each time it gets the chat so far, and the notes as tools."""
    before = serving.get(a, ({},))[0]
    m, known = find_local(a)
    if m != before:  # another server than last time: its model shows next to the name
        offers.pop(a, None)
        tried.pop(a, None)
        ask_engines()
    want = setting(c, a, "model")
    if want not in [x["id"] for x in known] and sum(x["name"] == a for x in CONFIG["models"]) > 1:
        want = "default"  # chosen while the other server ran
    pick = next((x for x in known if x["id"] == want), None) if want != "default" else next(iter(known), None)
    if not pick:
        raise OSError(f"The model server has no model called {want}." if want != "default" else "The model server offers no model.")
    talk, room = [], 2 * (pick["context"] or 16000)  # characters that surely fit, with space left for the answer
    for x in reversed(c.room["messages"][c.room["from"].get(a, 0):upto]):
        if x["kind"] != "message" or x["who"] == "Room":
            continue
        text, seen = told(c, a, x, min(INLINE, max(room // 2, 1000))), pictures(c, x)
        room -= len(text) + 4000 * len(seen)
        if room < 0 and talk:
            break
        talk.insert(0, {"role": "assistant", "content": x["text"]} if x["who"] == a else
                    {"role": "user", "content": f"{CONFIG['name'] if x['who'] == 'User' else x['who']}: {text}", "seen": seen})
    joined = [{"role": "system", "content": brief(a)}]
    for x in talk + [{"role": "user", "content": remind(a)}]:  # some models insist on turns
        if joined[-1]["role"] == x["role"]:
            joined[-1]["content"] += "\n\n" + x["content"]
            joined[-1]["seen"] = joined[-1].get("seen", []) + x.get("seen", [])
        else:
            joined.append(x)
    blind = []
    for x in joined:  # the same talk twice: with the pictures, and for a model that takes none
        seen = [(f, kind) for f, kind in x.pop("seen", []) if f.is_file()]
        blind.append(dict(x))
        if seen:
            blind[-1]["content"] += "\n\n(You can't see the attached pictures: this model only reads text. Say so if it matters.)"
            x["content"] = [{"type": "text", "text": x["content"]}, *({"type": "image_url", "image_url": {
                "url": f"data:{kind};base64,{base64.b64encode(f.read_bytes()).decode()}"}} for f, kind in seen)]
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]}} for t in notes.TOOLS]
    for _ in range(12):
        call = local.Call(m, {"model": pick["id"], "messages": joined, **({"tools": tools} if tools else {})})
        with lock:
            c.live[a]["proc"] = call
            if c.live[a]["stopped"]:
                return end(call)
        text, thought, uses, raw, base = "", "", {}, "", ""
        try:
            got = call.events()
            first = next(got, {})
        except OSError as e:
            if c.live[a]["stopped"]:
                raise
            if tools and "tool" in str(e).lower() and not any(x["role"] == "tool" for x in joined):  # it takes no tools: once more, without them
                tools = []
                joined[0]["content"] += " You have no tools here, so you can't read or write the notes: say so if it matters."
                blind[0] = joined[0]
            elif any(isinstance(x["content"], list) for x in joined):  # nor pictures
                joined[:len(blind)] = blind
            else:
                raise
            continue
        for e in itertools.chain([first], got):
            if "error" in e:
                raise OSError(str(e["error"])[:300])
            out["size"] = (e.get("usage") or {}).get("prompt_tokens") or out.get("size")
            d = (e.get("choices") or [{}])[0].get("delta") or {}
            more, now = d.get("reasoning_content") or d.get("reasoning") or "", text
            if d.get("content"):
                raw += d["content"]
                inside, now = local.split(raw)
                more += inside[len(thought):] if inside else ""
            if more:
                show(c, a, "thinking", None if thought else "thought", more)
                thought += more
            if now != text:
                if now and not text:
                    show(c, a, "writing", "" if c.live[a]["text"] else None)
                    base = c.live[a]["text"]
                text = now
                c.live[a]["text"] = base + text
            for u in d.get("tool_calls") or []:
                t = uses.setdefault(u.get("index", 0), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                t["id"] = u.get("id") or t["id"]
                for k in ("name", "arguments"):
                    t["function"][k] += (u.get("function") or {}).get(k) or ""
        if not uses:
            out["answer"] = text.strip() or ("" if thought else raw.strip())
            return
        joined.append({"role": "assistant", "content": text, "tool_calls": list(uses.values())})
        for n, t in uses.items():
            t["id"] = t["id"] or f"call_{n}"
            try:
                args = json.loads(t["function"]["arguments"] or "{}")
                note_step(c, a, t["function"]["name"], args)
                answer = notes.call(NOTES / c.id, t["function"]["name"], args)[0]
            except (ValueError, AttributeError):
                answer = "The arguments were not valid JSON."
            joined.append({"role": "tool", "tool_call_id": t["id"], "content": answer})
    raise OSError("It kept using the notes without answering.")


def environment():
    """Without what a Claude Code that started this room sets for itself, but with what you may have set for yours."""
    mine = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_", "CLAUDE_CODE_SKIP_")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") or k.startswith(mine)}
    env["PATH"] = f"{Path.home()}/.local/bin:{env.get('PATH', os.defpath)}"
    return env


running = weakref.WeakSet()  # every process started here, for the end
closing = False


def spawn(cmd, err=subprocess.DEVNULL, folder=None, **more):
    if closing:
        raise OSError("Rabble is closing.")
    p = subprocess.Popen(cmd, cwd=folder or FOLDER, env={**environment(), **more}, text=True, start_new_session=True, umask=OPEN,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
    running.add(p)
    return p


def tool_run(cmd, wait):
    """A short command of one of the tools, to its end."""
    p = spawn(cmd, subprocess.PIPE)
    try:
        out, err = p.communicate(timeout=wait)
    except subprocess.TimeoutExpired:
        end(p)
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def start(c, a, cmd, folder=None, had=None, err=subprocess.DEVNULL):
    """had: a process that is still running from the last answer."""
    p = had or spawn(cmd, err, folder)
    with lock:
        c.live[a]["proc"] = p
        if c.live[a]["stopped"]:
            end(p)
    return p


def end(p):
    if isinstance(p, local.Call):
        return p.stop()
    if p.poll() is None:
        signal_to(p, signal.SIGTERM)
        threading.Thread(target=see_off, args=(p,), daemon=True).start()


def signal_to(p, what):
    with contextlib.suppress(OSError):  # it ended by itself just now
        os.killpg(p.pid, what)


def see_off(p):
    """Wait for its end, so it leaves nothing behind. One that takes no notice for five seconds is killed."""
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        signal_to(p, signal.SIGKILL)
        p.wait()


def close_all():
    """The end of Rabble: nothing it started stays. Docker gives it ten seconds."""
    global closing
    closing = True
    for c in list(chats.values()):
        stop(c, *list(c.live))
    for what in (signal.SIGTERM, signal.SIGKILL):
        until = time.monotonic() + 4
        for p in (left := [p for p in list(running) if p.poll() is None]):
            signal_to(p, what)
        while left and time.monotonic() < until:
            time.sleep(.05)
            left = [p for p in left if p.poll() is None]


def events(p):
    for line in p.stdout:
        if line.startswith("{"):
            try:
                e = json.loads(line)
            except ValueError:
                continue  # something else that a tool had to say
            yield e


LOST = re.compile("no conversation found|no rollout found|failed to read session", re.I)  # what Claude, Codex and Gemini say when a session is gone


def answer(c, a, prompt, upto, session, seen):
    out = {}
    try:
        if a not in BUILT_IN:
            own(c, a, prompt, upto, out)
        elif a == "Claude":
            claude(c, prompt, session, out)
        else:
            (gemini if a == "Gemini" else gpt)(c, prompt, session, out, seen)
    except FileNotFoundError:
        out["error"] = f"{'agy' if a == 'Gemini' else a.lower()} was not found. Install it and sign in first."
    except Exception as e:
        out["error"] = str(e) if type(e) is OSError else f"{type(e).__name__}: {e}"
        if c.live[a]["proc"]:
            end(c.live[a]["proc"])
    return out


def run(c, a, prompt, upto, command=False, seen=()):
    """One answer from one agent. Started by a message to it, from you or from the other agent."""
    began, session = time.time(), c.room["sessions"].get(a)
    out = answer(c, a, prompt, upto, session, seen)
    if session and LOST.search(out.get("error", "")) and not c.live[a]["stopped"]:  # start anew, with the chat so far
        with lock:
            c.room["sessions"].pop(a, None)
            c.room["seen"][a] = c.room["from"].get(a, 0)
            prompt, seen = (prompt, []) if command else asked(c, a, upto, True)
        if not command:
            out = answer(c, a, prompt, upto, None, seen)
        else:
            out = {"answer": "Done. I start fresh with your next message." if prompt.startswith("/clear") else
                   "My session for this chat was gone. With your next message I start a new one and read the chat again."}
    with lock:
        try:
            record(c, a, prompt, upto, command, out, began)
        finally:  # whatever happened: it must not stay busy for good
            c.live[a].update(state="idle", text="", steps=[], proc=None, stopped=False, done=False)
        pass_on(c)
        c.save()


def record(c, a, prompt, upto, command, out, began):
    """Put an answer in the chat."""
    l = c.live[a]
    cut = l["stopped"] and not l["done"]  # Stop can come just after the last word: then the answer is whole
    more = {"took": time.time() - began, "steps": [x for x in l["steps"] if x[0]]}
    if out.get("session"):
        c.room["sessions"][a] = out["session"]
    if command and re.match(r"/(clear|compact)\b", prompt) and "error" not in out and not cut:
        c.room["size"].pop(a, None)  # the next answer tells the new size
        if prompt.startswith("/clear"):
            c.room["seen"][a] = c.room["from"][a] = upto
    elif out.get("size"):
        c.room["size"][a] = out["size"]
    if cut:
        c.say(a, l["text"], "stopped", **more)
    elif "error" in out:
        c.say(a, "No answer: " + out["error"], "error", **more)
    elif command:
        c.say(a, out.get("answer") or "Done.", "command", **more)
    else:
        c.room["seen"][a] = upto
        out["answer"] = tag(a, out.get("answer") or "No answer came back.")
        c.say(a, out["answer"], **more)
        text = re.sub(r"(`{3,}).*?(?:\1|\Z)|(`+)[^\n]*?\2|^>[^\n]*", " ", out["answer"], flags=re.S | re.M)  # a name in code or in a quote calls nobody
        for b in others(a) if not l["stopped"] else ():
            if re.search(rf"(?<![\w.])@({re.escape(b)}|all|everyone|both{'|gpt' if b == 'Codex' else ''})\b", text, re.I) and b not in c.room["due"]:
                c.room["due"].append(b)


def send(c, text, to, files=(), *, existing=False):
    try:
        files = unpack(files)  # before the lock: this takes a while
    except (KeyError, TypeError, AttributeError, binascii.Error):
        return "The files did not arrive whole. Send them again."
    except ValueError as e:
        return f"The files were not saved. {e}"
    with lock:
        if existing and chats.get(c.id) is not c:
            return "This chat is gone. Your message was not sent."
        busy = [a for a in to if c.live[a]["state"] != "idle"]
        if busy:
            return f"{' and '.join(busy)} {'is' if len(busy) == 1 else 'are'} still answering. Wait or press Stop."
        command = command_in(text)
        if command:
            name, arg = command
            if len(to) > 1:
                return "A command goes to one agent at a time. Tag just one."
            for a in to:
                if a not in offers:
                    ask_engines()
                    return f"The commands of {a} aren't loaded yet. Try again in a few seconds."
                if name not in [x["name"] for x in offers[a]["commands"]]:
                    return f"{a} has no command /{name}. Type / to see the list."
            if files:
                return "A command takes no files. Send them with a message."
        try:
            kept = {"files": keep(c, files)} if files else {}
        except OSError as e:
            return f"The files were not saved. {e}"
        try:
            c.say("User", text, "command" if command else "message", required=True, to=to, **kept)
        except NotSynced as e:
            chats[c.id] = c
            return f"The message is in the chat, but could not be flushed to disk ({e.strerror}). No agent was started. Check the chat before retrying."
        except OSError as e:
            discard_files(c, kept.get("files", ()))
            return f"Not sent: the chat could not be saved ({e.strerror or e})."
        chats[c.id] = c  # a new chat is kept from its first message on
        c.room["hops"], c.room["due"] = 0, []
        for a in to:
            if not command:
                launch(c, a)
            elif name in ("model", "effort"):
                c.say(a, choose(c, a, name, arg), "command")
            elif a != "Claude" and (name == "clear" or a not in c.room["sessions"]):
                let_go(a, c.id)
                c.room["sessions"].pop(a, None)
                c.room["size"].pop(a, None)
                c.room["seen"][a] = c.room["from"][a] = len(c.room["messages"])
                c.say(a, "Done. I start fresh with your next message.", "command")
            else:
                launch(c, a, f"/{name} {arg}".strip())


def drop(c):
    """Take a chat out of the list. Its file moves aside for a while, so undo can bring it back. Its notes and files stay where they are till then."""
    with lock:
        id = c.id
        if chats.get(id) is not c:
            return "This chat is gone."
        if c.busy():
            return "Someone is still answering in this chat. Wait or press Stop first."
        try:
            GONE.mkdir(exist_ok=True)
            if chats[id].unsaved or not (CHATS / f"{id}.json").exists():  # the file is older than the chat
                write(CHATS / f"{id}.json", chats[id].room)
            (CHATS / f"{id}.json").rename(GONE / f"{id}.json")
            os.utime(GONE / f"{id}.json")
        except OSError as e:
            return f"The chat was not deleted: {e.strerror or e}."
        del chats[id]
        let_go(chat=id)
    sweep()


def rename_chat(c, name):
    with lock:
        if chats.get(c.id) is not c:
            return "This chat is gone."
        old = c.room.get("name")
        c.room["name"] = " ".join(str(name or "").split())[:80]  # empty: its first words again
        try:
            c.save(required=True)
        except NotSynced as e:
            return f"The new name is in use, but could not be flushed to disk ({e.strerror})."
        except OSError as e:
            if old is None:
                c.room.pop("name")
            else:
                c.room["name"] = old
            return f"Not renamed: the chat could not be saved ({e.strerror or e})."


def undrop(id):
    with lock:
        f = GONE / f"{id}.json"
        if not re.fullmatch(r"[\w-]+", str(id)) or not f.is_file() or id in chats:
            return "This chat can't be brought back."
        try:
            c = read_chat(f)
        except ValueError:
            return "This chat can't be brought back: its file is damaged."
        f.rename(CHATS / f"{id}.json")
        chats[id] = c


def sweep():
    """Remove for good what was deleted more than 30 days ago."""
    with lock:
        old = time.time() - DAYS * 86400
        for f in GONE.glob("*.json"):
            if f.stat().st_mtime < old and f.stem not in chats:
                shutil.rmtree(NOTES / f.stem, ignore_errors=True)
                shutil.rmtree(FILES / f.stem, ignore_errors=True)
                f.unlink()
        for f in [*NOTES.glob("*/.deleted/*.md"), *NOTES.glob("*/.replaced/*.md")]:
            stamp = f.name.partition(" ")[0]
            if stamp.isdigit() and int(stamp) / 1e9 < old:
                f.unlink()


def tag(a, text):
    """An agent that starts a line with the other one's name ("Claude, ...") means that one: make it a real tag."""
    who = others(a) + ["GPT"] * ("Codex" in others(a))
    return re.sub(rf"^({'|'.join(map(re.escape, who))}),", r"@\1,", text, flags=re.M) if who else text


def remind(a):
    return REMIND.format(others=", ".join(others(a)) or "none here yet")


def asked(c, a, upto, own=False):
    """What is new for this agent, as one text, and the pictures in it. own: with its own answers, when it has lost them. Then only the newest that fit."""
    new = [m for m in c.room["messages"][c.room["seen"].get(a, 0):upto] if m["who"] not in ("Room", None if own else a) and m["kind"] == "message"]
    lines = [f"{CONFIG['name'] if m['who'] == 'User' else m['who']}: {told(c, a, m)}" for m in new]
    while own and len(lines) > 1 and sum(map(len, lines)) + 4000 * sum(len(pictures(c, m)) for m in new) > AGAIN:
        del lines[0], new[0]
    return "\n\n".join([*lines, remind(a)]), [f for m in new for f in pictures(c, m)]


def launch(c, a, command=None):
    n = len(c.room["messages"])
    prompt, seen = (command, []) if command else asked(c, a, n, c.room["seen"].get(a, 0) <= c.room["from"].get(a, 0))  # the whole chat: it is new here, or its session was gone
    c.live[a].update(state="starting", since=time.time(), text="", steps=[], stopped=False, done=False)
    threading.Thread(target=run, args=(c, a, prompt, n, bool(command), seen), daemon=True).start()


def pass_on(c):
    """Start the agents that another agent asked something, as soon as they are free."""
    for a in list(c.room["due"]):
        if c.live[a]["state"] != "idle":
            continue
        c.room["due"].remove(a)
        if a not in agents():
            continue
        if c.room["hops"] >= CONFIG["replies"]:
            c.room["due"] = []
            c.say("Room", f"Paused after {CONFIG['replies']} repl{'y' if CONFIG['replies'] == 1 else 'ies'} to each other. Send a message to go on.", "note")
            return
        c.room["hops"] += 1
        launch(c, a)


def stop(c, *who):
    """Cut off these agents, and the replies they were about to set off."""
    with lock:
        working = [c.live[a] for a in who if c.live[a]["state"] != "idle"]
        if working:
            c.room["due"] = []
        for l in working:  # mark all before the first one ends
            l["stopped"] = True
        for l in working:
            if l["proc"]:
                end(l["proc"])


def address(url):
    """The address of a model server in full, or None if it is none."""
    url = str(url).strip().rstrip("/")
    try:
        u = urlparse(url if "://" in url else "http://" + url)
        if u.scheme in ("http", "https") and u.hostname and u.port != 0:
            return u._replace(netloc=u.netloc.rpartition("@")[2], path=u.path or "/v1", query="", fragment="").geturl()
    except ValueError:
        pass


model_revision = secrets.token_hex(16)  # a settings page can refer to a row only in the list it loaded


class BadModel(ValueError):
    """A settings error of our own, safe to show on the page."""


def clean(d):
    """A local model as the settings page sends it, checked. A key that was not typed again stays, for the same address only.
    A key can also be the path of a file, but only when written in config.json: else whoever opens the page could have any file here sent anywhere."""
    url = address(d.get("url", ""))
    if not url:
        raise BadModel("Give the address of the model server, such as http://localhost:8080/v1.")
    key = d.get("key")
    if not isinstance(key, str):
        models, saved = CONFIG["models"], d.get("saved")
        if saved is not None:
            if (not isinstance(saved, list) or len(saved) != 2 or saved[0] != model_revision or type(saved[1]) is not int
                    or not 0 <= saved[1] < len(models) or address(models[saved[1]]["url"]) != url):
                raise BadModel("The saved model has changed. Reopen Settings and try again.")
            key = models[saved[1]]["key"]
        else:
            matches = {m["key"] for m in models if address(m["url"]) == url}
            if len(matches) > 1:
                raise BadModel("Several saved entries use this address with different keys. Specify the key for this entry.")
            key = next(iter(matches), "")
    elif key.strip().startswith(("/", "~/")):
        raise BadModel("Type the key itself. The path of a key file only works in config.json.")
    return {"name": str(d.get("name", "")).strip() or "Local", "url": url, "key": key.strip(), "model": str(d.get("model") or "")}


def change(d):
    """Save the settings page: your name, the replies in a row and the local models. Counts from the next message on, no restart."""
    global model_revision
    with lock:
        try:
            found = [clean(m) for m in d["models"]]
        except ValueError as e:
            return str(e)
        for m in found:
            m["name"] = m["name"][:1].upper() + m["name"][1:]
            if not re.fullmatch(r"[A-Z][A-Za-z0-9_]{1,19}", m["name"]):
                return "A name is one word of 2 to 20 letters and digits, so you can write it after an @."
        low = [m["name"].lower() for m in found]
        if {*low} & {"claude", "codex", "gemini", "gpt", "all", "everyone", "both", "user", "room"}:
            return "Claude, Codex, Gemini, GPT, all, everyone, both, User and Room are taken. Pick another name."
        if any(m["name"] != n["name"] and m["name"].lower() == n["name"].lower() for m in found for n in found):
            return "Two names differ only in capital letters. Write them the same or pick another."
        replies = limit(d.get("replies", CONFIG["replies"]))
        if not replies:
            return "Replies in a row: a whole number from 1 to 50."
        new = {"replies": replies, "name": " ".join(str(d.get("name", "")).split())[:40] or "the user", "models": found,
               "colours": colour_in(found, CONFIG["colours"], [(m.get("was"), n["name"]) for m, n in zip(d["models"], found)])}
        f = DATA / "config.json"
        try:
            write(f, {**(json.loads(f.read_text()) if f.exists() else {}), **new}, indent=1)
        except (OSError, ValueError) as e:
            return f"Not saved: {getattr(e, 'strerror', None) or e}."
        for m in CONFIG["models"]:
            if m not in found:
                offers.pop(m["name"], None)
        gone = {m["name"] for m in CONFIG["models"]} - {m["name"] for m in found}
        if found != CONFIG["models"]:
            model_revision = secrets.token_hex(16)
        CONFIG.update(new)
        let_go()  # all chats: your name and the agents here are part of what each was started with
        for c in chats.values():  # its Stop button goes with it
            stop(c, *gone)
        tried.clear()
        serving.clear()
    look_at_all()
    ask_engines()


# Signing in: each tool's own sign-in runs, the page shows the link it prints. The tool keeps the sign-in, this room never sees it.
logins = {}


def codex_plan():
    """"Plus" and so on. `codex login status` only says that you are signed in, the app server knows the plan."""
    try:
        account = (codex_ask("account/read", 15) or {}).get("account") or {}
    except OSError:
        return ""
    plan = account.get("planType") or ("API key" if account.get("type") == "apiKey" else "")
    return "" if plan == "unknown" else plan[:1].upper() + plan[1:].replace("_", " ")


def status(a, plan=True):
    s = ask_status(a, plan)
    if s["in"] is not None:
        new, signed[a] = s["in"] and signed.get(a) is False, s["in"]
        if not s["in"]:
            let_go(a)
        if new:  # its models and commands
            tried.pop(a, None)
            ask_engines()
    return s


def check_all():
    list(ThreadPoolExecutor().map(lambda a: status(a, False), SIGN_INS))
    codex_reads()


def sign_out(a):
    if any(c.live[a]["state"] != "idle" for c in list(chats.values())):
        return f"{a} is still answering in a chat. Wait or press Stop first."
    login(a, cancel=True)
    let_go(a)
    try:
        r = tool_run(SIGN_INS[a][2], 30)
    except (OSError, subprocess.TimeoutExpired):
        return f"{a} could not be signed out."
    s = status(a, False)
    if s["in"] is True:
        return f"{a} is still signed in. " + ((r.stderr or r.stdout).strip().splitlines() or [""])[-1][:200]
    if s["in"] is not False or not s["installed"] or r.returncode != 0:
        return f"Could not verify that {a} signed out. Check the sign-in status and try again."
    with lock:
        used.pop(a, None)
        keep_used()
        offers.pop(a, None)


def ask_status(a, plan):
    try:
        r = tool_run(SIGN_INS[a][1], 20)
    except FileNotFoundError:
        return {"installed": False, "in": False, "how": ""}
    except (OSError, subprocess.TimeoutExpired):  # there, but it can't be run, or it hangs
        return {"installed": True, "in": None, "how": ""}
    if a != "Claude":
        return {"installed": True, "in": r.returncode == 0, "how": codex_plan() if plan and a == "Codex" and r.returncode == 0 else ""}
    try:
        d = json.loads(r.stdout)
        if not isinstance(d, dict) or type(d.get("loggedIn")) is not bool:
            raise ValueError
    except ValueError:
        return {"installed": True, "in": None, "how": ""}
    return {"installed": True, "in": d["loggedIn"], "how": str(d.get("subscriptionType") or "").capitalize()}


def login(a, code=None, cancel=False):
    with lock:
        l = logins.get(a)
        running = l and l["proc"].poll() is None
        if cancel:
            if running:
                end(l["proc"])
            logins.pop(a, None)
        elif code:
            if not str(code).strip():
                return "Paste the code first."
            try:
                l["proc"].stdin.write(str(code).strip().splitlines()[0] + "\n")
                l["proc"].stdin.flush()
                l["checking"] = True
            except (TypeError, OSError):
                return "This sign-in has ended. Start it again."
        elif not running:
            try:
                p = spawn(SIGN_INS[a][0], subprocess.STDOUT, BROWSER="true")
            except FileNotFoundError:
                return f"{a} is not installed on this machine."
            except OSError as e:
                return f"{a} could not be started: {e.strerror or e}."
            logins[a] = {"proc": p, "text": ""}
            threading.Thread(target=listen, args=(logins[a],), daemon=True).start()
            timer = threading.Timer(900, end, [p])
            timer.daemon = True  # else Ctrl+C waits for it
            timer.start()


def listen(l):
    while part := os.read(l["proc"].stdout.fileno(), 4096):
        l["text"] += part.decode(errors="replace")
    l["proc"].wait()


def login_state(a):
    l = logins.get(a)
    if not l:
        return {"login": None}
    text = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]", "", l["text"])
    link = re.search(r"https://[^\s\x00-\x1f]+", text)
    code = re.search(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,5}\b", text) if a == "Codex" else None
    done = l["proc"].poll()
    lines = [x.split("prompted > ")[-1].strip() for x in text.splitlines() if x.strip()]
    return {"login": {"running": done is None, "checking": l.get("checking", False), "ok": done == 0, "link": link and link[0], "code": code and code[0],
                      "said": lines[-1][-300:] if done and lines else ""}}


# The page's own password. Each login gets a token of its own, as the browser's cookie. The server keeps only a hash of it and when it ends,
# so a login outlasts a restart. The hash is keyed with the password, so after a new password no old token fits.
LOGINS, LASTS = DATA / "logins.json", 90 * 24 * 3600
one_try = threading.Lock()
guesses = {}  # {address: (wrong passwords in a row, when it may try again)}


def wait_for(who):
    """Seconds until this address may try a password again."""
    with lock:
        return max(0, guesses.get(who, (0, 0))[1] - time.monotonic())


def guessed_wrong(who):
    """From the tenth wrong password in a row each one costs a longer wait: 2, 4, 8, 16, then 30 seconds. An hour without a try and it is forgotten.
    It counts for each address, so nobody is kept out by a guesser elsewhere. Behind a proxy all share the proxy's address, and so one wait:
    the header that names the real one is not believed, as whoever comes past the proxy could write a new one there for each guess."""
    with lock:
        now = time.monotonic()
        for k in [k for k, (_, free) in guesses.items() if now - free > 3600]:
            del guesses[k]
        n = guesses.get(who, (0, 0))[0] + 1
        guesses[who] = n, now + (min(30, 2 ** min(n - 9, 5)) if n > 9 else 0)
    print(f"Wrong password from {who}, {n} in a row.", flush=True)


@functools.cache
def salt():
    """Made once and read once: without the file nobody's password would fit any more."""
    f = DATA / "login.salt"
    if not f.exists():
        f.touch(mode=0o600)
        f.write_bytes(secrets.token_bytes(32))
    return f.read_bytes()


def key_for(password):
    return hashlib.scrypt(password.encode(), salt=salt() + b"2", n=2**14, r=8, p=1, dklen=32)  # 2: in the first version the key was also the cookie


def ask_password():
    password = getpass.getpass("Password for the page: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\r\n")
    if len(password) < 8:
        sys.exit("The page needs a password of at least 8 characters.")
    return key_for(password)


def kept_logins():
    try:
        return {h: float(until) for h, until in json.loads(LOGINS.read_text()).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}  # none yet, or unreadable: everyone types the password again


KEY = ask_password() if ARGS.password else None
tokens = kept_logins()  # {hash of a token: when it ends}
COOKIE = "rabble" + hashlib.sha256(salt()).hexdigest()[:8] if KEY else ""  # its own for each copy of Rabble: browsers send a cookie to every port of a machine


def hashed(token, secure=False):
    # A cookie issued for HTTP must not work in secure-only mode even if it is renamed.
    return hmac.new(KEY, ("__Host-" + token if secure else token).encode(), "sha256").hexdigest()


def keep_logins():
    """Save them, under the lock. The ended ones go, and past 100 the oldest. Returns why it failed, if it did."""
    global tokens
    tokens = dict(sorted(((h, until) for h, until in tokens.items() if until > time.time()), key=lambda x: x[1])[-100:])
    try:
        write(LOGINS, tokens, durable=True)
    except OSError as e:
        print(f"The logins could not be saved: {e}", flush=True)
        return e.strerror or str(e) or "unknown storage error"


def logged_in(h):
    now = time.time()
    with lock:
        return any(hmac.compare_digest(h, kept) and until > now for kept, until in tokens.items())


def policy(page):
    """What the browser may run: the one script in the page itself, nothing that got in with a message. And no other site can show this page inside its own."""
    script = re.search(rb"<script>(.*?)</script>", page, re.S)
    allowed = f"'sha256-{base64.b64encode(hashlib.sha256(script[1]).digest()).decode()}'" if script else "'none'"
    return f"script-src {allowed}; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # connections that may wait to be taken. The usual 5 leaves some hanging when many come at once

    def __init__(self, *a, **kw):
        self.slots = threading.BoundedSemaphore(64)
        super().__init__(*a, **kw)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client):
        """A connection that broke off is nothing to report, and the rest takes one line: anyone who reaches the port could fill the log otherwise."""
        e = sys.exception()
        if not isinstance(e, (ConnectionError, TimeoutError)):
            print(f"A request failed: {type(e).__name__}: {e}"[:300], flush=True)


class Page(BaseHTTPRequestHandler):
    timeout = 30  # seconds without a byte, not a deadline for the whole request
    server_version, sys_version = "Rabble", ""
    inside = False  # whether known() let this request in. Only then a mistake in it goes to the log

    def reply(self, body, kind="application/json", code=200, save_as=None, cookies=()):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", policy(body if kind.startswith("text/html") else b""))
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        if save_as:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(save_as)}")
        try:
            self.end_headers()
            for i in range(0, len(body), 65536):  # in pieces: the time limit counts for each write, and a slow line needs longer for all of it
                self.wfile.write(body[i:i + 65536])
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # the page was closed or reloaded meanwhile

    def login_hashes_sent(self):
        for prefix, token in re.findall(rf"(?:^|;)\s*(__Host-)?{COOKIE}=([0-9a-f]{{64}})(?=\s*(?:;|$))", self.headers.get("Cookie", "")):
            if prefix:
                yield hashed(token, secure=True)
            if not CONFIG["secure_cookies_only"]:
                yield hashed(token)  # also accept Secure cookies issued before the hashes were separated

    def known(self):
        self.inside = self.may_enter()
        return self.inside

    def may_enter(self):
        """Only answer who has the password. Without one, only under our own names: else a website could point its name at this machine and read along."""
        if self.headers.get("Sec-Fetch-Site", "none") not in ("none", "same-origin") and urlparse(self.path).path not in ("/", "/icon.svg"):
            self.reply({"error": "Only Rabble's own page can ask for this."}, code=403)  # another site may link here, not start the tools behind /signin
            return False
        if KEY:
            if any(map(logged_in, self.login_hashes_sent())):
                return True
            if self.command == "GET" and self.path == "/icon.svg":
                return True
            if self.command == "GET" and urlparse(self.path).path == "/":
                self.reply((HERE / "login.html").read_bytes(), "text/html; charset=utf-8", 401)
            else:
                self.reply({"error": "Type the password first."}, code=401)
            return False
        host = urlparse("//" + self.headers.get("Host", "")).hostname
        if host in ("localhost", "127.0.0.1", "::1", *(h.lower() for h in CONFIG["hosts"])):
            return True
        self.reply({"error": f"Not opened under a known name. Add {host} to hosts in config.json."}, code=403)

    def do_GET(self):
        self.answer(self.get)

    def do_POST(self):
        self.answer(self.post)

    def answer(self, what):
        try:
            what()
        except (ConnectionError, TimeoutError):
            raise
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:  # nothing the page itself would send
            if self.inside:
                print(f"Not understood: {self.command} {self.path[:100]!a}: {type(e).__name__}: {str(e)[:100]!a}", flush=True)
            self.reply({"error": "Rabble did not understand that request."}, code=400)
        except OSError as e:
            print(f"Failed: {self.command} {self.path[:100]!a}: {e}", flush=True)
            self.reply({"error": f"That did not work: {e.strerror or e}."}, code=500)

    def sent(self, most):
        """The JSON that came along, or None after refusing it."""
        if self.headers.get_content_type() != "application/json":  # other sites can't send this without asking first
            return self.reply({"error": "json only"}, code=415)
        size = int(self.headers.get("Content-Length", 0))
        if not 0 <= size <= most:
            return self.reply({"error": "This request is too large."}, code=413)
        d = json.loads(self.rfile.read(size) or b"{}")
        if not isinstance(d, dict):
            raise ValueError("not an object")
        return d

    def get(self):
        if not self.known():
            return
        url = urlparse(self.path)
        q = dict(parse_qsl(url.query))
        if url.path == "/state":
            with lock:
                c = chats.get(q.get("chat")) or Chat("")
                have, now = int(q.get("have") or 0), c.room["messages"]  # the page has the first ones already, if the last of those is the same
                have = have if 0 < have <= len(now) and now[have - 1]["at"] == float(q.get("last") or 0) else 0
                everything = sorted(chats.values(), key=lambda x: -x.room["messages"][-1]["at"] if x.room["messages"] else 0)
                body = json.dumps({"now": time.time(), "chat": c.id, "you": CONFIG["name"], "colours": CONFIG["colours"], "have": have, "messages": now[have:], "agents": {
                    a: {**{k: l[k] for k in ("state", "since", "text", "steps")}, "size": c.room["size"].get(a), "heavy": heavy(c, a), "allowance": used.get(a), "model": model_of(c, a)["name"], "effort": effort_of(c, a), "local": a not in BUILT_IN}
                    for a, l in ((a, c.live[a]) for a in agents())}, "notes": notes.listing(NOTES / c.id) if c.id else [], "chats": [{"id": x.id, "name": x.name(), "busy": x.busy(),
                    "at": x.room["messages"][-1]["at"] if x.room["messages"] else 0} for x in everything]}).encode()
            self.reply(body)  # not under the lock: a slow reader would hold up everyone
        elif url.path == "/note":
            f = notes.path(NOTES / q["chat"], q.get("name", "")) if q.get("chat") in chats else None
            if not f or f.is_symlink() or not f.is_file():
                return self.reply({"error": "no such note"}, code=404)
            self.reply(f.read_bytes(), "text/plain; charset=utf-8", save_as=f.name if "download" in q else None)
        elif url.path == "/file":
            c = chats.get(q.get("chat"))
            f = next((f for m in (c.room["messages"] if c else []) for f in m.get("files", []) if f["name"] == q.get("name")), None)
            path = FILES / c.id / f["name"] if f else None
            if not path or not path.is_file():
                return self.reply({"error": "no such file"}, code=404)
            self.reply(path.read_bytes(), f["type"] or "application/octet-stream", save_as=None if f["type"] else f["name"])  # only pictures open in the page
        elif url.path == "/settings":
            with lock:
                view = {"name": CONFIG["name"], "replies": CONFIG["replies"], "model_revision": model_revision, "password": bool(KEY),
                        "models": [{**{k: m[k] for k in ("name", "url", "model")}, "key": bool(m.get("key"))} for m in CONFIG["models"]]}
            self.reply(view)
        elif url.path == "/signin":
            ran = {a: login_state(a) for a in SIGN_INS}  # first, so a sign-in that ends meanwhile isn't shown as failed
            self.reply({a: {**s, **ran[a]} for a, s in zip(SIGN_INS, ThreadPoolExecutor().map(status, SIGN_INS))})
        elif url.path == "/commands":
            ask_engines()
            self.reply(offers)
        elif url.path == "/":
            self.reply((HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/icon.svg":
            self.reply((HERE / "icon.svg").read_bytes(), "image/svg+xml")
        else:
            self.reply({"error": "not found"}, code=404)

    def log_in(self):
        """One try at a time, and a wrong one takes a second. After ten in a row the address it came from has to wait, see guessed_wrong."""
        who, slow = self.client_address[0], lambda s: self.reply({"error": f"Too many wrong passwords from your address. Try again in {int(s) + 1} s."}, code=429)
        if wait := wait_for(who):
            return slow(wait)
        d = self.sent(10_000)
        if d is None:
            return
        password = str(d.get("password", ""))
        if not one_try.acquire(timeout=20):
            return self.reply({"error": "Too many tries at once. Wait a moment."}, code=429)
        try:
            if wait := wait_for(who):  # others from there were wrong meanwhile
                return slow(wait)
            right = hmac.compare_digest(key_for(password), KEY)
            if right:
                with lock:
                    guesses.pop(who, None)
            else:
                guessed_wrong(who)
                time.sleep(1)
        finally:
            one_try.release()
        if not right:
            return self.reply({"error": "That isn't the password."}, code=403)
        # The page itself, or a proxy in front, says that it was opened over https: the browser then never sends this cookie over http.
        # __Host- keeps other names of the same domain from setting it.
        https = (CONFIG["secure_cookies_only"] or d.get("https") is True
                 or self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https")
        token = secrets.token_hex(32)
        with lock:
            tokens[hashed(token, secure=https)] = time.time() + LASTS
            keep_logins()  # when that fails, this login may last only until a restart
        self.reply({"error": None}, cookies=[f"{'__Host-' if https else ''}{COOKIE}={token}; Path=/; Max-Age={LASTS}; HttpOnly; SameSite=Lax{'; Secure' if https else ''}"])

    def log_out(self, everywhere):
        with lock:
            if everywhere:
                tokens.clear()
            for h in self.login_hashes_sent():
                tokens.pop(h, None)
            failed = keep_logins()
            if failed:
                try:
                    LOGINS.unlink(missing_ok=True)
                    notes.sync_dir(LOGINS.parent)
                except OSError as e:
                    failed = e.strerror or str(e) or "unknown storage error"
                else:
                    failed = None  # no old sessions can come back after a restart
        self.reply({"error": failed and f"Revoked in this running server only. Old sessions may return after a restart ({failed}). Fix storage before restarting, then sign in again and use Log out everywhere."},
                   cookies=[f"{COOKIE}=; Path=/; Max-Age=0", f"__Host-{COOKIE}=; Path=/; Max-Age=0; Secure"])

    def post(self):
        if KEY and self.path == "/password":
            return self.log_in()
        if not self.known():
            return
        most = {"/send": UPLOAD * 14 // 10 + 1_000_000, "/note": 3_000_000}
        d = self.sent(most.get(self.path, 1_000_000))
        if d is None:
            return
        if KEY and self.path == "/logout":
            return self.log_out(d.get("everywhere"))
        error, c = None, chats.get(d.get("chat"))
        if self.path == "/send":
            existing = bool(d.get("chat"))
            if existing and c is None:
                return self.reply({"error": "This chat is gone. Your message was not sent."}, code=409)
            c = c or Chat(time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(16))
            to = [a for a in agents() if a in d.get("to", [])]
            text = str(d.get("text", "")).strip()
            error = send(c, text, to, d.get("files") or [], existing=existing) if text and to else "Write a message first."
        elif self.path == "/stop":
            if c:
                stop(c, *(a for a in list(c.live) if d.get("all") or a == d.get("agent")))
        elif self.path == "/note" and not c and re.fullmatch(r"[\w-]+", str(d.get("chat"))) and (GONE / f"{d['chat']}.json").is_file():
            try:  # the chat was deleted while you typed: undo brings it back with this
                return self.reply({"error": None, "now": notes.type_in(NOTES / d["chat"], d.get("name"), str(d["text"]).replace("\r\n", "\n"), d.get("base"))})
            except (ValueError, OSError, KeyError) as e:
                error = str(e)
        elif self.path in ("/note", "/note/rename", "/note/delete", "/note/undo") and c and c.id in chats:
            folder, name = NOTES / c.id, d.get("name")
            try:
                if self.path == "/note":
                    return self.reply({"error": None, "now": notes.type_in(folder, name, str(d["text"]).replace("\r\n", "\n"), d.get("base"))})
                if self.path == "/note/rename":
                    return self.reply({"error": None, "name": notes.rename(folder, name, d.get("to"))})
                if self.path == "/note/delete":
                    return self.reply({"error": None, "gone": notes.remove(folder, name)})
                notes.restore(folder, d.get("gone"))
            except (ValueError, OSError, KeyError) as e:
                error = str(e)
        elif self.path == "/chat/delete" and c:
            error = drop(c)
        elif self.path == "/chat/rename" and c:
            error = rename_chat(c, d.get("name"))
        elif self.path == "/chat/undo":
            error = undrop(d.get("chat"))
        elif self.path == "/settings":
            error = change(d)
        elif self.path == "/models":
            try:
                with lock:
                    model = clean(d)
                models = local.models(model, checking=True)
            except (BadModel, local.ModelCheckError) as e:
                error = str(e)
            except Exception:
                error = "Could not check the model server. Check its address and key."
            else:
                return self.reply({"error": None, "models": models})
        elif self.path == "/login" and d.get("agent") in SIGN_INS:
            error = sign_out(d["agent"]) if d.get("out") else login(d["agent"], d.get("code"), d.get("stop"))
        else:
            error = "This chat is gone."
        self.reply({"error": error, "chat": c.id if c else None}, code=409 if error else 200)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    try:
        signal.signal(signal.SIGTERM, signal.default_int_handler)  # a plain kill ends it like Ctrl+C
        check_all()
        look_at_all()
        threading.Thread(target=every, args=(300, check_all), daemon=True).start()
        threading.Thread(target=every, args=(LOOK, look_at_all, close_idle), daemon=True).start()
        threading.Thread(target=every, args=(86400, sweep), daemon=True).start()
        ask_engines()
        sweep()
        server = Server((ARGS.listen, CONFIG["port"]), Page)
        print(f"Rabble is on http://{'localhost' if ARGS.listen in ('127.0.0.1', '0.0.0.0') else ARGS.listen}:{CONFIG['port']}. The agents may read {FOLDER}. Ctrl+C ends it.", flush=True)
        if Path(FOLDER).resolve() in (DATA, *DATA.parents):
            print("That includes the folder with config.json and all chats. Start it from another folder if you don't want that.", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        close_all()
