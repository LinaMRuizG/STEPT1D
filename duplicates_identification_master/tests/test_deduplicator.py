"""
Unit tests for `deduplicator` (Pasos 7–13: hierarchical matching, transitive
Union-Find graph linkage, R0–R5 consensus, Pre-vs-Post audit, intra/inter
collapse, binary capture matrix, and opt-in Paso 13 proxy imputation).

Run from repo root:
    ./venv/bin/python -m unittest discover -s duplicates_identification_master/tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deduplicator import (
    ALERT_ID_ONLY,
    ALERT_NAME_ONLY,
    MATCH_EXACT,
    MATCH_ID_DOB_ONLY,
    MATCH_ID_NAME_DIFF_DOB,
    MATCH_NAME_DOB_ONLY,
    MATCH_UNIQUE,
    PatientDeduplicator,
)


def _build_synthetic_cohort() -> pd.DataFrame:
    """
    Construct a synthetic 10-row cohort exercising every single Paso 7–13 path:
      - Rows 0, 1, 2: Same patient across 2 hospitals + 1 intra-hospital repeat:
          * Row 0 (Clinica Noel): Identity Card, ID 1001, "Juan Pablo" / "Perez", DOB 2005, older episode, comp_renal=No, year_diagnosis=2016
          * Row 1 (Hospital Pablo Tobon Uribe): Citizenship ID (higher R0 priority!), ID 1001, "Juan Pablo" / "Pablo Perez" (overlap!), DOB 2005, newer episode 08/2025, comp_renal=Yes, municipality=Envigado, year_diagnosis=2015, autoantibodies=Positive
          * Row 2 (Hospital Pablo Tobon Uribe, intra-institutional repeat): longer year_episode string -> must win Paso 11!
      - Rows 3, 4: ID + Name match with typo in Birth Year (2001 vs 2021) -> auto-linked, R3 picks min year 2001!
      - Rows 5, 6: Possible ID Typo (same ID 9999, DIFFERENT name AND DIFFERENT DOB) -> manual alert, MUST STAY UNLINKED (2 UNIQUEs)!
      - Rows 7, 8: Homonym (same name "Carlos Ruiz", DIFFERENT ID AND DIFFERENT DOB) -> manual alert, MUST STAY UNLINKED (2 UNIQUEs)!
      - Row 9: Unique patient with missing residence & missing year_diagnosis -> tests opt-in Paso 13 proxies!
    """
    return pd.DataFrame(
        {
            "institution": [
                "Clinica Noel",
                "Hospital Pablo Tobon Uribe",
                "Hospital Pablo Tobon Uribe",
                "Neurum",
                "Metrosalud",
                "Clid",
                "Clinica ABC",
                "Hospital General de Medellin",
                "Hospital Manuel Uribe Angel",
                "Hospital Universitario San Vicente Fundacion",
            ],
            "first_name": [
                "Juan Pablo",
                "Juan Pablo",
                "Juan Pablo",
                "Ana Maria",
                "Ana Maria",
                "Pedro",
                "Laura",
                "Carlos",
                "Carlos",
                "Sofia",
            ],
            "last_name": [
                "Perez",
                "Pablo Perez",
                "Perez",
                "Gomez",
                "Gomez",
                "Diaz",
                "Mora",
                "Ruiz",
                "Ruiz",
                "Zapata",
            ],
            "identity_document_type": [
                "Identity Card",
                "Citizenship ID",
                "Identity Card",
                "Citizenship ID",
                "Citizenship ID",
                "Citizenship ID",
                "Citizenship ID",
                "Citizenship ID",
                "Identity Card",
                "Citizenship ID",
            ],
            "id_number": [
                "1001", "1001", "1001",
                "2002", "2002",
                "9999", "9999",
                "3001", "3002",
                "4004",
            ],
            "sex": ["Male", "Male", "Male", "Female", "Female", "Male", "Female", "Male", "Male", "Female"],
            "country_birth": ["Colombia"] * 9 + ["Colombia"],
            "birth_department": ["Antioquia"] * 9 + ["Antioquia"],
            "municipality_birth": ["Medellín"] * 9 + ["Bello"],
            "birthdate_year": ["2005", "2005", "2005", "2001", "2021", "1990", "2008", "1985", "2012", "2000"],
            "birthdate_month": ["May", "March", "May", "June", "June", "April", "July", "August", "January", "October"],
            "country_residence": ["Colombia"] * 9 + [pd.NA],
            "department_residence": ["Antioquia"] * 9 + [pd.NA],
            "municipality_residence": ["Medellín", "Envigado", "Medellín", "Bello", "Bello", "Medellín", "Medellín", "Medellín", "Medellín", pd.NA],
            "healthcare_system": ["Subsidized Scheme", "Contributory Scheme", "Subsidized Scheme"] + ["Contributory Scheme"] * 7,
            "diagnostic_codes/1": ["No", "Yes", "No"] + ["No"] * 7,
            "hospital_diagnosis": ["No", "Yes", "No"] + ["No"] * 7,
            "insulin_therapy": ["Yes"] * 10,
            "insulin_types/0": ["No", "Yes", "No"] + ["No"] * 7,
            "insulin_pump": ["No"] * 10,
            "autoantibodies": ["Negative", "Positive", pd.NA] + [pd.NA] * 7,
            "comp_renal": ["No", "Yes", "No"] + ["No"] * 7,
            "comp_eyes": ["No"] * 10,
            "comp_foot": ["No"] * 10,
            "dka_history": ["Yes", "No", "No"] + ["No"] * 7,
            "year_diagnosis": ["2016", "2015", "2016", "2010", "2012", "2005", "2018", "2000", "2019", pd.NA],
            "month_diagnosis": ["August", "February", "August", "May", "May", "January", "March", "April", "May", pd.NA],
            "year_symptoms": ["2015"] * 9 + ["2014"],
            "year_clinical_debut": [pd.NA] * 9 + ["2015"],
            "year_insulin": ["2015"] * 9 + ["2015"],
            "year_consultation": ["2017"] * 9 + ["2016"],
            "year_positive_ab_lab": [pd.NA, "2018", pd.NA] + [pd.NA] * 7,
            "death": ["No", "Yes", "No"] + ["No"] * 7,
            "death_date": ["Not Applicable", "2024-06-15", "Not Applicable"] + ["Not Applicable"] * 7,
            "year_episode": [
                "01/2020, 05/2020",
                "08/2025",
                "01/2021, 03/2022, 06/2023",  # longer than row 1 at same hospital
                "04/2022",
                "05/2023",
                "01/2022",
                "02/2023",
                "03/2021",
                "04/2022",
                "09/2024",
            ],
            "year_episode_dm": [
                "01/2020",
                "08/2025",
                "01/2021, 03/2022",
                "04/2022",
                "05/2023",
                "01/2022",
                "02/2023",
                "03/2021",
                "04/2022",
                "09/2024",
            ],
            "observations": [""] * 10,
            "researcher_name": ["Andrea Duque"] * 10,
        }
    )


class TestPatientDeduplicator(unittest.TestCase):
    def test_full_pipeline_pasos_7_to_12_and_save(self) -> None:
        df = _build_synthetic_cohort()
        d = PatientDeduplicator(df)
        d.run(apply_proxies=False)

        # Paso 7: check manual-review alerts (rows 5,6 = ID Typo; rows 7,8 = Homonym)
        alerts = d.get_manual_review_alerts()
        self.assertEqual(len(alerts), 4)
        self.assertEqual(set(alerts["duplicate_match_type"]), {ALERT_ID_ONLY, ALERT_NAME_ONLY})

        # Match categories on wide_df
        mtypes = d.wide_df["duplicate_match_type"].tolist()
        self.assertEqual(mtypes[0], MATCH_EXACT)
        self.assertEqual(mtypes[3], MATCH_ID_NAME_DIFF_DOB)
        self.assertEqual(mtypes[9], MATCH_UNIQUE)

        # Paso 8: 2 linked clusters (rows 0-2 and rows 3-4) + 5 isolated (4 alerts + 1 unique) = 7 unique patients
        consolidated = d.get_consolidated()
        self.assertEqual(len(consolidated), 7)

        # Paso 10: zero residual discrepancies inside GRP_* clusters
        self.assertEqual(int((d.residual_discrepancies["estado"] == "FAILED").sum()), 0)
        self.assertGreater(len(d.get_discrepancies_audit()), 0)

        # Paso 11: exact math check (10 initial - 1 intra dup at Pablo Tobon = 9 rows)
        self.assertEqual(len(d.get_intrainstitutional()), 9)
        self.assertTrue(d._paso11_stats["paso11_math_check_passed"])
        self.assertEqual(d._paso11_stats["paso11_residual_intra_dups"], 0)

        # Verify rules R0–R5 on Patient 1 (ID 1001, merged from Noel + Pablo Tobon)
        p1 = consolidated[consolidated["id_number"] == "1001"].iloc[0]
        # R0: Citizenship ID beats Identity Card; merged overlap "Pablo Perez" -> "Perez"
        self.assertEqual(p1["identity_document_type"], "Citizenship ID")
        self.assertEqual(p1["last_name"], "Perez")
        # R1: Positive prevalence ("Yes" > "No", "Positive" > "Negative")
        self.assertEqual(p1["comp_renal"], "Yes")
        self.assertEqual(p1["dka_history"], "Yes")
        self.assertEqual(p1["autoantibodies"], "Positive")
        self.assertEqual(p1["death"], "Yes")
        # R2: Temporal recency (Row 1 has 08/2025 > Row 2 06/2023 > Row 0 05/2020 -> Envigado & Contributory)
        self.assertEqual(p1["municipality_residence"], "Envigado")
        self.assertEqual(p1["healthcare_system"], "Contributory Scheme")
        # R3 & R4: Historical minimum year (2015) and earliest month (February / March)
        self.assertEqual(p1["year_diagnosis"], "2015")
        self.assertEqual(p1["month_diagnosis"], "February")
        self.assertEqual(p1["birthdate_month"], "March")
        # R5: Earliest death_date
        self.assertEqual(p1["death_date"], "2024-06-15")
        # Paso 11: Longest episode string at Pablo Tobon preserved
        self.assertEqual(p1["year_episode_pablo_tobon"], "01/2021, 03/2022, 06/2023")
        # Paso 12: Binary capture indicators (Noel=1 + Pablo Tobon=1 -> 2 sources, 2 meta-sources)
        self.assertEqual(p1["inst_noel"], 1)
        self.assertEqual(p1["inst_pablo_tobon"], 1)
        self.assertEqual(p1["total_fuentes_captura"], 2)
        self.assertEqual(p1["total_metafuentes_captura"], 2)

        # Verify Patient 2 (ID 2002): birth year typo 2001 vs 2021 resolved to min 2001
        p2 = consolidated[consolidated["id_number"] == "2002"].iloc[0]
        self.assertEqual(p2["birthdate_year"], "2001")

        # Verify save() writes all expected deliverables
        with tempfile.TemporaryDirectory() as tmpdir:
            d.save(output_dir=tmpdir)
            for fname in (
                "patients_consolidated.csv",
                "patients_intrainstitutional.csv",
                "identity_alerts_manual_review.csv",
                "duplicate_clusters_audit.csv",
                "discrepancies_pre_post_audit.csv",
                "deduplication_summary.csv",
            ):
                self.assertTrue((Path(tmpdir) / fname).exists(), f"Missing {fname}")

    def test_transitive_graph_linkage(self) -> None:
        """A shares (ID, DOB) with B; B shares (Name, DOB) with C -> A, B, C merge into 1 GRP_."""
        df = pd.DataFrame(
            {
                "institution": ["Clinica Noel", "Neurum", "Metrosalud"],
                "first_name": ["Maria", "Maria Jose", "Maria Jose"],
                "last_name": ["Lopez", "Lopez", "Lopez"],
                "identity_document_type": ["Citizenship ID"] * 3,
                "id_number": ["555", "555", "556"],
                "birthdate_year": ["2002", "2002", "2002"],
                "year_episode": ["01/2022", "02/2023", "03/2024"],
            }
        )
        d = PatientDeduplicator(df).run()
        self.assertIn(MATCH_ID_DOB_ONLY, d.wide_df["duplicate_match_type"].values)
        self.assertIn(MATCH_NAME_DOB_ONLY, d.wide_df["duplicate_match_type"].values)
        # All 3 rows collapse transitively into 1 single unique patient!
        self.assertEqual(len(d.get_consolidated()), 1)
        self.assertEqual(d.get_consolidated().iloc[0]["total_fuentes_captura"], 3)

    def test_opt_in_paso13_proxy_imputation(self) -> None:
        df = _build_synthetic_cohort()
        d = PatientDeduplicator(df).run(apply_proxies=True, cutoff_date="2025-12-31")
        out = d.get_consolidated()

        sofia = out[out["id_number"] == "4004"].iloc[0]
        # Residence imputed from birthplace (Colombia / Antioquia / Bello)
        self.assertEqual(sofia["country_residence"], "Colombia")
        self.assertEqual(sofia["department_residence"], "Antioquia")
        self.assertEqual(sofia["municipality_residence"], "Bello")
        # year_diagnosis imputed from min(2014, 2015, 2015, 2016) = 2014
        self.assertEqual(sofia["year_diagnosis"], "2014")
        # Derived ages & max episode date
        self.assertEqual(sofia["age_diagnosis"], 14)
        self.assertEqual(sofia["edad"], 25)
        self.assertEqual(sofia["fecha_max_episode"], "2024-09-01")
        # Traceability log records Sofia
        self.assertIn("4004", d.proxy_traceability["id_number"].tolist())


if __name__ == "__main__":
    unittest.main()
