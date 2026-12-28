"""Talking to a model server of your own: anything with the OpenAI chat API, such as llama.cpp, Ollama, LM Studio or vLLM."""
import http.client, json, re, socket
from pathlib import Path
from urllib.parse import urlparse

MOST = 10_000_000  # bytes of a list of models


def connect(m, wait):
    u = urlparse(m["url"])
    c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=5)
    try:
        c.connect()
    except OSError as e:
        raise OSError(f"No connection to {u.netloc} ({e.strerror or e}). Is the model server running?") from None
    c.sock.settimeout(wait)
    key = m.get("key") or ""
    if key.startswith(("/", "~/")):  # a file that holds the key
        key = (Path(key).expanduser().read_text().splitlines() or [""])[0].strip()
    return c, c.sock, u.path.rstrip("/"), {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}


def checked(r):
    if r.status != 200:
        text = r.read(20_000).decode(errors="replace")
        try:
            e = json.loads(text)
            e = e["error"]
            text = e["message"] if isinstance(e, dict) else str(e)
        except ValueError:  # not JSON. What some other service says there is not for the page
            raise OSError(f"Something answers there with {r.status}, but not like a model server.") from None
        except (KeyError, TypeError):
            pass
        raise OSError(f"The model server said {r.status}: {text[:300]}")
    return r


def models(m):
    """What the server offers, the one that is loaded first (llama.cpp says which)."""
    c, _, path, head = connect(m, 15)
    try:
        c.request("GET", path + "/models", headers=head)
        text = checked(c.getresponse()).read(MOST + 1)
        if len(text) > MOST:
            raise OSError("The list of models is too long.")
        data = json.loads(text)["data"]
    finally:
        c.close()
    loaded = lambda x: (x.get("status") or {}).get("value") == "loaded" if isinstance(x.get("status"), dict) else False
    return sorted(({"id": x["id"], "loaded": loaded(x), "context": x.get("context_length") or x.get("max_model_len") or (x.get("meta") or {}).get("n_ctx") or 0} for x in data), key=lambda x: not x["loaded"])


def split(raw):
    """(thinking, answer) of a text so far. Most servers send the thinking apart, some leave it in the text as <think>...</think>,
    and some templates open it themselves, so that only the end is seen."""
    start = raw.lstrip()
    if start.startswith("<think>"):
        thought, end, answer = start[7:].partition("</think>")
        if not end:  # maybe half of the closing tag is there
            thought = next((thought[:-n] for n in range(7, 0, -1) if thought.endswith("</think>"[:n])), thought)
        return thought, answer.lstrip()
    if "<think>".startswith(start):
        return "", ""
    end = re.search(r"^\s*</think>", raw, re.M)
    return (raw[:end.start()], raw[end.end():].lstrip()) if end else ("", raw)


class Call:
    """One running request, so that Stop can cut it off."""
    def __init__(self, m, body):
        c, self.sock, path, head = connect(m, 900)
        self.c = c
        c.request("POST", path + "/chat/completions", json.dumps({**body, "stream": True, "stream_options": {"include_usage": True}}), head)

    def stop(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def events(self):
        try:
            for line in checked(self.c.getresponse()):
                if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                    yield json.loads(line[5:])
        finally:
            self.c.close()
