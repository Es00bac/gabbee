"""Interpreter backed by the user's signed-in Codex CLI.

Uses ``codex app-server``, the JSON-RPC interface OpenAI ships for embedding
Codex in other programs, over the child's stdin/stdout. Gabbee never reads or
copies the Codex credentials: the Codex process authenticates itself exactly
as it does in a terminal, and the request counts against the same ChatGPT
plan. One server is kept warm between commands (a cold ``codex exec`` took
7-10 s on the development machine, a warm turn about 2 s) and is shut down
after a quiet period.

Each command runs in its own ephemeral thread so no transcript or window list
carries over into the next command or is written to Codex's session history.
"""

from __future__ import annotations

import json
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from .interpreters import InterpreterError

DEFAULT_MODEL = "gpt-5.6-luna"
DEFAULT_EFFORT = "low"
IDLE_SECONDS = 900.0
START_TIMEOUT = 20.0
CLIENT_INFO = {"name": "gabbee", "title": "Gabbee voice commands", "version": "1"}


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
        popen: Callable[..., Any] = subprocess.Popen,
        idle_seconds: float = IDLE_SECONDS,
    ) -> None:
        self.model = model.strip()
        self.effort = effort.strip() or DEFAULT_EFFORT
        self._workdir = workdir
        self._binary = binary
        self._popen = popen
        self._idle_seconds = idle_seconds
        self._call_lock = threading.Lock()   # one command at a time
        self._state_lock = threading.Lock()  # process handle and id counter
        self._process: Any = None
        self._responses: dict[int, queue.Queue] = {}
        self._events: queue.Queue = queue.Queue()
        self._next_id = 0
        self._idle_timer: threading.Timer | None = None
        self._model_refused = False

    # -- availability and lifetime ------------------------------------------

    def _executable(self) -> str | None:
        return self._binary or shutil.which("codex")

    def available(self) -> tuple[bool, str]:
        if not self._executable():
            return False, "The Codex CLI is not installed."
        return True, ""

    def prewarm(self) -> None:
        if self._running():
            return

        def warm() -> None:
            if self._call_lock.acquire(blocking=False):
                try:
                    self._ensure_started(time.monotonic() + START_TIMEOUT)
                except InterpreterError:
                    pass
                finally:
                    self._call_lock.release()

        threading.Thread(target=warm, name="gabbee-codex-warm", daemon=True).start()

    def _running(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

    def close(self) -> None:
        with self._state_lock:
            process, self._process = self._process, None
            timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.terminate()
            process.wait(timeout=3)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    def _arm_idle_timer(self) -> None:
        with self._state_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
            timer = threading.Timer(self._idle_seconds, self._idle_close)
            timer.daemon = True
            self._idle_timer = timer
        timer.start()

    def _idle_close(self) -> None:
        if self._call_lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._call_lock.release()

    # -- wire ----------------------------------------------------------------

    def _ensure_started(self, deadline: float) -> None:
        if self._running():
            return
        executable = self._executable()
        if not executable:
            raise InterpreterError("The Codex CLI is not installed.")
        self.close()
        try:
            self._workdir.mkdir(parents=True, exist_ok=True)
            process = self._popen(
                [executable, "app-server"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, cwd=str(self._workdir),
            )
        except OSError as exc:
            raise InterpreterError(f"Codex could not be started: {exc}") from exc
        with self._state_lock:
            self._process = process
            self._responses = {}
            self._events = queue.Queue()
        threading.Thread(target=self._read, args=(process,), name="gabbee-codex-reader", daemon=True).start()
        self._call("initialize", {"clientInfo": CLIENT_INFO}, deadline)
        self._send({"method": "initialized"})

    def _send(self, message: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise InterpreterError("Codex is not running.")
        try:
            process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
            process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise InterpreterError("Codex stopped unexpectedly.") from exc

    def _read(self, process: Any) -> None:
        events = self._events
        try:
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if "method" in message and "id" in message:
                    # AGENT-GUARD: the server is asking us to approve a tool,
                    # a command or a permission. A command interpreter grants
                    # none of them, ever.
                    try:
                        self._send({"id": message["id"], "error": {
                            "code": -32601, "message": "Gabbee grants no tool, command or permission requests."}})
                    except InterpreterError:
                        pass
                    continue
                if "id" in message:
                    waiter = self._responses.pop(message["id"], None)
                    if waiter is not None:
                        waiter.put(message)
                    continue
                events.put(message)
        except (OSError, ValueError):
            pass
        finally:
            events.put({"method": "gabbee/closed"})
            for waiter in list(self._responses.values()):
                waiter.put({"error": {"message": "Codex stopped unexpectedly."}})

    def _call(self, method: str, params: dict[str, Any], deadline: float) -> dict[str, Any]:
        with self._state_lock:
            self._next_id += 1
            request_id = self._next_id
            waiter: queue.Queue = queue.Queue(maxsize=1)
            self._responses[request_id] = waiter
        self._send({"id": request_id, "method": method, "params": params})
        try:
            message = waiter.get(timeout=max(0.05, deadline - time.monotonic()))
        except queue.Empty:
            self._responses.pop(request_id, None)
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
        self._ensure_started(min(deadline, time.monotonic() + START_TIMEOUT))
        thread_params: dict[str, Any] = {
            "baseInstructions": instructions,
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "cwd": str(self._workdir),
        }
        if self.model and not self._model_refused:
            thread_params["model"] = self.model
        started = self._call("thread/start", thread_params, deadline)
        thread = started.get("thread")
        thread_id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(thread_id, str) or not thread_id:
            raise InterpreterError("Codex did not open a thread.")
        # Drop notifications left over from an earlier command.
        while True:
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
        self._call("turn/start", {
            "threadId": thread_id,
            "input": [{"type": "text", "text": request}],
            "outputSchema": schema,
            "effort": self.effort,
        }, deadline)
        answer = ""
        while True:
            try:
                message = self._events.get(timeout=max(0.05, deadline - time.monotonic()))
            except queue.Empty:
                raise InterpreterError("Codex took too long to answer.") from None
            method = message.get("method")
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            if method == "gabbee/closed":
                raise InterpreterError("Codex stopped unexpectedly.")
            if params.get("threadId") not in (None, thread_id):
                continue
            if method == "item/completed":
                item = params.get("item")
                if isinstance(item, dict) and item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                    answer = item["text"]
            elif method == "error" and params.get("willRetry") is False:
                raise InterpreterError(self._error_text(params.get("error")))
            elif method == "turn/completed":
                turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                if turn.get("status") not in (None, "completed"):
                    raise InterpreterError(self._error_text(turn.get("error")))
                if not answer:
                    for item in turn.get("items") or []:
                        if isinstance(item, dict) and item.get("type") == "agentMessage":
                            answer = str(item.get("text") or answer)
                if not answer:
                    raise InterpreterError("Codex returned no answer.")
                return answer

    @staticmethod
    def _error_text(error: Any) -> str:
        message = error.get("message") if isinstance(error, dict) else None
        return f"Codex could not answer: {str(message or 'unknown error')[:200]}"
