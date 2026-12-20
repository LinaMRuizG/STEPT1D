"""
consensus.py
Paso 9 & Paso 10 — Epidemiological consensus engine (Rules R0–R5) for resolving
discrepancies across linked duplicate clusters (`GRP_*`) while leaving unique
records (`UNIQUE_*`) 100% untouched, plus Pre-vs-Post discrepancy auditing.

Rules applied within each `GRP_*` cluster:
  - R0 (Identification): Highest legal document priority wins (`Citizenship ID` 5 ->
    `Other ID Document` 1) for `identity_document_type` & `id_number`, plus priority
    row `first_name` / `last_name` (longest valid string fallback) and optional
    merged second-name overlap cleanup.
  - R1 (Clinical positive prevalence): `"Yes"` > `"No"` > `"Not Applicable"` > `pd.NA`
    (and `"Positive"` > `"Negative"` for `autoantibodies`).
  - R2 (Temporal recency): Value from the record with the most recent care-episode
    date (`fecha_max_episode`), preferring valid values over missing on ties.
  - R3 (Historical minimum year): Smallest valid numeric year.
  - R4 (Earliest chronological month): Earliest month (`January`=1 ... `December`=12).
  - R5 (Death date): Earliest confirmed `YYYY-MM-DD` date.
"""

from __future__ import annotations

import re
from typing import Optional

import pandas as pd

from .config import DeduplicationConfig

_NON_VALUE_SENTINELS = {"", "Missing", "Not Applicable"}

_MONTH_ORDER: dict[str, int] = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}


def _is_valid(val) -> bool:
    if pd.isna(val):
        return False
    return str(val).strip() not in _NON_VALUE_SENTINELS


def extract_max_episode_date(text: str) -> Optional[pd.Timestamp]:
    """
    Parse all `MM/YYYY` (and isolated 4-digit `YYYY`) dates from an episode-date
    string and return the most recent `pd.Timestamp` (day = 1), or `None`.
    """
    if not text or not _is_valid(text):
        return None
    s = str(text)

    mm_yyyy = re.findall(r"\b(\d{2})/((?:19|20)\d{2})\b", s)
    years_seen = {yr for _, yr in mm_yyyy}
    standalone_years = [
        yr for yr in re.findall(r"\b((?:19|20)\d{2})\b", s) if yr not in years_seen
    ]

    candidates: list[pd.Timestamp] = []
    for mm, yr in mm_yyyy:
        m_int = int(mm)
        if 1 <= m_int <= 12:
            ts = pd.to_datetime(f"{yr}-{m_int:02d}-01", errors="coerce")
            if pd.notna(ts):
                candidates.append(ts)
    for yr in standalone_years:
        ts = pd.to_datetime(f"{yr}-01-01", errors="coerce")
        if pd.notna(ts):
            candidates.append(ts)

    return max(candidates) if candidates else None


def compute_fecha_max_episode(df: pd.DataFrame, include_dm: bool = False) -> pd.Series:
    """
    Compute `fecha_max_episode` rowwise across all `year_episode_*` columns.
    When `include_dm=False` (Paso 9), uses general `year_episode_*` excluding `year_episode_dm_*`.
    """
    ep_cols = [
        c
        for c in df.columns
        if c.startswith("year_episode_")
        and (include_dm or not c.startswith("year_episode_dm_"))
    ]
    if not ep_cols:
        return pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")

    results = []
    for idx in df.index:
        pieces = [str(df.at[idx, c]) for c in ep_cols if _is_valid(df.at[idx, c])]
        ts = extract_max_episode_date(", ".join(pieces)) if pieces else None
        results.append(ts if ts is not None else pd.NaT)
    return pd.Series(results, index=df.index, dtype="datetime64[ns]")


def _strip_merged_name_overlap(first_name: str, last_name: str) -> str:
    """If `first_name` has 2+ words and its last word starts `last_name`, strip it."""
    if not _is_valid(first_name) or not _is_valid(last_name):
        return last_name
    fn_parts = str(first_name).strip().split()
    ln_parts = str(last_name).strip().split()
    if len(fn_parts) >= 2 and len(ln_parts) >= 2:
        if fn_parts[-1].lower() == ln_parts[0].lower():
            return " ".join(ln_parts[1:])
    return str(last_name).strip()


def _resolve_r1(series: pd.Series) -> object:
    """R1: Positive prevalence ('Yes' > 'No' and 'Positive' > 'Negative')."""
    vals = [str(v).strip() for v in series if _is_valid(v)]
    if "Yes" in vals:
        return "Yes"
    if "Positive" in vals:
        return "Positive"
    if "No" in vals:
        return "No"
    if "Negative" in vals:
        return "Negative"
    if vals:
        return vals[0]
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def _resolve_r2(series: pd.Series, dates: pd.Series) -> object:
    """R2: Value from record with most recent `fecha_max_episode` (valid preferred)."""
    valid_indices = [i for i, v in series.items() if _is_valid(v)]
    if valid_indices:
        best_idx = valid_indices[0]
        best_dt = pd.Timestamp("1900-01-01")
        for i in valid_indices:
            dt = dates.at[i]
            dt_cmp = dt if pd.notna(dt) else pd.Timestamp("1900-01-01")
            if dt_cmp > best_dt:
                best_dt = dt_cmp
                best_idx = i
        return series.at[best_idx]
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def _resolve_r3(series: pd.Series) -> object:
    """R3: Minimum valid numeric year."""
    nums: list[int] = []
    for v in series:
        if _is_valid(v):
            try:
                nums.append(int(float(str(v).strip())))
            except ValueError:
                continue
    if nums:
        return str(min(nums))
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def _resolve_r4(series: pd.Series) -> object:
    """R4: Earliest chronological month (January=1 .. December=12)."""
    valid_vals = [str(v).strip() for v in series if _is_valid(v)]
    if valid_vals:
        return min(valid_vals, key=lambda x: _MONTH_ORDER.get(x.lower(), 99))
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def _resolve_r5_death_date(series: pd.Series) -> object:
    """R5: Earliest confirmed YYYY-MM-DD death date."""
    parsed: list[pd.Timestamp] = []
    for v in series:
        if _is_valid(v):
            ts = pd.to_datetime(str(v).strip(), format="%Y-%m-%d", errors="coerce")
            if pd.notna(ts):
                parsed.append(ts)
    if parsed:
        return min(parsed).strftime("%Y-%m-%d")
    if any(str(v).strip() == "Not Applicable" for v in series if pd.notna(v)):
        return "Not Applicable"
    return pd.NA


def resolve_group_discrepancies(
    df_grouped: pd.DataFrame,
    config: DeduplicationConfig,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Apply Rules R0–R5 to all `GRP_*` clusters (leaving `UNIQUE_*` rows untouched)
    and generate Paso 10 consistency + Pre-vs-Post discrepancy audit tables.

    Returns
    -------
    (df_homogenized, residual_discrepancies_audit, pre_post_discrepancies_log)
    """
    work = df_grouped.copy()
    work["fecha_max_episode"] = compute_fecha_max_episode(work, include_dm=False)

    # Snapshot before consensus for Pre-vs-Post audit (Paso 10)
    pre_snapshot = work.copy()

    # Resolve target column sets present in DataFrame
    r1_cols: list[str] = [c for c in config.r1_positive_prevalence_cols if c in work.columns]
    for pref in config.r1_positive_prevalence_prefixes:
        for c in work.columns:
            if c.startswith(pref) and c not in r1_cols:
                r1_cols.append(c)

    r2_cols = [c for c in config.r2_recency_cols if c in work.columns]
    r3_cols = [c for c in config.r3_min_year_cols if c in work.columns]
    r4_cols = [c for c in config.r4_min_month_cols if c in work.columns]
    r5_col = config.r5_death_date_col if config.r5_death_date_col in work.columns else None

    # Cast consensus columns to object so string/pd.NA assignment never triggers dtype errors
    consensus_cols = set(r1_cols + r2_cols + r3_cols + r4_cols)
    for id_c in ("identity_document_type", "id_number", "first_name", "last_name"):
        if id_c in work.columns:
            consensus_cols.add(id_c)
    if r5_col:
        consensus_cols.add(r5_col)
    for c in consensus_cols:
        work[c] = work[c].astype(object)

    is_grp = work["grupo_paciente_id"].astype(str).str.startswith("GRP_")
    doc_prio = config.document_priority

    for grp_id, grp_df in work[is_grp].groupby("grupo_paciente_id", sort=False):
        idxs = grp_df.index

        # --- R0: Priority row for identification ---
        if "identity_document_type" in work.columns:
            scores = [
                doc_prio.get(str(work.at[i, "identity_document_type"]).strip(), 0)
                if _is_valid(work.at[i, "identity_document_type"])
                else 0
                for i in idxs
            ]
            best_pos = max(range(len(scores)), key=lambda k: scores[k])
            prio_idx = idxs[best_pos]
        else:
            prio_idx = idxs[0]

        if "identity_document_type" in work.columns:
            work.loc[idxs, "identity_document_type"] = work.at[prio_idx, "identity_document_type"]
        if "id_number" in work.columns:
            work.loc[idxs, "id_number"] = work.at[prio_idx, "id_number"]

        resolved_fn = None
        if "first_name" in work.columns:
            fn_prio = work.at[prio_idx, "first_name"]
            if _is_valid(fn_prio):
                resolved_fn = str(fn_prio).strip()
            else:
                valid_fns = [str(work.at[i, "first_name"]).strip() for i in idxs if _is_valid(work.at[i, "first_name"])]
                resolved_fn = max(valid_fns, key=len) if valid_fns else pd.NA
            work.loc[idxs, "first_name"] = resolved_fn

        if "last_name" in work.columns:
            ln_prio = work.at[prio_idx, "last_name"]
            if _is_valid(ln_prio):
                resolved_ln = str(ln_prio).strip()
            else:
                valid_lns = [str(work.at[i, "last_name"]).strip() for i in idxs if _is_valid(work.at[i, "last_name"])]
                resolved_ln = max(valid_lns, key=len) if valid_lns else pd.NA
            if config.clean_merged_name_overlap and resolved_fn is not None and _is_valid(resolved_fn) and _is_valid(resolved_ln):
                resolved_ln = _strip_merged_name_overlap(str(resolved_fn), str(resolved_ln))
            work.loc[idxs, "last_name"] = resolved_ln

        # --- R1: Positive prevalence ---
        for col in r1_cols:
            work.loc[idxs, col] = _resolve_r1(grp_df[col])

        # --- R2: Temporal recency ---
        grp_dates = grp_df["fecha_max_episode"]
        for col in r2_cols:
            work.loc[idxs, col] = _resolve_r2(grp_df[col], grp_dates)

        # --- R3: Historical minimum year ---
        for col in r3_cols:
            work.loc[idxs, col] = _resolve_r3(grp_df[col])

        # --- R4: Earliest chronological month ---
        for col in r4_cols:
            work.loc[idxs, col] = _resolve_r4(grp_df[col])

        # --- R5: Earliest death_date ---
        if r5_col:
            resolved_dd = _resolve_r5_death_date(grp_df[r5_col])
            # Keep Not Applicable consistent if death resolved to "No"
            if "death" in work.columns and work.at[idxs[0], "death"] == "No" and not _is_valid(resolved_dd):
                resolved_dd = "Not Applicable"
            work.loc[idxs, r5_col] = resolved_dd

    # -------------------------------------------------------------------------
    # Paso 10: Residual discrepancy verification & Pre-vs-Post discrepancy log
    # -------------------------------------------------------------------------
    audit_vars = [c for c in config.audit_critical_vars if c in work.columns]

    residual_rows = []
    grp_post = work[is_grp]
    for var in audit_vars:
        if grp_post.empty:
            n_bad = 0
        else:
            n_distinct_per_grp = grp_post.groupby("grupo_paciente_id", sort=False)[var].nunique(dropna=True)
            n_bad = int((n_distinct_per_grp > 1).sum())
        residual_rows.append(
            {
                "variable": var,
                "grupos_con_discrepancia_residual": n_bad,
                "estado": "PASSED" if n_bad == 0 else "FAILED",
            }
        )
    residual_audit = pd.DataFrame(residual_rows)

    # Detailed Pre-vs-Post discrepancy log (only groups & variables with >1 original distinct value)
    pre_grp = pre_snapshot[is_grp]
    log_rows = []
    for grp_id, orig_grp in pre_grp.groupby("grupo_paciente_id", sort=False):
        idxs = orig_grp.index
        for var in audit_vars:
            orig_vals = [None if pd.isna(pre_snapshot.at[i, var]) else str(pre_snapshot.at[i, var]) for i in idxs]
            non_null_distinct = {v for v in orig_vals if v is not None}
            if len(non_null_distinct) > 1:
                final_val = work.at[idxs[0], var]
                final_str = pd.NA if pd.isna(final_val) else str(final_val)
                for i, ov in zip(idxs, orig_vals):
                    log_rows.append(
                        {
                            "grupo_paciente_id": grp_id,
                            "institution": pre_snapshot.at[i, "institution"] if "institution" in pre_snapshot.columns else pd.NA,
                            "variable": var,
                            "valor_original": pd.NA if ov is None else ov,
                            "valor_final_corregido": final_str,
                        }
                    )

    pre_post_log = pd.DataFrame(
        log_rows,
        columns=[
            "grupo_paciente_id",
            "institution",
            "variable",
            "valor_original",
            "valor_final_corregido",
        ],
    )
    return work, residual_audit, pre_post_log
