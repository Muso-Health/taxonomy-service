from fastapi.testclient import TestClient

from apps.api.version import API_VERSION


def test_health_reports_status_and_version_without_a_token(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": API_VERSION}
