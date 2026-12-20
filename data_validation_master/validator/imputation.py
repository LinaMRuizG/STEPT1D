"""
imputation.py
Cascading conditional imputation engine for distinguishing true missing values
(native pd.NA by default, or an optional string label such as "Missing") from
logically inapplicable skip-logic blanks ("Not Applicable").

Execution order:
    1. Global Missing normalization (when `fill_all_missing=True`):
       - If `missing_label` is None (default): normalizes stray empty strings ""
         to native pd.NA while preserving numeric/datetime dtypes on non-conditional
         columns.
       - If `missing_label` is a string (e.g. "Missing"): replaces null/empty
         values across all validated columns with that label, formatting dates
         (YYYY-MM-DD) and integers (no trailing ".0") cleanly.
    2. Hierarchical conditional cascade (evaluated strictly top -> bottom):
       For each conditional rule, evaluates the 4-branch case_when() logic:
         (1) Preserve valid recorded values (not null, not missing_label,
             not "Not Applicable", not "").
         (2) Propagation of Missingness: if ANY parent column is missing
             (pd.NA / null / missing_label), assign pd.NA (or missing_label).
         (3) Requirement condition: if the logical skip-logic condition holds,
             assign pd.NA (or missing_label).
         (4) Default (TRUE): otherwise, assign "Not Applicable".
    3. Cleanup:
       Restores empty string ("") for optional free-text columns listed in
       `restore_empty_columns` (e.g. `observations`).
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from .rules import ConditionalImputationConfig, ConditionalRule, VariableRule


def _format_series_for_labels(
    series: pd.Series,
    date_format: Optional[str] = None,
) -> pd.Series:
    """
    Convert a Series to object dtype suitable for holding string labels
    ("Missing" / "Not Applicable") without mangling valid dates or integers.

    - datetime64 -> formatted string using date_format (default "%Y-%m-%d"), NaT -> pd.NA
    - nullable Int / integer -> object holding Python ints, pd.NA -> pd.NA
    - Categorical -> object
    - object / string -> object
    """
    if pd.api.types.is_datetime64_any_dtype(series):
        fmt = date_format or "%Y-%m-%d"
        formatted = series.dt.strftime(fmt)
        return formatted.astype(object).where(series.notna(), pd.NA)

    if isinstance(series.dtype, pd.CategoricalDtype):
        return series.astype(object)

    if pd.api.types.is_integer_dtype(series.dtype):
        out = series.astype(object)
        return out.where(series.notna(), pd.NA)

    if pd.api.types.is_float_dtype(series.dtype):
        out = series.astype(object)
        return out.where(series.notna(), pd.NA)

    return series.astype(object)


def _is_missing_mask(series: pd.Series, missing_label: Optional[str]) -> pd.Series:
    """True wherever a Series entry is null, empty string, or missing_label."""
    is_na = series.isna()
    is_empty = (series == "").fillna(False) if (
        series.dtype == object or pd.api.types.is_string_dtype(series.dtype)
    ) else pd.Series(False, index=series.index, dtype=bool)
    if missing_label is not None:
        is_label = (series == missing_label).fillna(False)
        return (is_na | is_label | is_empty).astype(bool)
    return (is_na | is_empty).astype(bool)


def _resolve_targets(df: pd.DataFrame, rule: ConditionalRule) -> list[str]:
    """Expand explicit targets and/or target_prefix into existing DataFrame columns."""
    targets: list[str] = []
    seen: set[str] = set()

    for col in rule.targets:
        if col in df.columns and col not in seen:
            targets.append(col)
            seen.add(col)

    if rule.target_prefix:
        for col in df.columns:
            if col.startswith(rule.target_prefix) and col not in seen:
                targets.append(col)
                seen.add(col)

    return targets


def _resolve_parents(rule: ConditionalRule) -> list[str]:
    """Collect all parent columns referenced by a rule (when clauses + explicit parents)."""
    parents: list[str] = []
    seen: set[str] = set()

    for clause in rule.when:
        if clause.column not in seen:
            parents.append(clause.column)
            seen.add(clause.column)

    for col in rule.parents:
        if col not in seen:
            parents.append(col)
            seen.add(col)

    return parents


def _evaluate_condition_mask(
    df: pd.DataFrame,
    rule: ConditionalRule,
    sets: dict[str, list],
) -> pd.Series:
    """Evaluate the conjunction (AND) of all ConditionClauses in `rule.when`."""
    mask = pd.Series(True, index=df.index, dtype=bool)

    for clause in rule.when:
        col_series = df[clause.column]
        if clause.equals is not None:
            clause_mask = (col_series == clause.equals).fillna(False)
        else:
            if isinstance(clause.in_values, str):
                if clause.in_values not in sets:
                    raise ValueError(
                        f"ConditionalRule '{rule.name or clause.column}': "
                        f"referenced set '{clause.in_values}' not defined in "
                        f"conditional_imputation.sets."
                    )
                allowed_vals = sets[clause.in_values]
            else:
                allowed_vals = clause.in_values or []
            clause_mask = col_series.isin(allowed_vals).fillna(False)

        mask &= clause_mask.astype(bool)

    return mask


def apply_conditional_imputation(
    df: pd.DataFrame,
    config: ConditionalImputationConfig,
    columns: Optional[list[str]] = None,
    variable_rules: Optional[dict[str, VariableRule]] = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Apply global Missing imputation, cascading conditional rules, and
    optional empty-string restoration to a DataFrame (returns a modified copy
    and a per-column summary DataFrame).

    Parameters
    ----------
    df : pd.DataFrame
        Cleaned DataFrame with canonical (label) column names.
    config : ConditionalImputationConfig
        Parsed conditional imputation configuration from the YAML schema.
    columns : list[str], optional
        Subset of columns subject to global Missing fill. Defaults to all
        columns in `df`.
    variable_rules : dict[str, VariableRule], optional
        Mapping of label -> VariableRule, used to retrieve date formats
        (output_format / raw_format) when stringifying date columns.

    Returns
    -------
    (result_df, summary_df)
    """
    result = df.copy()
    missing_label = config.missing_label          # None -> native pd.NA
    missing_fill_val = pd.NA if missing_label is None else missing_label
    na_label = config.not_applicable_label

    if not config.enabled:
        empty_summary = pd.DataFrame(
            columns=["column", "valid", "missing", "not_applicable", "empty"]
        )
        return result, empty_summary

    # Build label -> date_format lookup from variable_rules
    date_formats: dict[str, Optional[str]] = {}
    if variable_rules:
        for raw_key, vrule in variable_rules.items():
            label = vrule.label or raw_key
            date_formats[label] = vrule.output_format or vrule.raw_format

    # Determine columns participating in global Missing normalization
    target_cols = [c for c in (columns if columns is not None else list(result.columns)) if c in result.columns]

    # Collect all columns targeted by conditional rules so they are always prepared
    conditional_targets: set[str] = set()
    for rule in config.rules:
        conditional_targets.update(_resolve_targets(result, rule))

    # -------------------------------------------------------------------------
    # Step 1: Global Missing normalization across validated columns
    # -------------------------------------------------------------------------
    if config.fill_all_missing:
        for col in target_cols:
            s = result[col]
            is_str_like = s.dtype == object or pd.api.types.is_string_dtype(s.dtype)
            has_empty = bool(is_str_like and (s == "").fillna(False).any())
            has_null = bool(s.isna().any())

            if missing_label is None:
                # Native pd.NA mode: keep numeric/datetime dtypes intact on
                # non-conditional columns; only normalize stray "" -> pd.NA
                if has_empty:
                    result[col] = s.where(~(s == "").fillna(False), pd.NA)
            else:
                if has_null or has_empty or col in conditional_targets:
                    prepared = _format_series_for_labels(s, date_formats.get(col))
                    blank_mask = prepared.isna() | (prepared == "").fillna(False)
                    result[col] = prepared.where(~blank_mask, missing_fill_val)

    # -------------------------------------------------------------------------
    # Step 2: Cascading conditional rules (strictly top -> bottom)
    # -------------------------------------------------------------------------
    excluded_sentinels = [na_label, ""] if missing_label is None else [missing_label, na_label, ""]

    for rule in config.rules:
        targets = _resolve_targets(result, rule)
        if not targets:
            continue

        parents = _resolve_parents(rule)
        missing_parents = [p for p in parents if p not in result.columns]
        if missing_parents:
            print(
                f"  ⚠ Conditional rule '{rule.name or targets[0]}': "
                f"parent column(s) {missing_parents} not found — skipped."
            )
            continue

        # Branch 2: Propagation of Missingness — any parent is missing (pd.NA / missing_label)
        any_parent_missing = pd.Series(False, index=result.index, dtype=bool)
        for parent_col in parents:
            any_parent_missing |= _is_missing_mask(result[parent_col], missing_label)

        # Branch 3: Logical requirement condition
        required_mask = _evaluate_condition_mask(result, rule, config.sets)

        for target_col in targets:
            s = _format_series_for_labels(result[target_col], date_formats.get(target_col))

            # Branch 1: Preserve valid recorded values
            has_valid = (
                s.notna()
                & (~s.isin(excluded_sentinels)).fillna(False)
            ).astype(bool)

            # 4-branch case_when() evaluated from lowest to highest precedence:
            #   default (TRUE)       -> "Not Applicable"
            #   required_mask        -> pd.NA (or missing_label)
            #   any_parent_missing   -> pd.NA (or missing_label)
            #   has_valid            -> original value s
            resolved = pd.Series(na_label, index=result.index, dtype=object)
            resolved = resolved.where(~required_mask, missing_fill_val)
            resolved = resolved.where(~any_parent_missing, missing_fill_val)
            resolved = resolved.where(~has_valid, s)

            result[target_col] = resolved

    # -------------------------------------------------------------------------
    # Step 3: Cleanup — restore "" for optional text columns (e.g. observations)
    # -------------------------------------------------------------------------
    for col in config.restore_empty_columns:
        if col in result.columns:
            s = _format_series_for_labels(result[col], date_formats.get(col))
            to_empty = s.isna()
            if missing_label is not None:
                to_empty = to_empty | (s == missing_label).fillna(False)
            result[col] = s.where(~to_empty, "")

    # -------------------------------------------------------------------------
    # Build summary statistics across all processed columns
    # -------------------------------------------------------------------------
    summary_rows = []
    for col in target_cols:
        s = result[col]
        is_str_like = s.dtype == object or pd.api.types.is_string_dtype(s.dtype)
        is_null = s.isna()
        is_missing = (
            is_null
            if missing_label is None
            else (is_null | ((s == missing_label).fillna(False) if is_str_like else False))
        )
        is_na_label = (s == na_label).fillna(False) if is_str_like else pd.Series(False, index=result.index)
        is_empty = (s == "").fillna(False) if is_str_like else pd.Series(False, index=result.index)

        n_missing = int(is_missing.sum())
        n_not_app = int(is_na_label.sum())
        n_empty = int(is_empty.sum())
        n_valid = int((~(is_missing | is_na_label | is_empty)).sum())

        if n_missing > 0 or n_not_app > 0 or n_empty > 0 or col in conditional_targets:
            summary_rows.append(
                {
                    "column": col,
                    "valid": n_valid,
                    "missing": n_missing,
                    "not_applicable": n_not_app,
                    "empty": n_empty,
                }
            )

    summary_df = pd.DataFrame(
        summary_rows,
        columns=["column", "valid", "missing", "not_applicable", "empty"],
    )
    return result, summary_df
