"""Versions of the reader app: uploaded with the API token, fetched by devices."""

import hashlib
import json
import os

os.environ.setdefault("OAUTH_SESSION_SECRET", "test-secret")
os.environ.setdefault("OAUTH_GOOGLE_CLIENT_ID", "test-client")
os.environ.setdefault("OAUTH_GOOGLE_CLIENT_SECRET", "test-client-secret")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from web import auth, opds, reader

TOKEN = {"Authorization": "Bearer " + "t" * 40}
DEVICE = ("kobo", "password")


def package(version="1.2.3", program=b"program\nwith lines", **changes) -> bytes:
    manifest = {"version": version, "notes": "Better.", "size": len(program),
                "sha256": hashlib.sha256(program).hexdigest(), **changes}
    line = json.dumps({"manifest": json.dumps(manifest), "signature": "ab" * 64})
    return line.encode() + b"\n" + program


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("READER_APP_DIR", str(tmp_path / "reader"))
    monkeypatch.setattr(auth, "API_TOKEN", "t" * 40)
    monkeypatch.setattr(auth, "DEV_USER", None)
    monkeypatch.setattr(auth.devices, "check", lambda name, password: (name, password) == DEVICE)
    monkeypatch.setattr(auth.db, "get_user", lambda email: pytest.fail("looked up a user"))
    app = FastAPI()
    app.add_middleware(auth.RequireLogin)
    app.add_middleware(SessionMiddleware, secret_key="test-secret")
    app.include_router(opds.router)
    app.include_router(reader.router)
    return TestClient(app, follow_redirects=False)


def put(client, data, headers=TOKEN):
    return client.put("/api/admin/reader", headers=headers, files={"file": data})


def test_a_device_gets_exactly_what_was_uploaded(client):
    assert client.get("/opds/reader.json", auth=DEVICE).status_code == 404
    assert put(client, package()).json() == {"version": "1.2.3", "size": 18}
    line, _, program = package().partition(b"\n")
    assert client.get("/opds/reader.json", auth=DEVICE).content == line
    assert client.get("/opds/reader/1.2.3", auth=DEVICE).content == program


def test_a_new_version_replaces_the_old_one(client, tmp_path):
    put(client, package())
    put(client, package("1.3.0", b"new"))
    assert client.get("/opds/reader/1.2.3", auth=DEVICE).status_code == 404
    assert client.get("/opds/reader/1.3.0", auth=DEVICE).content == b"new"
    assert [p.name for p in (tmp_path / "reader").iterdir()] == ["newest"]


@pytest.mark.parametrize("bad", [
    b"", b"\n", b"no json\nx", b"[]\nx", b"{}\nx", package()[:-1], package() + b"x",
    package("../../x"), package("1.2"), package(sha256="0" * 64), package(size="18"),
])
def test_a_broken_upload_changes_nothing(client, bad):
    put(client, package())
    assert put(client, bad).status_code == 415
    assert client.get("/opds/reader/1.2.3", auth=DEVICE).status_code == 200


def test_a_damaged_file_is_not_offered(client, tmp_path):
    put(client, package())
    (tmp_path / "reader" / "newest").write_bytes(package()[:-3])
    assert client.get("/opds/reader.json", auth=DEVICE).status_code == 404


def test_only_the_token_uploads_and_only_devices_fetch(client):
    assert put(client, package(), headers={}).status_code == 401
    assert client.put("/api/admin/reader", auth=DEVICE, files={"file": package()}).status_code == 403
    assert client.get("/opds/reader.json").status_code == 401
    assert client.get("/opds/reader.json", headers=TOKEN).status_code == 403
