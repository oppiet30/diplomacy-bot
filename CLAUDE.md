# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Two codebases in one repo

- **`cpu_bot/`** — the active work on this fork (branch `feature/cpu-webdip-bot`): a small, CPU-only, rule-based DumbBot client for a local webDiplomacy server. See `CPU-BOT.md` for install, config and cron setup.
- **`diplomacy_research/`** — the upstream neural (supervised/RL) No Press Diplomacy research code, with legacy TensorFlow/Singularity/Redis dependencies (Python 3.5–3.7). It is not modernized here; don't touch it for CPU-bot work. The optional DipNet service does import it (encoder and protos). Its `run_tests.sh` (pytest + pylint) applies only to this legacy code.

## CPU bot commands

Use Python 3.11+ (CI: 3.11–3.14) and **only** `requirements-cpu.txt` (just `diplomacy==1.1.2`). Never install `requirements.txt` or `pip install -e .`.

```bash
python3.12 -m venv .venv && .venv/bin/python -m pip install -r requirements-cpu.txt
.venv/bin/python -m unittest discover -s tests/cpu -v          # all tests (also run by CI)
.venv/bin/python -m unittest tests.cpu.test_bot.<Class>.<test> # single test
.venv/bin/python -m cpu_bot --config ~/.config/diplomacy-bot.json            # dry run
.venv/bin/python -m cpu_bot --config ~/.config/diplomacy-bot.json --submit   # send orders
```

CI (`.github/workflows/cpu-bot.yml`) runs the unit tests on 3.11–3.14 and triggers on changes to `cpu_bot/`, `tests/cpu/`, `requirements-cpu.txt` and `dumbbot_ruleset.py`.

## CPU bot architecture

One run is a single pass over configured games, then exit (intended to run from cron under `flock`). Core modules:

- `client.py` — `Client` (HTTP API with API-key auth, redirects rejected via `NoRedirect`) and `run()`, the orchestrator. Only acts in explicitly configured `game_ids`, for accounts that are playing and not ready (`playable`). Submission saves orders *unready*, verifies the server echoed them (`orders_match`), and only then marks ready. Errors must not leak API keys or response bodies.
- `board.py` — `Board` converts webDiplomacy's public game/variant JSON plus `game/playercontext` into a `diplomacy.Game` (Classic variant 1 only; territory names are matched via `normalized()` with a few manual aliases for coasts/seas). Rejects stale boards, sandbox games and non-Classic variants.
- `strategy.py` — loads `diplomacy_research/players/rulesets/dumbbot_ruleset.py` directly by file path (to avoid importing the heavy training package) and wraps `run_game` in `choose_orders`, which filters to legal orders and falls back to hold/disband/waive. Builds/removals (phase `A`) are handled specially.
- `dipnet.py` — optional (`dipnet_url` in config, loopback only): converts the last movement phase from `history.json`, asks the DipNet service, and validates the answer; any failure falls back to DumbBot.

## DipNet service

`dipnet_service/` is a Python 3.7 / TensorFlow 1.13 Docker service (see `CPU-BOT.md`). `.venv/bin/python -m dipnet_service.check` plays full games against a running instance. The trained weights live outside the repo (`~/diplomacy-models/`) under a private-use permission: never commit or copy them into an image, and never expose the service beyond `127.0.0.1`.

The user's crontab has a line that runs this working tree with `--submit` (config `~/.config/diplomacy-bot-game6.json`). It was commented out as of 2026-12-08; check with `crontab -l` before editing `cpu_bot/`, since edits take effect immediately when the line is active.

Tests (`tests/cpu/`) use `tests/cpu/fixtures/classic.json` (factual Classic map metadata) and a local HTTP test server; no live server is needed.

`datasets/` is untracked local data; don't commit it.
