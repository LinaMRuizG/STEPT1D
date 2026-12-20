# STEP-T1D — `data_validation_master` Documentation

The **`data_validation_master`** package is the declarative data cleaning, standardization, validation, conditional-imputation, and quality-auditing engine for the **STEP-T1D Study** (*Spatiotemporal Trends in the Epidemiological Profile of Type 1 Diabetes*).

It ingests raw **KoboToolbox** CSV exports (`header format: Labels`, semicolon-delimited) together with a YAML validation schema (`validation_schema_labels.yaml`), enforces schema and cross-column rules, resolves skip-logic missingness (`pd.NA` vs. `"Not Applicable"`), and exports four standardized CSV deliverables for downstream deduplication and statistical analysis.

> **Core Contract — 1 Input Row = 1 Output Row**  
> `data_validation_master` cleans and audits individual records without dropping or merging rows. Patient record linkage, duplicate consolidation, and proxy-based epidemiological imputation belong to the downstream pipeline (`duplicates_identification_master/`).

---

## Summary: What This Library Does to the Input Data

When you pass a raw KoboToolbox CSV export into `DataValidator`, the library transforms messy, raw clinical survey responses into a clean, analysis-ready dataset through five plain-English stages — **without deleting or merging a single patient record**:

1. **Reads the raw export safely**: Loads every column as text first so spreadsheets or pandas do not accidentally corrupt ID numbers, dates, or sentinel codes.
2. **Cleans, translates, and standardizes every variable**:
   - Turns free-text "missing" phrases (such as `"Sin Dato"`, `"No reportado"`, or `"No se encuentra información en la historia clínica"`) and unknown date sentinels (`1800`, `1800-01-01`) into true missing values (`pd.NA`).
   - Normalizes whitespace, casing, accents, and formatting, and translates Spanish survey responses into standardized English categories (`"Yes"` / `"No"`, months, sex, healthcare schemes, etc.).
   - Automatically corrects minor spelling typos in open-text fields (such as institutions, countries, Colombian departments/municipalities, and researcher names) using fuzzy matching against curated canonical lists.
   - Repairs mechanical formatting issues in care-episode date lists (`year_episode` and `year_episode_dm`) — such as trailing commas, semicolons, text months like `ene14`, single-digit months, or glued dates like `10/202512/2025` — into uniform `MM/YYYY` lists, while leaving genuine typos visible for manual review.
   - Renames the long Spanish KoboToolbox headers into **94 concise `snake_case` variable names** and drops extra Kobo metadata columns.
3. **Separates true missing data from form skip logic**: Evaluates parent-to-child dependencies in a top-down cascade (identification, birthplace, residence hierarchy, insulin therapy, autoantibodies, and mortality). When a field is blank because a parent answer meant the question did not apply (for example, `death_date` when `death == "No"`, or `commune_residence` outside Medellín), it marks the cell as `"Not Applicable"`. When a required field was genuinely left unanswered — or when its parent variable is itself missing — it stays as a native missing value (`pd.NA`). Optional researcher notes (`observations`) are kept as empty strings (`""`) so they are not miscounted as missing.
4. **Runs read-only quality and coherence audits**: Checks every column against allowed values, numeric bounds, lengths, and regex patterns, and then runs cross-column checks (such as flagging clinical events recorded before a patient's birth year, values entered when a parent excludes them, or potential name/surname overlaps). None of these audit checks silently delete data — every finding is logged with row and column context so the team can review and fix errors at the source in KoboToolbox.
5. **Produces standardized deliverables and quality metrics**: Filters the cleaned dataset to the 94 canonical study variables and exports the cleaned table, the row-level audit log, a per-variable completeness report, a global quality summary, and a **per-row review table** (`flagged_rows_review.csv`) with a plain-English diagnosis for every Error or Warning row. If the team decides to exclude specific reviewed rows, `v.drop_rows(...)` removes only those chosen rows and documents them in `excluded_rows.csv`.

👉 For the exact structure and columns of all generated files (`cleaned_db.csv`, `audit_log.csv`, `quality_report.csv`, `quality_summary.csv`, `flagged_rows_review.csv`, and `excluded_rows.csv`), see the **[Output Files Reference](#4-output-files-reference)** section below.

---

## 1. Directory Structure

```text
data_validation_master/
├── README.md                          # This documentation
├── validation_schema_labels.yaml      # Master declarative schema (94 variables + conditional & cross checks)
├── variable_translation_map.csv       # Full Spanish -> English variable & category mapping table (94 rows)
├── matriz_condicionalidades.xlsx      # Reference skip-logic matrix for conditional variables
├── report.ipynb                       # Interactive notebook to run validation and inspect cleaned outputs
├── STEP-T1D_Prepacion de datos.qmd    # Downstream R/Quarto preparation & consolidation workflow
├── validator/                         # Core Python package
│   ├── __init__.py                    # Public package exports
│   ├── validator.py                   # DataValidator orchestrator (15-step pipeline)
│   ├── rules.py                       # Pydantic v2 models validating the YAML schema at load time
│   ├── transformations.py             # Pure Series -> Series cleaning & standardization functions
│   ├── imputation.py                  # Cascading conditional imputation engine (pd.NA vs. Not Applicable)
│   ├── cross_checks.py                # Read-only cross-column coherence checks (logged to audit_log.csv)
│   ├── quality.py                     # Per-variable quality_report & global quality_summary builders
│   └── audit.py                       # AuditLog accumulator and canonical Reason codes
├── tests/                             # Automated unit tests (unittest)
│   ├── test_conditional_imputation.py # Tests for cascading conditional imputation & dtype preservation
│   └── test_quality_and_checks.py     # Tests for episode-date standardization, cross-checks & quality reports
└── outputs/                           # Generated outputs (cleaned_db, audit_log, quality_report, quality_summary)
```

---

## 2. Architecture & 15-Step Pipeline

All validation logic is **schema-driven**: `DataValidator` parses `validation_schema_labels.yaml` through Pydantic v2 (`rules.py`) before touching any data, catching structural schema mistakes immediately.

```mermaid
%%{init: {'flowchart': {'wrappingWidth': 520, 'nodeSpacing': 30, 'rankSpacing': 32, 'padding': 16}}}%%
flowchart TD
    A["Input: Raw KoboToolbox CSV Export\nLoaded as plain text (dtype=str, keep_default_na=False) so IDs and dates are not altered"]
    B["Step 1: Global Null Preprocessing\nConverts placeholder phrases ('Sin Dato', 'No reportado', '') across all columns to pd.NA"]
    C["Steps 2–4: Per-Column Cleaning, Translation & Fuzzy Matching\nTrims whitespace, translates Spanish → English, fixes spelling typos via fuzzy matching, standardizes episode dates"]
    D["Step 5: Special Null Sentinels\nConverts agreed unknown codes (1800, 1800-01-01) into pd.NA / pd.NaT and logs them"]
    E["Steps 6–10: Per-Column Quality Checks (Read-Only)\nFlags unexpected nulls, disallowed values, out-of-range numbers, excessive text length, and regex mismatches"]
    F["Steps 11–12: Canonical Renaming & Deduplication Keys\nRenames long Spanish headers to 94 snake_case labels and generates accent-free shadow keys"]
    G["Step 13: Cascading Conditional Imputation\nApplies top-down skip logic: required blanks → pd.NA, inapplicable blanks → 'Not Applicable', observations → ''"]
    H["Step 14: Cross-Column Coherence Checks (Read-Only)\nFlags chronological errors (e.g. diagnosis before birth), skip-logic violations, and name/surname overlaps"]
    I["Step 15: Quality & Completeness Reporting\nComputes per-variable completeness (94 variables) and 20 global structural metrics"]
    J["Export via save()\nFilters to output.keep_columns and writes cleaned_db, audit_log, quality_report, and quality_summary CSVs"]

    A --> B --> C --> D --> E --> F --> G --> H --> I --> J
```

### Step-by-Step Breakdown

| Step | Stage | What It Does | Mutates Data? | Logs to `audit_log.csv`? |
| :---: | :--- | :--- | :---: | :---: |
| **1** | Global preprocessing (`_global_preprocess`) | Replaces global "missing" text phrases (`"Sin Dato"`, `"No reportado"`, `""`, etc.) across all text columns with native `pd.NA`. | Yes | No |
| **2** | Pre-fuzzy transformations | Runs text cleaning, case normalization, Spanish → English `map_values` translation, numeric/date parsing, and `standardize_episode_dates` on each column. | Yes | Yes (`map_values_no_match`) |
| **3** | Fuzzy matching (`rapidfuzz.fuzz.WRatio`) | Matches open-text categories (institutions, countries, departments, municipalities, researchers) accent-insensitively against canonical lists; unmatched values become `pd.NA`. | Yes | Yes (`fuzzy_corrected`, `fuzzy_no_match`) |
| **4** | Post-fuzzy transformations | Runs `encode` (canonical text → integer code) and any trailing transforms declared after `encode`. | Yes | Yes (`encode_no_match`) |
| **5** | Special null sentinels (`special_null_values`) | Converts known placeholder codes (e.g., `1800` for unknown years, `1800-01-01` for unknown death date) to `pd.NA` / `pd.NaT`. | Yes | Yes (`sentinel_value_set_to_null`) |
| **6** | Nullability check (`nullable: false`) | Flags rows where a mandatory identifier column is unexpectedly `pd.NA`. | No | Yes (`unexpected_null`) |
| **7** | Allowed values check (`allowed`) | Flags any non-null value outside the variable's allowed category list. | No | Yes (`value_not_in_allowed`) |
| **8** | Numeric range check (`min` / `max`) | Flags numeric values outside declared bounds (e.g., `age > 100`). | No | Yes (`below_min`, `above_max`) |
| **9** | Max length check (`max_length`) | Flags text entries exceeding the configured character limit. | No | Yes (`exceeds_max_length`) |
| **10** | Regex pattern check (`pattern`) | Flags strings failing the column's Unicode regex (e.g., `^\d{4}$`, `^(\d{2}/\d{4}...)*$`, `^[\p{L}\s]+$`). | No | Yes (`pattern_mismatch`) |
| **11** | Dedup shadow keys (`<label>_key`) | Generates lowercase, accent-stripped shadow columns (`first_name_key`, `last_name_key`) for downstream record linkage. | Adds shadow col | No |
| **12** | Canonical column rename | Renames each raw Spanish KoboToolbox header to its short `snake_case` `label`. | Renames col | No |
| **13** | Cascading conditional imputation (`imputation.py`) | Walks parent-to-child dependencies top-to-bottom to label skip-logic blanks `"Not Applicable"`, keep true/propagated missing values as `pd.NA`, and restore `""` in `observations`. | Yes | No |
| **14** | Cross-column coherence checks (`cross_checks.py`) | Checks date chronology (`col >= gte`), values filled when a parent excludes them, and repeated second-name/first-surname tokens. | **No (read-only)** | Yes (`chronology_inconsistency`, `value_present_when_not_applicable`, `name_surname_overlap`) |
| **15** | Quality & completeness reports (`quality.py`) | Builds the 94-variable `quality_report` (with auto-generated `regla_captura`) and the 20-metric `quality_summary`. | No | Summarizes audit counts |

---

## 3. Installation & Standard Usage

> **Requirements:** Python `>= 3.10`. All required Python dependencies (`pandas`, `pydantic`, `pyyaml`, `rapidfuzz`, `regex`) are installed automatically via `pyproject.toml`.

### Option A — Install Directly in Python (Terminal, VS Code, Jupyter, or Google Colab)

Install the package straight from GitHub without cloning manually:

```bash
# Install the stable v0.2.0 release (recommended for reproducibility)
pip install git+https://github.com/LinaMRuizG/STEPT1D.git@v0.2.0

# Or install/upgrade to the latest version on main
pip install --upgrade git+https://github.com/LinaMRuizG/STEPT1D.git
```

*(In Jupyter or Google Colab, prefix the command with `!`, e.g., `!pip install git+https://github.com/LinaMRuizG/STEPT1D.git@v0.2.0`.)*

### Option B — Clone the Git Repository (Local Development / Full Project)

Clone the repository if you also want the YAML schema, notebooks, documentation, and test suite locally:

```bash
git clone https://github.com/LinaMRuizG/STEPT1D.git
cd STEPT1D

# Create and activate a virtual environment
python3 -m venv venv
source venv/bin/activate          # macOS / Linux
# venv\Scripts\activate           # Windows (PowerShell/CMD)

# Install master_validator in editable mode
pip install -e .
```

### Option C — Install & Use in R / RStudio / Quarto (`.qmd`)

You can run `master_validator` directly from R using the **`reticulate`** package:

```r
# One-time setup
install.packages("reticulate")
library(reticulate)

# Create an isolated Python environment and install master_validator from GitHub
virtualenv_create("stept1d-validator")
virtualenv_install(
  "stept1d-validator",
  "git+https://github.com/LinaMRuizG/STEPT1D.git@v0.2.0"
)
```

*(If you already cloned the repo and created `venv/` locally, skip `virtualenv_create`/`virtualenv_install` and simply call `use_virtualenv("path/to/STEPT1D/venv", required = TRUE)`.)*

---

### Standard Usage

#### Python Example

```python
from validator import DataValidator

# 1. Initialize with your raw KoboToolbox CSV and YAML schema
v = DataValidator(
    data_path="data_confidential/STEP-T1D_Study_..._labels_....csv",
    schema_path="data_validation_master/validation_schema_labels.yaml",
    csv_sep=";",          # default ";"
    csv_encoding="utf-8", # default "utf-8"
)

# 2. Run the full 15-step pipeline, print summaries, and save all 4 CSV outputs
(
    v.validate()
     .report()            # Audit summary grouped by Reason
     .report_by_column()  # Audit summary grouped by column + Reason
     .report_imputation() # Per-column Valid / Missing / Not Applicable / Empty breakdown
     .report_quality()    # 20 global structural & completeness metrics
     .save()              # Writes all 4 CSVs to ./outputs/
)

# 3. Optional: inspect DataFrames directly in memory
cleaned_df = v.get_cleaned()
quality_df = v.get_quality_report()
flagged_df = v.get_flagged_rows()
audit_df   = v.get_audit()

# 4. Optional: remove specific rows after reviewing flagged_rows_review.csv
# Option 1 — pass row_index numbers directly:
# v.drop_rows([81, 314, 1880]).save()
#
# Option 2 — pass an edited flagged_rows_review.csv (e.g. with a "delete" column marked "Yes"):
# v.drop_rows("outputs/flagged_rows_review_edited.csv", filter_col="delete").save()
```

#### R / Quarto Example

```r
library(reticulate)
library(tidyverse)

# Activate the Python environment where master_validator is installed
use_virtualenv("stept1d-validator", required = TRUE)

# Import the Python library and run validation
validator_pkg <- import("validator")

v <- validator_pkg$DataValidator(
  data_path   = "../data_confidential/STEP-T1D_Study_..._labels_....csv",
  schema_path = "validation_schema_labels.yaml"
)

v$validate()$report()$report_quality()$save()

# Load the standardized CSV outputs cleanly into R tibbles
bd              <- read_csv("outputs/cleaned_db.csv", guess_max = 5000)
reporte_calidad <- read_csv("outputs/quality_report.csv")
resumen_calidad <- read_csv("outputs/quality_summary.csv")
audit_log       <- read_csv("outputs/audit_log.csv")
```

### `DataValidator` Methods

| Method | Description | Returns |
| :--- | :--- | :--- |
| `validate()` | Executes Steps 1–15 on the loaded DataFrame. | `self` (chainable) |
| `report()` | Prints total audit event counts grouped by `reason`. | `self` |
| `report_by_column()` | Prints audit event counts grouped by `column` and `reason`. | `self` |
| `report_imputation()` | Prints Valid / Missing / Not Applicable / Empty counts per affected column. | `self` |
| `report_quality()` | Prints the 20 global structural & completeness metrics. | `self` |
| `report_flagged_rows(max_rows=20)` | Prints a plain-English summary of rows flagged as `Error` or `Warning`. | `self` |
| `drop_rows(rows, filter_col=None)` | Removes user-selected rows (by list of `row_index` ints, DataFrame, or edited CSV from `flagged_rows_review.csv`), saves them in `self.excluded_rows`, and refreshes all reports. | `self` |
| `save(output_path=None, audit_path=None, quality_report_path=None, quality_summary_path=None, flagged_rows_path=None, excluded_rows_path=None)` | Filters columns using `output.keep_columns` and exports all CSV outputs (defaults to `Path.cwd() / "outputs"` or the parent directory of `output_path`). | `self` |
| `get_cleaned()` | Returns a copy of the cleaned DataFrame (`self.cleaned`). | `pd.DataFrame` |
| `get_audit()` | Returns the full audit log as a DataFrame. | `pd.DataFrame` |
| `get_imputation_summary()` | Returns the conditional imputation breakdown DataFrame. | `pd.DataFrame` |
| `get_quality_report()` | Returns the per-variable quality report DataFrame (94 rows). | `pd.DataFrame` |
| `get_quality_summary()` | Returns the global quality metrics DataFrame (20 rows). | `pd.DataFrame` |
| `get_flagged_rows()` | Returns the per-row `flagged_rows_review` DataFrame. | `pd.DataFrame` |
| `get_excluded_rows()` | Returns rows removed via `drop_rows()` (with their diagnoses). | `pd.DataFrame` |

---

## 4. Output Files Reference

Calling `v.save()` writes five UTF-8 comma-separated CSV files (plus `excluded_rows.csv` whenever `v.drop_rows()` is used):

### 4.1 `cleaned_db.csv`
- Contains the exact **94 columns** listed under `output.keep_columns` in `validation_schema_labels.yaml`, renamed to canonical `snake_case` labels.
- **Missingness semantics**:
  - **Empty cell (`pd.NA` native)** → genuine missing value (*Missing*), or missingness propagated from a missing parent variable.
  - **`"Not Applicable"`** → skip-logic blank (a known parent value excluded this question).
  - **`""` in `observations`** → optional free-text field left blank (not counted as missing).
- **Dtype hygiene**:
  - Non-conditional numeric columns (`age`, `time_diagnosis`, `time_symptoms`, `time_clinical_debut`, `time_insulin`) preserve nullable `Int64` (written cleanly without trailing `.0`).
  - Conditional date/numeric columns (`death_date`, `time_positive`, `year_positive_ab_lab`) format dates strictly as `YYYY-MM-DD` (never `00:00:00`) and integers without `.0`.

### 4.2 `audit_log.csv`
Every data-quality anomaly, fuzzy correction, sentinel conversion, or cross-column alert is recorded with schema:

| Column | Description |
| :--- | :--- |
| `column` | Canonical `snake_case` variable label (or raw header if column is missing). |
| `row_index` | 0-based pandas row index (or empty for unique-value fuzzy events / missing columns). |
| `raw_value` | Offending value or contextual comparison string (e.g. `year_diagnosis=2014 < birthdate_year=2026 [error]`). |
| `reason` | Canonical reason code from `validator.audit.Reason` (table below). |
| `fixed_value` | Canonical replacement value (populated for `fuzzy_corrected`). |
| `confidence` | `rapidfuzz.fuzz.WRatio` match score 0–100 (populated for `fuzzy_corrected`). |

#### Complete `Reason` Codes (`validator/audit.py`)

| Constant | String Value | Meaning |
| :--- | :--- | :--- |
| `UNEXPECTED_NULL` | `unexpected_null` | `pd.NA` in a column with `nullable: false`. |
| `BELOW_MIN` | `below_min` | Numeric value below `rule.min`. |
| `ABOVE_MAX` | `above_max` | Numeric value above `rule.max`. |
| `EXCEEDS_MAX_LENGTH` | `exceeds_max_length` | String length exceeds `rule.max_length`. |
| `PATTERN_MISMATCH` | `pattern_mismatch` | String fails `rule.pattern` regex. |
| `VALUE_NOT_IN_ALLOWED` | `value_not_in_allowed` | Value not in `rule.allowed`. |
| `SENTINEL_TO_NULL` | `sentinel_value_set_to_null` | Sentinel code (e.g. `1800`, `1800-01-01`) converted to `pd.NA` / `pd.NaT`. |
| `NEGATIVE_TO_NULL` | `negative_value_set_to_null` | Negative numeric duration converted to `pd.NA`. |
| `FUZZY_CORRECTED` | `fuzzy_corrected` | Raw text auto-corrected to canonical string above `threshold`. |
| `FUZZY_NO_MATCH` | `fuzzy_no_match` | Raw text failed to meet `threshold`; set to `pd.NA`. |
| `ENCODE_NO_MATCH` | `encode_no_match` | Value absent from `rule.encoding`. |
| `MAP_VALUES_NO_MATCH` | `map_values_no_match` | Value absent from `rule.map_values` (passes through to `allowed` check). |
| `COLUMN_MISSING` | `column_in_schema_not_in_data` | Expected YAML variable not found in raw CSV headers. |
| `CHRONOLOGY_INCONSISTENCY` | `chronology_inconsistency` | Cross-column chronological violation (`col < gte`, tagged `[error]` or `[warning]`). |
| `SKIP_LOGIC_VIOLATION` | `value_present_when_not_applicable` | Recorded value found on a conditional child when its parent excludes it. |
| `NAME_SURNAME_OVERLAP` | `name_surname_overlap` | Last token of `first_name` matches first token of `last_name` (read-only alert). |

### 4.3 `quality_report.csv`
Per-variable completeness and audit table (94 rows, preserving the exact column order of `cleaned_db.csv`):

| Column | Description |
| :--- | :--- |
| `variable` | Canonical `snake_case` variable name. |
| `dtype_schema` | Declared schema type (`int`, `float`, `string`, `categorical`, `dichotomous`, `date`). |
| `regla_captura` | Auto-generated from YAML (`"Obligatoria"`, `"Condicionada a ..."`, or `"Opcional / Texto libre"`). |
| `total_registros` | Total rows in dataset. |
| `validos` | Rows with a valid recorded value. |
| `missing_real` | Rows with a true missing value (`pd.NA` / `missing_label`). |
| `not_applicable` | Rows resolved as `"Not Applicable"` by skip logic. |
| `opcional_vacio` | Empty cells (`""`) in optional free-text fields (`observations`). |
| `pct_missing_real` | `missing_real / total_registros × 100`. |
| `pct_missing_aplicables` | `missing_real / (validos + missing_real) × 100` (omission rate among applicable rows only). |
| `audit_events` | Total `audit_log.csv` events associated with this variable. |

> Accounting invariant verified across all rows: `validos + missing_real + not_applicable + opcional_vacio == total_registros`.

### 4.4 `quality_summary.csv`
Global structural and completeness snapshot (20 rows: `metric`, `value`, `unit`, `description`), covering:
- Matrix dimensions (`total_rows`, `total_columns`, `total_cells`)
- Variable type distribution (`discrete_columns`, `continuous_columns`, `date_columns`, and percentages)
- Empty columns (`all_missing_columns`, `pct_all_missing_columns`)
- Row-level completeness respecting skip logic (`complete_rows_applicable`, `pct_complete_rows_applicable`)
- Cell-level breakdown (`valid_cells`, `missing_real_cells`, `not_applicable_cells`, `optional_empty_cells`, and percentages)
- `total_audit_events`

### 4.5 `flagged_rows_review.csv`
A compact, human-readable **one-row-per-flagged-patient** review sheet designed for the clinical/data team to inspect inconsistencies in Excel or Python without wading through thousands of normal cleaning events. Only rows with at least one `Error` or `Warning` appear here (ordered with `Error` rows first).

| Column | Description |
| :--- | :--- |
| `row_index` | Exact 0-based row number in the dataset (pass this list to `v.drop_rows(...)` if you decide to exclude specific rows). |
| `qc_severity` | `"Error"` (at least one hard impossibility) or `"Warning"` (soft clinical or formatting alert only). |
| `n_errors` / `n_warnings` | Count of hard errors and soft warnings found on that row. |
| `affected_columns` | Semicolon-separated list of the columns where issues occurred. |
| `error_categories` | Semicolon-separated list of issue categories detected on that row. |
| `diagnosis` | Plain-English explanation of every issue found on that row (e.g., `Impossible chronology (event before birth year): year_diagnosis=2014 < birthdate_year=2026`). |
| `institution`, `id_number`, `first_name`, `last_name`, `birthdate_year`, `age`, `year_diagnosis` | Patient context columns so reviewers can immediately look up the chart in KoboToolbox or the hospital EHR. |

### 4.6 `excluded_rows.csv` *(created only if `v.drop_rows()` is called)*
Whenever a reviewer explicitly removes rows using `v.drop_rows(...)`, every removed record is archived in `excluded_rows.csv` along with its `row_index`, `qc_severity`, `error_categories`, and `diagnosis`, ensuring full traceability for study flowcharts (STROBE/CONSORT).

### 4.7 Understanding Row-Level Inconsistencies (Errors vs. Warnings)

By design, **`master_validator` never deletes patient rows automatically** — in an epidemiological study, most flagged rows are real Type 1 Diabetes patients with a single typing mistake that can be corrected in KoboToolbox or resolved when merging duplicate records across hospitals. Instead, every potential inconsistency is grouped into two clear severity levels:

#### Hard Inconsistencies (`Error`)
These represent situations that are **logically or biologically impossible** as entered and should be checked against the medical chart:
- **Clinical event recorded before the patient was born** *(e.g., birth year listed as `2021` or `2026`, while diabetes diagnosis or first consultation occurred in `2013` or `2014`)*. Almost always a typo in the birth year — and if the patient appears in another hospital, deduplication can often recover the right birth year.
- **Implausible age or numeric value** *(e.g., patient age above 100 because birth year was typed as `1900` or `1911` instead of the unknown sentinel `1800`)*.
- **Missing mandatory identifier** *(e.g., blank institution, patient name, or document number)*.
- **Value entered on a question that did not apply** *(e.g., a death date filled in for a patient marked as alive, or a Medellín commune filled in for a patient living outside Medellín)*.
- **Unrecognized survey option** *(an answer that does not match any valid option in the KoboToolbox form)*.

#### Soft Alerts (`Warning`)
These indicate **minor formatting errors or unusual clinical timelines** where the rest of the patient's record is usually completely valid:
- **Unusual clinical timeline order** *(e.g., diagnosis year earlier than reported symptom onset, or insulin start year earlier than the documented diagnosis year)* — sometimes caused by approximate recall in retrospective charts.
- **Date-list typing errors in care episodes** *(e.g., a truncated year like `04/202`, an extra digit like `04/20263`, or a full `DD/MM/YYYY` date entered instead of `MM/YYYY`)* — mechanical punctuation/month-name mistakes are already fixed automatically, so only true human typos remain here.
- **Text longer than expected** *(free text exceeding the expected character limit)*.
- **Possible name/surname overlap** *(the patient's second given name also appears as the first word of their surname, e.g., `"Juan Pablo"` + `"Pablo Perez"`)* — flagged for human review rather than auto-edited, because some Spanish surnames legitimately match given names (such as `"Miguel Angel"` + `"Angel Sanchez"`).

#### Informational Cleaning Events *(not shown in `flagged_rows_review.csv`)*
Normal, expected cleaning actions — such as converting `1800` / `1800-01-01` to missing (`pd.NA`) or auto-correcting minor spelling variants of municipalities/institutions via fuzzy matching — are recorded in `audit_log.csv` for traceability, **not** flagged as Errors or Warnings.

#### How to Selectively Remove Rows After Review
1. Open `outputs/flagged_rows_review.csv` and inspect the `diagnosis` column.
2. Decide which rows (if any) truly cannot be salvaged and should be excluded.
3. Either pass their `row_index` numbers directly to `v.drop_rows([81, 314, ...])` **or** add a column (e.g., `delete`) marked `"Yes"` in the CSV and call `v.drop_rows("outputs/flagged_rows_review.csv", filter_col="delete")`.
4. Call `v.save()` — `cleaned_db.csv`, `quality_report.csv`, and `quality_summary.csv` are automatically updated, and every removed row is documented in `excluded_rows.csv`.

---

## 5. YAML Schema Specification (`validation_schema_labels.yaml`)

The schema YAML is organized into six top-level sections validated by Pydantic models in `validator/rules.py`:

1. **`global`** (`GlobalConfig`):
   - `null_strings`: list of sentinel strings (`""`, `"Sin Dato"`, `"No reportado"`, `"No se encuentra información en la historia clínica"`, etc.) converted to `pd.NA` globally before column rules execute.
   - `invalid_action`: default action (`"flag"`).
2. **`_anchors`**: reusable YAML anchors (`*month_translation_map`, `*yn_translate_map`, `*binary_indicator`, `*year_base`, `*time_base`, etc.).
3. **`output`** (`OutputConfig`):
   - `keep_columns`: ordered list of the 94 canonical labels kept in `cleaned_db.csv` and `quality_report.csv`.
   - `drop_columns`: optional exclusion list (used only when `keep_columns` is empty).
4. **`variables`** (`dict[str, VariableRule]`): keyed by exact raw KoboToolbox column header. Key `VariableRule` options:
   - `label`, `note`, `dtype` (`int | float | string | categorical | dichotomous | date`), `nullable`
   - `allowed`, `min`, `max`, `max_length`, `pattern`
   - `special_null_values`, `negative_action`
   - `map_values`, `encoding`, `coerce`
   - `fuzzy_match`, `threshold` (default `88`), `canonical`
   - `transformations`: ordered list of transformation names
   - `raw_format`, `output_format`, `dedup_key`, `dedup_normalize`, `invalid_action`
5. **`conditional_imputation`** (`ConditionalImputationConfig`): cascading skip-logic configuration (Section 7).
6. **`cross_column_checks`** (`CrossColumnChecksConfig`): read-only cross-column audit configuration (Section 8).

### Spanish → English Variable & Category Translation Table

For a complete, searchable reference of every variable rename and Spanish-to-English category translation defined in `validation_schema_labels.yaml`, see **[variable_translation_map.csv](variable_translation_map.csv)** (94 rows, in exact `cleaned_db.csv` column order, UTF-8 with BOM for clean accent rendering in Excel and GitHub).

| Column in `variable_translation_map.csv` | Description |
| :--- | :--- |
| `order` | Column position (`1`–`94`) in `cleaned_db.csv`. |
| `spanish_raw_header` | Exact raw Spanish column header from the KoboToolbox `Labels` CSV export. |
| `english_variable_name` | Standardized English `snake_case` column name (`label`) in `cleaned_db.csv`. |
| `dtype` | Declared schema data type (`string`, `categorical`, `int`, `date`). |
| `capture_rule` | Required vs. conditional skip-logic rule (`Obligatoria`, `Condicionada a ...`, or `Opcional / Texto libre`). |
| `spanish_to_english_categories` | All Spanish → English category mappings (`map_values`), e.g. `masculino -> Male \| femenino -> Female`, `si / sí -> Yes \| no -> No`, `0 / 0.0 -> No \| 1 / 1.0 -> Yes`, Spanish months → English months, `identity_document_type`, `area_residence`, `healthcare_system`, `diagnostic_confirmation`, and `autoantibodies`. |
| `allowed_or_canonical_values` | Explicit allowed values or fuzzy-match canonical list size & threshold. |
| `special_null_sentinels` | Unknown sentinel codes converted to `pd.NA` / `pd.NaT` (e.g., `1800`, `1800-01-01`). |
| `description` | Human-readable variable description from the YAML `note` field. |

---

## 6. Transformations Reference (`validator/transformations.py`)

### Registered Pure Transformations (`TRANSFORMATIONS`)

| Key | Behavior |
| :--- | :--- |
| `trim` | Strips leading/trailing whitespace. |
| `uppercase` / `lowercase` | Case normalization. |
| `collapse_spaces` | Collapses runs of whitespace into a single space. |
| `sanitize` | Replaces control chars (`\n`, `\r`, `\t`, `\x00-\x1f`) with a space and collapses runs. |
| `empty_to_null` | Converts post-trim empty strings `""` to `pd.NA`. |
| `smart_title_case` | Title-cases words while keeping Spanish particles (`de`, `del`, `la`, `los`, `y`, etc.) lowercase unless first word. |
| `to_str` | Converts numeric values (`0.0`, `1.0`) to string while preserving `pd.NA`. |
| `to_int` / `to_float` | Coerces to nullable pandas `Int64` / `Float64`. |
| `negative_to_null` | Replaces negative numeric values with `pd.NA`. |
| `to_date` | Parses strings to `datetime64[ns]` (`errors="coerce"`). |
| `extract_year` | Parses `YYYY-MM-DD` dates and extracts 4-digit year string `"YYYY"`. |
| `to_none` | Converts `pd.NA` / `NaN` / `NaT` to Python `None`. |
| `extract_month_name` | Strips trailing `(01)`–`(12)` from Spanish month strings (`"Septiembre (09)"` → `"Septiembre"`). |
| `extract_commune_name` | Strips trailing `(1)`–`(16)` from Medellín commune strings (`"Popular (1)"` → `"Popular"`). |
| `normalize_accents_key` | Lowercase + NFKD accent-stripping for dedup keys. |
| `collapse_spaces_date` | Basic delimiter/comma cleanup for date lists (`;` → `,`, trims dangling commas). |
| `standardize_episode_dates` | Full episode-date list standardization for `year_episode` & `year_episode_dm` (details below). |

### Rule-Context Transformations (handled in `validator.py`)
- **`map_values`**: translates values using `rule.map_values`; unmapped values pass through and are logged as `map_values_no_match`.
- **`encode`**: maps canonical strings to integer codes via `rule.encoding`; unmapped values become `pd.NA` and log `encode_no_match`.
- **`coerce`**: replaces values present in `rule.coerce`; all others pass through silently.

### `standardize_episode_dates` Behavior
Designed specifically for `year_episode` and `year_episode_dm` (target regex: `^(\d{2}/\d{4}(\s*,\s*\d{2}/\d{4})*)?$`):
1. Converts `;` to `,`, removes `*`, strips leading/trailing punctuation noise (`,`, `.`, `|`, `-`).
2. Splits glued `MM/YYYYMM/YYYY` chains (`10/202512/2025` → `10/2025, 12/2025`) and space-separated dates (`06/2023 07/2023` → `06/2023, 07/2023`).
3. Repairs internal month-year commas (`12,2024` → `12/2024`) without breaking compact comma lists (`03/2019,04/2019`).
4. Translates Spanish/English month names (`ene14`, `oct-13`, `may-17`, `abr-22` → `01/2014`, `10/2013`, `05/2017`, `04/2022`).
5. Zero-pads 1-digit months (`5/2015` → `05/2015`) and expands 2-digit years (`04/18` → `04/2018`).
6. Preserves genuine data-entry errors (truncated 3-digit years `04/202`, 5-digit years `04/20263`, `DD/MM/YYYY` entries, `1800`) so `pattern_mismatch` flags them cleanly in `audit_log.csv`.

---

## 7. Cascading Conditional Imputation (`validator/imputation.py`)

Evaluated strictly **top-to-bottom** in Step 13 so parent outcomes propagate into child rules. Each rule applies a 4-branch `case_when()` precedence:

1. **Preserve valid value**: if the child already holds a valid recorded value, keep it unchanged.
2. **Propagation of Missingness**: if **any** parent column is missing (`pd.NA` or `missing_label`), assign `pd.NA` (or `missing_label`) — because applicability cannot be determined when the parent is unknown.
3. **Requirement condition (`when`)**: if all clauses in `when` evaluate to `True`, assign `pd.NA` (real missing value).
4. **Default (`TRUE`)**: otherwise, assign `"Not Applicable"`.

> **Mode Toggle (`missing_label`)**:  
> In `validation_schema_labels.yaml`, `conditional_imputation.missing_label` defaults to `null` (native `pd.NA` → empty cell in CSV, preserving `Int64` on non-conditional numeric columns). Setting `missing_label: "Missing"` switches output to literal `"Missing"` strings across all columns (except `restore_empty_columns`).

### Configured Rule Hierarchy

| Group | Target Column(s) | Required Condition (`when`) |
| :--- | :--- | :--- |
| **1. Identification** | `another_id` | `identity_document_type == "Other ID Document"` |
| **2. Birthplace** | `birth_department`, `municipality_birth` | `country_birth == "Colombia"` |
| **3. Residence** | `department_residence` | `country_residence == "Colombia"` |
| | `municipality_residence` | `country_residence == "Colombia"` & `department_residence == "Antioquia"` |
| | `another_municipality_res` | Above + `municipality_residence == "Residencia fuera del Valle de Aburrá"` |
| | `neighborhood_residence` | Above + `municipality_residence ∈ municipios_amva` *(10 AMVA municipalities + 5 Medellín corregimientos)* |
| | `commune_residence` | Above + `municipality_residence == "Medellín"` |
| | `area_residence`, `healthcare_system` | `country_residence == "Colombia"` |
| **4. Clinical Logic** | `diagnostic_site` | `diagnostic_residency ∈ {"Yes", "No"}` |
| | `insulin_types/0` … `insulin_types/12` | `insulin_therapy == "Yes"` (`target_prefix: "insulin_types/"`) |
| | `another_insulin` | `insulin_therapy == "Yes"` & `insulin_types/11 == "Yes"` |
| | `year_positive_ab_lab`, `time_positive` | `autoantibodies == "Positive"` |
| | `death_date` | `death == "Yes"` *(sentinel `1800-01-01` → `pd.NaT` → `pd.NA`)* |
| **5. Cleanup** | `observations` | `restore_empty_columns`: missing values restored to `""` |

---

## 8. Cross-Column Coherence Checks (`validator/cross_checks.py`)

Executed in Step 14 as **strictly read-only** checks (never modifies `cleaned_db.csv`; all findings go to `audit_log.csv`):

1. **Chronological Consistency (`chronology_gte`)**:
   - **Errors (`[error]`)**: `year_diagnosis`, `year_symptoms`, `year_clinical_debut`, `year_insulin`, `year_consultation`, `year_positive_ab_lab`, and `death_date` (year) must be `>= birthdate_year`.
   - **Warnings (`[warning]`)**: `year_diagnosis >= year_symptoms` and `year_insulin >= year_diagnosis`.
2. **Skip-Logic Violations (`check_skip_logic_violations`)**:
   - Reuses `conditional_imputation.rules` to flag rows where a child column has a valid recorded value even though its parent(s) are known and exclude it.
3. **Name / Surname Overlap (`check_name_surname_overlap`)**:
   - Accent-insensitively flags rows where the last token of `first_name` matches the first token of `last_name` (e.g. `"Juan Pablo"` + `"Pablo Perez"`).
   - Intentionally **read-only** to avoid corrupting legitimate Spanish surnames that coincide with given names (e.g. `"Miguel Angel"` + `"Angel Sanchez"`).

---

## 9. Testing & Extending

### Running the Unit Test Suite

From the repository root or `data_validation_master/`:

```bash
./venv/bin/python -m unittest discover -s data_validation_master/tests -v
```

Test coverage includes:
- `tests/test_conditional_imputation.py`: all 5 conditional groups, multi-level cascade propagation (`pd.NA` and `"Missing"` modes), valid-value preservation, `Int64` dtype retention, ISO date formatting, and `observations` cleanup.
- `tests/test_quality_and_checks.py`: `standardize_episode_dates` (all mechanical repairs, glued dates, typo preservation), read-only cross-column checks, and `quality_report` / `quality_summary` accounting invariants.

### How to Extend Safely

- **Add a new transformation**: implement a pure `Series -> Series` function in `validator/transformations.py`, register it in `TRANSFORMATIONS`, and reference its key in `validation_schema_labels.yaml`.
- **Add a new variable**: add its raw CSV header entry under `variables:` and append its `label` to `output.keep_columns` in `validation_schema_labels.yaml`.
- **Add or adjust a conditional rule**: edit `conditional_imputation.rules` (respecting parent-before-child order) or `conditional_imputation.sets` in `validation_schema_labels.yaml`; `quality_report.csv` and skip-logic violation checks automatically pick it up.
- **Add a new chronology check**: append a `{col, gte, severity}` entry under `cross_column_checks.chronology_gte` in `validation_schema_labels.yaml`.
