"""Command Code adapter — Sellbird's brain on a Command Code plan.

Every call runs Command Code's headless mode (``cmd -p``) in a fresh, empty
working directory with the prompt on stdin. ``--output-format json`` returns
NDJSON: event frames followed by one result frame that carries the answer,
token usage, session id and duration.

Before any prompt is sent the CLI's ``--help`` must list every flag this
adapter passes; a CLI missing one is refused rather than run differently.
Unlike the Claude and Codex adapters, Command Code has no documented flag that
turns its built-in tools or user-level MCP servers off for one call: headless
mode blocks file writes, edits and shell commands by default, the working
directory is an empty temporary folder, and the prompt is treated as data.
Check your own Command Code configuration if you register tools you would not
want a scraped page to reach.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_TIMEOUT_SECONDS = 300
HELP_TIMEOUT_SECONDS = 30

# On Windows `cmd` is the shell, not Command Code; the CLI installs as cmdc.
CLI_NAMES = ("cmdc", "cmd") if sys.platform == "win32" else ("cmd",)

# Flags this adapter passes (build_command); check_cli proves they exist.
REQUIRED_FLAGS = (
    "--print",
    "--output-format",
    "--skip-onboarding",
    "--model",
    "--effort",
)

INSTALL_HINT = "npm install -g command-code@latest"

_capable: dict[tuple, bool] = {}
_capable_lock = threading.Lock()


class CommandCodeError(Exception):
    """A Command Code call failed. ``kind`` says how; ``retryable`` whether
    another attempt could succeed."""

    def __init__(self, message: str, kind: str = "transient", retryable: bool = False):
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


@dataclass
class CommandCodeResult:
    text: str
    model: str = ""
    session_id: str = ""
    duration_ms: int = 0
    usage: dict = field(default_factory=dict)


class CommandCodeQuotaClient:
    """Command Code exposes no subscription-quota gauge to Sellbird, so the
    budget falls back to Sellbird's own call counter."""

    async def get_utilization(self):
        return None


def find_commandcode(env: dict | None = None) -> str | None:
    path = (env if env is not None else os.environ).get("PATH")
    for name in CLI_NAMES:
        found = shutil.which(name, path=path)
        if found:
            return found
    return None


def build_command(executable: str, model: str = "", effort: str = "") -> list[str]:
    """argv for one headless call. The prompt goes on stdin, never in argv."""
    cmd = [
        executable, "-p",
        "--output-format", "json",
        # No taste onboarding in automated runs.
        "--skip-onboarding",
    ]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    return cmd


@contextmanager
def isolated_cwd():
    """A fresh empty directory outside the checkout, removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="sellbird-commandcode-",
                                     ignore_cleanup_errors=True) as tmp:
        yield str(Path(tmp).resolve())


def runtime_env(cwd: str, base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env["PWD"] = cwd
    return env


def _fingerprint(executable: str) -> tuple:
    real = os.path.realpath(executable)
    try:
        st = os.stat(real)
        return (real, st.st_mtime_ns, st.st_size)
    except OSError:
        return (real, None, None)


def fingerprint(env: dict | None = None) -> tuple:
    found = find_commandcode(env)
    return _fingerprint(found) if found else ("", None, None)


def _probe_help(executable: str, env: dict | None = None) -> str:
    with isolated_cwd() as cwd:
        out = subprocess.run(
            [executable, "--help"],
            cwd=cwd, env=runtime_env(cwd, env), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=HELP_TIMEOUT_SECONDS,
        )
    out.check_returncode()
    return (out.stdout or "") + (out.stderr or "")


def missing_flags(help_text: str) -> list[str]:
    return [f for f in REQUIRED_FLAGS
            if not re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", help_text)]


def check_cli(env: dict | None = None) -> str:
    """Path of a Command Code CLI that supports every flag this adapter uses,
    or raise CommandCodeError saying what to do. Cached until the executable
    changes."""
    exe = find_commandcode(env)
    if not exe:
        raise CommandCodeError(
            "Command Code CLI not found on PATH. Install it "
            f"({INSTALL_HINT}) and run 'cmd login'.", kind="setup")
    key = _fingerprint(exe)
    with _capable_lock:
        if _capable.get(key):
            return exe
    try:
        help_text = _probe_help(exe, env)
    except (OSError, subprocess.SubprocessError) as e:
        raise CommandCodeError(
            f"Could not run '{exe} --help' to check the Command Code CLI "
            f"({type(e).__name__}). Sellbird sends no prompt until it can "
            "confirm the CLI supports the flags it uses.", kind="setup") from e
    missing = missing_flags(help_text)
    if missing:
        raise CommandCodeError(
            f"This Command Code CLI ({exe}) lacks {', '.join(missing)}, which "
            f"Sellbird needs. Update it ('{INSTALL_HINT}') and Sellbird "
            "resumes on its own. No prompt was sent.", kind="setup")
    with _capable_lock:
        _capable[key] = True
    return exe


def clear_cache():
    with _capable_lock:
        _capable.clear()


def _usage_from_payload(payload: dict) -> dict:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        usage = {}

    def pick(*keys) -> int:
        for key in keys:
            value = usage.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return 0
        return 0

    return {
        "input_tokens": pick("inputTokens", "input_tokens"),
        "output_tokens": pick("outputTokens", "output_tokens"),
        "cache_read_tokens": pick("cacheReadTokens", "cache_read_tokens"),
        "cache_creation_tokens": pick("cacheWriteTokens", "cache_creation_tokens"),
    }


def _kind_from_message(text: str) -> str:
    low = text.lower()
    if any(w in low for w in ("not authenticated", "not logged in", "login",
                              "invalid api key", "unauthorized", "authentication")):
        return "auth"
    if any(w in low for w in ("credit", "rate limit", "rate-limit", "quota",
                              "usage limit", "insufficient")):
        return "usage_limit"
    return ""


def parse_output(raw: str, model: str = "") -> CommandCodeResult:
    """Parse NDJSON headless output: event frames are ignored and the last
    result frame is the answer. Plain text (no result frame) is returned
    as-is so a formatting change cannot break the pipeline."""
    result_payload = None
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            result_payload = obj
    if result_payload is None:
        return CommandCodeResult(text=raw.strip(), model=model)

    subtype = str(result_payload.get("subtype") or "")
    if subtype != "success":
        error = str(result_payload.get("error") or
                    f"Command Code run ended with subtype '{subtype or 'unknown'}'.")
        kind = _kind_from_message(error) or ("max_turns" if subtype == "max_turns" else "transient")
        raise CommandCodeError(error, kind=kind, retryable=(kind == "transient"))
    return CommandCodeResult(
        text=str(result_payload.get("finalText") or ""),
        model=model,
        session_id=str(result_payload.get("sessionId") or ""),
        duration_ms=int(result_payload.get("durationMs") or 0),
        usage=_usage_from_payload(result_payload),
    )


def _error_for_exit(returncode: int, stderr: str, stdout: str = "") -> CommandCodeError:
    detail = (stderr or stdout).strip()[:500]
    kind = _kind_from_message(detail)
    if not kind:
        kind = {
            3: "auth",
            4: "permission",
            5: "usage_limit",
            6: "transient",
            7: "transient",
            8: "max_turns",
            9: "transient",
            10: "usage_limit",
            130: "interrupted",
        }.get(returncode, "transient")
    base = {
        3: "Command Code is not authenticated",
        4: "Command Code permission denied",
        5: "Command Code rate limit or usage limit reached",
        8: "Command Code hit its max-turns limit",
        10: "Command Code has insufficient credits",
    }.get(returncode, f"Command Code exited with code {returncode}")
    message = f"{base}: {detail}" if detail else base
    return CommandCodeError(message, kind=kind, retryable=(kind == "transient"))


class CommandCodeClient:
    """Runs one headless Command Code call per attempt."""

    def __init__(self, model: str = "", reasoning_effort: str = ""):
        self.model = model
        self.reasoning_effort = reasoning_effort

    def fingerprint(self):
        return fingerprint()

    async def run(
        self,
        prompt: str,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        skip_if=None,
    ) -> CommandCodeResult:
        if skip_if and skip_if():
            raise CommandCodeError("Command Code call skipped: paused", kind="paused")
        executable = await asyncio.to_thread(check_cli)
        cmd = build_command(executable, self.model, self.reasoning_effort)
        with isolated_cwd() as cwd:
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=cwd,
                    env=runtime_env(cwd),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError as e:
                raise CommandCodeError(
                    "Command Code CLI not found. Install it: " + INSTALL_HINT,
                    kind="setup") from e
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(prompt.encode("utf-8")),
                    timeout=timeout,
                )
            except asyncio.TimeoutError as e:
                try:
                    process.kill()
                    await process.wait()
                except Exception:
                    pass
                raise CommandCodeError(
                    f"Command Code call timed out after {timeout:.0f}s.",
                    kind="timeout", retryable=True) from e
            except BaseException:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                raise
        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
        if process.returncode != 0:
            raise _error_for_exit(process.returncode, err, out)
        return parse_output(out, model=self.model)
