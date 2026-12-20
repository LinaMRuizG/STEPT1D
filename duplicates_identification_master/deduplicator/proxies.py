"""
proxies.py
Paso 13 (OPT-IN analytical preparation):
  - Imputes truly missing residence fields from birthplace proxies
    (`country_birth -> country_residence`, `birth_department -> department_residence`,
    `municipality_birth -> municipality_residence`) without overwriting valid
    values or `"Not Applicable"`.
  - Imputes missing `year_diagnosis` from the earliest available clinical year
    among `year_symptoms`, `year_clinical_debut`, `year_insulin`, `year_consultation`.
  - Computes derived epidemiological variables:
      * `age_diagnosis` (imputed `year_diagnosis - birthdate_year`)
      * `edad` (completed years at `cutoff_date`, default `2025-12-31`)
      * `fecha_max_episode` (latest care-episode date across all `year_episode_*`)
  - Produces a complete per-patient traceability log (`proxy_imputation_traceability.csv`).
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from .config import ProxyImputationConfig
from .consensus import _MONTH_ORDER, _is_valid, compute_fecha_max_episode


def _is_truly_missing(val) -> bool:
    """True only when a cell is genuinely missing (pd.NA / '' / 'Missing'), NOT 'Not Applicable'."""
    if pd.isna(val):
        return True
    s = str(val).strip()
    return s in ("", "Missing")


def _to_int_or_none(val) -> Optional[int]:
    if not _is_valid(val):
        return None
    try:
        return int(float(str(val).strip()))
    except ValueError:
        return None


def apply_proxy_imputation(
    df_unique: pd.DataFrame,
    config: Optional[ProxyImputationConfig] = None,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Execute Paso 13 proxy imputation and derived age/episode calculations on
    a consolidated unique-patient DataFrame (1 row = 1 patient).

    Returns
    -------
    (df_imputed, traceability_df, proxy_audit_summary)
    """
    cfg = config or ProxyImputationConfig()
    out = df_unique.copy()
    cutoff_ts = pd.to_datetime(cfg.cutoff_date, format="%Y-%m-%d")

    # 1. Compute `fecha_max_episode` across ALL `year_episode_*` columns (including `_dm`)
    max_ep = compute_fecha_max_episode(out, include_dm=True)
    out["fecha_max_episode"] = max_ep.dt.strftime("%Y-%m-%d").astype(object).where(max_ep.notna(), pd.NA)

    # 2. Proxy imputations with row-level change tracking
    proxy_pairs = [
        ("country_residence", "country_birth", "Imputado desde country_birth"),
        ("department_residence", "birth_department", "Imputado desde birth_department"),
        ("municipality_residence", "municipality_birth", "Imputado desde municipality_birth"),
    ]
    change_flags: dict[str, list[bool]] = {
        "country_residence": [],
        "department_residence": [],
        "municipality_residence": [],
        "year_diagnosis": [],
    }
    proxy_year_mins: list[Optional[int]] = []

    for col in ("country_residence", "department_residence", "municipality_residence", "year_diagnosis"):
        if col in out.columns:
            out[col] = out[col].astype(object)

    year_proxies = [c for c in cfg.year_diagnosis_proxies if c in out.columns]
    audit_before: dict[str, int] = {
        c: int(sum(_is_truly_missing(v) for v in out[c])) if c in out.columns else 0
        for c in ("country_residence", "department_residence", "municipality_residence", "year_diagnosis")
    }

    for idx in out.index:
        # Residence proxies
        for target_col, source_col, _ in proxy_pairs:
            if target_col in out.columns and source_col in out.columns:
                t_val = out.at[idx, target_col]
                s_val = out.at[idx, source_col]
                if _is_truly_missing(t_val) and _is_valid(s_val):
                    out.at[idx, target_col] = s_val
                    change_flags[target_col].append(True)
                else:
                    change_flags[target_col].append(False)
            else:
                change_flags[target_col].append(False)

        # Year diagnosis proxy (earliest valid year among symptoms/debut/insulin/consultation)
        cand_years = [y for c in year_proxies if (y := _to_int_or_none(out.at[idx, c])) is not None]
        p_min = min(cand_years) if cand_years else None
        proxy_year_mins.append(p_min)

        if "year_diagnosis" in out.columns:
            cur_yd = _to_int_or_none(out.at[idx, "year_diagnosis"])
            if cur_yd is None and p_min is not None:
                out.at[idx, "year_diagnosis"] = str(p_min)
                change_flags["year_diagnosis"].append(True)
            else:
                change_flags["year_diagnosis"].append(False)
        else:
            change_flags["year_diagnosis"].append(False)

    # 3. Derived variables: age_diagnosis and edad (completed years at cutoff_date)
    age_diag_list = []
    edad_list = []
    for idx in out.index:
        by = _to_int_or_none(out.at[idx, "birthdate_year"]) if "birthdate_year" in out.columns else None
        yd = _to_int_or_none(out.at[idx, "year_diagnosis"]) if "year_diagnosis" in out.columns else None
        age_diag_list.append((yd - by) if (yd is not None and by is not None) else pd.NA)

        if by is not None:
            bm_raw = out.at[idx, "birthdate_month"] if "birthdate_month" in out.columns else None
            bm_int = _to_int_or_none(bm_raw)
            if bm_int is None and _is_valid(bm_raw):
                bm_int = _MONTH_ORDER.get(str(bm_raw).strip().lower())
            if bm_int is None or not (1 <= bm_int <= 12):
                bm_int = cfg.default_birth_month_if_missing
            bdate = pd.to_datetime(f"{by}-{bm_int:02d}-01", errors="coerce")
            if pd.notna(bdate):
                years_completed = cutoff_ts.year - bdate.year - (
                    (cutoff_ts.month, cutoff_ts.day) < (bdate.month, bdate.day)
                )
                edad_list.append(int(years_completed))
            else:
                edad_list.append(pd.NA)
        else:
            edad_list.append(pd.NA)

    out["age_diagnosis"] = pd.Series(age_diag_list, index=out.index, dtype="Int64")
    out["edad"] = pd.Series(edad_list, index=out.index, dtype="Int64")

    # 4. Build per-patient traceability log (only patients with >=1 imputed field)
    inst_cols = [c for c in out.columns if c.startswith("inst_")]
    trace_rows = []
    for pos, idx in enumerate(out.index):
        c_country = change_flags["country_residence"][pos]
        c_dept = change_flags["department_residence"][pos]
        c_mun = change_flags["municipality_residence"][pos]
        c_yr = change_flags["year_diagnosis"][pos]
        if not (c_country or c_dept or c_mun or c_yr):
            continue

        inst_names = [
            c.removeprefix("inst_").replace("_", " ").title()
            for c in inst_cols
            if out.at[idx, c] == 1
        ]
        trace_rows.append(
            {
                "grupo_paciente_id": out.at[idx, "grupo_paciente_id"] if "grupo_paciente_id" in out.columns else idx,
                "first_name": out.at[idx, "first_name"] if "first_name" in out.columns else pd.NA,
                "last_name": out.at[idx, "last_name"] if "last_name" in out.columns else pd.NA,
                "id_number": out.at[idx, "id_number"] if "id_number" in out.columns else pd.NA,
                "instituciones_captura": " | ".join(inst_names) if inst_names else "Sin registro institucional",
                "country_residence": out.at[idx, "country_residence"] if "country_residence" in out.columns else pd.NA,
                "criterio_country": "Imputado desde country_birth" if c_country else "Sin cambios",
                "department_residence": out.at[idx, "department_residence"] if "department_residence" in out.columns else pd.NA,
                "criterio_dept": "Imputado desde birth_department" if c_dept else "Sin cambios",
                "municipality_residence": out.at[idx, "municipality_residence"] if "municipality_residence" in out.columns else pd.NA,
                "criterio_mun": "Imputado desde municipality_birth" if c_mun else "Sin cambios",
                "year_diagnosis": out.at[idx, "year_diagnosis"] if "year_diagnosis" in out.columns else pd.NA,
                "criterio_year": "Imputado desde proxy más antiguo" if c_yr else "Sin cambios",
                "proxy_year_min": proxy_year_mins[pos] if proxy_year_mins[pos] is not None else pd.NA,
                "age_diagnosis": out.at[idx, "age_diagnosis"],
                "edad": out.at[idx, "edad"],
            }
        )

    traceability_df = pd.DataFrame(trace_rows)

    # 5. Summary of recovered missing values per variable
    audit_rows = []
    for var in ("country_residence", "department_residence", "municipality_residence", "year_diagnosis"):
        before_n = audit_before[var]
        after_n = int(sum(_is_truly_missing(v) for v in out[var])) if var in out.columns else 0
        audit_rows.append(
            {
                "variable": var,
                "faltantes_antes": before_n,
                "recuperados_por_proxy": before_n - after_n,
                "faltantes_despues": after_n,
            }
        )
    proxy_audit = pd.DataFrame(audit_rows)

    return out, traceability_df, proxy_audit
