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
Gabbee never reads the Codex credential files. Each command runs in its own
ephemeral, read-only thread, and any tool or approval request from the server
is refused. Measured on a Ryzen 9 3900X: the server warms in about 1.5 s while
you are still speaking, and an interpreted command takes about 3–5 s.

The Anthropic provider needs `dev-python/anthropic` (the `anthropic` USE flag)
and a key in `ANTHROPIC_API_KEY` or in Secret Service:

```sh
secret-tool store --label='Gabbee: anthropic' application gabbee provider anthropic kind api-key
```

## Settings

All in Gabbee's environment file (`~/.opencasenv/.env` unless `GABBEE_ENV_FILE`
says otherwise). Restart the provider after changing them.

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
receives: the command transcript; the titles and application ids of open
windows; container and tab names; your spoken window names; names of the
applications the words might mean; known folder *keys* (not paths); volume and
brightness percentages; the focused application's menu labels; and, for QindaTK
documents you granted agent access, their titles and action descriptions.
Document contents, file listings, clipboard, dictation text and credentials
are never sent. That is why the switch is off by default.

## Safety

- A model only chooses among typed steps. There is no step that runs a shell
  command, calls an arbitrary D-Bus method or opens a path that does not exist.
- The model sees short references (`w3`, `c1.t2`), never window identities, so
  a reply can only point at something that was listed.
- `close`, `empty_trash` and `lock_screen` are refused unless the transcript
  itself contains the corresponding words; `type_text` may only type words you
  spoke. Window titles and menu labels are untrusted text to the model, and
  these checks are what stop a hostile title from steering it.
- Voice can dim a display to 5%, never to black.
- Applications are launched only by installed desktop entry id, in their own
  systemd scope.
- A plan stops at the first failed step and says which step failed.

## QindaQt integration

Window work goes through `org.qindaqt.WindowManagement1` on the connection that
owns Voice1 (QindaQt ADR-0301). The assistant additionally uses:

- `DescribeScene` (ADR-0462) for windows, containers, tabs and the focused
  window's exported menu address. A desktop that predates it still works for
  "this window" commands and title-addressed windows; containers, tabs and
  menus need it.
- `rename-tab`.
- One single-use context per window request. The hotkey's own capture is spent,
  with a `current` target, on the first step aimed at the captured window, so
  the broker's "foreground changed" check still guards "this window".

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

`tests/test_assistant_*.py` cover the plan validator, the offline grammar and
compass geometry, the snapshot's reference table, the executor's ordering and
context use, every backend through injected runners, both interpreters (Codex
against `tests/fake_codex_app_server.py`, a subprocess speaking the same
JSON-RPC), the facade, and the controller's dispatch order.
`tests/test_window_management_client.py` covers `DescribeScene` and the
blocking calls on a private bus. None of them touch a live session, a
microphone or a model.
