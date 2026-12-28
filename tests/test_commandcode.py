"""The Command Code provider: opt-in, headless (`cmd -p`), and never a silent
fallback to Claude or Codex. Prompts travel on stdin in an empty temp folder;
the NDJSON result frame supplies the text and token usage; persistent failures
pause the provider instead of retrying forever."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

import pytest
import pytest_asyncio
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

import sellbird.brain as brain_mod
import sellbird.commandcode as cc
import sellbird.dashboard as dash
from sellbird.brain import Brain
from sellbird.commandcode import (
    CommandCodeClient,
    CommandCodeError,
    CommandCodeResult,
    build_command,
    check_cli,
    missing_flags,
    parse_output,
)
from sellbird.config import BrainConfig, SellbirdConfig
from sellbird.state import StateManager


@pytest_asyncio.fixture
async def state():
    with tempfile.TemporaryDirectory() as tmpdir:
        sm = StateManager(os.path.join(tmpdir, "test.db"))
        await sm.init_db()
        yield sm


# ── config ──


def test_brain_config_accepts_commandcode():
    cfg = BrainConfig(provider=" CommandCode ", model="tencent/hy4.1-flash",
                      reasoning_effort="HIGH")
    assert (cfg.provider, cfg.model, cfg.reasoning_effort) == (
        "commandcode", "tencent/hy4.1-flash", "high")
    base = {
        "persona": {"name": "H", "company": "A", "role": "B", "email": "e",
                    "linkedin": "", "tone": "t"},
        "product": {"name": "P", "description": "D", "pricing": "$1",
                    "key_benefits": [], "objection_responses": {}},
        "icp": {"industries": [], "company_size": "", "titles": [], "geography": []},
    }
    assert SellbirdConfig(**base, brain={"provider": "commandcode"}).brain.provider == "commandcode"
    with pytest.raises(ValidationError):
        BrainConfig(provider="gemini")


# ── command line and output parsing ──


def test_build_command_uses_headless_json_and_stdin_friendly_flags():
    cmd = build_command("/usr/local/bin/cmd")
    assert cmd[0] == "/usr/local/bin/cmd"
    assert "-p" in cmd and "--output-format" in cmd and "json" in cmd
    assert "--skip-onboarding" in cmd
    assert "--model" not in cmd and "--effort" not in cmd

    cmd = build_command("/usr/local/bin/cmd", model="tencent/hy4.1-flash", effort="high")
    assert cmd[cmd.index("--model") + 1] == "tencent/hy4.1-flash"
    assert cmd[cmd.index("--effort") + 1] == "high"


def test_parse_output_ignores_events_and_reads_result():
    event = {"type": "event", "event": {"type": "tool_running", "toolName": "read_file"}}
    final = {
        "type": "result", "subtype": "success", "sessionId": "sess-1",
        "stopReason": "end_turn", "durationMs": 42,
        "usage": {"inputTokens": 120, "outputTokens": 30,
                  "cacheReadTokens": 5, "cacheWriteTokens": 2},
        "finalText": "Hello there",
    }
    result = parse_output("\n".join([json.dumps(event), json.dumps(final)]), model="m")
    assert result == CommandCodeResult(
        text="Hello there", model="m", session_id="sess-1", duration_ms=42,
        usage={"input_tokens": 120, "output_tokens": 30,
               "cache_read_tokens": 5, "cache_creation_tokens": 2})


def test_parse_output_falls_back_to_plain_text():
    assert parse_output("plain answer").text == "plain answer"


@pytest.mark.parametrize("error, kind", [
    ("Not authenticated. Run cmd login.", "auth"),
    ("Rate limit exceeded", "usage_limit"),
    ("Insufficient credits", "usage_limit"),
    ("Something else broke", "transient"),
])
def test_parse_output_error_frame(error, kind):
    raw = json.dumps({"type": "result", "subtype": "error", "error": error,
                      "finalText": ""})
    with pytest.raises(CommandCodeError) as exc:
        parse_output(raw)
    assert exc.value.kind == kind


def test_parse_output_max_turns_is_not_retried():
    raw = json.dumps({"type": "result", "subtype": "max_turns", "finalText": ""})
    with pytest.raises(CommandCodeError) as exc:
        parse_output(raw)
    assert exc.value.kind == "max_turns" and exc.value.retryable is False


# ── CLI discovery / preflight ──


def test_missing_flags_reports_only_absent_ones():
    help_text = "  -p, --print [query]\n  --output-format <format>\n  --model <model>"
    assert missing_flags(help_text) == ["--skip-onboarding", "--effort"]
    assert missing_flags("\n".join(cc.REQUIRED_FLAGS)) == []


def test_check_cli_missing_and_outdated(monkeypatch):
    monkeypatch.setattr(cc, "find_commandcode", lambda env=None: None)
    with pytest.raises(CommandCodeError) as exc:
        check_cli()
    assert exc.value.kind == "setup" and "not found" in str(exc.value).lower()

    monkeypatch.setattr(cc, "find_commandcode", lambda env=None: "/fake/cmd")
    monkeypatch.setattr(cc, "_probe_help", lambda exe, env=None: "  --print")
    with pytest.raises(CommandCodeError) as exc:
        check_cli()
    assert exc.value.kind == "setup" and "--output-format" in str(exc.value)

    monkeypatch.setattr(cc, "_probe_help", lambda exe, env=None: "\n".join(cc.REQUIRED_FLAGS))
    assert check_cli() == "/fake/cmd"


# ── subprocess client ──


class _FakeProcess:
    def __init__(self, stdout=b"", stderr=b"", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.stdin_data = None
        self.killed = False

    async def communicate(self, data=None):
        self.stdin_data = data
        return self.stdout, self.stderr

    async def wait(self):
        return self.returncode

    def kill(self):
        self.killed = True


def _capture_exec(monkeypatch, fake):
    captured = {}

    async def fake_exec(*cmd, **kwargs):
        captured["cmd"] = list(cmd)
        captured["kwargs"] = kwargs
        captured["cwd_contents"] = os.listdir(kwargs["cwd"])
        captured["proc"] = fake
        return fake

    monkeypatch.setattr(brain_mod.asyncio, "create_subprocess_exec", fake_exec)
    return captured


@pytest.mark.asyncio
async def test_client_runs_headless_with_prompt_on_stdin(monkeypatch):
    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")
    final = json.dumps({"type": "result", "subtype": "success", "sessionId": "s1",
                        "durationMs": 10, "finalText": "ok",
                        "usage": {"inputTokens": 3, "outputTokens": 2}})
    fake = _FakeProcess(stdout=final.encode())
    captured = _capture_exec(monkeypatch, fake)

    result = await CommandCodeClient(model="tencent/hy4.1-flash", reasoning_effort="high").run(
        "hello prompt")
    assert result.text == "ok" and result.usage["output_tokens"] == 2
    assert captured["cmd"][:2] == ["/fake/cmd", "-p"]
    assert "hello prompt" not in captured["cmd"]
    assert fake.stdin_data == b"hello prompt"
    assert captured["cwd_contents"] == []


@pytest.mark.asyncio
async def test_client_auth_exit_code_is_not_retryable(monkeypatch):
    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")
    fake = _FakeProcess(stderr=b"Not authenticated. Run cmd login.", returncode=3)
    _capture_exec(monkeypatch, fake)
    with pytest.raises(CommandCodeError) as exc:
        await CommandCodeClient().run("hi")
    assert exc.value.kind == "auth" and exc.value.retryable is False


@pytest.mark.asyncio
async def test_client_timeout_kills_the_child(monkeypatch):
    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")

    class Slow(_FakeProcess):
        async def communicate(self, data=None):
            await asyncio.sleep(5)

    fake = Slow()
    _capture_exec(monkeypatch, fake)
    with pytest.raises(CommandCodeError) as exc:
        await CommandCodeClient().run("hi", timeout=0.02)
    assert exc.value.kind == "timeout" and exc.value.retryable is True
    assert fake.killed is True


# ── Brain integration ──


class _StubCommandCode:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.print = ("exe-v1",)

    def fingerprint(self):
        return self.print

    async def run(self, prompt, timeout, skip_if=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _cc_brain(state, outcomes):
    brain = Brain(state, BrainConfig(provider="commandcode"))
    brain.commandcode = _StubCommandCode(outcomes)
    return brain


@pytest.mark.asyncio
async def test_commandcode_brain_never_touches_claude_or_codex(state, monkeypatch):
    async def no_subprocess(*a, **k):
        raise AssertionError("Command Code brain must not run the Claude CLI")

    monkeypatch.setattr(brain_mod.asyncio, "create_subprocess_exec", no_subprocess)
    result = CommandCodeResult(
        text="hello", model="tencent/hy4.1-flash", session_id="sess-9", duration_ms=800,
        usage={"input_tokens": 10, "output_tokens": 4,
               "cache_read_tokens": 2, "cache_creation_tokens": 0})
    brain = _cc_brain(state, [result])
    assert type(brain.quota).__name__ == "CommandCodeQuotaClient"
    assert await brain.think("hi", agent="writer", task="draft") == "hello"

    assert await state.get_usage_today("commandcode") == 1
    assert await state.get_usage_today("claude") == 0
    assert await state.get_usage_today("codex") == 0
    rows = await state.usage_by_provider(days=1)
    assert rows == [{**rows[0], "provider": "commandcode", "calls": 1,
                     "output_tokens": 4, "cost_usd": 0.0}]
    by_model = await state.usage_by_model(days=1)
    assert by_model[0]["model"] == "tencent/hy4.1-flash"


@pytest.mark.asyncio
async def test_commandcode_think_json(state):
    brain = _cc_brain(state, [CommandCodeResult(text='{"intent": "interested"}')])
    assert await brain.think_json("classify") == {"intent": "interested"}


@pytest.mark.asyncio
async def test_commandcode_retries_are_bounded(state, monkeypatch):
    monkeypatch.setattr(brain_mod, "RETRY_BASE_DELAY", 0)
    err = CommandCodeError("timed out", kind="timeout", retryable=True)
    brain = _cc_brain(state, [err, err, err, CommandCodeResult(text="late")])
    assert await brain.think("hi", max_retries=2) == ""
    assert brain.commandcode.calls == 3

    brain = _cc_brain(state, [err, CommandCodeResult(text="recovered")])
    assert await brain.think("hi", max_retries=2) == "recovered"


@pytest.mark.asyncio
async def test_commandcode_auth_failure_pauses_provider(state):
    brain = _cc_brain(state, [CommandCodeError("not logged in", kind="auth")])
    assert await brain.think("one") == ""
    assert await brain.think("two") == ""
    assert brain.commandcode.calls == 1
    assert brain.paused_reason == "not logged in"
    stored = json.loads(await state.get_setting(brain_mod.BRAIN_STATUS_KEY))
    assert stored["provider"] == "commandcode" and stored["status"] == "paused"


@pytest.mark.asyncio
async def test_commandcode_usage_limit_pauses_for_an_hour(state):
    brain = _cc_brain(state, [CommandCodeError("rate limit", kind="usage_limit")])
    assert await brain.think("hi") == ""
    assert "usage limit" in brain.paused_reason
    stored = json.loads(await state.get_setting(brain_mod.BRAIN_STATUS_KEY))
    assert stored["kind"] == "usage_limit" and stored["provider"] == "commandcode"


@pytest.mark.asyncio
async def test_commandcode_cancellation_propagates(state):
    brain = _cc_brain(state, [asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        await brain.think("hi")


@pytest.mark.asyncio
async def test_commandcode_preflight_checks_cli_and_records_pause(state, monkeypatch):
    def broken(env=None):
        raise CommandCodeError("Command Code CLI not found on PATH.", kind="setup")

    monkeypatch.setattr(cc, "check_cli", broken)
    brain = _cc_brain(state, [])
    assert "not found" in await brain.preflight()
    assert "not found" in brain.paused_reason

    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")
    assert await brain.preflight() == ""
    stored = json.loads(await state.get_setting(brain_mod.BRAIN_STATUS_KEY))
    assert stored["status"] == "ok"


@pytest.mark.asyncio
async def test_commandcode_budget_falls_back_to_own_counter(state):
    brain = _cc_brain(state, [])
    for _ in range(3):
        await state.increment_usage(provider="claude")
        await state.increment_usage(provider="codex")
    assert await brain.is_within_budget(2, max_percent=80) is True
    for _ in range(2):
        await state.increment_usage(provider="commandcode")
    assert await brain.is_within_budget(2, max_percent=80) is False


# ── schema migration, setup, CLI and dashboard ──


@pytest.mark.asyncio
async def test_migration_adds_commandcode_counter(tmp_path):
    import aiosqlite
    from datetime import date
    from sellbird.state import MIGRATIONS

    db_path = str(tmp_path / "old.db")
    async with aiosqlite.connect(db_path) as db:
        for script in MIGRATIONS[:23]:  # before the commandcode migration
            await db.executescript(script)
        await db.execute("PRAGMA user_version = 23")
        await db.execute("INSERT INTO usage_log (id, date, claude_calls) VALUES ('u', ?, 4)",
                         (date.today().isoformat(),))
        await db.commit()

    sm = StateManager(db_path)
    await sm.init_db()
    assert await sm.get_usage_today("commandcode") == 0
    await sm.increment_usage(provider="commandcode")
    assert await sm.get_usage_today("commandcode") == 1
    await sm.record_usage_event(provider="commandcode", model="m", output_tokens=3)
    assert (await sm.usage_by_provider(days=1))[0]["provider"] == "commandcode"
    summary = await sm.get_state_summary()
    assert summary["usage_today_by_provider"]["commandcode"] == 1


def test_setup_model_prompt_accepts_commandcode(monkeypatch):
    import sellbird.setup as setup_mod

    answers = iter(["commandcode", "tencent/hy4.1-flash"])
    prompts = []

    def ask(prompt, default="", required=True, secret=False):
        prompts.append((prompt, default))
        return next(answers) or default

    monkeypatch.setattr(setup_mod, "_ask", ask)
    assert setup_mod._ask_brain_config() == BrainConfig(
        provider="commandcode", model="tencent/hy4.1-flash")


@pytest.mark.asyncio
async def test_commandcode_setup_does_not_require_claude(monkeypatch, tmp_path):
    import sellbird.setup as setup_mod

    monkeypatch.setattr(setup_mod, "_check_claude_cli", lambda: False)
    monkeypatch.setattr(setup_mod, "_check_codex_cli", lambda: False)
    monkeypatch.setattr(setup_mod, "_check_commandcode_cli", lambda: True)
    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")
    monkeypatch.setattr(setup_mod, "StateManager",
                        lambda: StateManager(str(tmp_path / "s.db")))

    async def ready(brain):
        assert brain.provider == "commandcode"
        return True

    monkeypatch.setattr(setup_mod, "_test_claude", ready)
    answers = iter(["commandcode", ""])
    monkeypatch.setattr(setup_mod, "_ask", lambda *a, **k: next(answers))
    wizard = setup_mod.SetupWizard()
    await wizard._check_prerequisites()
    assert wizard.brain_config.provider == "commandcode"


def test_trainer_writes_back_commandcode_selection():
    from sellbird.trainer import Trainer, brain_section

    assert brain_section(BrainConfig(provider="commandcode", model="m",
                                     reasoning_effort="high")) == {
        "provider": "commandcode", "model": "m", "reasoning_effort": "high"}


def test_cli_train_accepts_commandcode(monkeypatch):
    import sellbird.cli as cli
    import sellbird.trainer as trainer_mod
    import sellbird.config as config_mod

    seen = {}

    class FakeTrainer:
        def __init__(self, brain_config=None):
            seen["config"] = brain_config

        async def train(self, url, max_pages=100):
            pass

    monkeypatch.setattr(trainer_mod, "Trainer", FakeTrainer)
    monkeypatch.setattr(config_mod, "load_brain_config", lambda: BrainConfig())
    args = type("A", (), {"url": "acme.com", "max_pages": 5, "provider": "commandcode",
                          "model": "m", "reasoning_effort": None})()
    cli.cmd_train(args)
    assert seen["config"] == BrainConfig(provider="commandcode", model="m")


def test_cli_status_check_reports_commandcode(monkeypatch, tmp_path, capsys):
    import sellbird.cli as cli
    import sellbird.config as config_mod
    import sellbird.state as state_mod

    db = str(tmp_path / "status.db")
    monkeypatch.setattr(state_mod, "StateManager", lambda: StateManager(db))
    monkeypatch.setattr(config_mod, "load_brain_config",
                        lambda: BrainConfig(provider="commandcode"))
    monkeypatch.setattr(cc, "check_cli", lambda env=None: "/fake/cmd")
    cli.cmd_status(type("A", (), {"check": True})())
    out = capsys.readouterr().out
    assert "Command Code" in out and "NOT READY" not in out


@pytest.fixture
def client(monkeypatch, tmp_path):
    db = tmp_path / "sellbird.db"
    asyncio.run(StateManager(str(db)).init_db())
    monkeypatch.setattr(dash, "DB_PATH", db)
    monkeypatch.setattr(dash, "_quota_clients", {})
    dash.token_store.configure(tmp_path / "data" / "dashboard-token")
    token = dash.token_store.get()
    with TestClient(dash.app, base_url="http://127.0.0.1:5555",
                    headers={"Authorization": f"Bearer {token}"}) as c:
        c.db_path = db
        yield c


def test_dashboard_shows_commandcode_without_fake_claude_quota(client, monkeypatch):
    import sellbird.integrations.quota as quota_mod

    class NeverRead:
        async def get_utilization(self):
            raise AssertionError("Claude quota must not be read when Command Code is active")

    monkeypatch.setattr(dash, "_active_brain",
                        lambda: BrainConfig(provider="commandcode", model="m"))
    monkeypatch.setattr(quota_mod, "QuotaClient", NeverRead)

    async def seed():
        sm = StateManager(str(client.db_path))
        await sm.record_usage_event(provider="commandcode", model="m", output_tokens=9)
        await sm.increment_usage(provider="commandcode")

    asyncio.run(seed())
    data = client.get("/api/usage").json()
    assert data["provider"] == "commandcode" and data["quota_provider"] == "commandcode"
    assert data["quota"] is None and data["quota_status"] == "unavailable"
    assert [r["provider"] for r in data["by_provider"]] == ["commandcode"]

    stats = client.get("/api/stats").json()
    assert stats["brain_provider"] == "commandcode"
    assert stats["commandcode_calls_today"] == 1


def _render_js(func: str, data, helpers=("escHtml",)) -> str:
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    source = (Path(dash.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
    funcs = []
    for name in (*helpers, func):
        match = re.search(rf"^function {name}\(.*?^}}\n", source, re.S | re.M)
        assert match, name
        funcs.append(match.group(0))
    script = "\n".join(funcs) + f"\nprocess.stdout.write({func}({json.dumps(data)}));"
    return subprocess.run([node, "-e", script], capture_output=True, text=True,
                          check=True, timeout=30).stdout


def test_dashboard_chips_and_quota_label_commandcode():
    html = _render_js("brainCallChips", {
        "brain_provider": "commandcode", "commandcode_calls_today": 3,
        "claude_calls_today": 0, "codex_calls_today": 0,
        "brain_status": {"provider": "commandcode", "status": "paused",
                         "reason": "not logged in"}})
    assert "Command Code calls today <b>3</b>" in html
    assert "Command Code <b>paused</b>" in html
    quota = _render_js("quotaCardHtml", {"quota_provider": "commandcode",
                                         "quota_status": "unavailable", "quota": None})
    assert "Command Code Quota" in quota and "Quota unavailable" in quota
