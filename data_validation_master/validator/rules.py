"""
rules.py
Pydantic v2 models that parse and validate validation_schema_v2.yaml.

Key changes vs previous version:
  - Added `map_values` field (dict) — used by the new map_values transform
  - `encoding_map` and `label_map` kept as documentation-only fields
  - `yn_translate_map`, `month_translation_map` are inline map_values dicts
  - Validators warn loudly on common configuration mistakes

If the YAML has a structural error, Pydantic raises here before
any data is touched.
"""

from __future__ import annotations
from typing import Any, Literal, Optional
from pydantic import BaseModel, model_validator


# ---------------------------------------------------------------------------
# Variable-level rule
# ---------------------------------------------------------------------------

class VariableRule(BaseModel):

    # ── Identity ─────────────────────────────────────────────────────────────
    label:               Optional[str]   = None  # snake_case output column name
    note:                Optional[str]   = None  # human documentation

    # ── Type & nullability ────────────────────────────────────────────────────
    dtype:               Literal[
                             "int", "float", "string",
                             "categorical", "dichotomous", "date",
                         ]
    nullable:            bool            = True

    # ── Value constraints ─────────────────────────────────────────────────────
    allowed:             Optional[list]  = None  # explicit allowed value list
    min:                 Optional[float] = None  # numeric lower bound (inclusive)
    max:                 Optional[float] = None  # numeric upper bound (inclusive)
    max_length:          Optional[int]   = None  # string max character length
    pattern:             Optional[str]   = None  # regex (uses `regex` lib for \p{L})

    # ── Sentinel / special values ─────────────────────────────────────────────
    special_null_values: list            = []    # these values → pd.NA silently
    negative_action:     Optional[str]   = None  # "null" → negatives → pd.NA

    # ── Value mapping (string → string or string → int) ───────────────────────
    # map_values: used by the `map_values` transform step.
    # Values NOT in the map pass through unchanged.
    # Example: {"si": "Yes", "sí": "Yes", "no": "No"}
    map_values:          Optional[dict]  = None

    # ── Encoding (text → int, used by `encode` transform) ─────────────────────
    encoding:            Optional[dict]  = None  # canonical text → int code
    encoding_map:        Optional[dict]  = None  # doc only (int → display text)
    label_map:           Optional[dict]  = None  # alias for encoding_map

    # ── Coerce (text → text or text → int, used by `coerce` transform) ────────
    coerce:              Optional[dict]  = None

    # ── Fuzzy matching ────────────────────────────────────────────────────────
    fuzzy_match:         bool            = False
    threshold:           int             = 88
    canonical:           list[str]       = []

    # ── Transformations ───────────────────────────────────────────────────────
    transformations:     list[str]       = []

    # ── Date handling ─────────────────────────────────────────────────────────
    raw_format:          Optional[str]   = None  # strptime format of raw date
    raw_dtype:           Optional[str]   = None  # e.g. "date_string"
    output_format:       Optional[str]   = None  # strftime format for output

    # ── Deduplication ─────────────────────────────────────────────────────────
    dedup_key:           bool            = False
    dedup_normalize:     bool            = False  # generates <label>_key column

    # ── Error handling ────────────────────────────────────────────────────────
    invalid_action:      Literal["flag", "drop", "raise"] = "flag"

    # allow extra fields from YAML anchors without crashing
    model_config = {"extra": "allow"}

    # ── Validators ───────────────────────────────────────────────────────────

    @model_validator(mode="after")
    def check_fuzzy_needs_canonical(self) -> "VariableRule":
        if self.fuzzy_match and not self.canonical:
            raise ValueError(
                f"Variable '{self.label}': fuzzy_match=true "
                f"but canonical list is empty."
            )
        return self

    @model_validator(mode="after")
    def check_special_null_needs_nullable(self) -> "VariableRule":
        if self.special_null_values and not self.nullable:
            raise ValueError(
                f"Variable '{self.label}': has special_null_values "
                f"but nullable=false. Set nullable=true."
            )
        return self

    @model_validator(mode="after")
    def check_encode_needs_encoding(self) -> "VariableRule":
        if "encode" in self.transformations and self.encoding is None:
            raise ValueError(
                f"Variable '{self.label}': uses 'encode' transform "
                f"but no 'encoding' map is defined."
            )
        return self

    @model_validator(mode="after")
    def check_map_values_needs_dict(self) -> "VariableRule":
        if "map_values" in self.transformations and self.map_values is None:
            raise ValueError(
                f"Variable '{self.label}': uses 'map_values' transform "
                f"but no 'map_values' dict is defined."
            )
        return self

    @model_validator(mode="after")
    def check_coerce_needs_dict(self) -> "VariableRule":
        if "coerce" in self.transformations and self.coerce is None:
            raise ValueError(
                f"Variable '{self.label}': uses 'coerce' transform "
                f"but no 'coerce' dict is defined."
            )
        return self


# ---------------------------------------------------------------------------
# Global config
# ---------------------------------------------------------------------------

class GlobalConfig(BaseModel):
    null_strings:   list[str] = []
    invalid_action: str       = "flag"

    model_config = {"extra": "allow"}

# ---------------------------------------------------------------------------
# Output variables
# ---------------------------------------------------------------------------
class OutputConfig(BaseModel):
    keep_columns: list[str] = []
    drop_columns: list[str] = []

    model_config = {"extra": "allow"}


# ---------------------------------------------------------------------------
# Conditional imputation (cascading Missing vs Not Applicable)
# ---------------------------------------------------------------------------

class ConditionClause(BaseModel):
    """
    A single parent-column predicate evaluated as part of a conditional rule.
    Exactly one of `equals` or `in_values` (a literal list or a reference to a
    named set under `conditional_imputation.sets`) must be specified.
    """
    column:    str
    equals:    Optional[Any] = None
    in_values: Optional[list[Any] | str] = None

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def check_operator(self) -> "ConditionClause":
        if self.equals is None and self.in_values is None:
            raise ValueError(
                f"ConditionClause on column '{self.column}': "
                f"must specify either 'equals' or 'in_values'."
            )
        if self.equals is not None and self.in_values is not None:
            raise ValueError(
                f"ConditionClause on column '{self.column}': "
                f"cannot specify both 'equals' and 'in_values'."
            )
        return self


class ConditionalRule(BaseModel):
    """
    Defines one step in the cascading conditional imputation pipeline.
    Targets either an explicit list of `targets` or all columns matching
    `target_prefix` (e.g. "insulin_types/").
    All clauses in `when` are combined with logical AND; their `column`
    names automatically act as the parent variables for missingness
    propagation (plus any additional `parents` explicitly listed).
    """
    name:          Optional[str] = None
    targets:       list[str]     = []
    target_prefix: Optional[str] = None
    parents:       list[str]     = []
    when:          list[ConditionClause]

    model_config = {"extra": "allow"}

    @model_validator(mode="after")
    def check_targets_specified(self) -> "ConditionalRule":
        if not self.targets and not self.target_prefix:
            raise ValueError(
                f"ConditionalRule '{self.name or 'unnamed'}': "
                f"must specify 'targets' or 'target_prefix'."
            )
        if not self.when:
            raise ValueError(
                f"ConditionalRule '{self.name or 'unnamed'}': "
                f"'when' must contain at least one condition clause."
            )
        return self


class ConditionalImputationConfig(BaseModel):
    """
    Top-level configuration for cascading Missing (pd.NA or label) / Not Applicable imputation.
    Set `missing_label: null` to keep native pd.NA for true missing values (recommended for
    Python/R analysis), or set a string like `"Missing"` to materialize a literal tag.
    """
    enabled:               bool                 = True
    missing_label:         Optional[str]        = None
    not_applicable_label:  str                  = "Not Applicable"
    fill_all_missing:      bool                 = True
    sets:                  dict[str, list[Any]] = {}
    rules:                 list[ConditionalRule] = []
    restore_empty_columns: list[str]            = []

    model_config = {"extra": "allow"}


# ---------------------------------------------------------------------------
# Cross-column coherence checks (read-only audit flags)
# ---------------------------------------------------------------------------

class ChronologyRule(BaseModel):
    """Asserts that `col` (year or date's year) is >= `gte` (year or date's year)."""
    col:      str
    gte:      str
    severity: Literal["error", "warning"] = "error"

    model_config = {"extra": "allow"}


class CrossColumnChecksConfig(BaseModel):
    """
    Read-only cross-column quality checks logged to audit_log.csv.
    Never mutates cleaned_db.csv.
    """
    enabled:                     bool                 = True
    chronology_gte:              list[ChronologyRule] = []
    check_skip_logic_violations: bool                 = True
    check_name_surname_overlap:  bool                 = True
    first_name_col:              str                  = "first_name"
    last_name_col:               str                  = "last_name"

    model_config = {"extra": "allow"}


# ---------------------------------------------------------------------------
# Top-level schema
# ---------------------------------------------------------------------------

class ValidationSchema(BaseModel):
    global_config:          GlobalConfig
    variables:              dict[str, VariableRule]
    output:                 OutputConfig = OutputConfig()
    conditional_imputation: Optional[ConditionalImputationConfig] = None
    cross_column_checks:    Optional[CrossColumnChecksConfig]     = None

    model_config = {"extra": "allow"}
