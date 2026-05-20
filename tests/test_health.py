from fastapi.testclient import TestClient

from climsystem_restapi.main import app


client = TestClient(app)


def test_root_returns_service_metadata() -> None:
    response = client.get("/")
    
    assert response.status_code == 200
    assert response.json()["service"] == "ClimSystem Rest API"


def test_health_check_returns_ok() -> None:
    response = client.get("/api/v1/health/")
    # Assert that the health check endpoint returns a 200 status code and the expected JSON response，indicating that the service is healthy.
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
