# Gabbee as a desktop service: no window, no tray, no wizard.
#
# AGENT-CONTRACT: this process exists to answer org.qindaqt.Voice1 and to hold
# the push-to-talk keys. The desktop owns every pixel of the interface -- the
# panel applet, the Settings > Voice route and the voice console are QindaQt's
# -- so nothing here is allowed to put a window on screen. gabbee-bar remains
# for desktops that have no voice UI of their own.

from __future__ import annotations

import signal
import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from .config import load_config
from .control import GabbeeControlService
from .controller import GabbeeController
from .push_to_talk import PushToTalkBindings
from .qindaqt_voice import QindaQtVoiceService
from .qindaqt_voice_configuration import QindaQtVoiceConfigurationService
from .window_management_client import WindowManagementClient
from .ui.global_shortcuts import shortcut_binding_factory_for_session
from .ui.sounds import FeedbackSounds


def main(argv: list[str] | None = None) -> int:
    _argv = argv or sys.argv
    try:
        config = load_config()
    except Exception as exc:
        print(f"Failed to load Gabbee configuration: {exc}", file=sys.stderr)
        return 1

    # A QApplication, not QCoreApplication: the clipboard mirror and the
    # delivery router's Qt paths need the GUI layer even though this process
    # never shows a window.
    app = QApplication(_argv)
    app.setApplicationName("Gabbee")
    app.setDesktopFileName("gabbee-bar")
    app.setQuitOnLastWindowClosed(False)

    try:
        controller = GabbeeController(config, sounds=FeedbackSounds())
    except Exception as exc:
        print(f"Failed to initialize Gabbee controller: {exc}", file=sys.stderr)
        return 1
    app.aboutToQuit.connect(controller.shutdown)

    control_service = GabbeeControlService(controller)
    if not control_service.open():
        print(
            "Warning: desktop-wide compositor shortcuts cannot reach Gabbee; "
            "another Gabbee instance may already be running.",
            file=sys.stderr,
        )
    app.aboutToQuit.connect(control_service.close)

    voice_service = QindaQtVoiceService(controller, config)
    voice_available = voice_service.open()
    if not voice_available:
        print(
            "Note: the QindaQt voice applet cannot reach Gabbee; another "
            "org.qindaqt.Voice1 provider may already own that name.",
            file=sys.stderr,
        )
    configuration_service = None
    if voice_available:
        configuration_service = QindaQtVoiceConfigurationService(
            controller, config, voice_service.connection)
        if not configuration_service.open():
            print("Warning: Voice credential configuration is unavailable.", file=sys.stderr)
        app.aboutToQuit.connect(configuration_service.close)
    window_management_client = None
    if voice_available:
        # AGENT-CONTRACT: the native broker authenticates the unique bus owner
        # that exports Voice1, so this client must use that exact connection.
        window_management_client = WindowManagementClient(voice_service.connection, app)
        controller.set_window_management_client(window_management_client)
        app.aboutToQuit.connect(window_management_client.close)
    app.aboutToQuit.connect(voice_service.close)

    shortcuts = PushToTalkBindings(
        controller,
        toggle_shortcut=config.toggle_shortcut,
        command_shortcut=config.command_shortcut,
        binding_factory=shortcut_binding_factory_for_session(),
    )
    shortcuts.start()
    app.aboutToQuit.connect(shortcuts.close)

    # AGENT-GUARD: a service is stopped with a signal, not by closing a window.
    # Python only runs its handlers between bytecodes, so the timer gives the
    # interpreter a chance to notice one while Qt owns the loop.
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    wake = QTimer()
    wake.start(500)
    wake.timeout.connect(lambda: None)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
