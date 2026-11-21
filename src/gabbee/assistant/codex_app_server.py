"""Interpreter backed by the user's signed-in Codex CLI.

Uses ``codex app-server``, the JSON-RPC interface OpenAI ships for embedding
Codex in other programs, over the child's stdin/stdout. Gabbee never reads or
copies the Codex credentials: the Codex process authenticates itself exactly
as it does in a terminal, and the request counts against the same ChatGPT
plan. One server is kept warm between commands (a cold ``codex exec`` took
7-10 s on the development machine, a warm turn 3-5 s) and is shut down after a
quiet period. Each command runs in its own ephemeral thread, so no transcript
or window list carries into the next command or into Codex's session history.

AGENT-GUARD: Codex is an agent harness, and a normal Codex thread can run
commands and call every tool server and app the user has connected (mail,
browser, a code REPL). This interpreter must be a pure text-in, JSON-out
model call, because its prompt contains untrusted window titles. Three layers
keep it that way, and all three must stay:

1. The server is started with the tool-bearing features off and every
   configured MCP server disabled by name, and it is USED only after it has
   itself reported, through ``mcpServerStatus/list``, that no server offers a
   tool and that every server it lists is one we disabled. If that cannot be
   established the interpreter refuses to run.
2. The thread is read-only with approvals off, and any request the server
   sends us (an approval, a permission, a question) is answered with an error.
3. If anything other than a plain message or reasoning item appears in the
   event stream anyway, the server is killed at once and the command fails.

The residual: the built-in shell tool cannot be removed, so a model that
ignored its instructions could start a read-only, network-less command in the
instant before layer 3 kills the server.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import re
import select
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from .interpreters import InterpreterError

DEFAULT_MODEL = "gpt-5.6-luna"
DEFAULT_EFFORT = "low"
IDLE_SECONDS = 900.0
START_TIMEOUT = 25.0
CLIENT_INFO = {"name": "gabbee", "title": "Gabbee voice commands", "version": "1"}

# Features that give a thread tools, apps, plugins, sub-agents or a browser.
DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "apps", "plugins", "remote_plugin", "plugin_sharing",
    "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use",
    "multi_agent", "image_generation", "view_image", "goals", "hooks", "skill_search",
    "tool_suggest", "in_app_browser", "in_app_local_automation", "sleep_tool", "code_mode_host",
)
# The only thread items a pure text answer produces. Anything else (a command,
# a tool call, a sub-agent, an item type added by a later Codex) means the
# model reached for a tool, and is treated as one: an allowlist, so an unknown
# item fails closed.
ANSWER_ITEMS = frozenset({"userMessage", "agentMessage", "reasoning"})
_SERVER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


@dataclass(slots=True)
class _Server:
    """One child process and everything that belongs to it and only it."""

    process: Any
    responses: dict[int, queue.Queue] = field(default_factory=dict)
    events: queue.Queue = field(default_factory=queue.Queue)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 0
    ready: bool = False

    def alive(self) -> bool:
        return self.process.poll() is None


class CodexAppServerInterpreter:
    name = "codex"
    label = "Codex (ChatGPT sign-in)"

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        effort: str = DEFAULT_EFFORT,
        workdir: Path,
        binary: str | None = None,
        run: Callable[..., Any] = subprocess.run,
        popen: Callable[..., Any] = subprocess.Popen,
        idle_seconds: float = IDLE_SECONDS,
    ) -> None:
        self.model = model.strip()
        self.effort = effort.strip() or DEFAULT_EFFORT
        self._workdir = workdir
        self._binary = binary
        self._popen = popen
        self._run = run
        self._idle_seconds = idle_seconds
        self._call_lock = threading.Lock()   # one command (or warm-up) at a time
        self._state_lock = threading.Lock()  # the server handle and idle timer
        self._server: _Server | None = None
        self._idle_timer: threading.Timer | None = None
        self._model_refused = False
        # MCP servers to disable by name on every start: the ones the CLI
        # lists from the user's configuration, plus any a server reported.
        self._disable_servers: set[str] = set()

    def _configured_servers(self, executable: str) -> set[str]:
        """Names of the user's configured MCP servers, without starting any.

        ``codex mcp list`` only reads configuration. With the same features
        off as the server we start, it leaves out plugin-provided servers,
        which those switches already remove and which cannot be disabled by
        name. Best effort: whatever this misses, ``_ensure_started`` still
        finds through the running server and refuses to proceed past.
        """

        argv = [executable, "mcp", "list", "--json"]
        for feature in DISABLED_FEATURES:
            argv += ["--disable", feature]
        try:
            done = self._run(argv, capture_output=True, text=True, timeout=5, check=False,
                             cwd=str(self._workdir))
            rows = json.loads(done.stdout) if done.returncode == 0 else []
        except (OSError, ValueError, subprocess.SubprocessError):
            return set()
        if not isinstance(rows, list):
            return set()
        return {row["name"] for row in rows
                if isinstance(row, dict) and isinstance(row.get("name"), str) and _SERVER_NAME.fullmatch(row["name"])}

    # -- availability and lifetime ------------------------------------------

    def _executable(self) -> str | None:
        return self._binary or shutil.which("codex")

    def available(self) -> tuple[bool, str]:
        if not self._executable():
            return False, "The Codex CLI is not installed."
        return True, ""

    def _running(self) -> bool:
        server = self._server
        return server is not None and server.ready and server.alive()

    def prewarm(self) -> None:
        """Start the server in the background; never blocks the caller."""

        if self._running():
            return

        def warm() -> None:
            if not self._call_lock.acquire(blocking=False):
                return
            try:
                self._ensure_started(time.monotonic() + START_TIMEOUT)
            except InterpreterError:
                self.close()  # never leave a half-started server behind
            finally:
                self._call_lock.release()
            if self._running():
                self._arm_idle_timer()

        threading.Thread(target=warm, name="gabbee-codex-warm", daemon=True).start()

    def close(self) -> None:
        with self._state_lock:
            server, self._server = self._server, None
            timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()
        if server is not None:
            self._stop(server)

    @staticmethod
    def _stop(server: _Server) -> None:
        process = server.process
        # Wait for an in-flight write to finish before the descriptor is
        # closed: a writer left holding a closed (and soon reused) descriptor
        # number could otherwise write into another process's pipe.
        locked = server.lock.acquire(timeout=2)
        try:
            if process.stdin is not None:
                process.stdin.close()
        except OSError:
            pass
        finally:
            if locked:
                server.lock.release()
        for stop in (process.terminate, process.kill):
            if process.poll() is not None:
                break
            try:
                stop()
                process.wait(timeout=2)
            except Exception:
                continue

    def _arm_idle_timer(self) -> None:
        timer = threading.Timer(self._idle_seconds, self._idle_close)
        timer.daemon = True
        with self._state_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
            self._idle_timer = timer
        timer.start()

    def _idle_close(self) -> None:
        if self._call_lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._call_lock.release()

    # -- starting a locked-down server ---------------------------------------

    def _argv(self, executable: str, servers: set[str]) -> list[str]:
        argv = [executable, "app-server"]
        for feature in DISABLED_FEATURES:
            argv += ["--disable", feature]
        for name in sorted(servers):
            argv += ["-c", f"mcp_servers.{name}.enabled=false"]
        argv += ["-c", 'web_search="disabled"']
        return argv

    def _spawn(self, deadline: float, servers: set[str]) -> _Server:
        executable = self._executable()
        if not executable:
            raise InterpreterError("The Codex CLI is not installed.")
        try:
            self._workdir.mkdir(parents=True, exist_ok=True)
            process = self._popen(
                self._argv(executable, servers),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=str(self._workdir),
            )
        except OSError as exc:
            raise InterpreterError(f"Codex could not be started: {exc}") from exc
        server = _Server(process)
        with self._state_lock:
            # Visible to close() from now on, so a shutdown during start-up
            # cannot leave the child behind. Not usable until ``ready``.
            self._server = server
        try:
            # Writes are bounded by a deadline, so a child that stops reading
            # cannot hold the command lock forever.
            os.set_blocking(process.stdin.fileno(), False)
        except (OSError, ValueError, AttributeError):
            pass
        threading.Thread(target=self._read, args=(server,), name="gabbee-codex-reader", daemon=True).start()
        try:
            self._call(server, "initialize", {"clientInfo": CLIENT_INFO}, deadline)
            self._send(server, {"method": "initialized"}, deadline)
        except InterpreterError:
            self.close()
            raise
        return server

    def _tool_servers(self, server: _Server, deadline: float) -> tuple[list[str], list[str]]:
        """(every MCP server Codex lists, the ones that offer at least one tool)."""

        listed: list[str] = []
        offering: list[str] = []
        cursor: Any = None
        for _page in range(8):
            params = {"cursor": cursor} if cursor else {}
            listing = self._call(server, "mcpServerStatus/list", params, deadline)
            rows = listing.get("data")
            if not isinstance(rows, list):
                raise InterpreterError("Codex did not report its tool servers; refusing to use it.")
            for row in rows:
                if not isinstance(row, dict):
                    raise InterpreterError("Codex did not report its tool servers; refusing to use it.")
                name = str(row.get("name", ""))
                listed.append(name)
                if row.get("tools"):
                    offering.append(name)
            cursor = listing.get("nextCursor")
            if not cursor:
                return listed, offering
        raise InterpreterError("Codex lists too many tool servers to verify; refusing to use it.")

    def _ensure_started(self, deadline: float) -> _Server:
        server = self._server
        if server is not None and server.ready and server.alive():
            return server
        self.close()
        # Normally one start, with the configured servers already disabled.
        # A second is made only if the running server lists one the CLI did
        # not, with that one disabled too.
        # AGENT-GUARD: a server is used only when Codex lists no tool at all
        # AND every server it lists was disabled by us. "No tools yet" from a
        # server that is still starting is therefore never enough.
        executable = self._executable()
        if not executable:
            raise InterpreterError("The Codex CLI is not installed.")
        try:
            self._workdir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise InterpreterError(f"Codex could not be started: {exc}") from exc
        disable = self._disable_servers | self._configured_servers(executable)
        for _attempt in range(2):
            server = self._spawn(deadline, disable)
            try:
                listed, offering = self._tool_servers(server, deadline)
            except InterpreterError:
                self.close()
                raise
            if not offering and set(listed) <= disable:
                server.ready = True
                # Kept only once a start with these names verified, so a name
                # Codex cannot disable never poisons later starts.
                self._disable_servers = disable
                return server
            self.close()
            named = {name for name in listed if _SERVER_NAME.fullmatch(name)}
            if len(named) != len(set(listed)) or named <= disable:
                break
            disable = disable | named
        raise InterpreterError(
            "Codex still has tool servers enabled, so it is not safe to use for voice commands.")

    # -- wire ----------------------------------------------------------------

    @staticmethod
    def _send(server: _Server, message: dict[str, Any], deadline: float) -> None:
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        stream = server.process.stdin
        try:
            descriptor = stream.fileno()
            with server.lock:
                view = memoryview(data)
                while view:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise InterpreterError("Codex stopped reading requests.")
                    _readable, writable, _errors = select.select([], [descriptor], [], min(remaining, 1.0))
                    if not writable:
                        continue
                    try:
                        written = os.write(descriptor, view)
                    except BlockingIOError:
                        continue
                    view = view[written:]
        except (OSError, ValueError, AttributeError) as exc:
            raise InterpreterError("Codex stopped unexpectedly.") from exc

    def _read(self, server: _Server) -> None:
        """Reader for exactly this server; it never touches another one's state."""

        try:
            for raw in server.process.stdout:
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if "method" in message and "id" in message:
                    # AGENT-GUARD: the server is asking us to approve a tool,
                    # a command or a permission. This interpreter grants none.
                    try:
                        self._send(server, {"id": message["id"], "error": {
                            "code": -32601, "message": "Gabbee grants no tool, command or permission requests."}},
                            time.monotonic() + 2)
                    except InterpreterError:
                        pass
                    continue
                if "id" in message:
                    waiter = server.responses.pop(message["id"], None)
                    if waiter is not None:
                        waiter.put(message)
                    continue
                server.events.put(message)
        except (OSError, ValueError):
            pass
        finally:
            server.events.put({"method": "gabbee/closed"})
            for waiter in list(server.responses.values()):
                waiter.put({"error": {"message": "Codex stopped unexpectedly."}})

    def _call(self, server: _Server, method: str, params: dict[str, Any], deadline: float) -> dict[str, Any]:
        with server.lock:
            server.next_id += 1
            request_id = server.next_id
            waiter: queue.Queue = queue.Queue(maxsize=1)
            server.responses[request_id] = waiter
        self._send(server, {"id": request_id, "method": method, "params": params}, deadline)
        try:
            message = waiter.get(timeout=max(0.05, deadline - time.monotonic()))
        except queue.Empty:
            server.responses.pop(request_id, None)
            raise InterpreterError("Codex did not answer in time.") from None
        if "error" in message:
            detail = message["error"].get("message", "request refused") if isinstance(message["error"], dict) else ""
            raise InterpreterError(f"Codex refused {method}: {str(detail)[:200]}")
        result = message.get("result")
        return result if isinstance(result, dict) else {}

    # -- one command ----------------------------------------------------------

    def interpret(self, instructions: str, request: str, schema: dict[str, Any], timeout: float) -> str:
        deadline = time.monotonic() + timeout
        if not self._call_lock.acquire(timeout=max(0.05, timeout)):
            raise InterpreterError("Codex is still busy with the previous command.")
        try:
            try:
                return self._turn(instructions, request, schema, deadline)
            except InterpreterError as exc:
                if self._model_refused or not self.model or "model" not in str(exc).casefold():
                    raise
                # The configured small model is not offered to this account;
                # fall back to the account's own default for this session.
                self._model_refused = True
                return self._turn(instructions, request, schema, deadline)
        except InterpreterError:
            # A failed or timed-out server is not trusted for the next command.
            self.close()
            raise
        finally:
            self._call_lock.release()
            if self._running():
                self._arm_idle_timer()

    def _turn(self, instructions: str, request: str, schema: dict[str, Any], deadline: float) -> str:
        server = self._ensure_started(min(deadline, time.monotonic() + START_TIMEOUT))
        thread_params: dict[str, Any] = {
            "baseInstructions": instructions,
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "cwd": str(self._workdir),
        }
        if self.model and not self._model_refused:
            thread_params["model"] = self.model
        started = self._call(server, "thread/start", thread_params, deadline)
        thread = started.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str) or not thread_id:
            raise InterpreterError("Codex did not open a thread.")
        # Drop notifications left over from an earlier command.
        while True:
            try:
                server.events.get_nowait()
            except queue.Empty:
                break
        self._call(server, "turn/start", {
            "threadId": thread_id,
            "input": [{"type": "text", "text": request}],
            "outputSchema": schema,
            "effort": self.effort,
        }, deadline)
        answer = ""
        while True:
            try:
                message = server.events.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                raise InterpreterError("Codex took too long to answer.") from None
            method = message.get("method")
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            if method == "gabbee/closed":
                raise InterpreterError("Codex stopped unexpectedly.")
            item = params.get("item") if isinstance(params.get("item"), dict) else {}
            if method in {"item/started", "item/completed"} and item.get("type") not in ANSWER_ITEMS:
                # Layer 3: kill first, explain afterwards.
                self._stop(server)
                raise InterpreterError("Codex tried to use a tool instead of answering; the command was dropped.")
            if params.get("threadId") not in (None, thread_id):
                continue
            if method == "item/completed":
                if item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                    answer = item["text"]
            elif method == "error" and params.get("willRetry") is False:
                raise InterpreterError(self._error_text(params.get("error")))
            elif method == "turn/completed":
                turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                if turn.get("status") not in (None, "completed"):
                    raise InterpreterError(self._error_text(turn.get("error")))
                if not answer:
                    for done in turn.get("items") or []:
                        if isinstance(done, dict) and done.get("type") == "agentMessage":
                            answer = str(done.get("text") or answer)
                if not answer:
                    raise InterpreterError("Codex returned no answer.")
                return answer

    @staticmethod
    def _error_text(error: Any) -> str:
        message = error.get("message") if isinstance(error, dict) else None
        return f"Codex could not answer: {str(message or 'unknown error')[:200]}"
