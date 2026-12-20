"""
Unit tests for cascading conditional imputation (native pd.NA vs. Not Applicable,
plus optional string missing_label mode).

Run from data_validation_master/:
    ../venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from validator.imputation import apply_conditional_imputation
from validator.rules import ConditionalImputationConfig


SCHEMA_PATH = ROOT / "validation_schema_labels.yaml"


def _load_schema_imputation_config() -> ConditionalImputationConfig:
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return ConditionalImputationConfig(**raw["conditional_imputation"])


def _to_comparable(series: pd.Series) -> list:
    """Convert pd.NA / None / NaN to a sentinel '<NA>' for clean assertEqual checks."""
    return ["<NA>" if pd.isna(v) else v for v in series.tolist()]


class TestConditionalImputation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = _load_schema_imputation_config()

    def test_schema_uses_native_pd_na(self) -> None:
        self.assertIsNone(self.config.missing_label)
        self.assertEqual(self.config.not_applicable_label, "Not Applicable")

    def test_identification_another_id(self) -> None:
        df = pd.DataFrame(
            {
                "identity_document_type": [
                    "Other ID Document",
                    "Other ID Document",
                    "Citizenship ID",
                    "Identity Card",
                    pd.NA,
                    "Citizenship ID",
                ],
                "another_id": [
                    "Pasaporte",
                    pd.NA,
                    pd.NA,
                    "",
                    pd.NA,
                    "Manual Override",  # valid recorded value preserved (Condition 1)
                ],
            }
        )
        out, _ = apply_conditional_imputation(df, self.config)
        self.assertEqual(
            _to_comparable(out["another_id"]),
            [
                "Pasaporte",
                "<NA>",
                "Not Applicable",
                "Not Applicable",
                "<NA>",
                "Manual Override",
            ],
        )
        self.assertTrue(pd.isna(out.loc[1, "another_id"]))
        self.assertTrue(pd.isna(out.loc[4, "another_id"]))

    def test_birthplace_hierarchy(self) -> None:
        df = pd.DataFrame(
            {
                "country_birth": ["Colombia", "Colombia", "Venezuela", pd.NA],
                "birth_department": ["Antioquia", pd.NA, pd.NA, pd.NA],
                "municipality_birth": ["Medellín", pd.NA, pd.NA, pd.NA],
            }
        )
        out, _ = apply_conditional_imputation(df, self.config)
        self.assertEqual(
            _to_comparable(out["birth_department"]),
            ["Antioquia", "<NA>", "Not Applicable", "<NA>"],
        )
        self.assertEqual(
            _to_comparable(out["municipality_birth"]),
            ["Medellín", "<NA>", "Not Applicable", "<NA>"],
        )

    def test_residence_hierarchy_full_cascade(self) -> None:
        df = pd.DataFrame(
            {
                "country_residence": [
                    "Colombia",    # 0: Medellín, valid commune & neighborhood
                    "Colombia",    # 1: Medellín, missing commune & neighborhood
                    "Colombia",    # 2: Bello (AMVA, not Medellín)
                    "Colombia",    # 3: Corregimiento de Santa Elena (AMVA, not Medellín)
                    "Colombia",    # 4: Fuera del Valle de Aburrá (blank another_municipality_res)
                    "Colombia",    # 5: Valle de Aburrá sin especificar (not in AMVA list)
                    "Colombia",    # 6: Antioquia, missing municipality -> propagates pd.NA
                    "Colombia",    # 7: Valle del Cauca (not Antioquia) -> Not Applicable below dept
                    "Colombia",    # 8: Missing department -> propagates pd.NA below dept
                    "Venezuela",   # 9: Foreign -> Not Applicable for all Colombian residence fields
                    pd.NA,         # 10: Missing country -> propagates pd.NA everywhere
                ],
                "department_residence": [
                    "Antioquia",
                    "Antioquia",
                    "Antioquia",
                    "Antioquia",
                    "Antioquia",
                    "Antioquia",
                    "Antioquia",
                    "Valle del Cauca",
                    pd.NA,
                    pd.NA,
                    pd.NA,
                ],
                "municipality_residence": [
                    "Medellín",
                    "Medellín",
                    "Bello",
                    "Corregimiento de Santa Elena",
                    "Residencia fuera del Valle de Aburrá",
                    "Valle de Aburrá sin especificar",
                    pd.NA,
                    pd.NA,
                    pd.NA,
                    pd.NA,
                    pd.NA,
                ],
                "another_municipality_res": [pd.NA] * 11,
                "neighborhood_residence": ["Robledo"] + [pd.NA] * 10,
                "commune_residence": ["Robledo"] + [pd.NA] * 10,
                "area_residence": ["Urban"] + [pd.NA] * 10,
                "healthcare_system": ["Contributory Scheme"] + [pd.NA] * 10,
            }
        )
        out, _ = apply_conditional_imputation(df, self.config)

        # department_residence
        self.assertTrue(pd.isna(out.loc[8, "department_residence"]))
        self.assertEqual(out.loc[9, "department_residence"], "Not Applicable")
        self.assertTrue(pd.isna(out.loc[10, "department_residence"]))

        # municipality_residence
        self.assertTrue(pd.isna(out.loc[6, "municipality_residence"]))
        self.assertEqual(out.loc[7, "municipality_residence"], "Not Applicable")
        self.assertTrue(pd.isna(out.loc[8, "municipality_residence"]))
        self.assertEqual(out.loc[9, "municipality_residence"], "Not Applicable")
        self.assertTrue(pd.isna(out.loc[10, "municipality_residence"]))

        # another_municipality_res
        self.assertEqual(
            _to_comparable(out["another_municipality_res"]),
            [
                "Not Applicable",  # 0 Medellín
                "Not Applicable",  # 1 Medellín
                "Not Applicable",  # 2 Bello
                "Not Applicable",  # 3 Corregimiento
                "<NA>",            # 4 Fuera del Valle de Aburrá (blank -> pd.NA)
                "Not Applicable",  # 5 Valle de Aburrá sin especificar
                "<NA>",            # 6 municipality pd.NA -> propagates
                "Not Applicable",  # 7 Valle del Cauca
                "<NA>",            # 8 department pd.NA -> propagates
                "Not Applicable",  # 9 Venezuela
                "<NA>",            # 10 country pd.NA -> propagates
            ],
        )

        # neighborhood_residence
        self.assertEqual(
            _to_comparable(out["neighborhood_residence"]),
            [
                "Robledo",         # 0 valid preserved
                "<NA>",            # 1 Medellín blank -> pd.NA
                "<NA>",            # 2 Bello (AMVA) blank -> pd.NA
                "<NA>",            # 3 Corregimiento de Santa Elena (AMVA) blank -> pd.NA
                "Not Applicable",  # 4 Fuera del Valle de Aburrá
                "Not Applicable",  # 5 Valle de Aburrá sin especificar
                "<NA>",            # 6 municipality pd.NA
                "Not Applicable",  # 7 Valle del Cauca
                "<NA>",            # 8 department pd.NA
                "Not Applicable",  # 9 Venezuela
                "<NA>",            # 10 country pd.NA
            ],
        )

        # commune_residence
        self.assertEqual(
            _to_comparable(out["commune_residence"]),
            [
                "Robledo",         # 0 valid preserved
                "<NA>",            # 1 Medellín blank -> pd.NA
                "Not Applicable",  # 2 Bello
                "Not Applicable",  # 3 Corregimiento
                "Not Applicable",  # 4 Fuera del Valle de Aburrá
                "Not Applicable",  # 5 Valle de Aburrá sin especificar
                "<NA>",            # 6 municipality pd.NA
                "Not Applicable",  # 7 Valle del Cauca
                "<NA>",            # 8 department pd.NA
                "Not Applicable",  # 9 Venezuela
                "<NA>",            # 10 country pd.NA
            ],
        )

        # area_residence & healthcare_system (only depend on country_residence == Colombia)
        for col in ("area_residence", "healthcare_system"):
            self.assertTrue(pd.isna(out.loc[1, col]))
            self.assertTrue(pd.isna(out.loc[7, col]))
            self.assertEqual(out.loc[9, col], "Not Applicable")
            self.assertTrue(pd.isna(out.loc[10, col]))

    def test_clinical_logic_and_dtype_formatting(self) -> None:
        df = pd.DataFrame(
            {
                "diagnostic_residency": ["Yes", "No", pd.NA, "Yes"],
                "diagnostic_site": ["Medellin", pd.NA, pd.NA, "Bello"],
                "insulin_therapy": ["Yes", "Yes", "No", pd.NA],
                "insulin_types/0": ["Yes", pd.NA, pd.NA, pd.NA],
                "insulin_types/11": ["Yes", "No", pd.NA, pd.NA],
                "another_insulin": [pd.NA, pd.NA, pd.NA, pd.NA],
                "autoantibodies": ["Positive", "Positive", "Negative", pd.NA],
                "year_positive_ab_lab": ["2020", pd.NA, pd.NA, pd.NA],
                "time_positive": pd.Series([14, pd.NA, pd.NA, pd.NA], dtype="Int64"),
                "time_diagnosis": pd.Series([5, pd.NA, 10, pd.NA], dtype="Int64"),
                "death": ["Yes", "Yes", "No", pd.NA],
                "death_date": pd.to_datetime(["2023-05-10", pd.NaT, pd.NaT, pd.NaT]),
                "observations": ["note 1", pd.NA, "", "note 2"],
            }
        )
        out, _ = apply_conditional_imputation(df, self.config)

        # Non-conditional numeric Int64 column keeps Int64 dtype with native pd.NA
        self.assertEqual(str(out["time_diagnosis"].dtype), "Int64")

        # diagnostic_site
        self.assertEqual(
            _to_comparable(out["diagnostic_site"]),
            ["Medellin", "<NA>", "<NA>", "Bello"],
        )

        # insulin_types/*
        self.assertEqual(
            _to_comparable(out["insulin_types/0"]),
            ["Yes", "<NA>", "Not Applicable", "<NA>"],
        )
        self.assertEqual(
            _to_comparable(out["insulin_types/11"]),
            ["Yes", "No", "Not Applicable", "<NA>"],
        )

        # another_insulin (cascades from insulin_therapy & insulin_types/11)
        self.assertEqual(
            _to_comparable(out["another_insulin"]),
            ["<NA>", "Not Applicable", "Not Applicable", "<NA>"],
        )

        # autoantibodies -> year_positive_ab_lab & time_positive
        self.assertEqual(
            _to_comparable(out["year_positive_ab_lab"]),
            ["2020", "<NA>", "Not Applicable", "<NA>"],
        )
        self.assertEqual(
            _to_comparable(out["time_positive"]),
            [14, "<NA>", "Not Applicable", "<NA>"],
        )

        # death -> death_date (formatted cleanly as YYYY-MM-DD without time part)
        self.assertEqual(
            _to_comparable(out["death_date"]),
            ["2023-05-10", "<NA>", "Not Applicable", "<NA>"],
        )

        # observations cleanup restores "" instead of pd.NA
        self.assertEqual(
            out["observations"].tolist(),
            ["note 1", "", "", "note 2"],
        )

    def test_another_insulin_missing_checkbox_propagates(self) -> None:
        df = pd.DataFrame(
            {
                "insulin_therapy": ["Yes"],
                "insulin_types/11": [pd.NA],
                "another_insulin": [pd.NA],
            }
        )
        out, _ = apply_conditional_imputation(df, self.config)
        self.assertTrue(pd.isna(out.loc[0, "insulin_types/11"]))
        self.assertTrue(pd.isna(out.loc[0, "another_insulin"]))

    def test_optional_string_missing_label_mode(self) -> None:
        cfg_str = self.config.model_copy(update={"missing_label": "Missing"})
        df = pd.DataFrame(
            {
                "country_birth": ["Colombia", "Venezuela", pd.NA],
                "birth_department": [pd.NA, pd.NA, pd.NA],
                "observations": [pd.NA, "ok", ""],
            }
        )
        out, _ = apply_conditional_imputation(df, cfg_str)
        self.assertEqual(
            out["birth_department"].tolist(),
            ["Missing", "Not Applicable", "Missing"],
        )
        self.assertEqual(out["observations"].tolist(), ["", "ok", ""])


if __name__ == "__main__":
    unittest.main()
