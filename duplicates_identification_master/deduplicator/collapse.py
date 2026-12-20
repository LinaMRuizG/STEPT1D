"""
collapse.py
Paso 11 (intra-institutional collapse: 1 row per patient-institution) and
Paso 12 (inter-institutional consolidation: 1 row = 1 unique patient, with
binary 1/0 capture matrix for `inst_*` and `meta_*` plus capture totals).
"""

from __future__ import annotations

import pandas as pd

from .config import DeduplicationConfig
from .consensus import _is_valid, _resolve_r1

_TRANSIENT_CONTROL_COLS = {
    "full_name_clean",
    "nombre_clean",
    "id_clean",
    "dup_by_id",
    "dup_by_name",
    "dup_by_id_name",
    "dup_by_id_dob",
    "dup_by_name_dob",
    "dup_exact_trio",
    "is_duplicate",
    "duplicate_match_type",
    "total_registros_paciente",
    "n_instituciones_distintas",
    "es_duplicado",
    "fecha_max_episode",
    "dup_intra_institucional",
    "dup_inter_institucional",
}


def _longest_valid_string(series: pd.Series) -> object:
    valid = [str(v).strip() for v in series if _is_valid(v)]
    if valid:
        return max(valid, key=len)
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def _first_valid_or_na(series: pd.Series) -> object:
    valid = [v for v in series if _is_valid(v)]
    if valid:
        return valid[0]
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def collapse_intrainstitutional(
    df_homogenized: pd.DataFrame,
) -> tuple[pd.DataFrame, dict]:
    """
    Paso 11: Collapse multiple records of the same patient within the same
    institution (`grupo_paciente_id` + `institution`) into a single row.

    Returns
    -------
    (df_intra, reconciliation_stats)
    """
    work = df_homogenized.copy()
    n_initial = len(work)

    # Compute exact expected drop count BEFORE collapsing
    grp_counts = work.groupby(["grupo_paciente_id", "institution"], sort=False).size()
    dup_groups = grp_counts[grp_counts > 1]
    expected_dropped = int((dup_groups - 1).sum())
    n_intra_groups = int(len(dup_groups))
    n_intra_rows_affected = int(dup_groups.sum())

    # Remove transient audit/matching columns before collapse
    drop_cols = [
        c for c in work.columns
        if c in _TRANSIENT_CONTROL_COLS or c.endswith("_status")
    ]
    work = work.drop(columns=drop_cols, errors="ignore")

    group_keys = ["grupo_paciente_id", "institution"]
    value_cols = [c for c in work.columns if c not in group_keys]
    episode_cols = [c for c in value_cols if c.startswith("year_episode_")]
    other_cols = [c for c in value_cols if c not in episode_cols]

    agg_dict = {}
    for c in episode_cols:
        agg_dict[c] = _longest_valid_string
    for c in other_cols:
        agg_dict[c] = _first_valid_or_na

    collapsed = work.groupby(group_keys, sort=False, as_index=False).agg(agg_dict)

    # Order columns strategically
    lead = [c for c in ("grupo_paciente_id", "institution", "first_name", "last_name", "identity_document_type", "id_number") if c in collapsed.columns]
    tail = [c for c in collapsed.columns if c.startswith("year_episode_")]
    middle = [c for c in collapsed.columns if c not in lead and c not in tail]
    collapsed = collapsed[lead + middle + tail].reset_index(drop=True)

    # Verify mathematical reconciliation
    n_final = len(collapsed)
    residual_dups = int(
        (collapsed.groupby(group_keys, sort=False).size() > 1).sum()
    )
    stats = {
        "paso11_rows_initial": n_initial,
        "paso11_intra_groups_affected": n_intra_groups,
        "paso11_intra_rows_affected": n_intra_rows_affected,
        "paso11_rows_collapsed": expected_dropped,
        "paso11_rows_final": n_final,
        "paso11_math_check_passed": (n_initial - expected_dropped == n_final),
        "paso11_residual_intra_dups": residual_dups,
    }
    return collapsed, stats


def consolidate_unique_patients(
    df_intra: pd.DataFrame,
    config: DeduplicationConfig,
) -> tuple[pd.DataFrame, dict]:
    """
    Paso 12: Consolidate inter-institutional rows into strictly 1 row per unique
    patient (`grupo_paciente_id`), converting `inst_*` and `meta_*` to binary
    1/0 capture indicators and computing capture totals.

    Returns
    -------
    (df_unique, consolidation_stats)
    """
    work = df_intra.copy()
    n_before = len(work)

    # Drop `institution` (replaced by `inst_*`) and any leftover `dup_*` flags
    drop_cols = [c for c in work.columns if c == "institution" or c.startswith("dup_")]
    work = work.drop(columns=drop_cols, errors="ignore")

    id_cols = [
        c for c in ("first_name", "last_name", "identity_document_type", "id_number")
        if c in work.columns
    ]

    binary_prefixes = ("inst_", "meta_", "diagnostic_codes/", "insulin_types/", "ant_")
    r1_explicit = set(config.r1_positive_prevalence_cols)

    value_cols = [c for c in work.columns if c != "grupo_paciente_id"]
    agg_dict = {}
    for c in value_cols:
        if c in id_cols:
            agg_dict[c] = _longest_valid_string
        elif c.startswith(binary_prefixes) or c in r1_explicit:
            agg_dict[c] = _resolve_r1
        else:
            agg_dict[c] = _first_valid_or_na

    unique_df = work.groupby("grupo_paciente_id", sort=False, as_index=False).agg(agg_dict)

    # Convert inst_* and meta_* to binary 1/0 integers
    inst_cols = [c for c in unique_df.columns if c.startswith("inst_")]
    meta_cols = [c for c in unique_df.columns if c.startswith("meta_")]
    for c in inst_cols + meta_cols:
        unique_df[c] = (unique_df[c] == "Yes").astype(int)

    unique_df["total_metafuentes_captura"] = unique_df[meta_cols].sum(axis=1).astype(int) if meta_cols else 0
    unique_df["total_fuentes_captura"] = unique_df[inst_cols].sum(axis=1).astype(int) if inst_cols else 0

    # Clean strategic column ordering
    lead = [c for c in ("grupo_paciente_id", "first_name", "last_name", "identity_document_type", "id_number") if c in unique_df.columns]
    capture_cols = meta_cols + inst_cols + ["total_metafuentes_captura", "total_fuentes_captura"]
    tail = [c for c in unique_df.columns if c.startswith("year_episode_")]
    middle = [c for c in unique_df.columns if c not in lead and c not in capture_cols and c not in tail]
    unique_df = unique_df[lead + capture_cols + middle + tail].reset_index(drop=True)

    n_final = len(unique_df)
    residual_dups = int(
        (unique_df.groupby("grupo_paciente_id", sort=False).size() > 1).sum()
    )
    stats = {
        "paso12_rows_before": n_before,
        "paso12_unique_patients": n_final,
        "paso12_inter_rows_reduced": n_before - n_final,
        "paso12_residual_patient_dups": residual_dups,
        "paso12_uniqueness_passed": (residual_dups == 0),
    }
    return unique_df, stats
