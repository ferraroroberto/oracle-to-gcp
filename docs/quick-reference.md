# Quick reference: how Oracle to GCP works

Oracle to GCP is a local prototype that translates Oracle SQL scripts into BigQuery Standard SQL through a deterministic, inspectable validation loop, with SQLite mocks standing in for Oracle and BigQuery. It is used by the person demoing or evaluating the translation approach. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| Streamlit app | `launch_app.bat` (`launch_app.sh` on macOS and Linux) | serves the UI and runs the pipeline in the same process |
| Cloudflare tunnel (optional) | `launch_server.bat` (`launch_server.sh`) | starts the same app in shared mode and exposes it over a public HTTPS address |
| Pipeline CLI | you, `python -m src.pipelines.oracle_to_bigquery` | runs the pipeline once with no UI and exits |
| Local LLM hub (not part of this repo) | the hub's own repo | answers translation requests; the pipeline falls back to the deterministic translator when it is down |

There is no tray, service or background worker.

## Ports

| Port | Serves | Notes |
|---|---|---|
| 8501 | the Streamlit app | Streamlit's default, loopback only (`.streamlit/config.toml`); `launch_server.bat` also uses it |
| 8000 | the local LLM hub | external, optional; `llm.base_url` in `config/pipeline.json`, overridden by `LLM_BASE_URL` |

## Where state lives

| State | Location | Kept across an update |
|---|---|---|
| settings | `config/pipeline.json` (tracked; the UI tabs write it) | yes, but a pull that changes it over local edits needs a merge |
| table correspondence registry | `data/table_registry.db` | yes, git-ignored |
| run outputs: SQL, reports, traces, mock databases | `data/output/` | yes, git-ignored |
| input copies and file-backed run folders | `data/input/` | yes, git-ignored |
| secrets | `.env` in the repository root | yes, never committed |
| logs | `data/logs/` | yes, git-ignored |

## Restart matrix

| You changed | Restart |
|---|---|
| Python under `app/` or `src/`, or Markdown | nothing: Streamlit's file watcher reloads the page |
| `st.set_page_config`, a top-level import, or a default in `config/pipeline.json` read at import time | the app: close the console window `launch_app.bat` opened (or `Ctrl+C` in it), then run `launch_app.bat` again |
| `.env`, adding a key | nothing: the file is read each time a secret is looked up |
| `.env`, changing a value already loaded | the app, the same way: a value already in the process environment is not overridden |

Never kill Python processes by name; another Python process on the machine may not be this app. There is no version endpoint: after a restart, reload the **Execution** page and see the change before calling it live. `http://localhost:8501/_stcore/health` answers `ok` while the server is up.

## Go deeper

- [start-here.md](start-here.md): install and first run.
- [architecture-rationale.md](architecture-rationale.md) and [architecture.mmd](architecture.mmd): why it is built this way and how its parts connect.
- [layout.md](layout.md): where new code goes.
- [table-mapping-state.md](table-mapping-state.md) and [translation-run-state.md](translation-run-state.md): the readiness and run state machines.
- [../README.md](../README.md): features, CLI options, the standalone audits.
