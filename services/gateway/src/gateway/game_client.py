"""Calls the game service over HTTP on behalf of the web app.

The gateway does not understand games. It hands a request to the game service and hands the
answer back. This module is the only place that makes that call, so the timeout, the headers
that travel along and the error handling are in one spot.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import httpx2
from infestigator_common import CORRELATION_HEADER, Boundary, BoundaryError, get_correlation_id

FORWARDED_REQUEST_HEADERS: Final = ("authorization", "idempotency-key", "content-type")
"""Request headers passed on to the game service. Everything else (cookies, browser details,
forwarding headers) stops at the gateway."""

RETURNED_RESPONSE_HEADERS: Final = ("retry-after", "www-authenticate")
"""Response headers of the game service passed back to the web app."""


@dataclass(frozen=True, slots=True)
class GameReply:
    """What the game service answered.

    Attributes:
        status_code: Its HTTP status.
        content: The body, as the bytes it sent.
        is_json: Whether it declared the body as JSON. Every answer of the game service is.
        headers: The few response headers that are passed back to the web app.
    """

    status_code: int
    content: bytes
    is_json: bool
    headers: dict[str, str]


class GameClient:
    """Sends requests to the game service."""

    def __init__(self, http: httpx2.AsyncClient) -> None:
        """Keep the HTTP client. It carries the game service's address and the timeout."""
        self._http = http

    async def send(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        query: str = "",
        body: bytes | None = None,
    ) -> GameReply:
        """Send one request to the game service and return its answer, whatever the status.

        An error status (404, 409, 422, ...) is an answer, not a failure: the game service
        explains what the player did wrong, and that explanation goes back to the web app.

        Args:
            method: HTTP method.
            path: Path on the game service, for example ``/sessions``.
            headers: The incoming request's headers. Only a fixed few are passed on.
            query: The incoming request's query string, passed on unchanged.
            body: The incoming request's body, passed on unchanged.

        Raises:
            BoundaryError: The game service could not be reached or did not answer in time.
        """
        forwarded = {name: headers[name] for name in FORWARDED_REQUEST_HEADERS if name in headers}
        correlation_id = get_correlation_id()
        if correlation_id is not None:
            # The same ID in both services' logs ties a player's request together end to end.
            forwarded[CORRELATION_HEADER] = correlation_id
        try:
            response = await self._http.request(
                method, path, params=query or None, content=body, headers=forwarded
            )
        except httpx2.HTTPError as exc:
            raise BoundaryError(Boundary.HTTP, "GameClient.send", exc) from exc
        return GameReply(
            status_code=response.status_code,
            content=response.content,
            is_json=response.headers.get("content-type", "").startswith("application/json"),
            headers={
                name: response.headers[name]
                for name in RETURNED_RESPONSE_HEADERS
                if name in response.headers
            },
        )
