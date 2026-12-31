"""Disk-backed pipeline configuration."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from src.config import (
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_TIMEOUT_SECONDS,
    ROOT_DIR,
    resolve_under_root,
)
from src.storage.fs_write import ensure_dir, write_text_file

DEFAULT_PIPELINE_CONFIG_PATH = ROOT_DIR / "config" / "pipeline.json"


@dataclass(slots=True)
class RunOptions:
    """Configurable defaults for one pipeline run."""

    use_local_hub: bool = True
    simulate_repair_path: bool = True
    repair_limit: int = 3
    output_dir: str = "data/output/mock_run"


@dataclass(slots=True)
class ExecutionConfig:
    """Configurable file-backed execution defaults."""

    default_input_dir: str = "data/input/sql_scripts"
    result_suffix: str = "_bq"
    table_registry_path: str = "data/table_registry.db"


@dataclass(slots=True)
class LLMConfig:
    """Configurable LLM request settings."""

    base_url: str = LLM_BASE_URL
    model: str = LLM_MODEL
    timeout_seconds: float = LLM_TIMEOUT_SECONDS
    temperature: float = 0
    request_format: str = "openai_chat"
    auth_mode: str = "bearer"
    api_key_env_var: str = "LLM_API_KEY"
    authorization_header_env_var: str = ""
    system_message: str = (
        "You are a deterministic SQL dialect translator. "
        "Do not invent tables. Return one SQL statement."
    )
    user_prompt_template: str = (
        "Translate this Oracle SQL statement to BigQuery Standard SQL. "
        "Return only SQL, no markdown. Use this lower-case table mapping: "
        "{mapping_json}\n\n{oracle_sql}"
    )
    extra_parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class GoogleCloudConfig:
    """Google Cloud project and OAuth/application-default metadata."""

    project_id: str = "mock-gcp-project"
    location: str = "EU"
    auth_mode: str = "mock"
    credentials_env_var: str = "GOOGLE_APPLICATION_CREDENTIALS"
    oauth_client_env_var: str = "GOOGLE_OAUTH_CLIENT_SECRET"
    scopes: list[str] = field(default_factory=lambda: ["https://www.googleapis.com/auth/cloud-platform"])


@dataclass(slots=True)
class BigQueryConfig:
    """BigQuery target defaults and credential references."""

    project_id: str = "mock-gcp-project"
    dataset: str = "mock_dataset"
    location: str = "EU"
    auth_mode: str = "mock"
    credentials_env_var: str = "GOOGLE_APPLICATION_CREDENTIALS"


@dataclass(slots=True)
class OracleConfig:
    """Oracle source defaults and environment-backed secret references."""

    host: str = "mock-oracle.local"
    port: int = 1521
    service_name: str = "ORCLPDB1"
    sid: str = ""
    default_schema: str = "DEMO"
    username_env_var: str = "ORACLE_USERNAME"
    password_env_var: str = "ORACLE_PASSWORD"
    auth_mode: str = "mock"


@dataclass(slots=True)
class TraceConfig:
    """Configurable trace capture behavior."""

    enabled: bool = True
    verbose: bool = True
    capture_llm_payloads: bool = True
    capture_query_results: bool = True
    max_query_rows: int = 50


@dataclass(slots=True)
class PipelineConfig:
    """Complete pipeline configuration loaded from JSON."""

    run: RunOptions = field(default_factory=RunOptions)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    google_cloud: GoogleCloudConfig = field(default_factory=GoogleCloudConfig)
    bigquery: BigQueryConfig = field(default_factory=BigQueryConfig)
    oracle: OracleConfig = field(default_factory=OracleConfig)
    trace: TraceConfig = field(default_factory=TraceConfig)
    path: str = ""


def _config_from_raw(raw: dict[str, Any], config_path: Path) -> PipelineConfig:
    """Build a PipelineConfig from a parsed JSON mapping, rejecting unknown keys per section."""
    return PipelineConfig(
        run=RunOptions(**raw.get("run", {})),
        execution=ExecutionConfig(**raw.get("execution", {})),
        llm=LLMConfig(**raw.get("llm", {})),
        google_cloud=GoogleCloudConfig(**raw.get("google_cloud", {})),
        bigquery=BigQueryConfig(**raw.get("bigquery", {})),
        oracle=OracleConfig(**raw.get("oracle", {})),
        trace=TraceConfig(**raw.get("trace", {})),
        path=str(config_path),
    )


# Environment variable -> (LLMConfig field, parser). The committed JSON always
# names these fields, so the variables must override the loaded value to have
# any effect (README documents them as overrides).
LLM_ENV_OVERRIDES: dict[str, tuple[str, type]] = {
    "LLM_BASE_URL": ("base_url", str),
    "LLM_MODEL": ("model", str),
    "LLM_TIMEOUT_SECONDS": ("timeout_seconds", float),
}


def _env_llm_updates() -> dict[str, Any]:
    """Read the LLM_* overrides that are set (non-empty) in the current environment."""
    updates: dict[str, Any] = {}
    for env_name, (field_name, parse) in LLM_ENV_OVERRIDES.items():
        value = os.environ.get(env_name, "").strip()
        if not value:
            continue
        try:
            updates[field_name] = parse(value)
        except ValueError as exc:
            raise ValueError(f"{env_name} must be a valid {parse.__name__}, got {value!r}") from exc
    return updates


def load_pipeline_config(path: Path | str | None = None, *, apply_env: bool = True) -> PipelineConfig:
    """Load pipeline configuration from JSON, falling back to defaults.

    With ``apply_env`` the ``LLM_*`` environment variables override the loaded
    LLM settings (the effective config a run uses). Pass ``apply_env=False``
    for the on-disk values, which a config editor must save back unchanged.
    """
    config_path = resolve_under_root(path if path is not None else DEFAULT_PIPELINE_CONFIG_PATH)
    if config_path.exists():
        # security-exempt: the local user names their own config file; the page field is loopback-only and hidden in shared mode
        config = _config_from_raw(json.loads(config_path.read_text(encoding="utf-8")), config_path)
    else:
        config = PipelineConfig(path=str(config_path))
    if not apply_env:
        return config
    return replace(config, llm=replace(config.llm, **_env_llm_updates()))


def config_to_dict(config: PipelineConfig) -> dict[str, Any]:
    """Return a JSON-serializable config dictionary."""
    data = asdict(config)
    data.pop("path", None)
    return data


def write_pipeline_config(path: Path | str, raw: dict[str, Any]) -> PipelineConfig:
    """Validate and write a pipeline JSON config file."""
    config_path = resolve_under_root(path)
    validated = _config_from_raw(raw, config_path)
    ensure_dir(config_path.parent)
    write_text_file(config_path, json.dumps(config_to_dict(validated), indent=2) + "\n")
    return validated


def with_overrides(
    config: PipelineConfig,
    *,
    use_local_hub: bool | None = None,
    simulate_repair_path: bool | None = None,
    repair_limit: int | None = None,
    output_dir: str | None = None,
    execution_input_dir: str | None = None,
    execution_result_suffix: str | None = None,
    trace_enabled: bool | None = None,
    trace_verbose: bool | None = None,
    trace_capture_llm_payloads: bool | None = None,
    trace_capture_query_results: bool | None = None,
    trace_max_query_rows: int | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    llm_timeout_seconds: float | None = None,
    llm_temperature: float | None = None,
    llm_system_message: str | None = None,
    llm_user_prompt_template: str | None = None,
    llm_extra_parameters: dict[str, Any] | None = None,
) -> PipelineConfig:
    """Return a copy of ``config`` with one-run overrides applied."""
    run_updates: dict[str, Any] = {}
    if use_local_hub is not None:
        run_updates["use_local_hub"] = use_local_hub
    if simulate_repair_path is not None:
        run_updates["simulate_repair_path"] = simulate_repair_path
    if repair_limit is not None:
        run_updates["repair_limit"] = repair_limit
    if output_dir is not None:
        run_updates["output_dir"] = output_dir

    execution_updates: dict[str, Any] = {}
    if execution_input_dir is not None:
        execution_updates["default_input_dir"] = execution_input_dir
    if execution_result_suffix is not None:
        execution_updates["result_suffix"] = execution_result_suffix

    trace_updates: dict[str, Any] = {}
    if trace_enabled is not None:
        trace_updates["enabled"] = trace_enabled
    if trace_verbose is not None:
        trace_updates["verbose"] = trace_verbose
    if trace_capture_llm_payloads is not None:
        trace_updates["capture_llm_payloads"] = trace_capture_llm_payloads
    if trace_capture_query_results is not None:
        trace_updates["capture_query_results"] = trace_capture_query_results
    if trace_max_query_rows is not None:
        trace_updates["max_query_rows"] = trace_max_query_rows

    llm_updates: dict[str, Any] = {}
    if llm_base_url is not None:
        llm_updates["base_url"] = llm_base_url
    if llm_model is not None:
        llm_updates["model"] = llm_model
    if llm_timeout_seconds is not None:
        llm_updates["timeout_seconds"] = llm_timeout_seconds
    if llm_temperature is not None:
        llm_updates["temperature"] = llm_temperature
    if llm_system_message is not None:
        llm_updates["system_message"] = llm_system_message
    if llm_user_prompt_template is not None:
        llm_updates["user_prompt_template"] = llm_user_prompt_template
    if llm_extra_parameters is not None:
        llm_updates["extra_parameters"] = llm_extra_parameters

    return replace(
        config,
        run=replace(config.run, **run_updates),
        execution=replace(config.execution, **execution_updates),
        trace=replace(config.trace, **trace_updates),
        llm=replace(config.llm, **llm_updates),
    )
