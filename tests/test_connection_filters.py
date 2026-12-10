from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from code_mode_gateway.portal.connection_filters import (
    TYPE_OPTIONS,
    ConnectionFilters,
    connector_status,
    connector_tag_options,
    filter_connectors,
    parse_filters,
)
from code_mode_gateway.upstreams.personal import ConnectorView


def connector(identifier, **details):
    values = {
        "id": identifier,
        "label": identifier,
        "globally_enabled": True,
        "enabled": True,
        "status": "connected",
    }
    return ConnectorView(**(values | details))


def test_search_matches_terms_across_display_fields_and_preserves_catalog_order():
    first = connector(
        "jira-emea",
        label="Développeurs Jira",
        description="Café notes with priorité levels",
        tags=("Financé",),
    )
    second = connector("jira-na", label="Jira", description="Café notes")
    third = connector("inventory", description="Other")
    items = [second, first, third]

    terms = parse_filters({"q": "  DEVELOPPEURS \t cafe \n priorite finance EMEA "})
    assert filter_connectors(items, terms) == [first]
    assert filter_connectors(items, parse_filters({"q": "café"})) == [second, first]
    assert filter_connectors(items, parse_filters({"q": "finance unknown"})) == []


def test_exact_filters_combine_and_case_equivalent_tags_share_one_canonical_label():
    first = connector("first", tags=("Support", "Café"), credential_mode="configured")
    second = connector("second", tags=("SUPPORT", "CAFE\u0301"))
    third = connector("third", tags=("Finances",), credential_mode="configured")
    items = [first, second, third]
    options = connector_tag_options(items)
    assert options == (("Café", "Café"), ("Finances", "Finances"), ("Support", "Support"))

    filters = parse_filters(
        {"q": "managed token", "tag": "cafe\u0301", "type": "configured", "status": "enabled"},
        options,
    )
    assert filters.tag == "Café"
    assert filters.has_tag("CAFE\u0301")
    assert not filters.has_tag("Cafe")
    assert filter_connectors(items, filters) == [first]
    assert parse_filters({"tag": "Supp"}, options).tag == ""
    assert not ConnectionFilters().has_tag("Support")


@pytest.mark.parametrize(
    ("fields", "expected", "label"),
    [
        ({}, "enabled", "Enabled"),
        ({"enabled": False}, "disabled", "Disabled"),
        ({"enabled": False, "status": "disconnected"}, "not-configured", "Not configured"),
        ({"enabled": False, "status": "reconnect"}, "reconnect", "New token required"),
        (
            {"globally_enabled": False, "enabled": False, "status": "reconnect"},
            "unavailable",
            "Unavailable",
        ),
        ({"credential_mode": "anonymous", "enabled": False}, "disabled", "Disabled"),
        ({"credential_mode": "configured", "enabled": False}, "disabled", "Disabled"),
        ({"credential_mode": "mtls", "enabled": False}, "disabled", "Disabled"),
        ({"credential_mode": "anonymous", "globally_enabled": False}, "unavailable", "Unavailable"),
    ],
)
def test_status_filter_uses_visible_connector_state(fields, expected, label):
    item = connector("service", **fields)
    assert connector_status(item) == expected
    assert filter_connectors([item], parse_filters({"status": expected, "q": label})) == [item]


def test_mtls_is_grouped_with_anonymous_without_indexing_internal_auth_type():
    anonymous = connector("first", credential_mode="anonymous")
    mtls = connector("second", credential_mode="mtls")
    configured = connector("third", credential_mode="configured")
    items = [anonymous, mtls, configured]
    assert TYPE_OPTIONS[-1] == ("anonymous", "No user authentication")
    assert filter_connectors(items, parse_filters({"type": "anonymous"})) == [anonymous, mtls]
    assert filter_connectors(items, parse_filters({"q": "No user authentication"})) == [
        anonymous,
        mtls,
    ]
    assert filter_connectors(items, parse_filters({"q": "mTLS"})) == []
    assert filter_connectors(items, parse_filters({"q": "Enabled"})) == items
    assert not parse_filters({"type": "mtls"}).active


def test_search_fields_exclude_internal_url_and_token():
    sample = "credential-fixture"
    item = SimpleNamespace(
        **vars(connector("demo")),
        url="https://private-fixture.invalid/",
        token=sample,
    )
    assert filter_connectors([item], parse_filters({"q": "private-fixture"})) == []
    assert filter_connectors([item], parse_filters({"q": "credential-fixture"})) == []


def test_invalid_or_overlong_filters_are_sanitized_and_relative_urls_are_encoded():
    filters = parse_filters(
        {"q": "\0 A" * 100, "tag": "x" * 41, "type": "invalid", "status": "unknown"},
        (("x" * 40, "x" * 40),),
    )
    assert filters.values() == {"q": " ".join(["A"] * 40)}
    assert filters.active

    url = filters.url(
        q=None, tag="Data & tools", credential_type="personal", notice="saved", back="//invalid"
    )
    parsed = urlsplit(url)
    assert parsed.path == "/connexions"
    assert parsed.netloc == ""
    assert parse_qs(parsed.query) == {
        "tag": ["Data & tools"],
        "type": ["personal"],
        "notice": ["saved"],
    }
    assert filters.url(q=None) == "/connexions"
