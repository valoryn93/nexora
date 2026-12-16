from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient

from nexora.api.app import create_app
from nexora.core.config import Settings
from nexora.core.errors import ConflictError
from nexora.core.middleware import API_SECURITY_HEADERS
from tests.conftest import make_settings


async def test_health_ok(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_health_does_not_leak_version(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert "version" not in response.text
    assert "server" not in {k.lower() for k in response.headers}


async def test_health_degraded_when_database_unreachable() -> None:
    # Port 1 ist geschlossen: Verbindung wird sofort abgelehnt.
    settings = make_settings("postgresql://nobody:x@127.0.0.1:1/none")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://t") as ac:
            response = await ac.get("/api/v1/health")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}


async def test_security_headers(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    for name, value in API_SECURITY_HEADERS.items():
        assert response.headers[name] == value


async def test_request_id_generated_and_valid_one_kept(client: AsyncClient) -> None:
    generated = await client.get("/api/v1/health")
    assert len(generated.headers["x-request-id"]) == 32

    kept = await client.get("/api/v1/health", headers={"X-Request-ID": "abc-12345678"})
    assert kept.headers["x-request-id"] == "abc-12345678"


@pytest.mark.parametrize("bad", ["kurz", "<script>alert(1)</script>xxxx", "a" * 65])
async def test_invalid_request_id_is_replaced(client: AsyncClient, bad: str) -> None:
    response = await client.get("/api/v1/health", headers={"X-Request-ID": bad})
    assert response.headers["x-request-id"] != bad


async def test_unknown_route_is_problem_json(client: AsyncClient) -> None:
    response = await client.get("/api/v1/gibt-es-nicht")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "not_found"


async def test_method_not_allowed(client: AsyncClient) -> None:
    response = await client.post("/api/v1/health")
    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"


async def test_openapi_disabled_in_production(settings: Settings) -> None:
    prod = settings.model_copy(update={"environment": "production"})
    app = create_app(prod)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as ac:
        assert (await ac.get("/api/v1/openapi.json")).status_code == 404
        assert (await ac.get("/api/v1/docs")).status_code == 404


@pytest.fixture
async def error_client(migrated_settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(migrated_settings)
    router = APIRouter()

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("geheimes Detail password=hunter2")

    @router.get("/conflict")
    async def conflict() -> None:
        raise ConflictError("Asset wurde zwischenzeitlich geändert")

    @router.get("/items/{item_id}")
    async def item(item_id: int) -> dict[str, int]:
        return {"id": item_id}

    app.include_router(router, prefix="/api/v1/test")
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://t") as ac,
    ):
        yield ac


async def test_unexpected_error_hides_details(error_client: AsyncClient) -> None:
    response = await error_client.get("/api/v1/test/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert len(body["error_id"]) == 32
    assert "hunter2" not in response.text
    assert "RuntimeError" not in response.text


async def test_domain_error(error_client: AsyncClient) -> None:
    response = await error_client.get("/api/v1/test/conflict")
    assert response.status_code == 409
    assert response.json()["detail"] == "Asset wurde zwischenzeitlich geändert"


async def test_validation_error_does_not_echo_input(error_client: AsyncClient) -> None:
    response = await error_client.get("/api/v1/test/items/geheim123")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_failed"
    assert body["errors"][0]["loc"] == ["path", "item_id"]
    assert "geheim123" not in response.text


async def test_health_supports_head(client: AsyncClient) -> None:
    # Viele Überwachungsdienste prüfen per HEAD.
    response = await client.head("/api/v1/health")
    assert response.status_code == 200
    assert response.content == b""
