# Using a Command Code plan instead (Command Code)

Claude is the default and needs no change. If you'd rather spend a [Command Code](https://commandcode.ai) plan, Sellbird can think through the Command Code CLI's headless mode (`cmd -p`) instead — still a subscription, never per-token API billing.

```bash
npm install -g command-code@latest   # provides `cmd` on macOS/Linux, `cmdc` on Windows
cmd login                            # or export COMMAND_CODE_API_KEY
```

Then either pick **commandcode** in `sellbird setup`, run `sellbird train <url> --provider commandcode`, or add to your config:

```yaml
brain:
  provider: commandcode
  model: ""              # optional: any model your plan can use (see `/model` in Command Code)
  reasoning_effort: ""   # optional: minimal | low | medium | high | xhigh
```

What to know:

- **It's one or the other.** Sellbird uses exactly the provider you configure. If Command Code fails, the call fails with a clear log message; it never falls back to Claude, Codex or an API key. A Command Code–only machine doesn't need Claude or Codex installed.
- **Each call is headless and isolated.** Sellbird runs `cmd -p --output-format json --skip-onboarding` in a fresh empty temporary directory, with the prompt on stdin, and reads the final NDJSON result frame (text, token usage, session id, duration). It checks `cmd --help` for every flag it passes before sending the first prompt.
- **Not as locked down as the Claude/Codex adapters.** Command Code has no documented flag that disables its built-in tools or user-level MCP servers for one call. Headless mode blocks file writes, edits and shell commands by default, the working directory is empty, and project-scoped `.mcp.json`/hooks aren't loaded there — but the model can still use Command Code's read-only tools (`read_file`, `grep`, `glob`) and any MCP servers you registered in `~/.commandcode/mcp.json`. Prompts contain untrusted text (prospect replies, scraped pages), so review what you've connected to Command Code before choosing this provider.
- **Errors pause, retries stay bounded.** An unauthenticated CLI (exit 3), missing CLI or missing flag pauses the provider and is reported by `sellbird status` and the dashboard. A usage limit or insufficient credits (exit 5/10) pauses for an hour. Network and server errors retry with backoff.
- **Quota.** Command Code exposes no subscription-quota gauge to Sellbird, so `sellbird usage` and the dashboard report "Quota unavailable" and the budget gate falls back to Sellbird's own daily call count. Usage is recorded per provider as `commandcode` with tokens and no dollar cost.
