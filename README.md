# Gabbee

Gabbee is an ElevenLabs-first push-to-talk dictation and deterministic desktop-control bar for Linux Wayland desktops. KDE Plasma 6 and LXQt/Labwc have first-class shortcut paths. Normal dictation can only produce text. A separate command shortcut can run saved, schema-validated desktop actions.

The project is experimental, but its core paths are implemented and covered by automated tests.

## Screenshots

The floating dictation bar, with provider, pin, start, stop and cancel controls.

[![Gabbee floating push-to-talk bar](docs/gabbee-bar.png)](docs/gabbee-bar.png)

Gabbee floating push-to-talk bar.

[Capture notes](docs/screenshots/README.md).

## What works

- ElevenLabs `scribe_v2_realtime` over WebSocket with manual commit on key release.
- Live partial text in the bar and IBus preedit; partials are never typed as final text.
- Simultaneous mono 16 kHz PCM streaming and a temporary recovery WAV.
- Automatic Scribe v2 batch fallback after connection, stream, commit, authentication, quota, or protocol failure.
- Offline dictation: when batch recovery fails too — no network, no credit, no key — the same recording is transcribed on this computer with Whisper. See [Offline dictation](#offline-dictation).
- Exactly one final delivery, with failed audio retained for Retry and successful audio removed.
- Semantic formatting for prose-smart numbers, phones, ZIP/PIN/OTP values, versions, IPs, ports, dates, times, money, percentages, measurements, identifiers, fractions, ordinals, signs, decimals, and magnitudes.
- Spoken punctuation, paragraphs, quotes, parentheses, dashes, slashes, and `literal …` escaping.
- Focus-captured delivery in this order: verified IBus commit, AT-SPI `EditableText`, clipboard paste with restoration, then `dotool`.
- Last Dictation actions: Undo, Edit & Replace, Retry, Copy Raw, and Copy Formatted, with an option to save explicit corrections.
- Schema-v3 command patterns with typed slots: `text`, `integer`, `digits`, `grouped_digits`, `phone`, `choice`, `app`, `window`, and `ui_target`.
- Desktop-only macros for text, keys, waits, app/window activation, installed desktop entries, accessible actions, pointer actions, scrolling, bounded repeats, and target-exists branches.
- Automatic app profiles by desktop-file ID and optional title regex, plus a persistent manual override.
- KWin window discovery/activation through short-lived generated scripts and a private D-Bus callback. QindaQt prefers the registered `org.qindaqt.KWin` native scripting endpoint; independent stock KDE sessions retain the `org.kde.KWin` fallback. On other compositors, IBus delivery and AT-SPI control remain available while compositor-level window switching is disabled.
- AT-SPI target discovery and action invocation, non-focus-stealing numbered overlays, and a recursive screen-grid fallback.
- Provider-specific settings, first-run setup, Secret Service/KDE Wallet credentials, redacted diagnostics, and distinct dictation/command feedback.

- Optional voice assistant: with `GABBEE_ASSISTANT=1` the command shortcut also understands ordinary phrasing — naming and recalling windows, tabs and containers, compass placement, applications, application menus, folders, volume, brightness and media. See [Voice assistant](docs/voice-assistant.md).

There is no shell/process/eval action and no free-form spoken program execution. Launch actions resolve only installed `.desktop` entries. Screenshot/vision targeting is intentionally deferred behind a future resolver adapter.

## Shortcuts and safety model

- Dictation shortcut: `F5` by default. Its transcript is always treated as text, including words such as “delete,” “click,” or “undo.”
- Command shortcut: `F6` by default. Only built-in deterministic commands and enabled saved patterns can act on the desktop, unless you switch the [voice assistant](docs/voice-assistant.md) on; it is off by default because it sends the command and window titles to a model provider.
- Pressing the command shortcut again while a macro runs cancels its remaining steps. The bar also exposes Cancel Macro.
- Ambiguous accessible controls or app windows are numbered instead of guessed.

Examples:

```text
I have two dogs and twelve cats
→ I have two dogs and 12 cats

phone number three oh three five five five one two one two
→ (303) 555-1212

write as digits one two three
→ 123

version one point two point three
→ version 1.2.3
```

Desktop commands include “switch to Firefox,” “next Firefox window,” “previous app,” “open Kate,” “click Save,” “focus Search,” “scroll down three,” and “show numbers.” In a QindaQt session, the command shortcut also supports native semantic window operations such as maximizing a named window, placing a window in a half or quadrant, changing a split ratio, and renaming or coloring a container. Those requests use a one-use foreground capture and follow only operations the broker advertises; a recognized refusal is shown as status and never typed. See [Native QindaQt window commands](docs/native-window-management.md).

## Metered ElevenLabs options

Realtime dictation and batch recovery use the configured ElevenLabs account. Two optional profile features are off by default:

- Keyterm prompting sends at most the 50 highest-priority enabled profile terms. ElevenLabs currently documents a 20% realtime transcription premium for keyterms.
- Entity detection sends only selected hints. Gabbee maps friendly names such as `zip`, `id`, and `ip` to ElevenLabs labels such as `location_zip`, `generic_id`, and `ip_address`.

See the official [Realtime API reference](https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime), [commit strategy guide](https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/realtime/transcripts-and-commit-strategies), [keyterm guide](https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/batch/keyterm-prompting), and [entity-detection guide](https://elevenlabs.io/docs/eleven-api/guides/how-to/speech-to-text/batch/entity-detection).

## Install for development

Gabbee needs Python 3.11+, PyQt 6, PipeWire, IBus introspection, and Wayland clipboard tools. `dotool` is the final text/pointer fallback; `qdbus6` enables KWin integration on Plasma.

On Gentoo:

```bash
sudo emerge -av app-i18n/ibus gui-apps/wl-clipboard
```

On Arch/Manjaro:

```bash
sudo pacman -S --needed python python-pip python-pyqt6 python-dotenv python-requests \
  python-websockets python-secretstorage ibus pipewire wl-clipboard \
  gobject-introspection qt6-tools dotool libcanberra
```

Then install and set up the IBus component:

```bash
cd /path/to/gabbee
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -e .
gabbee-install-ibus --setup --icon "$PWD/gabbee.png"
gabbee-bar
```

On LXQt with Labwc, install compositor-native press/release shortcuts and an autostart entry after the commands above:

```bash
gabbee-install-labwc
```

This adds idempotent `F5` dictation and `F6` command bindings to `~/.config/labwc/rc.xml`, saves the original as `rc.xml.pre-gabbee`, installs Gabbee and IBus LXQt autostart entries, and reloads Labwc. The bindings call the running bar through `gabbee-control`; they do not require KDE or the GlobalShortcuts portal. `QT_IM_MODULE=ibus`, `GTK_IM_MODULE=ibus`, and `XMODIFIERS=@im=ibus` should be set in the session environment before launching target applications.

The first-run wizard configures the provider credential, microphone, two shortcuts, output test, and IBus/AT-SPI/compositor status. New API keys go to Secret Service or the desktop keyring when available. Existing `.env` credentials continue to work and are not deleted automatically.
On QindaQt, an early Voice1 activation before keyring unlock starts with the installed local Whisper provider; it never sends a mock transcript through the physical dictation shortcut. A later service activation selects ElevenLabs when its key is available.

## Configuration

### QindaQt dictation watchdog

The Gentoo overlay installs this recovery facility for every user. For an
unpackaged source install, use:

```bash
sh scripts/install-voice-watchdog.sh
systemctl --user status gabbee-voice-watchdog.timer
journalctl --user -u gabbee-voice-watchdog.service
```

The timer starts at login and checks every 30 seconds. It finds the physical
QindaQt session under KWin's `--drm` compositor, restores its activation
environment if a nested session overwrote it, and repairs missing or misdirected
native QindaQt/desktop portals under `/usr/bin/qindaqt-kwin --drm`, or the
existing KDE/desktop pair under stock `kwin_wayland --drm`. The physical parent
fixes the backend choice for that check: missing native owners never select or
restart the KDE backend. Units inherit the activation environment published by the
physical session supervisor before resident services start. Private test sessions
cannot publish it. The KDE backend keeps its required KDE identity; runtime
pins are deliberately avoided because they can retain a previous login's bus or
display. A new physical session process restarts only portal owners retained
from the prior login or missing from the current one. A protected native backend
started directly by the proven physical session is already current and must not
be replaced by the user unit. A changed dependency still permits one bounded
dictation reconnect despite a recovery pause from the prior logout. A missing/unloaded unit's failed
`reset-failed` operation does not block recovery. It verifies that Gabbee owns a live shortcut portal session
and reconnects the provider after a portal restart. It activates a missing
provider, respects Voice's disabled switch, and defers restarts during recording,
transcription, or delivery. No physical session (or multiple physical sessions)
means no service activation. Repairs have a 30-second cooldown. An unsuccessful
repair or recurrence within 60 seconds stops automatic retries for that
component. A manual repair followed by 60 healthy seconds rearms recovery.

The watcher also covers audio, clipboard, display, Wi-Fi/network, Bluetooth,
power, the appearance portal, and missing Settings1 providers,
with metadata-only incident delivery to the maintenance inbox on qinda. See
[Recovery and backup operations](docs/recovery-operations.md) for boundaries,
restart limits, report locations, and the private GitHub backup schedule.
Display1 is probed through its parameterless snapshot method because its bus
name and Peer.Ping may remain live while Settings cannot read it. Two misses
from one service invocation trigger one bounded restart; snapshot contents go
directly to the null device and never enter a report.

The watcher never records, submits audio, retries failed dictation, or logs
transcripts or credentials. A broken connection can also be repaired from the
Error state: retained failed recordings stay on disk, but restarting the provider
clears its in-memory Retry/Undo history. A recognition error alone does not cause
a restart. API/network/microphone faults are not repaired by this transport
watcher. This mitigates nested-session interference; the session supervisor
still needs isolation to prevent other shared desktop services being disturbed.

The source installer copies files into `~/.local/lib/gabbee/` and
`~/.config/systemd/user/`; rerun it after source updates. Overlay installations
are upgraded through Portage on both machines. To stop recovery for a packaged
installation, use `systemctl --user mask --now gabbee-voice-watchdog.timer`;
`unmask` followed by `start` restores it. For source-only installations,
`systemctl --user disable --now gabbee-voice-watchdog.timer` stops scheduling.
See the migration notes in [recovery operations](docs/recovery-operations.md)
for replacing obsolete runtime pins without overwriting unrelated user overrides.

The legacy environment file defaults to `~/.opencasenv/.env`; override it with `GABBEE_ENV_FILE`.

Important keys:

- `ELEVENLABS_API_KEY`
- `GABBEE_STT_PROVIDER` (`elevenlabs`, `gemini`, `whisper_local`, or `mock`)
- `GABBEE_LANGUAGE_CODE` (default `en`)
- `GABBEE_ELEVENLABS_MODEL_ID` (default `scribe_v2`)
- `GABBEE_ELEVENLABS_REALTIME_MODEL_ID` (default `scribe_v2_realtime`)
- `GABBEE_ELEVENLABS_REALTIME_ENABLED` (default `true`)
- `GABBEE_ELEVENLABS_KEYTERMS_ENABLED` (default `false`)
- `GABBEE_ELEVENLABS_ENTITY_DETECTION` (comma-separated friendly hints)
- `GABBEE_ELEVENLABS_BASE_URL`
- `GABBEE_AUDIO_SOURCE`
- `GABBEE_SAMPLE_RATE` (the realtime path is mono 16 kHz)
- `GABBEE_TOGGLE_SHORTCUT` (default `F5`)
- `GABBEE_COMMAND_SHORTCUT` (default `F6`)
- `GABBEE_STT_FALLBACK_PROVIDER` (default `whisper_local`; `none` disables the offline fallback)
- `GABBEE_WHISPER_LOCAL_MODEL` (default `distil-small.en`; a faster-whisper model name or a model directory)
- `GABBEE_WHISPER_LOCAL_COMPUTE_TYPE` (default `auto`: int8 on a CPU, the model's own precision on a GPU)
- `GABBEE_WHISPER_LOCAL_CPU_THREADS` (default `0`: one thread per physical core)
- `GABBEE_WHISPER_LOCAL_BEAM_SIZE` (default `5`)
- `GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD` (default `false`: never fetch a model that is not on disk)
- `GABBEE_WHISPER_LOCAL_DEVICE`, `GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE`, `GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION`

## Offline dictation

Every dictation and command is tried in this order, and delivered once:

1. ElevenLabs Scribe v2 Realtime, streamed while the key is held.
2. Scribe v2 batch recovery of the same recording.
3. Whisper on this computer ([faster-whisper](https://github.com/SYSTRAN/faster-whisper) on CTranslate2), when step 2 fails for any reason except "nobody spoke".

The local model loads the first time it is needed — as soon as the realtime connection fails, so usually while you are still talking — and stays loaded. If the local model fails as well, both errors are shown and the recording is kept for Retry. Set `GABBEE_STT_FALLBACK_PROVIDER=none` to keep the old behaviour, or `GABBEE_STT_PROVIDER=whisper_local` to dictate without any network at all; on QindaQt the provider is also chosen in Settings > Voice.

Models are CTranslate2 conversions looked up by name in `faster-whisper/<name>/` below `$XDG_DATA_HOME` (`~/.local/share`) and then each of `$XDG_DATA_DIRS` (`/usr/local/share:/usr/share`). On Gentoo, `app-accessibility/gabbee[whisper]` (the default) pulls in `dev-python/faster-whisper` and `app-accessibility/faster-whisper-models`, which installs `distil-small.en` under `/usr/share/faster-whisper`. Nothing is downloaded at run time: the model is read with `local_files_only` and `HF_HUB_OFFLINE=1`. A configured model that is not installed is replaced by the installed one (the default first) rather than turning offline dictation off.

The default was chosen by measurement, CPU only, on the Qinda machines: int8, one thread per physical core, beam 5, time from key release to text for a 5–8 s utterance. Word error rate is over 50 clips of 2–9 s, scored against two strong references that themselves disagree on 5.8% of words, mostly number and hyphen formatting:

| Model | Ryzen 9 3900X, 12 cores | Ryzen 7 5825U, 8 cores | WER vs `large-v3-turbo` / vs `distil-large-v3` |
| --- | --- | --- | --- |
| `large-v3-turbo` | 5.5 s | 7.0 s | — / 5.8% |
| `distil-medium.en` | 3.2 s | 4.0 s | |
| `small.en` | 1.4 s | 1.9 s | 9.3% / 7.1% |
| **`distil-small.en`** | **1.0 s** | **1.7 s** | 10.4% / 4.9% |
| `base.en` | | 0.7 s | 12.3% / 6.7% |

Whisper always encodes a padded 30 s window, so latency barely depends on utterance length and the encoder sets the floor; encoding only the spoken audio was tried and rejected, because it makes these models repeat or drop phrases. `small.en` is as accurate as `distil-small.en` but slower, and with greedy decoding it occasionally reduces a whole utterance to one word. `large-v3-turbo` is worth installing only with a GPU.

For a development checkout, `pip install -e .[whisper_local]` and put a model directory in `~/.local/share/faster-whisper/`.

Advanced vocabulary, commands, macros, reusable templates, behavior, and profiles live in the XDG config directory as schema-v3 JSON and are managed through Command Studio.

## Architecture

- `gabbee.controller`: capture, realtime/batch recovery, semantic processing, queueing, exactly-once delivery, and Last Dictation state.
- `gabbee.stt`: batch and streaming provider contracts.
- `gabbee.number_normalizer` / `gabbee.text_processor`: semantic parsing and layout.
- `gabbee.output`: focus-aware text delivery router.
- `gabbee.desktop` / `gabbee.desktop_actions`: replaceable window, accessibility, and pointer backends.
- `gabbee.macro_runtime` / `gabbee.command_patterns`: typed patterns and cancellable desktop-only actions.
- `gabbee.window_commands` / `gabbee.window_management_client`: composable semantic requests and the authenticated native QindaQt broker transport.
- `gabbee.ui`: floating bar, numbered overlay, first-run wizard, settings, diagnostics, and Command Studio.
- `gabbee.ibus_engine`: focused commit and preedit bridge.

KWin integration follows the [KWin scripting API](https://develop.kde.org/docs/plasma/kwin/api/). Accessible target names, actions, and screen extents come from [AT-SPI](https://gnome.pages.gitlab.gnome.org/at-spi2-core/devel-docs/).

## Verification

Run:

```bash
PYTHONPATH=src pytest -q
python -m py_compile $(rg --files src tests -g '*.py')
```

Packaged integration should additionally require the IBus namespace and manually qualify terminals, editors, Firefox, Chromium/Electron, and representative chat fields on Plasma or LXQt/Labwc Wayland.

Diagnostics record categories and timings, not audio or transcript contents. Exported reports redact credential-like values.

## License

Gabbee is licensed under GPL-3.0. See [LICENSE](LICENSE).


### QindaQt secure Voice credentials

Headless QindaQt mode exports optional `org.qindaqt.VoiceConfiguration1` on the
same connection that owns Voice1. Settings provides masked ElevenLabs key entry
and **Reload saved key** for keys that became available after startup. The
provider stores and reloads through Secret Service, without `.env` fallback on
this route. Startup remains noninteractive; deliberate Save/Reload may invoke
the native keyring prompt. Environment keys retain precedence and are reported
as overrides; snapshots never expose key material.

One copied worker operation reserves dictation and retry until actual settlement.
Save and reload share a bounded 15-second storage deadline. Owner loss or UI
timeout never causes replay or releases the reservation early. Main-thread
completion checks generation and idle state before replacing the engine; failed
reload keeps the previous engine. Saved-but-reload-failed is a distinct outcome.
Configured provider, effective engine/last fallback and cached credential source
are separate metadata. Availability does not prove account authentication.

Injected tests: `PYTHONPATH=src python3 -m unittest discover -s tests -p
"test_qindaqt_voice_configuration_*.py"`. These tests use dummy keys and fake
secure-store/API/recorder ports; installed native prompting and audio delivery
remain separate qualification.
