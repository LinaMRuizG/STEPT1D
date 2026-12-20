"""
pipeline.py
Core `PatientDeduplicator` orchestrator implementing Pasos 7–13 of the
STEP-T1D data preparation workflow:

  Step 7:  Hierarchical 3-anchor duplicate classification (7 categories),
           institutional/meta-source flags, episode pivoting, manual-review alerts.
  Step 8:  Undirected graph connected components (Union-Find) -> `grupo_paciente_id`
           (`GRP_XXXX` for valid linked clusters; `UNIQUE_XXXX` for isolated records & alerts).
  Step 9:  Epidemiological consensus rules (R0–R5) on `GRP_*` clusters.
  Step 10: Residual discrepancy verification (must be 0) & Pre-vs-Post discrepancy log.
  Step 11: Intra-institutional collapse (1 row per patient-institution) + math check.
  Step 12: Inter-institutional consolidation (1 row = 1 unique patient) + binary 1/0 capture matrix.
  Step 13: (OPT-IN) Proxy imputation + derived `age_diagnosis`, `edad`, `fecha_max_episode`.

Usage:
    from deduplicator import PatientDeduplicator

    d = PatientDeduplicator("data_validation_master/outputs/cleaned_db.csv")
    d.run().report().save()
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

import pandas as pd

from .collapse import collapse_intrainstitutional, consolidate_unique_patients
from .config import DeduplicationConfig, load_deduplication_config
from .consensus import resolve_group_discrepancies
from .graph import assign_patient_groups
from .matching import classify_duplicates_and_widen
from .proxies import apply_proxy_imputation

DEFAULT_OUTPUT_DIR = Path.cwd() / "outputs_dedup"


class PatientDeduplicator:
    """
    Consumes a cleaned STEP-T1D DataFrame or CSV (`cleaned_db.csv` from
    `master_validator`), links duplicate patient records across hospitals,
    resolves clinical discrepancies using Rules R0–R5, and consolidates the
    cohort to strictly 1 row per unique patient.
    """

    def __init__(
        self,
        data: Union[str, Path, pd.DataFrame],
        config_path: Optional[Union[str, Path]] = None,
        csv_sep: str = ",",
        csv_encoding: str = "utf-8",
    ) -> None:
        if isinstance(data, pd.DataFrame):
            self.raw = data.copy()
            print(f"  Loaded DataFrame: {self.raw.shape}")
        else:
            print(f"  Loading cleaned data → {data}")
            self.raw = pd.read_csv(
                data,
                sep=csv_sep,
                encoding=csv_encoding,
                low_memory=False,
                keep_default_na=True,
                dtype=object,
            )
            print(f"  Input shape: {self.raw.shape}")

        self.config: DeduplicationConfig = load_deduplication_config(config_path)

        # Intermediate & final datasets
        self.wide_df: pd.DataFrame = pd.DataFrame()
        self.grouped_df: pd.DataFrame = pd.DataFrame()
        self.homogenized_df: pd.DataFrame = pd.DataFrame()
        self.intrainstitutional_df: pd.DataFrame = pd.DataFrame()
        self.consolidated_df: pd.DataFrame = pd.DataFrame()
        self.proxy_imputed_df: pd.DataFrame = pd.DataFrame()

        # Audit & traceability deliverables
        self.match_summary: pd.DataFrame = pd.DataFrame()
        self.manual_review_alerts: pd.DataFrame = pd.DataFrame()
        self.linked_match_summary: pd.DataFrame = pd.DataFrame()
        self.traceability_table: pd.DataFrame = pd.DataFrame()
        self.clusters_audit: pd.DataFrame = pd.DataFrame()
        self.residual_discrepancies: pd.DataFrame = pd.DataFrame()
        self.pre_post_discrepancies: pd.DataFrame = pd.DataFrame()
        self.proxy_traceability: pd.DataFrame = pd.DataFrame()
        self.proxy_audit: pd.DataFrame = pd.DataFrame()
        self.summary_metrics: pd.DataFrame = pd.DataFrame()

        self._paso11_stats: dict = {}
        self._paso12_stats: dict = {}
        self._proxy_applied: bool = False

    def run(self, apply_proxies: bool = False, cutoff_date: Optional[str] = None) -> "PatientDeduplicator":
        """
        Execute Pasos 7–12 (and optionally Paso 13 when `apply_proxies=True`).
        Returns self for method chaining: `.run().report().save()`.
        """
        print("\n── Deduplication started ───────────────────────────────────")

        # Paso 7: Hierarchical matching & wide institutional flags
        self.wide_df, self.match_summary, self.manual_review_alerts = classify_duplicates_and_widen(
            self.raw, self.config
        )
        print(
            f"  ✓ Paso 7 complete ({len(self.wide_df)} rows; "
            f"{len(self.manual_review_alerts)} manual-review alert row(s))"
        )

        # Paso 8: Connected components graph -> grupo_paciente_id
        (
            self.grouped_df,
            self.linked_match_summary,
            self.traceability_table,
            self.clusters_audit,
        ) = assign_patient_groups(self.wide_df)
        n_unique_est = int(self.grouped_df["grupo_paciente_id"].nunique())
        print(f"  ✓ Paso 8 complete ({n_unique_est} unique patient entities identified)")

        # Paso 9 & 10: Consensus R0–R5 + Pre-vs-Post discrepancy audit
        (
            self.homogenized_df,
            self.residual_discrepancies,
            self.pre_post_discrepancies,
        ) = resolve_group_discrepancies(self.grouped_df, self.config)
        n_failed_audit = int((self.residual_discrepancies["estado"] == "FAILED").sum()) if not self.residual_discrepancies.empty else 0
        print(
            f"  ✓ Pasos 9–10 complete ({len(self.pre_post_discrepancies)} discrepancy row(s) logged; "
            f"{n_failed_audit} residual conflict(s))"
        )

        # Paso 11: Intra-institutional collapse
        self.intrainstitutional_df, self._paso11_stats = collapse_intrainstitutional(
            self.homogenized_df
        )
        print(
            f"  ✓ Paso 11 complete ({self._paso11_stats['paso11_rows_initial']} → "
            f"{self._paso11_stats['paso11_rows_final']} rows; "
            f"{self._paso11_stats['paso11_rows_collapsed']} intra-institutional dup(s) collapsed)"
        )

        # Paso 12: Inter-institutional consolidation (1 patient = 1 row)
        self.consolidated_df, self._paso12_stats = consolidate_unique_patients(
            self.intrainstitutional_df, self.config
        )
        print(
            f"  ✓ Paso 12 complete ({self._paso12_stats['paso12_unique_patients']} unique patients; "
            f"{self._paso12_stats['paso12_residual_patient_dups']} residual duplicates)"
        )

        # Optional Paso 13: Proxy imputation
        if apply_proxies:
            self.apply_proxy_imputation(cutoff_date=cutoff_date)

        self._build_summary_metrics()
        print("────────────────────────────────────────────────────────────\n")
        return self

    def apply_proxy_imputation(self, cutoff_date: Optional[str] = None) -> "PatientDeduplicator":
        """Opt-in Paso 13: impute missing residence/diagnosis year via proxies & compute ages."""
        if self.consolidated_df.empty:
            raise RuntimeError("Run `.run()` before calling `.apply_proxy_imputation()`.")

        proxy_cfg = self.config.proxy_imputation.model_copy(
            update={"cutoff_date": cutoff_date} if cutoff_date else {}
        )
        (
            self.proxy_imputed_df,
            self.proxy_traceability,
            self.proxy_audit,
        ) = apply_proxy_imputation(self.consolidated_df, proxy_cfg)
        self._proxy_applied = True
        print(
            f"  ✓ Paso 13 complete ({len(self.proxy_traceability)} patient(s) imputed via proxies; "
            f"cutoff={proxy_cfg.cutoff_date})"
        )
        self._build_summary_metrics()
        return self

    def _build_summary_metrics(self) -> None:
        n_input = len(self.raw)
        n_alerts = len(self.manual_review_alerts)
        n_linked_clusters = int(
            self.grouped_df.loc[self.grouped_df["es_duplicado"], "grupo_paciente_id"].nunique()
        ) if not self.grouped_df.empty else 0
        n_failed_res = int(
            (self.residual_discrepancies["estado"] == "FAILED").sum()
        ) if not self.residual_discrepancies.empty else 0

        rows = [
            ("input_records", n_input, "Total clinical records entering deduplication"),
            ("manual_review_alert_rows", n_alerts, "Rows flagged as Possible ID Typo or Homonym (kept unlinked)"),
            ("linked_duplicate_clusters", n_linked_clusters, "Distinct GRP_* patient clusters formed via graph linkage"),
            ("paso10_discrepancy_rows_logged", len(self.pre_post_discrepancies), "Rows recorded in Pre-vs-Post discrepancy audit"),
            ("paso10_residual_failed_vars", n_failed_res, "Critical variables with residual conflicts inside GRP_* (must be 0)"),
            ("paso11_rows_after_intra_collapse", self._paso11_stats.get("paso11_rows_final", 0), "Records remaining after intra-institutional collapse"),
            ("paso11_intra_rows_collapsed", self._paso11_stats.get("paso11_rows_collapsed", 0), "Intra-institutional duplicate rows collapsed"),
            ("paso11_math_check_passed", int(bool(self._paso11_stats.get("paso11_math_check_passed", False))), "1 if Paso 11 row reconciliation matched exactly"),
            ("paso12_unique_patients", self._paso12_stats.get("paso12_unique_patients", 0), "Final unique patients (1 row = 1 patient)"),
            ("paso12_inter_rows_reduced", self._paso12_stats.get("paso12_inter_rows_reduced", 0), "Inter-institutional duplicate rows consolidated"),
            ("paso12_residual_patient_dups", self._paso12_stats.get("paso12_residual_patient_dups", 0), "Residual duplicate patient IDs (must be 0)"),
            ("paso13_proxy_imputation_applied", int(self._proxy_applied), "1 if opt-in Paso 13 proxy imputation was run"),
        ]
        self.summary_metrics = pd.DataFrame(rows, columns=["metric", "value", "description"])

    def report(self) -> "PatientDeduplicator":
        """Print concise match-type, traceability, and reconciliation summaries."""
        width = 72
        print(f"\n{'='*width}")
        print("  DEDUPLICATION SUMMARY (PASOS 7–12)")
        print(f"{'='*width}")
        if not self.match_summary.empty:
            print("\n  1. Match Categories (Paso 7):")
            for _, row in self.match_summary.iterrows():
                print(
                    f"     {row['duplicate_match_type']:<54} "
                    f"{int(row['total_registros']):>5} ({row['porcentaje']:>5.2f}%)"
                )
        if not self.traceability_table.empty:
            print("\n  2. Patient Traceability (Paso 8):")
            for _, row in self.traceability_table.iterrows():
                print(
                    f"     {row['categoria']:<44} "
                    f"patients={int(row['n_pacientes']):>5}  records={int(row['total_registros']):>5}"
                )
        if not self.summary_metrics.empty:
            m = dict(zip(self.summary_metrics["metric"], self.summary_metrics["value"]))
            print("\n  3. Consolidation Audit (Pasos 10–12):")
            print(f"     Input records:                {int(m['input_records']):,}")
            print(f"     After intra collapse (P11):   {int(m['paso11_rows_after_intra_collapse']):,}")
            print(f"     Final unique patients (P12):  {int(m['paso12_unique_patients']):,}")
            print(f"     Manual-review alerts:         {int(m['manual_review_alert_rows']):,}")
            print(f"     Residual GRP conflicts:       {int(m['paso10_residual_failed_vars'])} (must be 0)")
            print(f"     Residual duplicate patients:  {int(m['paso12_residual_patient_dups'])} (must be 0)")
        print(f"{'='*width}\n")
        return self

    def save(
        self,
        output_dir: Optional[Union[str, Path]] = None,
        save_intrainstitutional: bool = True,
    ) -> "PatientDeduplicator":
        """Export consolidated dataset(s) and all deduplication audit CSVs to `output_dir`."""
        out_dir = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
        out_dir.mkdir(parents=True, exist_ok=True)

        final_df = self.proxy_imputed_df if self._proxy_applied else self.consolidated_df
        final_path = out_dir / "patients_consolidated.csv"
        final_df.to_csv(final_path, index=False, encoding="utf-8")
        print(f"  Consolidated patients saved → {final_path} ({final_df.shape})")

        if save_intrainstitutional and not self.intrainstitutional_df.empty:
            intra_path = out_dir / "patients_intrainstitutional.csv"
            self.intrainstitutional_df.to_csv(intra_path, index=False, encoding="utf-8")
            print(f"  Intra-institutional saved   → {intra_path} ({self.intrainstitutional_df.shape})")

        self.manual_review_alerts.to_csv(out_dir / "identity_alerts_manual_review.csv", index=False, encoding="utf-8")
        self.clusters_audit.to_csv(out_dir / "duplicate_clusters_audit.csv", index=False, encoding="utf-8")
        self.pre_post_discrepancies.to_csv(out_dir / "discrepancies_pre_post_audit.csv", index=False, encoding="utf-8")
        self.summary_metrics.to_csv(out_dir / "deduplication_summary.csv", index=False, encoding="utf-8")
        print(f"  Audit deliverables saved    → {out_dir}")

        if self._proxy_applied:
            self.proxy_traceability.to_csv(out_dir / "proxy_imputation_traceability.csv", index=False, encoding="utf-8")
            self.proxy_audit.to_csv(out_dir / "proxy_imputation_summary.csv", index=False, encoding="utf-8")
            print(f"  Proxy traceability saved    → {out_dir / 'proxy_imputation_traceability.csv'}")

        return self

    # ── Getters ───────────────────────────────────────────────────────────────

    def get_consolidated(self) -> pd.DataFrame:
        """Return the 1-patient-per-row DataFrame (Paso 13 if proxies applied, else Paso 12)."""
        return (self.proxy_imputed_df if self._proxy_applied else self.consolidated_df).copy()

    def get_intrainstitutional(self) -> pd.DataFrame:
        return self.intrainstitutional_df.copy()

    def get_manual_review_alerts(self) -> pd.DataFrame:
        return self.manual_review_alerts.copy()

    def get_clusters_audit(self) -> pd.DataFrame:
        return self.clusters_audit.copy()

    def get_discrepancies_audit(self) -> pd.DataFrame:
        return self.pre_post_discrepancies.copy()

    def get_summary(self) -> pd.DataFrame:
        return self.summary_metrics.copy()
