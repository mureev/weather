"""Static checks for package direction, cache ownership and outbound HTTP."""

import ast
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
TIERS = (
    "app app.sources app.logs app.models app.cache app.ru_text app.version",
    "app.config app.sun app.contract app.extract",
    "app.http app.cities app.series app.sources.openmeteo",
    "app.sources.regional app.sources.yandex_html app.sources.gismeteo app.sources.geocode app.validation",
    "app.sources.nws app.sources.dwd app.sources.eccc app.sources.metno app.sources.yandex_day",
    "app.routing app.source_credits",
    "app.service",
    "app.main",
)
LEVEL = {module: i for i, group in enumerate(TIERS) for module in group.split()}
CACHE_OWNERS = {"app.service", "app.sources.geocode", "app.sources.dwd", "app.sources.metno", "app.sources.nws"}
ADAPTERS = {f"app.sources.{name}" for name in ["dwd", "eccc", "geocode", "gismeteo", "metno", "nws", "openmeteo", "yandex_html"]}
METHODS = {"get", "post", "put", "request", "send", "stream", "delete", "patch", "head", "options"}
STORES = {"_cache", "_down", "_days", "_days_missing", "_archives", "_zones", "_grids", "_replies", "_sticky"}


def imports(tree, package):
    """Include nested imports and the actual names behind local aliases."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            yield base
            for alias in node.names:
                yield f"{base}.{alias.name}"


def dependencies(name, source, package):
    tree = ast.parse(source)
    edges = set()
    transports = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                  for alias in node.names if alias.name == "httpx2"}
    for target in imports(tree, package):
        if target in LEVEL and target != package:
            edges.add(target)
        if target.startswith("app."):
            assert target.split(".")[-1] not in STORES, f"{name} imports private store {target}"
        if target == "app.cache.TTLCache":
            assert name in CACHE_OWNERS, f"{name} creates a cache"
        for lib in ("requests", "httpx", "aiohttp", "urllib.request", "http.client", "socket"):
            assert target != lib and not target.startswith(lib + "."), f"{name} uses {lib}"
        if target in {"httpx2.AsyncClient", "httpx2.Client", "httpx2.*"} or (
                target.startswith("httpx2.") and target.split(".")[-1] in METHODS):
            assert name == "app.http", f"{name} imports {target}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in STORES, f"{name} reaches into {node.attr}"
            if node.attr == "TTLCache":
                assert name in CACHE_OWNERS, f"{name} constructs a cache"
            if isinstance(node.value, ast.Name) and node.value.id in transports:
                assert node.attr not in METHODS, f"{name} bypasses the shared client"
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr in {"AsyncClient", "Client"}:
            assert name == "app.http", f"{name} constructs a client"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func) in {
            "asyncio.gather", "gather", "asyncio.create_task", "create_task"
        }:
            calls = node.args
        elif isinstance(node, ast.Await):
            calls = [node.value]
        elif isinstance(node, ast.AsyncWith):
            calls = [item.context_expr for item in node.items]
        else:
            continue
        for call in calls:
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in METHODS:
                assert name in ADAPTERS, f"{name} issues an HTTP request"
    return edges


def check_graph(graph):
    assert set(graph) == set(LEVEL), set(graph) ^ set(LEVEL)
    tuple(TopologicalSorter(graph).static_order())
    for name, edges in graph.items():
        for target in edges:
            assert LEVEL[name] > LEVEL[target], f"{name} depends on {target}"


def test_application_graph():
    graph = {}
    for path in APP.rglob("*.py"):
        package = ".".join(path.parent.relative_to(APP.parent).parts)
        name = package if path.stem == "__init__" else f"{package}.{path.stem}"
        graph[name] = dependencies(name, path.read_text(), package)
    check_graph(graph)


@pytest.mark.parametrize("line", [
    "from .. import service as owner",
    "from ..service import weather",
    "import app.service as owner",
    "def nested():\n    from app import service",
])
def test_upward_import_is_detected(line):
    graph = {module: set() for module in LEVEL}
    graph["app.sources.dwd"] = dependencies("app.sources.dwd", line, "app.sources")
    with pytest.raises(AssertionError, match=r"depends on app\.service"):
        check_graph(graph)


def test_graph_rejects_cycles_and_unclassified_files():
    graph = {module: set() for module in LEVEL}
    with pytest.raises(AssertionError):
        check_graph({**graph, "app.new": set()})
    with pytest.raises(CycleError):
        check_graph({**graph, "app.logs": {"app.sun"}, "app.sun": {"app.logs"}})


@pytest.mark.parametrize("source", [
    "from .service import _cache as store",
    "from app.sources import metno as m; m._replies.clear()",
    "from app.routing import _sticky as routes",
    "async def fetch(client):\n    await asyncio.gather(client.get(url))",
    "import app.service as svc; svc._days.get(key)",
    "from .cache import TTLCache as Store; Store[int](10, 20)",
    "from httpx2 import AsyncClient as C; C()",
    "import httpx2 as h; h.AsyncClient()",
    "async def fetch(c):\n    await c.get(url)",
    "async def fetch(c):\n    async with c.stream('GET', url): pass",
    "from urllib import request",
    "import httpx2 as h; h.get(url)",
    "from . import cache; cache.TTLCache[int](10, 20)",
])
def test_private_state_and_network_boundaries(source):
    with pytest.raises(AssertionError):
        dependencies("app.main", source, "app")
