from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from mcp_types import Tool, ToolAnnotations
from pydantic import ValidationError

from code_mode_gateway.catalog.config import Manifest, Upstream
from code_mode_gateway.persistence import Database, RevisionConflictError
from code_mode_gateway.upstreams import personal

SOURCE = {
    "id": "test",
    "namespace": "test",
    "label": "Personal tools",
    "url": "https://example.test/mcp",
    "auth": {"header": "X-Access-Token", "value": "{token}"},
    "allowed_tools": [{"name": "read"}],
}
CONFIGURED = {
    **SOURCE,
    "id": "configured",
    "namespace": "configured",
    "label": "Managed tools",
    "auth": {"header": "X-Access-Key", "value": "{token}", "token": "fixture-configured"},
}
ANONYMOUS = {
    "id": "public",
    "namespace": "public",
    "label": "Public tools",
    "url": SOURCE["url"],
    "allowed_tools": SOURCE["allowed_tools"],
}
MTLS = {
    **ANONYMOUS,
    "id": "secure",
    "namespace": "secure",
    "label": "Certificate tools",
    "tls": {
        "client_cert_file": "/run/secrets/upstream/client.pem",
        "client_key_file": "/run/secrets/upstream/client.key",
    },
}


@pytest.mark.parametrize(
    ("adapter", "endpoint"),
    [
        ("github", "https://api.githubcopilot.com/mcp/readonly"),
        ("atlassian", "https://mcp.atlassian.com/v2/mcp"),
    ],
)
def test_saas_manifest_pins_the_official_read_only_endpoint(adapter, endpoint):
    with pytest.raises(ValidationError):
        Upstream.model_validate({**SOURCE, "adapter": adapter})

    source = Upstream.model_validate({**SOURCE, "adapter": adapter, "url": endpoint})
    assert source.is_personal
    expected_url = endpoint + ("?tools=all" if adapter == "atlassian" else "")
    assert source.remote_url == expected_url


@pytest.fixture
def store():
    now = datetime.now(UTC)
    instance = SimpleNamespace(id="test", enabled=True, updated_at=now)
    row = SimpleNamespace(
        id=uuid4(),
        connector_id="test",
        enabled=True,
        status="connected",
        revision=1,
        method="personal",
    )
    credential = SimpleNamespace(connection=row, secrets={"access_token": "personal"})
    backend = SimpleNamespace(
        instance=instance,
        row=row,
        credential=credential,
        list_connectors=AsyncMock(return_value=[instance]),
        list_connections=AsyncMock(return_value=[row]),
        active_connection_counts=AsyncMock(return_value={"test": 1}),
        get_connector=AsyncMock(return_value=instance),
        get_connection=AsyncMock(return_value=row),
        get_principal=AsyncMock(return_value=SimpleNamespace(suspended_at=None)),
        read_credential=AsyncMock(return_value=credential),
        ensure_connector=AsyncMock(),
        upsert_connector=AsyncMock(),
        save_credential=AsyncMock(return_value=row),
        set_connection_enabled=AsyncMock(return_value=True),
        set_shared_connection_enabled=AsyncMock(),
        delete_connection=AsyncMock(),
        audit=AsyncMock(),
    )

    async def active_connection_revisions(_user_id, connector_ids, *, method):
        instances = {
            entry.id: entry.updated_at
            for entry in backend.list_connectors.return_value
            if entry.enabled
        }
        return {
            entry.connector_id: (entry.revision, instances[entry.connector_id], entry.id)
            for entry in backend.list_connections.return_value
            if entry.connector_id in connector_ids
            and entry.connector_id in instances
            and entry.enabled
            and entry.method == method
            and entry.status == "connected"
        }

    backend.active_connection_revisions = AsyncMock(side_effect=active_connection_revisions)
    return backend


def _service(store, *sources):
    @asynccontextmanager
    async def transaction():
        yield store

    manifest = Manifest.model_validate({"version": 1, "upstreams": sources})
    return personal.ConnectorService(Mock(spec=Database, transaction=transaction), manifest)


@pytest.fixture
def connectors(store):
    return _service(store, SOURCE)


async def test_mixed_catalog_views_require_explicit_shared_activation(store):
    tagged_shared = {**CONFIGURED, "tags": ["  Repositories ", "Développement"]}
    service = _service(store, tagged_shared, SOURCE, ANONYMOUS)
    user = uuid4()
    store.list_connectors.return_value.extend(
        [
            SimpleNamespace(id="configured", enabled=False, updated_at=store.instance.updated_at),
            SimpleNamespace(id="public", enabled=True, updated_at=store.instance.updated_at),
        ],
    )
    store.list_connections.return_value.extend(
        [
            SimpleNamespace(
                connector_id="configured", enabled=False, status="reconnect", method="shared"
            ),
            SimpleNamespace(
                connector_id="public", enabled=False, status="connected", method="shared"
            ),
        ],
    )

    views = await service.list_connectors(user)
    assert [(view.id, view.credential_mode) for view in views] == [
        ("configured", "configured"),
        ("test", "personal"),
        ("public", "anonymous"),
    ]
    assert [view.globally_enabled for view in views] == [False, True, True]
    assert [view.enabled for view in views] == [False, True, False]
    assert all(view.status == "connected" for view in views)
    assert {view.id: view.tags for view in views} == {
        "configured": ("Repositories", "Développement"),
        "test": (),
        "public": (),
    }
    assert "fixture-configured" not in repr(views)
    assert await service.available(user) == {"test": (1, store.instance.updated_at, store.row.id)}


async def test_catalog_lists_active_counts_for_personal_and_shared_connectors(store):
    unconfigured = {**SOURCE, "id": "empty", "namespace": "empty"}
    store.active_connection_counts.side_effect = [{"test": 3}, {"public": 2}]
    service = _service(store, SOURCE, CONFIGURED, unconfigured, ANONYMOUS, MTLS)

    views = await service.list_connectors(uuid4())

    assert {view.id: view.active_count for view in views} == {
        "test": 3,
        "configured": 0,
        "empty": 0,
        "public": 2,
        "secure": 0,
    }
    store.read_credential.assert_not_awaited()


@pytest.mark.parametrize(
    ("source", "mode"), [(CONFIGURED, "configured"), (ANONYMOUS, "anonymous"), (MTLS, "mtls")]
)
async def test_shared_activation_requires_no_personal_credential(store, source, mode):
    store.list_connectors.return_value = []
    store.list_connections.return_value = []
    store.active_connection_counts.return_value = {}
    service = _service(store, source)
    user, connector_id = uuid4(), source["id"]
    prior = personal.ConnectorCredential("stale-user-value", 1, datetime.now(UTC))

    assert await service.list_connectors(user) == [
        personal.ConnectorView(
            id=connector_id,
            label=source["label"],
            globally_enabled=True,
            enabled=False,
            status="connected",
            credential_mode=mode,
            active_count=0,
        ),
    ]
    assert await service.available(user) == {}
    assert not await service.is_current(user, connector_id, prior)
    for action in (
        partial(service.set_token, user, connector_id, "fixture"),
        partial(service.test, user, connector_id),
        partial(service.delete, user, connector_id),
        partial(service.credential, user, connector_id),
        partial(service.set_global_enabled, connector_id, enabled=False),
    ):
        with pytest.raises(personal.ConnectorError, match="catalog manages this connector"):
            await action()
    await service.set_enabled(user, connector_id, enabled=True)
    store.ensure_connector.assert_awaited_once_with(connector_id)
    store.set_shared_connection_enabled.assert_awaited_once_with(user, connector_id, enabled=True)
    store.read_credential.assert_not_awaited()


async def test_personal_connection_lifecycle_and_current_revision(store, connectors, monkeypatch):
    user = uuid4()
    probe = AsyncMock(return_value=True)
    monkeypatch.setattr(connectors, "_probe", probe)
    status = (await connectors.list_connectors(user))[0]
    assert status.enabled
    assert status.status == "connected"
    assert await connectors.available(user) == {
        "test": (1, store.instance.updated_at, store.row.id)
    }
    with pytest.raises(personal.ConnectorError, match="Connector not found"):
        await connectors.set_token(user, "unknown", "value")
    for bad_value in ("", "word space", "é", "control\t", "x" * 8193):
        with pytest.raises(personal.ConnectorError, match="valid personal token"):
            await connectors.set_token(user, "test", bad_value)
    probe.return_value = False
    with pytest.raises(personal.ConnectorError, match="Could not verify"):
        await connectors.set_token(user, "test", "invalid")
    probe.return_value = True
    await connectors.set_token(user, "test", "approved")
    store.save_credential.assert_awaited_once_with(
        user,
        "test",
        method="personal",
        secrets={"access_token": "approved"},
        expected_revision=1,
        expected_id=store.row.id,
    )
    await connectors.set_global_enabled("test", enabled=True)
    await connectors.set_enabled(user, "test", enabled=True)
    await connectors.set_enabled(user, "test", enabled=False)
    store.set_connection_enabled.return_value = False
    with pytest.raises(personal.ConnectorError, match="Verify the service connection"):
        await connectors.set_enabled(user, "test", enabled=True)

    assert await connectors.test(user, "test")
    credential = await connectors.credential(user, "test")
    assert credential.token == store.credential.secrets["access_token"]
    assert "personal" not in repr(credential)
    assert await connectors.is_current(user, "test", credential)
    store.row.revision += 1
    assert not await connectors.is_current(user, "test", credential)
    store.row.enabled = False
    with pytest.raises(personal.ConnectorError, match="inactive"):
        await connectors.credential(user, "test")
    await connectors.delete(user, "test")
    store.get_connection.assert_awaited_with(user, "test", for_update=True)
    store.delete_connection.assert_awaited_once_with(user, "test")
    store.list_connections.return_value = []
    assert (await connectors.list_connectors(user))[0].status == "disconnected"
    store.instance.enabled = False
    with pytest.raises(personal.ConnectorError, match="disabled"):
        await connectors.credential(user, "test")


async def test_shared_connection_requires_personal_replacement_and_detects_conflict(
    store, connectors, monkeypatch
):
    user = uuid4()
    previous = await connectors.credential(user, "test")
    store.row.method = "shared"
    status = (await connectors.list_connectors(user))[0]
    assert status.status == "reconnect"
    assert not status.enabled
    assert await connectors.available(user) == {}
    assert not await connectors.is_current(user, "test", previous)
    with pytest.raises(personal.ConnectorError, match="new token"):
        await connectors.credential(user, "test")
    store.read_credential.assert_awaited_with(
        user, "test", method="personal", expected_identity=None
    )
    mock_probe = AsyncMock(return_value=True)
    monkeypatch.setattr(connectors, "_probe", mock_probe)
    store.save_credential.side_effect = RevisionConflictError("private diagnostic")
    with pytest.raises(personal.ConnectorError, match="connection changed") as exc:
        await connectors.set_token(user, "test", "replacement")
    assert "private diagnostic" not in str(exc.value)


def _tool(name="read", annotations=None):
    return Tool(name=name, input_schema={"type": "object"}, annotations=annotations)


_READ_ONLY = ToolAnnotations(read_only_hint=True)


@pytest.fixture
def probe_tools(store, monkeypatch):
    list_tools = AsyncMock()
    client = SimpleNamespace(list_tools=list_tools)

    @asynccontextmanager
    async def connect(source, *, token):
        assert source.url == SOURCE["url"]
        assert token == store.credential.secrets["access_token"]
        yield client

    monkeypatch.setattr(personal, "connect", connect)
    return list_tools


@pytest.fixture
def explorer_remote(monkeypatch):
    seen = Mock()
    client = SimpleNamespace(list_tools=AsyncMock(), call_tool=AsyncMock())

    @asynccontextmanager
    async def connect(source, *, token=None):
        seen(source.id, token)
        yield client

    monkeypatch.setattr(personal, "connect", connect)
    return client, seen


async def test_explorer_classifies_every_discovered_tool(store, explorer_remote):
    client, seen = explorer_remote
    allowed = [
        {"names": ["read", "duplicate", "bad-schema", "write", "no-hint"]},
        {"regex": "read"},
    ]
    service = _service(
        store,
        {
            **SOURCE,
            "description": "Internal work items.",
            "tags": ["Issue tracking", "Development"],
            "allowed_tools": allowed,
        },
    )
    input_schema = {"type": "object", "properties": {"project": {"type": "string"}}}
    output_schema = {"type": "object"}
    documented = Tool.model_validate(
        {
            "name": "read",
            "description": "Read <project> issues.",
            "inputSchema": input_schema,
            "outputSchema": output_schema,
            "annotations": {"readOnlyHint": True},
            "_meta": {"opaque": "never-display-remote-metadata"},
        }
    )
    client.list_tools.return_value = [
        documented,
        _tool("unconfigured", _READ_ONLY),
        _tool("duplicate", _READ_ONLY),
        _tool("duplicate", _READ_ONLY),
        _tool("bad-schema", _READ_ONLY).model_copy(update={"input_schema": {"type": "bad"}}),
        _tool("write", ToolAnnotations(read_only_hint=True, destructive_hint=True)),
        _tool("no-hint"),
        _tool("bad name"),
        _tool("x" * 129, _READ_ONLY),
        _tool("unconfigured-output", _READ_ONLY).model_copy(
            update={"output_schema": {"type": "bad"}}
        ),
    ]
    user = uuid4()
    result = await service.list_tools(user, "test")

    assert result.status == "ready"
    assert result.connector.description == "Internal work items."
    assert result.connector.tags == ("Issue tracking", "Development")
    assert result.connector.active_count is None
    store.active_connection_counts.assert_not_awaited()
    assert (await service.list_connectors(user))[0].description == result.connector.description
    (
        read,
        unlisted,
        duplicate,
        other_duplicate,
        bad_schema,
        write,
        no_hint,
        bad_name,
        long,
        bad_output,
    ) = result.tools
    assert read.name == "test___read"
    assert read.status == "available"
    assert read.description == "Read <project> issues."
    assert read.input_schema == input_schema
    assert read.output_schema == output_schema
    assert read.exclusion_reasons == ()
    assert all(tool.status == "excluded" for tool in result.tools[1:])
    assert unlisted.exclusion_reasons == ("not_allowlisted",)
    assert unlisted.input_schema == {"type": "object"}
    assert duplicate.exclusion_reasons == other_duplicate.exclusion_reasons == ("duplicate_name",)
    assert len({tool.discovery_id for tool in result.tools}) == len(result.tools)
    assert bad_schema.exclusion_reasons == ("invalid_input_schema",)
    assert bad_schema.input_schema is None
    assert write.exclusion_reasons == ("destructive",)
    assert no_hint.exclusion_reasons == ("not_read_only",)
    assert bad_name.exclusion_reasons == (
        "invalid_name",
        "not_read_only",
        "not_allowlisted",
        "invalid_public_name",
    )
    assert "invalid_public_name" in long.exclusion_reasons
    assert len(long.name) == 129
    assert bad_output.exclusion_reasons == ("not_allowlisted", "invalid_output_schema")
    assert bad_output.output_schema is None
    assert "never-display-remote-metadata" not in repr(result)
    seen.assert_called_once_with("test", store.credential.secrets["access_token"])
    store.read_credential.assert_awaited_once_with(
        user, "test", method="personal", expected_identity=None
    )
    assert store.get_principal.await_count == 2
    client.call_tool.assert_not_awaited()


async def test_explorer_lists_all_allowlisted_tools_without_preferences(store, explorer_remote):
    client, _ = explorer_remote
    service = _service(
        store,
        {**SOURCE, "allowed_tools": [{"name": "read"}, {"name": "lookup"}]},
    )
    client.list_tools.return_value = [_tool("read", _READ_ONLY), _tool("lookup", _READ_ONLY)]
    catalog = await service.list_tools(uuid4(), "test")
    assert {tool.name: tool.status for tool in catalog.tools} == {
        "test___read": "available",
        "test___lookup": "available",
    }


@pytest.mark.parametrize("source", [CONFIGURED, ANONYMOUS, MTLS])
async def test_explorer_shared_modes_require_activation_and_skip_secrets(
    store, explorer_remote, source
):
    client, seen = explorer_remote
    client.list_tools.return_value = [_tool(annotations=_READ_ONLY)]
    connector_id = source["id"]
    service = _service(store, source)
    store.get_connection.return_value = None
    assert (await service.list_tools(uuid4(), connector_id)).status == "inactive"
    seen.assert_not_called()

    store.row.method = "shared"
    store.get_connection.return_value = store.row
    result = await service.list_tools(uuid4(), connector_id)

    assert result.status == "ready"
    assert [tool.name for tool in result.tools] == [f"{connector_id}___read"]
    seen.assert_called_once_with(connector_id, None)
    store.read_credential.assert_not_awaited()
    assert store.get_principal.await_count == 3
    client.call_tool.assert_not_awaited()


async def test_explorer_hides_tools_for_inactive_connections(store, connectors, explorer_remote):
    client, seen = explorer_remote
    user = uuid4()
    with pytest.raises(personal.ConnectorError, match="Connector not found"):
        await connectors.list_tools(user, "unknown")
    store.instance.enabled = False
    assert (await connectors.list_tools(user, "test")).status == "inactive"
    store.instance.enabled = True
    store.row.enabled = False
    assert (await connectors.list_tools(user, "test")).status == "inactive"
    store.row.enabled = True
    store.row.method = "shared"
    result = await connectors.list_tools(user, "test")
    assert result.status == "inactive"
    assert result.connector.status == "reconnect"
    assert result.tools == ()
    seen.assert_not_called()
    client.list_tools.assert_not_awaited()
    store.read_credential.assert_not_awaited()


@pytest.mark.parametrize("change", ["deleted", "replaced"])
async def test_explorer_hides_credentials_changed_during_lookup(
    store, connectors, explorer_remote, change
):
    client, seen = explorer_remote
    if change == "deleted":
        store.read_credential.return_value = None
    else:
        store.credential.connection = SimpleNamespace(**(vars(store.row) | {"id": uuid4()}))
    result = await connectors.list_tools(uuid4(), "test")
    assert result.status == "inactive"
    assert result.tools == ()
    store.read_credential.assert_awaited_once()
    seen.assert_not_called()
    client.list_tools.assert_not_awaited()


@pytest.mark.parametrize(
    "change", ["suspension", "replacement", "revision", "global-policy", "disabled"]
)
async def test_explorer_discards_results_when_access_changes(
    store, connectors, explorer_remote, change
):
    client, seen = explorer_remote

    async def fetch():
        if change == "suspension":
            store.get_principal.return_value = SimpleNamespace(suspended_at=datetime.now(UTC))
        elif change == "replacement":
            store.row.id = uuid4()
        elif change == "revision":
            store.row.revision += 1
        elif change == "global-policy":
            store.instance.updated_at = datetime.now(UTC)
        else:
            store.row.enabled = False
        return [_tool(annotations=_READ_ONLY)]

    client.list_tools.side_effect = fetch
    result = await connectors.list_tools(uuid4(), "test")
    assert result.status == "inactive"
    assert result.tools == ()
    seen.assert_called_once()
    client.call_tool.assert_not_awaited()


async def test_explorer_distinguishes_valid_empty_results_from_remote_failure(
    connectors, explorer_remote
):
    client, _ = explorer_remote
    client.list_tools.side_effect = [[], TimeoutError("upstream private diagnostic")]
    user = uuid4()
    empty = await connectors.list_tools(user, "test")
    assert empty.status == "ready"
    assert empty.tools == ()
    failed = await connectors.list_tools(user, "test")
    assert failed.status == "unavailable"
    assert failed.tools == ()
    assert "upstream private diagnostic" not in repr(failed)


async def test_explorer_redacts_known_secrets_without_matching_short_substrings(
    store, connectors, explorer_remote
):
    client, _ = explorer_remote
    user = uuid4()
    credential_value = "a"
    store.credential.secrets["access_token"] = credential_value
    tool = _tool(annotations=_READ_ONLY)
    client.list_tools.return_value = [tool.model_copy(update={"description": "A data report."})]
    allowed = await connectors.list_tools(user, "test")
    assert [entry.name for entry in allowed.tools] == ["test___read"]
    client.list_tools.return_value = [tool.model_copy(update={"description": credential_value})]
    (hidden,) = (await connectors.list_tools(user, "test")).tools
    assert hidden.redacted
    assert hidden.description == ""

    opaque_value = "fixture-secret-explorer-0001"
    store.credential.secrets["access_token"] = opaque_value
    client.list_tools.return_value = [
        tool.model_copy(
            update={
                "name": opaque_value,
                "input_schema": {"type": "object", "description": f"echo {opaque_value}"},
            }
        )
    ]
    result = await connectors.list_tools(user, "test")
    (hidden,) = result.tools
    assert hidden.status == "excluded"
    assert hidden.exclusion_reasons == ("not_allowlisted", "sensitive_metadata")
    assert hidden.redacted
    assert hidden.name == "Hidden tool"
    assert hidden.input_schema is None
    assert opaque_value not in repr(result)


@pytest.mark.parametrize(
    ("catalog", "accepted"),
    [
        pytest.param([_tool(annotations=_READ_ONLY)], True, id="approved-read-only"),
        pytest.param(
            [_tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False))],
            True,
            id="read-only-nondestructive",
        ),
        pytest.param([_tool("different", _READ_ONLY)], False, id="unconfigured"),
        pytest.param([_tool()], False, id="no-annotations"),
        pytest.param([_tool(annotations=ToolAnnotations())], False, id="no-read-hint"),
        pytest.param(
            [_tool(annotations=ToolAnnotations(read_only_hint=False))],
            False,
            id="explicit-write",
        ),
        pytest.param(
            [_tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=True))],
            False,
            id="explicit-destructive",
        ),
        pytest.param(
            [_tool(annotations=_READ_ONLY), _tool()],
            False,
            id="duplicate-name",
        ),
        pytest.param(
            [_tool("different"), _tool("different", _READ_ONLY), _tool(annotations=_READ_ONLY)],
            True,
            id="unrelated-duplicates",
        ),
        pytest.param([], False, id="empty-list"),
        pytest.param(OSError("fixture"), False, id="upstream-unavailable"),
    ],
)
async def test_personal_probe_uses_catalog_read_only_selection(
    connectors, probe_tools, catalog, accepted
):
    probe_tools.side_effect = [catalog]
    assert await connectors.test(uuid4(), "test") is accepted
    probe_tools.assert_awaited_once()


@pytest.mark.parametrize("selector", [{"names": ["read", "fetch"]}, {"regex": "read|fetch"}])
async def test_personal_probe_supports_group_and_regex_selection(store, probe_tools, selector):
    connectors = _service(store, {**SOURCE, "allowed_tools": [selector]})
    probe_tools.return_value = [_tool("fetch", _READ_ONLY)]
    assert await connectors.test(uuid4(), "test")


async def test_personal_probe_refuses_missing_token(store, connectors, monkeypatch):
    probe = AsyncMock()
    monkeypatch.setattr(connectors, "_probe", probe)
    store.credential.secrets.clear()
    with pytest.raises(personal.ConnectorError, match="Service access is unavailable"):
        await connectors.test(uuid4(), "test")
    probe.assert_not_awaited()
