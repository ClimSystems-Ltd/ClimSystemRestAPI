import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from climsystem_restapi.main import app
from climsystem_restapi.services.report_jobs import (
    ReportJobService,
    get_report_job_service,
)

USER = {"X-User-Id": "user-123"}


class FakeBackend:
    def __init__(self, fail_queue: bool = False) -> None:
        self.blobs: dict[str, dict] = {}
        self.messages: list[str] = []
        self.fail_queue = fail_queue

    def put_json(self, blob_name, payload):
        self.blobs[blob_name] = json.loads(json.dumps(payload, default=str))

    def get_json(self, blob_name):
        return self.blobs.get(blob_name)

    def send_message(self, body):
        if self.fail_queue:
            raise RuntimeError("queue down")
        self.messages.append(body)

    def download_url(self, blob_name, expires_at: datetime):
        return f"https://example.blob/{blob_name}?sig=x"


@pytest.fixture
def backend():
    fake = FakeBackend()
    app.dependency_overrides[get_report_job_service] = lambda: ReportJobService(fake)
    yield fake
    app.dependency_overrides.pop(get_report_job_service, None)


client = TestClient(app)


def _request(**overrides):
    body = {
        "report_type": "physical_risk_report",
        "options": {"ssp": [126, 245, 585], "years": [2005, 2030, 2050, 2070]},
        "sites": [
            {
                "name": "Hamilton City",
                "lat": -37.787,
                "lon": 175.2793,
                "properties": {"building_type": "Store"},
            },
            {
                "lat": -36.8485,
                "lon": 174.7633,
                "properties": {"building_type": "warehouse"},
            },
        ],
    }
    body.update(overrides)
    return body


def test_create_report_queues_canonical_job(backend):
    response = client.post("/api/v1/reports", json=_request(), headers=USER)

    assert response.status_code == 202, response.text
    body = response.json()
    job_id = body["job_id"]
    assert body["status"] == "queued"
    assert body["sites"] == 2
    assert body["status_url"] == f"/api/v1/reports/{job_id}"

    assert len(backend.messages) == 1
    job = json.loads(backend.messages[0])
    assert job["job_id"] == job_id
    assert job["user_id"] == "user-123"
    assert job["report_type"] == "physical_risk_report"
    assert job["sites"][0]["properties"] == {"building_type": "store"}
    assert job["sites"][1]["name"] == "Site 2"
    assert backend.blobs[f"user-123/{job_id}/job.json"] == job
    assert (
        backend.blobs[f"user-123/{job_id}/request.json"]["sites"][0]["properties"][
            "building_type"
        ]
        == "Store"
    )
    assert backend.blobs[f"user-123/{job_id}/status.json"]["progress"] == {
        "done": 0,
        "total": 2,
    }


def test_defaults_options(backend):
    body = _request()
    del body["options"]
    response = client.post("/api/v1/reports", json=body, headers=USER)
    assert response.status_code == 202
    job = json.loads(backend.messages[0])
    assert job["options"] == {"ssp": [126, 245, 585], "years": [2005, 2030, 2050, 2070]}


def test_requires_user_header(backend):
    response = client.post("/api/v1/reports", json=_request())
    assert response.status_code == 401


def test_rejects_rows_with_errors(backend):
    body = _request(
        sites=[
            {"lat": 95, "lon": 175, "properties": {"building_type": "store"}},
            {"lat": 95, "lon": 175, "properties": {"building_type": "spaceport"}},
            {"lat": -36.8, "lon": 174.7, "properties": {"building_type": "spaceport"}},
            {"lat": -36.8, "lon": 174.7, "properties": {}},
        ]
    )
    response = client.post("/api/v1/reports", json=body, headers=USER)

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert {(e["site"], e["field"]) for e in errors} == {
        (0, "lat"),
        (1, "lat"),
        (1, "properties.building_type"),
        (2, "properties.building_type"),
        (3, "properties.building_type"),
    }
    assert backend.messages == []


def test_rejects_unknown_report_type_and_bad_options(backend):
    response = client.post(
        "/api/v1/reports", json=_request(report_type="nope"), headers=USER
    )
    assert response.status_code == 400
    assert response.json()["errors"][0]["field"] == "report_type"

    response = client.post(
        "/api/v1/reports",
        json=_request(options={"ssp": [999], "years": [2050, 2030]}),
        headers=USER,
    )
    assert response.status_code == 400
    fields = {e["field"] for e in response.json()["errors"]}
    assert "options.ssp" in fields


def test_rejects_too_many_sites(backend):
    site = {"lat": -36.8, "lon": 174.7, "properties": {"building_type": "store"}}
    response = client.post(
        "/api/v1/reports", json=_request(sites=[site] * 201), headers=USER
    )
    assert response.status_code == 400
    assert "At most 200" in response.json()["errors"][0]["message"]


def test_queue_failure_marks_job_failed(backend):
    backend.fail_queue = True
    response = client.post("/api/v1/reports", json=_request(), headers=USER)
    assert response.status_code == 503
    status_blob = next(v for k, v in backend.blobs.items() if k.endswith("status.json"))
    assert status_blob["status"] == "failed"


def test_get_report_status_and_download(backend):
    job_id = client.post("/api/v1/reports", json=_request(), headers=USER).json()[
        "job_id"
    ]

    response = client.get(f"/api/v1/reports/{job_id}", headers=USER)
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert response.json()["download_url"] is None

    record = backend.blobs[f"user-123/{job_id}/status.json"]
    record.update(status="succeeded", output_blob="reports.zip", files=["reports.zip"])
    response = client.get(f"/api/v1/reports/{job_id}", headers=USER)
    assert response.json()["download_url"].startswith(
        f"https://example.blob/user-123/{job_id}/reports.zip"
    )

    # Another user cannot see it.
    response = client.get(
        f"/api/v1/reports/{job_id}", headers={"X-User-Id": "someone-else"}
    )
    assert response.status_code == 404


def test_report_types_lists_building_types():
    response = client.get("/api/v1/reports/types")
    assert response.status_code == 200
    item = response.json()[0]
    assert item["report_type"] == "physical_risk_report"
    assert "warehouse" in item["building_types"]
