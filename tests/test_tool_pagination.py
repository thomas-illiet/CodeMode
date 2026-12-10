from types import SimpleNamespace

from code_mode_gateway.catalog.selection import DiscoveredTool
from code_mode_gateway.portal.tool_pagination import paginate_tools


def test_tool_previews_bound_large_descriptions_and_schemas():
    tool = DiscoveredTool(
        discovery_id="0",
        name="large_tool",
        description="d" * 2_001,
        input_schema={"description": "x" * 7_000},
        output_schema=None,
    )

    page = paginate_tools(SimpleNamespace(tools=(tool,)), "large", 1)

    assert page.items[0].description.endswith("…")
    assert len(page.items[0].description) == 2_001
    assert page.items[0].input_schema.truncated is True
    assert len(page.items[0].input_schema.text) == 6_000


def test_tool_previews_fail_closed_for_unserializable_schemas():
    tool = DiscoveredTool(
        discovery_id="0",
        name="invalid_schema",
        description="Schema cannot be rendered",
        input_schema={"invalid": object()},
        output_schema=None,
    )

    page = paginate_tools(SimpleNamespace(tools=(tool,)), "", 1)

    assert page.items[0].input_schema.text == "Preview unavailable."
    assert page.items[0].input_schema.truncated is False


def test_common_pagination_search_and_totals_cover_both_categories():
    tools = tuple(
        DiscoveredTool(
            discovery_id=str(index),
            name=f"tool-{index:02}",
            description="Shared search text" if index < 14 else "Unrelated",
            input_schema=None,
            exclusion_reasons=("not_allowlisted",) if index % 2 else (),
        )
        for index in reversed(range(16))
    )
    catalog = SimpleNamespace(tools=tools)
    first = paginate_tools(catalog, "SHARED", 1)
    assert (first.total, first.available_total, first.excluded_total) == (14, 7, 7)
    assert (first.page, first.page_count) == (1, 2)
    assert [item.name for item in first.items] == [f"tool-{index:02}" for index in range(12)]
    last = paginate_tools(catalog, "shared", 999)
    assert last.page == 2
    assert [item.status for item in last.items] == ["available", "excluded"]
    empty = paginate_tools(catalog, "missing", 2)
    assert (empty.items, empty.total, empty.page, empty.page_count) == ([], 0, 1, 1)


def test_status_filter_preserves_category_totals_and_clamps_pages():
    tools = tuple(
        DiscoveredTool(
            discovery_id=str(index),
            name=f"tool-{index:02}",
            description="Matching tool",
            input_schema=None,
            exclusion_reasons=("not_allowlisted",) if index % 2 else (),
        )
        for index in reversed(range(28))
    )
    catalog = SimpleNamespace(tools=tools)

    available = paginate_tools(catalog, "matching", 999, "available")
    assert (available.total, available.available_total, available.excluded_total) == (14, 14, 14)
    assert (available.page, available.page_count) == (2, 2)
    assert [item.name for item in available.items] == ["tool-24", "tool-26"]
    assert {item.status for item in available.items} == {"available"}

    excluded = paginate_tools(catalog, "matching", 1, "excluded")
    assert (excluded.total, excluded.available_total, excluded.excluded_total) == (14, 14, 14)
    assert [item.name for item in excluded.items] == [
        f"tool-{index:02}" for index in range(1, 24, 2)
    ]
    assert {item.status for item in excluded.items} == {"excluded"}

    no_excluded = paginate_tools(SimpleNamespace(tools=(tools[1],)), "matching", 9, "excluded")
    assert (no_excluded.items, no_excluded.total) == ([], 0)
    assert (no_excluded.available_total, no_excluded.excluded_total) == (1, 0)
    assert (no_excluded.page, no_excluded.page_count) == (1, 1)
