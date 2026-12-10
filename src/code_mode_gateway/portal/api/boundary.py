"""Enforce request-size, cache, and error boundaries around the portal API."""

import logging

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_MAX_JSON_BYTES = 64 * 1024
logger = logging.getLogger(__name__)


class BodyTooLargeError(Exception):
    """The API request exceeds its body limit."""


async def _read_body(receive: Receive) -> bytes | None:
    """Read a bounded ASGI request body or return none after disconnect."""
    chunks = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        chunk = message.get("body", b"")
        if len(chunks) + len(chunk) > _MAX_JSON_BYTES:
            raise BodyTooLargeError
        chunks.extend(chunk)
        if not message.get("more_body", False):
            return bytes(chunks)


def _replay_body(body: bytes, receive: Receive) -> Receive:
    """Return a receiver that replays a buffered body before live messages."""
    buffered: bytes | None = body

    async def replay() -> Message:
        """Return the buffered request once, then delegate to the receiver."""
        nonlocal buffered
        if buffered is None:
            return await receive()
        message: Message = {"type": "http.request", "body": buffered, "more_body": False}
        buffered = None
        return message

    return replay


class APIBoundary:
    """Protect portal API requests and normalize unhandled failures."""

    def __init__(self, app: ASGIApp) -> None:
        """Initialize the boundary around an ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply API boundary rules to an incoming ASGI exchange."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_headers(message: Message) -> None:
            """Mark response starts as private and cookie-varying."""
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers.add_vary_header("Cookie")
            await send(message)

        if scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            try:
                body = await _read_body(receive)
            except BodyTooLargeError:
                response = JSONResponse(
                    {"detail": "The request exceeds the size limit."}, status_code=413
                )
                await response(scope, receive, send_headers)
                return
            if body is None:
                return

            request_body = _replay_body(body, receive)
        else:
            request_body = receive

        try:
            await self.app(scope, request_body, send_headers)
        except Exception:  # noqa: BLE001 - prevent body or exception contents from reaching logs
            logger.error("portal_api_failed")  # noqa: TRY400 - intentionally omit the exception
            if started:
                raise RuntimeError("The portal API could not complete its response.") from None
            response = JSONResponse({"detail": "The portal API is unavailable."}, status_code=500)
            await response(scope, receive, send_headers)
