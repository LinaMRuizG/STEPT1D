"""
matching.py
Paso 7 — Hierarchical 3-anchor duplicate classification, institutional binary
indicators, meta-source flags, episode-date wide pivoting, and manual-review
alert extraction.

Match categories (`duplicate_match_type`, mutually exclusive):
  Valid auto-link categories (4):
    1. Exact Match (ID + Name + Birth Year)
    2. ID + Name Match with Different Birth Year (Typo in Birth Year)
    3. ID + Birth Year Match Only (Possible Typo in Name)
    4. Name + Birth Year Match Only (Possible Typo in ID)

  Manual-review conflict alerts (2 — NEVER auto-linked):
    5. ID Match with Different Name and Birth Year (Possible ID Typo)
    6. Name Match with Different Birth Year and ID (Homonym)

  Unmatched:
    7. Unique Record
"""

from __future__ import annotations

import re
import unicodedata

import pandas as pd

from .config import DeduplicationConfig


MATCH_EXACT = "Exact Match (ID + Name + Birth Year)"
MATCH_ID_NAME_DIFF_DOB = "ID + Name Match with Different Birth Year (Typo in Birth Year)"
MATCH_ID_DOB_ONLY = "ID + Birth Year Match Only (Possible Typo in Name)"
MATCH_NAME_DOB_ONLY = "Name + Birth Year Match Only (Possible Typo in ID)"
ALERT_ID_ONLY = "ID Match with Different Name and Birth Year (Possible ID Typo)"
ALERT_NAME_ONLY = "Name Match with Different Birth Year and ID (Homonym)"
MATCH_UNIQUE = "Unique Record"

VALID_LINK_MATCH_TYPES = (
    MATCH_EXACT,
    MATCH_ID_NAME_DIFF_DOB,
    MATCH_ID_DOB_ONLY,
    MATCH_NAME_DOB_ONLY,
)

MANUAL_REVIEW_ALERT_TYPES = (
    ALERT_ID_ONLY,
    ALERT_NAME_ONLY,
)

_NON_VALUE_SENTINELS = {"", "Missing", "Not Applicable"}


def normalize_name_key(first_name, last_name) -> str:
    """Lowercase, accent-stripped, whitespace-squished full name key."""
    fn = "" if pd.isna(first_name) or str(first_name).strip() in _NON_VALUE_SENTINELS else str(first_name)
    ln = "" if pd.isna(last_name) or str(last_name).strip() in _NON_VALUE_SENTINELS else str(last_name)
    combined = re.sub(r"\s+", " ", f"{fn} {ln}").strip().lower()
    nfkd = unicodedata.normalize("NFKD", combined)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _slugify_institution(name: str) -> str:
    """Fallback suffix generator for an institution not explicitly mapped in YAML."""
    nfkd = unicodedata.normalize("NFKD", str(name).strip().lower())
    ascii_only = "".join(c for c in nfkd if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_only).strip("_")
    return slug or "unknown"


def _group_dup_flag(df: pd.DataFrame, keys: list[str]) -> pd.Series:
    """
    Return boolean Series True where all `keys` are non-empty valid values AND
    the tuple of keys appears > 1 time in `df`.
    """
    valid = pd.Series(True, index=df.index, dtype=bool)
    tmp = pd.DataFrame(index=df.index)
    for k in keys:
        s = df[k].astype(object)
        s_str = s.where(s.notna(), "").astype(str).str.strip()
        valid &= ~s_str.isin(_NON_VALUE_SENTINELS)
        tmp[k] = s_str

    counts = pd.Series(0, index=df.index, dtype=int)
    if valid.any():
        grp_sizes = tmp.loc[valid].groupby(keys, sort=False)[keys[0]].transform("size")
        counts.loc[valid] = grp_sizes.astype(int)
    return counts > 1


def classify_duplicates_and_widen(
    df: pd.DataFrame,
    config: DeduplicationConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Execute Paso 7 on a cleaned DataFrame (1 row per clinical record).

    Returns
    -------
    (df_wide, match_type_summary, manual_review_alerts)
    """
    work = df.copy().reset_index(drop=True)

    # 1. Drop fields excluded from the wide institutional dataset
    to_drop = [c for c in config.drop_before_wide if c in work.columns]
    if to_drop:
        work = work.drop(columns=to_drop)

    # 2. Build clean identity anchor columns
    work["full_name_clean"] = [
        normalize_name_key(fn, ln)
        for fn, ln in zip(
            work.get("first_name", pd.Series(pd.NA, index=work.index)),
            work.get("last_name", pd.Series(pd.NA, index=work.index)),
        )
    ]
    work["_id_key"] = (
        work["id_number"].where(work["id_number"].notna(), "").astype(str).str.strip().str.upper()
        if "id_number" in work.columns
        else ""
    )
    work["_dob_key"] = (
        work["birthdate_year"].where(work["birthdate_year"].notna(), "").astype(str).str.strip()
        if "birthdate_year" in work.columns
        else ""
    )

    # 3. Institution binary columns (inst_*) and meta-source columns (meta_*)
    suffix_map = dict(config.institution_suffixes)
    if "institution" in work.columns:
        for inst_val in work["institution"].dropna().unique():
            if inst_val not in suffix_map:
                suffix_map[str(inst_val)] = _slugify_institution(str(inst_val))

    work["inst_suffix"] = work["institution"].map(suffix_map) if "institution" in work.columns else "unknown"

    inst_cols: list[str] = []
    for inst_name, suffix in suffix_map.items():
        col_name = f"inst_{suffix}"
        if col_name not in work.columns:
            work[col_name] = (work["institution"] == inst_name).map({True: "Yes", False: "No"})
            inst_cols.append(col_name)

    meta_cols: list[str] = []
    for meta_name, member_suffixes in config.meta_sources.items():
        member_cols = [f"inst_{s}" for s in member_suffixes if f"inst_{s}" in work.columns]
        if member_cols:
            is_member = (work[member_cols] == "Yes").any(axis=1)
        else:
            is_member = pd.Series(False, index=work.index)
        work[meta_name] = is_member.map({True: "Yes", False: "No"})
        meta_cols.append(meta_name)

    # 4. Hierarchical 3-anchor duplicate flags
    dup_id       = _group_dup_flag(work, ["_id_key"])
    dup_name     = _group_dup_flag(work, ["full_name_clean"])
    dup_id_name  = _group_dup_flag(work, ["_id_key", "full_name_clean"])
    dup_id_dob   = _group_dup_flag(work, ["_id_key", "_dob_key"])
    dup_name_dob = _group_dup_flag(work, ["full_name_clean", "_dob_key"])
    dup_exact    = _group_dup_flag(work, ["_id_key", "full_name_clean", "_dob_key"])

    yn = {True: "Yes", False: "No"}
    work["dup_by_id"]       = dup_id.map(yn)
    work["dup_by_name"]     = dup_name.map(yn)
    work["dup_by_id_name"]  = dup_id_name.map(yn)
    work["dup_by_id_dob"]   = dup_id_dob.map(yn)
    work["dup_by_name_dob"] = dup_name_dob.map(yn)
    work["dup_exact_trio"]  = dup_exact.map(yn)
    work["is_duplicate"]    = (dup_id | dup_name).map(yn)

    # 7 mutually exclusive match categories (matching Paso 7 case_when order,
    # also linking bridge rows where both dup_id_dob and dup_name_dob hold)
    match_type = pd.Series(MATCH_UNIQUE, index=work.index, dtype=object)
    match_type = match_type.where(~(dup_name & ~dup_id_name & ~dup_name_dob), ALERT_NAME_ONLY)
    match_type = match_type.where(~(dup_id & ~dup_id_name & ~dup_id_dob), ALERT_ID_ONLY)
    match_type = match_type.where(~dup_name_dob, MATCH_NAME_DOB_ONLY)
    match_type = match_type.where(~dup_id_dob, MATCH_ID_DOB_ONLY)
    match_type = match_type.where(~(dup_id_name & ~dup_exact), MATCH_ID_NAME_DIFF_DOB)
    match_type = match_type.where(~dup_exact, MATCH_EXACT)
    work["duplicate_match_type"] = match_type

    # 5. Intra- vs inter-institutional counters (grouped by id_number)
    if "id_number" in work.columns and "institution" in work.columns:
        valid_id = ~work["_id_key"].isin(_NON_VALUE_SENTINELS)
        total_reg = pd.Series(1, index=work.index, dtype=int)
        n_inst = pd.Series(1, index=work.index, dtype=int)
        if valid_id.any():
            total_reg.loc[valid_id] = (
                work.loc[valid_id].groupby("_id_key", sort=False)["_id_key"].transform("size").astype(int)
            )
            n_inst.loc[valid_id] = (
                work.loc[valid_id].groupby("_id_key", sort=False)["institution"].transform("nunique").astype(int)
            )
        work["total_registros_paciente"] = total_reg
        work["n_instituciones_distintas"] = n_inst
        work["dup_intra_institucional"] = ((total_reg > 1) & (n_inst == 1)).map(yn)
        work["dup_inter_institucional"] = (n_inst > 1).map(yn)

    # 6. Pivot year_episode and year_episode_dm into per-institution columns (preserving 1 row per record)
    present_suffixes = sorted(work["inst_suffix"].dropna().unique().tolist())
    for ep_base in ("year_episode", "year_episode_dm"):
        if ep_base in work.columns:
            for suf in present_suffixes:
                col_name = f"{ep_base}_{suf}"
                work[col_name] = work[ep_base].where(work["inst_suffix"] == suf, pd.NA)
            work = work.drop(columns=[ep_base])

    work = work.drop(columns=["_id_key", "_dob_key", "inst_suffix"], errors="ignore")

    # 7. Summary table by duplicate_match_type
    vc = work["duplicate_match_type"].value_counts()
    total_n = len(work)
    match_summary = pd.DataFrame(
        {
            "duplicate_match_type": vc.index.tolist(),
            "total_registros": vc.values.astype(int),
            "porcentaje": [round((c / total_n) * 100, 2) if total_n > 0 else 0.0 for c in vc.values],
        }
    )

    # 8. Manual-review alert table (ID typos & Homonyms)
    alert_cols = [
        c
        for c in (
            "duplicate_match_type",
            "id_number",
            "full_name_clean",
            "birthdate_year",
            "birthdate_month",
            "sex",
            "municipality_residence",
            "institution",
            "total_registros_paciente",
        )
        if c in work.columns
    ]
    alerts = work[work["duplicate_match_type"].isin(MANUAL_REVIEW_ALERT_TYPES)][alert_cols].copy()
    if not alerts.empty:
        alerts["_sort_key"] = [
            str(r["id_number"]) if "ID Match" in str(r["duplicate_match_type"]) else str(r["full_name_clean"])
            for _, r in alerts.iterrows()
        ]
        alerts = (
            alerts.sort_values(["duplicate_match_type", "_sort_key"])
            .drop(columns=["_sort_key"])
            .reset_index(drop=True)
        )

    return work, match_summary, alerts
