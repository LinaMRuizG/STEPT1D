"""
quality.py
Generates structured data-quality reports and global completeness metrics
(equivalent to Paso 2, Paso 4, and Paso 6 of STEP-T1D_Prepacion de datos.qmd).

Outputs:
  1. quality_report  (per-variable DataFrame, preserving exact column order):
       - variable
       - dtype_schema
       - regla_captura          ("Obligatoria" | "Condicionada a ..." | "Opcional / Texto libre")
       - total_registros
       - validos
       - missing_real
       - not_applicable
       - opcional_vacio
       - pct_missing_real       (% missing_real over total_registros)
       - pct_missing_aplicables (% missing_real over applicable rows: validos + missing_real)
       - audit_events           (count of audit_log events for this variable)

  2. quality_summary (global structural & completeness metrics DataFrame):
       - total_rows, total_columns
       - discrete_columns, continuous_columns, date_columns
       - all_missing_columns
       - complete_rows_applicable (rows with 0 missing_real across all columns)
       - valid_cells, missing_real_cells, not_applicable_cells, optional_empty_cells
       - total_audit_events
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from .audit import AuditLog, Reason
from .imputation import _resolve_targets
from .rules import ConditionalImputationConfig, ValidationSchema


# Audit reasons excluded from row-level inconsistency review (normal cleaning events)
_INFO_REASONS = {
    Reason.SENTINEL_TO_NULL,
    Reason.NEGATIVE_TO_NULL,
    Reason.FUZZY_CORRECTED,
    Reason.COLUMN_MISSING,
}

# Audit reasons classified as hard Errors (structural/clinical impossibilities)
_ERROR_REASONS = {
    Reason.UNEXPECTED_NULL,
    Reason.BELOW_MIN,
    Reason.ABOVE_MAX,
    Reason.VALUE_NOT_IN_ALLOWED,
    Reason.ENCODE_NO_MATCH,
    Reason.MAP_VALUES_NO_MATCH,
    Reason.SKIP_LOGIC_VIOLATION,
}

# Audit reasons classified as Warnings (soft clinical or formatting alerts)
_WARNING_REASONS = {
    Reason.PATTERN_MISMATCH,
    Reason.EXCEEDS_MAX_LENGTH,
    Reason.NAME_SURNAME_OVERLAP,
    Reason.FUZZY_NO_MATCH,
}


def _classify_audit_event(reason: str, raw_value) -> Optional[str]:
    """
    Classify an audit event into 'Error', 'Warning', or None (informational).
    For `chronology_inconsistency`, reads the `[error]` / `[warning]` tag in raw_value.
    """
    if reason in _INFO_REASONS:
        return None
    if reason == Reason.CHRONOLOGY_INCONSISTENCY:
        text = str(raw_value or "")
        return "Warning" if "[warning]" in text.lower() else "Error"
    if reason in _ERROR_REASONS:
        return "Error"
    if reason in _WARNING_REASONS:
        return "Warning"
    return "Warning"


def _diagnose_event(col: str, reason: str, raw_value) -> str:
    """Produce a plain-English, human-readable diagnosis for a single audit event."""
    val_str = str(raw_value) if pd.notna(raw_value) else "empty"

    if reason == Reason.CHRONOLOGY_INCONSISTENCY:
        clean_expr = val_str.replace(" [error]", "").replace(" [warning]", "")
        if "[warning]" in val_str.lower():
            return f"Clinical timeline alert: {clean_expr}"
        return f"Impossible chronology (event before birth year): {clean_expr}"
    if reason == Reason.ABOVE_MAX:
        return f"Value above allowed maximum in {col} ({val_str})"
    if reason == Reason.BELOW_MIN:
        return f"Value below allowed minimum in {col} ({val_str})"
    if reason == Reason.UNEXPECTED_NULL:
        return f"Missing required value in mandatory field {col}"
    if reason == Reason.VALUE_NOT_IN_ALLOWED:
        return f"Unrecognized category in {col} ('{val_str}')"
    if reason == Reason.SKIP_LOGIC_VIOLATION:
        return f"Value entered in {col} even though parent condition excludes it ({val_str})"
    if reason == Reason.PATTERN_MISMATCH:
        preview = val_str if len(val_str) <= 60 else val_str[:57] + "..."
        return f"Format/pattern mismatch in {col} ('{preview}')"
    if reason == Reason.EXCEEDS_MAX_LENGTH:
        return f"Text exceeds max length in {col}"
    if reason == Reason.NAME_SURNAME_OVERLAP:
        return f"Second name repeated at start of last_name ({val_str})"
    if reason in (Reason.ENCODE_NO_MATCH, Reason.MAP_VALUES_NO_MATCH):
        return f"Unmapped raw response in {col} ('{val_str}')"
    return f"{reason} in {col} ('{val_str}')"


def build_flagged_rows_review(
    df: pd.DataFrame,
    audit: Optional[AuditLog],
) -> pd.DataFrame:
    """
    Build a per-row review table (`flagged_rows_review.csv`) summarizing every row
    that has at least one Error or Warning in `audit`, together with a plain-English
    diagnosis and key patient/context identifiers for clinical review.
    """
    context_candidates = [
        "institution",
        "id_number",
        "first_name",
        "last_name",
        "birthdate_year",
        "age",
        "year_diagnosis",
    ]
    context_cols = [c for c in context_candidates if c in df.columns]
    base_cols = [
        "row_index",
        "qc_severity",
        "n_errors",
        "n_warnings",
        "affected_columns",
        "error_categories",
        "diagnosis",
    ] + context_cols

    if audit is None or len(audit) == 0 or df.empty:
        return pd.DataFrame(columns=base_cols)

    audit_df = audit.to_dataframe()
    valid_index_set = set(df.index.tolist())

    per_row: dict[int, dict] = {}
    for _, rec in audit_df.iterrows():
        idx = rec["row_index"]
        if pd.isna(idx):
            continue
        try:
            idx_int = int(idx)
        except (TypeError, ValueError):
            continue
        if idx_int not in valid_index_set:
            continue

        sev = _classify_audit_event(rec["reason"], rec["raw_value"])
        if sev is None:
            continue

        entry = per_row.setdefault(
            idx_int,
            {
                "n_errors": 0,
                "n_warnings": 0,
                "cols": [],
                "reasons": [],
                "diagnoses": [],
            },
        )
        if sev == "Error":
            entry["n_errors"] += 1
        else:
            entry["n_warnings"] += 1

        col_name = str(rec["column"])
        reason_str = str(rec["reason"])
        diag_str = _diagnose_event(col_name, reason_str, rec["raw_value"])

        if col_name not in entry["cols"]:
            entry["cols"].append(col_name)
        if reason_str not in entry["reasons"]:
            entry["reasons"].append(reason_str)
        if diag_str not in entry["diagnoses"]:
            entry["diagnoses"].append(diag_str)

    if not per_row:
        return pd.DataFrame(columns=base_cols)

    rows = []
    for idx_int, info in per_row.items():
        qc_sev = "Error" if info["n_errors"] > 0 else "Warning"
        row_dict = {
            "row_index": idx_int,
            "qc_severity": qc_sev,
            "n_errors": info["n_errors"],
            "n_warnings": info["n_warnings"],
            "affected_columns": "; ".join(info["cols"]),
            "error_categories": "; ".join(info["reasons"]),
            "diagnosis": " | ".join(info["diagnoses"]),
        }
        for c in context_cols:
            row_dict[c] = df.at[idx_int, c]
        rows.append(row_dict)

    out = pd.DataFrame(rows, columns=base_cols)
    sev_order = {"Error": 0, "Warning": 1}
    out["_sev_rank"] = out["qc_severity"].map(sev_order)
    out = out.sort_values(["_sev_rank", "row_index"]).drop(columns=["_sev_rank"]).reset_index(drop=True)
    return out


def _format_rule_description(rule) -> str:
    """Render a ConditionalRule's `when` clauses into a readable capture-rule string."""
    parts: list[str] = []
    for clause in rule.when:
        if clause.equals is not None:
            parts.append(f"{clause.column} == '{clause.equals}'")
        elif isinstance(clause.in_values, str):
            parts.append(f"{clause.column} %in% {clause.in_values}")
        else:
            vals = ", ".join(f"'{v}'" for v in (clause.in_values or []))
            parts.append(f"{clause.column} %in% ({vals})")
    return "Condicionada a " + " & ".join(parts)


def build_capture_rules_map(
    df: pd.DataFrame,
    columns: list[str],
    conditional_config: Optional[ConditionalImputationConfig],
) -> dict[str, str]:
    """
    Auto-generate the capture rule label for each column from the YAML schema's
    `conditional_imputation` section (eliminating manual rule-dictionary drift).
    """
    rules_map: dict[str, str] = {col: "Obligatoria" for col in columns}
    if not conditional_config:
        return rules_map

    for rule in conditional_config.rules:
        desc = _format_rule_description(rule)
        for target_col in _resolve_targets(df, rule):
            if target_col in rules_map:
                rules_map[target_col] = desc

    for opt_col in conditional_config.restore_empty_columns:
        if opt_col in rules_map:
            rules_map[opt_col] = "Opcional / Texto libre"

    return rules_map


def build_quality_report(
    df: pd.DataFrame,
    columns: list[str],
    schema: ValidationSchema,
    audit: Optional[AuditLog] = None,
) -> pd.DataFrame:
    """
    Build the per-variable quality audit table (Paso 4) preserving the exact
    column order in `columns`.
    """
    ordered_cols = [c for c in columns if c in df.columns]
    cond_cfg = schema.conditional_imputation
    missing_label = cond_cfg.missing_label if cond_cfg else None
    na_label = cond_cfg.not_applicable_label if cond_cfg else "Not Applicable"
    optional_cols = set(cond_cfg.restore_empty_columns) if cond_cfg else set()

    capture_map = build_capture_rules_map(df, ordered_cols, cond_cfg)

    # label -> declared schema dtype
    dtype_map: dict[str, str] = {}
    for raw_key, vrule in schema.variables.items():
        dtype_map[vrule.label or raw_key] = vrule.dtype

    # label -> audit event count
    audit_counts: dict[str, int] = {}
    if audit is not None and len(audit) > 0:
        audit_df = audit.to_dataframe()
        audit_counts = audit_df.groupby("column").size().to_dict()

    total_rows = len(df)
    rows = []

    for col in ordered_cols:
        s = df[col]
        is_str_like = s.dtype == object or pd.api.types.is_string_dtype(s.dtype)
        is_null = s.isna()
        is_na_label = (
            (s == na_label).fillna(False)
            if is_str_like
            else pd.Series(False, index=df.index, dtype=bool)
        )
        is_empty_str = (
            (s == "").fillna(False)
            if is_str_like
            else pd.Series(False, index=df.index, dtype=bool)
        )

        if col in optional_cols:
            is_opt_empty = is_empty_str | is_null
            is_missing_real = pd.Series(False, index=df.index, dtype=bool)
        else:
            is_opt_empty = pd.Series(False, index=df.index, dtype=bool)
            if missing_label is None:
                is_missing_real = is_null | is_empty_str
            else:
                is_missing_real = (
                    is_null
                    | is_empty_str
                    | ((s == missing_label).fillna(False) if is_str_like else False)
                )

        n_missing = int(is_missing_real.sum())
        n_not_app = int(is_na_label.sum())
        n_opt_empty = int(is_opt_empty.sum())
        n_valid = int((~(is_missing_real | is_na_label | is_opt_empty)).sum())

        pct_missing_real = round((n_missing / total_rows) * 100, 2) if total_rows > 0 else 0.0
        applicable_denom = n_valid + n_missing
        pct_missing_app = (
            round((n_missing / applicable_denom) * 100, 2) if applicable_denom > 0 else 0.0
        )

        rows.append(
            {
                "variable": col,
                "dtype_schema": dtype_map.get(col, "unknown"),
                "regla_captura": capture_map.get(col, "Obligatoria"),
                "total_registros": total_rows,
                "validos": n_valid,
                "missing_real": n_missing,
                "not_applicable": n_not_app,
                "opcional_vacio": n_opt_empty,
                "pct_missing_real": pct_missing_real,
                "pct_missing_aplicables": pct_missing_app,
                "audit_events": int(audit_counts.get(col, 0)),
            }
        )

    return pd.DataFrame(rows)


def build_quality_summary(
    df: pd.DataFrame,
    columns: list[str],
    schema: ValidationSchema,
    quality_report: pd.DataFrame,
    audit: Optional[AuditLog] = None,
) -> pd.DataFrame:
    """
    Build global structural & completeness metrics (equivalent to Paso 2 & Paso 6
    `DataExplorer::plot_intro()` metrics, accurately separating true missing from
    Not Applicable).
    """
    ordered_cols = [c for c in columns if c in df.columns]
    n_rows = len(df)
    n_cols = len(ordered_cols)
    total_cells = n_rows * n_cols

    cond_cfg = schema.conditional_imputation
    missing_label = cond_cfg.missing_label if cond_cfg else None
    optional_cols = set(cond_cfg.restore_empty_columns) if cond_cfg else set()

    # Column-type counts from declared schema dtypes
    dtype_counts = quality_report["dtype_schema"].value_counts().to_dict() if not quality_report.empty else {}
    n_continuous = int(dtype_counts.get("int", 0) + dtype_counts.get("float", 0))
    n_date = int(dtype_counts.get("date", 0))
    n_discrete = int(n_cols - n_continuous - n_date)

    # All-missing columns (0 valid values)
    n_all_missing_cols = int((quality_report["validos"] == 0).sum()) if not quality_report.empty else 0

    # Cell-level aggregates
    valid_cells = int(quality_report["validos"].sum()) if not quality_report.empty else 0
    missing_cells = int(quality_report["missing_real"].sum()) if not quality_report.empty else 0
    not_app_cells = int(quality_report["not_applicable"].sum()) if not quality_report.empty else 0
    opt_empty_cells = int(quality_report["opcional_vacio"].sum()) if not quality_report.empty else 0

    # Row-level completeness: rows with ZERO missing_real across all non-optional columns
    row_has_missing = pd.Series(False, index=df.index, dtype=bool)
    for col in ordered_cols:
        if col in optional_cols:
            continue
        s = df[col]
        is_str_like = s.dtype == object or pd.api.types.is_string_dtype(s.dtype)
        is_null = s.isna()
        is_empty = (s == "").fillna(False) if is_str_like else pd.Series(False, index=df.index, dtype=bool)
        if missing_label is None:
            row_has_missing |= is_null | is_empty
        else:
            is_lbl = (s == missing_label).fillna(False) if is_str_like else pd.Series(False, index=df.index, dtype=bool)
            row_has_missing |= is_null | is_empty | is_lbl

    complete_rows = int((~row_has_missing).sum())

    def _pct(num: int, den: int) -> float:
        return round((num / den) * 100, 2) if den > 0 else 0.0

    metrics = [
        ("total_rows", n_rows, "count", "Total de registros (filas)"),
        ("total_columns", n_cols, "count", "Total de variables validadas (columnas)"),
        ("discrete_columns", n_discrete, "count", "Variables discretas / categóricas / texto"),
        ("pct_discrete_columns", _pct(n_discrete, n_cols), "%", "Porcentaje de variables discretas"),
        ("continuous_columns", n_continuous, "count", "Variables continuas / numéricas (int, float)"),
        ("pct_continuous_columns", _pct(n_continuous, n_cols), "%", "Porcentaje de variables continuas"),
        ("date_columns", n_date, "count", "Variables de fecha (date)"),
        ("all_missing_columns", n_all_missing_cols, "count", "Columnas completamente vacías (0 valores válidos)"),
        ("pct_all_missing_columns", _pct(n_all_missing_cols, n_cols), "%", "Porcentaje de columnas 100% vacías"),
        ("complete_rows_applicable", complete_rows, "count", "Filas sin ningún faltante real (respetando Not Applicable y opcionales)"),
        ("pct_complete_rows_applicable", _pct(complete_rows, n_rows), "%", "Porcentaje de filas 100% completas en campos aplicables"),
        ("total_cells", total_cells, "count", "Total de celdas en la matriz (filas x columnas)"),
        ("valid_cells", valid_cells, "count", "Celdas con dato válido registrado"),
        ("pct_valid_cells", _pct(valid_cells, total_cells), "%", "Porcentaje de celdas con dato válido"),
        ("missing_real_cells", missing_cells, "count", "Celdas con dato faltante real (Missing / pd.NA)"),
        ("pct_missing_real_cells", _pct(missing_cells, total_cells), "%", "Porcentaje de celdas con faltante real"),
        ("not_applicable_cells", not_app_cells, "count", "Celdas inaplicables por salto lógico (Not Applicable)"),
        ("pct_not_applicable_cells", _pct(not_app_cells, total_cells), "%", "Porcentaje de celdas Not Applicable"),
        ("optional_empty_cells", opt_empty_cells, "count", "Celdas vacías en campos de texto libre opcional (observations)"),
        ("total_audit_events", len(audit) if audit is not None else 0, "count", "Total de eventos registrados en audit_log.csv"),
    ]

    return pd.DataFrame(metrics, columns=["metric", "value", "unit", "description"])
