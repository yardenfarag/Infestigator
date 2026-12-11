"""Gateway tests that need no Redis: correlation IDs, error shape, behavior when Redis is down."""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.settings import GatewaySettings
from pydantic import BaseModel, Field

# Nothing listens on port 1, so every Redis call fails at once with "connection refused".
UNREACHABLE_REDIS = "redis://127.0.0.1:1/0"
HEADER = "X-Correlation-ID"


class _Echo(BaseModel):
    """Request body of the test-only route below."""

    rounds: int = Field(ge=1, le=10)


def build_app(settings: GatewaySettings) -> FastAPI:
    """Create the app with two extra test-only routes."""
    app = create_app(settings)

    @app.post("/test/echo")
    async def echo(body: _Echo) -> _Echo:
        """Return the validated body, to exercise request validation."""
        return body

    @app.get("/test/crash")
    async def crash() -> None:
        """Fail in a way nobody planned for."""
        raise RuntimeError("secret internal detail")

    return app


@pytest.fixture
def client(make_settings: Callable[..., GatewaySettings]) -> Iterator[TestClient]:
    """A test client for the app, pointed at a Redis that is not there.

    The ``with`` block runs the app's startup and shutdown code.
    """
    app = build_app(make_settings(UNREACHABLE_REDIS, timeout_seconds=0.5))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_healthz_is_ok_even_when_redis_is_down(client: TestClient) -> None:
    """Liveness does not depend on Redis: the process itself is fine."""
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_reports_not_ready_when_redis_is_down(client: TestClient) -> None:
    """Readiness fails with 503 and names the failing dependency."""
    response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "checks": {"redis": "unreachable"}}


def test_api_fails_closed_when_redis_is_down(client: TestClient) -> None:
    """With no working rate limiter, API requests are refused with 503, not let through."""
    response = client.get("/api/v1/ping")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "dependency_unavailable"


def test_a_correlation_id_is_generated_when_none_is_sent(client: TestClient) -> None:
    """Every response carries a correlation ID, created by the gateway if needed."""
    response = client.get("/healthz")

    UUID(response.headers[HEADER])  # raises if it is not a UUID


def test_a_valid_incoming_correlation_id_is_kept(client: TestClient) -> None:
    """A well-formed ID sent by the caller is used as is and returned."""
    response = client.get("/healthz", headers={HEADER: "web-app-request-0001"})

    assert response.headers[HEADER] == "web-app-request-0001"


@pytest.mark.parametrize(
    "bad_id", ["short", "has space in it", "x" * 65, "<script>alert(1)</script>"]
)
def test_a_malformed_incoming_correlation_id_is_replaced(client: TestClient, bad_id: str) -> None:
    """A suspicious ID from the caller is thrown away and a fresh one is generated."""
    response = client.get("/healthz", headers={HEADER: bad_id})

    assert response.headers[HEADER] != bad_id
    UUID(response.headers[HEADER])


def test_unknown_route_returns_the_standard_error_shape(client: TestClient) -> None:
    """A 404 has the same JSON shape as every other error, including the correlation ID."""
    response = client.get("/nope", headers={HEADER: "web-app-request-0002"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Not Found",
            "correlation_id": "web-app-request-0002",
        }
    }


def test_validation_error_lists_the_invalid_fields(client: TestClient) -> None:
    """An invalid request body gets 422 and says which field is wrong."""
    response = client.post("/test/echo", json={"rounds": 99})

    error = response.json()["error"]
    assert response.status_code == 422
    assert error["code"] == "validation_error"
    assert error["details"][0]["field"] == "body.rounds"
    assert "less than or equal to 10" in error["details"][0]["problem"]


def test_unexpected_error_hides_internal_details(client: TestClient) -> None:
    """A crash returns a generic 500 with the correlation ID and nothing about the cause."""
    response = client.get("/test/crash", headers={HEADER: "web-app-request-0003"})

    assert response.status_code == 500
    assert response.headers[HEADER] == "web-app-request-0003"
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "Something went wrong on our side.",
            "correlation_id": "web-app-request-0003",
        }
    }
    assert "secret internal detail" not in response.text
