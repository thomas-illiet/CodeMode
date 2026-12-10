"""Define isolated Prometheus metrics for the gateway runtime."""

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class Metrics:
    """Own the gateway's Prometheus registry and metric collectors."""

    def __init__(self) -> None:
        """Create all gateway collectors in a dedicated registry."""
        self.registry = CollectorRegistry()
        registry = self.registry
        self.catalog_ready = Gauge("codemode_catalog_ready", "Catalog readiness", registry=registry)
        self.catalog_tools = Gauge(
            "codemode_catalog_tools", "Approved tools available", registry=registry
        )
        self.upstream_refresh = Counter(
            "codemode_upstream_refresh_total",
            "Catalog refreshes",
            ("upstream", "outcome"),
            registry=registry,
        )
        self.upstream_calls = Counter(
            "codemode_upstream_calls_total",
            "Upstream tool calls",
            ("upstream", "outcome"),
            registry=registry,
        )
        self.upstream_latency = Histogram(
            "codemode_upstream_duration_seconds",
            "Upstream call duration",
            ("upstream",),
            registry=registry,
        )
        self.tool_calls = Counter(
            "codemode_tool_calls_total",
            "Gateway tool calls",
            ("operation", "outcome"),
            registry=registry,
        )
        self.tool_latency = Histogram(
            "codemode_tool_duration_seconds",
            "Gateway call duration",
            ("operation",),
            registry=registry,
        )
        self.executions = Gauge(
            "codemode_executions_active", "Active execution requests", registry=registry
        )
        self.usage_redis_failures = Counter(
            "codemode_usage_redis_failures_total",
            "Redis errors while admitting or recording MCP usage",
            ("phase",),
            registry=registry,
        )
