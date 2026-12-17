# Report worker

Generates the reports that `POST /api/v1/reports` queues. Runs as an Azure
Container Apps Job: one execution per queue message, then it exits.

```
web app -> REST API (validate, store job, send message) -> Storage Queue "report-jobs"
        -> Container Apps Job (this worker) -> Blob reports/{user_id}/{job_id}/reports.zip
        -> GET /api/v1/reports/{job_id} returns status, progress and a SAS download link
```

## What one execution does

1. Receives one message (the canonical job JSON written by the API) and hides
   it for `VISIBILITY_TIMEOUT_SECONDS` (longer than the job's timeout).
2. Skips it if the job already succeeded (redelivered message).
3. Marks the job `running`, fetches Data / Score / Change for all sites from the
   climate data API (`CLIMATE_API_URL` + `CLIMATE_API_DATA_PATH`, key from Key
   Vault secret `climate-api-key`), builds one PDF per site plus
   `Summary_Data_Tables.pdf` and `Summary_Score_Tables.pdf`, updating
   `progress` after each site, then the same reports as Word files (.docx).
4. Uploads `reports.zip`, marks the job `succeeded`, deletes the message.

On an error the message comes back after `RETRY_DELAY_SECONDS`; after
`MAX_ATTEMPTS` deliveries the job is `failed` and the message goes to
`report-jobs-poison`.

## Reports

The engine is laid out like CSRD_Reporting_System_Website's `apps/engine`:

| `src/report_worker/engine/` | |
|---|---|
| `pdf_report_engine.py` | The PDF report's analysis (old `Report_engine.py` rewritten): the numbers for each site |
| `pdf_generator.py` | PDF reports: HTML templates + WeasyPrint |
| `docx_generator.py` | Word reports: runs `word/` |
| `pdf_jpkg.py` | PDF helpers (old `jpkg.py` rewritten): section workbook, charts, satellite maps |
| `demo.py` | Synthetic climate data (old `demo.py`), used when `CLIMATE_DATA_MOCK` is on |
| `word/` | The website's `Report_engine.py` and `jpkg.py`, copied as is (Streamlit removed): the .docx reports |
| `assets/` | HTML templates, styles, images, `Physical_Risk_Report.xlsx`, `Physical_Risk_Report_template.docx` |
| `__init__.py` | `GENERATORS`: the API's `report_type` -> generator (PDFs, then Word) |

The Physical Risk Report is a port of the old `Report_engine.py` (CSRD_CRS_v1.0)
without Streamlit and without Word: the PDF is written directly from HTML/CSS with
WeasyPrint, styled after the Word template (`assets/style.css`: same cover, page
order, headings, table colours and "Page | N" footer). Per-indicator text (description, impacts, adaptation options) still
comes from `assets/Physical_Risk_Report.xlsx`, one sheet per building type, so
it can be edited in Excel as before.

The Word reports come from the website's own engine, unchanged, in `engine/word/`.
`docx_generator.generate()` writes what the website gave it (`Physical_Risk_Report_Data.nc`,
`_Score.nc`, `_Change.nc` with the `Information` attribute, and a site table with
Latitude, Longitude, Address, Report type), calls
`report_engine('Physical_Risk_Report', ...)`, and adds the `SN..docx` and
`Summary_*.docx` files it saves to the zip. Its maps fetch satellite tiles with
cartopy. The country lookup is skipped (no countries shapefile), so the country is
Unknown.

## Local run

```bash
pip install -e ".[dev]"
pytest

# Build reports from *_Data.nc / *_Score.nc / *_Change.nc files instead of the API,
# against Azurite (UseDevelopmentStorage=true):
export REPORT_STORAGE_CONNECTION_STRING="UseDevelopmentStorage=true"
export CLIMATE_DATA_DIR=tests/data REPORT_BASEMAPS=false
python -m report_worker
```

### Climate data from CI

`ci_data.py` turns a CI data request response (request ID → variable → records
with `Values / Changes / Scores`, years × columns) into the same Data / Score /
Change datasets `/api/v3/app` returns, so both report engines run unchanged. The
conversion names no variable: each `ColName` becomes a dimension (`Cols` its
values), `Hrs` an `hrs` dimension, and everything is kept except variables,
scenarios and years that were not asked for. The engines pick what the report
needs (ari 100, hrs 24 ...) as they do with the API. CI names that differ from the
API's are mapped in `DIM_NAMES` and `VARIABLE_NAMES`.

`CLIMATE_DATA_CI_VERSION` (`v1` or `v2`) picks the CI data request version. Each
version has its own bundled response, fetch function (`fetch_ci_v1_response`,
`fetch_ci_v2_response`) and entry point (`get_ci_v1_climate_data`,
`get_ci_v2_climate_data`); they share the conversion while the output format is the
same. The fetch functions read a local file for now (`CLIMATE_DATA_CI_FILE`
overrides the bundled one) and are what to replace when the worker calls CI directly.

`src/report_worker/data/ci_v1_12v_sample.json` and `ci_v2_12v_sample.json` are the
CI v1 and v2 output for Hamilton for the 12 report variables (SSP 126/245/585,
2005/2030/2050/2070). v1 uses global data (WorldClim, CPC ...), v2 NZ regional data
(MetService hindcast) for the chronic variables; v2 has no Monthly_Mean_Precipitation
scores (-9999, shown as -N/A-). CI returns 9 of the 12 variables: no Heating_Degree_Days, KBDI_Fire_Risk or Monthly_Relative_Humidity.
Their records have three column types (`ColName`): `Month`, `ARI` (with or without
`Hrs`) and `Value` / `value` (one number a year, no dimension).
A one-asset response is used for every site of the job; the report shows only the
variables, scenarios and years the response holds, and no site information
(`/index`). Dev uses v2 (`climate_data_ci_version` in `meta/env/dev.tfvars`).

## Settings (environment variables)

| Variable | Default | |
|---|---|---|
| REPORT_STORAGE_CONNECTION_STRING | | Set by Terraform (job secret `queue-connection`) |
| REPORT_STORAGE_ACCOUNT_URL / REPORT_QUEUE_ACCOUNT_URL | | Set by Terraform |
| REPORT_CONTAINER_NAME / REPORT_QUEUE_NAME | reports / report-jobs | |
| MANAGED_IDENTITY_CLIENT_ID | | The job's user-assigned identity, set by Terraform |
| CLIMATE_API_URL | | Base URL of the ClimateHub climate data API (v3) |
| CLIMATE_API_DATA_PATH | /api/v3/app | Data / Score / Change datasets |
| CLIMATE_API_KEY | | From Key Vault secret `climate-api-key`; sent as `key` and `X-API-Key` |
| CLIMATE_API_EMAIL | | Email of the account the key belongs to (required by /api/v3/app) |
| CLIMATE_API_INDEX_PATH | /api/v3/index | Per-site information (elevation, climate zone ...); empty to skip |
| CLIMATE_DATA_MOCK | false | Synthetic data (`report_worker.engine.demo`, from the website's demo mode) instead of the API |
| CLIMATE_DATA_CI_VERSION | | `v1` or `v2`: climate data from that CI data request version's response instead of the API or the mock. Takes precedence over CLIMATE_DATA_MOCK |
| CLIMATE_DATA_CI_FILE | | Another CI response (JSON) than the version's bundled one: a path, or a file in `src/report_worker/data`. Set alone, it is read as v1 |
| VISIBILITY_TIMEOUT_SECONDS | 14400 | Must exceed the job's replica timeout |
| MAX_ATTEMPTS / RETRY_DELAY_SECONDS | 3 / 60 | |
| REPORT_BASEMAPS | true | Satellite maps on the cover (Esri World Imagery) |
| REPORT_WORD | true | Also build the Word (.docx) reports with the website engine |
