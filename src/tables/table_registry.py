"""Durable Oracle-to-BigQuery table correspondence registry."""

from __future__ import annotations

import csv
import io
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from src.config import ROOT_DIR, resolve_under_root
from src.storage.fs_write import ensure_dir
from src.storage.sqlite_db import transaction

DEFAULT_REGISTRY_PATH = ROOT_DIR / "data" / "table_registry.db"
CSV_COLUMNS = [
    "oracle_schema",
    "oracle_table",
    "bigquery_project",
    "bigquery_dataset",
    "bigquery_table",
    "status",
    "oracle_reachable",
    "oracle_checked_at",
    "bigquery_reachable",
    "bigquery_checked_at",
    "notes",
]


# Stored operator intent (the `status` column and CSV field). Only HOLD_STATUS changes behaviour:
# it keeps a mapping blocked until the operator clears it. The other two spellings both mean "no
# hold"; readiness is always derived by `derive_mapping_state`, never read from this column.
PENDING_STATUS = "pending"
READY_STATUS = "ready"
HOLD_STATUS = "blocked"
STORED_STATUSES = (PENDING_STATUS, READY_STATUS, HOLD_STATUS)


class MappingState(StrEnum):
    """Where a table mapping stands, derived from stored intent plus probe facts."""

    UNMAPPED = "unmapped"  # no BigQuery table is named yet
    UNCHECKED = "unchecked"  # mapped, but a side has never been probed
    READY = "ready"  # mapped, not held, both sides probed reachable
    BLOCKED = "blocked"  # cannot run; `reasons` says why
    UNKNOWN = "unknown"  # a probe could not be run, so reachability is not established


class MappingReason(StrEnum):
    """Why a mapping is blocked or unknown."""

    HELD = "held"  # the operator set status to blocked; only the operator clears it
    ORACLE_UNREACHABLE = "oracle_unreachable"  # the last Oracle probe answered no
    BIGQUERY_UNREACHABLE = "bigquery_unreachable"  # the last BigQuery probe answered no
    ORACLE_PROBE_FAILED = "oracle_probe_failed"  # the Oracle probe could not be run
    BIGQUERY_PROBE_FAILED = "bigquery_probe_failed"  # the BigQuery probe could not be run


@dataclass(frozen=True, slots=True)
class DerivedMappingState:
    """A mapping state with the reasons behind it."""

    state: MappingState
    reasons: tuple[MappingReason, ...] = ()

    @property
    def is_ready(self) -> bool:
        """Whether the mapping may run."""
        return self.state is MappingState.READY

    def describe(self) -> str:
        """Return the state and its reasons as one readable string."""
        if not self.reasons:
            return self.state.value
        return f"{self.state.value} ({', '.join(reason.value for reason in self.reasons)})"


@dataclass(slots=True)
class ColumnMapping:
    """One source-target column compatibility row."""

    oracle_schema: str
    oracle_table: str
    oracle_column: str
    oracle_type: str = ""
    bigquery_project: str = ""
    bigquery_dataset: str = ""
    bigquery_table: str = ""
    bigquery_column: str = ""
    bigquery_type: str = ""
    oracle_present: bool = False
    bigquery_present: bool = False
    compatibility_status: str = "unknown"
    checked_at: str = ""
    notes: str = ""


@dataclass(slots=True)
class TableMapping:
    """One source-target table correspondence row."""

    oracle_schema: str
    oracle_table: str
    bigquery_project: str = ""
    bigquery_dataset: str = ""
    bigquery_table: str = ""
    status: str = PENDING_STATUS
    oracle_reachable: bool = False
    oracle_checked_at: str = ""
    bigquery_reachable: bool = False
    bigquery_checked_at: str = ""
    notes: str = ""

    @property
    def ready(self) -> bool:
        """Return whether this row is complete enough for execution."""
        return derive_mapping_state(self).is_ready


def derive_mapping_state(
    mapping: TableMapping,
    *,
    oracle_probe_failed: bool = False,
    bigquery_probe_failed: bool = False,
) -> DerivedMappingState:
    """Map one mapping's stored facts to its state; the only code that does.

    A probe that could not be run is not a "no": the caller says so with `*_probe_failed`, since
    the registry has no column to store it, and that side's stored flag is not trusted. A known
    block (a hold, or a probe that answered no) outranks `unknown`. A hold on a row with no
    BigQuery table stays unmapped; it applies once the row is mapped.
    """
    if not mapping.bigquery_table:
        return DerivedMappingState(MappingState.UNMAPPED)
    reasons: list[MappingReason] = []
    if mapping.status == HOLD_STATUS:
        reasons.append(MappingReason.HELD)
    oracle_answer = None if oracle_probe_failed else _side_answer(mapping.oracle_reachable, mapping.oracle_checked_at)
    bigquery_answer = (
        None if bigquery_probe_failed else _side_answer(mapping.bigquery_reachable, mapping.bigquery_checked_at)
    )
    if oracle_answer is False:
        reasons.append(MappingReason.ORACLE_UNREACHABLE)
    if bigquery_answer is False:
        reasons.append(MappingReason.BIGQUERY_UNREACHABLE)
    if reasons:
        return DerivedMappingState(MappingState.BLOCKED, tuple(reasons))
    failed = []
    if oracle_probe_failed:
        failed.append(MappingReason.ORACLE_PROBE_FAILED)
    if bigquery_probe_failed:
        failed.append(MappingReason.BIGQUERY_PROBE_FAILED)
    if failed:
        return DerivedMappingState(MappingState.UNKNOWN, tuple(failed))
    if oracle_answer and bigquery_answer:
        return DerivedMappingState(MappingState.READY)
    return DerivedMappingState(MappingState.UNCHECKED)


def _side_answer(reachable: bool, checked_at: str) -> bool | None:
    """Return a side's last probe answer, or None when it was never probed."""
    if reachable:
        return True
    return False if checked_at else None


def registry_path(path: str | Path | None = None) -> Path:
    """Resolve the registry database path."""
    if path is None:
        return DEFAULT_REGISTRY_PATH
    return resolve_under_root(path)


def init_registry(path: str | Path | None = None) -> Path:
    """Create registry tables if missing."""
    db_path = registry_path(path)
    ensure_dir(db_path.parent)
    with transaction(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS table_mappings (
                oracle_schema TEXT NOT NULL,
                oracle_table TEXT NOT NULL,
                bigquery_project TEXT NOT NULL DEFAULT '',
                bigquery_dataset TEXT NOT NULL DEFAULT '',
                bigquery_table TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                oracle_reachable INTEGER NOT NULL DEFAULT 0,
                oracle_checked_at TEXT NOT NULL DEFAULT '',
                bigquery_reachable INTEGER NOT NULL DEFAULT 0,
                bigquery_checked_at TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (oracle_schema, oracle_table)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS column_mappings (
                oracle_schema TEXT NOT NULL,
                oracle_table TEXT NOT NULL,
                oracle_column TEXT NOT NULL,
                oracle_type TEXT NOT NULL DEFAULT '',
                bigquery_project TEXT NOT NULL DEFAULT '',
                bigquery_dataset TEXT NOT NULL DEFAULT '',
                bigquery_table TEXT NOT NULL DEFAULT '',
                bigquery_column TEXT NOT NULL DEFAULT '',
                bigquery_type TEXT NOT NULL DEFAULT '',
                oracle_present INTEGER NOT NULL DEFAULT 0,
                bigquery_present INTEGER NOT NULL DEFAULT 0,
                compatibility_status TEXT NOT NULL DEFAULT 'unknown',
                checked_at TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (oracle_schema, oracle_table, oracle_column)
            )
            """
        )
    return db_path


def list_mappings(path: str | Path | None = None) -> list[TableMapping]:
    """Return all mappings sorted by source."""
    db_path = init_registry(path)
    with transaction(db_path) as conn:
        rows = conn.execute(
            """
            SELECT oracle_schema, oracle_table, bigquery_project, bigquery_dataset, bigquery_table,
                   status, oracle_reachable, oracle_checked_at, bigquery_reachable,
                   bigquery_checked_at, notes
            FROM table_mappings
            ORDER BY oracle_schema, oracle_table
            """
        ).fetchall()
    return [_from_row(row) for row in rows]


def upsert_mapping(mapping: TableMapping, path: str | Path | None = None) -> None:
    """Insert or update one mapping."""
    db_path = init_registry(path)
    now = _now()
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO table_mappings (
                oracle_schema, oracle_table, bigquery_project, bigquery_dataset, bigquery_table,
                status, oracle_reachable, oracle_checked_at, bigquery_reachable,
                bigquery_checked_at, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(oracle_schema, oracle_table) DO UPDATE SET
                bigquery_project=excluded.bigquery_project,
                bigquery_dataset=excluded.bigquery_dataset,
                bigquery_table=excluded.bigquery_table,
                status=excluded.status,
                oracle_reachable=excluded.oracle_reachable,
                oracle_checked_at=excluded.oracle_checked_at,
                bigquery_reachable=excluded.bigquery_reachable,
                bigquery_checked_at=excluded.bigquery_checked_at,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            _to_params(mapping, now),
        )


def ensure_pending(oracle_schema: str, oracle_table: str, path: str | Path | None = None) -> TableMapping:
    """Ensure an unmapped source exists as pending and return its row."""
    existing = get_mapping(oracle_schema, oracle_table, path)
    if existing is not None:
        return existing
    mapping = TableMapping(oracle_schema=oracle_schema.lower(), oracle_table=oracle_table.lower())
    upsert_mapping(mapping, path)
    return mapping


def get_mapping(oracle_schema: str, oracle_table: str, path: str | Path | None = None) -> TableMapping | None:
    """Return one mapping by source table."""
    db_path = init_registry(path)
    with transaction(db_path) as conn:
        row = conn.execute(
            """
            SELECT oracle_schema, oracle_table, bigquery_project, bigquery_dataset, bigquery_table,
                   status, oracle_reachable, oracle_checked_at, bigquery_reachable,
                   bigquery_checked_at, notes
            FROM table_mappings
            WHERE oracle_schema = ? AND oracle_table = ?
            """,
            (oracle_schema.lower(), oracle_table.lower()),
        ).fetchone()
    return _from_row(row) if row else None


def seed_from_mapping_dict(
    mapping: dict[str, str],
    *,
    oracle_schema: str,
    bigquery_project: str,
    bigquery_dataset: str,
    path: str | Path | None = None,
) -> None:
    """Seed registry rows from the legacy simple source-to-target mapping."""
    for source, target in mapping.items():
        existing = get_mapping(oracle_schema, source, path)
        if existing is not None:
            continue
        upsert_mapping(
            TableMapping(
                oracle_schema=oracle_schema.lower(),
                oracle_table=source.lower(),
                bigquery_project=bigquery_project,
                bigquery_dataset=bigquery_dataset,
                bigquery_table=target.lower(),
                status=READY_STATUS,
            ),
            path,
        )


def update_reachability(
    oracle_schema: str,
    oracle_table: str,
    *,
    oracle_reachable: bool | None = None,
    bigquery_reachable: bool | None = None,
    path: str | Path | None = None,
) -> TableMapping:
    """Update reachability flags and timestamps; the stored status is the operator's and is left alone."""
    mapping = ensure_pending(oracle_schema, oracle_table, path)
    now = _now()
    if oracle_reachable is not None:
        mapping.oracle_reachable = oracle_reachable
        mapping.oracle_checked_at = now
    if bigquery_reachable is not None:
        mapping.bigquery_reachable = bigquery_reachable
        mapping.bigquery_checked_at = now
    upsert_mapping(mapping, path)
    return mapping


def replace_column_mappings(
    table_mapping: TableMapping,
    columns: list[ColumnMapping],
    path: str | Path | None = None,
) -> None:
    """Replace stored column compatibility rows for one table pair."""
    db_path = init_registry(path)
    with transaction(db_path) as conn:
        conn.execute(
            "DELETE FROM column_mappings WHERE oracle_schema = ? AND oracle_table = ?",
            (table_mapping.oracle_schema.lower(), table_mapping.oracle_table.lower()),
        )
        conn.executemany(
            """
            INSERT INTO column_mappings (
                oracle_schema, oracle_table, oracle_column, oracle_type,
                bigquery_project, bigquery_dataset, bigquery_table, bigquery_column,
                bigquery_type, oracle_present, bigquery_present, compatibility_status,
                checked_at, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [_column_to_params(column) for column in columns],
        )


def list_column_mappings(
    path: str | Path | None = None,
    *,
    oracle_schema: str | None = None,
    oracle_table: str | None = None,
) -> list[ColumnMapping]:
    """Return stored column compatibility rows."""
    db_path = init_registry(path)
    clauses: list[str] = []
    params: list[str] = []
    if oracle_schema:
        clauses.append("oracle_schema = ?")
        params.append(oracle_schema.lower())
    if oracle_table:
        clauses.append("oracle_table = ?")
        params.append(oracle_table.lower())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with transaction(db_path) as conn:
        # security-exempt: {where} joins only the fixed clauses above; every value is a bound parameter
        rows = conn.execute(
            f"""
            SELECT oracle_schema, oracle_table, oracle_column, oracle_type,
                   bigquery_project, bigquery_dataset, bigquery_table, bigquery_column,
                   bigquery_type, oracle_present, bigquery_present, compatibility_status,
                   checked_at, notes
            FROM column_mappings
            {where}
            ORDER BY oracle_schema, oracle_table, oracle_column
            """,
            params,
        ).fetchall()
    return [_column_from_row(row) for row in rows]


def export_csv(path: str | Path | None = None) -> str:
    """Export registry rows as CSV text."""
    output = io.StringIO()
    # security-exempt: import_csv reads this file back, so a name keeps its exact text
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for row in list_mappings(path):
        data = asdict(row)
        data["oracle_reachable"] = str(row.oracle_reachable).lower()
        data["bigquery_reachable"] = str(row.bigquery_reachable).lower()
        writer.writerow({key: data.get(key, "") for key in CSV_COLUMNS})
    return output.getvalue()


def template_csv() -> str:
    """Return a user-fillable CSV template."""
    output = io.StringIO()
    # security-exempt: import_csv reads this file back, so a name keeps its exact text
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerow(
        {
            "oracle_schema": "DEMO",
            "oracle_table": "sales_orders",
            "bigquery_project": "mock-gcp-project",
            "bigquery_dataset": "mock_dataset",
            "bigquery_table": "raw_sales_orders",
            "status": READY_STATUS,
            "oracle_reachable": "false",
            "bigquery_reachable": "false",
            "notes": "example row; replace or delete",
        }
    )
    return output.getvalue()


def import_csv(csv_text: str, path: str | Path | None = None) -> int:
    """Import mappings from CSV text and return row count."""
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header")
    missing = [column for column in ("oracle_schema", "oracle_table") if column not in reader.fieldnames]
    if missing:
        raise ValueError(f"CSV missing required column(s): {', '.join(missing)}")
    count = 0
    for raw in reader:
        if not raw.get("oracle_schema") or not raw.get("oracle_table"):
            continue
        upsert_mapping(
            TableMapping(
                oracle_schema=str(raw.get("oracle_schema", "")).strip().lower(),
                oracle_table=str(raw.get("oracle_table", "")).strip().lower(),
                bigquery_project=str(raw.get("bigquery_project", "")).strip(),
                bigquery_dataset=str(raw.get("bigquery_dataset", "")).strip(),
                bigquery_table=str(raw.get("bigquery_table", "")).strip().lower(),
                status=str(raw.get("status", PENDING_STATUS) or PENDING_STATUS).strip().lower(),
                oracle_reachable=_to_bool(raw.get("oracle_reachable")),
                oracle_checked_at=str(raw.get("oracle_checked_at", "") or "").strip(),
                bigquery_reachable=_to_bool(raw.get("bigquery_reachable")),
                bigquery_checked_at=str(raw.get("bigquery_checked_at", "") or "").strip(),
                notes=str(raw.get("notes", "") or "").strip(),
            ),
            path,
        )
        count += 1
    return count


def _from_row(row: sqlite3.Row) -> TableMapping:
    return TableMapping(
        oracle_schema=str(row["oracle_schema"]),
        oracle_table=str(row["oracle_table"]),
        bigquery_project=str(row["bigquery_project"]),
        bigquery_dataset=str(row["bigquery_dataset"]),
        bigquery_table=str(row["bigquery_table"]),
        status=str(row["status"]),
        oracle_reachable=bool(row["oracle_reachable"]),
        oracle_checked_at=str(row["oracle_checked_at"]),
        bigquery_reachable=bool(row["bigquery_reachable"]),
        bigquery_checked_at=str(row["bigquery_checked_at"]),
        notes=str(row["notes"]),
    )


def _column_from_row(row: sqlite3.Row) -> ColumnMapping:
    return ColumnMapping(
        oracle_schema=str(row["oracle_schema"]),
        oracle_table=str(row["oracle_table"]),
        oracle_column=str(row["oracle_column"]),
        oracle_type=str(row["oracle_type"]),
        bigquery_project=str(row["bigquery_project"]),
        bigquery_dataset=str(row["bigquery_dataset"]),
        bigquery_table=str(row["bigquery_table"]),
        bigquery_column=str(row["bigquery_column"]),
        bigquery_type=str(row["bigquery_type"]),
        oracle_present=bool(row["oracle_present"]),
        bigquery_present=bool(row["bigquery_present"]),
        compatibility_status=str(row["compatibility_status"]),
        checked_at=str(row["checked_at"]),
        notes=str(row["notes"]),
    )


def _column_to_params(column: ColumnMapping) -> tuple[Any, ...]:
    return (
        column.oracle_schema.lower(),
        column.oracle_table.lower(),
        column.oracle_column.lower(),
        column.oracle_type,
        column.bigquery_project,
        column.bigquery_dataset,
        column.bigquery_table.lower(),
        column.bigquery_column.lower(),
        column.bigquery_type,
        int(column.oracle_present),
        int(column.bigquery_present),
        column.compatibility_status,
        column.checked_at,
        column.notes,
    )


def _to_params(mapping: TableMapping, now: str) -> tuple[Any, ...]:
    return (
        mapping.oracle_schema.lower(),
        mapping.oracle_table.lower(),
        mapping.bigquery_project,
        mapping.bigquery_dataset,
        mapping.bigquery_table.lower(),
        mapping.status,
        int(mapping.oracle_reachable),
        mapping.oracle_checked_at,
        int(mapping.bigquery_reachable),
        mapping.bigquery_checked_at,
        mapping.notes,
        now,
        now,
    )


def _to_bool(value: object) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
