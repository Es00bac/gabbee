# Exact bounded native Gabbee watchdog source handoff

2026-10-02T19:36:46Z

**Product1aea0b7d969d4aa07c715cc9456cc395a94e0e7d**, worker/pf-gabbee-native-watchdog-20261002, isolated qinda WT /home/cabewse/work_SPaC3/gabbee.worktrees/pf-native-watchdog-20261002, base44c857fe0cb4371e7288113c06b1adf0c2079593. Stable worker implements root-transferred native watchdog blocker, root independently reviews/integrates. Source-ready overlay recipe732cf22dfc43ab27c6911fe6a465616bc8908b0b is unchanged/unbuilt pending final reviewed source pin. No icons.

Changed product paths only src/gabbee/voice_watchdog.py, tests/test_voice_watchdog.py, README.md and docs/recovery-operations.md. Own board/thread added separately in this receipt successor.

The existing same-UID/single physical qindaqt-session scan accepts packaged native /usr/bin/qindaqt-kwin --drm as well as stock kwin_wayland --drm, refusing virtual or ambiguous multiple desktops. Native executable contract is exact fork7f4b src/CMakeLists401; --drm comes from desktop1502 kwincommandbuilder68/physical supervisor policy. Private `_gabbee_compositor` context metadata binds the invocation to the proven parent, is stripped from desktop/environment before restoration/publication, and is not persisted in existing incident/state schemas. No XDG-label/service-availability guessing is used.

Exact native choice: owner org.freedesktop.impl.portal.desktop.qindaqt; unit tuple (xdg-desktop-portal-qindaqt.service, xdg-desktop-portal.service). Stock choice retains owner org.freedesktop.impl.portal.desktop.kde and tuple (plasma-xdg-desktop-portal-kde.service, xdg-desktop-portal.service). Existing BACKEND/UNITS module constants keep their stock meanings; direct constructor calls without discovered native metadata remain stock-compatible. Choice is fixed for each check. Missing or failed native backend never queries/restarts stock as fallback. Existing enabled/busy/error/cooldown/circuit/PIDFD/privacy/recovery logic is unchanged.

Actual qinda command:

```sh
PYTHONPATH=src /home/cabewse/gabbee/.venv/bin/python -m pytest -q \
  tests/test_voice_watchdog.py tests/test_desktop_recovery.py
PYTHONPATH=src /home/cabewse/gabbee/.venv/bin/python -m py_compile \
  src/gabbee/voice_watchdog.py tests/test_voice_watchdog.py
```

Final pytest exit0,40 passed in0.12s,0fail; py_compile exit0 and working diff-check exit0. Tests cover native/stock physical discovery, selection marker exclusion, healthy no-restart, exact missing-peer reset/restart units/owner queries, restart failure without mode switch, virtual rejection including --drm+--virtual, mixed physical ambiguity, and existing quiescence/cooldown/owner-generation/disabled/privacy/desktop-recovery behavior. The first39-pass result was before adding native healthy coverage; final40 includes that required mode check. Fixtures mock /proc and all operations; no physical host command is exercised and no native installed watchdog success is claimed.

Evidence ignored build/qa/native-watchdog/pytest-final.log SHA256b6797c99d4a11fa01dcaf849c576915720eda0bae2d562b5084a723eecf7cf60. Existing pytest environment9.1.1 read/used only, no software installed. No GPU, C++ compiler, Portage merge, laptop heavy, restart or config/world change. README and primary recovery docs describe the exact endpoint/unit choice and compatibility; no broad redesign/new service/storage introduced.

Requested next action: independently review exact1aea0b7, integrate on Gabbee main, rerun focused40 gate, then supply accepted integrated source pin to the prepared overlay recipe. Signed build-only Gabbee output remains deferred until that source decision. Root owns final installs/core/fork source qualification.
