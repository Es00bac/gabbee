# Gabbee implementation handoff

## 2026-11-20 — Voice assistant

`src/gabbee/assistant/` adds an optional interpreter for the command shortcut:
an offline grammar for obvious phrases, then a model (the signed-in Codex CLI
through `codex app-server` by default, or the Claude API) that returns a typed
plan Gabbee validates and executes. New actions cover compass placement, tab
and container naming, spoken window names, application launch with placement,
application menus over `com.canonical.dbusmenu`, QindaTK agent actions, known
folders and the trash, volume, brightness, media and screen lock. It is off
unless `GABBEE_ASSISTANT=1`; off means the previous behaviour exactly.
`docs/voice-assistant.md` is the design, privacy and safety reference.

It depends on two additions to QindaQt's `WindowManagement1` (ADR-0462):
`DescribeScene` and `rename-tab`. Against an older desktop the assistant
degrades to "this window" commands and title-addressed windows.

Evidence: 655 tests and 22 subtests pass on a private bus (`dbus-run-session`,
offscreen), 232 of them new. The real Codex interpreter, started locked down
(five configured MCP servers disabled by name, zero tool servers verified
through `mcpServerStatus/list`), produced a sensible plan for varied commands
against a synthetic desktop description, at 3–7 s each. An independent review
of the first candidate found that a model reply could reach `busctl` as an
option, that the spoken-evidence guards were bypassable, that the hotkey
capture was spent after the broker had replaced it, and that the Codex thread
inherited the user's tools; all are repaired and covered by tests, and a
second pass by the same reviewer accepted the repairs, with its remaining
nits (chord and confirm-button guards, a fail-closed tool-server check, the
microphone) closed in the following commit. Not yet
exercised: a microphone-to-action run in an installed session, the Anthropic
provider against the real API (no key was available), and menus or QindaTK
actions against a live application.

## 2026-09-30 — Native window command source checkpoint

Exact candidate `31147a55021aec1f65fac62d979b229f79cf37cc` adds the separate command-hotkey client and parser, including asynchronous owner admission and retirement of late BeginCommand replies. Owner replacement and shutdown settle pending callbacks once; a late accepted context is canceled against its original broker owner and cannot reopen the microphone or revive capabilities.

Manager private-bus/offscreen focused verification passes 88 tests and 20 subtests (one existing PyGI deprecation warning). Candidate broader verification records 325 tests and 20 subtests. Dictation and recognized-refusal separation are covered. The compositor currently publishes 20 qualified operations; grouping, installed-application catalog/launch and consolidated deployed-session use remain separate gates. No microphone or live desktop operation was exercised.

## QindaQt scripting namespace compatibility

The script bridge selects registered `org.qindaqt.KWin` first, with
`/org/qindaqt/KWin/Scripting` and `/org/qindaqt/KWin/Scripting/Script<N>`, using
`org.qindaqt.KWin.Scripting` and `org.qindaqt.KWin.Script`. If native KWin is
absent, independent stock desktops retain `org.kde.KWin`, `/Scripting`,
`/Scripting/Script<N>` and the `org.kde.kwin` interfaces. Selection is retained
for the bridge lifetime: a failed native load/run/unload never switches to a
legacy alias. An unavailable or invalid registry reply produces no bridge.
Script unload is bounded and generated-file/callback cleanup still runs when
the selected endpoint fails. Focused tests inspect actual subprocess argv and
cleanup through fake registry/subprocess collaborators; they do not operate a
host compositor, user input or microphone.

## Current implementation

Gabbee now has the ElevenLabs-first semantic dictation and deterministic desktop-control layer described in the project roadmap.

The primary runtime is:

1. Capture the active non-Gabbee KWin window and focused AT-SPI control when push-to-talk begins.
2. Open an ElevenLabs `scribe_v2_realtime` session with manual commit, the previous Gabbee dictation tail, and any opted-in profile hints.
3. Tee mono 16 kHz PCM to the WebSocket and a recovery WAV while showing partial text only as bar/preedit state.
4. Commit once on release; use Scribe v2 batch recovery if realtime fails, and Whisper on this computer if batch recovery fails too (never for a "nobody spoke" answer). The local model starts loading as soon as the realtime connection fails.
5. Parse semantic numbers/entities and spoken layout using captured surrounding text and the selected schema-v3 app profile.
6. Deliver once through verified IBus, AT-SPI, restored clipboard paste, or `dotool`, retaining failed audio and deleting successful audio.
7. For the separate command shortcut in QindaQt, capture a native window-management context on the same session-bus connection that owns Voice1, parse semantic operations, and send one versioned JSON request. A recognized unsupported or refused request is displayed and never falls through to text delivery or simulated keys.

Normal dictation never enters command dispatch. The separate command shortcut resolves only exact compiled patterns or the deterministic built-in grammar.

## Main modules

- `src/gabbee/models.py`: public context, transcript, target, and typed action models.
- `src/gabbee/stt/base.py`, `stt/elevenlabs.py`: batch/streaming contracts and Scribe realtime implementation.
- `src/gabbee/stt/whisper_local.py`: offline-first model lookup (`faster-whisper/<name>` under the XDG data directories) and faster-whisper transcription; the controller's offline fallback and the `whisper_local` provider both use it.
- `src/gabbee/audio.py`: PCM streaming plus recovery WAV.
- `src/gabbee/number_normalizer.py`, `text_processor.py`: semantic and punctuation pipeline.
- `src/gabbee/output.py`: focus-aware delivery router and clipboard restoration.
- `src/gabbee/advanced_config.py`: schema-v3 migration, preservation, and security validation.
- `src/gabbee/command_patterns.py`, `macro_runtime.py`: typed slots and cancellable actions.
- `src/gabbee/profiles.py`: automatic and manual profile selection.
- `src/gabbee/desktop.py`, `desktop_actions.py`: KWin, AT-SPI, and pointer backends.
- `src/gabbee/ui/target_overlay.py`: multi-monitor numbered overlay and recursive grid.
- `src/gabbee/ui/command_studio.py`: command, macro, profile, template, import/export, and dry-run UI.
- `src/gabbee/ui/first_run.py`, `config_window.py`, `bar.py`: setup, provider pages, diagnostics, state, and Last Dictation actions.

## Security and privacy invariants

- There is no shell, process, eval, script, or arbitrary executable action in the schema or typed action union.
- App launches resolve only installed `.desktop` entries.
- KWin executes generated templates containing only JSON-quoted internal window IDs and private callback names.
- Ambiguous windows/controls are numbered and never probabilistically selected.
- Plain dictation cannot trigger actions.
- Previous provider context is only Gabbee’s own successful dictation tail, capped to 50 characters at the realtime boundary.
- Diagnostics reject transcript/audio categories and redact credential-like detail.
- New credentials prefer Secret Service/KDE Wallet; legacy `.env` files are still read and never automatically removed.

## Verification state

The repository’s complete pytest suite covers legacy behavior plus semantic formatting, realtime events and recovery, entity offsets, typed patterns, v1/v2-to-v3 migration, forbidden actions, profile selection, delivery order, focus changes, clipboard restoration, AT-SPI/pointer preference, KWin data, recursive grids, macro failure/cancellation, WAV recovery, and diagnostics privacy. Native window-command parser/controller coverage is in `tests/test_window_commands.py`; same-connection private-bus coverage is in `tests/test_window_management_client.py`.

Use:

```bash
PYTHONPATH=src pytest -q
python -m py_compile $(rg --files src tests -g '*.py')
```

The live KWin bridge has been smoke-tested against Plasma for enumeration, geometry, and activation of the already-active window. Full release qualification still requires non-destructive manual passes through Konsole, Kate, Firefox, Chromium/Electron, and representative chat fields, with the packaged IBus namespace installed.

## Deliberate boundary

Inaccessible canvases and games use a deterministic recursive screen grid. Screenshot/vision-based targeting is not implemented; a future `TargetResolver` adapter can add it without changing the command or action contracts.
