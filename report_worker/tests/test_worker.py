import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import xarray as xr

from report_worker.climate_data import ClimateApiClient, load_from_dir
from report_worker.config import WorkerSettings
from report_worker.engine.pdf_jpkg import building_types, section_blocks, section_items
from report_worker.engine.pdf_report_engine import PHYSICAL_RISK_VARIABLES, analyse_site, fmt_range, fmt_score
from report_worker.worker import run_once

DATA = Path(__file__).parent / "data"
API_TYPES = Path(__file__).parents[2] / "src/climsystem_restapi/services/report_types.py"
JOB_ID = "0123456789abcdef0123456789abcdef"


def make_job(n_sites=1):
    return {
        "schema_version": 1,
        "job_id": JOB_ID,
        "report_type": "physical_risk_report",
        "user_id": "user-1",
        "options": {"ssp": [126, 245, 585], "years": [2005, 2030, 2050, 2070]},
        "sites": [
            {
                "index": i,
                "name": f"Site {i + 1}",
                "lat": -37.787,
                "lon": 175.2793,
                "properties": {"building_type": "store"},
            }
            for i in range(n_sites)
        ],
    }


class FakeStorage:
    def __init__(self, messages):
        self.messages = list(messages)
        self.blobs = {}
        self.files = {}
        self.deleted = []
        self.poisoned = []
        self.retried = []

    def receive(self):
        return self.messages.pop(0) if self.messages else None

    def get_json(self, name):
        return self.blobs.get(name)

    def put_json(self, name, payload):
        self.blobs[name] = json.loads(json.dumps(payload, default=str))

    def upload_file(self, name, path, content_type):
        self.files[name] = Path(path).read_bytes()

    def delete(self, message):
        self.deleted.append(message.id)

    def retry_later(self, message):
        self.retried.append(message.id)

    def to_poison(self, message):
        self.poisoned.append(message.id)


def message(job, dequeue_count=1):
    return SimpleNamespace(id="m1", content=json.dumps(job), dequeue_count=dequeue_count)


@pytest.fixture
def settings(tmp_path):
    return WorkerSettings(climate_data_dir=str(DATA), report_basemaps=False, report_word=False, work_dir=str(tmp_path))


def test_worker_generates_zip_and_marks_success(settings):
    storage = FakeStorage([message(make_job())])

    assert run_once(settings, storage) == 0

    status = storage.blobs[f"user-1/{JOB_ID}/status.json"]
    assert status["status"] == "succeeded"
    assert status["progress"] == {"done": 1, "total": 1}
    assert status["output_blob"] == "reports.zip"
    assert storage.deleted == ["m1"]

    archive = storage.files[f"user-1/{JOB_ID}/reports.zip"]
    zpath = Path(settings.work_dir) / "check.zip"
    zpath.write_bytes(archive)
    names = zipfile.ZipFile(zpath).namelist()
    assert "Summary_Data_Tables.pdf" in names
    assert "Summary_Score_Tables.pdf" in names
    site_pdf = next(n for n in names if n.startswith("SN01_"))
    assert site_pdf.endswith("Physical_Risk_Report.store.pdf")
    assert zipfile.ZipFile(zpath).read(site_pdf).startswith(b"%PDF")


def test_empty_queue_exits_cleanly(settings):
    assert run_once(settings, FakeStorage([])) == 0


def test_redelivered_succeeded_job_is_dropped(settings):
    storage = FakeStorage([message(make_job())])
    storage.blobs[f"user-1/{JOB_ID}/status.json"] = {"status": "succeeded", "user_id": "user-1"}
    assert run_once(settings, storage) == 0
    assert storage.deleted == ["m1"]
    assert storage.files == {}


def test_failure_retries_then_poisons(settings, tmp_path):
    bad = settings.model_copy(update={"climate_data_dir": str(tmp_path / "missing")})
    storage = FakeStorage([message(make_job(), dequeue_count=1)])
    assert run_once(bad, storage) == 1
    assert storage.retried == ["m1"]
    assert storage.blobs[f"user-1/{JOB_ID}/status.json"]["status"] == "queued"

    storage.messages = [message(make_job(), dequeue_count=3)]
    assert run_once(bad, storage) == 1
    assert storage.poisoned == ["m1"]
    record = storage.blobs[f"user-1/{JOB_ID}/status.json"]
    assert record["status"] == "failed"
    assert "No *Data.nc" in record["error"]


def test_invalid_message_goes_to_poison(settings):
    storage = FakeStorage([SimpleNamespace(id="m1", content="not json", dequeue_count=1)])
    assert run_once(settings, storage) == 0
    assert storage.poisoned == ["m1"]


def test_climate_api_client_parses_datasets():
    sample = load_from_dir(str(DATA))
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["key"] = request.headers.get("X-API-Key")
        n = len(seen["body"]["lat"])
        out = {}
        for kind, ds in (("data", sample.data), ("score", sample.score), ("change", sample.change)):
            ds = xr.concat([ds.isel(point=0)] * n, dim="point").assign_coords(point=range(n))
            ds = ds.assign_coords(month=list(range(1, 13))) if "month" in ds.coords else ds
            out[kind] = json.loads(json.dumps(ds.fillna(-9999.0).to_dict(), default=str))
        return httpx.Response(200, json=out)

    settings = WorkerSettings(
        climate_api_url="https://climate.example", climate_api_key="secret", climate_api_email="reports@example.com", climate_api_sites_per_call=2
    )
    client = ClimateApiClient(settings, transport=httpx.MockTransport(handler))
    sites = make_job(3)["sites"]
    result = client.fetch(sites, [126, 245, 585], [2005, 2030, 2050, 2070], ["Cooling_Degree_Days"])

    assert seen["key"] == "secret"
    assert seen["body"]["key"] == "secret"
    assert seen["body"]["email"] == "reports@example.com"
    assert seen["body"]["format"] == "dataset"
    assert list(result.data["point"].values) == [0, 1, 2]
    assert next(iter(result.data["month"].values)) == "Jan"
    analysis = analyse_site(result.data, result.score, result.change, 2, [126, 245, 585], [2005, 2030, 2050, 2070])
    assert any(i.key == "Cooling_Degree_Days" for i in analysis.indicators)


def test_analysis_matches_sample_numbers():
    sample = load_from_dir(str(DATA))
    analysis = analyse_site(
        sample.data,
        sample.score,
        sample.change,
        0,
        [126, 245, 585],
        [2005, 2030, 2050, 2070],
        information=sample.information.get(0),
    )
    cdd = next(i for i in analysis.indicators if i.key == "Cooling_Degree_Days")
    table = cdd.tables[0]
    assert table.header == ["Year", "SSP1-2.6", "SSP2-4.5", "SSP5-8.5"]
    # The Change dataset gives SSP2-4.5 2030 a median change of +2.98 %.
    assert table.rows[1][2].text.startswith("2.98")
    assert analysis.information  # elevation, climate zone ... from the sample's attributes


def test_formatting():
    # As the Word report: equal values collapse only in the Baseline column.
    assert fmt_range(1.2, 1.2, 1.2) == "1.20 (1.20, 1.20)"
    assert fmt_range(1.2, 1.2, 1.2, collapse=True) == "1.20"
    assert fmt_range(1.2, 1.0, 1.5) == "1.20 (1.00, 1.50)"
    assert fmt_score(3, 2, 5) == "3 (2,5)"
    assert fmt_score(2, 2, 2) == "2 (2,2)"
    assert fmt_score(2, 2, 2, collapse=True) == "2"
    # "0" / "0 (0,0)" (missing counts as 0) read -N/A-; a zero median with a range does not
    assert fmt_score(0, 0, 0) == "-N/A-"
    assert fmt_score(float("nan"), 0, 0) == "-N/A-"
    assert fmt_score(0, 0, 0, collapse=True) == "-N/A-"
    assert fmt_score(0, 1, 2) == "0 (1,2)"


def test_sections_and_building_types_match_api():
    sheets = {s.lower() for s in building_types()}
    text = API_TYPES.read_text()
    start = text.index("PHYSICAL_RISK_BUILDING_TYPES")
    block = text[start : text.index(")", start)]
    api_types = [line.strip().strip('",') for line in block.splitlines()[1:] if line.strip().startswith('"')]
    assert len(api_types) == len(sheets)
    assert {t[:31] for t in api_types} == sheets

    blocks = section_blocks("Cooling Degree Days", section_items("store")["Cooling Degree Days"])
    kinds = [k for k, _ in blocks]
    assert kinds[0] == "heading"
    assert "data" in kinds and "score" in kinds and "bullets" in kinds


def test_mock_climate_api_serves_full_pipeline():
    """CLIMATE_DATA_MOCK: synthetic /api/v3/app + /api/v3/index, no network."""
    settings = WorkerSettings(climate_data_mock=True)
    client = ClimateApiClient(settings)
    try:
        sites = make_job(2)["sites"]
        ssps, years = [126, 245, 585], [2005, 2030, 2050, 2070]
        result = client.fetch(sites, ssps, years, list(PHYSICAL_RISK_VARIABLES))
    finally:
        client.close()

    assert result.source == "MOCK synthetic data"
    assert list(result.data["point"].values) == [0, 1]
    assert set(PHYSICAL_RISK_VARIABLES) <= set(result.score.data_vars)
    assert result.information[0]["Elevation"]["m"] > 0
    analysis = analyse_site(result.data, result.score, result.change, 0, ssps, years)
    assert {i.key for i in analysis.indicators} >= {"Cooling_Degree_Days", "Extreme_Precipitation"}


@pytest.mark.parametrize(
    "source, n_sites, ssps, years",
    [
        ("mock", 2, [126, 245, 585], [2005, 2030, 2050, 2070]),
        # Bruno "1 site (quick)": one scenario used to break the website engine
        ("mock", 1, [245], [2005, 2050]),
        # CI sample: missing and all-zero variables, no site information
        ("ci_v1", 2, [126, 245, 585], [2005, 2030, 2050, 2070]),
        ("ci_v2", 2, [126, 245, 585], [2005, 2030, 2050, 2070]),
    ],
)
def test_word_reports_from_original_engine(tmp_path, monkeypatch, source, n_sites, ssps, years):
    """engine/word: the website's Report_engine.py builds the .docx reports."""
    import io

    import docx
    from PIL import Image

    from report_worker.engine import docx_generator
    from report_worker.engine.word import report_engine as word_engine

    def no_tiles(*args, **kwargs):  # the real maps fetch satellite tiles from the web
        buf = io.BytesIO()
        Image.new("RGB", (20, 14), "grey").save(buf, format="PNG")
        buf.seek(0)
        return buf

    monkeypatch.setattr(word_engine, "add_geomap_to_doc_2", no_tiles)

    from report_worker.climate_data import get_climate_data
    from report_worker.engine import pdf_generator

    if source.startswith("ci_"):
        settings = WorkerSettings(climate_data_ci_version=source[3:], report_basemaps=False)
    else:
        settings = WorkerSettings(climate_data_mock=True, report_basemaps=False)
    job = make_job(n_sites)
    job["options"] = {"ssp": ssps, "years": years}
    climate = get_climate_data(settings, job["sites"], ssps, years, list(PHYSICAL_RISK_VARIABLES))

    files = docx_generator.generate(job, climate, tmp_path / "word")

    names = [f.name for f in files]
    assert "Summary_Data_Tables.docx" in names and "Summary_Score_Tables.docx" in names
    site_docs = [f for f in files if f.name.startswith("SN")]
    assert len(site_docs) == n_sites
    assert site_docs[0].name == "SN01_Site_1...Physical_Risk_Report.Store.docx"
    text = "\n".join(p.text for p in docx.Document(str(site_docs[0])).paragraphs)
    assert "%(placeholder." not in text

    # The PDF's numbers (engine/pdf_report_engine.py) must match the Word report's
    # table for table, cell for cell (headers included).
    import re

    from docx.table import Table as DocxTable
    from docx.text.paragraph import Paragraph

    def norm(text):
        return re.sub(r"\s+", " ", text).strip()

    def word_tables(path):
        doc, caption, tables = docx.Document(str(path)), "", []
        for el in doc.element.body.iterchildren():
            tag = el.tag.split("}")[1]
            if tag == "p" and norm(Paragraph(el, doc).text).startswith("Table:"):
                caption = norm(Paragraph(el, doc).text)
            elif tag == "tbl":
                rows = [[norm(c.text) for c in r.cells] for r in DocxTable(el, doc).rows]
                if caption:
                    tables.append((caption, rows))
                caption = ""
        return tables

    def cell(c):
        return norm(c if isinstance(c, str) else c.text)

    def rows_of(t):
        return [[cell(c) for c in t.header], *[[cell(c) for c in r] for r in t.rows]]

    # The PDF generator's own tables: the site HTML is not parsed, the summaries are captured.
    captured = {}
    monkeypatch.setattr(pdf_generator, "_write_pdf", lambda html, path: path.write_bytes(b"%PDF"))
    real_summary = pdf_generator._summary_html

    def keep_summary(title, tables, *args):
        captured[title] = tables
        return real_summary(title, tables, *args)

    monkeypatch.setattr(pdf_generator, "_summary_html", keep_summary)
    site_html = {}
    real_site = pdf_generator.render_site_html

    def keep_site(site, analysis, *args):
        site_html[site["index"]] = analysis
        return real_site(site, analysis, *args)

    monkeypatch.setattr(pdf_generator, "render_site_html", keep_site)
    pdf_generator.generate(job, climate, tmp_path / "pdf", settings)

    for n, path in enumerate(site_docs):
        analysis = site_html[n]
        summary = pdf_generator.site_score_summary(analysis)
        pdf_tables = [(summary.caption, rows_of(summary))] + [
            (t.caption, rows_of(t))
            for ind in analysis.indicators
            for t in [*ind.tables, *([ind.score_table] if ind.score_table else [])]
        ]
        word = word_tables(path)
        assert [c for c, _ in word] == [c for c, _ in pdf_tables]
        for (wcap, wrows), (pcap, prows) in zip(word, pdf_tables):
            if "Climate Risk Score for the Baseline" in wcap:
                # the summary: every variable, labels included
                assert [r[1:] for r in wrows[:1]] + wrows[1:] == [r[1:] for r in prows[:1]] + prows[1:], wcap
            else:
                # the first column / header cell are labels (e.g. "Year"), compare the rest
                assert [r[1:] for r in wrows] == [r[1:] for r in prows], wcap

    # Summary_Data_Tables / Summary_Score_Tables: same tables, captions and cells.
    for title, fname in (("Summary Data Tables", "Summary_Data_Tables.docx"), ("Summary Score Tables", "Summary_Score_Tables.docx")):
        word = word_tables(tmp_path / "word" / fname)
        pdf = [(t.caption, rows_of(t)) for t in captured[title]]
        assert [c for c, _ in word] == [c for c, _ in pdf], fname
        for (wcap, wrows), (_, prows) in zip(word, pdf):
            assert wrows == prows, wcap


def test_ci_response_converts_to_api_shaped_datasets():
    """CLIMATE_DATA_CI_VERSION=v1: the CI v1 sample becomes the same datasets /api/v3/app returns."""
    from report_worker.climate_data import get_climate_data

    settings = WorkerSettings(climate_data_ci_version="v1")
    sites = make_job(2)["sites"]
    climate = get_climate_data(
        settings, sites, [126, 245, 585], [2005, 2030, 2050, 2070], list(PHYSICAL_RISK_VARIABLES)
    )

    # Only what the sample holds (9 of the 12 variables); one asset used for both sites.
    missing = {"Heating_Degree_Days", "KBDI_Fire_Risk", "Monthly_Relative_Humidity"}
    assert set(climate.data.data_vars) == set(PHYSICAL_RISK_VARIABLES) - missing
    assert list(climate.data["ssp"].values) == [126, 245, 585]
    assert list(climate.data["year"].values) == [2005, 2030, 2050, 2070]
    assert list(climate.data["point"].values) == [0, 1]
    assert climate.data["Monthly_Mean_Temperature"].dims == ("point", "month", "pth", "ssp", "year")
    assert climate.score["Monthly_Mean_Temperature"].dims == ("point", "pth", "ssp", "year")
    assert climate.data["month"].values[0] == "Jan"

    # Generic: every column and duration is kept; the engines pick ari 100 / hrs 24.
    assert climate.data["Extreme_Precipitation"].dims == ("point", "hrs", "ari", "pth", "ssp", "year")
    assert climate.data["hrs"].size == 11 and {2, 100, 10000} <= set(climate.data["ari"].values)
    assert float(climate.data["Extreme_Precipitation"].sel(point=0, hrs=3, ari=2, pth=5.0, ssp=245, year=2005)) == 22.115
    ep = {"point": 1, "ari": 100, "hrs": 24, "pth": 50.0, "ssp": 245}
    assert float(climate.data["Extreme_Precipitation"].sel(**ep, year=2005)) == 93.2
    assert float(climate.data["Extreme_Precipitation"].sel(**ep, year=2050)) == 101.747
    assert float(climate.change["Extreme_Precipitation"].sel(**ep, year=2050)) == 9.17
    assert float(climate.score["Extreme_Precipitation"].sel(**ep, year=2050)) == 5
    mmt = {"point": 0, "pth": 95.0, "ssp": 585, "year": 2050}
    assert float(climate.data["Monthly_Mean_Temperature"].sel(**mmt, month="Jan")) == 21.414
    assert float(climate.score["Monthly_Mean_Temperature"].sel(**mmt)) == 4
    assert climate.data["Extreme_Precipitation"].attrs["units"] == "mm"
    assert climate.change["Extreme_Precipitation"].attrs["units"] == "%"
    # ColName "Value": one number a year; "ARI" without durations: no hrs dim
    cdd = {"point": 0, "pth": 50.0, "ssp": 126, "year": 2030}
    assert climate.data["Cooling_Degree_Days"].dims == ("point", "pth", "ssp", "year")
    assert float(climate.data["Cooling_Degree_Days"].sel(**cdd)) == 212.945
    assert float(climate.score["Cooling_Degree_Days"].sel(**cdd)) == 2
    wind = {"point": 0, "ari": 100, "pth": 5.0, "ssp": 126, "year": 2005}
    assert climate.data["Extreme_Wind_Speed"].dims == ("point", "ari", "pth", "ssp", "year")
    assert float(climate.data["Extreme_Wind_Speed"].sel(**wind)) == 105.792
    assert float(climate.score["Extreme_Wind_Speed"].sel(**wind)) == 5
    # -9999 (inland site) becomes missing
    assert climate.data["Mean_Sea_Level_Rise"].isnull().all()


def test_ci_v2_response_converts_to_api_shaped_datasets():
    """CLIMATE_DATA_CI_VERSION=v2: the CI v2 sample (NZ regional data) becomes the same datasets."""
    from report_worker.climate_data import get_climate_data

    settings = WorkerSettings(climate_data_ci_version="v2")
    sites = make_job(1)["sites"]
    climate = get_climate_data(
        settings, sites, [126, 245, 585], [2005, 2030, 2050, 2070], list(PHYSICAL_RISK_VARIABLES)
    )
    assert "v2" in climate.source
    missing = {"Heating_Degree_Days", "KBDI_Fire_Risk", "Monthly_Relative_Humidity"}
    assert set(climate.data.data_vars) == set(PHYSICAL_RISK_VARIABLES) - missing
    # MetService hindcast values, not v1's
    cdd = {"point": 0, "pth": 50.0, "ssp": 245, "year": 2050}
    assert float(climate.data["Cooling_Degree_Days"].sel(**cdd)) == 222.343
    assert climate.change["Cooling_Degree_Days"].attrs["units"] == "degC*day/year"
    mmt = {"point": 0, "pth": 50.0, "ssp": 126, "year": 2005}
    assert float(climate.data["Monthly_Mean_Temperature"].sel(**mmt, month="Jan")) == 18.798
    # ColName "value" (lower case) is one number a year, as v1's "Value"
    assert climate.data["Air_Heatwave_Days"].dims == ("point", "pth", "ssp", "year")
    # Extreme precipitation: 6 durations; ari 100 / 24 h baseline as in v1
    ep = {"point": 0, "ari": 100, "hrs": 24, "pth": 50.0, "ssp": 245}
    assert climate.data["hrs"].size == 6
    assert float(climate.data["Extreme_Precipitation"].sel(**ep, year=2005)) == 93.2
    # -9999 scores (monthly precipitation) and the baseline-only water level become missing
    assert climate.score["Monthly_Mean_Precipitation"].isnull().all()
    assert climate.data["Extreme_Water_Level"].isnull().all()


def test_ci_version_setting():
    from report_worker.ci_data import ci_version
    from report_worker.climate_data import ClimateDataError

    assert ci_version(WorkerSettings(climate_data_ci_file="ci_v1_12v_sample.json")) == "v1"
    assert ci_version(WorkerSettings(climate_data_ci_version="V2")) == "v2"
    with pytest.raises(ClimateDataError):
        ci_version(WorkerSettings(climate_data_ci_version="v3"))


V1_SECTIONS = {
    "Cooling_Degree_Days",
    "Extreme_Precipitation",
    "Extreme_Wind_Speed",
    "Air_Heatwave_Days",
    "Monthly_Mean_Precipitation",
    "Monthly_Mean_Temperature",
}


@pytest.mark.parametrize(
    "version, sections",
    [
        # Sea level and water level all missing inland, days above 35 degC all zero: left out.
        ("v1", V1_SECTIONS),
        # v2: days above 35 degC only at the 95th percentile (SSP5-8.5 2070): the
        # median is all zero, so left out as in the Word report.
        ("v2", V1_SECTIONS),
    ],
)
def test_reports_from_ci_response(tmp_path, monkeypatch, version, sections):
    """PDF and Word reports build from each CI version's sample (no site information)."""
    import io

    from PIL import Image

    from report_worker.climate_data import get_climate_data
    from report_worker.engine import docx_generator, pdf_generator
    from report_worker.engine.word import report_engine as word_engine

    def no_tiles(*args, **kwargs):
        buf = io.BytesIO()
        Image.new("RGB", (20, 14), "grey").save(buf, format="PNG")
        buf.seek(0)
        return buf

    monkeypatch.setattr(word_engine, "add_geomap_to_doc_2", no_tiles)
    html = {}
    # WeasyPrint needs Pango, which only the image has: keep the HTML instead of the PDF.
    def keep_html(doc, path):
        html[path.name] = doc
        path.write_bytes(b"%PDF")

    monkeypatch.setattr(pdf_generator, "_write_pdf", keep_html)
    settings = WorkerSettings(climate_data_ci_version=version, report_basemaps=False)
    job = make_job(1)
    climate = get_climate_data(
        settings, job["sites"], [126, 245, 585], [2005, 2030, 2050, 2070], list(PHYSICAL_RISK_VARIABLES)
    )

    analysis = analyse_site(climate.data, climate.score, climate.change, 0, [126, 245, 585], [2005, 2030, 2050, 2070])
    assert {i.key for i in analysis.indicators} == sections
    pdfs = pdf_generator.generate(job, climate, tmp_path / "pdf", settings)
    site_html = next(v for k, v in html.items() if k.startswith("SN01"))
    assert "Extreme Precipitation" in site_html and "Monthly Mean Temperature" in site_html
    assert "93.20" in site_html  # p50 baseline, ARI 100 / 24 h (the same in v1 and v2)
    assert len(pdfs) == len(html)
    docs = docx_generator.generate(job, climate, tmp_path / "word")
    assert any(f.name.startswith("SN01") for f in docs)
