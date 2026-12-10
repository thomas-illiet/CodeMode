from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from code_mode_gateway.portal.api.boundary import APIBoundary
from code_mode_gateway.portal.api.schemas import CreateConnector


def test_catalog_requests_require_structured_tool_selectors():
    payload = {
        "connector_id": "inventory",
        "namespace": "inventory",
        "label": "Inventory",
        "endpoint": "https://inventory.example.test/mcp",
    }
    with pytest.raises(ValidationError, match="allowed_tools"):
        CreateConnector.model_validate(payload | {"allowed_tools": ["get_asset"]})

    request = CreateConnector.model_validate(payload | {"allowed_tools": [{"name": "get_asset"}]})
    assert request.model_dump(mode="json")["allowed_tools"] == [{"name": "get_asset"}]


async def test_mutation_body_chunks_are_replayed_and_headers_stay_private():
    scope = {"type": "http", "method": "POST"}
    receive = AsyncMock(
        side_effect=[
            {"type": "http.request", "body": b'{"value":', "more_body": True},
            {"type": "http.request", "body": b'"fixture"}'},
            {"type": "http.disconnect"},
        ]
    )
    send = AsyncMock()

    async def app(_scope, inbound, outbound):
        assert await inbound() == {
            "type": "http.request",
            "body": b'{"value":"fixture"}',
            "more_body": False,
        }
        assert await inbound() == {"type": "http.disconnect"}
        await outbound(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"vary", b"Origin")],
            }
        )
        await outbound({"type": "http.response.body", "body": b"{}"})

    await APIBoundary(app)(scope, receive, send)
    headers = send.await_args_list[0].args[0]["headers"]
    assert dict(headers) == {b"vary": b"Origin, Cookie", b"cache-control": b"no-store"}


async def test_disconnected_mutation_never_reaches_application():
    app = AsyncMock()
    send = AsyncMock()
    receive = AsyncMock(return_value={"type": "http.disconnect"})
    await APIBoundary(app)({"type": "http", "method": "PATCH"}, receive, send)
    app.assert_not_awaited()
    send.assert_not_awaited()


async def test_failure_after_started_response_does_not_log_internal_error(caplog):
    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise ValueError("private failure")

    with pytest.raises(RuntimeError, match="could not complete") as failure:
        await APIBoundary(app)({"type": "http", "method": "GET"}, AsyncMock(), AsyncMock())
    assert "private failure" not in str(failure.value)
    assert "private failure" not in caplog.text
