"""单篇整理的相关页选择（ADR 0034）：检索负责召回，模型逐页判定负责精度。

流程：模型生成检索词 → 库内检索（直接命中 + 字面提及）→ 一次判定调用 → 通过的页按 rank
纳入（受 wiki.related_pages 约束）。送判候选受 wiki.related_judge_chars 字符预算约束，按 rank
顺序取；超出预算、判否、未判定与超出上限的数量都记录。不再沿主题与链接扩展（ADR 0034「修订二」）。
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

from secondbrain.llm.schemas import RelatedVerdicts
from secondbrain.models import FilterSettings
from secondbrain.pipeline.run import PROMPTS_DIR
from secondbrain.wiki import search
from secondbrain.wiki.store import Page, Wiki, mention_span

STAGE_TERMS = "WIKI_QUERY"
STAGE_JUDGE = "WIKI_RELATED"
# 生成检索词与判定时送入的材料正文开头长度（资源边界）。
OPENING_CHARS = 2000

# 接收送判候选列表（judge_messages 的 candidates），返回判定。
Judge = Callable[[list[dict]], RelatedVerdicts]


def material_item(payload: dict) -> dict:
    opening = payload.get("text") or payload.get("user_notes") or ""
    return {
        "title": payload["title"],
        "summary": payload.get("tldr") or "",
        "opening": opening[:OPENING_CHARS],
    }


def _messages(prompt: str, instruction: str, data: dict) -> list[dict]:
    system = (PROMPTS_DIR / prompt).read_text(encoding="utf-8")
    user = instruction + "\n" + json.dumps(data, ensure_ascii=False)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def terms_messages(item: dict) -> list[dict]:
    """item 为 `material_item` 的结果（长文分块后 payload 正文会被替换，须事先取出）。"""
    return _messages(
        "wiki_search_terms.md", "请为以下材料生成检索词，按规定格式输出 json：", {"item": item}
    )


def judge_messages(item: dict, candidates: list[dict]) -> list[dict]:
    return _messages(
        "wiki_related_judge.md", "请逐项判定以下候选页面是否与材料相关，按规定格式输出 json：",
        {"item": item, "candidates": candidates},
    )


@dataclass
class Selected:
    page: Page
    sources: list[str]
    rank: float | None
    snippet: str
    reason: str


@dataclass
class Selection:
    terms: list[str]
    pages: list[Selected] = field(default_factory=list)
    # 判定轮次（检索）的计数：候选、送判、超出预算、判否、未判定、通过、超出上限
    rounds: dict[str, dict[str, int]] = field(default_factory=dict)
    verdicts: list[dict] = field(default_factory=list)  # 每个送判页的判定，供报告与分析

    def summary_line(self) -> str:
        parts = []
        for name, stats in self.rounds.items():
            if not stats.get("候选"):
                continue
            extra = "、".join(
                f"{key} {stats[key]}" for key in ("判否", "未判定", "超出预算", "超出上限")
                if stats.get(key)
            )
            line = f"{name}候选 {stats['候选']}，纳入 {stats['纳入']}"
            parts.append(line + (f"（{extra}）" if extra else ""))
        return "；".join(parts) or "无候选"

    def as_dict(self) -> dict:
        return {"terms": self.terms, "summary": self.summary_line(), "rounds": self.rounds}


def _mention(page: Page, text: str) -> str:
    """材料正文中提到该页名称处的前后片段（给判定提供正文开头以外的证据）。"""
    original = unicodedata.normalize("NFC", text)
    haystack = original.casefold()
    span = mention_span(page, original, haystack)
    if span is None:
        return ""
    source = original if len(original) == len(haystack) else haystack
    start = max(0, span[1] - search.SNIPPET_CHARS // 2)
    end = min(len(source), span[2] + search.SNIPPET_CHARS // 2)
    piece = " ".join(source[start:end].split())
    return ("…" if start else "") + piece + ("…" if end < len(source) else "")


def _entry(
    wiki: Wiki, candidate: search.Candidate, terms: list[str], cid: str, material_text: str
) -> dict:
    page = wiki.pages[candidate.slug]
    entry = {
        "id": cid, "title": page.title, "type": page.type, "aliases": page.aliases,
        "summary": str(page.meta.get("summary") or ""),
        "snippet": search.snippet(page, terms),
    }
    if search.LITERAL in candidate.sources and material_text:
        mention = _mention(page, material_text)
        if mention:
            entry["material_mention"] = mention
    return entry


def _judge_round(
    wiki: Wiki, material_text: str, terms: list[str], pool: list[search.Candidate],
    budget: int, judge: Judge, name: str, selection: Selection,
) -> tuple[list[tuple[search.Candidate, str, str]], dict[str, int]]:
    """按 rank 顺序在字符预算内送判；返回 (通过的 (候选, 片段, 理由), 计数)。"""
    stats = {"候选": len(pool), "送判": 0, "超出预算": 0, "判否": 0, "未判定": 0, "通过": 0}
    sent: list[tuple[search.Candidate, dict]] = []
    used = 0
    for candidate in pool:
        entry = _entry(wiki, candidate, terms, f"c{len(sent)}", material_text)
        size = len(json.dumps(entry, ensure_ascii=False))
        if used + size > budget:
            stats["超出预算"] = len(pool) - len(sent)
            break
        sent.append((candidate, entry))
        used += size
    stats["送判"] = len(sent)
    passed = []
    if sent:
        verdicts = {v.id: v for v in judge([entry for _, entry in sent]).verdicts}
        for candidate, entry in sent:
            verdict = verdicts.get(entry["id"])
            if verdict is None:
                stats["未判定"] += 1
            elif verdict.related:
                stats["通过"] += 1
                passed.append((candidate, entry["snippet"], verdict.reason))
            else:
                stats["判否"] += 1
            selection.verdicts.append({
                "round": name, "slug": candidate.slug, "title": entry["title"],
                "sources": candidate.sources, "rank": candidate.rank,
                "related": None if verdict is None else verdict.related,
                "reason": "" if verdict is None else verdict.reason,
            })
    return passed, stats


def select(
    wiki: Wiki, s: FilterSettings, terms: list[str], literal: list[Page], judge: Judge,
    material_text: str = "",
) -> Selection:
    """material_text：材料全文与学习笔记，用于给字面提及的候选附上材料中的提及片段。"""
    terms = list(dict.fromkeys(t.strip() for t in terms if isinstance(t, str) and t.strip()))
    selection = Selection(terms=terms)
    limit = s.wiki.related_pages
    budget = s.wiki.related_judge_chars
    if limit <= 0:
        return selection
    pool = search.candidates(wiki, terms, literal)
    passed, stats = _judge_round(
        wiki, material_text, terms, pool, budget, judge, "检索", selection
    )
    kept = passed[:limit]
    stats["超出上限"], stats["纳入"] = len(passed) - len(kept), len(kept)
    selection.rounds["检索"] = stats
    selection.pages = [
        Selected(wiki.pages[c.slug], c.sources, c.rank, snippet, reason)
        for c, snippet, reason in kept
    ]
    return selection
