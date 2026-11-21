# Voice assistant: flexible spoken commands

The command shortcut used to accept only saved patterns and a fixed grammar.
With the assistant switched on it also accepts ordinary phrasing: one model
call turns the transcript into a short typed plan, and Gabbee validates and
runs that plan itself. Dictation is untouched: text spoken on the dictation
shortcut is never interpreted.

## What you can say

| Area | Examples |
| --- | --- |
| Naming and recall | "rename this tab to build logs", "rename the container Research", "call this window Bob", "switch to Bob", "bring up the coding terminal tab" |
| Compass placement | "move window to the northwest quadrant", "put it on the east half", "west third", "center it at ninety percent", "top two thirds of the right half" |
| Containers and tabs | "put this in Bob's container in the coding terminal tab on the right", "make this a new tab in Research", "next tab", "pull this out" |
| Applications | "open Firefox", "open QindaCalc on the left half", "switch to the editor", "close the terminal with the build in it" |
| Menus | "file, save as", "open a new tab", "zoom in twice" — items come from the application's own menu bar |
| QindaTK applications | "in the budget set cell B5 to 42" — any action the application offers through its agent access |
| Files | "open downloads", "open my pictures", "open my user's local binary directory", "open trash", "empty the trash" |
| System | "volume up", "set volume to forty percent", "mute the microphone", "dim the screen", "brightness seventy", "next track", "lock the screen" |

The screen is a compass: north-west is the upper-left corner and the origin,
east is right, south is down. Halves, quadrants, thirds and percentages
compose.

## How a command is handled

1. **Saved commands** you configured keep absolute precedence.
2. **Offline phrases** (`assistant/fast_grammar.py`): whole-utterance commands
   with one obvious meaning — volume, brightness, media, lock, known folders,
   compass placement and naming of the current window. Instant, no network.
3. **Exact older commands**: "minimize", "maximize to 80 percent", "show
   numbers", "click 12", "click Save" still run the deterministic path.
4. **The interpreter**: everything else. Gabbee sends the transcript and a
   compact description of the desktop and receives a plan of at most eight
   steps drawn from a closed catalog (`assistant/plan.py`).
5. If the interpreter is off, signed out, offline or slower than the timeout,
   the command continues down the older deterministic path as before.

Offline phrases succeed silently. A model-interpreted command, and every
failure or "which one?" question, is shown as a short desktop notification.

## Interpreters

| Provider | How it is reached | Default model |
| --- | --- | --- |
| `codex` (default) | The signed-in Codex CLI's `codex app-server` JSON-RPC interface, kept warm between commands | `gpt-5.6-luna`, low effort |
| `anthropic` | The official `anthropic` SDK and the Messages API with structured outputs | `claude-haiku-5-5`, low effort |

Codex uses your existing ChatGPT sign-in through the Codex program itself;
Gabbee never reads the Codex credential files. Measured on a Ryzen 9 3900X:
the server warms in about 1.5 s while you are still speaking, and an
interpreted command takes about 3–5 s. The
server is started when the command key goes down, whether or not the phrase
ends up needing it, and exits after fifteen quiet minutes.

Codex is an agent harness: an ordinary Codex thread can run commands and call
every app and tool server you have connected. The interpreter must not be
able to, because its prompt contains window titles. So Gabbee:

1. reads the names of your configured MCP servers with `codex mcp list`
   (which starts none of them), starts its own Codex server with each one
   disabled and the tool-bearing features switched off (apps, plugins,
   browser and computer use, sub-agents, image tools, web search), then asks
   that server which tool servers it has and **refuses to use it unless none
   offers a tool and every one it lists is one Gabbee disabled**;
2. runs each command in an ephemeral, read-only thread and answers every
   approval or permission request with a refusal;
3. kills the server and fails the command the moment anything other than a
   plain message or reasoning item appears in its event stream.

None of this changes your normal Codex: the switches apply only to the server
process Gabbee starts. One limit remains and is stated plainly: Codex's
built-in shell tool cannot be removed, so a model that ignored its
instructions could begin a read-only, network-less command in the instant
before step 3 stops it.

The Anthropic provider needs `dev-python/anthropic` (the `anthropic` USE flag)
and a key in `ANTHROPIC_API_KEY` or in Secret Service:

```sh
secret-tool store --label='Gabbee: anthropic' application gabbee provider anthropic kind api-key
```

## Settings

All in Gabbee's environment file (`~/.opencasenv/.env` unless `GABBEE_ENV_FILE`
says otherwise). They are read when the provider starts; restart it after
changing them (`systemctl --user` does not manage it under QindaQt: end the
`gabbee-service` process and the next shortcut press starts it again).

| Key | Default | Meaning |
| --- | --- | --- |
| `GABBEE_ASSISTANT` | `0` | Master switch. Off means exactly the previous behaviour. |
| `GABBEE_ASSISTANT_PROVIDER` | `codex` | `codex`, `anthropic`, or `none` (offline phrases only). |
| `GABBEE_ASSISTANT_CODEX_MODEL` | `gpt-5.6-luna` | Falls back to the account's default model if refused. |
| `GABBEE_ASSISTANT_CODEX_EFFORT` | `low` | Reasoning effort for Codex. |
| `GABBEE_ASSISTANT_ANTHROPIC_MODEL` | `claude-haiku-5-5` | |
| `GABBEE_ASSISTANT_TIMEOUT` | `14` | Seconds before giving up on the interpreter. |
| `GABBEE_ASSISTANT_NOTIFY` | `all` | `all`, `failures` or `none`. |

## What leaves the machine

Nothing, for offline phrases. When the interpreter is used, the provider
receives: the command transcript and your previous three commands; the titles
and application ids of open windows; container and tab names; your spoken
window names; names of the applications the words might mean (all installed
ones when a launch request matches nothing); known folder *keys* (not paths);
volume and brightness percentages; the focused application's menu labels,
which can include recent-file names it lists; and, for QindaTK documents you
granted agent access, their titles and action descriptions. Document
contents, file listings, clipboard, dictation text and credentials are never
sent. That is why the switch is off by default.

## Safety

The model reads untrusted text, so its plan is treated as
attacker-influenced. `assistant/plan.py` bounds what a plan can contain and
`assistant/guards.py` compares it with what you actually said.

- A model only chooses among typed steps. There is no step that runs a shell
  command or calls an arbitrary D-Bus method. Every external program is run
  with an argument vector, never a shell line, and with option parsing ended
  before any text that came from a model or an application.
- The model sees short references (`w3`, `c1.t2`), never window identities, so
  a reply can only point at something that was listed.
- Refused unless the transcript contains the matching words: closing a window
  (and each closed window must be the current one or one you named), emptying
  the trash, locking, unmuting the microphone, key chords that close, delete
  or confirm (Alt+F4, Ctrl+W, Delete, Enter and their variants), and menu
  items, buttons or application actions whose label says quit, delete,
  reset, send, pay, allow, install, yes and the like. When such a label also
  names an object ("Clear All History"), you must have named the object too.
- `type_text` types one line made only of words you spoke. Names given to
  windows, tabs and containers must be words you spoke.
- `open_path` opens folders, and documents inside your home folder that you
  named; never hidden files, launchers, scripts or executables.
- Voice can dim a display to 5%, never to black.
- Applications are launched only by installed desktop entry id, in their own
  systemd scope.
- A plan stops at the first failed step and says which step failed. Keys,
  text and menu items go to the captured window, or to the window a step in
  the same command focused; if a step leaves focus somewhere the plan cannot
  name, the remaining interaction steps are refused instead of sent blind.

What these checks do not cover: an ordinary shortcut the model picks for a
harmless request is sent as chosen, and a spoken command is acted on without a
confirmation step. Keep the assistant off on a machine where that is not
acceptable.

## QindaQt integration

Window work goes through `org.qindaqt.WindowManagement1` on the connection that
owns Voice1 (QindaQt ADR-0301). The assistant additionally uses:

- `DescribeScene` (ADR-0462) for windows, containers, tabs and the focused
  window's exported menu address. A desktop that predates it still works for
  "this window" commands and title-addressed windows; containers, tabs and
  menus need it.
- `rename-tab`.
- One single-use context per window request. The broker keeps one context per
  provider, so the hotkey's own capture can only serve the command's *first*
  window request: when that request is aimed at the captured window it is
  sent on the hotkey capture with a `current` target and keeps the broker's
  "foreground changed" check; otherwise the capture is retired and every
  request names its subject by id on a fresh context.

Single windows have no user-settable name in QindaQt, so "call this window Bob"
is kept by Gabbee (`~/.local/state/gabbee/window-names.json`), keyed by the
session-scoped window identity and pruned when the window closes. Such a name
is spoken-only: it is not painted on the window.

## Known limits

- Moving a window to another monitor is not offered: `place` addresses the
  window's current output.
- A launched application is placed by waiting up to ten seconds for a new
  window; an application that reuses an existing window is not placed.
- Menus require the application to export one (Qt and GTK3 applications under
  the QindaQt global menu do; many Electron applications do not). Use "click …"
  or a key chord for those.
- The KWin-side scene listing and tab rename are covered by unit and
  private-bus tests on both sides; see the QindaQt wiki for the state of
  nested-compositor qualification.

## Tests

`tests/test_assistant_*.py` cover the plan validator, the spoken-evidence
guards, the offline grammar and compass geometry, the snapshot's reference
table, the executor's ordering and context use, every backend through
injected runners, both interpreters (Codex against
`tests/fake_codex_app_server.py`, a subprocess speaking the same JSON-RPC,
including the tool-server lock-down, a tool attempt, and server lifetime), the
facade, and the controller's dispatch order.
`tests/test_window_management_client.py` covers `DescribeScene`, the blocking
calls, and whole plans through the real client against a broker that, like
the real one, keeps a single context per provider. None of them touch a live session, a
microphone or a model.
