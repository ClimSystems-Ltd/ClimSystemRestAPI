from fastapi.testclient import TestClient

from climsystem_restapi.main import app
from climsystem_restapi.api.v1.endpoints.apidata import get_blob_storage_service
from climsystem_restapi.services.blob_storage import BlobReadResult


client = TestClient(app)


class FakeBlobStorageService:
    def read_blob(self, blob_name: str) -> BlobReadResult:
        return BlobReadResult(
            blob_name=blob_name,
            content="hello from blob storage",
            encoding="utf-8",
            content_type="text/plain",
            size=23,
        )


def test_root_returns_service_metadata() -> None:
    response = client.get("/")
    
    assert response.status_code == 200
    assert response.json()["service"] == "ClimSystem Rest API"


def test_health_check_returns_ok() -> None:
    response = client.get("/api/v1/health/")
    # Assert that the health check endpoint returns a 200 status code and the expected JSON response，indicating that the service is healthy.
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_blob_read_returns_file_content() -> None:
    app.dependency_overrides[get_blob_storage_service] = lambda: FakeBlobStorageService()

    try:
        response = client.get("/api/v1/files/sample.txt")
    finally:
        app.dependency_overrides.pop(get_blob_storage_service, None)

    assert response.status_code == 200
    assert response.json()["blob_name"] == "sample.txt"
    assert response.json()["content"] == "hello from blob storage"
