import pytest
from pydantic import ValidationError

from code_mode_gateway.catalog.config import ApprovedTool, Upstream


def source_with(*rules):
    return Upstream.model_validate(
        {
            "id": "fixtures",
            "namespace": "fixtures",
            "url": "https://fixtures.invalid/mcp",
            "allowed_tools": rules,
        }
    )


def test_upstream_description_defaults_to_empty_and_accepts_plain_text():
    source = source_with({"name": "get_issue"})
    assert source.description == ""
    payload = source.model_dump(mode="json")
    summary = "Tickets et projets de l'équipe."
    configured = Upstream.model_validate(payload | {"description": summary})
    assert configured.description == summary
    with pytest.raises(ValidationError, match="at most 500 characters"):
        Upstream.model_validate(payload | {"description": "x" * 501})
    with pytest.raises(ValidationError, match="valid string"):
        Upstream.model_validate(payload | {"description": {"summary": summary}})


def test_upstream_tags_are_optional_and_preserve_trimmed_unicode():
    source = source_with({"name": "get_issue"})
    assert source.tags == ()
    payload = source.model_dump(mode="json")
    tags = ["  Issue tracking  ", "Développement", "研发　团队", " " + "x" * 40 + " "]
    configured = Upstream.model_validate(payload | {"tags": tags})
    assert configured.tags == ("Issue tracking", "Développement", "研发　团队", "x" * 40)
    assert Upstream.model_validate_json(configured.model_dump_json()).tags == configured.tags
    boundary = [f"Tag {index}" for index in range(12)]
    assert Upstream.model_validate(payload | {"tags": boundary}).tags == tuple(boundary)


@pytest.mark.parametrize(
    "tags",
    [
        "Development",
        None,
        [12],
        [b"Development"],
        [" "],
        ["x" * 41],
        [f"Tag {index}" for index in range(13)],
        ["Operations\n"],
        ["Asset\tinventory"],
        ["Hidden\u202etag"],
        ["Development", " development "],
        ["Straße", "STRASSE"],
        ["Café", "Cafe\u0301"],
    ],
)
def test_upstream_rejects_invalid_or_duplicate_tags(tags):
    payload = source_with({"name": "get_issue"}).model_dump(mode="json")
    with pytest.raises(ValidationError, match="tags"):
        Upstream.model_validate(payload | {"tags": tags})


@pytest.mark.parametrize(
    ("rule", "names", "accepted", "rejected"),
    [
        ({"name": "get_issue"}, ("get_issue",), "get_issue", "prefix___get_issue"),
        (
            {"names": ["get_issue", "list_issues"]},
            ("get_issue", "list_issues"),
            "list_issues",
            "get_other",
        ),
        ({"regex": "get|list_issue"}, (), "list_issue", "list_issues"),
        ({"regex": "(?i)get_issue"}, (), "GET_ISSUE", "GET_ISSUE_OTHER"),
    ],
)
def test_allowlist_selector_matches_full_tool_names(rule, names, accepted, rejected):
    entry = ApprovedTool.model_validate(rule)
    assert entry.exact_names == names
    assert entry.matches(accepted)
    assert not entry.matches(rejected)
    assert ApprovedTool.model_validate_json(entry.model_dump_json()) == entry


def test_regex_selector_cannot_admit_names_outside_tool_name_format():
    entry = ApprovedTool.model_validate({"regex": ".*"})
    assert entry.matches("provider.get-issue")
    assert not entry.matches("provider/get-issue")
    assert not entry.matches("get_issue\n")
    assert not entry.matches("a" * 97)


@pytest.mark.parametrize(
    "rule",
    [
        "get_issue",
        {},
        {"name": None},
        {"names": []},
        {"name": "get_issue", "regex": "get_.*"},
        {"name": "get_issue", "names": None},
        {"name": "get_issue", "fingerprint": "obsolete"},
        {"name": "get_issue", "classification": "read"},
        {"regex": "x" * 513},
    ],
)
def test_invalid_or_obsolete_selectors_rejected(rule):
    with pytest.raises(ValidationError):
        source_with(rule)


@pytest.mark.parametrize(
    "pattern", ["[", r"(get_)\1", "(?=get_)get_.*", "get_issue)|list_issue(?:"]
)
def test_invalid_or_unsupported_regex_rejected(pattern):
    with pytest.raises(ValidationError, match="Invalid or unsupported regular expression"):
        source_with({"regex": pattern})


@pytest.mark.parametrize(
    "rules",
    [
        ({"name": "get_issue"}, {"name": "get_issue"}),
        ({"name": "get_issue"}, {"names": ["get_issue", "list_issues"]}),
        ({"names": ["get_issue", "get_issue"]},),
        ({"regex": "get_.*"}, {"regex": "get_.*"}),
    ],
)
def test_duplicate_literal_or_regex_selector_rejected(rules):
    with pytest.raises(ValidationError, match="unique per upstream"):
        source_with(*rules)


def test_known_adapter_accepts_overlapping_name_and_regex_selectors():
    source = Upstream.model_validate(
        {
            "id": "github",
            "namespace": "github",
            "adapter": "github",
            "url": "https://api.githubcopilot.com/mcp/readonly",
            "auth": {"header": "Authorization", "value": "Bearer {token}"},
            "allowed_tools": [
                {"names": ["get_issue"]},
                {"regex": "(get|list)_[a-z_]+"},
            ],
        }
    )
    assert all(rule.matches("get_issue") for rule in source.allowed_tools)
    assert not any(rule.matches("write_issue") for rule in source.allowed_tools)
