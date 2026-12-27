# Project Instructions

Canonical instructions for AI coding agents in this repository. Claude Code reads this file directly as project memory; other agents (Cursor, Codex, etc.) reach it via the one-line `AGENTS.md` pointer.

## Streamlit conventions
*Apply only if this project uses Streamlit.*

- `st.set_page_config(layout="wide", page_title="...")` MUST be the first Streamlit call.
- Use `width="stretch"` (and `width="content"` where appropriate) in new and modified code. **Never** introduce new `use_container_width=True` (deprecated); migrate existing uses when you touch them.
- All mutable state in `st.session_state`. No module-level globals.
- `@st.cache_data` for DataFrames/files; `@st.cache_resource` for DB clients/models.
- Every widget needs a stable, explicit `key=`.
- UI code only in the UI directory (e.g. `app/`). Data logic stays in the non-UI package (e.g. `src/`). Never import `streamlit` from non-UI code.
- User feedback via `st.error()` / `st.warning()` / `st.success()`, not `st.write()`.
- **App layout:** the main file (`app.py`) handles only page config, shared state, the sidebar, and routing. Views live under `app/views/`, one file per page. Use `st.tabs()` for sub-sections *within* a view, and a sidebar radio only when asked.
- **Ask before assuming (Streamlit specifics):** `st.session_state` key names & scope; caching strategy (`@st.cache_data` TTL vs. `@st.cache_resource`); widget `key=` names & input sources; page placement (new page vs. a section in an existing page). (The universal "ask before assuming" directive is in global.)

## Verification (before declaring a task done)

One pre-ship gate runs byte-compile, `ruff`, the vendored ratchets below and `pytest` (unit + headless e2e boot smoke test). Each ratchet is configured in its `.fleet.toml` table; the rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`.

- `[static_ratchet]`: `docs/ratchets/code/static-ratchet.md`. Needs `npx` and `ruff`.
- `[comment_ratchet]`: `docs/ratchets/code/comment-ratchet.md`.
- `[docs_ratchet]`: `docs/ratchets/writing/docs-ratchet.md`.
- `[structure_ratchet]`: `docs/ratchets/code/structure-ratchet.md`. Where code goes: `docs/layout.md`.
- `[instruction_ratchet]`: `docs/ratchets/writing/instruction-ratchet.md`.
- `[doc_refs_ratchet]`: `docs/ratchets/writing/doc-refs-ratchet.md`.
- `[dead_code_ratchet]`: `docs/ratchets/code/dead-code-ratchet.md`.
- `[conventions_ratchet]`: `docs/ratchets/code/conventions-ratchet.md`.
- `[runtime_write_ratchet]`: `docs/ratchets/safety/runtime-write-ratchet.md`.
- `[request_budget_ratchet]`: `docs/ratchets/web/request-budget-ratchet.md`.
- `[windows_only_ratchet]`: `docs/ratchets/testing/windows-only-ratchet.md`.
- `[probe_fake_ratchet]`: `docs/ratchets/testing/probe-fake-ratchet.md`.
- `[personal_data_ratchet]`: `docs/ratchets/safety/personal-data-ratchet.md`.
- `[start_here_ratchet]`: `docs/ratchets/writing/start-here-ratchet.md`.
- `[glossary_ratchet]`: `docs/ratchets/writing/glossary-ratchet.md`.
- `[port_host_ratchet]`: `docs/ratchets/machine/port-host-ratchet.md`.
- `[clean_tree_ratchet]`: `docs/ratchets/machine/clean-tree-ratchet.md`.
- `[security_ratchet]`: `docs/ratchets/safety/security-ratchet.md`. semgrep, pip-audit and gitleaks are isolated tools on `PATH`.
```powershell
& .\scripts\verify-before-ship.ps1
```

Individual stages, if iterating on one:
- Syntax: `& .\.venv\Scripts\python.exe -m compileall -q app src tests`
- Lint: `ruff check .`
- Unit tests only: `& .\.venv\Scripts\python.exe -m pytest --ignore=tests/e2e`
- Full suite incl. e2e (needs `playwright install chromium` once): `& .\.venv\Scripts\python.exe -m pytest`

Run `verify-before-ship.ps1` before declaring any UI-touching change done — it routes the e2e suite by the diff (`scripts/classify_e2e.py`), so any change under `app/` auto-boots Streamlit for the smoke test, which a bare `pytest --ignore=tests/e2e` never does.

## CI expectations

- No hosted workflow. The Mac Mini nightly (`project-scaffolding`'s `nightly-mac`, this repo's `[ci.nightly]` table in `.fleet.toml`) is the one CI. It runs from a fresh `.venv` whenever `main` moved since the last green night, and every Sunday: the unit leg (everything outside `tests/e2e` except `windows_only` tests) and the Streamlit boot smoke test on WebKit.
- **Advisory, not a merge gate**: the local gate is the per-change contract, no PR or push starts a run, so there is no CI run to wait on. A red night files a `main's nightly gate is red` issue.

## Restart and verify before hand-off

No tray, PWA, or long-lived background service — `launch_app.bat` starts a local Streamlit dev server on demand (default `http://localhost:8501`). The file-watcher hot-reloads most edits; a full restart is only needed after changes to `st.set_page_config`, top-level imports, or `config/pipeline.json` defaults read at import time.

**Restart safely.** Close the console window `launch_app.bat` opened (or `Ctrl+C` in it) rather than killing Python processes by name (could take down an unrelated Python process). Re-run `launch_app.bat` (or `& .\.venv\Scripts\python.exe -m streamlit run app\app.py`) and confirm the browser reloads the **Execution** page with the new behavior visible before calling a change done.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's internal structure (Streamlit `app/` views, the `src/pipelines/oracle_to_bigquery.py` orchestrator and its mock pipeline stages, the local-LLM-hub dependency, the standalone `tests/audits/` schema audit, `tests/`/`scripts/`) — the per-repo counterpart to the fleet diagram `ferraroroberto/fleet-config`'s `/system-map` generates. Update it in the same PR as any material structural change (new pipeline stage, module moved or renamed, new external dependency), like a `.fleet.toml` `description`. Not auto-generated, not covered by `scripts/verify-before-ship.ps1`.

## This repository
Oracle to GCP is a local Streamlit + Python pipeline prototype translating Oracle SQL scripts to BigQuery Standard SQL through a deterministic, inspectable validation loop. It uses SQLite mock databases for the Oracle and BigQuery sides, with the local LLM hub called only as a stateless translation function when available.

This repo is public.

See `README.md` for operation and `docs/architecture-rationale.md` for design reasoning.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`fleet_ratchets.glossary_ratchet`) in the gate fails a new use of a word either lists under _Avoid_.
