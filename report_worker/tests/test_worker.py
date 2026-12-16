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
    assert fmt_range(1.2, 1.2, 1.2) == "1.20"
    assert fmt_range(1.2, 1.0, 1.5) == "1.20 (1.00, 1.50)"
    assert fmt_score(3, 2, 5) == "3 (2,5)"
    assert fmt_score(0, 0, 0) == "-N/A-"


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
    "n_sites, ssps, years",
    [
        (2, [126, 245, 585], [2005, 2030, 2050, 2070]),
        # Bruno "1 site (quick)": one scenario used to break the website engine
        (1, [245], [2005, 2050]),
    ],
)
def test_word_reports_from_original_engine(tmp_path, monkeypatch, n_sites, ssps, years):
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

    settings = WorkerSettings(climate_data_mock=True)
    job = make_job(n_sites)
    job["options"] = {"ssp": ssps, "years": years}
    client = ClimateApiClient(settings)
    try:
        climate = client.fetch(job["sites"], ssps, years, list(PHYSICAL_RISK_VARIABLES))
    finally:
        client.close()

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
                if caption and "Climate Risk Score for the Baseline" not in caption:
                    tables.append((caption, rows))
                caption = ""
        return tables

    def cell(c):
        return norm(c if isinstance(c, str) else c.text)

    for n, path in enumerate(site_docs):
        analysis = analyse_site(climate.data, climate.score, climate.change, n, ssps, years)
        pdf_tables = [
            (t.caption, [[cell(c) for c in t.header], *[[cell(c) for c in r] for r in t.rows]])
            for ind in analysis.indicators
            for t in [*ind.tables, *([ind.score_table] if ind.score_table else [])]
        ]
        word = word_tables(path)
        assert len(word) == len(pdf_tables)
        for (wcap, wrows), (pcap, prows) in zip(word, pdf_tables):
            assert wcap == pcap
            # the first column / header cell are labels (e.g. "Year"), compare the rest
            assert [r[1:] for r in wrows] == [r[1:] for r in prows], wcap
