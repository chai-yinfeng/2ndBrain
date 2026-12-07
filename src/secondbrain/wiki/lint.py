"""wiki 体检：断链 / 缺失页面、孤立页、frontmatter 缺字段、index 不一致、主题归属；
可选用 LLM 检查矛盾。只报告，不修改。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from secondbrain.llm.base import LLMBackend, Usage
from secondbrain.llm.schemas import LintFindings
from secondbrain.wiki.graph import link_index
from secondbrain.wiki.relations import relation_blocked
from secondbrain.wiki.store import REQUIRED_FIELDS, Wiki, wikilink_targets
from secondbrain.wiki.topics import page_topics, topic_members


@dataclass
class LintReport:
    broken_links: dict[str, list[str]] = field(default_factory=dict)  # 页面 → 指向不存在页面的链接
    missing_pages: dict[str, int] = field(default_factory=dict)  # 被链接但不存在的 slug → 次数
    ambiguous_links: dict[str, list[str]] = field(default_factory=dict)
    # 没有任何其他页面链接到它；主题归属算作连接，有成员的主题页不算孤立
    orphans: list[str] = field(default_factory=list)
    empty_topics: list[str] = field(default_factory=list)  # 没有可见成员的主题页
    missing_fields: dict[str, list[str]] = field(default_factory=dict)
    index_missing: list[str] = field(default_factory=list)  # 页面存在但不在 index 中
    index_dangling: list[str] = field(default_factory=list)  # index 中列出但页面不存在
    contradictions: list[str] = field(default_factory=list)
    invalid_topics: dict[str, list[str]] = field(default_factory=dict)  # 页面 → 无效的主题归属
    # 提示而非错误：已有主题页时，未归入任何主题的可见非主题页
    unassigned: list[str] = field(default_factory=list)
    usage: Usage | None = None

    @property
    def problems(self) -> int:
        return (
            sum(len(v) for v in self.broken_links.values())
            + sum(len(v) for v in self.ambiguous_links.values())
            + len(self.orphans)
            + len(self.empty_topics)
            + sum(len(v) for v in self.missing_fields.values())
            + len(self.index_missing)
            + len(self.index_dangling)
            + len(self.contradictions)
            + sum(len(v) for v in self.invalid_topics.values())
        )


def lint(wiki: Wiki) -> LintReport:
    report = LintReport()
    connections = link_index(wiki)
    for slug, page in sorted(wiki.pages.items()):
        if page.is_trashed:
            continue
        missing = [f for f in REQUIRED_FIELDS if f not in page.meta]
        if missing:
            report.missing_fields[slug] = missing
        links = connections.get(slug)
        if links is None:
            continue
        if links["missing"]:
            report.broken_links[slug] = links["missing"]
        if links["ambiguous"]:
            report.ambiguous_links[slug] = links["ambiguous"]
        for target in links["missing"]:
            report.missing_pages[target] = report.missing_pages.get(target, 0) + 1
    for slug, links in sorted(connections.items()):
        if links["backlinks"]:
            continue
        page = wiki.pages[slug]
        if page.type == "topic":
            if not topic_members(wiki, page):
                report.empty_topics.append(slug)
        elif not any(
            not relation_blocked(wiki, page, topic) for topic in page_topics(wiki, page)
        ):
            report.orphans.append(slug)
    index_text = wiki.index_path.read_text(encoding="utf-8") if wiki.index_path.exists() else ""
    listed = set()
    for name in wikilink_targets(index_text):
        matches = wiki.resolve(name)
        if len(matches) == 1:
            listed.add(matches[0].slug)
        elif not matches:
            report.index_dangling.append(name)
        else:
            report.ambiguous_links.setdefault("index", []).append(name)
    report.index_missing = sorted(set(connections) - listed)
    report.index_dangling.sort()
    _lint_topics(wiki, report)
    return report


def _lint_topics(wiki: Wiki, report: LintReport) -> None:
    for slug, page in sorted(wiki.pages.items()):
        if page.is_trashed or not page.topics:
            continue
        if page.type == "topic":
            report.invalid_topics[slug] = [f"{name}（主题页不能归属主题）" for name in page.topics]
            continue
        problems = []
        for name in page.topics:
            matches = wiki.resolve(name, source=page)
            if not matches:
                problems.append(f"{name}（页面不存在）")
            elif len(matches) > 1:
                problems.append(f"{name}（名称有歧义）")
            elif matches[0].type != "topic":
                problems.append(f"{name}（不是主题页）")
            elif not matches[0].is_visible:
                problems.append(f"{name}（主题页已回收或不可见）")
        if problems:
            report.invalid_topics[slug] = problems
    if any(page.type == "topic" and page.is_visible for page in wiki.pages.values()):
        report.unassigned = sorted(
            slug for slug, page in wiki.pages.items()
            if page.is_visible and page.type != "topic" and not page_topics(wiki, page)
        )


def report_sections(report: LintReport) -> list[tuple[str, list[str]]]:
    """(标题, 各行) 列表，供 CLI 与 Web 展示。"""
    return [
        (
            "断链（指向不存在的页面）",
            [f"[[{s}]] → {', '.join(t)}" for s, t in report.broken_links.items()],
        ),
        (
            "歧义链接（请使用页面路径或稳定 ID）",
            [f"[[{s}]] → {', '.join(t)}" for s, t in report.ambiguous_links.items()],
        ),
        (
            "缺失页面（被链接但不存在）",
            [f"[[{s}]]（{n} 处）" for s, n in report.missing_pages.items()],
        ),
        ("孤立页（没有其他页面链接到它，也未归入主题）", [f"[[{s}]]" for s in report.orphans]),
        ("空主题（没有可见成员的主题页）", [f"[[{s}]]" for s in report.empty_topics]),
        (
            "frontmatter 缺字段",
            [f"[[{s}]]：{', '.join(f)}" for s, f in report.missing_fields.items()],
        ),
        ("不在 index 中的页面", [f"[[{s}]]" for s in report.index_missing]),
        ("index 中指向不存在页面的条目", [f"[[{s}]]" for s in report.index_dangling]),
        (
            "无效的主题归属（topics 指向不存在或非主题页面）",
            [f"[[{s}]] → {', '.join(t)}" for s, t in report.invalid_topics.items()],
        ),
        ("未归入任何主题的页面（提示）", [f"[[{s}]]" for s in report.unassigned]),
    ]


def llm_contradictions(wiki: Wiki, backend: LLMBackend, max_chars: int = 12_000) -> LintFindings:
    """把各页摘要与开头交给 cheap 模型，找可能相互矛盾的说法。"""
    pages, total = [], 0
    for p in sorted(wiki.pages.values(), key=lambda p: p.slug):
        if not p.is_visible:
            continue
        excerpt = {
            "slug": p.slug,
            "title": p.title,
            "summary": p.meta.get("summary"),
            "material_sync_status": p.material_sync_status,
            "text": p.body[:600],
        }
        total += len(json.dumps(excerpt, ensure_ascii=False))
        if total > max_chars:
            break
        pages.append(excerpt)
    system = (
        "你在检查一个个人知识 wiki 中可能相互矛盾或明显过时的说法。只依据给出的页面节选，"
        "只报告有把握的问题，没有就返回空列表。只输出 json："
        '{"issues": [{"pages": ["slug-a", "slug-b"], "description": "……"}]}'
    )
    user = "页面节选：\n" + json.dumps(pages, ensure_ascii=False)
    findings, _ = backend.complete_json(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        LintFindings,
        "cheap",
    )
    return findings
