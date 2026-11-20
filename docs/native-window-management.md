# Native QindaQt window commands

Gabbee sends semantic window commands only while the separate command shortcut
is held. Dictation mode remains text-only. When Gabbee owns the live
`org.qindaqt.Voice1` name, it uses the exact same Qt session-bus connection to
request a native capture before opening the microphone. That capture binds the
request to the foreground subject and returns the broker's current capability
list.

Saved Gabbee commands keep precedence. Otherwise, the pure command parser
separates an operation, current or named window/container target, and any
geometry, ratio, color, or installed application selection. Examples include:

```text
maximize current window
maximize Firefox to 90 percent
put current window in the left half
place window named Editor in the top right quadrant
resize split to 65 percent
rename container named Research to Planning
set color to #336699
launch Kate
```

The parser accepts halves, thirds, quadrants, normalized fractional rectangles,
explicit split ratios, and a small named-color vocabulary. Launch names resolve
only through the installed-application catalog injected by the caller and are
sent as `.desktop` entry IDs; this path never constructs a shell command.

A recognized command always ends in a broker request or bounded visible
status. Malformed phrases, ambiguous targets, stale captures, denied consent,
missing services, and operations absent from the broker's capability list are
consumed as command results. They are never typed or sent through the legacy
keystroke/macro fallback. Ordinary phrases that do not parse as a native window
command can still reach Gabbee's existing command patterns and desktop actions.

A capture is one-use and expires in the native broker. Releasing the shortcut
before capture completes cancels the pending start; a later reply is canceled
and cannot start the microphone. New command captures retire the previous
context. The broker remains authoritative for live ownership, consent, lock
state, foreground currentness, and target ambiguity.

Focused evidence is in `tests/test_window_commands.py` and
`tests/test_window_management_client.py`. The latter uses a private session bus
to verify Voice1 owner binding, JSON wire calls, cancellation, owner loss, and
single-use stale rejection.

The transport admits owners asynchronously and fences replies by request generation
and the exact broker unique owner. Shutdown or owner replacement settles pending
callbacks once. A late accepted capture is canceled against its original owner;
it cannot revive cached capabilities or start capture. These races are exercised
with held replies on a real private D-Bus daemon.

This is a qualified source checkpoint. The current compositor capability list
contains 20 operations and omits grouping and launch. The application catalog
injection boundary exists, but production catalog composition and correlated
launch placement still require qualification before those commands are enabled.
Consolidated Portage delivery and live command-hotkey acceptance remain open.

## Flexible phrasing

The grammar above is exact by design. The optional
[voice assistant](voice-assistant.md) accepts ordinary phrasing, adds named
tabs, spoken window names, compass placement and multi-step commands, and uses
the broker's `DescribeScene` listing to address windows, containers and tabs.

