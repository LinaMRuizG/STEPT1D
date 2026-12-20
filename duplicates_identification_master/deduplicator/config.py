"""
config.py
Pydantic v2 configuration models for `deduplication_config.yaml`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel

_PACKAGE_CONFIG_PATH = Path(__file__).resolve().parent / "deduplication_config.yaml"
_REPO_CONFIG_PATH = Path(__file__).resolve().parent.parent / "deduplication_config.yaml"
DEFAULT_CONFIG_PATH = _REPO_CONFIG_PATH if _REPO_CONFIG_PATH.exists() else _PACKAGE_CONFIG_PATH


class ProxyImputationConfig(BaseModel):
    cutoff_date: str = "2025-12-31"
    default_birth_month_if_missing: int = 7
    year_diagnosis_proxies: list[str] = [
        "year_symptoms",
        "year_clinical_debut",
        "year_insulin",
        "year_consultation",
    ]
    model_config = {"extra": "allow"}


class DeduplicationConfig(BaseModel):
    institution_suffixes: dict[str, str] = {}
    meta_sources: dict[str, list[str]] = {}
    drop_before_wide: list[str] = []
    document_priority: dict[str, int] = {
        "Citizenship ID": 5,
        "Foreigner ID": 4,
        "Identity Card": 3,
        "Birth Certificate": 2,
        "Other ID Document": 1,
    }
    clean_merged_name_overlap: bool = True

    r1_positive_prevalence_cols: list[str] = []
    r1_positive_prevalence_prefixes: list[str] = ["diagnostic_codes/", "insulin_types/", "ant_"]
    r2_recency_cols: list[str] = []
    r3_min_year_cols: list[str] = []
    r4_min_month_cols: list[str] = []
    r5_death_date_col: str = "death_date"
    audit_critical_vars: list[str] = []
    proxy_imputation: ProxyImputationConfig = ProxyImputationConfig()

    model_config = {"extra": "allow"}


def load_deduplication_config(path: Optional[str | Path] = None) -> DeduplicationConfig:
    """Load and validate a DeduplicationConfig YAML (defaults to bundled config)."""
    cfg_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with open(cfg_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return DeduplicationConfig(**raw)
