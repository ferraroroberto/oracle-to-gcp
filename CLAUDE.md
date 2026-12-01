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

One pre-ship gate runs byte-compile, `ruff`, the vendored ratchets below, the semantic layer gate (`validate`, `build --check`, `eval`), and `pytest` (unit + headless e2e boot smoke test + `tests/semantic_layer`). Each ratchet script is vendored from project-scaffolding and fails only beyond its `.<name>-ratchet-baseline.json`:

- docs (`scripts/docs_ratchet.py`): `README.md` passes 40 KiB or a doc gains a history marker; `--update-baseline` after removing markers.
- structure (`scripts/structure_ratchet.py`): a file passes 1,000 lines, a function 100 lines, a directory 40 modules, a `src` module imports `app`, or a root folder falls outside the `.fleet.toml` `shape` + `extra_roots`; never `--allow-additions` without review; where code goes: `docs/layout.md`.
- instruction (`scripts/instruction_ratchet.py`): a prompt-audit rule hit count in `CLAUDE.md` / `AGENTS.md` rises or an instruction file passes its size cap.
- doc-refs (`scripts/doc_refs_ratchet.py`): `README.md` / `CLAUDE.md` / `docs/**/*.md` names a repo path, `python -m` module or relative link that does not exist.
- dead-code (`scripts/dead_code_ratchet.py`): a new Python function, class or method that nothing in the tree refers to.
- static (`scripts/static_ratchet.py`): a duplicated block, an unused import or variable, or a curated ruff bug/security finding; needs `npx` and `ruff`, and a missing one is NOT CONFIRMED, never a pass.
- comment (`scripts/comment_ratchet.py`): a product-code file carries more `#NNN` issue references in comments than recorded.
- conventions (`scripts/conventions_ratchet.py`): a Python file has more hits of an enabled rule than recorded. The rules enabled in `.fleet.toml`: `no-window`, `logging-not-print`, `no-drive-path`, `subprocess-timeout`, plus the state suspects `state-literal`, `state-set-repeat` and `state-write` (a lifecycle string or flag handled outside a declared `[[state_machines]]` module). A call that must break a rule carries a reasoned `# <rule>-exempt: ...` marker.
- request budget (`scripts/request_budget_ratchet.py`): a file gains a fixed-rate poll, a sub-2 s poll, an unwatched loop that sleeps under 5 s or starts a process, a default-pool call (`asyncio.to_thread`), or a web app lacks the timing middleware; a loop that must run unwatched is declared in `.fleet.toml` `[[request_budget.loops]]` with its reason.
- windows only (`scripts/windows_only_ratchet.py`): a test module gains a Windows-only API use (a `win32*` module, `ctypes.windll`, `os.startfile`, `subprocess.CREATE_NO_WINDOW`, an unset `ProgramFiles`-style `os.environ[...]` read, a planted `.exe` under a faked install folder) without `@pytest.mark.windows_only`, the marker the Mac nightly's unit leg excludes; a false positive carries `# windows-only-exempt: <reason>`.
- probe fake (`scripts/probe_fake_ratchet.py`): a process or port probe module named in `.fleet.toml` `[probe_fake_ratchet]` `probes` has no test faking each platform's probe output, or changes with no change to a test that imports it. A diff touching one prints `MAC_NIGHTLY: unverified`; report that as unverified, apart from the gate's pass.
- runtime write (`scripts/runtime_write_ratchet.py`): a Python file gains a write target that resolves under a code folder (`src`, `app`, `scripts`), or the test run leaves an untracked or ignored file there; a target it cannot resolve is NOT CONFIRMED, never clean.
- personal data (`scripts/personal_data_ratchet.py`): a tracked file gains a local user path, a personal email address, the owner's handle as a value or a word from the machine-local term list; that list is never committed or printed, and a computer without one gets NOT CONFIRMED, never a pass.

```powershell
& .\scripts\verify-before-ship.ps1
```

Individual stages, if iterating on one:
- Syntax: `& .\.venv\Scripts\python.exe -m compileall -q app src tests`
- Lint: `ruff check .`
- Unit tests only: `& .\.venv\Scripts\python.exe -m pytest --ignore=tests/e2e`
- Full suite incl. e2e (needs `playwright install chromium` once): `& .\.venv\Scripts\python.exe -m pytest`

Run `verify-before-ship.ps1` before declaring any UI-touching change done — it auto-boots Streamlit for the e2e smoke test, so it never skips the boot check the way a bare `pytest --ignore=tests/e2e` would.

## CI expectations

- No hosted workflow. The Mac Mini nightly (`project-scaffolding`'s `nightly-mac`, this repo's `[ci.nightly]` table in `.fleet.toml`) is the one CI. It runs from a fresh `.venv` whenever `main` moved since the last green night, and every Sunday: the unit leg (everything outside `tests/e2e` except `windows_only` tests, so the semantic layer's validate, `build --check` and golden-question eval tests are in it) and the Streamlit boot smoke test on WebKit.
- **Advisory, not a merge gate**: the local gate is the per-change contract, no PR or push starts a run, so there is no CI run to wait on. A red night files a `main's nightly gate is red` issue.

## Restart and verify before hand-off

No tray, PWA, or long-lived background service — `launch_app.bat` starts a local Streamlit dev server on demand (default `http://localhost:8501`). The file-watcher hot-reloads most edits; a full restart is only needed after changes to `st.set_page_config`, top-level imports, or `config/pipeline.json` defaults read at import time.

**Restart safely.** Close the console window `launch_app.bat` opened (or `Ctrl+C` in it) rather than killing Python processes by name (could take down an unrelated Python process). Re-run `launch_app.bat` (or `& .\.venv\Scripts\python.exe -m streamlit run app\app.py`) and confirm the browser reloads the **Execution** page with the new behavior visible before calling a change done.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's internal structure (Streamlit `app/` views, the `src/pipelines/oracle_to_bigquery.py` orchestrator and its mock pipeline stages, the local-LLM-hub dependency, the standalone `tests/audits/` schema audit, `tests/`/`scripts/`) — the per-repo counterpart to the fleet diagram `ferraroroberto/fleet-config`'s `/system-map` generates. Update it in the same PR as any material structural change (new pipeline stage, module moved or renamed, new external dependency), like a `.fleet.toml` `description`. Not auto-generated, not covered by `scripts/verify-before-ship.ps1`.

## This repository
Oracle to GCP is a local Streamlit + Python pipeline prototype translating Oracle SQL scripts to BigQuery Standard SQL through a deterministic, inspectable validation loop. It uses SQLite mock databases for the Oracle and BigQuery sides, with the local LLM hub called only as a stateless translation function when available.

The semantic layer is a separate, self-contained research spike (a mock team semantic layer: the `sl` toolkit in `src/semantic_layer/`, its definitions in `data/semantic_layer/`, its tests in `tests/semantic_layer/`, and the `.github/skills/semantic-*` agent skills). It must never import from the sibling `src/` modules or `tests/audits/` — it is designed to be lifted out and ported. After changing its YAML under `data/semantic_layer/domains/`, run `python -m src.semantic_layer build` and commit the regenerated `data/semantic_layer/build/` (the gate's `build --check` fails otherwise). Its content is fictitious; this repo is public.

See `README.md` for operation and `docs/architecture-rationale.md` for design reasoning.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`scripts/glossary_ratchet.py`) in the gate fails a new use of a word either lists under _Avoid_.
