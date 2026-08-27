# COVID-19 Demographic Analytics Platform — Implementation Plan

## Overview

This document is the complete, stepwise implementation guide for building the COVID-19 Demographic Analytics Platform. It covers environment setup, data acquisition, ETL pipeline, warehouse design, feature engineering, dashboards, machine learning models, and reporting.

**Estimated total effort:** 8–12 weeks (solo analyst) / 4–6 weeks (2-person team)  
**Stack:** Python · DuckDB · Parquet · Plotly Dash · Scikit-Learn · XGBoost · Quarto

---

## Phase 1 — Environment & Repository Setup

**Estimated time: 1–2 days**

### Step 1.1 — Create project directory structure

```
covid-analytics/
├── data/
│   ├── raw/                  # Downloaded source files (gitignored)
│   ├── processed/            # Cleaned Parquet files
│   └── warehouse/            # DuckDB database file
├── etl/
│   ├── 01_cdc_cases.py
│   ├── 02_vaers_data.py
│   ├── 03_vaers_symptoms.py
│   ├── 04_vaers_vax.py
│   ├── 05_hhs_hospital.py
│   ├── 06_nchs_mortality.py
│   └── utils.py
├── warehouse/
│   ├── schema.sql
│   └── load.py
├── features/
│   └── engineer.py
├── dashboards/
│   ├── app.py
│   ├── pages/
│   │   ├── demographic.py
│   │   ├── outcomes.py
│   │   ├── vaccine.py
│   │   ├── symptoms.py
│   │   ├── geographic.py
│   │   └── advanced.py
│   └── components/
├── models/
│   ├── train_mortality.py
│   ├── train_hospitalization.py
│   ├── train_adverse_event.py
│   └── shap_explain.py
├── reports/
│   └── executive_summary.qmd
├── notebooks/
│   └── eda.ipynb
├── requirements.txt
└── README.md
```

### Step 1.2 — Create Python virtual environment

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Step 1.3 — Install dependencies

```
# requirements.txt
pandas==2.2.2
polars==0.20.31
duckdb==0.10.3
pyarrow==16.0.0
plotly==5.22.0
dash==2.17.0
dash-bootstrap-components==1.6.0
scikit-learn==1.5.0
xgboost==2.0.3
lightgbm==4.3.0
catboost==1.2.5
shap==0.45.1
networkx==3.3
requests==2.32.3
tqdm==4.66.4
quarto           # install separately via quarto.org
```

### Step 1.4 — Configure `.gitignore`

Add `data/raw/`, `data/warehouse/`, `.venv/`, and `__pycache__/` to `.gitignore`. Raw data files are too large for version control.

---

## Phase 2 — Data Acquisition

**Estimated time: 2–3 days**

### Step 2.1 — Download CDC Case Surveillance data

- Source: [https://data.cdc.gov/Case-Surveillance/COVID-19-Case-Surveillance-Public-Use-Data/vbim-akqf](https://data.cdc.gov/Case-Surveillance/COVID-19-Case-Surveillance-Public-Use-Data/vbim-akqf)
- Format: CSV (~3–5 GB compressed)
- Key fields to retain: `case_month`, `res_state`, `age_group`, `sex`, `race_ethnicity_combined`, `hosp_yn`, `icu_yn`, `death_yn`, `underlying_conditions_yn`
- Save to: `data/raw/cdc_cases.csv`

### Step 2.2 — Download VAERS files

- Source: [https://vaers.hhs.gov/data/datasets.html](https://vaers.hhs.gov/data/datasets.html)
- Download all three annual CSV bundles (2020, 2021, 2022, 2023, 2024):
  - `{YEAR}VAERSDATA.csv`
  - `{YEAR}VAERSSYMPTOMS.csv`
  - `{YEAR}VAERSVAX.csv`
- Also download the non-domestic files if global reporting scope is desired
- Save to: `data/raw/vaers/`

> **Note:** VAERS updated its public data release in May 2025. Download the latest ZIP from the datasets page — do not rely on third-party mirrors.

### Step 2.3 — Download HHS Hospital Capacity data

- Source: [https://healthdata.gov/Hospital/COVID-19-Reported-Patient-Impact-and-Hospital-Capa/uqq2-txqb](https://healthdata.gov/Hospital/COVID-19-Reported-Patient-Impact-and-Hospital-Capa/uqq2-txqb)
- Format: CSV
- Save to: `data/raw/hhs_hospital.csv`

### Step 2.4 — Download NCHS Provisional Death Counts

- Source: [https://data.cdc.gov/NCHS/Provisional-COVID-19-Death-Counts-by-Sex-Age-and-/9bhg-hcku](https://data.cdc.gov/NCHS/Provisional-COVID-19-Death-Counts-by-Sex-Age-and-/9bhg-hcku)
- Format: CSV
- Save to: `data/raw/nchs_deaths.csv`

### Step 2.5 — Verify file integrity

```python
# In notebooks/eda.ipynb — quick row count checks
import pandas as pd
for f in ['cdc_cases.csv', 'hhs_hospital.csv', 'nchs_deaths.csv']:
    df = pd.read_csv(f'data/raw/{f}', nrows=5)
    print(f, df.shape, df.columns.tolist())
```

---

## Phase 3 — ETL Pipeline

**Estimated time: 5–7 days**

Each ETL script follows the same pattern: read raw CSV → clean and normalise → write Parquet to `data/processed/`. Run scripts in numbered order.

### Step 3.1 — Shared utilities (`etl/utils.py`)

```python
import polars as pl

AGE_BINS = ['0-17', '18-29', '30-44', '45-59', '60-74', '75+']

def standardise_age_group(series: pl.Series) -> pl.Series:
    """Map varied age strings to standard DIM_AGE buckets."""
    mapping = {
        '0 - 17 years': '0-17',
        '18 to 29 years': '18-29',
        '30 to 49 years': '30-44',   # CDC uses wider bucket; split not possible
        '50 to 64 years': '45-59',
        '65+ years': '60-74',        # Will be refined with NCHS data
    }
    return series.replace(mapping).fill_null('Unknown')

def normalise_yn(series: pl.Series) -> pl.Series:
    """Convert 'Yes'/'No'/'Unknown'/'Missing' to 1/0/null."""
    return (
        series
        .replace({'Yes': '1', 'No': '0'})
        .cast(pl.Int8, strict=False)
    )

def normalise_manufacturer(series: pl.Series) -> pl.Series:
    mfr_map = {
        'PFIZER\\BIONTECH': 'Pfizer',
        'PFIZER-BIONTECH': 'Pfizer',
        'MODERNA': 'Moderna',
        'JANSSEN': 'Janssen',
    }
    return series.str.to_uppercase().replace(mfr_map).fill_null('Other/Unknown')
```

### Step 3.2 — CDC Case Surveillance ETL (`etl/01_cdc_cases.py`)

Key transformations:
- Retain only the 10 core fields listed in Step 2.1
- Apply `standardise_age_group()` to `age_group`
- Apply `normalise_yn()` to `hosp_yn`, `icu_yn`, `death_yn`
- Standardise `sex` to `Male / Female / Unknown`
- Standardise `race_ethnicity_combined` to the six DIM_RACE categories
- Drop rows where both `hosp_yn` and `death_yn` are null (uninformative records)
- Parse `case_month` as a proper date (`YYYY-MM-01`)
- Write output: `data/processed/cdc_cases.parquet`

```python
import polars as pl
from utils import standardise_age_group, normalise_yn

df = pl.read_csv('data/raw/cdc_cases.csv', infer_schema_length=10000)

df = (df
    .rename({c: c.lower() for c in df.columns})
    .select(['case_month','res_state','age_group','sex',
             'race_ethnicity_combined','hosp_yn','icu_yn',
             'death_yn','underlying_conditions_yn'])
    .with_columns([
        standardise_age_group(pl.col('age_group')).alias('age_group'),
        normalise_yn(pl.col('hosp_yn')).alias('hosp_yn'),
        normalise_yn(pl.col('icu_yn')).alias('icu_yn'),
        normalise_yn(pl.col('death_yn')).alias('death_yn'),
        pl.col('case_month').str.to_date('%Y-%m').alias('case_month'),
    ])
    .filter(~(pl.col('hosp_yn').is_null() & pl.col('death_yn').is_null()))
)

df.write_parquet('data/processed/cdc_cases.parquet')
print(f"CDC cases written: {df.shape[0]:,} rows")
```

### Step 3.3 — VAERS Data ETL (`etl/02_vaers_data.py`)

Key transformations:
- Concatenate annual VAERSDATA files (2020–2024)
- Retain: `VAERS_ID`, `AGE_YRS`, `SEX`, `STATE`, `DIED`, `HOSPITAL`, `DISABLE`, `RECOVD`, `ER_VISIT`, `NUMDAYS` (onset interval), `RPT_DATE`
- Normalise `SEX` to `Male / Female / Unknown`
- Cap `AGE_YRS` outliers (>120 → null)
- Parse `RPT_DATE` as date
- Write output: `data/processed/vaers_data.parquet`

### Step 3.4 — VAERS Symptoms ETL (`etl/03_vaers_symptoms.py`)

Key transformations:
- Concatenate annual VAERSSYMPTOMS files
- Pivot SYMPTOM1–SYMPTOM5 into long format (one row per symptom per report)
- Drop null symptom entries
- Normalise symptom strings: strip whitespace, title-case
- Write output: `data/processed/vaers_symptoms_long.parquet`

```python
# Pivot wide-to-long
symptoms_long = df.unpivot(
    on=['SYMPTOM1','SYMPTOM2','SYMPTOM3','SYMPTOM4','SYMPTOM5'],
    index='VAERS_ID',
    value_name='symptom'
).filter(pl.col('symptom').is_not_null())
```

### Step 3.5 — VAERS Vaccine ETL (`etl/04_vaers_vax.py`)

Key transformations:
- Concatenate annual VAERSVAX files
- **Filter to COVID-19 vaccines only:** `VAX_TYPE == 'COVID19'`
- Apply `normalise_manufacturer()` to `VAX_MANU`
- Retain: `VAERS_ID`, `VAX_NAME`, `VAX_MANU` (as `manufacturer`), `VAX_LOT`, `VAX_DOSE_SERIES`
- Write output: `data/processed/vaers_vax_covid.parquet`

> **Critical:** Filter before joining. One VAERS_ID can have multiple VAERSVAX rows if multiple vaccines were administered. Filtering to COVID19 type first prevents double-counting.

### Step 3.6 — HHS Hospital Capacity ETL (`etl/05_hhs_hospital.py`)

Key transformations:
- Parse `collection_week` as date
- Retain: `hospital_pk`, `state`, `collection_week`, `inpatient_beds_used_covid`, `staffed_icu_adult_patients_confirmed_covid`, `total_adult_patients_hospitalized_confirmed_covid`
- Aggregate to state + week level (sum across facilities)
- Write output: `data/processed/hhs_hospital.parquet`

### Step 3.7 — NCHS Mortality ETL (`etl/06_nchs_mortality.py`)

Key transformations:
- Retain: `Data As Of`, `Start Date`, `End Date`, `State`, `Sex`, `Age Group`, `COVID-19 Deaths`, `Total Deaths`, `Pneumonia and COVID-19 Deaths`
- Standardise age groups to DIM_AGE buckets
- Standardise state names to two-letter codes
- Write output: `data/processed/nchs_mortality.parquet`

---

## Phase 4 — Warehouse Construction

**Estimated time: 2–3 days**

### Step 4.1 — Define schema (`warehouse/schema.sql`)

```sql
-- Dimension tables
CREATE TABLE dim_age (
    age_id      INTEGER PRIMARY KEY,
    age_group   VARCHAR NOT NULL,    -- '0-17', '18-29', etc.
    age_min     INTEGER,
    age_max     INTEGER
);

CREATE TABLE dim_gender (
    gender_id   INTEGER PRIMARY KEY,
    gender      VARCHAR NOT NULL     -- 'Male', 'Female', 'Unknown'
);

CREATE TABLE dim_race (
    race_id     INTEGER PRIMARY KEY,
    race        VARCHAR NOT NULL
);

CREATE TABLE dim_vaccine (
    vaccine_id      INTEGER PRIMARY KEY,
    vax_name        VARCHAR,
    manufacturer    VARCHAR,         -- 'Pfizer', 'Moderna', 'Janssen', 'Other/Unknown'
    vax_type        VARCHAR
);

CREATE TABLE dim_symptom (
    symptom_id  INTEGER PRIMARY KEY,
    symptom     VARCHAR NOT NULL UNIQUE
);

CREATE TABLE dim_location (
    location_id INTEGER PRIMARY KEY,
    state_code  VARCHAR(2),
    state_name  VARCHAR,
    region      VARCHAR
);

-- Fact tables
CREATE TABLE fact_covid_cases (
    case_id         BIGINT PRIMARY KEY,
    case_month      DATE,
    location_id     INTEGER REFERENCES dim_location(location_id),
    age_id          INTEGER REFERENCES dim_age(age_id),
    gender_id       INTEGER REFERENCES dim_gender(gender_id),
    race_id         INTEGER REFERENCES dim_race(race_id),
    hosp_yn         TINYINT,         -- 1/0/null
    icu_yn          TINYINT,
    death_yn        TINYINT,
    underlying_yn   TINYINT
);

CREATE TABLE fact_vaccine_events (
    event_id        BIGINT PRIMARY KEY,
    vaers_id        BIGINT NOT NULL,
    rpt_date        DATE,
    age_id          INTEGER REFERENCES dim_age(age_id),
    gender_id       INTEGER REFERENCES dim_gender(gender_id),
    location_id     INTEGER REFERENCES dim_location(location_id),
    vaccine_id      INTEGER REFERENCES dim_vaccine(vaccine_id),
    died            TINYINT,
    hospital        TINYINT,
    disable         TINYINT,
    recovered       TINYINT,
    er_visit        TINYINT,
    onset_days      INTEGER
);

CREATE TABLE fact_vaccine_symptoms (
    vaers_id    BIGINT,
    symptom_id  INTEGER REFERENCES dim_symptom(symptom_id),
    PRIMARY KEY (vaers_id, symptom_id)
);

CREATE TABLE fact_hospital_capacity (
    capacity_id         BIGINT PRIMARY KEY,
    collection_week     DATE,
    location_id         INTEGER REFERENCES dim_location(location_id),
    covid_inpatient     INTEGER,
    covid_icu           INTEGER,
    covid_admissions    INTEGER
);

CREATE TABLE fact_mortality (
    mortality_id    BIGINT PRIMARY KEY,
    period_start    DATE,
    period_end      DATE,
    location_id     INTEGER REFERENCES dim_location(location_id),
    age_id          INTEGER REFERENCES dim_age(age_id),
    gender_id       INTEGER REFERENCES dim_gender(gender_id),
    covid_deaths    INTEGER,
    total_deaths    INTEGER
);
```

### Step 4.2 — Load warehouse (`warehouse/load.py`)

```python
import duckdb
import polars as pl

con = duckdb.connect('data/warehouse/covid_analytics.duckdb')
con.execute(open('warehouse/schema.sql').read())

# Load dimensions first
con.execute("INSERT INTO dim_age VALUES (1,'0-17',0,17),(2,'18-29',18,29), ...")

# Load facts from Parquet directly — DuckDB reads Parquet natively
con.execute("""
    INSERT INTO fact_covid_cases
    SELECT * FROM read_parquet('data/processed/cdc_cases.parquet')
""")
con.close()
```

### Step 4.3 — Validate row counts and null rates

```sql
-- Run after loading
SELECT
    'fact_covid_cases'      AS tbl, COUNT(*) AS rows FROM fact_covid_cases
UNION ALL SELECT 'fact_vaccine_events',  COUNT(*) FROM fact_vaccine_events
UNION ALL SELECT 'fact_hospital_capacity', COUNT(*) FROM fact_hospital_capacity
UNION ALL SELECT 'fact_mortality',        COUNT(*) FROM fact_mortality;

-- Check null rate on key outcome columns
SELECT
    AVG(hosp_yn IS NULL)  AS hosp_null_pct,
    AVG(death_yn IS NULL) AS death_null_pct
FROM fact_covid_cases;
```

---

## Phase 5 — Feature Engineering

**Estimated time: 2 days**

All features are computed in `features/engineer.py` and written to `data/processed/features_*.parquet`.

### Step 5.1 — Case-level outcome features

```python
# From fact_covid_cases joined with dimensions
features_cases = con.execute("""
    SELECT
        c.*,
        a.age_group,
        g.gender,
        r.race,
        l.state_code,
        -- Derived rates at group level
        AVG(c.hosp_yn)  OVER (PARTITION BY a.age_id)  AS hosp_rate_by_age,
        AVG(c.death_yn) OVER (PARTITION BY a.age_id)  AS mort_rate_by_age,
        AVG(c.icu_yn)   OVER (PARTITION BY a.age_id)  AS icu_rate_by_age,
        -- Severity score: 0=mild, 1=hosp, 2=ICU, 3=death
        CASE
            WHEN c.death_yn = 1 THEN 3
            WHEN c.icu_yn   = 1 THEN 2
            WHEN c.hosp_yn  = 1 THEN 1
            ELSE 0
        END AS severity_score
    FROM fact_covid_cases c
    JOIN dim_age      a ON c.age_id      = a.age_id
    JOIN dim_gender   g ON c.gender_id   = g.gender_id
    JOIN dim_race     r ON c.race_id     = r.race_id
    JOIN dim_location l ON c.location_id = l.location_id
""").pl()
```

### Step 5.2 — Vaccine adverse event features

- `symptom_count`: count of distinct symptoms per VAERS_ID
- `adverse_event_score`: composite severity (died=4, disabled=3, hospitalised=2, ER=1, recovered=0)
- `onset_category`: bucket `onset_days` into `<1d / 1-3d / 4-7d / 8-30d / 30d+`

### Step 5.3 — Symptom co-occurrence matrix

```python
import pandas as pd
from itertools import combinations

# Build pairwise co-occurrence counts
symptom_pairs = con.execute("""
    SELECT a.symptom_id AS s1, b.symptom_id AS s2, COUNT(*) AS co_count
    FROM fact_vaccine_symptoms a
    JOIN fact_vaccine_symptoms b
      ON a.vaers_id = b.vaers_id AND a.symptom_id < b.symptom_id
    GROUP BY 1, 2
    HAVING COUNT(*) > 50
    ORDER BY co_count DESC
""").df()

symptom_pairs.to_parquet('data/processed/symptom_cooccurrence.parquet')
```

### Step 5.4 — Geographic aggregates

- State-level: case rate, hospitalisation rate, mortality rate, vaccine adverse event rate
- These become the inputs for Dashboard 5 choropleth maps

---

## Phase 6 — Dashboards

**Estimated time: 5–7 days**

All dashboards use Plotly Dash with a shared DuckDB connection. Use `dash-bootstrap-components` for layout.

### Step 6.1 — App entry point (`dashboards/app.py`)

```python
import dash
import duckdb
import dash_bootstrap_components as dbc

app = dash.Dash(__name__, use_pages=True, external_stylesheets=[dbc.themes.BOOTSTRAP])
con = duckdb.connect('data/warehouse/covid_analytics.duckdb', read_only=True)

app.layout = dbc.Container([
    dbc.NavbarSimple(brand="COVID-19 Analytics", color="dark", dark=True),
    dash.page_container
], fluid=True)

if __name__ == '__main__':
    app.run(debug=True)
```

### Step 6.2 — Dashboard 1: Demographic Overview

Charts to implement:
- Age distribution bar chart (% of cases by age group)
- Gender distribution pie/donut chart
- Race/ethnicity distribution bar chart with confidence intervals
- Filter controls: date range slider, state dropdown

### Step 6.3 — Dashboard 2: Outcomes

Charts to implement:
- Hospitalisation rate by age group (grouped bar)
- ICU admission rate by age group
- Mortality rate by age group
- Mortality rate by gender
- Outcome trends over time (line chart, monthly)

### Step 6.4 — Dashboard 3: Vaccine Analytics

Charts to implement:
- Adverse event report count by manufacturer (normalised per 100k doses where dose data is available)
- Death reports by manufacturer
- Hospitalisation reports by manufacturer
- Severity score distribution by manufacturer (violin or box plot)

> **Mandatory disclaimer component** — display on every vaccine chart:
> *"VAERS reports are unverified and do not imply vaccine causation. Report counts reflect reporting volume, not adverse event rates."*

### Step 6.5 — Dashboard 4: Symptom Analytics

Charts to implement:
- Top 20 symptoms bar chart (by report count)
- Symptom heatmap (symptom × manufacturer, intensity = report count)
- Symptom network graph (NetworkX → Plotly scatter traces, nodes = symptoms, edges = co-occurrence)
- Symptom-vaccine relationship treemap

### Step 6.6 — Dashboard 5: Geographic Analytics

Charts to implement:
- US choropleth: cases per 100k by state (Plotly `choropleth`)
- US choropleth: deaths per 100k by state
- Hospital burden map: ICU occupancy % by state
- State comparison table (sortable)

### Step 6.7 — Dashboard 6: Advanced Analytics

- SHAP summary plot (beeswarm) for mortality model
- SHAP summary plot for hospitalisation model
- Interactive prediction form: input demographics → model outputs probability
- Symptom cluster visualisation (PCA/UMAP 2D scatter, coloured by cluster label)

---

## Phase 7 — Machine Learning Models

**Estimated time: 5–6 days**

### Step 7.1 — Prepare ML datasets

```python
# For mortality prediction — from features_cases.parquet
# Target: death_yn (binary)
# Features: age_group (encoded), gender, race, state, hosp_yn, icu_yn,
#           underlying_yn, case_month (month number), severity_score

from sklearn.model_selection import train_test_split
from sklearn.preprocessing import OrdinalEncoder

X = features[['age_group','gender','race','state_code',
               'hosp_yn','icu_yn','underlying_yn','month_num']]
y = features['death_yn']

# Stratified split to preserve class balance
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, stratify=y, random_state=42
)
```

> **Important:** Train on a stratified sample (5–10% of 10M rows is sufficient) for speed. Validate that sample distributions match the full dataset before proceeding.

### Step 7.2 — Mortality prediction model (`models/train_mortality.py`)

```python
import xgboost as xgb
from sklearn.metrics import roc_auc_score, classification_report

model = xgb.XGBClassifier(
    n_estimators=500,
    max_depth=6,
    learning_rate=0.05,
    subsample=0.8,
    colsample_bytree=0.8,
    scale_pos_weight=(y_train==0).sum() / (y_train==1).sum(),  # class imbalance
    eval_metric='auc',
    early_stopping_rounds=20,
    random_state=42
)
model.fit(X_train_enc, y_train,
          eval_set=[(X_test_enc, y_test)],
          verbose=50)

print("Test AUC:", roc_auc_score(y_test, model.predict_proba(X_test_enc)[:,1]))
model.save_model('models/mortality_xgb.json')
```

### Step 7.3 — Hospitalisation prediction model

Same architecture as mortality model. Target: `hosp_yn`. Add `case_month` as a temporal feature to capture wave effects.

### Step 7.4 — Severe adverse event prediction model

Target: `adverse_event_score >= 2` (hospitalised or worse). Features: `age_group`, `gender`, `manufacturer`, `vax_dose_series`, `onset_category`, `symptom_count`.

### Step 7.5 — SHAP explanations (`models/shap_explain.py`)

```python
import shap

explainer = shap.TreeExplainer(model)
shap_values = explainer.shap_values(X_test_enc[:5000])  # sample for speed

# Summary plot — save as PNG for dashboard embedding
shap.summary_plot(shap_values, X_test_enc[:5000], show=False)
plt.savefig('dashboards/assets/shap_mortality.png', bbox_inches='tight', dpi=150)
```

### Step 7.6 — Symptom clustering

```python
from sklearn.decomposition import TruncatedSVD
from sklearn.cluster import KMeans
from sklearn.preprocessing import normalize

# Build symptom presence matrix (VAERS_ID × symptom, binary)
# SVD for dimensionality reduction, then KMeans
svd = TruncatedSVD(n_components=50, random_state=42)
X_reduced = svd.fit_transform(symptom_matrix)

kmeans = KMeans(n_clusters=8, random_state=42)
labels = kmeans.fit_predict(normalize(X_reduced))

# UMAP to 2D for visualisation
import umap
embedding = umap.UMAP(n_components=2, random_state=42).fit_transform(X_reduced)
```

---

## Phase 8 — Reporting

**Estimated time: 2–3 days**

### Step 8.1 — Quarto executive report (`reports/executive_summary.qmd`)

Structure:
1. Executive summary (1 page)
2. Demographic burden — who was most affected
3. Outcome analysis — hospitalisation, ICU, mortality by group
4. Vaccine safety signals — VAERS findings with appropriate caveats
5. Geographic analysis — state-level burden maps
6. Predictive modelling — top risk factors (SHAP)
7. Methodology and data limitations
8. Appendix — data dictionaries

Render command:
```bash
quarto render reports/executive_summary.qmd --to pdf
quarto render reports/executive_summary.qmd --to html
```

### Step 8.2 — Jupyter EDA notebook (`notebooks/eda.ipynb`)

Maintain a living notebook covering:
- Raw data profiling (missingness, distributions)
- ETL validation queries
- Model performance metrics
- Ad-hoc analyses

---

## Phase 9 — Testing & Validation

**Estimated time: 2 days**

### Step 9.1 — Data quality checks

For every processed Parquet file, assert:
- Row count is within expected range
- No duplicate primary keys
- Null rate on key columns is below threshold
- Date ranges are plausible (2020–2024)
- Categorical values are within allowed sets

### Step 9.2 — Warehouse integrity checks

```sql
-- Check for orphan foreign keys
SELECT COUNT(*) FROM fact_covid_cases
WHERE age_id NOT IN (SELECT age_id FROM dim_age);

-- Outcome rate sanity checks (should be <0.1 for death_yn)
SELECT AVG(death_yn) FROM fact_covid_cases WHERE death_yn IS NOT NULL;
```

### Step 9.3 — Dashboard smoke tests

- All pages load without errors
- Filters update charts correctly
- Choropleth renders all 50 states
- VAERS disclaimer is present on every vaccine chart

### Step 9.4 — Model validation

- AUC > 0.75 on test set for all three models
- SHAP values sum approximately to model output (sanity check)
- No data leakage: ensure `hosp_yn` is not used as a feature in the mortality model when `death_yn` is the target and vice versa

---

## Phase 10 — Deployment

**Estimated time: 1–2 days**

### Step 10.1 — Local deployment

```bash
python dashboards/app.py
# Dashboard available at http://localhost:8050
```

### Step 10.2 — Production options

| Option | Use case | Notes |
|--------|----------|-------|
| Render.com | Simple cloud hosting | Free tier available; suitable for research sharing |
| AWS EC2 | Full control | Deploy with gunicorn + nginx |
| Docker | Reproducible environment | Containerise with `python:3.11-slim` base |
| Hugging Face Spaces | Public research sharing | Dash app supported natively |

### Step 10.3 — Docker deployment (optional)

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
EXPOSE 8050
CMD ["gunicorn", "dashboards.app:server", "-b", "0.0.0.0:8050"]
```

---

## Milestone Summary

| Phase | Deliverable | Target completion |
|-------|-------------|-------------------|
| 1 | Environment + repo structure | Day 2 |
| 2 | All raw data downloaded and verified | Day 5 |
| 3 | ETL pipeline: all 6 scripts complete | Day 12 |
| 4 | DuckDB warehouse loaded and validated | Day 15 |
| 5 | Feature engineering complete | Day 17 |
| 6 | All 6 dashboards live (local) | Day 24 |
| 7 | 3 ML models trained + SHAP explained | Day 30 |
| 8 | Quarto executive report rendered | Day 33 |
| 9 | Testing and validation pass | Day 35 |
| 10 | Deployed (cloud or Docker) | Day 37 |

---

## Key Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| CDC/VAERS data schema changes between downloads | Pin download date; document schema version in README |
| VAERS missingness in manufacturer field | Map unknowns to 'Other/Unknown'; report null rate in dashboard |
| Class imbalance in ML targets (rare deaths) | Use `scale_pos_weight` in XGBoost; evaluate with AUC not accuracy |
| VAERS misinterpretation by stakeholders | Mandatory disclaimer on every vaccine chart; caveat in executive report |
| DuckDB memory pressure at full scale | Use Polars lazy evaluation in ETL; run DuckDB queries with `LIMIT` during development |
| Race/ethnicity missingness in CDC data | Report coverage rate; do not impute; exclude from models unless coverage >60% |

---

## Data Disclaimer

VAERS data is a passive surveillance system. Reports are submitted voluntarily and are unverified. An adverse event listed in VAERS does not imply the vaccine caused the event. All vaccine-related analyses in this platform must be interpreted alongside denominator data (doses administered) and in the context of peer-reviewed safety literature. The platform is intended for research and public health analysis, not clinical decision-making.
