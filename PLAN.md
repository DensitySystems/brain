# Plan: the Density Brain CLI, done properly

Base: 0.3.1 on `master`. Contracts: `brain_cli/contracts.py`. Fakes: `brain_cli/testing.py`.
Written December 31, 2026.

Contents

1. How to use this plan
2. What done means
3. What the best ones do
4. Where 0.3.1 stands
5. Shape of the code
6. Library signatures
7. Behaviour everyone shares
8. Build rules
9. Lanes, wave 1
10. Lanes, wave 2
11. Lanes, wave 3
12. Order
13. Choices already made
14. Not in this plan

---

## 1. How to use this plan

One lane is one worker. A lane says its goal, the facts it needs, the files it owns and the proof
that it is finished. How to get there is the worker's call.

Read sections 5 to 8 and your lane. You don't need the other lanes.

If a contract stops you, change `contracts.py` in a commit of its own that says why, with every
use of it fixed in the same commit. Don't work around it in your lane.

A lane in wave 1 needs nothing but what is on `master` now. Build it against the fakes.

---

## 2. What done means

Someone installs it with one line, types `brain`, and never has to look anything up.

Measured, on Linux, macOS and Windows 11:

| What | Bar |
|---|---|
| `brain --version`, `brain --help` | under 100 ms; 0.3.1 takes about 125 ms, most of it importing the network code |
| Key press to screen, 200 by 60 | under 16 ms, 95 times in 100 |
| First words of an answer | shown within 50 ms of arriving from the hub |
| Open a thread with 10,000 messages | under 300 ms |
| Idle screen | under 1% of a core with art off, under 3% with it on |
| Packages needed | none; Python 3.11 or newer and nothing else, on Windows too |
| Crash | none in an hour of random input; the terminal is always given back clean |
| Lost work | none: not a draft, not a thread, not a file, whatever is killed when |
| A traceback | never shown to a person; a report file and one sentence instead |

And in words:

- Everything the screen does, a command does too, so it can be scripted.
- Every failure says what happened and what to do next.
- Nothing is sent to the hub that the person did not type, open or approve.
- Nothing is written outside the open folder, and nothing in it without a yes.
- It works over ssh, in tmux, with no colour, at 40 columns, and with a screen reader.

---

## 3. What the best ones do

Checked December 31, 2026.

| Behaviour | Who | Ours |
|---|---|---|
| stdout for the answer, stderr for the rest; distinct exit codes; no prompts when nobody can answer; plain output when piped | [clig.dev](https://clig.dev/) | 0.3.1 has most of it; lanes 01, 22 finish it |
| Something on screen within 100 ms, and a word before any network call | clig.dev | lanes 02, 17 |
| Flags, then environment, then project, then user file | clig.dev | lane 06 |
| Secrets never in a flag or an environment variable | clig.dev | lane 07 |
| Up and Down move in a long draft, then walk history; Ctrl-R searches it | [Claude Code](https://code.claude.com/docs/en/interactive-mode) | lane 10 |
| Ctrl-S stashes a draft, Ctrl-Y puts back cut text, Ctrl-_ undoes | Claude Code | lane 10 |
| Ctrl-G opens the draft in `$EDITOR` | Claude Code, [OpenCode](https://opencode.ai/docs/tui/) | lanes 16, 17 |
| Messages typed during an answer are queued, shown, and can be taken back | Claude Code | lanes 13, 17 |
| `@` attaches a file, with a line range `@file#20-45` | OpenCode | lanes 03, 17, 19 |
| `!` runs a command yourself and puts the output in the chat | Claude Code, OpenCode | lanes 16, 17 |
| `/undo` takes back the last message and its file changes, `/redo` restores | OpenCode | lanes 04, 21 |
| Esc twice on an empty line goes back to an earlier message | Claude Code | lane 17 |
| A transcript view that folds and unfolds steps | Claude Code | lane 17 |
| Approval modes you can see and switch | Claude Code, [Codex](https://learn.chatgpt.com/docs/codex/cli) | lane 20 |
| A scripted run apart from the screen | Codex `exec` | lane 22 |
| Named templates, `-f` files, `-x` for only the code, search over logs, a no-log switch | [llm](https://llm.datasette.io/en/stable/help.html) | lanes 22, 24 |
| Shell completion made from the parser | Codex, llm | lane 25 |
| Device sign-in that slows down when told, and backs off on a timeout | [RFC 8628](https://www.rfc-editor.org/rfc/rfc8628.txt) | lane 07 |
| Answers arrive as server-sent events; closing the stream cancels | [MCP 2026-07-28](https://modelcontextprotocol.io/specification/latest/basic/transports/streamable-http) | lanes 02, 14 |

What we do not copy: the model running shell commands, web search, sub-agents, plugins. Brain reads
and edits in one folder. That is a promise in its seed text and it stays.

---

## 4. Where 0.3.1 stands

One file, `brain`, about 3,200 lines. Standard library only, plus `windows-curses` on Windows.

Works, tested on three systems:

- Commands: `ask login logout status threads show resume rm completion`.
- Screen: home, chat, threads, folders, sign-in, help, a change to approve.
- File steps read, list, search and edit in one open folder, with a yes before each write.
- Threads as one JSON-lines file each, in the app home.

Known gaps, each owned by a lane:

| Gap | Lane |
|---|---|
| The answer shows only when it is complete; 4 to 8 seconds for a short one, 18 to 43 seconds with file steps | 02, 14 |
| Signing out removes the key here but does not cancel it on the server | 07, 14 |
| 0.3.x has not been run against the real Brain; 0.2.0 was | 28 |
| Pasting several lines on Windows is guessed from timing, and resizing there is untested | 08, 09 |
| A file over 4,000 characters is read only in part, so it cannot be edited at all | 04 |
| Each file step costs a whole call, because Brain asks for one thing at a time | 03 |
| A prompt holds 8,000 characters, so a long chat forgets its start without saying so | 03, 14 |
| `^P` and Up do not do what people coming from other tools expect | 10, 21 |
| zsh completion is the bash one in a wrapper, and PowerShell has none | 25 |
| Installing means cloning the repo | 15 |
| Colours are fixed and assume a dark window | 12 |
| No way to search inside threads, rename, fork or export one | 05, 24 |

Learned from the real Brain, and worth keeping in every test:

- It often writes a sentence before its `TOOL` line. The step still has to run.
- After a refused change it may try the same one again.
- Left alone it can keep listing the folder and never answer. There is a step limit for that.
- It wraps code in fences, and the fence can be cut in half between two pieces of a stream.

---

## 5. Shape of the code

```
brain                     the launcher; finds brain_cli beside it or in the installed archive
brain_cli/
  __init__.py  __main__.py
  contracts.py            types and protocols; everyone imports it
  testing.py              fakes; tests and nobody else
  cli.py  console.py  loader.py        lane 01
  legacy.py               0.3.1 whole, until lane 27 removes it
  hub/client.py  hub/sse.py            lane 02
  turns.py  prompt.py  notes.py        lane 03
  workspace.py  ignore.py  journal.py  tools/*.py      lane 04
  store.py                lane 05
  settings.py  paths.py   lane 06
  auth.py  keystore.py    lane 07
  ui/term.py  ui/term_posix.py  ui/term_windows.py     lane 08
  ui/decode.py            lane 09
  ui/editor.py  ui/history.py          lane 10
  render/markdown.py  render/highlight.py  render/wrap.py    lane 11
  ui/theme.py  render/ansi.py          lane 12
  app.py                  lane 13
  local/*.py              lane 16
  screens/*.py            lanes 17 to 21
  slash/*.py              lane 21
  commands/*.py           the lane named beside each command in section 7
  export.py               lane 24
tests/
  hub.py                  the stand-in; lane 02
  test_<lane subject>.py  one or more per lane
```

How a part plugs in, so that no lane edits another's file:

- `commands/<name>.py` holds `COMMAND`, `slash/<name>.py` holds `SLASH`, `screens/<name>.py` holds
  `SCREEN`, `tools/<name>.py` holds `TOOL`. The loader finds them. There is no list to edit.
- Any module may hold `SETTINGS = [Setting(...)]`. The loader collects them for lane 06.
- A module whose name starts with `_` is skipped.
- A plug-in that fails to import is skipped and named by `brain doctor`. It never stops `brain`.
- The loader works from a zip archive as well as from a folder.

Which way things may depend, top to bottom, never up:

```
commands, screens, slash
app, turns
render, ui, local, workspace, tools, store, settings, auth, hub
contracts
```

Threads: one thread owns the app, the canvas and every screen. A turn runs on its own thread and
only posts events. `Store`, `Settings` and `Auth` must be safe to call from both.

---

## 6. Library signatures

A lane above may import these. The owner keeps them; the inside is the owner's business.

```python
# render/markdown.py, lane 11
class Markdown:
    def __init__(self, width: int) -> None: ...
    def feed(self, text: str) -> None: ...        # Any split, even inside a fence or a wide character.
    def lines(self) -> list[Line]: ...            # Cheap to call on every frame.
    def resize(self, width: int) -> None: ...
def render(text: str, width: int) -> list[Line]: ...

# render/wrap.py, lane 11
def wrap(line: Line, width: int, hang: int = 0) -> list[Line]: ...
def cut(text: str, width: int, mark: str = "...") -> str: ...   # Fits, with the mark when shortened.

# render/ansi.py, lane 12
def ansi(line: Line, theme: Theme) -> str: ...    # "" codes when the theme has no colour.

# ui/theme.py, lane 12
class Theme:
    name: str
    def colour(self, role: Role) -> tuple[str, str]: ...   # (foreground, background) as "#rrggbb" or "".
def pick_theme(settings: Settings, env: Mapping[str, str], background: str = "") -> Theme: ...

# ui/decode.py, lane 09
class Decoder:
    def feed(self, data: bytes) -> list[InputEvent]: ...
    def flush(self) -> list[InputEvent]: ...      # Called when nothing came for 25 ms: a lone Esc is Esc.

# ui/term.py, lane 08
def open_terminal(theme: Theme) -> Terminal: ...  # BrainError "terminal" when there is none to use.

# ui/editor.py, lane 10
class Editor:
    text: str
    cursor: int
    def key(self, event: InputEvent) -> bool: ... # False when the key is not an editing key.
    def set(self, text: str) -> None: ...
    def insert(self, text: str) -> None: ...
    def take(self) -> str: ...                    # Empties it, adds it to history, gives back the text.
    def layout(self, width: int) -> tuple[list[str], int, int]: ...   # Rows, cursor row, cursor column.
    def word_at(self) -> tuple[int, str]: ...     # Where the word under the cursor starts, and the word.

# ui/fuzzy.py, lane 19
def rank(query: str, items: Sequence[T], key: Callable[[T], str]) -> list[tuple[T, list[int]]]: ...

# ui/keymap.py, lane 21
class Keymap:
    def action(self, key: Key, screen: str) -> str: ...   # "" when unbound.
    def label(self, action: str) -> str: ...              # "ctrl+g", as this system writes it.

# prompt.py, lane 03
def build(thread, workspace, steps, limit) -> Prompt: ... # Prompt.text, Prompt.left_out (messages), Prompt.used

# loader.py, lane 01
def commands() -> dict[str, Command]: ...
def slashes() -> dict[str, Slash]: ...
def screens() -> dict[str, type[Screen]]: ...
def tools() -> dict[str, Tool]: ...
def settings() -> dict[str, Setting]: ...
def broken() -> dict[str, str]: ...               # Module name to what went wrong.
```

Until an owner lands, build against a small fake of the same shape in your own test file.

---

## 7. Behaviour everyone shares

### 7.1 Commands

| Command | What it does | Lane |
|---|---|---|
| `brain` | open the screen | 13, 27 |
| `brain -C DIR` | open it with a folder | 13, 27 |
| `brain ask [WORDS]` | one answer on stdout | 22 |
| `brain chat` | a line-by-line chat with no screen control | 23 |
| `brain login`, `logout`, `status` | sign-in | 07 |
| `brain threads`, `show`, `search`, `export`, `rename`, `fork`, `rm`, `resume` | threads | 24 |
| `brain undo` | take back the last file changes in a folder | 04 |
| `brain config [get, set, list, path, edit]` | settings and where each came from | 06 |
| `brain completion SHELL` | bash, zsh, fish, powershell | 25 |
| `brain update`, `brain uninstall` | from the published build | 15 |
| `brain doctor` | what is wrong and how to fix it | 26 |

Flags every command takes: `-h --help`, `-q --quiet`, `--no-color`, `--debug`, `--no-input`.
Flags that mean the same wherever they appear: `-C --folder`, `--json`, `-y --yes`, `-n --limit`,
`-o --output`, `-t --thread`, `-c --continue`. `-` as a file name is stdin or stdout.

Every 0.3.1 command line keeps working. Lane 22 and lane 24 test the old ones as written.

### 7.2 Exit codes

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | it failed: the hub, the network, a file |
| 2 | asked wrongly: bad flag, nothing to ask, too long, no such thread |
| 3 | not signed in |
| 4 | refused: a change was not allowed, or the person said no |
| 130 | stopped with Ctrl-C |

0.3.1 gives 1 where 4 now goes. That is the one change scripts can notice; it goes in the notes.

### 7.3 Words for failures

One sentence for what happened, then what to do. No codes, no blame, no "oops".

| Code | Message | Hint |
|---|---|---|
| `signed_out` | Not signed in. | brain login |
| `offline` | Could not reach the hub. | Check your connection. |
| `timeout` | Brain took longer than 150 seconds. | Try again, or ask for less at once. |
| `busy` | Brain is busy. | Try again in a moment. |
| `down` | Brain is down right now. | brain status |
| `too_long` | That is 9,120 characters. Brain takes 7,800 here. | Send a file with -f, or a part of it. |
| `steps` | Brain used 12 steps without an answer. | Try a narrower question. |
| `protocol` | The hub sent an answer this version cannot read. | brain update |

On stderr as `brain: <message> <hint>`. With `--json`, stdout also gets
`{"type":"error","code":"busy","message":"...","hint":"...","retry":true}`.

### 7.4 JSON events

`brain ask --json` prints one object, as 0.3.1 does: `thread`, `text`, `steps`, and now `changes`,
`seconds`. `brain ask --events` prints one object per line as it happens:

```json
{"type":"start","thread":"20261231-051255","folder":"/home/you/site"}
{"type":"text","text":"The bug is"}
{"type":"step","text":"read app.py","failed":false}
{"type":"change","path":"app.py","written":true,"added":1,"removed":1}
{"type":"status","text":"queued"}
{"type":"done","text":"The bug is ...","seconds":7.2,"output_id":"out_1"}
```

A reader must ignore types and fields it does not know. We never remove one.

### 7.5 Keys

Defaults. Lane 21 makes them settings. A key means the same on every screen that has it.

| Key | Does |
|---|---|
| enter | send, open, accept |
| shift+enter, alt+enter, ctrl+j, or `\` then enter | new line |
| esc | close what is on top; stop an answer; else home |
| esc esc | on an empty draft: go back to an earlier message; with text: clear it into history |
| ctrl+c | stop an answer; else clear the draft; else a second press within 2 seconds quits |
| ctrl+d | quit on an empty draft, delete forward otherwise |
| up, down | move in the draft; at its edge walk history; in a list move |
| pageup, pagedown, wheel | scroll the chat |
| home, end | ends of the line in a draft; top and bottom of the chat when it is empty |
| ctrl+r | search what you sent before |
| ctrl+t | threads |
| ctrl+n | new thread |
| ctrl+o | fold or unfold steps |
| ctrl+p | palette: every command, by name |
| ctrl+g | open the draft in `$EDITOR` |
| ctrl+s | put the draft aside, or bring it back |
| ctrl+l | redraw |
| ctrl+a e b f k u w y _ | the usual line editing |
| tab | complete `/`, `@` and paths |
| shift+tab | switch how changes are allowed |
| f1, or `?` on an empty draft | help |

`^R` was threads and `^P` was folders in 0.3.1. For one version the first press of either shows a
line saying where the old one went.

### 7.6 What a line in the draft can start with

- `/name words` runs a slash command. `//` sends a line that starts with a slash.
- `!command` runs a command on this computer as the person, shows it, and adds the command and its
  output to the chat for Brain to read. Never started by Brain. Asks once per thread the first time.
- `@path` or `@path#20-45` anywhere attaches that file or those lines.

### 7.7 File steps, as Brain is told them

```
TOOL list path
TOOL read path
TOOL read path#120-240
TOOL search words
TOOL replace path          then <<<OLD>>> ... <<<NEW>>> ... <<<END>>>
TOOL write path            then <<<FILE>>> ... <<<END>>>
```

- `edit` stays as another name for `write`.
- `replace` needs its old text exactly once in the file. The answer to a miss says how many it found
  and shows the closest lines.
- `write` on an existing file is allowed only when this turn has read the whole of it.
- Several `TOOL` lines in one reply run in order, reads first; a change ends the batch.
- 12 steps a turn. Two refusals of the same change end the turn.

### 7.8 On disk

App home: `$BRAIN_HOME`, else `~/.config/brain` where it already exists, else the system's own place
(`$XDG_CONFIG_HOME/brain`, `~/Library/Application Support/brain`, `%APPDATA%\brain`).

```
config.toml          settings; the person's file, comments kept
cli-device.json      the sign-in; 0600
logs/<id>.jsonl      one thread each
seeds/*.md           what Brain is told first; kept from 0.3.1
history              what was sent, newest last, 2,000 lines
drafts/<id>          an unsent draft, removed when sent
journal/             file changes that can be taken back
reports/             crash reports, 10 kept
```

A thread is JSON lines. 0.3.1 wrote `{"role":"you","text":"..."}` with roles `you brain seed folder`,
and 0.1.0 also wrote `grok` for `brain`. New lines add `"at"`, and roles `note title fork`.
A reader skips a line it cannot parse and keeps going. 0.3.1 must still open a thread that a newer
version wrote.

Ids are `YYYYMMDD-HHMMSS`, with `-2`, `-3` when taken.

### 7.9 On the wire

Chat, as today: `POST <hub>/mcp`, `Authorization: Bearer <key>`, a JSON-RPC `tools/call` of `chat` with
`{"prompt": "..."}`. The result's first text item is JSON with `text` and `output_id`.

Streaming, new:

- The client sends `Accept: application/json, text/event-stream` and `params._meta.progressToken`.
- The hub may answer with `application/json` exactly as before. The client must take either.
- Or with `text/event-stream`: `notifications/progress` messages carrying the same token, then the
  JSON-RPC response, the same body as before, then the end of the stream.
- `progress` is the number of characters sent so far and only grows. `message` is the new piece.
- `progress` 0 means `message` is a status for the person, such as a place in the queue. It is not
  part of the answer.
- The pieces joined are the final `text`. If they differ, the final text wins and is shown.
- Lines that start with a colon keep the connection alive and mean nothing.
- Closing the connection stops the work on the server.
- 30 seconds with no byte at all, after the first, is a dead connection. Without streaming the limit
  stays 150 seconds for the whole answer.
- 0.3.1 sends no `MCP-Protocol-Version` and the hub answers it. Don't add the header until the hub's
  version is known; the 2026-07-28 rules make a wrong one an error.

The prompt's limit is `maxLength` of `prompt` in the `chat` tool's schema, from `tools/list`, asked once
and kept for a day. 8,000 when that fails.

Sign-in, as today: `POST /api/cli/device`, `/poll`, `/key`, `/use` on the account site.

Sign-out, new: `POST /api/cli/device/revoke` with the key as bearer and no body.
200 `{"revoked": true}`; 401 means it was already dead, which counts as cancelled; 404 means the
server does not have it yet, which is `not_supported`; anything else, or silence for 5 seconds, is
`not_cancelled`. The local key goes in every case.

### 7.10 Settings

| Key | Default | From | Lane |
|---|---|---|---|
| `hub.url` | the public hub | user file, `BRAIN_HUB` | 02 |
| `hub.stream` | true | user file | 02 |
| `hub.timeout` | 150 | user file, `--timeout` | 02 |
| `account.url` | the public site | `BRAIN_ACCOUNT_ORIGIN` | 07 |
| `screen.theme` | auto | user file, `BRAIN_THEME` | 12 |
| `screen.art` | true | user file, `--no-art` | 18 |
| `screen.motion` | true | user file, `BRAIN_NO_MOTION` | 18 |
| `screen.wheel` | false | user file | 08 |
| `screen.fold_steps` | true | user file | 17 |
| `chat.notify` | 20 | user file; seconds before a finished answer rings, 0 is never | 16 |
| `chat.save` | true | user file, `--no-save` | 05 |
| `changes.mode` | ask | user file, `--write`, `--read-only` | 20 |
| `projects.dir` | none | user file | 19 |
| `projects.open` | brain | user file; `grok` starts Grok there instead, as 0.1.0 did | 19 |
| `keys.<action>` | section 7.5 | user file | 21 |
| `templates.<name>` | none | user or project file | 22 |

`hub.url` and `account.url` must be https, except on this computer. A project's `.brain.toml` may set
only what is marked `project=True`; never where the key goes, and never how changes are allowed.

### 7.11 What it says about itself

Sentence case. Short words. "folder", not "workspace"; "thread", not "session"; "sign in", not
"authenticate"; "change", not "diff". No emoji, no exclamation marks. Times as the person's clock.

---

## 8. Build rules

- Straight to `master`. No branches. Before a push: `git pull --rebase`, then the whole test suite.
- A lane touches the files it owns and nothing else. `README.md` belongs to lane 25.
- Small commits that each pass. The message says what a person will notice.
- Standard library only. `pyte` and `pywinpty` in tests are the exception.
- Python 3.11 is the oldest. No syntax newer than that.
- Tests run on Linux, macOS and Windows on every push. A test that cannot run somewhere is skipped
  there with a reason, and the lane's proof says so.
- `python -B -m unittest discover -s tests`. No test sleeps when it can wait for something. A lane's
  tests take under 20 seconds together.
- No test talks to the real hub or the real account site.
- The repo is public. No keys, no private addresses, nothing about anyone's machines or network, in
  code, tests, commit messages or this plan.
- Type hints on everything another part can call. Comments say why, not what.
- Proof when finished: the command that was run, what was expected, what came back. Something that
  was not run says NOT_RUN.
- If `master` is red after your push, that is the next thing you fix.

---

## 9. Lanes, wave 1

Sixteen lanes, all side by side, all from what is on `master` now.

### 01 Core: launcher, commands, console, loader

**Goal.** `brain` runs from the package, new parts appear by dropping a file in, and nothing that
works today breaks on the way.

**Facts**
- Section 5 is the contract for the loader. `pkgutil.iter_modules` also sees inside a zip.
- The way across: `legacy.py` is 0.3.1's `brain` moved whole. `cli.py` runs a new command when its
  module exists and hands the command line to `legacy.main` when it does not. So every lane can
  land alone, in any order.
- `brain` at the root stays a file people can run from a clone, and the installers copy it. They
  need the package beside it now; lane 15 replaces both installers later, so change only what
  keeps them working.
- Startup time goes to imports. `--help` and `--version` must not import the network, the screen or
  every command's own needs.
- Windows calls its null device a terminal. A question there gets end-of-file, not an answer.
- `brain ask` in a script can have a stdin that is open and silent. 0.3.1 waits 3 seconds for the
  first byte when there are already words to ask.
- `Console.status` is the live seconds counter 0.3.1 draws on stderr.

**Owns.** `brain`, `brain_cli/__init__.py`, `__main__.py`, `cli.py`, `console.py`, `loader.py`,
`legacy.py`, `.github/workflows/test.yml`, `tests/test_cli.py`, and the present tests.

**Proof**
1. All tests on `master` today pass against the moved code, unchanged.
2. A file dropped into `commands/` shows in `--help` and runs; removing it brings the old one back.
3. A plug-in that raises on import is skipped, listed by `loader.broken()`, and `brain --help` works.
4. The same from a zip built with `python -m zipapp`.
5. `brain --version` under 100 ms, measured in the test run on Linux.
6. An unknown command names the closest real one and exits 2.
7. Ctrl-C in any command exits 130 with no traceback. A closed pipe is quiet.

### 02 Hub client

**Goal.** The answer reaches the caller piece by piece when the hub streams, and whole when it doesn't.

**Facts**
- Section 7.9 is the whole protocol. Today's hub sends one JSON body; that must keep working forever.
- `http.client` gives a socket that another thread can close, which is how a cancel lands at once.
  `urllib` hides it.
- Proxies set in the environment must work, as they do now through `urllib`. So must a custom
  certificate bundle in `SSL_CERT_FILE`.
- Redirects are refused, so the key never follows one to another site. Keep that.
- One connection can serve a whole turn. A new TLS handshake for each file step is wasted time.
- `BrainError` codes and words: section 7.3. The key is never in an error, a log or an exception.

**Owns.** `brain_cli/hub/`, `tests/hub.py`, `tests/test_hub.py`. Lanes that need a new route in the
stand-in add it in their own test through `Hub.routes`, a dict from path to a function; add that first.

**Proof**
1. Pieces arrive in order and join to the final text, with the bytes split at every possible place,
   inside a wide character too.
2. Plain JSON, streamed, status lines, keep-alive lines, `\r\n` and `\n` framing.
3. Cancel closes the connection within 200 ms while the server is silent, and the stand-in sees it.
4. Every failure in 7.3 comes from its cause: refused, name not found, bad certificate, 401, 403,
   429, 500, 502, 503, 504, half a body, HTML, a JSON-RPC error, a tool error.
5. A stream that goes quiet for 30 seconds ends as `timeout`, with a fake clock.
6. A cut stream after some text raises, and never passes the part off as the whole.
7. `prompt_limit()` reads the schema once, keeps it a day, and gives 8,000 when the hub says nothing.

### 03 Turns and prompts

**Goal.** One question in, a stream of events out, with the most useful 8,000 characters each time.

**Facts**
- `Turns.run` in the contracts is the shape. It is the only place that knows about `TOOL` lines.
- 0.3.1's `brain_prompt`, `tool_line` and `ask_density` hold what the real Brain taught us; section 4
  lists it. Carry those cases over as tests.
- What goes in, in order of worth: the seed, the project's notes, the latest message whole, attached
  files, this turn's steps with the newest whole, earlier messages newest first, the file list.
- When something is left out, `Prompt.left_out` says how many messages. A `PromptEvent` before each call
  carries it to the screen.
- A `note` message, such as the output of a `!` command, is given to Brain as something the person showed it.
- Project notes: `BRAIN.md` in the open folder, 1,200 characters at most, shown to the person the
  first time a folder with one is opened. It is text from a folder, so it informs Brain and
  changes no setting.
- Text that turns out to be talk before a `TOOL` line is followed by `ResetEvent`. A stream must
  never show a raw `TOOL` line or file body to the person, not even for a moment.
- Several `TOOL` lines in one reply run as section 7.7 says. That alone saves most of the wait.

**Owns.** `brain_cli/turns.py`, `prompt.py`, `notes.py`, `tests/test_turns.py`, `tests/test_prompt.py`.

**Proof**
1. For a hundred random threads and limits, the prompt is never over the limit and always holds the
   latest message whole, or raises `too_long` with the number that would fit.
2. A `TOOL` line split anywhere across pieces never appears in a `TextEvent`.
3. Every case in "Learned from the real Brain" in section 4.
4. Exactly one `DoneEvent` or `FailedEvent`, whatever the backend, a tool or the approval does.
5. Three reads in one reply cost one call, not three.
6. Cancel between any two events stops the turn and nothing more is written.
7. A key that shows up in a reply is removed.

### 04 The folder and file steps

**Goal.** Brain can work in real projects with real files, and nothing it does cannot be taken back.

**Facts**
- `Workspace`, `Tool`, `Change` in the contracts; the steps in section 7.7.
- 0.3.1 has the rules for what is off limits: outside the folder, through a link that leads outside,
  hidden files, the app home. Keep every one. Add: device files, sockets, files that are not text.
- `.gitignore` decides what is listed and searched, nested ones too. Without git installed.
- Line ends and a missing last newline are kept as the file had them. So is its mode.
- A write is atomic: a new file beside it, then a rename. A folder that is a link target, a full disk
  and a read-only file all end in a plain sentence with the old file untouched.
- The journal lets `undo` take back a turn after a restart. It refuses when the file changed since,
  and says which one. `redo` puts it back, until the next change.
- `list` should help Brain choose: sizes, and folders with a count. 40 names is too few for a real
  project; the prompt is small, so make each character count.

**Owns.** `brain_cli/workspace.py`, `ignore.py`, `journal.py`, `tools/`, `commands/undo.py`,
`tests/test_workspace.py`, `tests/test_tools.py`.

**Proof**
1. A list of escapes, all refused: `..`, absolute, links in and out, a link swapped in between the
   check and the write, Windows drive letters, `C:x`, UNC paths, reserved names, trailing dots,
   different case on a file system that ignores it.
2. A 5,000 line file: read a range, replace one line in the middle, the rest is byte for byte the same.
3. `replace` with no match and with two matches changes nothing and tells Brain enough to fix it.
4. Kill the process at any point of a write: the file is the old one or the new one.
5. `undo` after a restart gives back the exact bytes; a second `undo` goes one turn further, and
   `redo` walks forward again.
6. `.gitignore` answers match `git check-ignore` on a prepared tree of 200 paths.
7. Listing a tree of 50,000 files takes under a second and stops at the cap.

### 05 The thread store

**Goal.** Threads never get lost, open at once, and can be found again.

**Facts**
- The file format in section 7.8, both ways with 0.3.1.
- 0.3.1 opens every file to list the titles. Fine at 40, not at 4,000. An index is a cache: delete
  it and nothing is lost.
- Two `brain`s may write to one thread. Appending one line with `O_APPEND` is safe on a local disk;
  Windows needs a lock.
- Files are 0600 and the folder 0700. Keep that.
- 0.3.1 saves the whole seed text at the top of each thread. Stop; keep reading old ones.
- Search looks in what was said, not only titles, and gives the line it found.

**Owns.** `brain_cli/store.py`, `tests/test_store.py`.

**Proof**
1. Threads written by 0.1.0, 0.3.1 and this version all load; 0.3.1's reader loads the new ones.
2. Five processes append 200 messages each to one thread: 1,000 whole lines.
3. A file cut in the middle of a line, a file of zeros, an empty file, one with a bad line: the rest loads.
4. 5,000 threads: list under 50 ms with the index, under 2 s without it. A thread of 10,000 messages
   loads under 300 ms.
5. The index deleted, stale or full of rubbish: the same answers.
6. Fork, rename and delete survive a restart. Delete leaves nothing of the thread behind.
7. A full disk raises `storage` and the thread in memory is still whole.

### 06 Settings and paths

**Goal.** One place for every setting, and `brain config` shows where each came from.

**Facts**
- Order: flag, environment, project file, user file, default. Section 7.10 has the table and what a
  project may not set.
- `tomllib` reads TOML; nothing in the standard library writes it. `set` changes one line of the
  person's file and keeps their comments, order and unknown keys.
- 0.3.1 reads `[mcp] url`, `[projects] dir`, `[projects] open`, `[screen] art`. Keep the old names working.
- App home rules are in 7.8. Someone with `~/.config/brain` on a Mac keeps it.
- An unknown key gets a warning that names the closest real one, once, and is otherwise left alone.

**Owns.** `brain_cli/settings.py`, `paths.py`, `commands/config.py`, `tests/test_settings.py`.

**Proof**
1. Each of the five sources wins over the ones under it, and `origin` names it.
2. `set` on a file with comments and odd spacing changes one line. Then `get` agrees, and `tomllib` reads it.
3. A project file that sets `hub.url` or `changes.mode` is ignored, with a line that says so.
4. A broken file: one sentence with the line number, exit 1, and the file is not touched.
5. The right app home on each system, with and without an old one.
6. `config list --json` has key, value, origin, default and help for every setting.

### 07 Sign-in

**Goal.** Signing in takes one glance, and signing out means out.

**Facts**
- The wire is in 7.9. The 8-digit flow is the main one; a key from stdin is the other.
- RFC 8628: poll no faster than told, 5 seconds when not told, 5 more on `slow_down`, back off on a
  timeout. 0.3.1 uses 2 seconds and never slows down.
- The device key matches `dcli_` and 43 characters. A key unused for 7 days needs a new sign-in.
- 0.3.0 fixed a race where reading the file while it was being written signed people out. The file is
  swapped in whole now, and Windows can refuse a read for a moment during the swap. Keep both tests.
- File permissions mean little on Windows. `CryptProtectData` through `ctypes` ties the file to the
  person's account. Elsewhere 0600 is enough.
- Offer to open the page in a browser when there is one here; never over ssh.
- Say how many minutes the code has left.
- `status` says what is wrong in words: signed out, expired, no network, account site down, hub down.

**Owns.** `brain_cli/auth.py`, `keystore.py`, `commands/login.py`, `logout.py`, `status.py`, `tests/test_auth.py`.

**Proof**
1. Approved, expired, used, slowed down, network lost and back, cancelled with Ctrl-C, on a fake clock.
2. The five answers to a revoke in 7.9 each give the right `SignOut` and the right sentence.
   "Signed out here. The key could not be cancelled on the server." when it wasn't.
3. Twenty processes using the key while it is renewed: none is signed out.
4. A key file from 0.3.1 still works, on Windows too, and is protected after the first use.
5. The key never appears in output, `--debug`, a crash report or an exception's text.
6. `logout` with no network finishes in under 6 seconds.

### 08 The terminal: output

**Goal.** Draw a full screen without `curses`, on every system, with no flicker, and always give the
terminal back clean.

**Facts**
- `curses` is why Windows needs a package, cannot paste, and runs out of colours. Everything we need
  is escape codes that Windows 10 and later also understand once `ENABLE_VIRTUAL_TERMINAL_PROCESSING`
  and `ENABLE_VIRTUAL_TERMINAL_INPUT` are set through `ctypes`.
- `Canvas` in, the smallest set of codes out: compare with the last grid, write once per frame.
- Wrap each frame in synchronized output, `CSI ? 2026 h` and `l`. Terminals without it ignore it.
- Use the other screen, bracketed paste, and hide the cursor except where `Canvas.cursor` says. Put
  back every one of them on exit, on a crash, on SIGTERM and SIGHUP, and around Ctrl-Z.
- Colours: 24 bit, 256, 16 or none, from `COLORTERM`, `TERM` and `NO_COLOR`.
- Links are OSC 8. Only http and https, and only text that `clean` has passed.
- `TERM=dumb`, no terminal, or a console too old: `BrainError("terminal")` that suggests `brain chat`.
- In raw mode Ctrl-C is a key. In 0.3.0 one press on Windows both was a key and stopped the program.

**Owns.** `brain_cli/ui/term.py`, `term_posix.py`, `term_windows.py`, `tests/test_term.py`.

**Proof**
1. Random pairs of canvases: painting the second over the first, read back through `pyte`, gives the
   second exactly. Wide and combining characters included.
2. One changed character on a 200 by 60 screen writes under 60 bytes.
3. After a normal end, an exception, SIGTERM, SIGHUP and a kill of the drawing thread, the settings
   and modes are as they were. After SIGKILL, `brain doctor` can restore them.
4. Ctrl-Z and `fg` come back to a whole screen.
5. A resize is one event with the new size, also on Windows, tested through ConPTY.
6. Text from a reply cannot send a code of its own.
7. A frame at 200 by 60 is computed in under 8 ms.

### 09 The terminal: input

**Goal.** Every key and every paste arrives as what the person did, on every terminal.

**Facts**
- `Decoder` takes bytes and gives `Key`, `Paste`, `Scroll`. No terminal in it, so all of it can be
  tested as a table.
- Arrow keys come as `ESC [ A` or `ESC O A` depending on a mode that not every terminal obeys. Alt is
  `ESC` first. Modifiers are `ESC [ 1 ; 5 A`. Home and End have four spellings.
- Shift+Enter only exists with the newer keyboard protocols: kitty's `CSI u` and xterm's
  `modifyOtherKeys`. Ask for them; work without them.
- A paste sits between `ESC [ 200 ~` and `ESC [ 201 ~`. It can be megabytes, arrive in many pieces and
  contain escape codes. Its text goes through `clean`.
- Without bracketed paste, many keys at once with a line break in the middle is a paste. That is
  0.3.1's rule for Windows, and only a fallback.
- A lone Esc and the start of a sequence look the same until 25 ms pass. Over slow ssh a sequence can
  be split; prefer a late Esc to a wrong one.

**Owns.** `brain_cli/ui/decode.py`, `tests/test_decode.py`.

**Proof**
1. A table of at least 150 sequences from xterm, kitty, iTerm2, Terminal.app, Windows Terminal, GNOME
   Terminal, tmux and screen, each decoded whole and split at every byte.
2. A 5 MB paste in 4 KB pieces in under a second, one event, control characters gone.
3. Random bytes for a million steps: no exception, and a plain `a` afterwards is still `a`.
4. An unknown sequence is dropped whole; none of it is typed into the draft.
5. UTF-8 split anywhere, and bad UTF-8.

### 10 The editor

**Goal.** Typing feels like the shell, only with more than one line.

**Facts**
- `Editor` in section 6 is pure: events in, text and cursor out.
- The editing keys of section 7.5. Cut text goes to one place that Ctrl-Y puts back, and Alt-Y goes further.
- The cursor moves by what people see as one character: a flag, a family emoji, an accent made of two.
- Up and Down move by rows as they look on screen, keep the column, and at the edge walk history. A
  draft under way comes back when Down passes the newest.
- History is one file shared by all runs, appended to, with repeats folded. A line that starts with a
  space is not kept. It holds what people typed, so 0600.
- Ctrl-R searches as you type, newest first, and Esc puts everything back.
- A long paste shows as `[pasted 214 lines]` and is sent whole. Backspace removes it as one.
- An unsent draft survives a crash.

**Owns.** `brain_cli/ui/editor.py`, `ui/history.py`, `tests/test_editor.py`.

**Proof**
1. Every key in 7.5 that edits, at the start, middle and end, with one line, three and none.
2. Random edits then undo all the way gives the first text; redo gives the last.
3. `layout` never splits a wide character, and the cursor is on the character it is on in `text`.
4. Two editors adding to history at once lose nothing.
5. A 1 MB draft: one key in under 5 ms.
6. Killed in the middle of typing, the draft is offered back.

### 11 Showing answers

**Goal.** An answer reads well while it is still arriving.

**Facts**
- `Markdown` in section 6. It is fed pieces and asked for lines on every frame, so only the last block
  may change; everything above it is final and kept.
- What Brain writes: paragraphs, headings, lists in lists, numbered lists, bold, italic, code, fences
  with a language, tables, quotes, links, rules. Not HTML.
- A fence that is not closed yet is already code. A `**` that is not closed yet is just two stars.
- Code keeps its spaces, never wraps at words, and copies back exactly. Long lines are cut into rows
  with a mark, not lost.
- Tables fit the width: shrink the widest column, and below 40 columns turn each row into lines.
- Colour in code is a small tokenizer per language: strings, comments, numbers, keywords. Python,
  JavaScript and TypeScript, shell, JSON, YAML, TOML, HTML, CSS, SQL, Go, Rust, C, diff. Wrong is
  worse than plain, so anything unsure is plain.

**Owns.** `brain_cli/render/markdown.py`, `highlight.py`, `wrap.py`, `tests/test_render.py`.

**Proof**
1. Thirty saved answers: fed whole, by character and in random pieces, the last lines are the same.
2. No line is wider than asked, at every width from 10 to 200, with wide characters.
3. Lines above the last block never change once shown.
4. 200 KB of answer fed in 20 character pieces, with `lines()` after each, under 2 seconds in all.
5. Joining the code spans of a fence gives back the code exactly.
6. Broken Markdown of every kind still shows every word.

### 12 Colour

**Goal.** It looks right on a dark window, a light one, and with no colour at all.

**Facts**
- `Theme` and `ansi` in section 6. Everything else speaks in roles.
- The look now is electric blue and gold on dark, and it is the product's face. `dark` keeps it.
- 0.3.1's hints were unreadable until 0.2.0 because they were pure blue on black. Every text role is
  at least 4.5 to 1 against its background, in every theme, checked by a test.
- `auto` asks the terminal with OSC 11 and waits 100 ms at most, then looks at `COLORFGBG`, then dark.
- Themes: `dark`, `light`, `contrast`, `mono`. Meaning never rests on colour alone: an added line has
  a plus, an error says so.
- `NO_COLOR`, `--no-color`, `FORCE_COLOR`, `TERM=dumb`, and output that is not a terminal.

**Owns.** `brain_cli/ui/theme.py`, `render/ansi.py`, `tests/test_theme.py`.

**Proof**
1. Contrast of every role in every theme.
2. 24 bit, 256 and 16 colours pick the nearest, and the roles stay apart from each other in 16.
3. The order the switches win in, as a table.
4. An answer to OSC 11 that is late, cut or never comes does not end up in the draft.

### 13 The app

**Goal.** One loop that every screen lives in, which never blocks and never drops anything.

**Facts**
- `App` and `Screen` in the contracts. Screens are a stack; the top one draws and gets keys first.
- Redraw when something changed, not on a clock. `tick` is for the few things that move.
- A turn runs on its own thread and posts events. Text can come faster than frames; draw at most 60
  times a second and join what came between.
- `App.live` is the turn as a screen draws it. When the turn ends its steps go into the thread in memory,
  so they can still be unfolded, and only the answer goes on disk.
- A change to approve: `settled(app.mode)` first. When it says nothing, push the screen `approve` with
  `change=`, and wait for `App.answer`. A stopped turn answers no.
- Messages sent during a turn wait in line. They can be seen, taken back with Up, and go one at a time.
- Quitting during a turn stops it and keeps what was already said, marked as stopped.
- A screen that raises is popped, a report is written, and the app goes on.
- What was on screen and unsent when the process dies is there next time.

**Owns.** `brain_cli/app.py`, `tests/test_app.py`.

**Proof** with `FakeTerminal`, no real terminal:
1. Push, pop and replace; a key the top screen does not want reaches the app's own.
2. A backend that blocks for a minute: keys are answered in under 50 ms all the while.
3. 100,000 pieces of text in a second: the screen shows the end, memory stays flat, no event is lost.
4. Three messages queued, one taken back, two sent, in order.
5. Ctrl-C and Esc do what 7.5 says in each state, as a table.
6. A screen that raises in `draw`, `key` and `tick`.
7. Killed at any moment, the thread on disk is whole.

### 14 The server side

Tracked on the board, not here. What the client may rely on is in 7.9.

### 15 Installing and updating

**Goal.** One line to install, one to update, one to remove, on three systems.

**Facts**
- Standard library only means the whole thing is one zip archive that Python runs: `python -m zipapp`.
  No unpacking, no environment.
- Linux and macOS: a script fetched from the repo's releases, which checks for Python 3.11, checks the
  SHA-256, puts one file in `~/.local/bin` and says when that is not on the path. Windows: the same in
  PowerShell, with `brain.cmd`. Both also work from a clone, as now.
- Also `pyproject.toml`, so `pipx install git+https://github.com/DensitySystems/brain` and
  `uv tool install` work. Nothing is published to PyPI; that needs an account and is not ours to open.
- A release is made by a workflow when a tag `v*` is pushed: test, build, checksums, notes from the
  commits. Lane 27 pushes the first tag, not this one.
- `update` looks at the latest release, says what is new, checks the sum, swaps the file, and keeps the
  old one for `--rollback`. Installed with pipx or uv, it says which command to use instead.
- It never looks for updates by itself.
- Windows can't replace a file that is in use. Rename it first.
- The version lives in `brain_cli/__init__.py` and nowhere else.

**Owns.** `pyproject.toml`, `install/`, `.github/workflows/release.yml`, `commands/update.py`,
`commands/uninstall.py`, `tests/test_install.py`.

**Proof**
1. In clean containers of Debian, Fedora and Alpine, on macOS and on Windows runners: install, run,
   update from a stand-in release, roll back, uninstall, and nothing is left but the app home.
2. A wrong checksum, half a download, no network, no Python, Python 3.10: one sentence, nothing changed.
3. The archive built twice from one commit is the same, byte for byte.
4. A home folder with spaces and an apostrophe.
5. Uninstall asks about threads and the sign-in, and keeps them unless told.

### 16 Things on this computer

**Goal.** The clipboard, an editor, a bell and a command, each behind one small function.

**Facts**
- `clipboard.copy(text, term)`: the system's own tool when there is one here (`pbcopy`, `wl-copy`,
  `xclip`, `clip.exe`, also from WSL), else OSC 52, which works over ssh. Inside tmux and screen OSC 52
  needs wrapping. It says which one it used, so the message is true.
- `editor.edit(text) -> str`: `$VISUAL`, `$EDITOR`, then `nano` or `vi`, `notepad` on Windows. The value may
  have arguments. The file is private and ends in `.md`. Leaving with an error keeps the old text.
- `notify.done(title, term)`: OSC 9, OSC 777 or a bell, only when the answer took longer than
  `chat.notify` and the window is not in front, where the terminal can tell us.
- `shell.run(command, cwd, on_output, cancel) -> int`: the person's `!` command, in their shell, output as
  it comes, 30,000 characters kept from the start and the end, stopped with its children.
- `browser.open(url)`: https only, never over ssh, never a text browser.

**Owns.** `brain_cli/local/`, `tests/test_local.py`.

**Proof**
1. Each with a fake tool on the path that records what it got: exact text, wide characters, 1 MB.
2. No tool at all, over ssh, inside tmux.
3. An editor that fails, one that is missing, one with arguments and spaces in its path.
4. A command that forks and ignores Ctrl-C is gone within 2 seconds of a cancel, its children too.
5. No text from Brain can reach `shell.run`: the only caller is a key press, and a test holds that.

---

## 10. Lanes, wave 2

Ten lanes, side by side with each other. Each builds against the fakes from the first minute, and is
finished once the lanes it names have landed and its proof passes against the real parts.

A screen draws the whole canvas it is given, does nothing slow, and asks for slow work through
`App.call`. Every screen lane proves the same four things besides its own list:

- It draws at 24 by 80, 15 by 40 and 60 by 200, with nothing cut in the middle of a word it needs.
  Under 15 by 40 the app says the window is too small, and keeps the draft.
- It draws the same with `mono` as with `dark`: no meaning is lost.
- Its bottom line names the keys that work right now, and only those.
- A saved picture of each state in `tests/golden/<screen>/`, as text, compared on every push.

### 17 The chat screen

**Goal.** The place people spend their day. The answer appears as it is written, and nothing on the
screen jumps.

**Needs.** 08, 09, 10, 11, 12, 13. Better with 16 and 19.

**Facts**
- It draws from `App.thread`, `App.live`, `App.queue`, `App.draft`, `App.mode` and `App.message`, and
  keeps no copy of any of them.
- From the top: one line with the thread's title and folder, the chat, the queue, the draft, one line
  of keys. The draft grows to a third of the screen, then scrolls inside itself.
- Before the first word arrives: what is happening and for how long. "reading app.py, 6 s". After it:
  the text itself, and the seconds stay on the bottom line.
- Someone who has scrolled up stays where they are while text arrives, and a line says there is more
  below. At the bottom, it follows.
- Steps of a turn fold to one line, "3 steps, 1 change". Ctrl-O opens all of them or closes all of them.
- `PromptEvent.left_out` over zero: one dim line where the cut is, "Brain no longer sees what is above".
- An error sits where the answer would be, with its hint, and `r` on an empty draft tries again.
- Queued messages show dim under the chat. Up on an empty draft takes the newest one back.
- Esc twice on an empty draft puts a mark on the last message of the person's. Up and Down move it,
  Enter forks the thread there with that message back in the draft. The old thread stays.
- `@` opens the file list from lane 19 beside the word; `/` the command list; Tab completes both.
- `!` at the start turns the draft's border to another role and says it runs here, on this computer.
- Ctrl-G through `editor.edit` and `Terminal.suspend`.
- Links in an answer are links. Copying with the mouse must work, so the wheel is off by default.

**Settings.** `screen.fold_steps`.

**Owns.** `screens/chat.py`, `screens/_chat_*.py`, `tests/test_chat_screen.py`, `tests/golden/chat/`.

**Proof**
1. A 4,000 word answer in small pieces: every frame shows a beginning of the final picture, and no line
   above the last block moves.
2. Scrolled up during an answer: the lines on screen do not change until End.
3. A `ResetEvent` removes the talk and leaves no trace on the next frame.
4. A thread of 10,000 messages: open under 300 ms, a page up under 16 ms.
5. Each state has a picture: empty, waiting, streaming, steps folded and open, failed, stopped, queued,
   text left out, shell line, go back, too small.
6. Resizing in the middle of an answer keeps the first line on screen where it was, give or take a row.
7. Text from Brain that looks like a key hint, a prompt or a file step is shown as Brain's words.

### 18 Home

**Goal.** The first screen says whose this is in one look, and gets out of the way.

**Needs.** 08, 12, 13.

**Facts**
- Keep what 0.3.1 has: the brain drawn in code, the blue rain, the name fading in, the ring. It is the
  product's face. Lift the drawing from `brain_lines` and what is around it; improve it, don't replace it.
- Typing starts a chat at once, with that key already in the draft. Nothing has to be opened first.
- Under the art: the last three threads, the folder, and whether Brain is there. The sign-in state is
  looked up off the thread and never holds up the first frame.
- Not signed in: the same screen, and Enter signs in, with the code large enough to read from a chair.
- The first time ever: three lines that say what Brain is, what it can do in a folder and what is sent.
- The art moves only while it is seen, stops after 20 seconds without a key, and is off for `mono`,
  over ssh, under 24 by 80, with `BRAIN_NO_MOTION`, or when a frame takes too long.

**Settings.** `screen.art`, `screen.motion`.

**Owns.** `screens/home.py`, `screens/login.py`, `ui/art.py`, `tests/test_home.py`, `tests/golden/home/`.

**Proof**
1. First frame under 150 ms from starting the program, with the hub unreachable.
2. The first key typed is in the draft, also when it is typed before the first frame.
3. Processor time: under 3% of a core with the art moving, under 1% once it stopped.
4. The sign-in screen through code, waiting, approved, expired and no network, on a fake clock.
5. With a fixed seed, frame 0, 30 and 200 are the same on every system.

### 19 Pickers

**Goal.** Any thread, folder or file is a few letters away.

**Needs.** 04, 05, 08, 12, 13.

**Facts**
- One list part, used for threads, folders, files and by the palette of lane 21: type to narrow, the
  letters that matched stand out, Enter takes it, Esc leaves with nothing changed.
- `rank` in section 6. The start of a word and letters side by side count for more; a file's own name
  counts for more than its folders. The same words always give the same order.
- Threads: title, folder, how long ago. A word that is not in a title is looked for in what was said,
  off the thread, and those come under the others. Rename and delete from here; delete asks once.
- Folders: where `brain` was started, then recent ones, then those in `projects.dir`. A typed path works
  too, with Tab.
- Files: from `Workspace.files`. `#20-45` after a name stays as typed.
- `projects.open = "grok"` starts Grok Build in the folder chosen, as 0.1.0 did for everyone. 0.3.1 kept
  it as a setting. It must stay a setting, and `brain` is the default.

**Settings.** `projects.dir`, `projects.open`.

**Owns.** `ui/fuzzy.py`, `ui/listbox.py`, `screens/threads.py`, `screens/folders.py`, `screens/files.py`,
`tests/test_pickers.py`, `tests/golden/pickers/`.

**Proof**
1. A table of 40 searches over a fixed list, with the first result each must give.
2. 50,000 files: a key to a new list in under 30 ms.
3. Search in what was said, over 2,000 threads: typing never waits for it, and an old search never
   overwrites a newer one.
4. Delete, then the same place in the list. Delete of the open thread starts a new one.
5. Names with wide characters, control characters and 300 letters.

### 20 Allowing changes

**Goal.** A person can see exactly what will happen to their file, and decide in one key.

**Needs.** 04, 08, 11, 12, 13.

**Facts**
- `Mode`, `settled` and `Answer` in the contracts. The app decides when to ask; this lane is what the
  person sees and the names of the modes.
- The screen `approve` gets `change=` and calls `App.answer`. Keys: `y` yes, `n` or Esc no, `a` yes to
  all in this thread. Enter does nothing here: people press it without reading.
- The change shows as lines taken out and put in, with three lines around, line numbers, the words that
  changed inside a line marked, and the counts. A new file shows whole. Long ones scroll.
- What cannot be seen is said in words: spaces at a line's end, a changed line ending, a missing last
  newline, characters that hide or turn text around.
- Keys typed before the screen appeared must not answer it. Ignore what comes in the first 300 ms.
- `no` can carry a reason: `n` answers at once; `N` opens one line that goes to Brain with the refusal.
- Shift-Tab goes through ask, write, read-only. The chat's bottom line always says which when it is not `ask`.
- `write` starts from a person's key or flag, never from a file in the folder and never from Brain.
- The text form of a change, for `brain ask`, is the same content through `render/diff.py`.

**Settings.** `changes.mode`.

**Owns.** `render/diff.py`, `screens/approve.py`, `tests/test_approve.py`, `tests/golden/approve/`.

**Proof**
1. For 500 random pairs of texts, applying what `diff.py` shows to the old one gives the new one.
2. A file with every hidden thing in the list: each is named on screen.
3. Keys queued before the screen opens are not an answer.
4. `a` holds for this thread only. A new thread, a fork and a restart ask again.
5. A 20,000 line change opens in under 200 ms.
6. No path from `.brain.toml`, a thread file or a reply leads to `write`. A test for each.

### 21 Slash commands, palette, help and keys

**Goal.** Everything the app can do has a name, a key, and one place to find both.

**Needs.** 04, 05, 06, 13, 16, 19.

**Facts**
- One table of actions: name, help, default key, what it runs. The palette, the help screen, the hints and
  the keymap all read it, so they cannot disagree.
- `/new /threads /open /close /rename /fork /delete /export /copy /undo /redo /retry /status
  /config /theme /login /logout /help /quit`, and `/clear` as another name for `/new`. There is one
  model, so there is no command to choose it.
- `/copy` takes the last answer, `/copy code` the last code block, `/copy 2` the second block from the end.
- `/undo` takes back the last message, its answer, and the file changes of that turn; it says which files.
  When a file has changed since, the message stays too and it says why. `/redo` is the way back.
- A command that is not known is not sent to Brain. It names the closest one.
- `keys.<action>` is a key, a list of keys, or "" for none. A key used twice, or one the terminal can
  never send, is a warning that names both.
- Help shows the keys as this terminal can send them, so shift+enter only where it works.
- The first press of `^P` and `^R` after coming from 0.3.x says where the old one went, once.

**Settings.** `keys.<action>`.

**Owns.** `slash/`, `ui/keymap.py`, `ui/actions.py`, `screens/palette.py`, `screens/help.py`,
`tests/test_slash.py`, `tests/golden/help/`.

**Proof**
1. Every action has a name, a help line, and shows in the palette and in help.
2. Every row of 7.5 is bound, on every screen that has it.
3. `/undo` and `/redo` over three turns, two with file changes, give the same bytes and the same thread.
4. Every slash command run while busy, signed out, without a folder and in an empty thread: a sentence,
   never an exception.
5. A keys table with a clash, an unknown action, a bad key and an empty one.

### 22 `brain ask`

**Goal.** The one people put in scripts. It behaves the same today, tomorrow and in a pipe.

**Needs.** 01, 02, 03, 04, 05.

**Facts**
- Every 0.3.1 form keeps working. 7.4 is the output, 7.2 the exit codes, 7.3 the words.
- The question comes from words, stdin, or both, as now: words first, then what was piped.
- `-f FILE`, more than once, `-f -`, and a line range as in 7.6. A file that does not fit is an error that
  says by how much, never a silent cut.
- `-C DIR` opens a folder. Changes: on a terminal it asks; anywhere else a change is refused and the exit
  code is 4, unless `--write`. `--read-only` never offers one.
- On a terminal the answer comes as it is written, formatted; into a pipe it is the plain text, whole
  words, flushed as it comes. `--raw` is plain on a terminal too.
- `-x` prints only the first code block, `-xl` the last, with nothing around it. No block: exit 1.
- `-T NAME` uses a template from settings, with `{input}` and `{name}` filled from `-p name value`. A
  template from a project file is shown the first time, since it comes from the folder.
- `-c` goes on in the last thread, `-t` in a named one. `--no-save` leaves nothing behind.
- `--timeout SECONDS` covers the whole turn.

**Settings.** `templates.<name>`.

**Owns.** `commands/ask.py`, `commands/_templates.py`, `tests/test_ask.py`.

**Proof**
1. Every `ask` line in 0.3.1's tests, unchanged.
2. stdout holds the answer and nothing else, with every flag, on success and on every failure in 7.3.
3. `--events` read back by a small reader for a turn with steps, a change, a refusal and an error.
4. `brain ask ... | head -1` ends quietly and cancels the call.
5. Ctrl-C at each stage: exit 130, the hub's connection closed, the thread whole.
6. Run from cron, with no terminal, no HOME, and stdin open and silent.
7. The exit code for each row of 7.2.

### 23 `brain chat`

**Goal.** The whole conversation without drawing a screen: for screen readers, dumb terminals and logs.

**Needs.** 01, 03, 04, 05, 21.

**Facts**
- It only ever writes forward. No cursor moves, no colour needed, no spinner. A wait is a word when it
  starts and one more every 15 seconds.
- Who is speaking is said in words at the start of a line: `you:`, `brain:`, `step:`.
- Lines are read with `readline` where Python has it. `"""` on its own starts and ends a longer message.
- The slash commands work, except those that need a screen; those say which command does the same.
- A change to approve is read out as text, then `Write this to app.py? yes, no, all`. Whole words.
- `brain` on a terminal it cannot draw on says so and points here. It does not switch by itself.

**Owns.** `commands/chat.py`, `tests/test_chat_plain.py`.

**Proof**
1. A whole session through a pipe: two questions, a change refused, one allowed, a slash command, the end.
2. The output holds no escape codes with `TERM=dumb`, and no carriage returns ever.
3. Ctrl-C stops an answer and keeps the chat; at the prompt it ends it. End of file ends it with exit 0.
4. A pasted message of several lines between `"""` arrives as one.

### 24 Threads from the command line

**Goal.** Everything someone has said to Brain can be found, kept and thrown away without the screen.

**Needs.** 01, 05.

**Facts**
- `threads show search export rename fork rm resume`, and the 0.3.1 lines as they were.
- `show` and `export` take an id, the start of one, or `last`. A start that fits two names both.
- `search WORDS` prints id, time, title and the line, with the words marked on a terminal.
- `export` writes Markdown, JSON or HTML by `--format` or the name's ending. HTML is one file with no
  outside links and nothing in it that runs.
- `rm` asks on a terminal and needs `--yes` anywhere else. `rm --older-than 30d` lists first.
- `resume` opens the screen in that thread.
- Long output goes through `$PAGER` on a terminal, never in a pipe, and not when it fits.

**Owns.** `commands/threads.py`, `show.py`, `search.py`, `export.py`, `rename.py`, `fork.py`, `rm.py`,
`resume.py`, `brain_cli/export.py`, `tests/test_threads_cmd.py`.

**Proof**
1. Every thread command in 0.3.1's tests, unchanged.
2. JSON export read back gives the same messages. A thread with every kind of Markdown, script tags and
   control characters exports to HTML that runs nothing.
3. `--json` on each that lists, one shape for all of them.
4. `rm` with no terminal and no `--yes`: exit 2, nothing removed. `--older-than` at the exact edge.
5. 5,000 threads: `threads -n 20` under 200 ms with starting up.

### 25 Completion, manual and docs

**Goal.** People find the right flag from the keyboard, and the docs never say something untrue.

**Needs.** 01. The rest as they land.

**Facts**
- Completion is made from the parser, so a new command is in it with no work. Real ones for bash, zsh, fish
  and PowerShell, with help text where the shell shows it. Thread ids, settings keys and folders too.
- A completion must answer in under 150 ms, touch no network, and print nothing on an error.
- `brain help TOPIC` and a man page from the same source.
- `README.md`: what it is in two sentences, one line to install, a picture, then what people do with it.
  Under 200 lines. What is sent where, in plain words. `docs/` for the rest: scripting, keys, settings,
  file steps, trouble.
- Every command in the docs is run by a test. The settings and keys tables are made from the code.
- 0.1.0's README said nothing left the computer, which was not true. Every sentence about privacy is checked
  against what `hub/` and `auth.py` send.
- `CHANGELOG.md` from 0.1.0, written for people.

**Owns.** `commands/completion.py`, `commands/help.py`, `README.md`, `CHANGELOG.md`, `docs/`,
`tests/test_completion.py`, `tests/test_docs.py`.

**Proof**
1. Each shell itself, started in a test, completes commands, flags, thread ids, files with spaces.
2. Every fenced command in the docs runs against the stand-in, or is marked with why it can't.
3. The tables in the docs match the code, or the test fails.
4. No dead links inside the repo.

### 26 When something is wrong

**Goal.** `brain doctor` says what is broken and what to type to fix it. A crash leaves something useful.

**Needs.** 01, 06, 07, 08.

**Facts**
- Checks, each one line, pass, warn or fail, with the fix: Python, version, where it runs from, the path,
  the app home and its rights, settings, plug-ins that did not load, terminal and colours, the network, the
  account site, the hub, the key, damaged threads, the clock.
- `--fix` does what is safe: rights, a stale index, a terminal left in a bad state. It never removes a thread.
- `--json`. Exit 1 when anything failed.
- `--debug` on any command writes to stderr what is sent and how long it took: addresses, sizes, codes,
  times. Not the prompt, not the answer, never the key.
- A crash writes a report with version, system, terminal, the traceback and the last 50 events by type.
  No text anyone typed, no file names, no key. It says where the report is, and nothing is sent.

**Owns.** `commands/doctor.py`, `brain_cli/debug.py`, `brain_cli/crash.py`, `tests/test_doctor.py`.

**Proof**
1. Each check broken on purpose, one at a time: that one line changes and the fix named does fix it.
2. A key, a prompt and a file name planted everywhere: none is in `--debug` output or a report.
3. A crash in a command, a screen, a turn's thread and a plug-in: one sentence, a report, the terminal clean.
4. With no network it finishes in under 10 seconds.

---

## 11. Lanes, wave 3

One after the other, one worker each. 28 and 29 may run at the same time.

### 27 Putting it together

**Goal.** One program. `legacy.py` is gone and nobody misses it.

**Needs.** Every lane above except 14. Without 14 the hub answers whole, and that works.

**Facts**
- Start `brain`, `brain -C DIR` and `resume` through `App` with the real parts from the loader.
- 0.3.1's tests are the promise to the people who have it. They pass before `legacy.py` goes and after.
- Look for the same thing done twice: cutting text to width, cleaning control characters, times, reading
  settings, words for failures. Keep the owner's, remove the others.
- Look for what fell between lanes. Walk through every row of 7.1, 7.5, 7.6 and 7.10 by hand on a real
  terminal, and write down what was seen.
- Upgrading from 0.1.0, 0.2.0 and 0.3.1 with a real app home of each.
- The version becomes 1.0.0rc1, and `CHANGELOG.md` says what is different for someone on 0.3.1.
- It goes live from here: push the tag `v1.0.0rc1` when the proof below holds. `v0.3.1` is tagged first on
  the last commit before this lane, so there is always a version to go back to, and `brain update
  --rollback` does it for one person.

**Owns.** Everything, for this lane only. `legacy.py` is removed.

**Proof**
1. The whole suite on three systems, on 3.11 and 3.13.
2. Every bar in section 2, measured, in one table in the row, with the command that measured it.
3. A session recorded from install to uninstall on each system: sign in, ask, open a folder, one change
   allowed and one refused, undo, search, export, sign out.
4. `grep` finds no use of `curses` and no `windows-curses`.
5. No module over 800 lines and no import against the arrows in section 5, held by a test.

### 28 Against the real Brain

**Goal.** What works against the stand-in works against the real thing.

**Needs.** 27. A sign-in the owner approves; ask for it once, when everything else is ready.

**Facts**
- One chat slot, shared with everyone. One call at a time, and stop when others are waiting.
- A folder made for this, with nothing of anyone's in it.
- Both ways: the hub as it is, and with streaming once lane 14 is live.
- Whatever the real Brain does that the stand-in does not becomes a case in `tests/hub.py`, without its text
  if that holds anything private.
- Tune the seed and the wording of the file steps here, with numbers: 20 set tasks, how many are right, calls
  per task, seconds per task. Before and after.
- Sign out at the end, and check that the key is dead.

**Owns.** `tests/live/` (skipped unless asked for), the seed text, cases in `tests/hub.py`.

**Proof**
1. The 20 tasks, a table: right or wrong, calls, seconds. At least 18 right.
2. First word shown within 2 seconds of the hub starting to answer, when it streams.
3. A two hour chat of 60 messages: memory flat, nothing lost, and what was left out was said.
4. The key refused by the server after signing out, once 14 is live.

### 29 Break it

**Goal.** Find what is wrong before a stranger does. This worker did not build any of the parts.

**Needs.** 27.

**Facts**
- Fuzz: random keys, pastes and sizes for an hour on each system; random bytes from the hub; random
  Markdown; damaged threads, settings, history, journal.
- Pull the plug: kill it at random moments a thousand times, fill the disk, take the network away, change the
  clock, take the folder away while it is open.
- Attack: a folder whose files tell Brain to write elsewhere, a reply with escape codes, a hub that sends a
  redirect, a project file that tries to widen access, a link swapped at the wrong moment, an archive with a
  bad path, a `!` that no one typed.
- People: 40 columns, a light window, a screen reader, a slow ssh line, tmux inside tmux, Windows Terminal, the
  old Windows console, an iPad keyboard with no Esc.
- Read the code of each lane against section 7, line by line.
- Fix what is found, each with a test that failed before. When 28 and this lane both hold, tag `v1.0.0`.

**Owns.** `tests/test_fuzz.py`, `tests/test_attack.py`, and a fix in any file.

**Proof**
1. Every bar in section 2 again, from this worker's own measuring.
2. A list of what was tried, what broke, and the commit that fixed it. An empty list is not believed.
3. The seeds of every random run that failed are kept as tests.
4. A person who has never seen it installs it and gets an answer in under two minutes, with no help.

---

## 12. Order

```
wave 1    01 02 03 04 05 06 07 08 09 10 11 12 13      15 16        14 on the server
           |                                                         |
wave 2    17 18 19 20 21 22 23 24 25 26                              |
           |                                                         |
wave 3    27 -> 28 and 29  <-----------------------------------------+
```

- Every lane in waves 1 and 2 can be started now. The names under **Needs** are what must be on `master`
  before that lane is called finished, not before it starts.
- With fewer workers than lanes, take them in this order: 01, 02, 13, 08, 09, 03, 04, 10, 11, 05, 12, 07, 06,
  17, 22, 20, 21, 19, 24, 18, 23, 16, 26, 25, 15.
- The first point where it is worth using: 01, 02, 03, 05, 08 to 13, 17. That is a streamed chat.
- 02 and 14 meet only in 7.9. Neither waits for the other.
- 28 needs the owner for a minute, and nothing else in this plan does.
- 0.3.1 stays the version people install until 27 is done. Nothing waits for approval: each lane goes to
  `master` when its proof holds, and what turns out wrong is reverted or changed.

---

## 13. Choices already made

So nobody asks again. Each can be changed in one place if it proves wrong.

| Choice | Instead of | Because |
|---|---|---|
| Stay with Python | Go or Rust | It runs today, reads easily, and one file installs it. The 100 ms bar is reachable by importing late. |
| Our own terminal layer | `curses`; a library such as Textual | No packages, pasting and resizing on Windows, and every bar in section 2 depends on it. |
| A package with contracts, shipped as one archive | One long file | Sixteen people cannot edit one file. |
| Replace 0.3.1 part by part | A rewrite beside it | It works on every day in between. |
| Streaming through MCP progress messages | An address of our own | Any MCP client can use it, and older ones see no difference. |
| Text `TOOL` lines | The model's own function calls | The hub's `chat` takes text only, and the real Brain does this well. |
| Ask for each change, unless told | Write, then undo | A folder is someone's work. Undo is there as well. |
| `ctrl+p` palette, `ctrl+t` threads | 0.3.1's keys | It is what people's hands know from other tools. |
| Exit code 4 for refused | 1 | A script can tell "no" from "broken". |
| No updates by itself, no counting of use | A daily check | Nothing is sent that the person did not ask for. |
| Releases on GitHub | PyPI | No new account, and one place to trust. |
| Server work on the board only | In this plan | This repo is public. |

---

## 14. Not in this plan

- Brain running commands by itself, using the web, or starting other agents.
- Pictures and video. The hub can make them; that is its own piece of work.
- Threads on more than one computer.
- Plug-ins from other people. The loader reads only what ships with it.
- Editor extensions. `brain ask --events` is what one would be built on.
- Changes to the model or how it is run.
