"""关联整理的可量化指标（ADR 0033「分步关联整理」）。

纯函数：`vault_state` 从当前 vault 取图（复用 `build_graph`），`proposal_state` 推算某提案
全部写入后的预期结果，`metrics` 对两者计算同一组指标，便于“当前 → 预期”对照。
预期结果只做近似：按提案条目追加主题归属与链接，名称按稳定 ID 或唯一标题匹配，
人工禁止与页面冲突以写入时的实际校验为准。
"""

from __future__ import annotations

from statistics import median, quantiles

from secondbrain.wiki.graph import build_graph
from secondbrain.wiki.store import Wiki, slugify_safe


def vault_state(wiki: Wiki) -> dict:
    graph = build_graph(wiki)
    nodes = {
        node["id"]: {"type": node["type"], "title": node["label"], "topics": set(node["topics"])}
        for node in graph["nodes"]
    }
    links = {}
    for edge in graph["edges"]:
        if edge["kind"] == "link":
            links[frozenset((edge["source"], edge["target"]))] = bool(edge["reasons"])
    return {"nodes": nodes, "links": links}


def _resolver(nodes: dict) -> dict[str, str]:
    names: dict[str, set[str]] = {}
    for slug, node in nodes.items():
        for name in (slug, node.get("title") or ""):
            if name:
                names.setdefault(name.casefold(), set()).add(slug)
    return {name: next(iter(slugs)) for name, slugs in names.items() if len(slugs) == 1}


def proposal_state(state: dict, proposal: dict) -> dict:
    """提案全部主题与链接写入后的预期状态；不修改传入的 state。"""
    nodes = {slug: {**node, "topics": set(node["topics"])} for slug, node in state["nodes"].items()}
    links = dict(state["links"])
    for item in proposal.get("topics") or []:
        slug = slugify_safe(item["slug"]) or ""
        if slug in nodes and nodes[slug]["type"] != "topic":
            continue
        if not slug:
            continue
        title = item.get("title") or slug
        nodes.setdefault(slug, {"type": "topic", "title": title, "topics": set()})
        names = _resolver(nodes)
        for member in item.get("members") or []:
            target = member if member in nodes else names.get(member.casefold())
            if target and nodes[target]["type"] != "topic":
                nodes[target]["topics"].add(slug)
    names = _resolver(nodes)
    for item in proposal.get("links") or []:
        source = item["source"] if item["source"] in nodes else names.get(item["source"].casefold())
        target = item["target"] if item["target"] in nodes else names.get(item["target"].casefold())
        if not source or not target or source == target:
            continue
        if "topic" in (nodes[source]["type"], nodes[target]["type"]):
            continue
        key = frozenset((source, target))
        if key not in links:
            links[key] = bool((item.get("reason") or "").strip())
    return {"nodes": nodes, "links": links}


def _components(vertices: list[str], edges: list[tuple[str, str]]) -> list[int]:
    parent = {vertex: vertex for vertex in vertices}

    def find(vertex: str) -> str:
        while parent[vertex] != vertex:
            parent[vertex] = parent[parent[vertex]]
            vertex = parent[vertex]
        return vertex

    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    sizes: dict[str, int] = {}
    for vertex in vertices:
        root = find(vertex)
        sizes[root] = sizes.get(root, 0) + 1
    return sorted(sizes.values(), reverse=True)


def _summary(sizes: list[int]) -> dict:
    return {
        "count": len(sizes), "sizes": [size for size in sizes if size > 1],
        "singletons": sum(1 for size in sizes if size == 1),
    }


def metrics(state: dict) -> dict:
    nodes = state["nodes"]
    pages = [slug for slug, node in nodes.items() if node["type"] != "topic"]
    topics = [slug for slug, node in nodes.items() if node["type"] == "topic"]
    links = [tuple(key) for key in state["links"] if len(key) == 2]
    membership = [(slug, topic) for slug in pages for topic in nodes[slug]["topics"]]
    sizes = {topic: 0 for topic in topics}
    for _, topic in membership:
        if topic in sizes:
            sizes[topic] += 1
    distribution = sorted(sizes.values(), reverse=True)
    cross = 0
    for a, b in links:
        first, second = nodes[a]["topics"], nodes[b]["topics"]
        if first and second and not first & second:
            cross += 1
    return {
        "pages": len(pages), "topics": len(topics), "links": len(links),
        "components": _summary(_components(pages + topics, links + membership)),
        "link_components": _summary(_components(pages, links)),
        "cross_topic_links": cross,
        "multi_topic_pages": sum(1 for slug in pages if len(nodes[slug]["topics"]) >= 2),
        "unassigned": sum(1 for slug in pages if not nodes[slug]["topics"]),
        "topic_sizes": {
            "max": distribution[0] if distribution else 0,
            "min": distribution[-1] if distribution else 0,
            "median": median(distribution) if distribution else 0,
            "distribution": distribution,
        },
        "reasoned_edges": sum(1 for reasoned in state["links"].values() if reasoned),
    }


def _components_text(value: dict) -> str:
    sizes = value["sizes"][:6]
    more = "…" if len(value["sizes"]) > 6 else ""
    return (
        f"{value['count']}（多页团大小 {sizes}{more}，孤立 {value['singletons']}）"
    )


ROWS = (
    ("非主题页面", lambda m: m["pages"]),
    ("主题数", lambda m: m["topics"]),
    ("页面链接数", lambda m: m["links"]),
    ("含主题边连通团", lambda m: _components_text(m["components"])),
    ("仅页面链接连通团", lambda m: _components_text(m["link_components"])),
    ("跨主题链接", lambda m: m["cross_topic_links"]),
    ("归入 ≥2 个主题的页面", lambda m: m["multi_topic_pages"]),
    ("未归属页面", lambda m: m["unassigned"]),
    ("主题成员数（最大 / 中位 / 最小）", lambda m: "{max} / {median} / {min}".format(
        **m["topic_sizes"])),
    ("主题成员分布", lambda m: m["topic_sizes"]["distribution"]),
    ("带理由的边", lambda m: m["reasoned_edges"]),
)


def metrics_lines(current: dict, expected: dict | None = None) -> list[str]:
    if expected is None:
        return [f"{label}：{value(current)}" for label, value in ROWS]
    return [f"{label}：{value(current)} → {value(expected)}" for label, value in ROWS]


def link_origins(proposal: dict) -> dict[str, int]:
    """提案链接按来源阶段计数（一条链接可有多个来源）。"""
    counts = {"topic_links": 0, "bridge_evidence": 0}
    for link in proposal.get("links") or []:
        for origin in link.get("origins") or [link.get("stage") or "topics"]:
            counts[origin] = counts.get(origin, 0) + 1
    return counts


def support_counts(proposal: dict) -> dict[str, dict[str, int]]:
    """各类条目按支持度（k/N）计数：主题成员、链接、双主题归属、疑似重复。"""
    n = proposal.get("samples") or 1
    result: dict[str, dict[str, int]] = {}

    def add(kind: str, support: int) -> None:
        key = f"{support}/{n}"
        result.setdefault(kind, {})[key] = result.setdefault(kind, {}).get(key, 0) + 1

    for topic in proposal.get("topics") or []:
        bridged = set(topic.get("bridged") or [])
        for member, support in (topic.get("support") or {}).items():
            add("双主题归属" if member in bridged else "主题成员", support)
    for link in proposal.get("links") or []:
        add("链接", link.get("support", 1))
    for merge in proposal.get("merges") or []:
        add("疑似重复", merge.get("support", 1))
    return result


def outliers(state: dict) -> list[dict]:
    """离群报告：只列出供查看，不处理。全部按相对分布或结构事实判断，不设目标值。

    - 成员数偏离其他主题的主题：Tukey 围栏（四分位距的 1.5 倍）；主题少于 4 个时不判断。
    - 没有任何链接也没有主题归属的页面；只通过主题归属与库相连的页面；
      与所属主题其他成员没有任何链接的页面；未归入主题的页面；
      与其他主题之间没有任何链接的主题（只有一个主题时不判断）。
    """
    nodes = state["nodes"]
    pages = sorted(slug for slug, node in nodes.items() if node["type"] != "topic")
    neighbors: dict[str, set[str]] = {slug: set() for slug in pages}
    for key in state["links"]:
        if len(key) != 2:
            continue
        a, b = tuple(key)
        if a in neighbors and b in neighbors:
            neighbors[a].add(b)
            neighbors[b].add(a)
    members: dict[str, set[str]] = {}
    for slug in pages:
        for topic in nodes[slug]["topics"]:
            members.setdefault(topic, set()).add(slug)
    report = []
    unassigned: list[str] = []
    sizes = {topic: len(slugs) for topic, slugs in members.items()}
    if len(sizes) >= 4:
        q1, _, q3 = quantiles(sorted(sizes.values()), n=4, method="inclusive")
        low, high = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
        for topic, size in sorted(sizes.items(), key=lambda item: -item[1]):
            if size > high or size < low:
                report.append({"kind": "topic_size", "item": topic, "detail": (
                    f"{size} 个成员；其他主题的四分位数为 {q1:g}–{q3:g}"
                )})
    for slug in pages:
        topics = nodes[slug]["topics"]
        if not neighbors[slug] and not topics:
            report.append({"kind": "isolated", "item": slug, "detail": "没有链接，也没有主题归属"})
        elif not neighbors[slug]:
            report.append({"kind": "topic_only", "item": slug,
                           "detail": "没有页面链接，只通过主题归属与库相连"})
        elif not topics:
            if members:
                report.append({"kind": "unassigned", "item": slug, "detail": "未归入任何主题"})
            else:
                unassigned.append(slug)
        else:
            mates = set().union(*(members.get(topic, set()) for topic in topics)) - {slug}
            if mates and not neighbors[slug] & mates:
                report.append({"kind": "apart_in_topic", "item": slug,
                               "detail": "与所属主题的其他成员没有任何链接"})
    if unassigned:
        # 尚无任何主题时逐页列出没有信息量：只给数量与少量示例。
        examples = "、".join(
            nodes[slug].get("title") or slug for slug in unassigned[:UNASSIGNED_EXAMPLES]
        )
        more = " 等" if len(unassigned) > UNASSIGNED_EXAMPLES else ""
        report.append({"kind": "unassigned", "item": f"全部 {len(unassigned)} 页", "detail": (
            f"库中尚无主题，这些有链接的页面都未归入；例如 {examples}{more}"
        )})
    if len(members) >= 2:
        for topic, slugs in sorted(members.items()):
            outside = {
                other for slug in slugs for other in neighbors[slug]
                if other not in slugs and nodes[other]["topics"]
            }
            if not outside:
                report.append({"kind": "topic_isolated", "item": topic,
                               "detail": "与其他主题的页面之间没有任何链接"})
    return report


def batch_outliers(report: list[dict], proposal: dict, state: dict) -> list[dict]:
    """批次维护提案只列与本批有关的离群项：本批页面（focus）、提案涉及的主题，
    以及本批页面在预期状态下所属的主题。"""
    focus = set(proposal.get("focus") or proposal.get("scope") or [])
    topics = {slugify_safe(item["slug"]) or "" for item in proposal.get("topics") or []}
    for slug in focus:
        topics |= set(state["nodes"].get(slug, {}).get("topics") or ())
    return [entry for entry in report if entry["item"] in focus | topics]


UNASSIGNED_EXAMPLES = 5  # 尚无主题时“未归入”只展示的示例数（展示边界）

OUTLIER_TITLES = {
    "topic_size": "成员数与其他主题差异大的主题",
    "topic_isolated": "与其他主题没有链接的主题",
    "isolated": "没有任何连接的页面",
    "topic_only": "只通过主题归属相连的页面",
    "apart_in_topic": "与同主题成员没有链接的页面",
    "unassigned": "未归入主题的页面",
}


def outlier_lines(report: list[dict], titles: dict[str, str] | None = None) -> list[str]:
    """待看清单的展示文字。"""
    titles = titles or {}
    lines = []
    for kind, title in OUTLIER_TITLES.items():
        entries = [entry for entry in report if entry["kind"] == kind]
        if not entries:
            continue
        lines.append(f"{title}（{len(entries)}）")
        for entry in entries:
            name = titles.get(entry["item"])
            label = f"{name}（{entry['item']}）" if name else entry["item"]
            lines.append(f"  - {label}：{entry['detail']}")
    return lines


def compare_links(proposals: list[dict], origin: str | None = None) -> dict:
    """比较多份提案的链接（无向页面对）：并集、交集与两两重合；origin 只看该来源的链接。"""
    sets = []
    for proposal in proposals:
        pairs = set()
        for link in proposal.get("links") or []:
            origins = link.get("origins") or [link.get("stage") or "topics"]
            if origin is None or origin in origins:
                pairs.add(frozenset((link["source"], link["target"])))
        sets.append(pairs)
    union = set().union(*sets) if sets else set()
    intersection = set.intersection(*sets) if sets else set()
    pairwise = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            both = sets[i] & sets[j]
            either = sets[i] | sets[j]
            pairwise.append({
                "a": i, "b": j, "shared": len(both),
                "jaccard": round(len(both) / len(either), 3) if either else 1.0,
            })
    return {
        "counts": [len(pairs) for pairs in sets],
        "union": sorted(tuple(sorted(pair)) for pair in union),
        "intersection": sorted(tuple(sorted(pair)) for pair in intersection),
        "pairwise": pairwise,
    }


# ---------- 导出与多模型对照（ADR 0036） ----------

EXPORT_VERSION = 1


def export_proposal(proposal: dict, state: dict) -> dict:
    """提案连同对照所需的派生数据：后端与模型、费用口径、各阶段调用 / token / 耗时、
    导出时的当前指标与全部写入后的预期指标、支持度分布、链接来源。state 为导出时的 vault 状态。"""
    expected = proposal_state(state, proposal)
    return {
        "export_version": EXPORT_VERSION,
        "summary": {
            key: proposal.get(key) for key in (
                "id", "created_at", "status", "mode", "backend", "model", "billing", "samples",
                "calls", "cost", "prompt_tokens", "completion_tokens", "seconds",
            )
        } | {"topics": len(proposal.get("topics") or []),
             "links": len(proposal.get("links") or []),
             "merges": len(proposal.get("merges") or [])},
        "stages": proposal.get("stages") or [],
        "metrics": {"current": metrics(state), "expected": metrics(expected)},
        "support": support_counts(proposal),
        "link_origins": link_origins(proposal),
        "proposal": proposal,
    }


def _proposal(item: dict) -> dict:
    """接受导出文件或原始提案。"""
    return item.get("proposal", item) if "export_version" in item else item


def _assignments(proposal: dict) -> set[tuple[str, str]]:
    return {(member, topic["slug"]) for topic in proposal.get("topics") or []
            for member in topic.get("members") or []}


def _co_members(proposal: dict) -> set[frozenset]:
    """提案中被归入同一主题的页面对；与主题 slug 的命名无关（不同模型给新主题起的名字可能不同）。"""
    pairs = set()
    for topic in proposal.get("topics") or []:
        members = sorted(set(topic.get("members") or []))
        pairs |= {frozenset((a, b)) for i, a in enumerate(members) for b in members[i + 1:]}
    return pairs


def _pairwise(sets: list[set]) -> list[dict]:
    result = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            either = sets[i] | sets[j]
            result.append({"a": i, "b": j, "shared": len(sets[i] & sets[j]),
                           "jaccard": round(len(sets[i] & sets[j]) / len(either), 3)
                           if either else 1.0})
    return result


def compare_proposals(items: list[dict]) -> dict:
    """离线对照多份提案（导出文件或提案本身）：主题归属与同主题页面对的一致性、
    链接并集 / 交集（全部与按来源）、证据判定的差异。不调用模型、不读 vault。"""
    proposals = [_proposal(item) for item in items]
    assignments = [_assignments(p) for p in proposals]
    co_members = [_co_members(p) for p in proposals]
    evidence: dict[tuple[str, str], list] = {}
    for index, proposal in enumerate(proposals):
        for candidate in proposal.get("bridge_candidates") or []:
            key = tuple(sorted((candidate["a"], candidate["b"])))
            evidence.setdefault(key, [None] * len(proposals))[index] = candidate.get("verdict")
    differing = [
        {"pair": list(key), "verdicts": verdicts}
        for key, verdicts in sorted(evidence.items()) if len(set(verdicts)) > 1
    ]
    return {
        "proposals": [
            {key: p.get(key) for key in ("id", "backend", "model", "mode", "samples", "calls",
                                         "cost", "billing", "prompt_tokens",
                                         "completion_tokens", "seconds")}
            for p in proposals
        ],
        "assignments": {"counts": [len(s) for s in assignments],
                        "pairwise": _pairwise(assignments)},
        "co_members": {"counts": [len(s) for s in co_members],
                       "pairwise": _pairwise(co_members)},
        "links": compare_links(proposals),
        "links_by_origin": {origin: compare_links(proposals, origin)
                            for origin in ("topic_links", "bridge_evidence")},
        "evidence": {"candidates": len(evidence), "differing": differing},
    }
