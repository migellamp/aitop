# ⚡ aitop

Real-time interactive terminal dashboard (TUI) for monitoring AI CLI usage, 5-hour & weekly rate-limit quotas, token throughput, sessions, live logs, and server AI processes.

Supports:
- **Antigravity (`agy`)** — Live Gemini & 3P (Claude/GPT) 5h/weekly quotas (`agy usage --json`), conversation list, and real-time transcript token logs
- **Claude Code (`claude`)** — Live 5h session & 7d weekly quotas + 7d breakdown via Anthropic OAuth Usage API, local session JSONL, command history, and daemon logs
- **OpenAI Codex (`codex`)** — Live 5h & weekly quotas via ChatGPT Codex usage API and local `~/.codex/sessions/**/*.jsonl` `rate_limits` / `token_count` fallback (auto-detects when installed)

## Features

- **5 Interactive Tabs** (mouse & keyboard):
  1. **Overview**: Live quota cards (5h & weekly bars + reset countdowns), stacked token usage timeline, Braille quota history chart, and real-time activity feed
  2. **Charts**: High-resolution Unicode Braille & stacked bar charts (`1h` / `24h` / `7d` / `30d`), provider filters, model token share, and cache hit efficiency table
  3. **Sessions**: Unified conversations/sessions table (press `Enter` for details) + live server CPU/RAM & AI process monitor (`psutil`)
  4. **Logs**: Real-time unified log stream with source filters and live search (`/`)
  5. **Inspector**: Deep provider diagnostics, exact local reset timestamps, SQLite sparklines, and API poll health
- **SQLite History**: Persists quota utilization history to `~/.local/share/aitop/history.db` (30-day retention)
- **Zellij / Small-Pane Ready**: Toggle compact cards (`d`) and `% Used` / `% Remaining` (`u`) on the fly
- **One-Shot Snapshot Mode**: `aitop --once` for quick CLI output

## Installation

```bash
git clone https://github.com/migellamp/aitop.git
cd aitop
python3 -m venv .venv
.venv/bin/pip install textual psutil
echo "$PWD" > .venv/lib/python3.*/site-packages/aitop.pth

cat << 'EOF' > ~/.local/bin/aitop
#!/usr/bin/env bash
exec "$PWD/.venv/bin/python" -m aitop "$@"
EOF
chmod +x ~/.local/bin/aitop
```

## Usage

```bash
aitop                      # Launch interactive TUI
aitop --once               # One-shot Rich summary table
aitop --remaining          # Display % Remaining instead of % Used
aitop --refresh 2          # Local file/process poll interval (seconds)
aitop --api-refresh 30     # Remote quota API poll interval (seconds)
```

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `1` – `5` | Switch views (Overview / Charts / Sessions / Logs / Inspector) |
| `r` | Force immediate remote API & local refresh |
| `t` | Cycle chart timeframe (`1h` / `24h` / `7d` / `30d`) |
| `f` | Cycle provider filter (`All` / `AGY` / `Claude` / `Codex`) |
| `u` | Toggle `% Used` vs `% Remaining` on quota bars |
| `d` | Toggle compact quota cards |
| `p` | Pause / resume auto-refresh |
| `/` | Focus log search bar |
| `Enter` | Inspect selected session (in Sessions tab) |
| `?` | Show help overlay |
| `q` | Quit |
