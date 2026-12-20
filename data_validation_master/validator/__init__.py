"""
validator package — STEP-T1D Data Validation Master v2
=======================================================
Supports validation_schema_v2.yaml with:
  - map_values transform  (Spanish → English translation)
  - fuzzy + encode pipeline for institution
  - binary_indicator anchor for dichotomous 0/1/null columns
  - year_base / time_base anchors for date and duration variables

Quick start:
    from validator.validator import DataValidator

    v = DataValidator(
        data_path   = "data/raw.csv",
        schema_path = "validation_schema_v2.yaml",
    )
    v.validate().report().save()
"""

from .validator       import DataValidator
from .audit           import AuditLog, Reason
from .cross_checks    import run_cross_column_checks
from .imputation      import apply_conditional_imputation
from .quality         import (
    build_capture_rules_map,
    build_flagged_rows_review,
    build_quality_report,
    build_quality_summary,
)
from .rules           import (
    ChronologyRule,
    ConditionClause,
    ConditionalImputationConfig,
    ConditionalRule,
    CrossColumnChecksConfig,
    GlobalConfig,
    ValidationSchema,
    VariableRule,
)
from .transformations import TRANSFORMATIONS, apply_map_values, standardize_episode_dates

__all__ = [
    "DataValidator",
    "AuditLog",
    "Reason",
    "ValidationSchema",
    "VariableRule",
    "GlobalConfig",
    "ConditionalImputationConfig",
    "ConditionalRule",
    "ConditionClause",
    "CrossColumnChecksConfig",
    "ChronologyRule",
    "apply_conditional_imputation",
    "run_cross_column_checks",
    "build_capture_rules_map",
    "build_flagged_rows_review",
    "build_quality_report",
    "build_quality_summary",
    "TRANSFORMATIONS",
    "apply_map_values",
    "standardize_episode_dates",
]
