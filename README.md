<div align="center">

# ⚡ aitop

**Real-time Interactive AI Server Monitor TUI**

Monitor **5-hour & weekly rate-limit quotas**, **live token usage**, **terminal charts**, **sessions**, **unified logs**, and **server AI processes** across **Antigravity (AGY)**, **Claude Code**, and **OpenAI Codex** — built for SSH servers, Proxmox LXCs, tmux, and Zellij panes.

[![CI](https://img.shields.io/github/actions/workflow/status/migellamp/aitop/ci.yml?branch=main&style=for-the-badge&label=CI)](https://github.com/migellamp/aitop/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Textual TUI](https://img.shields.io/badge/TUI-Textual-38bdf8?style=for-the-badge)](https://textual.textualize.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge)](LICENSE)
[![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-fb923c?style=for-the-badge)](CONTRIBUTING.md)
[![Open to Collaborate](https://img.shields.io/badge/Open%20to-Collaborate-a855f7?style=for-the-badge)](https://github.com/migellamp/aitop/issues)

[Screenshots](#-terminal-preview) · [Features](#-features) · [Providers](#-supported-providers) · [Installation](#-installation) · [Shortcuts](#%EF%B8%8F-keyboard-shortcuts) · [Collaborate](#-open-to-collaborate)

</div>

---

## 🖥️ Terminal Preview

### 1. Live Overview Dashboard (`[1] Overview`)
Real-time 5h & weekly quota gauges with reset countdowns, stacked token timeline, Unicode Braille quota history, and live activity feed:

<p align="center">
  <img src="assets/overview.svg" alt="aitop Overview Dashboard" width="100%" />
</p>

### 2. Charts & Model Analytics (`[2] Charts`)
Filterable `1H / 24H / 7D / 30D` stacked bar charts, multi-series Braille utilization trends, model share bars, and cache hit efficiency table:

<p align="center">
  <img src="assets/charts.svg" alt="aitop Charts and Analytics" width="100%" />
</p>

### 3. One-Shot CLI Snapshot (`aitop --once`)
Need a quick status check in scripts, MOTD, or CI without opening the full TUI?

```text
╭──────────────────────────────────────────────────────────────────────────────╮
│              ⚡ aitop v1.0.0 — proxmox-ai (CPU 14.2% · RAM 21%)              │
│ Provider  State  Window      Quota                    Reset    Tokens   Est$ │
│ AGY       LIVE   Gemini 5h   ██▎░░░░░░░░░  18.4% used 3h 42m    3.70M  $1.84 │
│                  Gemini 7d   ████░░░░░░░░  34.2% used 4d 11h                 │
│                  3P 5h       █▍░░░░░░░░░░  12.0% used 4h 15m                 │
│                  3P 7d       ███████▊░░░░  64.3% used 2d 01h                 │
│ Claude    LIVE   Claude 5h   █████▌░░░░░░  46.5% used 2h 28m    2.24M  $2.48 │
│                  Claude 7d   █████████▍░░  78.0% used 1d 09h                 │
│ Codex     LIVE   Codex 5h    ███▌░░░░░░░░  29.0% used 3h 55m    1.25M  $1.32 │
│                  Codex 7d    █████░░░░░░░  41.5% used 5d 04h                 │
╰──────────────────────────────────────────────────────────────────────────────╯
```

---

## ✨ Features

- **Real-Time Multi-Tier Refresh** — 100% live data, zero mocks:
  - **Every 1s**: Live clock & quota reset countdowns (`↻ 3h 42m`)
  - **Every 3s** *(configurable)*: `mtime + size`-cached local transcript/log scanning & server CPU/RAM/AI process monitoring (`psutil`)
  - **Every 30s** *(or instant with `r`)*: Background non-blocking remote quota API & CLI polling
- **5h & Weekly Rate-Limit Gauges** — Sub-character progress bars with severity colors (`green` / `yellow` / `red`), reset countdowns, local reset timestamps, and instant `% Used` ↔ `% Remaining` toggle (`u`)
- **High-Resolution Terminal Charts** — Custom Rich-native renderers that dynamically fit your terminal or Zellij pane:
  - **Stacked Vertical Bar Chart** (`▁▂▃▄▅▆▇█`) for token throughput across `1H`, `24H`, `7D`, `30D`
  - **2×4 Unicode Braille Line Chart** (`⠀`–`⣿`) for multi-provider quota utilization trends
  - **Proportional Horizontal Bars & Sparklines** for per-model token share & trend history
- **Persistent SQLite History** — Automatically stores 30 days of quota snapshots in `~/.local/share/aitop/history.db` so trend lines survive restarts
- **5 Interactive Views** — Full mouse + keyboard navigation:
  1. **Overview**: 3-column provider cards, live charts, real-time event tail
  2. **Charts**: Interactive timeframe & provider filters, Braille quota history, model breakdown & cache hit % table
  3. **Sessions**: Unified conversations/sessions table (press `Enter` for detail modal) + live server health & running AI processes
  4. **Logs**: Unified real-time log stream (token turns, prompts, history, daemon, API polls) with source filters & live search (`/`)
  5. **Inspector**: Deep diagnostics — exact local reset times, sparkline trends, auth expiry status, monitored paths & API latency
- **Auto-Detecting Providers** — If a tool like Codex isn't installed yet, it stays cleanly in `STANDBY` and switches to `LIVE` automatically the moment `~/.codex` appears
- **Privacy & Security First** — OAuth tokens and API keys are read strictly in memory for usage endpoints and are **never** logged, displayed, or written to SQLite

---

## 🔌 Supported Providers

| Provider | 5h & Weekly Quotas | Live Token & Cost Logs | Sessions & Activity | Data Sources |
| :--- | :---: | :---: | :---: | :--- |
| **◈ Antigravity (`agy`)** | ✅ Gemini + 3P (Claude/GPT) | ✅ Per-step Input / Output / Cache | ✅ `agy conversations list` + Brain | `agy usage --json`, `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl` |
| **✦ Claude Code (`claude`)** | ✅ 5h Session + 7d Weekly + Breakdown | ✅ Deduplicated Assistant Usage + `cost-state` | ✅ Projects, `history.jsonl`, `daemon.log` | `api.anthropic.com/api/oauth/usage` (`~/.claude/.credentials.json`), `~/.claude/projects/**/*.jsonl` |
| **⬡ OpenAI Codex (`codex`)** | ✅ 5h Primary + 7d Secondary + Review | ✅ Input / Output / Cache / Reasoning | ✅ Sessions + Archived + History | `chatgpt.com/backend-api/wham/usage` (`~/.codex/auth.json`), `~/.codex/sessions/**/*.jsonl` (`rate_limits` fallback) |

---

## 🏗️ Architecture

```mermaid
flowchart LR
    subgraph Sources["Live Telemetry Sources"]
        A1["AGY CLI + Brain JSONL"]
        C1["Claude OAuth API + ~/.claude"]
        X1["Codex Wham API + ~/.codex"]
        S1["psutil (CPU, RAM, AI Procs)"]
    end

    subgraph Collectors["Async Background Collectors"]
        AC["AgyCollector"]
        CC["ClaudeCollector"]
        XC["CodexCollector"]
        SC["SystemCollector"]
    end

    subgraph Core["Core Engine"]
        DB[("SQLite History\n~/.local/share/aitop/history.db")]
        CH["Unicode Braille &\nStacked Bar Charts"]
    end

    subgraph UI["Textual Interactive TUI"]
        T1["Overview"]
        T2["Charts"]
        T3["Sessions"]
        T4["Logs"]
        T5["Inspector"]
    end

    A1 --> AC
    C1 --> CC
    X1 --> XC
    S1 --> SC
    AC & CC & XC --> DB
    AC & CC & XC & SC --> CH
    DB --> CH
    CH --> UI
```

---

## 🚀 Installation

### Requirements
- **Linux / macOS** (tested on Ubuntu / Debian / Proxmox LXC)
- **Python 3.10+** (`python3-venv`)
- Any terminal with TrueColor & Unicode support (Zellij, tmux, Ghostty, WezTerm, Kitty, Alacritty, iTerm2, Windows Terminal)

### Option 1: One-Liner Install *(Recommended — Linux & macOS)*

```bash
curl -fsSL https://raw.githubusercontent.com/migellamp/aitop/main/install.sh | bash
```

To uninstall later:
```bash
curl -fsSL https://raw.githubusercontent.com/migellamp/aitop/main/install.sh | bash -s -- --uninstall
```

### Option 2: `pipx` or `uv` *(Directly from GitHub)*

```bash
# Install globally in an isolated environment
pipx install git+https://github.com/migellamp/aitop.git

# Or with uv (fast!)
uv tool install git+https://github.com/migellamp/aitop.git

# Or run once without installing (like npx)
uvx --from git+https://github.com/migellamp/aitop.git aitop
```

### Option 3: From PyPI *(once released)*

```bash
pipx install aitop-tui   # installs `aitop` command
uvx aitop-tui            # run instantly without installing
```

### Option 4: Manual Clone (Development)

```bash
git clone https://github.com/migellamp/aitop.git
cd aitop
python3 -m venv .venv
.venv/bin/pip install -e .
```

Make sure `~/.local/bin` is in your `$PATH`, then run:

```bash
aitop
```

---

## 🎮 Usage & CLI Options

```bash
aitop                      # Launch full interactive TUI
aitop --once               # Print one-shot Rich summary table and exit
aitop --remaining          # Show % Remaining instead of % Used by default
aitop --refresh 2          # Local log/process poll interval in seconds (default: 3.0)
aitop --api-refresh 30     # Remote quota API poll interval in seconds (default: 30.0)
aitop --version            # Show version
```

> **Tip for Zellij / tmux users**: Open `aitop` in a side pane and press **`d`** for compact quota cards!

---

## ⌨️ Keyboard Shortcuts

| Key | Action |
| :---: | :--- |
| `1` – `5` | Switch views (`Overview` / `Charts` / `Sessions` / `Logs` / `Inspector`) |
| `r` | Force immediate remote quota API + local log refresh |
| `t` | Cycle chart timeframe (`1h` / `24h` / `7d` / `30d`) |
| `f` | Cycle provider filter (`All` / `AGY` / `Claude` / `Codex`) |
| `u` | Toggle quota display between **`% Used`** and **`% Remaining`** |
| `d` | Toggle compact / detailed quota cards (ideal for narrow panes) |
| `p` | Pause / resume real-time auto-refresh |
| `/` | Jump to Live Logs & focus search bar |
| `Enter` | Open session detail modal (in Sessions tab) |
| `Click` | Click any provider card to filter, or click toolbar/tabs |
| `?` | Show keyboard & data-source help overlay |
| `q` | Quit |

---

## 🗺️ Roadmap

- [ ] More AI providers: **Gemini CLI**, **OpenRouter**, **Ollama / vLLM** (local GPU inference), **Cursor**, **Aider**, **OpenCode**
- [ ] Configurable threshold alerts (terminal bell / desktop webhook when 5h or weekly quota hits 85%+)
- [ ] Export reports (CSV / JSON summary)
- [ ] Custom themes & `~/.config/aitop/config.toml`
- [x] One-liner installer (`curl | bash`) & PyPI Trusted Publishing workflow (`aitop-tui`)
- [ ] Publish v1.0.0 to **PyPI** (`pipx install aitop-tui` / `uvx aitop-tui`) & **Homebrew Tap**

---

## 🤝 Open to Collaborate

**`aitop` is open source and actively open for collaboration!**

If you run AI agents on servers, homelabs, or dev machines and want to help make `aitop` even better, contributions of all kinds are warmly welcome:

- 🔌 **New provider collectors** (OpenRouter, Gemini CLI, Ollama, Cursor, Aider, etc.)
- 📊 **Better visualizations** (burn-rate ETA projections, cost analytics, heatmaps)
- 🐛 **Bug fixes & edge-case parsers** for newer CLI log formats
- 📦 **Packaging & docs** (PyPI, Nix, AUR, Docker, Zellij layout presets)

Check out [CONTRIBUTING.md](CONTRIBUTING.md) to get started, or open an [Issue](https://github.com/migellamp/aitop/issues) / [Pull Request](https://github.com/migellamp/aitop/pulls)!

---

## 📄 License

Released under the [MIT License](LICENSE). Built with ❤️ using [Textual](https://textual.textualize.io/) and [Rich](https://rich.readthedocs.io/).
