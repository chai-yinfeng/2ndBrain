"""M7：知识图谱（ADR 0013）——/wiki/graph.json 的节点与边、/wiki/graph 页面、vendored Cytoscape。"""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from secondbrain import config
from secondbrain.web.app import create_app
from secondbrain.wiki.graph import build_graph
from secondbrain.wiki.store import Page, new_meta, open_wiki

TODAY = date(2026, 11, 4)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SB_DATA_DIR", str(tmp_path))
    return tmp_path


def seed(env: Path):
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    kv = new_meta("KV cache", "concept", TODAY - timedelta(days=5))
    wiki.save_page(Page("kv-cache", kv, "# KV cache\n\n[[paged-attention]] [[ghost]]"))
    later = new_meta("Batching", "concept", TODAY)
    wiki.save_page(Page("batching", later, "# Batching\n\n[[kv-cache]] [[kv-cache]]"))
    paper = new_meta("PagedAttention", "paper", TODAY)
    wiki.save_page(Page("paged-attention", paper, "# P\n\n[[kv-cache]] [[batching]]"))
    wiki.save_page(Page("vllm", new_meta("vLLM", "entity", TODAY), "# vLLM"))
    wiki.write_raw(1, "raw [[kv-cache]]", "https://x", "[[batching]]")
    return open_wiki(config.wiki_dir(), config.raw_dir())


def test_build_graph(env):
    graph = build_graph(seed(env))
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert set(nodes) == {"kv-cache", "batching", "paged-attention", "vllm"}  # raw 不是节点
    assert graph["edges"] == [  # 无向、去重；指向不存在页面（ghost）的链接不画
        {"source": "batching", "target": "kv-cache", "kind": "link", "reasons": []},
        {"source": "batching", "target": "paged-attention", "kind": "link", "reasons": []},
        {"source": "kv-cache", "target": "paged-attention", "kind": "link", "reasons": []},
    ]
    assert nodes["kv-cache"]["degree"] == 2 and nodes["vllm"]["degree"] == 0
    assert all("due" not in node and "mastery" not in node for node in nodes.values())
    assert nodes["batching"]["url"] == "/wiki/page/batching"


def test_graph_endpoints(env):
    seed(env)
    client = TestClient(create_app())
    data = json.loads(client.get("/wiki/graph.json").text)
    assert len(data["nodes"]) == 4 and len(data["edges"]) == 3
    response = client.get("/wiki/graph")
    assert response.status_code == 200
    graph_views = response.text.split('aria-label="知识库视图">')[1].split("</nav>")[0]
    assert 'href="/wiki/graph" aria-current="page">图谱' in graph_views
    assert 'href="/wiki">列表' in graph_views and "/wiki/reading-review" not in graph_views
    assert 'href="/wiki/map">地图' in graph_views
    assert 'href="/wiki" aria-current="page">列表' in client.get("/wiki").text


def test_starfield_and_local_graph_markup(env):
    seed(env)
    client = TestClient(create_app())
    graph = client.get("/wiki/graph").text
    # 全库星图不再加载 Cytoscape；去掉标签模式与「展开邻居」，保留画布的无障碍描述。
    assert "wiki_graph.js" in graph and "cytoscape.min.js" not in graph
    assert 'id="graph-labels"' not in graph and 'id="graph-expand"' not in graph
    assert 'class="graph-stage graph-sky"' in graph and 'role="img"' in graph
    page = client.get("/wiki/page/kv-cache").text
    assert 'id="local-graph"' in page and "wiki_local_graph.js" in page
    assert 'data-src="/wiki/graph.json?drafts=false"' in page and 'data-slug="kv-cache"' in page
    assert 'href="/wiki/graph?focus=kv-cache"' in page


def test_graph_renderer_scripts(env):
    seed(env)
    client = TestClient(create_app())
    # 默认三维：vendored 3d-force-graph 与三维渲染器排在 wiki_graph.js 之前以便注册；不加载二维 GL。
    for three in (client.get("/wiki/graph").text, client.get("/wiki/graph?render=3d").text):
        assert three.index("3d-force-graph.min.js") < three.index("wiki_graph_3d.js")
        assert three.index("wiki_graph_3d.js") < three.index("wiki_graph.js")
        assert "wiki_graph_gl.js" not in three
    # ?render=canvas / gl 切回二维，不加载 1.5 MB 的三维库。
    canvas = client.get("/wiki/graph?render=canvas").text
    assert "3d-force-graph.min.js" not in canvas and "wiki_graph_3d.js" not in canvas
    gl = client.get("/wiki/graph?render=gl").text
    assert gl.index("wiki_graph_gl.js") < gl.index("wiki_graph.js")
    assert "3d-force-graph.min.js" not in gl
    assert client.get("/static/wiki_graph_gl.js").status_code == 200
    lib = client.get("/static/3d-force-graph/3d-force-graph.min.js")
    assert lib.status_code == 200 and "Version 1.80.3 3d-force-graph" in lib.text[:200]
    assert "MIT License" in client.get("/static/3d-force-graph/LICENSE").text


def test_empty_graph_shows_guide(env):
    client = TestClient(create_app())
    page = client.get("/wiki/graph").text
    assert 'id="graph"' not in page
    assert json.loads(client.get("/wiki/graph.json").text) == {"nodes": [], "edges": []}


def test_cytoscape_is_vendored(env):
    resp = TestClient(create_app()).get("/static/cytoscape.min.js")
    assert resp.status_code == 200
    assert "The Cytoscape Consortium" in resp.text[:200] and '"3.34.4"' in resp.text
