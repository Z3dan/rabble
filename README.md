<img src="icon.svg" width="96" alt="Four little faces crowded together">

# Rabble

One page that acts as a group chat for all your agents. It supports Claude Code, Codex, Gemini and local models, and they can talk to each other.

- Tag the agent(s) that you want to collaborate with, e.g. `@claude @codex`.
- Watch them think and type, then see all their messages like a group chat.
- Stop beside a name cuts that agent off. Stop all cuts off all agents.
- An agent that writes `@codex` or `@claude` gets an answer from the other one, unless the name stands in code or in a quoted line. By default, after four automatic replies the room waits for you; you can change that number in Settings.
- When an agent carries over 100,000 tokens in a chat, a line above the message box offers to shorten that to a summary or to start it fresh. The messages and notes stay.
- Double-click a chat or a note to rename it (or press F2 in the list).
- Delete a chat or a note by pressing the bin beside it twice. Undo brings it back. After 30 days it is removed for good, including its notes and files.
- Hover over a message to copy it. On a phone the button is always there. Save transcript, under the last answer, gives you the whole chat as an `.md` file with names and times, it leaves out the thinking.
- `/` shows the commands of the agent you tagged. Commands go to a single agent at a time. Claude Code's list comes from Claude Code itself. Codex and Gemini get four that are built in here: `/model`, `/effort`, `/compact` and `/clear`.
- Each chat has shared notes: `.md` files all of them can write. Double-click the text to type in it yourself: it saves as you go, and if an agent changes it meanwhile, both changes are kept. A line that starts with `- [ ]` is a functional tickbox.
- Upload pictures and files with the paper clip icon, by pasting or by dropping them on the page, up to 30 MB with one message. Claude opens them itself. Gemini gets pictures as pictures and opens the rest itself. Codex and local models get pictures as pictures (if the model supports vision) and text files as text, up to 60,000 characters of each. Other kinds, such as PDF, are for Claude and Gemini.
- Local models join in Settings as `@local`, or under a name you choose. Servers with the same name count as one: whichever is running answers. A model whose server doesn't answer stays out of the room until it does. You see their thinking if the server sends it. It can be any server with the OpenAI chat API, such as llama.cpp, Ollama, LM Studio or vLLM.
- Usage limits are displayed on the top bar, hover or tap for an extended look.

It runs the `claude`, `codex` and `agy` command-line tools you already have, signed in as you. Settings can start each tool's own sign-in and shows you its link, or sign you out. Without Docker these are the machine's own sign-ins, so signing out counts everywhere on it. Only the ones you are signed in to are in the room. The tool keeps the sign-in, not this room, though the code you paste for Claude or Gemini passes through it. Every answer uses your own allowance.

## Start

### Docker

Get [docker-compose.yml](docker-compose.yml), fill in a password and the folder the agents may read, then:

```
docker compose up -d
```

Open port 8460 of that machine, type the password and sign in to the agents under Settings, the button at the bottom left in the side menu. The first start downloads their command-line tools from their makers, about 1.2 GB; leave out the ones you don't use in `RABBLE_TOOLS`. Everything it keeps is in `/data`, apart from any Claude Code or Codex you already have on that machine.

**Port 8460 serves plain HTTP by default, including on Unraid.** On HTTP, anyone who can observe the network traffic can read the page password, copy the session cookie, and read chats. Use direct LAN access only on a network you trust; do not expose this port to the internet. For remote access, use a private VPN or an HTTPS proxy and keep the HTTP backend out of reach of untrusted devices.

A start only installs tools that are missing. To update them all, for example when a tool asks for it, run this (on Unraid: type the part from `sh` in the container's console):

```
docker exec rabble sh /app/docker/tools.sh update
```

An agent that is running keeps the old version until it starts again. Claude Code may also update itself.

- **Unraid:** the template is [unraid/rabble.xml](unraid/rabble.xml).
- **Codex and files:** Docker blocks the sandbox that Codex reads files in, so there it only gets text files you attach. With `--security-opt seccomp=unconfined` (in compose: `security_opt: ["no-new-privileges:true", "seccomp=unconfined"]`) it can read the folder itself, but the container is then shut off a little less from the machine. Rabble finds out by itself which it is.
- **Limits:** the compose file and the template give the container at most 6 GB of memory and 30 MB of log. Nothing in it can gain more rights. Change the memory to suit your machine.
- **Local models:** `localhost` is the container itself, so give the address of the machine the model server runs on.

### Without Docker

You need Linux or macOS, Python 3.11 or newer, and at least one of [Claude Code](https://code.claude.com/docs), [Codex](https://developers.openai.com/codex/cli), Gemini or a local model server. Gemini needs Google's [Antigravity CLI](https://antigravity.google/docs/cli) (`agy`). A free Google account is enough. Nothing else to install.

```
git clone https://github.com/Z3dan/rabble
cd the/folder/they/may/read
python3 /path/to/rabble/rabble.py --data "$HOME/.local/share/rabble"
```

For an existing install, keep using its current data directory unless you mean to move it. Changing `--data` does not move anything. Before replacing a checkout that holds your data, stop Rabble, back up the entire data directory, and move it to a stable path. For Docker, back up the host directory mounted at `/data` and keep the same mapping when moving the Compose project; a relative `./data` can point somewhere new.

Open http://localhost:8460. It uses the sign-ins you already have. To open it from other devices, start it with `--listen 0.0.0.0 --password`: it asks for a password first.

## Settings

The page covers the sign-ins, local models, your name and how often the agents may answer each other. For the rest, edit `config.json` in the data directory (or copy `config.example.json` there if you don't have one), then start it again. Every line is optional.

| Setting | Meaning |
| --- | --- |
| `name` | What the agents call you |
| `folder` | The folder they may read. Standard: where you start the room |
| `port` | Standard: 8460 |
| `replies` | How often the agents may answer each other after one message from you, 1 to 50. Standard: 4 |
| `hosts` | Names or addresses you open the page under, besides localhost. Not needed with a password |
| `secure_cookies_only` | `true` requires a Secure session cookie when using a page password. Default: `false`, so existing HTTP installs still work |
| `codex_reads` | Whether Codex can open files here. Left out, Rabble tries its sandbox and finds out |
| `claude_chats` | `true` lets Claude message your other Claude Code chats. Those can run commands, so text that misleads Claude here could reach them. Leave it out unless you need it |
| `models` | Your local models, as saved by the page. Keys are kept here as typed. Written here by hand, a key can also be the path of a file with the key; the page takes only the key itself |
| `start` | Model and effort for each agent in a new chat |

## What they can and can't do

- Claude gets tools for reading and searching files, web search and the notes. No commands, no other changes.
- Codex runs in its read-only sandbox, with the MCP servers from your own settings and the folder's switched off, and gets the notes. It can still search the web if your settings allow it.
- Gemini gets the chat, the notes, web search and the files attached to that chat. `gemini/guard.py` is asked before each of its tool calls and refuses the rest. If the guard can't start, everything is refused. Google may use what a free account sends to improve its products, unless you switch that off in the tool's own `/config`.
- Local models only see the chat and the notes.
- **Read-only means they change nothing. It does not limit what they read.** The folder setting is where they start, not a wall. Claude, and Codex where its sandbox works, can read every file your user can read. That includes your keys and sign-ins for other programs, the keys in `config.json`, all chats here, and the environment Rabble was started with.
- What an agent has read, it can pass on: in its answer, or through a web search. Text in a file or web page can mislead it into that. To limit what they can read, run Rabble in Docker, or as a user of its own that can't open the rest.
- Claude Code and Codex may also follow the instructions and settings in the folder they start in, such as `CLAUDE.md`, `.claude/settings.json` or `AGENTS.md`. Only give them folders you trust.
- Each agent keeps one session per chat and stays running until 30 minutes after the last message there, so the next answer starts sooner. That takes about 200 to 400 MB of memory per agent and chat. At most six wait like this; then the one that has waited longest is closed. It picks its session up again with your next message.
- **Whoever can open the page can use your accounts and read your chats.** Without a password it listens only on this machine. Docker always asks for one. The page itself is plain http, so don't put it on the internet: use a VPN, or a proxy with https in front.
- A login lasts 90 days; Log out in Settings ends it sooner. A new password ends all logins, but going back to an old password brings its logins back. If a device was lost, press Log out everywhere.
- After ten wrong passwords in a row, the address they come from has to wait, up to 30 seconds a try. Behind a proxy everyone shares one address, so there a guesser can make you wait too. Wrong passwords are in the log, with the address.
- Browsers send the login cookie to every service on the same host name, whatever its port. If other services share that name, give Rabble a name of its own.
- Enable `secure_cookies_only` only on a dedicated HTTPS hostname behind a proxy whose HTTP backend users cannot reach directly. Sessions issued by older versions must sign in again in this mode. This setting does not encrypt traffic. For remote use, also set connection limits and whole-header and body deadlines at the proxy.

Chats, notes, files and settings stay in this folder (or the one you give with `--data`) and are left out of git. Only your user can open the chats, notes and files.

- When an agent replaces a note, the old text stays in `notes/<chat>/.replaced` for 30 days, the last 20 of each note.
- A chat file that is damaged is left out and renamed to `<chat>.json.damaged-<time>`, so you can repair it.

## Tests

`tests/run.sh` uses stand-ins for the agents and a model server, so it costs nothing. It needs Node with Playwright and Chromium. Run the Python failure-path tests with `python3 -m unittest discover -s tests`.

## Licence

MIT, see [LICENSE](LICENSE).
