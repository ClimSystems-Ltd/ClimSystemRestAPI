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
API's are mapped in `DIM_NAMES` and `VARIABLE_NAMES`. `fetch_ci_response` gets the response: it reads `CLIMATE_DATA_CI_FILE`
for now, and is the one function to replace when the worker calls CI directly.

`src/report_worker/data/ci_12v_sample.json` is the CI v1 output for Hamilton for
the 12 report variables (SSP 126/245/585, 2005/2030/2050/2070). CI returns 9 of
them: no Heating_Degree_Days, KBDI_Fire_Risk or Monthly_Relative_Humidity.
Its records have three column types (`ColName`): `Month`, `ARI` (with or without
`Hrs`) and `Value` (one number a year, no dimension).
A one-asset response is used for every site of the job; the report shows only the
variables, scenarios and years the response holds, and no site information
(`/index`). Dev uses it (`climate_data_ci_file` in `meta/env/dev.tfvars`).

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
| CLIMATE_DATA_CI_FILE | | A CI data request response (JSON) instead of the API or the mock: a path, or a file in `src/report_worker/data` (`ci_12v_sample.json`). Takes precedence over CLIMATE_DATA_MOCK |
| VISIBILITY_TIMEOUT_SECONDS | 14400 | Must exceed the job's replica timeout |
| MAX_ATTEMPTS / RETRY_DELAY_SECONDS | 3 / 60 | |
| REPORT_BASEMAPS | true | Satellite maps on the cover (Esri World Imagery) |
| REPORT_WORD | true | Also build the Word (.docx) reports with the website engine |
