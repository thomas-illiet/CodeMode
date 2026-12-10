"""Parse, serialize, and apply portal connection-list filters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from unicodedata import combining, normalize
from urllib.parse import urlencode

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from code_mode_gateway.upstreams.personal import ConnectorView

TYPE_OPTIONS = (
    ("personal", "Personal token"),
    ("configured", "Managed token"),
    ("anonymous", "No user authentication"),
)
STATUS_OPTIONS = (
    ("enabled", "Enabled"),
    ("disabled", "Disabled"),
    ("not-configured", "Not configured"),
    ("reconnect", "New token required"),
    ("unavailable", "Unavailable"),
)
_TYPE_LABELS = dict(TYPE_OPTIONS)
_STATUS_LABELS = dict(STATUS_OPTIONS)
_URL_FIELDS = frozenset({"q", "tag", "type", "status", "notice"})
_QUERY_LIMIT = 120
_TAG_LIMIT = 40


@dataclass(frozen=True)
class ConnectionFilters:
    """Contain normalized connection search and facet filters."""

    q: str = ""
    tag: str = ""
    credential_type: str = ""
    status: str = ""

    @property
    def active(self) -> bool:
        """Return whether any connection filter is active."""
        return bool(self.q or self.tag or self.credential_type or self.status)

    def has_tag(self, tag: str) -> bool:
        """Return whether the selected tag matches a candidate tag."""
        return bool(self.tag) and _tag_key(self.tag) == _tag_key(tag)

    def values(self) -> dict[str, str]:
        """Return the non-empty filters using their URL field names."""
        fields = {"q": self.q, "tag": self.tag, "type": self.credential_type, "status": self.status}
        return {key: value for key, value in fields.items() if value}

    def url(self, **overrides: str | None) -> str:
        """Build a connections URL after applying recognized overrides."""
        fields = self.values()
        for key, value in overrides.items():
            field = "type" if key == "credential_type" else key
            if field in _URL_FIELDS:
                fields[field] = value or ""
        encoded = urlencode({key: value for key, value in fields.items() if value})
        return f"/connexions?{encoded}" if encoded else "/connexions"


def _tag_key(value: str) -> str:
    """Normalize a tag for case-insensitive equality checks."""
    return normalize("NFC", value).casefold()


def connector_tag_options(connectors: Sequence[ConnectorView]) -> tuple[tuple[str, str], ...]:
    """Collect unique connector tags in deterministic display order."""
    tags: dict[str, str] = {}
    for connector in connectors:
        for tag in connector.tags:
            tags.setdefault(_tag_key(tag), tag)
    return tuple((tags[key], tags[key]) for key in sorted(tags))


def requested_tag(params: Mapping[str, str]) -> str:
    """Return a bounded requested tag or an empty value when invalid."""
    tag = params.get("tag", "").strip()
    return tag if len(tag) <= _TAG_LIMIT else ""


def parse_filters(
    params: Mapping[str, str], tag_options: Sequence[tuple[str, str]] = ()
) -> ConnectionFilters:
    """Parse and normalize supported connection filters from query parameters."""
    tag_key = _tag_key(requested_tag(params))
    tag = next((value for value, _ in tag_options if _tag_key(value) == tag_key), "")
    credential_type = params.get("type", "")
    status = params.get("status", "")
    raw_query = params.get("q", "")[:_QUERY_LIMIT]
    query = "".join(character if character.isprintable() else " " for character in raw_query)
    return ConnectionFilters(
        q=" ".join(query.split()),
        tag=tag,
        credential_type=credential_type if credential_type in _TYPE_LABELS else "",
        status=status if status in _STATUS_LABELS else "",
    )


def connector_status(connector: ConnectorView) -> str:
    """Derive the user-visible status for a connector."""
    if not connector.globally_enabled:
        return "unavailable"
    if connector.credential_mode == "personal":
        if connector.status == "reconnect":
            return "reconnect"
        if connector.status == "disconnected":
            return "not-configured"
    return "enabled" if connector.enabled else "disabled"


def _visible_credential_type(connector: ConnectorView) -> str:
    """Map an internal credential mode to its user-visible filter value."""
    return "anonymous" if connector.credential_mode == "mtls" else connector.credential_mode


def _search_key(value: str) -> str:
    """Normalize text for accent-insensitive connection search."""
    return "".join(
        character for character in normalize("NFKD", value).casefold() if not combining(character)
    )


def _matches_query(
    connector: ConnectorView, credential_type: str, status: str, terms: list[str]
) -> bool:
    """Return whether every search term occurs in the connector fields."""
    if not terms:
        return True
    fields = (
        connector.id,
        connector.label,
        connector.description,
        *connector.tags,
        credential_type,
        _TYPE_LABELS[credential_type],
        status,
        _STATUS_LABELS[status],
    )
    combined = _search_key(" ".join(fields))
    return all(term in combined for term in terms)


def filter_connectors(
    connectors: Sequence[ConnectorView], filters: ConnectionFilters
) -> list[ConnectorView]:
    """Return connectors matching every normalized facet and search term."""
    terms = _search_key(filters.q).split()
    tag_key = _tag_key(filters.tag)
    matches = []
    for connector in connectors:
        status = connector_status(connector)
        credential_type = _visible_credential_type(connector)
        if filters.credential_type and credential_type != filters.credential_type:
            continue
        if filters.status and status != filters.status:
            continue
        if tag_key and not any(_tag_key(tag) == tag_key for tag in connector.tags):
            continue
        if _matches_query(connector, credential_type, status, terms):
            matches.append(connector)
    return matches
