import pytest
from fastapi.testclient import TestClient

from app.main import create_app

ALICE = {"X-API-Key": "alice-write"}   # Northbridge, write
BOB = {"X-API-Key": "bob-read"}        # Northbridge, read
SAM = {"X-API-Key": "sam-support"}     # Northbridge, support
CAROL = {"X-API-Key": "carol-write"}   # Eastgate (other firm), write


@pytest.fixture
def db_url(tmp_path):
    return f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def app(db_url):
    return create_app(db_url)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def entry(**overrides):
    """A valid entry payload; override any field."""
    data = {
        "client_ref": "NB-001",
        "type": "deposit",
        "amount": "100.00",
        "currency": "USD",
        "effective_date": "2026-06-15",
        "external_id": "TX-1",
    }
    data.update(overrides)
    return data
