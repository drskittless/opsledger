import os

# Set before the app loads .env, so no test can ever make a live model call.
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""

import pytest
from fastapi.testclient import TestClient

from app import sandbox
from app.main import app
from data import seed


@pytest.fixture
def var(tmp_path, monkeypatch):
    """A private var/ folder with a freshly built seed.db."""
    monkeypatch.setattr(sandbox, "VAR", tmp_path)
    seed.build(tmp_path / "seed.db")
    return tmp_path


@pytest.fixture
def db(var):
    connection = sandbox.connect(sandbox.create())
    yield connection
    connection.close()


@pytest.fixture
def browser(var):
    """Makes separate browsers: browser() is a new visitor each time."""
    def new() -> TestClient:
        return TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"})
    return new
