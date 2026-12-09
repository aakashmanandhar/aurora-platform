"""Tests for the Aurora API: reading the export, freshness, and the upload-then-publish flow."""
from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token"
TABLES = {
    "city_summary": "SELECT 1 AS location_id, 'Oslo' AS city, 'Norway' AS country, true AS has_history",
    "city_yearly": "SELECT 1 AS location_id, 2020 AS year, 6.1 AS temperature_mean_c",
    "city_recent_daily": "SELECT 1 AS location_id, DATE '2026-01-01' AS weather_date, -3.2 AS temperature_mean_c",
    "forecast_latest": "SELECT 1 AS location_id, 1 AS horizon_days, CAST('NaN' AS DOUBLE) AS anomaly_mid_c",
    "model_skill": "SELECT 1 AS horizon_days, 1.1 AS mae_model_c",
}


def write_parquet(path: Path, sql: str) -> int:
    with duckdb.connect() as con:
        con.execute(f"COPY ({sql}) TO '{path.as_posix()}' (FORMAT parquet)")
        return con.execute(f"SELECT count(*) FROM read_parquet('{path.as_posix()}')").fetchone()[0]


def manifest(exported_at: datetime, counts: dict[str, int]) -> dict:
    return {
        "exported_at": exported_at.isoformat(),
        "catalog": "aurora",
        "tables": {name: {"rows": n, "bytes": 1} for name, n in counts.items()},
        "data_through": "2026-01-01",
    }


@pytest.fixture
def client(tmp_path, monkeypatch):
    """An API reading a fresh export from a temporary folder, with uploads enabled."""
    counts = {name: write_parquet(tmp_path / f"{name}.parquet", sql) for name, sql in TABLES.items()}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest(datetime.now(UTC), counts)))
    monkeypatch.setenv("AURORA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AURORA_UPLOAD_TOKEN", TOKEN)
    import app.main

    module = importlib.reload(app.main)
    return TestClient(module.app), tmp_path, counts


def test_health_reports_fresh_data(client):
    api, _, _ = client
    body = api.get("/health").json()
    assert body["status"] == "ok"
    assert body["age_hours"] < 1
    assert body["data_through"] == "2026-01-01"


def test_health_reports_stale_data(client):
    api, folder, counts = client
    old = datetime.now(UTC) - timedelta(days=3)
    (folder / "manifest.json").write_text(json.dumps(manifest(old, counts)))
    body = api.get("/health").json()
    assert body["status"] == "stale"
    assert body["age_hours"] > 70


def test_city_endpoints(client):
    api, _, _ = client
    assert api.get("/cities").json()[0]["city"] == "Oslo"
    assert api.get("/cities/1/yearly").status_code == 200
    assert api.get("/cities/1/recent").status_code == 200
    assert api.get("/model/skill").status_code == 200
    # Missing numbers arrive as null, because JSON has no NaN.
    assert api.get("/cities/1/forecast").json()[0]["anomaly_mid_c"] is None


def test_unknown_city_is_404(client):
    api, _, _ = client
    assert api.get("/cities/999/yearly").status_code == 404


def test_upload_needs_the_token(client):
    api, _, _ = client
    assert api.put("/internal/export/city_summary", content=b"x").status_code == 401
    wrong = {"Authorization": "Bearer nope"}
    assert api.put("/internal/export/city_summary", content=b"x", headers=wrong).status_code == 401


def test_upload_and_publish(client, tmp_path_factory):
    api, _, _ = client
    headers = {"Authorization": f"Bearer {TOKEN}"}
    staging = tmp_path_factory.mktemp("upload")
    counts = {}
    for name, sql in TABLES.items():
        path = staging / f"{name}.parquet"
        counts[name] = write_parquet(path, sql.replace("Oslo", "Bergen"))
        reply = api.put(f"/internal/export/{name}", content=path.read_bytes(), headers=headers)
        assert reply.json()["staged"] == name

    reply = api.post("/internal/export/publish", content=json.dumps(manifest(datetime.now(UTC), counts)), headers=headers)
    assert reply.status_code == 200
    assert api.get("/cities").json()[0]["city"] == "Bergen"


def test_publish_rejects_a_wrong_row_count(client):
    api, folder, counts = client
    headers = {"Authorization": f"Bearer {TOKEN}"}
    for name in TABLES:
        api.put(f"/internal/export/{name}", content=(folder / f"{name}.parquet").read_bytes(), headers=headers)
    bad = dict(counts, city_summary=99)
    reply = api.post("/internal/export/publish", content=json.dumps(manifest(datetime.now(UTC), bad)), headers=headers)
    assert reply.status_code == 422
    # The live data is untouched.
    assert api.get("/cities").json()[0]["city"] == "Oslo"
