"""
cross_checks.py
Read-only cross-column coherence checks executed after per-column validation
and cascading conditional imputation. All findings are logged to AuditLog;
cleaned data is never modified.

Checks supported:
  1. Chronological ordering (`chronology_gte`): flags rows where `col < gte`
     (supports 4-digit year columns as well as YYYY-MM-DD date columns).
  2. Skip-logic violations (`check_skip_logic_violations`): flags rows where a
     conditional child column has a recorded value even though its parent(s)
     are known and definitively exclude it ("Not Applicable" expected).
  3. Name / surname overlap (`check_name_surname_overlap`): flags rows where
     the last token of `first_name` repeats as the first token of `last_name`
     (read-only alert to avoid corrupting legitimate surnames like "Angel").
"""

from __future__ import annotations

import unicodedata
from typing import Optional

import pandas as pd

from .audit import AuditLog, Reason
from .imputation import (
    _evaluate_condition_mask,
    _is_missing_mask,
    _resolve_parents,
    _resolve_targets,
)
from .rules import ConditionalImputationConfig, CrossColumnChecksConfig


def _strip_accents_lower(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _extract_numeric_year(series: pd.Series) -> pd.Series:
    """
    Extract a numeric year Series from either:
      - datetime64 Series
      - 4-digit year strings / integers
      - ISO date strings ("YYYY-MM-DD")
    Non-numeric tags ("Not Applicable", "Missing", pd.NA) coerce safely to NaN.
    """
    if pd.api.types.is_datetime64_any_dtype(series):
        return series.dt.year.astype("Float64")

    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.notna().any():
        return numeric.astype("Float64")

    # Fallback: ISO date string ("YYYY-MM-DD")
    parsed = pd.to_datetime(series, format="%Y-%m-%d", errors="coerce")
    return parsed.dt.year.astype("Float64")


def run_cross_column_checks(
    df: pd.DataFrame,
    config: CrossColumnChecksConfig,
    audit: AuditLog,
    conditional_config: Optional[ConditionalImputationConfig] = None,
) -> int:
    """
    Execute all enabled cross-column checks on `df`, logging every violation
    to `audit`. Returns the total number of new audit events logged.
    """
    if not config.enabled:
        return 0

    before = len(audit)

    # -------------------------------------------------------------------------
    # 1. Chronological consistency checks (col >= gte)
    # -------------------------------------------------------------------------
    for rule in config.chronology_gte:
        if rule.col not in df.columns or rule.gte not in df.columns:
            continue

        yr_a = _extract_numeric_year(df[rule.col])
        yr_b = _extract_numeric_year(df[rule.gte])

        bad_mask = (yr_a.notna() & yr_b.notna() & (yr_a < yr_b)).fillna(False)
        for idx in df.index[bad_mask]:
            val_a = df.at[idx, rule.col]
            val_b = df.at[idx, rule.gte]
            audit.log(
                col=rule.col,
                index=idx,
                raw_value=f"{rule.col}={val_a} < {rule.gte}={val_b} [{rule.severity}]",
                reason=Reason.CHRONOLOGY_INCONSISTENCY,
            )

    # -------------------------------------------------------------------------
    # 2. Skip-logic violations (child populated when parent excludes it)
    # -------------------------------------------------------------------------
    if config.check_skip_logic_violations and conditional_config and conditional_config.enabled:
        missing_label = conditional_config.missing_label
        na_label = conditional_config.not_applicable_label
        excluded_sentinels = (
            [na_label, ""]
            if missing_label is None
            else [missing_label, na_label, ""]
        )

        for crule in conditional_config.rules:
            targets = _resolve_targets(df, crule)
            if not targets:
                continue

            parents = _resolve_parents(crule)
            if any(p not in df.columns for p in parents):
                continue

            any_parent_missing = pd.Series(False, index=df.index, dtype=bool)
            for p in parents:
                any_parent_missing |= _is_missing_mask(df[p], missing_label)

            required_mask = _evaluate_condition_mask(df, crule, conditional_config.sets)
            # Parent is definitively known AND excludes this child
            excluded_by_parent = (~any_parent_missing) & (~required_mask)

            for target_col in targets:
                s = df[target_col]
                has_valid = (
                    s.notna() & (~s.isin(excluded_sentinels)).fillna(False)
                ).astype(bool)
                violation_mask = excluded_by_parent & has_valid
                for idx in df.index[violation_mask]:
                    parent_ctx = ", ".join(f"{p}={df.at[idx, p]}" for p in parents)
                    audit.log(
                        col=target_col,
                        index=idx,
                        raw_value=f"{df.at[idx, target_col]} ({parent_ctx})",
                        reason=Reason.SKIP_LOGIC_VIOLATION,
                    )

    # -------------------------------------------------------------------------
    # 3. Name / surname overlap (read-only alert)
    # -------------------------------------------------------------------------
    if config.check_name_surname_overlap:
        fn_col = config.first_name_col
        ln_col = config.last_name_col
        if fn_col in df.columns and ln_col in df.columns:
            sentinels = {"", "Missing", "Not Applicable"}
            for idx in df.index:
                fn_val = df.at[idx, fn_col]
                ln_val = df.at[idx, ln_col]
                if pd.isna(fn_val) or pd.isna(ln_val):
                    continue
                fn_str = str(fn_val).strip()
                ln_str = str(ln_val).strip()
                if fn_str in sentinels or ln_str in sentinels:
                    continue
                fn_tokens = fn_str.split()
                ln_tokens = ln_str.split()
                if len(fn_tokens) >= 2 and len(ln_tokens) >= 1:
                    if _strip_accents_lower(fn_tokens[-1]) == _strip_accents_lower(ln_tokens[0]):
                        audit.log(
                            col=ln_col,
                            index=idx,
                            raw_value=f"{fn_str} | {ln_str}",
                            reason=Reason.NAME_SURNAME_OVERLAP,
                        )

    return len(audit) - before
