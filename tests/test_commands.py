import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import yaml
from cryptography.fernet import Fernet
from fastmcp import Client
from mcp_types import Tool, ToolAnnotations

from code_mode_gateway import demo
from code_mode_gateway.catalog import __main__ as catalog_cli
from code_mode_gateway.catalog import bootstrap as catalog_bootstrap
from code_mode_gateway.observability import logging as observability_logging
from code_mode_gateway.observability import tracing
from code_mode_gateway.portal import openapi as portal_openapi
from code_mode_gateway.transport import gateway as gateway_cli
from code_mode_gateway.transport.settings import ManagedSettings
from code_mode_gateway.upstreams.client import connect


def test_portal_openapi_exports_the_web_contract_without_secrets(monkeypatch, capsys):
    monkeypatch.delenv("OIDC_CLIENT_SECRET_FILE", raising=False)
    monkeypatch.delenv("CODEMODE_DATABASE_URL_FILE", raising=False)
    portal_openapi.main()
    schema = json.loads(capsys.readouterr().out)
    assert schema["servers"] == [{"url": "/api/v1"}]
    assert "/session" in schema["paths"]
    assert "/mcp-tokens" in schema["paths"]
    assert "/admin/connectors" in schema["paths"]
    assert "/admin/users/{principal_id}/role" in schema["paths"]
    assert "/mcp" not in schema["paths"]


@pytest.mark.parametrize("seed_failure", [False, True])
def test_catalog_bootstrap_uses_configured_database_and_hides_internal_errors(
    monkeypatch, seed_failure
):
    monkeypatch.setenv("CODEMODE_MANIFEST", "config/demo.yaml")
    monkeypatch.setattr(
        catalog_bootstrap, "database_url_from_env", lambda: "postgresql://test/demo"
    )
    database = SimpleNamespace(check=AsyncMock(), close=AsyncMock())
    create_database = Mock(return_value=database)
    monkeypatch.setattr(catalog_bootstrap, "Database", create_database)
    failure = RuntimeError("internal setup detail") if seed_failure else None
    registry = SimpleNamespace(bootstrap=AsyncMock(side_effect=failure))
    monkeypatch.setattr(catalog_bootstrap, "PublishedCatalog", Mock(return_value=registry))

    if seed_failure:
        with pytest.raises(SystemExit, match=r"^Connector catalog bootstrap failed\.$"):
            catalog_bootstrap.main()
    else:
        catalog_bootstrap.main()

    create_database.assert_called_once_with("postgresql://test/demo")
    database.check.assert_awaited_once()
    registry.bootstrap.assert_awaited_once()
    database.close.assert_awaited_once()


@pytest.mark.parametrize("otlp_enabled", [True, False])
@pytest.mark.parametrize("redis_configured", [True, False])
def test_gateway_cli_builds_one_worker(monkeypatch, tmp_path, otlp_enabled, redis_configured):
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps({"test": Fernet.generate_key().decode()}), encoding="utf-8")
    settings = ManagedSettings(
        manifest=Path("config/demo.yaml"),
        port=8081,
        otlp_enabled=otlp_enabled,
        auth_mode="bearer",
        database_url="postgresql://localhost/demo",
        fernet_keyring_file=keyring,
    )
    settings_factory = Mock(return_value=settings)
    monkeypatch.setattr(gateway_cli, "ManagedSettings", settings_factory)
    monkeypatch.setattr(gateway_cli, "configure_logging", Mock())
    run = Mock()
    tracer = Mock()
    tracer_factory = Mock(return_value=tracer)
    monkeypatch.setattr(gateway_cli.uvicorn, "run", run)
    monkeypatch.setattr(gateway_cli, "configure_tracing", tracer_factory)
    usage_factory = Mock(wraps=gateway_cli.RedisUsageBuffer)
    monkeypatch.setattr(gateway_cli, "RedisUsageBuffer", usage_factory)
    monkeypatch.delenv("CODEMODE_USAGE_REDIS_URL_FILE", raising=False)
    monkeypatch.delenv("CODEMODE_USAGE_REDIS_URL", raising=False)
    if redis_configured:
        redis_url_file = tmp_path / "redis-url"
        redis_url_file.write_text("redis://redis.example.invalid:6379/0\n", encoding="utf-8")
        monkeypatch.setenv("CODEMODE_USAGE_REDIS_URL_FILE", str(redis_url_file))
    gateway_cli.main(["--mode", "bearer"] if otlp_enabled else [])
    settings_factory.assert_called_once_with(**({"auth_mode": "bearer"} if otlp_enabled else {}))
    assert run.call_args.kwargs["port"] == 8081
    assert run.call_args.kwargs["workers"] == 1
    assert run.call_args.kwargs["access_log"] is False
    assert tracer_factory.called is otlp_enabled
    assert tracer.shutdown.called is otlp_enabled
    if redis_configured:
        usage_factory.assert_called_once_with("redis://redis.example.invalid:6379/0")
    else:
        usage_factory.assert_not_called()


def test_gateway_cli_rejects_bad_configuration(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(gateway_cli, "configure_logging", Mock())
    settings = ManagedSettings(
        manifest=tmp_path / "missing",
        auth_mode="bearer",
        database_url="postgresql://localhost/demo",
        fernet_keyring_file=tmp_path / "keyring.json",
    )
    monkeypatch.setattr(gateway_cli, "ManagedSettings", lambda: settings)
    with pytest.raises(SystemExit) as result:
        gateway_cli.main([])
    assert result.value.code == 2
    assert "invalid_mcp_configuration" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_gateway_cli_trusted_header_override_fails_closed_without_certificates(monkeypatch):
    settings_factory = Mock(side_effect=ValueError("Invalid trusted TLS settings"))
    monkeypatch.setattr(gateway_cli, "ManagedSettings", settings_factory)
    monkeypatch.setattr(gateway_cli, "configure_logging", Mock())
    listener = Mock()
    monkeypatch.setattr(gateway_cli.uvicorn, "run", listener)
    with pytest.raises(SystemExit) as result:
        gateway_cli.main(["--mode", "trusted-header"])
    assert result.value.code == 2
    settings_factory.assert_called_once_with(auth_mode="trusted_header")
    listener.assert_not_called()


@pytest.mark.parametrize(("names", "expected"), [([], 0), (["get_asset"], 0), (["missing"], 1)])
def test_catalog_cli_reports_exact_matches(monkeypatch, capsys, names, expected):
    args = ["code-mode-catalog", "http://inventory:8080/mcp", *names]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setattr(
        catalog_cli, "connect", lambda _source: Client(demo.build_demo("inventory"))
    )
    with pytest.raises(SystemExit) as result:
        catalog_cli.main()
    assert result.value.code == expected
    captured = capsys.readouterr()
    if expected == 0:
        assert captured.out == "get_asset\n"
    else:
        assert "Requested read-only tools unavailable: missing" in captured.err


@pytest.mark.parametrize(
    "source_arguments",
    [("http://inventory:8080/mcp",), ("inventory", "--manifest", "config/demo.yaml")],
)
def test_catalog_cli_lists_read_only_candidates_without_metadata(
    monkeypatch, capsys, source_arguments
):
    eligible = Tool(
        name="read_candidate",
        description="Local fixture description",
        input_schema={"type": "object"},
        annotations=ToolAnnotations(read_only_hint=True),
    )
    duplicate = eligible.model_copy(update={"name": "read_duplicate"})
    fixture = AsyncMock()
    fixture.__aenter__.return_value = fixture
    fixture.list_tools.return_value = [
        eligible,
        eligible.model_copy(update={"name": "read_unannotated", "annotations": None}),
        eligible.model_copy(update={"name": "not an eligible name"}),
        duplicate,
        duplicate.model_copy(
            update={"annotations": ToolAnnotations(read_only_hint=True, destructive_hint=True)}
        ),
    ]
    monkeypatch.setattr(catalog_cli, "connect", lambda _source: fixture)
    monkeypatch.setattr(sys, "argv", ["code-mode-catalog", *source_arguments])
    with pytest.raises(SystemExit) as result:
        catalog_cli.main()
    assert result.value.code == 0
    assert capsys.readouterr().out == "read_candidate\n"


@pytest.mark.parametrize("token_flag", ["--token-file", "--bearer-file"])
def test_catalog_cli_uses_personal_token_file_with_configured_header(
    monkeypatch, tmp_path, capsys, token_flag
):
    manifest_path = tmp_path / "manifest.yaml"
    configuration = gateway_cli.load_manifest(Path("config/demo.yaml")).model_dump(mode="json")
    configuration["upstreams"][0]["auth"] = {"header": "X-API-Key", "value": "{token}"}
    manifest_path.write_text(yaml.safe_dump(configuration), encoding="utf-8")
    token_file = tmp_path / "token"
    token_file.write_text("fixture-token\n", encoding="utf-8")

    def fixture_client(source, *, token):
        assert connect(source, token=token).transport.headers == {"X-API-Key": "fixture-token"}
        return Client(demo.build_demo("inventory"))

    monkeypatch.setattr(catalog_cli, "connect", fixture_client)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "code-mode-catalog",
            "inventory",
            "get_asset",
            "--manifest",
            str(manifest_path),
            token_flag,
            str(token_file),
        ],
    )
    with pytest.raises(SystemExit) as result:
        catalog_cli.main()
    assert result.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == "get_asset\n"
    assert "fixture-token" not in captured.out + captured.err


@pytest.mark.parametrize("configured", [False, True])
def test_catalog_cli_does_not_read_external_tokens_for_shared_upstreams(
    monkeypatch, tmp_path, capsys, configured
):
    manifest_path = tmp_path / "manifest.yaml"
    configuration = gateway_cli.load_manifest(Path("config/demo.yaml")).model_dump(mode="json")
    sample = "fixture-server-value"
    expected = {}
    if configured:
        configuration["upstreams"][0]["auth"] = {
            "header": "X-API-Key",
            "value": "{token}",
            "token": sample,
        }
        expected = {"X-API-Key": sample}
    manifest_path.write_text(yaml.safe_dump(configuration), encoding="utf-8")
    args = ["code-mode-catalog", "inventory", "get_asset", "--manifest", str(manifest_path)]

    def fixture_client(source):
        assert connect(source).transport.headers == expected
        return Client(demo.build_demo("inventory"))

    monkeypatch.setattr(catalog_cli, "connect", fixture_client)
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as result:
        catalog_cli.main()
    assert result.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == "get_asset\n"
    assert sample not in captured.out + captured.err

    monkeypatch.setattr(sys, "argv", [*args, "--token-file", str(tmp_path / "nonexistent")])
    with pytest.raises(SystemExit) as refused:
        catalog_cli.main()
    assert refused.value.code == 2
    assert "--token-file is only allowed for personal upstreams" in capsys.readouterr().err


def test_invalid_catalog_url_keeps_diagnostic_generic(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["code-mode-catalog", "file:///tmp/placeholder", "get_asset"])
    with pytest.raises(SystemExit) as result:
        catalog_cli.main()
    assert result.value.code == 1
    stderr = capsys.readouterr().err
    assert "Unable to inspect" in stderr
    assert "placeholder" not in stderr


def test_demo_cli(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["demo", "support"])
    run = Mock()
    monkeypatch.setattr(demo.uvicorn, "run", run)
    demo.main()
    assert run.call_args.kwargs["port"] == 8080


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("code_mode_gateway.catalog", "catalog_ready"),
        ("fastmcp", "dependency_log"),
    ],
)
def test_log_formatter_redacts_dependency_log_content(name, expected):
    record = logging.LogRecord(name, logging.ERROR, __file__, 1, "catalog_ready", (), None)
    document = json.loads(observability_logging.PayloadFreeFormatter().format(record))
    assert document["event"] == expected
    assert document["logger"] == name


def test_logging_setup_uses_json_without_modifying_global_configuration(monkeypatch):
    dependency_logger = Mock(handlers=[])
    isolated_logging = SimpleNamespace(
        basicConfig=Mock(),
        getLogger=lambda _name: dependency_logger,
        StreamHandler=logging.StreamHandler,
        INFO=logging.INFO,
    )
    monkeypatch.setattr(observability_logging, "logging", isolated_logging)
    observability_logging.configure_logging()
    assert dependency_logger.propagate
    (handler,) = isolated_logging.basicConfig.call_args.kwargs["handlers"]
    assert isinstance(handler.formatter, observability_logging.PayloadFreeFormatter)


def test_otlp_installation_is_opt_in_and_wires_exporter(monkeypatch):
    provider = Mock()
    exporter = Mock()
    monkeypatch.setattr(tracing, "TracerProvider", Mock(return_value=provider))
    monkeypatch.setattr(tracing, "BatchSpanProcessor", Mock(return_value=Mock()))
    monkeypatch.setattr(tracing, "OTLPSpanExporter", Mock(return_value=exporter))
    set_provider = Mock()
    monkeypatch.setattr(tracing.trace, "set_tracer_provider", set_provider)
    assert tracing.configure_tracing() is provider
    tracing.BatchSpanProcessor.assert_called_once_with(exporter)
    set_provider.assert_called_once_with(provider)


async def test_outbound_transport_settings_do_not_reuse_ambient_proxy():
    source = gateway_cli.load_manifest(Path("config/demo.yaml")).upstreams[0]
    transport = connect(source).transport
    factory = transport.httpx_client_factory
    assert transport.url == "http://inventory:8080/mcp"
    assert factory is not None
    async with factory(headers={"x-fixture": "value"}) as client:
        assert not client.trust_env
        assert not client.follow_redirects
        assert client.headers["x-fixture"] == "value"
