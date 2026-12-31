"""Streamlit view for traceable Oracle-to-BigQuery execution."""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

import streamlit as st

from app.log_panel import stream_to_streamlit
from src import clear_log_buffer, get_logger
from src.config import SHARED_MODE
from src.execution import (
    ensure_execution_input_dir,
    find_previous_results,
    list_sql_scripts,
    load_report_json,
    run_sql_batch,
    run_sql_file,
)
from src.mock_environment import load_demo_script, load_mapping_registry
from src.pipeline_config import (
    DEFAULT_PIPELINE_CONFIG_PATH,
    config_to_dict,
    load_pipeline_config,
    with_overrides,
    write_pipeline_config,
)
from src.pipelines import oracle_to_bigquery
from src.secrets import redact
from src.tables.connections import test_all_connections
from src.tables.table_registry import (
    STORED_STATUSES,
    TableMapping,
    derive_mapping_state,
    export_csv,
    import_csv,
    list_column_mappings,
    list_mappings,
    template_csv,
    upsert_mapping,
)
from src.translation.sql_models import RunReport

log = get_logger("ui.execution")


def render() -> None:
    st.header("Oracle to BigQuery Execution")

    if SHARED_MODE:
        # Reached through launch_server.*'s shared link: run the built-in demo
        # with the on-disk config, and nothing that edits config or touches
        # host paths.
        log.info("UI: shared mode, Execution page limited to the built-in demo")
        st.info(
            "Shared demo: this link runs the built-in example script only. "
            "Configuration, file execution and registry editing are available "
            "when the app is launched locally with launch_app."
        )
        _render_demo_tab(load_pipeline_config(), editable=False)
        return

    config_path = st.text_input(
        "Pipeline config JSON",
        value=str(DEFAULT_PIPELINE_CONFIG_PATH),
        key="pipeline_config_path",
    )
    try:
        pipeline_config = load_pipeline_config(Path(config_path))
        # The editors save what they show, so they show the file, not the LLM_* env overrides.
        disk_config = load_pipeline_config(Path(config_path), apply_env=False)
    except Exception as exc:
        _report_failure("Could not load pipeline config", exc)
        return

    demo_tab, execution_tab, config_tab, table_tab, raw_tab = st.tabs(
        ["Demo", "Execution", "Connection Configuration", "Table Correspondence", "Advanced JSON"]
    )
    with demo_tab:
        _render_demo_tab(pipeline_config)
    with execution_tab:
        _render_execution_tab(pipeline_config)
    with config_tab:
        _render_connection_configuration_tab(Path(config_path), disk_config, pipeline_config)
    with table_tab:
        _render_table_correspondence_tab(pipeline_config.execution.table_registry_path)
    with raw_tab:
        _render_configuration_tab(Path(config_path), disk_config)


def _report_failure(action: str, exc: Exception) -> None:
    """Log the full error; show the page only its type, since the text can hold host paths."""
    log.error(action, exc_info=exc)
    st.error(f"{action} ({type(exc).__name__}). The app console has the details.")


def _render_demo_tab(pipeline_config, editable: bool = True) -> None:
    if editable:
        script = st.text_area(
            "Oracle script",
            value=load_demo_script(),
            height=320,
            key="demo_oracle_script",
        )
    else:
        script = load_demo_script()
        st.markdown("**Oracle script**")
        st.code(script, language="sql")
    active_config = _render_run_controls("demo", pipeline_config)

    with st.expander("Mapping registry", expanded=False):
        st.json(load_mapping_registry())
    _render_active_config(active_config)

    # security-exempt: open to every visitor by design: shared mode runs only the built-in script, one run at a time
    if st.button("Run demo translation", type="primary", key="demo_run_translation"):
        if not _demo_run_lock().acquire(blocking=False):
            st.warning("Another demo run is in progress. Wait for it to finish, then run again.")
            return
        try:
            _run_demo_translation(script, active_config)
        finally:
            _demo_run_lock().release()


@st.cache_resource
def _demo_run_lock() -> threading.Lock:
    """One lock for every session of this server process (runs share one output directory)."""
    return threading.Lock()


def _run_demo_translation(script: str, active_config) -> None:
    clear_log_buffer()
    log.info("UI: starting demo Oracle to BigQuery translation")
    try:
        report = stream_to_streamlit(lambda: oracle_to_bigquery.run(script=script, pipeline_config=active_config))
    except Exception:
        log.exception("Demo translation run failed")
        st.error("Translation run failed. See the log panel above.")
        return
    _render_report(report)


def _render_execution_tab(pipeline_config) -> None:
    ensure_execution_input_dir(pipeline_config)
    active_config = _render_run_controls("execution", pipeline_config)

    mode = st.radio(
        "Execution mode",
        ["Single file", "Batch directory"],
        horizontal=True,
        key="execution_mode",
    )
    default_dir = str(ensure_execution_input_dir(active_config))
    if mode == "Single file":
        sql_path = st.text_input("SQL file path", value="", key="execution_sql_file")
        # security-exempt: local app only: .streamlit/config.toml binds loopback and shared mode returns before this tab
        if st.button("Run selected SQL", type="primary", key="execution_run_single"):
            _run_single_file(sql_path, active_config)
    else:
        input_dir = st.text_input("SQL directory", value=default_dir, key="execution_sql_dir")
        try:
            scripts = list_sql_scripts(input_dir)
        except Exception as exc:
            _report_failure("Could not scan directory", exc)
            scripts = []
        st.caption(f"{len(scripts)} SQL file(s) found")
        if scripts:
            st.dataframe([{"script": str(path)} for path in scripts], width="stretch")
        # security-exempt: local app only: .streamlit/config.toml binds loopback and shared mode returns before this tab
        if st.button("Run batch", type="primary", key="execution_run_batch"):
            _run_batch(input_dir, active_config)

    st.divider()
    _render_previous_results(active_config)


def _render_connection_configuration_tab(config_path: Path, disk_config, effective_config) -> None:
    st.caption("Edit production-shaped connection metadata. Secrets stay in .env/environment variables, not JSON.")
    if effective_config.llm != disk_config.llm:
        st.info("LLM_BASE_URL / LLM_MODEL / LLM_TIMEOUT_SECONDS environment variables override the saved LLM settings for runs.")
    raw = config_to_dict(disk_config)

    with st.form("connection_config_form"):
        st.subheader("LLM")
        llm = raw["llm"]
        col1, col2, col3 = st.columns(3)
        llm["base_url"] = col1.text_input("LLM base URL", value=llm["base_url"], key="cfg_llm_base_url")
        llm["model"] = col2.text_input("Model", value=llm["model"], key="cfg_llm_model")
        llm["request_format"] = col3.selectbox(
            "Request format",
            ["openai_chat", "anthropic_messages"],
            index=0 if llm.get("request_format") == "openai_chat" else 1,
            key="cfg_llm_format",
        )
        col1, col2, col3 = st.columns(3)
        llm["timeout_seconds"] = col1.number_input(
            "Timeout seconds", min_value=0.1, value=float(llm["timeout_seconds"]), key="cfg_llm_timeout"
        )
        llm["temperature"] = col2.number_input(
            "Temperature", min_value=0.0, max_value=2.0, value=float(llm["temperature"]), key="cfg_llm_temp"
        )
        llm["api_key_env_var"] = col3.text_input(
            "API key env var", value=llm.get("api_key_env_var", ""), key="cfg_llm_api_key_env"
        )

        st.subheader("Google Cloud / BigQuery")
        gcp = raw["google_cloud"]
        bq = raw["bigquery"]
        col1, col2, col3 = st.columns(3)
        gcp["project_id"] = col1.text_input("GCP project", value=gcp["project_id"], key="cfg_gcp_project")
        gcp["location"] = col2.text_input("GCP location", value=gcp["location"], key="cfg_gcp_location")
        gcp_auth_modes = ["mock", "application_default", "oauth", "service_account"]
        gcp["auth_mode"] = col3.selectbox(
            "GCP auth mode",
            gcp_auth_modes,
            index=gcp_auth_modes.index(gcp["auth_mode"]) if gcp.get("auth_mode") in gcp_auth_modes else 0,
            key="cfg_gcp_auth",
        )
        col1, col2, col3 = st.columns(3)
        bq["project_id"] = col1.text_input("BigQuery project", value=bq["project_id"], key="cfg_bq_project")
        bq["dataset"] = col2.text_input("BigQuery dataset", value=bq["dataset"], key="cfg_bq_dataset")
        bq["location"] = col3.text_input("BigQuery location", value=bq["location"], key="cfg_bq_location")

        st.subheader("Oracle")
        oracle = raw["oracle"]
        col1, col2, col3, col4 = st.columns(4)
        oracle["host"] = col1.text_input("Host", value=oracle["host"], key="cfg_oracle_host")
        oracle["port"] = int(col2.number_input("Port", min_value=1, value=int(oracle["port"]), key="cfg_oracle_port"))
        oracle["service_name"] = col3.text_input("Service name", value=oracle["service_name"], key="cfg_oracle_service")
        oracle["default_schema"] = col4.text_input("Default schema", value=oracle["default_schema"], key="cfg_oracle_schema")
        col1, col2 = st.columns(2)
        oracle["username_env_var"] = col1.text_input(
            "Username env var", value=oracle.get("username_env_var", ""), key="cfg_oracle_user_env"
        )
        oracle["password_env_var"] = col2.text_input(
            "Password env var", value=oracle.get("password_env_var", ""), key="cfg_oracle_password_env"
        )

        # security-exempt: local app only: .streamlit/config.toml binds loopback and shared mode returns before this tab
        submitted = st.form_submit_button("Save connection configuration", type="primary")
    if submitted:
        try:
            saved = write_pipeline_config(config_path, raw)
        except Exception as exc:
            _report_failure("Could not save config", exc)
            return
        st.success(f"Saved config to {saved.path}")
        st.json(redact(config_to_dict(saved)))

    if st.button("Test configured connections", key="test_connections"):
        results = [result.to_dict() for result in test_all_connections(effective_config)]
        st.dataframe(results, width="stretch")
        st.json(results)


def _render_table_correspondence_tab(registry_path: str) -> None:
    st.caption("Maintain the durable Oracle↔BigQuery correspondence registry. Import/export uses CSV for easy spreadsheet editing.")
    rows = list_mappings(registry_path)
    st.download_button(
        "Download CSV template",
        data=template_csv(),
        file_name="table_correspondence_template.csv",
        mime="text/csv",
        key="download_registry_template",
    )
    if rows:
        st.download_button(
            "Export current registry CSV",
            data=export_csv(registry_path),
            file_name="table_correspondence.csv",
            mime="text/csv",
            key="export_registry_csv",
        )
        st.dataframe(
            [{**asdict(row), "state": derive_mapping_state(row).describe()} for row in rows],
            width="stretch",
        )
    else:
        st.info("No correspondence rows yet. Run a script preflight or import a CSV template.")

    uploaded = st.file_uploader("Import correspondence CSV", type=["csv"], key="import_registry_csv")
    if uploaded is not None and st.button("Import CSV", type="primary", key="import_registry_button"):
        try:
            count = import_csv(uploaded.getvalue().decode("utf-8"), registry_path)
        except Exception as exc:
            _report_failure("Could not import CSV", exc)
        else:
            st.success(f"Imported {count} row(s). Refresh the app to see the updated registry.")

    with st.expander("Schema compatibility preflight", expanded=False):
        column_rows = list_column_mappings(path=registry_path)
        if not column_rows:
            st.info("No column compatibility rows yet. Run a demo or file execution to refresh schema preflight metadata.")
        else:
            incompatible = [row for row in column_rows if row.compatibility_status != "compatible"]
            if incompatible:
                st.warning(f"{len(incompatible)} column compatibility issue(s) found.")
            else:
                st.success("All refreshed column mappings are compatible.")
            st.dataframe([asdict(row) for row in column_rows], width="stretch")

    with st.expander("Add or edit one row", expanded=False):
        with st.form("mapping_row_form"):
            col1, col2, col3 = st.columns(3)
            oracle_schema = col1.text_input("Oracle schema", value="demo", key="map_oracle_schema")
            oracle_table = col2.text_input("Oracle table", key="map_oracle_table")
            status = col3.selectbox("Status", list(STORED_STATUSES), key="map_status")
            col1, col2, col3 = st.columns(3)
            bq_project = col1.text_input("BigQuery project", value="mock-gcp-project", key="map_bq_project")
            bq_dataset = col2.text_input("BigQuery dataset", value="mock_dataset", key="map_bq_dataset")
            bq_table = col3.text_input("BigQuery table", key="map_bq_table")
            col1, col2 = st.columns(2)
            oracle_reachable = col1.checkbox("Oracle reachable", key="map_oracle_reachable")
            bq_reachable = col2.checkbox("BigQuery reachable", key="map_bq_reachable")
            notes = st.text_area("Notes", key="map_notes")
            # security-exempt: local app only: .streamlit/config.toml binds loopback and shared mode returns before this tab
            if st.form_submit_button("Save row"):
                upsert_mapping(
                    TableMapping(
                        oracle_schema=oracle_schema,
                        oracle_table=oracle_table,
                        bigquery_project=bq_project,
                        bigquery_dataset=bq_dataset,
                        bigquery_table=bq_table,
                        status=status,
                        oracle_reachable=oracle_reachable,
                        bigquery_reachable=bq_reachable,
                        notes=notes,
                    ),
                    registry_path,
                )
                st.success("Saved row. Refresh the app to see the updated registry.")


def _render_configuration_tab(config_path: Path, pipeline_config) -> None:
    st.caption("Advanced: edit the raw JSON config saved on disk. Invalid JSON is rejected before writing.")
    raw_json = st.text_area(
        "Config JSON",
        value=json.dumps(config_to_dict(pipeline_config), indent=2),
        height=520,
        key="config_json_editor",
    )
    # security-exempt: local app only: .streamlit/config.toml binds loopback and shared mode returns before this tab
    if st.button("Save configuration", type="primary", key="save_pipeline_config"):
        try:
            raw = json.loads(raw_json)
            saved = write_pipeline_config(config_path, raw)
        except json.JSONDecodeError as exc:
            # security-exempt: two integers from the parser, no exception text
            st.error(f"Invalid JSON at line {exc.lineno}, column {exc.colno}.")
            return
        except Exception as exc:
            _report_failure("Could not save config", exc)
            return
        st.success(f"Saved config to {saved.path}")
        st.json(config_to_dict(saved))


def _render_run_controls(prefix: str, pipeline_config):
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        use_local_hub = st.toggle(
            "Use local LLM hub",
            value=pipeline_config.run.use_local_hub,
            key=f"{prefix}_use_local_hub",
        )
    with col2:
        simulate_repair = st.toggle(
            "Simulate repair path",
            value=pipeline_config.run.simulate_repair_path,
            key=f"{prefix}_simulate_repair",
        )
    with col3:
        repair_limit = st.number_input(
            "Repair limit",
            min_value=0,
            max_value=5,
            value=pipeline_config.run.repair_limit,
            key=f"{prefix}_repair_limit",
        )
    with col4:
        trace_enabled = st.toggle(
            "Trace/debug",
            value=pipeline_config.trace.enabled,
            key=f"{prefix}_trace_enabled",
        )
    return with_overrides(
        pipeline_config,
        use_local_hub=use_local_hub,
        simulate_repair_path=simulate_repair,
        repair_limit=int(repair_limit),
        trace_enabled=trace_enabled,
    )


def _render_active_config(active_config) -> None:
    with st.expander("Active LLM prompt and parameters", expanded=False):
        st.json(
            {
                "base_url": active_config.llm.base_url,
                "model": active_config.llm.model,
                "timeout_seconds": active_config.llm.timeout_seconds,
                "temperature": active_config.llm.temperature,
                "extra_parameters": active_config.llm.extra_parameters,
            }
        )
        st.markdown("**System message**")
        st.code(active_config.llm.system_message, language="text")
        st.markdown("**User prompt template**")
        st.code(active_config.llm.user_prompt_template, language="text")
    with st.expander("Active pipeline config", expanded=False):
        st.json(asdict(active_config))


def _run_single_file(sql_path: str, active_config) -> None:
    clear_log_buffer()
    log.info("UI: starting file-backed SQL execution")
    try:
        result = stream_to_streamlit(lambda: run_sql_file(sql_path, pipeline_config=active_config))
    except Exception:
        log.exception("File-backed execution failed")
        st.error("Execution failed. See the log panel above.")
        return
    st.success(f"{result.script_path.name}: {result.status}")
    st.code(str(result.result_dir), language="text")
    _render_loaded_report(load_report_json(result.artifacts["run_report_json"]))


def _run_batch(input_dir: str, active_config) -> None:
    clear_log_buffer()
    log.info("UI: starting batch SQL execution")
    try:
        results = stream_to_streamlit(lambda: run_sql_batch(input_dir, pipeline_config=active_config))
    except Exception:
        log.exception("Batch execution failed")
        st.error("Batch execution failed. See the log panel above.")
        return
    st.success(f"Batch complete: {len(results)} script(s)")
    st.dataframe(
        [
            {
                "script": str(result.script_path),
                "status": result.status,
                "error": result.error,
                "result_dir": str(result.result_dir),
                "report": result.artifacts.get("run_report_json", ""),
            }
            for result in results
        ],
        width="stretch",
    )


def _render_previous_results(active_config) -> None:
    result_root = st.text_input(
        "Previous result search directory",
        value=str(ensure_execution_input_dir(active_config)),
        key="previous_result_root",
    )
    reports = find_previous_results(result_root, result_suffix=active_config.execution.result_suffix)
    st.caption(f"{len(reports)} previous report(s) found")
    if not reports:
        return
    labels = [f"{path.parent.name} / {path.name}" for path in reports]
    selected = st.selectbox("Previous result", labels, key="previous_result_select")
    selected_path = reports[labels.index(selected)]
    col1, col2 = st.columns(2)
    with col1:
        if st.button("Load selected result", key="load_selected_result"):
            st.session_state["loaded_execution_report"] = str(selected_path)
    with col2:
        if st.button("Load latest result", key="load_latest_result"):
            st.session_state["loaded_execution_report"] = str(reports[0])

    loaded = st.session_state.get("loaded_execution_report")
    if loaded:
        _render_loaded_report(load_report_json(loaded))


def _render_report(report: RunReport) -> None:
    st.success(f"Run status: {report.status}")
    st.subheader("Resolved variables")
    st.json(report.resolved_variables)

    st.subheader("Unit status")
    st.dataframe(
        [
            {
                "id": unit.id,
                "type": unit.statement_type,
                "sources": ", ".join(unit.sources),
                "targets": ", ".join(unit.targets),
                "status": unit.status,
                "repairs": unit.repair_attempts,
                "translator": unit.translator,
            }
            for unit in report.units
        ],
        width="stretch",
    )

    st.subheader("Final BigQuery script")
    st.code(report.final_bigquery_script, language="sql")
    _render_lineage_map(report.artifacts)
    _render_artifacts(report.artifacts, report.trace)
    with st.expander("Full report"):
        st.json(asdict(report))


def _render_loaded_report(report: dict[str, Any]) -> None:
    st.subheader("Loaded result")
    st.success(f"Run status: {report.get('status', 'unknown')}")
    st.subheader("Final BigQuery script")
    st.code(str(report.get("final_bigquery_script", "")), language="sql")
    _render_lineage_map(report.get("artifacts", {}))
    _render_artifacts(report.get("artifacts", {}), report.get("trace", []))
    with st.expander("Full loaded report"):
        st.json(report)


def _render_lineage_map(artifacts: dict[str, str]) -> None:
    lineage_path = artifacts.get("lineage_md")
    if not lineage_path:
        return
    st.subheader("SQL Lineage Map")
    try:
        content = Path(lineage_path).read_text(encoding="utf-8")
    except OSError as exc:
        log.warning("Could not load lineage map", exc_info=exc)
        st.warning(f"Could not load lineage map ({type(exc).__name__}).")
        return
    with st.expander("Dependency-staged lineage", expanded=True):
        st.markdown(content)


def _render_artifacts(artifacts: dict[str, str], trace: list[dict[str, Any]]) -> None:
    st.subheader("Artifacts")
    st.json(artifacts)
    if trace:
        st.subheader("Trace/debug artifact")
        st.code(artifacts.get("run_trace_json", "(trace disabled)"), language="text")
        st.dataframe(
            [
                {
                    "timestamp": event["timestamp"],
                    "stage": event["stage"],
                    "event": event["event"],
                }
                for event in trace
            ],
            width="stretch",
        )
        with st.expander("Trace event details"):
            st.json(trace)
