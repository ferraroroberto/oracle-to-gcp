# Start here: install and run Oracle to GCP

This page takes Oracle to GCP from a fresh clone to a running app, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. How the app works once it runs: [quick-reference.md](quick-reference.md).

The app is a local Streamlit prototype. It needs no cloud account and no database to run: Oracle and BigQuery are SQLite mocks, and the local LLM hub is optional (a deterministic translator takes over when it is not reachable).

## 1. Check the prerequisites

You need Windows 10 or 11, `git` and Python 3.12 or newer. (`launch_app.sh` is the macOS and Linux equivalent of `launch_app.bat`; the commands below are PowerShell.)

```powershell
git --version
py -3 --version
```

- **Check:** both print a version, and Python is 3.12 or newer.
- **If it fails:** install the missing tool from [git-scm.com](https://git-scm.com/downloads) or [python.org](https://www.python.org/downloads/), open a new terminal and run the check again.

## 2. Clone and set up

```powershell
git clone https://github.com/ferraroroberto/oracle-to-gcp.git
cd oracle-to-gcp
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- **Check:** the last command ends without an error, and `& .\.venv\Scripts\python.exe -c "import streamlit, pandas, openpyxl"` prints nothing.
- **If it fails:** the pip output names the package it could not install; fix the network or proxy problem it reports and run the `pip install` line again, which is safe to repeat.

## 3. Configure

Nothing to do for the demo: `config/pipeline.json` is committed with working defaults (local hub at `http://127.0.0.1:8000`, mock Oracle and BigQuery, repair limit, output folders). The app's **Connection Configuration** and **Advanced JSON** tabs edit it later. To prove the setup before starting the UI, run the whole mock pipeline once without the hub:

```powershell
& .\.venv\Scripts\python.exe -m src.pipelines.oracle_to_bigquery --no-use-local-hub
```

- **Check:** the run ends with `status=validated` and `data/output/mock_run/final_bigquery.sql` exists.
- **If it fails:** the log lines above the error name the stage that failed (`Stage 3 table preflight`, `Stage 6 mismatch`, and so on). A stage message about a missing file means the command was not run from the repository root; `cd` into it and run it again.

## 4. Secrets (human)

Skip this step for the demo. It is only needed to point the app at a real LLM provider, Oracle or Google Cloud. Create a `.env` file in the repository root, and the owner types each value; the names are listed in the README, section "Local LLM Hub": `LLM_API_KEY`, `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_OAUTH_CLIENT_SECRET`, `ORACLE_USERNAME`, `ORACLE_PASSWORD` (and `ORACLE_DSN` for the standalone schema audit). `.env` is git-ignored and never committed.

- **Check:** the key names you need are present in `.env`; never print the values.
- **If it fails:** a missing key makes the matching connection test in the **Connection Configuration** tab report the variable name that is empty; add it to `.env` and rerun the test.

## 5. Start the app

```powershell
.\launch_app.bat
```

- **Check:** the console prints `Local URL: http://localhost:8501`, `http://localhost:8501/_stcore/health` answers `ok`, and the browser shows the **Execution** page.
- **If it fails:** the error is in the console window `launch_app.bat` opened. The usual causes are a missing `.venv` (repeat step 2) and port 8501 already in use by another Streamlit; close that one, or run `& .\.venv\Scripts\python.exe -m streamlit run app\app.py --server.port 8502`.

## 6. Optional: share the demo (human)

`launch_server.bat` starts the same app and exposes it through a Cloudflare Tunnel so the demo can be shown to someone else. It needs `cloudflared` installed, which is the owner's choice: see [Share the demo](../README.md#share-the-demo).

- **Check:** the console prints a public `https://` address that opens the demo page with only the built-in demo script.
- **If it fails:** `cloudflared` is not on `PATH`; install it and open a new terminal.

## Next

- How the app works behind the screens: [quick-reference.md](quick-reference.md).
- Where code goes: [layout.md](layout.md). Why it is built this way: [architecture-rationale.md](architecture-rationale.md).

## For an agent

Work the steps in order and run each success check before the next step. Stop and ask the owner at every step marked **human**: step 4 (secret values) and step 6 (the public tunnel). Never invent a secret, never write a value into `.env` the owner has not given, and never delete a file to get past a failed step.
