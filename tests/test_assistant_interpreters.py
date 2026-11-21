from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import types

import pytest

from gabbee.assistant.anthropic_messages import AnthropicInterpreter
from gabbee.assistant.codex_app_server import CodexAppServerInterpreter
from gabbee.assistant.interpreters import InterpreterError
from gabbee.assistant.plan import plan_schema

FAKE = Path(__file__).with_name("fake_codex_app_server.py")


def codex(tmp_path, mode, **kwargs):
    log = tmp_path / "wire.jsonl"

    launches = []

    def popen(argv, **options):
        assert argv[:2] == ["codex", "app-server"]
        launches.append(argv[2:])
        environment = {"FAKE_CODEX_MODE": mode, "FAKE_CODEX_LOG": str(log), "PATH": "/usr/bin:/bin"}
        return subprocess.Popen([sys.executable, str(FAKE), *argv[2:]], env=environment, **options)

    listed = kwargs.pop("configured", [])

    def run(argv, **_options):
        assert argv[:4] == ["codex", "mcp", "list", "--json"] and "--disable" in argv
        return subprocess.CompletedProcess(argv, 0, json.dumps([{"name": name} for name in listed]), "")

    interpreter = CodexAppServerInterpreter(workdir=tmp_path / "work", binary="codex", popen=popen, run=run,
                                            **kwargs)
    interpreter.launches = launches  # type: ignore[attr-defined]
    return interpreter, log


def wire(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()]


def test_codex_turn_is_ephemeral_read_only_and_schema_constrained(tmp_path):
    interpreter, log = codex(tmp_path, "ok", model="gpt-small", effort="low")
    try:
        assert interpreter.available() == (True, "")
        answer = interpreter.interpret("INSTRUCTIONS", "COMMAND 'volume up'", plan_schema(), 10)
        assert json.loads(answer) == {"steps": [], "say": "COMMAND 'volume up'"}
        assert json.loads(interpreter.interpret("INSTRUCTIONS", "second", plan_schema(), 10))["say"] == "second"
    finally:
        interpreter.close()
    sent = wire(log)
    methods = [message.get("method") for message in sent]
    assert methods == ["initialize", "initialized", "mcpServerStatus/list", "thread/start", "turn/start",
                       "thread/start", "turn/start"]
    sent = [message for message in sent if message.get("method") != "mcpServerStatus/list"]
    thread = sent[2]["params"]
    assert thread["baseInstructions"] == "INSTRUCTIONS" and thread["model"] == "gpt-small"
    assert (thread["sandbox"], thread["approvalPolicy"], thread["ephemeral"]) == ("read-only", "never", True)
    assert thread["cwd"] == str(tmp_path / "work") and "serviceTier" not in thread
    turn = sent[3]["params"]
    assert turn["outputSchema"] == plan_schema() and turn["effort"] == "low"
    assert turn["input"] == [{"type": "text", "text": "COMMAND 'volume up'"}]
    assert sent[4]["params"]["ephemeral"] is True  # a fresh thread per command


def test_codex_answer_can_come_from_the_completed_turn_items(tmp_path):
    interpreter, _log = codex(tmp_path, "items-only")
    try:
        assert json.loads(interpreter.interpret("I", "hello", {}, 10))["say"] == "hello"
    finally:
        interpreter.close()


def test_codex_never_grants_a_server_request(tmp_path):
    interpreter, log = codex(tmp_path, "approval")
    try:
        interpreter.interpret("I", "x", {}, 10)
    finally:
        interpreter.close()
    reply = next(entry["approval_reply"] for entry in wire(log) if "approval_reply" in entry)
    assert reply["id"] == 9001 and "error" in reply and "result" not in reply


@pytest.mark.parametrize("mode,fragment", [("failed", "usage limit reached"), ("die", "stopped unexpectedly"),
                                           ("hang", "too long")])
def test_codex_failures_are_reported_and_the_server_is_not_reused(tmp_path, mode, fragment):
    interpreter, _log = codex(tmp_path, mode)
    with pytest.raises(InterpreterError, match=fragment):
        interpreter.interpret("I", "x", {}, 1.5 if mode == "hang" else 10)
    assert not interpreter._running()


def test_codex_starts_with_tool_features_off_and_web_search_disabled(tmp_path):
    interpreter, _log = codex(tmp_path, "ok")
    try:
        interpreter.interpret("I", "x", {}, 10)
    finally:
        interpreter.close()
    flags = interpreter.launches[0]
    disabled = [flags[index + 1] for index, flag in enumerate(flags) if flag == "--disable"]
    assert {"apps", "plugins", "shell_tool", "browser_use", "computer_use", "multi_agent"} <= set(disabled)
    assert flags[-2:] == ["-c", 'web_search="disabled"']


def test_codex_disables_tool_servers_by_name_and_verifies_before_use(tmp_path):
    interpreter, log = codex(tmp_path, "mcp")
    try:
        assert json.loads(interpreter.interpret("I", "x", {}, 15))["say"] == "x"
        interpreter.close()
        interpreter.interpret("I", "y", {}, 15)  # the name is remembered: one start
    finally:
        interpreter.close()
    assert len(interpreter.launches) == 3
    assert "mcp_servers" not in " ".join(interpreter.launches[0])
    for later in interpreter.launches[1:]:
        # Every listed server is disabled by name, including the one that
        # reported no tools: "none yet" may only mean "still starting".
        assert later[-6:-2] == ["-c", "mcp_servers.node_repl.enabled=false", "-c", "mcp_servers.quiet.enabled=false"]
    methods = [message.get("method") for message in wire(log)]
    assert methods.index("thread/start") > [i for i, m in enumerate(methods) if m == "mcpServerStatus/list"][1]


def test_codex_disables_configured_servers_up_front_without_starting_them(tmp_path):
    interpreter, _log = codex(tmp_path, "mcp", configured=["node_repl", "quiet", "bad name", "-c"])
    try:
        interpreter.interpret("I", "x", {}, 15)
    finally:
        interpreter.close()
    assert len(interpreter.launches) == 1  # no discovery start: the user's tool servers never run for us
    assert interpreter.launches[0][-6:-2] == ["-c", "mcp_servers.node_repl.enabled=false",
                                              "-c", "mcp_servers.quiet.enabled=false"]


def test_codex_does_not_keep_server_names_from_a_start_that_failed_verification(tmp_path):
    stuck, _log = codex(tmp_path, "mcp-stuck")
    with pytest.raises(InterpreterError):
        stuck.interpret("I", "x", {}, 15)
    assert stuck._disable_servers == set()


@pytest.mark.parametrize("mode", ["mcp-stuck", "mcp-unnamed"])
def test_codex_refuses_to_run_while_any_tool_server_stays_enabled(tmp_path, mode):
    interpreter, log = codex(tmp_path, mode)
    with pytest.raises(InterpreterError, match="tool servers enabled"):
        interpreter.interpret("I", "x", {}, 15)
    assert not interpreter._running()
    assert "thread/start" not in [message.get("method") for message in wire(log)]


@pytest.mark.parametrize("mode", ["tool", "unknown-item"])
def test_codex_tool_attempt_kills_the_server_and_fails_the_command(tmp_path, mode):
    interpreter, _log = codex(tmp_path, mode)
    started = __import__("time").monotonic()
    with pytest.raises(InterpreterError, match="tried to use a tool"):
        interpreter.interpret("I", "x", {}, 20)
    assert __import__("time").monotonic() - started < 10
    assert not interpreter._running()


def test_codex_prewarm_cleans_up_a_server_that_never_initializes(tmp_path, monkeypatch):
    monkeypatch.setattr("gabbee.assistant.codex_app_server.START_TIMEOUT", 1.0)
    interpreter, _log = codex(tmp_path, "slow-init")
    interpreter.prewarm()
    deadline = __import__("time").monotonic() + 8
    while interpreter._call_lock.locked() or not interpreter.launches:
        assert __import__("time").monotonic() < deadline
        __import__("time").sleep(0.05)
    assert interpreter._server is None and not interpreter._running()


def test_codex_prewarm_leaves_a_ready_server_with_an_idle_timer(tmp_path):
    interpreter, _log = codex(tmp_path, "ok", idle_seconds=0.4)
    try:
        interpreter.prewarm()
        deadline = __import__("time").monotonic() + 8
        while not interpreter._running():
            assert __import__("time").monotonic() < deadline
            __import__("time").sleep(0.05)
        process = interpreter._server.process
        while interpreter._server is not None:
            assert __import__("time").monotonic() < deadline
            __import__("time").sleep(0.05)
        process.wait(timeout=5)  # idle shutdown terminates and reaps the child
    finally:
        interpreter.close()


def test_codex_falls_back_to_the_account_model_when_the_small_one_is_refused(tmp_path):
    interpreter, log = codex(tmp_path, "model-refused", model="gpt-x")
    try:
        assert json.loads(interpreter.interpret("I", "again", {}, 10))["say"] == "again"
    finally:
        interpreter.close()
    starts = [message["params"] for message in wire(log) if message.get("method") == "thread/start"]
    assert "model" in starts[0] and "model" not in starts[1]


def test_codex_unavailable_without_the_cli(tmp_path, monkeypatch):
    monkeypatch.setattr("gabbee.assistant.codex_app_server.shutil.which", lambda _name: None)
    interpreter = CodexAppServerInterpreter(workdir=tmp_path)
    assert interpreter.available() == (False, "The Codex CLI is not installed.")
    with pytest.raises(InterpreterError):
        interpreter.interpret("I", "x", {}, 1)


class FakeAnthropic:
    def __init__(self, response=None, error=None):
        self.requests = []
        self.options = []
        self.constructed = []
        self._response = response
        self._error = error
        self.messages = self

    def factory(self, **kwargs):
        self.constructed.append(kwargs)
        return self

    def with_options(self, **kwargs):
        self.options.append(kwargs)
        return self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if self._error:
            raise self._error
        return self._response


def reply(text="{}", stop_reason="end_turn"):
    return types.SimpleNamespace(stop_reason=stop_reason, content=[
        types.SimpleNamespace(type="thinking", thinking=""), types.SimpleNamespace(type="text", text=text)])


def test_anthropic_request_shape_and_reply():
    fake = FakeAnthropic(reply('{"steps":[],"say":"hi"}'))
    interpreter = AnthropicInterpreter(api_key=lambda: "sk-test", client_factory=fake.factory)
    assert interpreter.available() == (True, "")
    assert interpreter.interpret("INSTRUCTIONS", "REQUEST", plan_schema(), 9.0) == '{"steps":[],"say":"hi"}'
    assert fake.constructed == [{"api_key": "sk-test", "max_retries": 0}] and fake.options == [{"timeout": 9.0}]
    request = fake.requests[0]
    assert request["model"] == "claude-haiku-5-5" and request["max_tokens"] >= 2048
    assert request["system"] == [{"type": "text", "text": "INSTRUCTIONS", "cache_control": {"type": "ephemeral"}}]
    assert request["messages"] == [{"role": "user", "content": "REQUEST"}]
    assert request["output_config"] == {"effort": "low",
                                        "format": {"type": "json_schema", "schema": plan_schema()}}
    assert "temperature" not in request and "thinking" not in request and "tool_choice" not in request


@pytest.mark.parametrize("response,fragment", [(reply(stop_reason="refusal"), "declined"),
                                               (reply(stop_reason="max_tokens"), "ran out of room"),
                                               (types.SimpleNamespace(stop_reason="end_turn", content=[]), "no answer")])
def test_anthropic_unusable_replies(response, fragment):
    interpreter = AnthropicInterpreter(api_key=lambda: "k", client_factory=FakeAnthropic(response).factory)
    with pytest.raises(InterpreterError, match=fragment):
        interpreter.interpret("I", "R", {}, 5)


def test_anthropic_needs_a_key_and_wraps_errors():
    missing = AnthropicInterpreter(api_key=lambda: None, client_factory=FakeAnthropic(reply()).factory)
    assert missing.available() == (False, "No Anthropic API key is configured.")
    with pytest.raises(InterpreterError, match="No Anthropic API key"):
        missing.interpret("I", "R", {}, 5)
    broken = AnthropicInterpreter(api_key=lambda: "k", client_factory=FakeAnthropic(error=OSError("x")).factory)
    with pytest.raises(InterpreterError, match="OSError"):
        broken.interpret("I", "R", {}, 5)


def test_anthropic_older_sdk_without_the_output_config_keyword():
    class OldSdk(FakeAnthropic):
        def create(self, **kwargs):
            if "output_config" in kwargs:
                raise TypeError("unexpected keyword argument 'output_config'")
            return super().create(**kwargs)

    fake = OldSdk(reply('{"steps":[],"say":""}'))
    interpreter = AnthropicInterpreter(api_key=lambda: "k", client_factory=fake.factory)
    assert interpreter.interpret("I", "R", {"type": "object"}, 5) == '{"steps":[],"say":""}'
    assert fake.requests[0]["extra_body"] == {
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}}
