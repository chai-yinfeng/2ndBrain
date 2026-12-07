"""知识图谱数据（ADR 0013、0033）：节点 = wiki 页面，边 = 页面间的 [[wikilink]] 与主题归属。

指向不存在页面的链接不画（lint 会报告）；raw/ 原文不是页面，不出现在图中。
边的 reasons 只是从正文「关联依据」小节解析出的说明文字，不代表有类型或有方向的关系。
"""

from __future__ import annotations

import re
from urllib.parse import quote

from secondbrain.wiki.relations import relation_blocked
from secondbrain.wiki.store import WIKILINK_RE, Page, Wiki, markdown_without_code
from secondbrain.wiki.topics import page_topics

REASON_HEADINGS = {"关联依据", "机器关联"}
_HEADING = re.compile(r"(?m)^ {0,3}(#{1,6})[ \t]+(.+?)[ \t#]*$")
_REASON_ITEM = re.compile(
    r"(?m)^[ \t]*[-*+][ \t]+(\[\[[^\]\n]*\]\])[ \t]*[：:][ \t]*(\S.*?)[ \t]*$"
)


def link_index(wiki: Wiki, *, include_drafts: bool = False) -> dict[str, dict]:
    """统一消歧、草稿过滤与人工禁止；隐藏页不被误报为缺页。"""
    visible = {
        slug: page for slug, page in wiki.pages.items()
        if not page.is_trashed and (include_drafts or page.is_visible)
    }
    index = {
        slug: {"outgoing": [], "backlinks": [], "missing": [], "ambiguous": []}
        for slug in visible
    }
    for slug, page in sorted(visible.items()):
        outgoing = {}
        for name in sorted(page.links()):
            matches = wiki.resolve(name, source=page)
            if not matches:
                if not wiki.is_resource_link(name, source=page):
                    index[slug]["missing"].append(name)
            elif len(matches) > 1:
                index[slug]["ambiguous"].append(name)
            elif (
                matches[0].slug != slug
                and matches[0].slug in visible
                and not relation_blocked(wiki, page, matches[0])
            ):
                outgoing[matches[0].slug] = matches[0]
        index[slug]["outgoing"] = [outgoing[key] for key in sorted(outgoing)]
        for target in outgoing:
            index[target]["backlinks"].append(page)
    return index


def page_connections(wiki: Wiki, page: Page, *, include_drafts: bool = False) -> dict:
    """outgoing/backlinks 为 Page 列表；隐藏草稿返回空连接，不抛 KeyError。"""
    return link_index(wiki, include_drafts=include_drafts).get(
        page.slug, {"outgoing": [], "backlinks": [], "missing": [], "ambiguous": []}
    )


def relation_reasons(wiki: Wiki, page: Page) -> list[tuple[str, str]]:
    """解析「关联依据」与「机器关联」小节（任意层级）的 `- [[目标|名]]：理由`；
    返回 (目标 slug, 理由)。不带理由的条目只算链接。跳过代码块；目标须唯一解析到其他页面。
    """
    masked = markdown_without_code(page.body)
    headings = list(_HEADING.finditer(masked))
    reasons = []
    for index, heading in enumerate(headings):
        if heading[2].strip() not in REASON_HEADINGS:
            continue
        level = len(heading[1])
        end = next(
            (h.start() for h in headings[index + 1:] if len(h[1]) <= level), len(masked)
        )
        for item in _REASON_ITEM.finditer(masked, heading.end(), end):
            link = WIKILINK_RE.fullmatch(item[1])
            if link is None:
                continue
            matches = wiki.resolve(link[1], source=page)
            if len(matches) != 1 or matches[0].slug == page.slug:
                continue
            text = page.body[item.start(2):item.end(2)].strip()
            if text:
                reasons.append((matches[0].slug, text))
    return reasons


def build_graph(wiki: Wiki, *, include_drafts: bool = False) -> dict:
    connections = link_index(wiki, include_drafts=include_drafts)
    edges: set[tuple[str, str]] = set()
    for slug, links in connections.items():
        for target in links["outgoing"]:
            edges.add(tuple(sorted((slug, target.slug))))
    topics: dict[str, list[str]] = {}
    topic_edges: set[tuple[str, str]] = set()
    for slug in connections:
        page = wiki.pages[slug]
        topics[slug] = []
        for topic in page_topics(wiki, page):
            if topic.slug not in connections or relation_blocked(wiki, page, topic):
                continue
            topics[slug].append(topic.slug)
            topic_edges.add(tuple(sorted((slug, topic.slug))))
    edges |= topic_edges
    reasons: dict[tuple[str, str], list[dict]] = {edge: [] for edge in edges}
    for slug in sorted(connections):
        for target, text in relation_reasons(wiki, wiki.pages[slug]):
            entry = {"from": slug, "text": text}
            key = tuple(sorted((slug, target)))
            if key in reasons and entry not in reasons[key]:
                reasons[key].append(entry)
    degree = dict.fromkeys(connections, 0)
    for a, b in edges:
        degree[a] += 1
        degree[b] += 1
    nodes = []
    for slug in sorted(connections):
        page = wiki.pages[slug]
        nodes.append(
            {
                "id": slug,
                "label": page.title,
                "type": page.kind,
                "aliases": page.aliases,
                "sources": page.meta.get("sources") or [],
                "material_id": page.meta.get("material_id"),
                "knowledge_status": page.knowledge_status,
                "material_sync_status": page.material_sync_status,
                "degree": degree[slug],
                "topics": topics[slug],
                "url": f"/wiki/page/{quote(slug, safe='/')}",
            }
        )
    return {
        "nodes": nodes,
        "edges": [
            {
                "source": a, "target": b,
                "kind": "topic" if (a, b) in topic_edges else "link",
                "reasons": reasons[(a, b)],
            }
            for a, b in sorted(edges)
        ],
    }
