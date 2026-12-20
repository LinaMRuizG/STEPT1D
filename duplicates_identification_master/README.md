# STEP-T1D — `duplicates_identification_master` (`deduplicator`)

The **`deduplicator`** package is the second independent module packaged in the `STEPT1D` repository (installed alongside `validator`). It consumes the cleaned record-level dataset (`cleaned_db.csv` from `data_validation_master`) and implements **Pasos 7–13** of the STEP-T1D preparation workflow: hierarchical 3-anchor duplicate detection, undirected graph entity linkage, clinical discrepancy resolution (Rules R0–R5), intra- and inter-institutional collapse to **1 unique patient = 1 row**, and opt-in proxy imputation.

---

## 1. Pipeline Overview

```mermaid
%%{init: {'flowchart': {'wrappingWidth': 520, 'nodeSpacing': 28, 'rankSpacing': 30, 'padding': 14}}}%%
flowchart TD
    A["Input: cleaned_db.csv (from master_validator)\n1 row per clinical record across all participating hospitals"]
    B["Paso 7: Hierarchical 3-Anchor Matching & Wide Flags\nClassifies each row into 7 match categories (ID, Name, Birth Year), creates inst_* & meta_* flags, isolates manual-review alerts"]
    C["Paso 8: Transitive Graph Linkage (Union-Find)\nConnects ONLY the 4 valid auto-link categories into GRP_XXXX clusters; keeps unique rows & alerts isolated as UNIQUE_XXXX"]
    D["Pasos 9–10: Epidemiological Consensus (Rules R0–R5) & Audit\nResolves discrepancies inside GRP_* (leaving UNIQUE_* untouched) and logs every Pre-vs-Post change"]
    E["Paso 11: Intra-Institutional Collapse\nCollapses repeat entries of the same patient within the same hospital (keeping longest episode history) + math check"]
    F["Paso 12: Inter-Institutional Consolidation (1 Patient = 1 Row)\nMerges multi-hospital records into 1 row per unique patient + binary 1/0 capture matrix (inst_*, meta_*, totals)"]
    G["Paso 13 (Opt-In): Proxy Imputation & Derived Ages\nOptional birthplace → residence and min-year → year_diagnosis imputation + age_diagnosis, edad at cutoff, fecha_max_episode"]

    A --> B --> C --> D --> E --> F --> G
```

### Consensus Rules (Paso 9, applied only within `GRP_*` clusters)

| Rule | Variables | Decision Logic |
| :--- | :--- | :--- |
| **R0 — Identification** | `identity_document_type`, `id_number`, `first_name`, `last_name` | Highest legal document priority wins (`Citizenship ID` 5 → `Foreigner ID` 4 → `Identity Card` 3 → `Birth Certificate` 2 → `Other ID Document` 1); longest valid name fallback + optional merged second-name overlap cleanup. |
| **R1 — Positive Prevalence** | `diagnostic_codes/*`, `insulin_types/*`, `ant_*`, complications, `death`, `autoantibodies` | `"Yes"` > `"No"` > `"Not Applicable"` > `pd.NA` (and `"Positive"` > `"Negative"` for `autoantibodies`). |
| **R2 — Temporal Recency** | `sex`, birthplace, residence, `healthcare_system`, `diagnostic_site`, `another_insulin` | Value from the record with the most recent care-episode date (`fecha_max_episode`), preferring valid over missing on ties. |
| **R3 — Historical Minimum** | `birthdate_year`, `year_diagnosis`, `year_symptoms`, `year_clinical_debut`, `year_insulin`, `year_positive_ab_lab`, `year_consultation` | Smallest valid numeric year reported. |
| **R4 — Earliest Month** | `birthdate_month`, `month_diagnosis`, `month_symptoms`, `month_clinical_debut`, `month_insulin`, `month_consultation` | Earliest chronological month (`January` = 1 … `December` = 12). |
| **R5 — Death Date** | `death_date` | Earliest confirmed `YYYY-MM-DD` date. |

---

## 2. Installation & Usage

`deduplicator` is installed automatically alongside `validator` from the same `STEPT1D` repository (requires Python `>= 3.10`, zero extra graph dependencies):

```bash
pip install --upgrade git+https://github.com/LinaMRuizG/STEPT1D.git
```

### Python Example

```python
from deduplicator import PatientDeduplicator

# Run Pasos 7–12 (purely observed consolidated cohort, 1 row = 1 patient)
d = PatientDeduplicator("data_validation_master/outputs/cleaned_db.csv")
d.run().report().save(output_dir="duplicates_identification_master/outputs")

# Optional: also run Paso 13 proxy imputation (opt-in)
# d.run(apply_proxies=True, cutoff_date="2025-12-31").report().save(output_dir="...")

unique_patients = d.get_consolidated()
manual_alerts   = d.get_manual_review_alerts()
discrepancies   = d.get_discrepancies_audit()
```

### R / Quarto Example (`reticulate`)

```r
library(reticulate)
library(tidyverse)

use_virtualenv("stept1d-validator", required = TRUE)
dedup_pkg <- import("deduplicator")

d <- dedup_pkg$PatientDeduplicator("data_validation_master/outputs/cleaned_db.csv")
d$run(apply_proxies = FALSE)$report()$save(output_dir = "outputs_dedup")

patients_unique <- read_csv("outputs_dedup/patients_consolidated.csv", guess_max = 5000)
identity_alerts <- read_csv("outputs_dedup/identity_alerts_manual_review.csv")
discrepancies   <- read_csv("outputs_dedup/discrepancies_pre_post_audit.csv")
```

---

## 3. Output Deliverables (`d.save()`)

| File | Description |
| :--- | :--- |
| `patients_consolidated.csv` | Final cohort (**1 row = 1 unique patient**) with binary `1`/`0` capture indicators (`meta_*`, `inst_*`, `total_metafuentes_captura`, `total_fuentes_captura`). |
| `patients_intrainstitutional.csv` | Intermediate Paso 11 table (1 row per unique patient–institution pair). |
| `identity_alerts_manual_review.csv` | Paso 7 conflict cases (**Possible ID Typo** & **Homonym**) intentionally kept unlinked for manual clinical verification. |
| `duplicate_clusters_audit.csv` | Paso 8 listing of every linked `GRP_XXXX` cluster for visual audit. |
| `discrepancies_pre_post_audit.csv` | Paso 10 record of every original vs. resolved value across hospitals where conflicts existed. |
| `deduplication_summary.csv` | Reconciliation counts and automated pass/fail checks (`paso10_residual_failed_vars == 0`, `paso11_math_check_passed == 1`, `paso12_residual_patient_dups == 0`). |
| `proxy_imputation_traceability.csv` & `proxy_imputation_summary.csv` | *(Only when `apply_proxies=True`)* Patient-level log of every Paso 13 proxy-imputed value. |

---

## 4. Running Tests

```bash
./venv/bin/python -m unittest discover -s duplicates_identification_master/tests -v
```
