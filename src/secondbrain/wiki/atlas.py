"""知识地图与主题 hub 的显示数据（ADR 0033「显示」）。

纯函数：输入 wiki（及材料阅读状态），输出可 JSON 序列化的结构；路由只负责取数与渲染。
页面关系一律复用 `build_graph`（含主题归属、人工禁止与「关联依据」理由），不另写解析。
"""

from __future__ import annotations

from urllib.parse import quote

from secondbrain.wiki.graph import build_graph
from secondbrain.wiki.store import Page, Wiki
from secondbrain.wiki.topics import topic_members

KNOWLEDGE_KINDS = ("concept", "entity")
GROUP_ORDER = ("topic", "concept", "entity", "material")
GROUP_TITLES = {"topic": "主题", "concept": "概念", "entity": "实体", "material": "资料"}
READING_TITLES = {"read": "已读", "reading": "在读", "unread": "未读"}


def page_group(page: Page) -> str:
    """主题、概念、实体之外的类别（论文、文章、视频、其他）都归为资料。"""
    kind = page.kind
    return kind if kind in GROUP_TITLES else "material"


def _url(page: Page) -> str:
    return f"/wiki/page/{quote(page.slug, safe='/')}"


def _sources(page: Page) -> set[int]:
    sources = {value for value in page.meta.get("sources") or [] if type(value) is int}
    if type(page.meta.get("material_id")) is int:
        sources.add(page.meta["material_id"])
    return sources


def _material_id(page: Page) -> int | None:
    if type(page.meta.get("material_id")) is int:
        return page.meta["material_id"]
    sources = sorted(_sources(page))
    return sources[0] if page.type == "paper" and len(sources) == 1 else None


def _entry(page: Page, reading: dict[int, str]) -> dict:
    entry = {
        "slug": page.slug, "title": page.title, "kind": page.kind, "url": _url(page),
        "aliases": page.aliases,
    }
    if page_group(page) == "material":
        state = reading.get(_material_id(page)) if _material_id(page) is not None else None
        entry["reading_state"] = state
        entry["reading_title"] = READING_TITLES.get(state, "未登记")
    else:
        entry["support"] = len(_sources(page))
        entry["shared"] = entry["support"] >= 2
    return entry


def _edges(graph: dict) -> set[frozenset[str]]:
    return {
        frozenset((edge["source"], edge["target"]))
        for edge in graph["edges"] if edge["kind"] == "link"
    }


def build_atlas(wiki: Wiki, reading: dict[int, str], graph: dict | None = None) -> dict:
    """地图：每个可见主题一个区块，末尾为未归入主题的可见页面。

    reading 为材料 id → 阅读状态（unread / reading / read）。
    """
    graph = graph or build_graph(wiki)
    links = _edges(graph)
    topics = [
        page for page in wiki.pages.values() if page.type == "topic" and page.is_visible
    ]
    members = {topic.slug: topic_members(wiki, topic) for topic in topics}
    member_slugs = {slug: {page.slug for page in pages} for slug, pages in members.items()}
    blocks = []
    for topic in topics:
        pages = members[topic.slug]
        knowledge = sorted(
            (_entry(page, reading) for page in pages if page_group(page) in KNOWLEDGE_KINDS),
            key=lambda e: (not e["shared"], -e["support"], e["title"].casefold(), e["slug"]),
        )
        materials = sorted(
            (_entry(page, reading) for page in pages if page_group(page) == "material"),
            key=lambda e: (e["title"].casefold(), e["slug"]),
        )
        neighbors = []
        mine = member_slugs[topic.slug]
        for other in topics:
            if other.slug == topic.slug:
                continue
            theirs = member_slugs[other.slug]
            shared = len(mine & theirs)
            linked = sum(
                1 for a in mine - theirs for b in theirs - mine if frozenset((a, b)) in links
            )
            if shared or linked:
                neighbors.append({
                    "slug": other.slug, "title": other.title, "count": shared + linked,
                    "shared": shared, "linked": linked,
                })
        neighbors.sort(key=lambda n: (-n["count"], n["title"].casefold(), n["slug"]))
        blocks.append({
            "slug": topic.slug, "title": topic.title, "url": _url(topic),
            "summary": str(topic.meta.get("summary") or ""),
            "counts": {
                "concept": sum(1 for p in pages if page_group(p) == "concept"),
                "entity": sum(1 for p in pages if page_group(p) == "entity"),
                "material": len(materials),
            },
            "size": len(pages), "knowledge": knowledge, "materials": materials,
            "neighbors": neighbors,
        })
    blocks.sort(key=lambda b: (-b["size"], b["title"].casefold(), b["slug"]))
    assigned = set().union(*member_slugs.values()) if member_slugs else set()
    unassigned = sorted(
        (
            _entry(page, reading) for page in wiki.pages.values()
            if page.is_visible and page.type != "topic" and page.slug not in assigned
        ),
        key=lambda e: (GROUP_ORDER.index(page_group(wiki.pages[e["slug"]])),
                       e["title"].casefold(), e["slug"]),
    )
    return {"topics": blocks, "unassigned": unassigned}


def topic_matrix(wiki: Wiki, topic: Page, graph: dict | None = None) -> dict:
    """材料 × 概念矩阵：行 = 主题下的资料页；列 = 与至少一份行内资料有页面链接的概念 / 实体页。"""
    graph = graph or build_graph(wiki)
    pages = topic_members(wiki, topic)
    rows = sorted(
        (p for p in pages if page_group(p) == "material"),
        key=lambda p: (p.title.casefold(), p.slug),
    )
    knowledge = [p for p in pages if page_group(p) in KNOWLEDGE_KINDS]
    edges = {
        frozenset((edge["source"], edge["target"])): edge["reasons"]
        for edge in graph["edges"] if edge["kind"] == "link"
    }
    titles = {page.slug: page.title for page in wiki.pages.values()}
    cells: dict[str, dict[str, dict]] = {}
    counts: dict[str, int] = {}
    for row in rows:
        for column in knowledge:
            reasons = edges.get(frozenset((row.slug, column.slug)))
            if reasons is None:
                continue
            counts[column.slug] = counts.get(column.slug, 0) + 1
            cells.setdefault(row.slug, {})[column.slug] = {
                "reasons": [
                    {**reason, "from_title": titles.get(reason["from"], reason["from"])}
                    for reason in reasons
                ],
            }
    columns = sorted(
        (p for p in knowledge if p.slug in counts),
        key=lambda p: (-counts[p.slug], p.title.casefold(), p.slug),
    )
    return {
        "rows": [{"slug": p.slug, "title": p.title, "url": _url(p)} for p in rows],
        "columns": [
            {"slug": p.slug, "title": p.title, "url": _url(p), "kind": p.kind,
             "count": counts[p.slug]}
            for p in columns
        ],
        "cells": cells,
    }


def _link_targets(wiki: Wiki, page: Page) -> set[str]:
    targets = (wiki.find(name, source=page) for name in page.links())
    return {target.slug for target in targets if target is not None}


def grouped_connections(wiki: Wiki, page: Page, graph: dict | None = None) -> list[dict]:
    """知识页的相连页面按对方类别分组，附「关联依据」理由与链接方向。"""
    graph = graph or build_graph(wiki, include_drafts=not page.is_visible)
    nodes = {node["id"]: node for node in graph["nodes"]}
    out_slugs = _link_targets(wiki, page)
    titles = {slug: node["label"] for slug, node in nodes.items()}
    groups: dict[str, list[dict]] = {key: [] for key in GROUP_ORDER}
    for edge in graph["edges"]:
        if page.slug not in (edge["source"], edge["target"]):
            continue
        other = edge["target"] if edge["source"] == page.slug else edge["source"]
        other_page = wiki.pages[other]
        if edge["kind"] == "topic":
            direction = "所属主题" if other_page.type == "topic" else "主题成员"
        else:
            back = page.slug in _link_targets(wiki, other_page)
            direction = (
                "互相链接" if other in out_slugs and back
                else "链接到" if other in out_slugs else "被链接"
            )
        groups[page_group(other_page)].append({
            "slug": other, "title": titles.get(other, other), "url": _url(other_page),
            "kind": other_page.kind, "direction": direction,
            "reasons": [
                {**reason, "from_title": titles.get(reason["from"], reason["from"])}
                for reason in edge["reasons"]
            ],
        })
    return [
        {"group": key, "title": GROUP_TITLES[key],
         "items": sorted(groups[key], key=lambda e: (e["title"].casefold(), e["slug"]))}
        for key in GROUP_ORDER if groups[key]
    ]
