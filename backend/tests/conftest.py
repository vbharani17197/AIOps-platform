import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.main import app
from app.services.seed import seed


@pytest.fixture(scope="session")
def seeded():
    with SessionLocal() as db:
        seed(db)
    return True


@pytest.fixture()
def client(seeded) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/v1/auth/login", data={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
