"""Compile and apply bounded Rust regular expressions for tool selectors."""

from functools import lru_cache
from typing import Annotated

from pydantic import AfterValidator, ConfigDict, Field, TypeAdapter, ValidationError
from pydantic_core import SchemaError


@lru_cache(maxsize=512)
def _regex_adapter(pattern: str) -> TypeAdapter[str]:
    """Compile and cache a full-match Pydantic adapter for a regex pattern."""
    config = ConfigDict(regex_engine="rust-regex")
    # Validate the original syntax before surrounding it with a group.
    TypeAdapter(Annotated[str, Field(pattern=pattern)], config=config)
    # Absolute anchors retain full-match semantics even with multiline flags.
    anchored = rf"\A(?:{pattern})\z"
    return TypeAdapter(
        Annotated[str, Field(pattern=anchored)],
        config=config,
    )


def _validate_pattern(pattern: str) -> str:
    """Return a pattern after verifying that the Rust engine accepts it."""
    try:
        _regex_adapter(pattern)
    except SchemaError:
        raise ValueError("Invalid or unsupported regular expression.") from None
    return pattern


type MatchPattern = Annotated[
    str, Field(min_length=1, max_length=512, strict=True), AfterValidator(_validate_pattern)
]


def regex_matches(pattern: str, candidate: str) -> bool:
    """Return whether a candidate fully matches a validated pattern."""
    try:
        _regex_adapter(pattern).validate_python(candidate)
    except ValidationError:
        return False
    return True
