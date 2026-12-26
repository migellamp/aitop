# Contributing to aitop

Thanks for your interest in contributing to **aitop**! We are **open to collaboration** — whether you want to add a new AI provider, build a new chart widget, improve small-pane layouts, or package `aitop` for PyPI/Homebrew.

## Adding a New AI Provider

`aitop` is designed around a clean collector pattern so new providers are easy to plug in:

1. Create a new collector in `aitop/collectors/<provider>.py` exposing:
   - `refresh_remote() -> None` (optional network/CLI quota polling, run in background worker thread)
   - `collect_local() -> ProviderSnapshot` (fast mtime-cached local log/session scanning)
2. Reuse shared utilities from `aitop/collectors/base.py`:
   - `FileParseCache` for zero-overhead incremental file scanning
   - `http_get_json()` for timeout-safe HTTP requests
   - `aggregate_token_stats()` for today / 5h / 7d token & cost rollups
3. Return unified dataclasses from `aitop/models.py` (`ProviderSnapshot`, `QuotaBucket`, `TokenEvent`, `SessionInfo`, `LogEvent`).
4. Register the collector in `aitop/collectors/__init__.py` and `aitop/app.py`.

> **Security rule**: Never log, persist, or render raw API keys, OAuth access tokens, or refresh tokens anywhere in UI widgets, logs, or SQLite.

## Local Development Setup

```bash
git clone https://github.com/migellamp/aitop.git
cd aitop
python3 -m venv .venv
.venv/bin/pip install textual psutil
echo "$PWD" > .venv/lib/python3.*/site-packages/aitop.pth

# Run interactive TUI
.venv/bin/python -m aitop

# Run one-shot snapshot
.venv/bin/python -m aitop --once
```

## Submitting a Pull Request

1. Fork the repository and create your feature branch (`git checkout -b feat/add-gemini-cli`)
2. Keep changes focused and test both `aitop` (interactive) and `aitop --once`
3. Open a Pull Request describing what you added and how you tested it

Have an idea or spotted a bug? Feel free to open an [Issue](https://github.com/migellamp/aitop/issues) or start a discussion!
