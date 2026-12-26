# AGENTS.md

This file provides guidance to AI coding agents (Claude Code, Cursor, etc.) when working with code in this repository.

## What this is

A personal, single-file Python exporter (`garmin_export.py`) that pulls the owner's Garmin Connect data into CSVs under `data/` and updates them incrementally. `README.md` is the user-facing manual and the data dictionary for every CSV column — read it for column meanings and analysis caveats (glitch lengths, drill-block averages, moving vs elapsed pace, HR lag).

## Commands

Python 3.15, managed with `uv` (`package = false` — scripts, not an installable package). Run from the repo root:

```bash
uv run garmin_export.py status            # reads CSVs/state only — no login, no network
uv run garmin_export.py <domain> <mode>   # domain: swim|cycle|run|walk|daily|body|all|raw; mode: init|update|auto|status (order-independent)
uv run garmin_export.py all update -q     # the normal incremental run; -q hides routine log lines
uv sync                                   # install the versions pinned in uv.lock
uv lock --upgrade-package garminconnect   # manual dependency bump
```

Tests: `uv run python -m unittest` (stdlib only, fully offline — `tests/__init__.py` points `SWIM_OUTPUT_DIR` at a temp dir and `tests/stubs.py` replaces Garmin with `StubGarmin`; never use real `data/` in a test). No formatter; lint with `uv run ruff check .` (config in `pyproject.toml`; ruff and coverage are pinned in the `dev` dependency group), which also caps every function at McCabe complexity 9 (`C901`) — split a function rather than raising the cap. `status` is the only command that is safe to run freely: every other mode logs into the owner's real Garmin account (tokens in `~/.garminconnect`, override with `GARMINTOKENS`), is subject to Garmin's rate limits, and rewrites files in `data/`. `daily init` takes ~20–30 min and `raw init` ~2.5 h — don't start those unasked. If login fails, the owner re-authenticates interactively with `garmin-mcp-auth`.

`cycle_probe.py` is a one-off, read-only exploration script (dumps raw JSON to `data/_probe/`); it is not part of the export.

## Architecture

`garmin_export.py` is one file split into banner-delimited sections: shared helpers, then one section per domain (SWIM, CYCLE, RUN, WALK, DAILY, BODY, RAW), then `RUNNERS` + `main()`. `main()` parses args, logs in once, and calls each target's `<domain>_run(g, mode)`; a domain that raises is logged and the others still run (exit 1 at the end). `all` expands to `DOMAINS`, which excludes `raw`. For `status`, runners receive `g=None` — that is why `garminconnect` and `requests` are PEP 810 `lazy import`s at the top of the module: they load on first use, so `status` never imports them. Keep them `lazy` (the keyword only works at module level, not inside functions).

Each domain section has the same shape: `<DOMAIN>_OVERLAP` constants (plus `DAILY_START` / `BODY_START`; activity syncs have no start constant — `init` lists from `EARLIEST` and stores the first activity's date as `start_date`), CSV and state paths built with `path()`, and `_COLS` lists that fix CSV column order. swim, cycle, run and walk share one incremental loop, `activity_run()` (ACTIVITIES section): each defines `<domain>_list`, `<domain>_build` and a spec `frozendict` (`SWIM`, `CYCLE`, `RUN`, `WALK`) naming its files and nouns, and `<domain>_run` is a one-line wrapper — so changes to fetching, retries, merging or state go in `activity_run()` and its steps (`activity_plan` / `activity_fetch` / `activity_save`), not per domain. daily and raw follow the same plan → fetch → save split, and every runner resolves `auto` through `resolve_mode()`. Cycle and run take their shared columns from `lap_base()` / `summary_base()`; `walk_build()` is `run_build()` plus `steps`, and the narrower `WALK_*_COLS` drop the running-only columns at write time. Activity selection differs per domain: swim, run and walk match on `typeKey` substrings (walk takes `walk` or `hik`, and lists with no Garmin type filter because hiking isn't a child of walking), while cycle matches `typeId`/`parentTypeId == CYCLE_TYPE_ID` (name matching misses `enduro_mtb` and catches `motorcycling`).

### Incremental state and retries

- Each domain keeps `data/<domain>_export_state.json`. Activity domains track `processed_ids`; `update` re-lists from `last_updated − OVERLAP` days, skips processed IDs, appends new rows to the rows read back from the existing CSV, then rewrites the whole file sorted by date.
- Ctrl+C must never corrupt `data/`: every file write goes through `atomic_write()` (temp file + `os.replace`), and the state file is saved last, so it is the commit point — `update` keeps CSV rows only for IDs in `processed_ids`. `main` turns `KeyboardInterrupt` into a one-line message and exit 130.
- `is_transient()` decides whether a failure is retried: rate limits, auth hiccups, 5xx and dropped connections are transient; 404s, other 4xx and unparseable responses are final. A transient failure must never be saved as "no data" — `fetch_splits()` re-raises it so the activity stays out of `processed_ids` and lands in the state's `failed` map (`id → date`), and the next `update` reaches back to the earliest failed date. Use `safe(fn, default, pause, failures)` for calls where a missing value is fine but a transient error must still be recorded.
- `daily` is keyed by date: it re-fetches `failed_days`. Slow-moving metrics (VO2max, endurance score, fitness age) are fetched once per ISO week and carried forward, so a failed weekly sample marks that whole week as failed.
- `body` always does a full refresh (weigh-ins and blood pressure share `body_pull_yearly()`, one call per year); when a call fails it keeps the previous run's rows/snapshot instead of overwriting them.
- `raw` works differently: the files on disk, not the manifest, are the source of truth for resuming. Incomplete captures are written as `<id>.partial.json.gz` (deliberately excluded by `raw_cached_ids()`), every write goes through the atomic `raw_write()`, and retryability is judged by string-matching recorded errors against `RAW_RETRYABLE`. `RAW_ENDPOINTS` holds the endpoint list with per-activity skip predicates; bumping `RAW_SCHEMA` forces a full re-fetch.

### Changing CSV columns

Because `update` carries old rows forward from the CSV, a new column is only filled for activities fetched from then on — existing rows stay blank until `<domain> init` rebuilds the domain. When adding, renaming or removing a column, update the matching column table in `README.md`. The command examples are duplicated in the module docstring, `USAGE` and `README.md`; keep them in sync.

The builders are pure — `<domain>_build(a, splits)` returns `(child rows, summary row)` and never calls Garmin — so any of them can be run offline against a cached `data/raw/<id>.json.gz` (`list_object` + `endpoints.splits`).

## Dashboard

`morning.py` runs the exporter as a subprocess, then `papers.refresh()`, then `dashboard.build()`; each step can fail without stopping the next and becomes a notice on the page. `dashboard.py` embeds every CSV as JSON into `dashboard_template.html` (plain JS, no libraries) and writes `data/dashboard.html`.

Privacy rules to keep: the page's Content-Security-Policy is `default-src 'none'`, so never add a CDN, font, image or fetch; text enters the DOM only through `textContent`; `<` in the embedded JSON is escaped; paper queries are built only from `TOPICS` and the date, never from readings. Never publish or commit the built page. To look at the design, build it from made-up CSVs with `SWIM_OUTPUT_DIR` pointing at a temp dir, not from real `data/`.

`morning.py schedule HH:MM` installs the launchd job `local.garmin-dashboard` in `~/Library/LaunchAgents`; tests must stub `launchctl` and `PLIST`.

## Data and privacy

`data/` (personal health data), `chat/`, `*.zip`, `*.bak` and Garmin token files (`garmin_tokens.json`, the old `oauth1_token.json` / `oauth2_token.json`, any `.garminconnect/`) are git-ignored and must never be committed. Output goes to `data/` next to the script regardless of the working directory; `SWIM_OUTPUT_DIR` overrides it for **all** domains despite its name, and importing `garmin_export` creates that directory as a side effect.

## CI

`.github/workflows/quality.yml` runs on every pull request and push to `main`: ruff and the unittest suite, then Uncle Bob's gates on `garmin_export.py` — `crapper --threshold 9.99` (every function CRAP < 10) and `dryer --threshold 0.8` (no duplicate candidates) block; `mutator` reports survivors as a warning and in the job summary. The three tools are cloned at commit SHAs pinned in the workflow's `env`; bump them deliberately. Their launchers pip-install unpinned dependencies, so `.github/unclebob-constraints.txt` (passed as `PIP_CONSTRAINT`) caps any that break them — currently `tree-sitter-language-pack`, whose 2.0 removed the API crapper calls; drop a cap once the tool supports the new version. The actions in `uses:` are pinned to commit SHAs as well, with the release tag in a trailing comment (`@<sha> # v7.0.1`); Dependabot's weekly `github-actions` PR updates both — never go back to a bare tag.

## Dependencies

`garminconnect` is the only direct dependency; `uv.lock` pins everything. Dependabot (`.github/dependabot.yml`) opens weekly PRs — one for `garminconnect`, one grouping all transitive libraries. To vet one: `gh pr checkout <n>`, `uv sync`, `uv run garmin_export.py status`, then a real `all update`.
