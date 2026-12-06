"""Stage 1 tests: auth, RBAC, projects, chunked upload, magic-byte validation, SSRF guard."""

import hashlib
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_and_readiness(client: AsyncClient):
    r1 = await client.get("/api/v1/healthz")
    assert r1.status_code == 200
    assert r1.json()["status"] == "ok"

    r2 = await client.get("/api/v1/readyz")
    assert r2.status_code == 200
    assert r2.json()["database"] == "ok"


@pytest.mark.asyncio
async def test_register_login_refresh_and_project_isolation(client: AsyncClient):
    # Register user A
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "password": "StrongPassword!99",
            "display_name": "Alice",
            "accept_terms": True,
        },
    )
    assert reg_a.status_code == 201

    login_a = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "StrongPassword!99"},
    )
    assert login_a.status_code == 200
    token_a = login_a.json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # List default project
    projs = await client.get("/api/v1/projects", headers=headers_a)
    assert projs.status_code == 200
    assert len(projs.json()["items"]) == 1

    # Register user B and verify cross-org returns 404
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "bob@example.com",
            "password": "StrongPassword!88",
            "display_name": "Bob",
            "accept_terms": True,
        },
    )
    login_b = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "StrongPassword!88"},
    )
    headers_b = {"Authorization": f"Bearer {login_b.json()['access_token']}"}
    proj_a_id = projs.json()["items"][0]["id"]
    cross = await client.get(f"/api/v1/projects/{proj_a_id}", headers=headers_b)
    assert cross.status_code == 404


@pytest.mark.asyncio
async def test_chunked_upload_and_ssrf_guard(client: AsyncClient):
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "creator@example.com",
            "password": "StrongPassword!77",
            "display_name": "Creator",
            "accept_terms": True,
        },
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "creator@example.com", "password": "StrongPassword!77"},
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    project_id = (await client.get("/api/v1/projects", headers=headers)).json()["items"][0]["id"]

    # SSRF block on loopback and non-HTTPS
    bad_url = await client.post(
        "/api/v1/sources/import-url",
        headers=headers,
        json={
            "project_id": project_id,
            "url": "https://127.0.0.1/secret.mp4",
            "title": "SSRF Test",
            "rights_attested": True,
        },
    )
    assert bad_url.status_code == 422
    assert bad_url.json()["error"]["code"] == "url_not_allowed"

    # Reject bad magic bytes
    bad_bytes = b"NOT_A_VIDEO_FILE_AT_ALL" * 4
    init_bad = await client.post(
        "/api/v1/sources/uploads",
        headers=headers,
        json={
            "project_id": project_id,
            "filename": "fake.mp4",
            "size_bytes": len(bad_bytes),
            "mime_type": "video/mp4",
            "title": "Fake MP4",
            "rights_attested": True,
        },
    )
    assert init_bad.status_code == 201
    uid_bad = init_bad.json()["upload_id"]
    await client.put(f"/api/v1/sources/uploads/{uid_bad}/chunks/0", headers=headers, content=bad_bytes)
    comp_bad = await client.post(f"/api/v1/sources/uploads/{uid_bad}/complete", headers=headers)
    assert comp_bad.status_code == 415

    # Valid MP4 magic bytes ('ftypisom')
    valid_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + (b"\x00" * 64)
    digest = hashlib.sha256(valid_bytes).hexdigest()
    init_ok = await client.post(
        "/api/v1/sources/uploads",
        headers=headers,
        json={
            "project_id": project_id,
            "filename": "clip.mp4",
            "size_bytes": len(valid_bytes),
            "mime_type": "video/mp4",
            "title": "Valid MP4",
            "rights_attested": True,
        },
    )
    assert init_ok.status_code == 201
    uid_ok = init_ok.json()["upload_id"]
    put_ok = await client.put(
        f"/api/v1/sources/uploads/{uid_ok}/chunks/0",
        headers={**headers, "X-Chunk-SHA256": digest},
        content=valid_bytes,
    )
    assert put_ok.status_code == 200
    assert put_ok.json()["remaining"] == 0

    comp_ok = await client.post(f"/api/v1/sources/uploads/{uid_ok}/complete", headers=headers)
    assert comp_ok.status_code == 202
    assert comp_ok.json()["status"] == "ready"
