"""
deduplicator package — STEP-T1D Duplicates Identification & Consolidation Master
================================================================================
Implements Pasos 7–13 of the STEP-T1D data preparation workflow:
  - Hierarchical 3-anchor duplicate classification (ID, Name, Birth Year)
  - Undirected graph connected components (Union-Find -> `grupo_paciente_id`)
  - Rules R0–R5 clinical discrepancy resolution + Pre-vs-Post audit
  - Intra- and inter-institutional collapse to 1 unique patient = 1 row
  - Opt-in Paso 13 proxy imputation & derived age variables

Quick start:
    from deduplicator import PatientDeduplicator

    d = PatientDeduplicator("data_validation_master/outputs/cleaned_db.csv")
    d.run().report().save()
"""

from .collapse import collapse_intrainstitutional, consolidate_unique_patients
from .config import DeduplicationConfig, ProxyImputationConfig, load_deduplication_config
from .consensus import compute_fecha_max_episode, extract_max_episode_date, resolve_group_discrepancies
from .graph import assign_patient_groups
from .matching import (
    ALERT_ID_ONLY,
    ALERT_NAME_ONLY,
    MANUAL_REVIEW_ALERT_TYPES,
    MATCH_EXACT,
    MATCH_ID_DOB_ONLY,
    MATCH_ID_NAME_DIFF_DOB,
    MATCH_NAME_DOB_ONLY,
    MATCH_UNIQUE,
    VALID_LINK_MATCH_TYPES,
    classify_duplicates_and_widen,
    normalize_name_key,
)
from .pipeline import PatientDeduplicator
from .proxies import apply_proxy_imputation

__all__ = [
    "PatientDeduplicator",
    "DeduplicationConfig",
    "ProxyImputationConfig",
    "load_deduplication_config",
    "classify_duplicates_and_widen",
    "assign_patient_groups",
    "resolve_group_discrepancies",
    "collapse_intrainstitutional",
    "consolidate_unique_patients",
    "apply_proxy_imputation",
    "compute_fecha_max_episode",
    "extract_max_episode_date",
    "normalize_name_key",
    "MATCH_EXACT",
    "MATCH_ID_NAME_DIFF_DOB",
    "MATCH_ID_DOB_ONLY",
    "MATCH_NAME_DOB_ONLY",
    "ALERT_ID_ONLY",
    "ALERT_NAME_ONLY",
    "MATCH_UNIQUE",
    "VALID_LINK_MATCH_TYPES",
    "MANUAL_REVIEW_ALERT_TYPES",
]
