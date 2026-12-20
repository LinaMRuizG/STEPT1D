"""
Unit tests for:
  1. standardize_episode_dates (Passo 9.1 port + collapse_spaces_date fix)
  2. run_cross_column_checks (chronology, skip-logic violations, name overlap)
  3. build_quality_report & build_quality_summary (Pasos 2, 4 & 6)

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

from validator.audit import AuditLog, Reason
from validator.cross_checks import run_cross_column_checks
from validator.imputation import apply_conditional_imputation
from validator.quality import build_quality_report, build_quality_summary
from validator.rules import (
    ConditionalImputationConfig,
    CrossColumnChecksConfig,
    GlobalConfig,
    OutputConfig,
    ValidationSchema,
    VariableRule,
)
from validator.transformations import TRANSFORMATIONS, standardize_episode_dates

SCHEMA_PATH = ROOT / "validation_schema_labels.yaml"


class TestStandardizeEpisodeDates(unittest.TestCase):
    def test_registry_fix(self) -> None:
        self.assertIs(TRANSFORMATIONS["standardize_episode_dates"], standardize_episode_dates)
        self.assertEqual(TRANSFORMATIONS["collapse_spaces_date"].__name__, "collapse_spaces_date")

    def test_mechanical_fixes(self) -> None:
        raw = pd.Series(
            [
                "01/2017, 11/2024.",
                ", 06/2025, 07/2025,",
                "07/2018; 12/2021;",
                "07/2025, , 02/2026",
                "06/2023 07/2023, 04/2024",
                "5/2015, 9/2015, 11/2015",
                "12,2024",
                "03/2019,04/2019",
                "ene14",
                "oct-13",
                "may-17, abr-22",
                "04/18, *05/19*|",
                "09/2025, 10/202512/2025, 01/2026",
                "10/202511/202512/2025",
                pd.NA,
                "",
            ]
        )
        out = standardize_episode_dates(raw)
        expected = [
            "01/2017, 11/2024",
            "06/2025, 07/2025",
            "07/2018, 12/2021",
            "07/2025, 02/2026",
            "06/2023, 07/2023, 04/2024",
            "05/2015, 09/2015, 11/2015",
            "12/2024",
            "03/2019, 04/2019",
            "01/2014",
            "10/2013",
            "05/2017, 04/2022",
            "04/2018, 05/2019",
            "09/2025, 10/2025, 12/2025, 01/2026",
            "10/2025, 11/2025, 12/2025",
            "<NA>",
            "<NA>",
        ]
        got = ["<NA>" if pd.isna(v) else v for v in out.tolist()]
        self.assertEqual(got, expected)

    def test_preserves_true_typos_for_audit(self) -> None:
        raw = pd.Series(
            [
                "04/202",            # truncated year
                "04/20263",          # 5-digit year
                "07/20216",          # 5-digit year
                "15/03/2018",        # DD/MM/YYYY
            ]
        )
        out = standardize_episode_dates(raw).tolist()
        self.assertEqual(out, ["04/202", "04/20263", "07/20216", "15/03/2018"])


class TestCrossColumnChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        cls.cond_cfg = ConditionalImputationConfig(**raw["conditional_imputation"])
        cls.cross_cfg = CrossColumnChecksConfig(**raw["cross_column_checks"])

    def test_chronology_skip_logic_and_overlap_read_only(self) -> None:
        df = pd.DataFrame(
            {
                "first_name": ["Juan Pablo", "Miguel Ángel", "Ana"],
                "last_name": ["Pablo Perez", "Angel Gomez", "Lopez"],
                "birthdate_year": ["2021", "2000", "2010"],
                "year_diagnosis": ["2013", "2015", "2018"],
                "year_symptoms": ["2014", "2016", "2018"],
                "year_insulin": ["2013", "2014", "2018"],
                "death": ["No", "Yes", "No"],
                "death_date": ["2022-01-01", "1995-05-01", "Not Applicable"],
            }
        )
        original_snapshot = df.copy()
        audit = AuditLog()

        n = run_cross_column_checks(df, self.cross_cfg, audit, self.cond_cfg)
        self.assertGreater(n, 0)

        # Must NEVER mutate df
        pd.testing.assert_frame_equal(df, original_snapshot)

        reasons = audit.to_dataframe()["reason"].value_counts().to_dict()
        # Chronology:
        #   row 0: year_diagnosis (2013 < 2021), year_symptoms (2014 < 2021),
        #          year_insulin (2013 < 2021), year_diagnosis < year_symptoms (2013 < 2014)
        #   row 1: death_date (1995 < 2000), year_diagnosis < year_symptoms (2015 < 2016),
        #          year_insulin < year_diagnosis (2014 < 2015)
        self.assertEqual(reasons.get(Reason.CHRONOLOGY_INCONSISTENCY), 7)
        # Skip-logic: row 0 has death="No" yet death_date="2022-01-01"
        self.assertEqual(reasons.get(Reason.SKIP_LOGIC_VIOLATION), 1)
        # Name overlap: row 0 ("Pablo"=="Pablo") and row 1 ("Ángel"=="Angel", accent-insensitive)
        self.assertEqual(reasons.get(Reason.NAME_SURNAME_OVERLAP), 2)


class TestQualityReports(unittest.TestCase):
    def test_quality_report_and_summary_accounting(self) -> None:
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        cond_cfg = ConditionalImputationConfig(**raw["conditional_imputation"])

        schema = ValidationSchema(
            global_config=GlobalConfig(),
            variables={
                "col_id": VariableRule(label="identity_document_type", dtype="string"),
                "col_other": VariableRule(label="another_id", dtype="string"),
                "col_age": VariableRule(label="age", dtype="int"),
                "col_obs": VariableRule(label="observations", dtype="string"),
            },
            output=OutputConfig(
                keep_columns=["identity_document_type", "another_id", "age", "observations"]
            ),
            conditional_imputation=cond_cfg,
        )

        df = pd.DataFrame(
            {
                "identity_document_type": ["Citizenship ID", "Other ID Document", pd.NA, "Other ID Document"],
                "another_id": [pd.NA, "Pasaporte", pd.NA, pd.NA],
                "age": pd.Series([25, 30, 18, pd.NA], dtype="Int64"),
                "observations": ["ok", pd.NA, "", "note"],
            }
        )
        df_imp, _ = apply_conditional_imputation(df, cond_cfg)

        audit = AuditLog()
        audit.log(col="age", index=0, raw_value=127, reason=Reason.ABOVE_MAX)

        cols = schema.output.keep_columns
        qrep = build_quality_report(df_imp, cols, schema, audit)
        qsum = build_quality_summary(df_imp, cols, schema, qrep, audit)

        # Exact column order preserved
        self.assertEqual(qrep["variable"].tolist(), cols)

        # Capture rules auto-generated from YAML
        rules_by_var = dict(zip(qrep["variable"], qrep["regla_captura"]))
        self.assertEqual(rules_by_var["identity_document_type"], "Obligatoria")
        self.assertEqual(
            rules_by_var["another_id"],
            "Condicionada a identity_document_type == 'Other ID Document'",
        )
        self.assertEqual(rules_by_var["observations"], "Opcional / Texto libre")

        # Mathematical identity: validos + missing_real + not_applicable + opcional_vacio == total_registros
        for _, row in qrep.iterrows():
            total = row["validos"] + row["missing_real"] + row["not_applicable"] + row["opcional_vacio"]
            self.assertEqual(total, row["total_registros"])

        # another_id: 1 valid ("Pasaporte"), 2 missing_real (rows 2 & 3), 1 Not Applicable (row 0)
        row_aid = qrep[qrep["variable"] == "another_id"].iloc[0]
        self.assertEqual(row_aid["validos"], 1)
        self.assertEqual(row_aid["missing_real"], 2)
        self.assertEqual(row_aid["not_applicable"], 1)
        self.assertAlmostEqual(row_aid["pct_missing_real"], 50.0)
        self.assertAlmostEqual(row_aid["pct_missing_aplicables"], 66.67)

        # Global summary metrics
        metrics = dict(zip(qsum["metric"], qsum["value"]))
        self.assertEqual(metrics["total_rows"], 4)
        self.assertEqual(metrics["total_columns"], 4)
        # Rows 0 and 1 have 0 missing_real (row 0 has Not Applicable; row 1 has optional empty observations)
        self.assertEqual(metrics["complete_rows_applicable"], 2)
        self.assertEqual(metrics["pct_complete_rows_applicable"], 50.0)
        self.assertEqual(metrics["total_audit_events"], 1)


if __name__ == "__main__":
    unittest.main()
