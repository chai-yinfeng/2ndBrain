"""关联维护状态（ADR 0035）：哪些页面自上次批次维护 / 全库重整写入后新增或内容有变。

状态文件是数据目录下的派生文件 `wiki_maintenance.json`，记录每个非主题可见页“已维护时”的
内容哈希。哈希只看标题、别名、摘要、主题归属和去掉私人小节的正文，个人笔记的改动不算。
文件不存在或版本不符时视为没有维护记录：所有页面都算待关联，批次维护拒绝运行并提示先做
一次全库重整（或把当前状态记为已维护）。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from secondbrain import config
from secondbrain.wiki.store import Page, Wiki

STATE_FILE = "wiki_maintenance.json"
VERSION = 1
BATCH_COMMAND = "sb wiki organize --batch"


def state_path() -> Path:
    return config.data_dir() / STATE_FILE


def page_hash(page: Page) -> str:
    from secondbrain.wiki.ingest import _without_private_sections

    data = {
        "title": page.title, "aliases": page.aliases,
        "summary": str(page.meta.get("summary") or ""), "topics": page.topics,
        "body": _without_private_sections(page.body),
    }
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def tracked(wiki: Wiki) -> dict[str, Page]:
    """参与关联维护的页面：可见的非主题页。"""
    return {
        slug: page for slug, page in sorted(wiki.pages.items())
        if page.is_visible and page.type != "topic"
    }


def current(wiki: Wiki) -> dict[str, str]:
    return {slug: page_hash(page) for slug, page in tracked(wiki).items()}


def load_state() -> dict[str, str] | None:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return None
    pages = data.get("pages")
    return {k: v for k, v in pages.items() if isinstance(v, str)} if isinstance(
        pages, dict) else None


def _save(pages: dict[str, str]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps({"version": VERSION, "pages": dict(sorted(pages.items()))},
                       ensure_ascii=False, indent=1),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def pending(wiki: Wiki, state: dict[str, str] | None = None) -> list[str]:
    """待关联页面的 slug（按 slug 排序）；没有维护记录时为全部页面。"""
    state = load_state() if state is None else state
    hashes = current(wiki)
    if state is None:
        return list(hashes)
    return [slug for slug, digest in hashes.items() if state.get(slug) != digest]


def mark(wiki: Wiki, expected: dict[str, str] | None = None,
         slugs: set[str] | None = None) -> int:
    """把页面记为已维护。expected 为 None 时记录当前页面（slugs 给出时只记录其中的页面）；
    否则只记录当前哈希仍等于 expected 中哈希的页面（提案生成后又被改动的页面保持待关联）。
    返回记录的页面数。"""
    hashes = current(wiki)
    state = load_state() or {}
    state = {slug: digest for slug, digest in state.items() if slug in hashes}
    marked = 0
    for slug, digest in hashes.items():
        if slugs is not None and slug not in slugs:
            continue
        if expected is None or expected.get(slug) == digest:
            state[slug] = digest
            marked += 1
    _save(state)
    return marked


def hint(wiki: Wiki) -> str | None:
    """批量整理结束时的一行提示；没有待关联页面时为 None。"""
    state = load_state()
    if state is None:
        return ("尚无关联维护记录：请先运行一次全库重整 sb wiki organize"
                "（或 sb wiki organize --mark-maintained 把当前状态记为已维护）")
    count = len(pending(wiki, state))
    return f"有 {count} 页待关联，可运行 {BATCH_COMMAND} 生成关联提案" if count else None
