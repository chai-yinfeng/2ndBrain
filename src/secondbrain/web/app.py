"""本地 Web UI：今日 digest、条目详情、历史、反馈（HTMX 局部刷新）。

只读写本地 SQLite（data/brain.db），默认由 `sb serve` 监听 127.0.0.1。
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlencode, urlsplit

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context
from pydantic import ValidationError

from secondbrain import __version__, config, db, ops, run_alert, schedule, sources_file
from secondbrain.extract.transcript import key_point_link
from secondbrain.llm.base import LLMError, Usage
from secondbrain.llm.chatgpt_auth import Accounts, Login
from secondbrain.llm.usage import full_price, is_peak, record_call, summarize
from secondbrain.models import FetchSettings, FilterSettings, SourceConfig
from secondbrain.net import FetchError, HttpClient
from secondbrain.pipeline.l2_deep import EST_CHARS_PER_TOKEN, EST_L2_OUTPUT_TOKENS
from secondbrain.pipeline.run import deep_one
from secondbrain.pipeline.summary import (
    estimate_prereq_cost,
    estimate_summary_cost,
    summary_minutes,
)
from secondbrain.pipeline.tiering import TOP_LANES
from secondbrain.profile.feedback import recent_feedback
from secondbrain.profile.loader import Profile, load_profile, parse_profile
from secondbrain.profile.rewrite import generate_update, save_profile, text_sha
from secondbrain.profile.tune import DISTRIBUTION_KINDS, feedback_distribution, source_yields
from secondbrain.sources.homepage import safe_url, source_homepage
from secondbrain.web import filters
from secondbrain.web.render import render_markdown
from secondbrain.web.tasks import Task, TaskRegistry, TaskRunning
from secondbrain.wiki.atlas import build_atlas, grouped_connections, topic_matrix
from secondbrain.wiki.classification import classify_material, migrate_machine_blocks
from secondbrain.wiki.graph import build_graph, page_connections
from secondbrain.wiki.ingest import pending_items
from secondbrain.wiki.lint import lint, report_sections
from secondbrain.wiki.management import KIND_TITLES, manage_pages, removal_impact, set_kind
from secondbrain.wiki.store import TYPE_TITLES, Page, Wiki, WikiError, open_wiki
from secondbrain.wiki.topics import sync_topic_members, topic_members, unread_related

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

# 页面上的 lane 顺序与标题
PAGE_LANES = (
    ("must_read", "必读"),
    ("refresher", "温故"),
    ("serendipity", "意外"),
    ("worth_it", "值得读"),
    ("deferred", "顺延的深读"),
)
LANE_TITLES = dict(PAGE_LANES) | {"fyi": "速览", "archived": "归档"}


@lru_cache(maxsize=64)
def _asset_digest(path: Path, _stamp: tuple[int, int, int]) -> str:
    """文件元数据作为缓存失效键，避免每次渲染重复读取静态资源。"""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()[:16]


@pass_context
def _static_asset(context, name: str) -> str:
    path = STATIC_DIR / name
    stat = path.stat()
    digest = _asset_digest(path, (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
    return str(context["request"].url_for("static", path=name).include_query_params(v=digest))


@pass_context
def _wiki_title(context, slug: str) -> str:
    request = context["request"]
    if not hasattr(request.state, "wiki_titles"):
        request.state.wiki_titles = {page.slug: page.title for page in _wiki().pages.values()}
    return request.state.wiki_titles.get(slug, "知识页")


def _task_materials(task: Task) -> list[dict]:
    result = task.result
    materials = {}
    for item in result.get("results") or []:
        if item_id := item.get("item_id"):
            materials[item_id] = item.get("title") or ""
    for item in (result.get("items") or []) + ((result.get("ingest") or {}).get("items") or []):
        if item_id := item.get("id"):
            materials[item_id] = item.get("title") or ""
    item_id = result.get("capture_item_id") or result.get("material_id") or result.get("item_id")
    if item_id:
        materials.setdefault(item_id, (result.get("selected") or {}).get("title", ""))
    if match := re.fullmatch(r"(?:wiki|read|summary)-(\d+)", task.kind):
        materials.setdefault(int(match[1]), "")
    return [{"id": item_id, "title": title} for item_id, title in materials.items()]


def _task_category(kind: str) -> str:
    if kind.startswith(("paper-", "capture-")) or kind == "manual_add":
        return "导入材料"
    if kind.startswith(("wiki", "read-", "rewrite-")):
        return "知识整理"
    if kind.startswith("source-") or kind == "sources-repair":
        return "信源维护"
    return {"run": "推荐", "summary": "速读"}.get(kind.split("-", 1)[0], "后台任务")


templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.globals.update(
    feedback_kinds=db.FEEDBACK_KINDS,
    feedback_hints=db.FEEDBACK_HINTS,
    feedback_groups=(("读之前", db.BEFORE_READ_KINDS), ("读完后", db.AFTER_READ_KINDS)),
    knowledge_kinds=TYPE_TITLES,
    selectable_kinds=KIND_TITLES,
    lane_titles=LANE_TITLES,
    version=__version__,
    static_asset=_static_asset,
    wiki_title=_wiki_title,
    task_category=_task_category,
    task_materials=_task_materials,
    run_alert=run_alert.load,
    task_status_titles={
        "running": "运行中", "waiting": "等待选择", "resolved": "已选择", "not_found": "未找到",
        "done": "完成", "partial": "部分完成", "failed": "失败", "interrupted": "已中断",
    },
)


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def _profile() -> Profile:
    path = config.profile_path()
    return load_profile(path) if path.exists() else parse_profile("")


def _settings() -> FilterSettings:
    """settings 不可用时退回默认值（页面仍可浏览）。"""
    try:
        return config.pipeline_settings(config.load_settings())
    except (config.ConfigError, OSError, ValueError):
        return FilterSettings()


def _budget() -> int:
    try:
        return config.pipeline_settings(config.load_settings()).daily_budget_minutes
    except (config.ConfigError, OSError, ValueError):
        return 0


def _wiki() -> Wiki:
    return open_wiki(config.wiki_dir(), config.raw_dir())


def related_prerequisites(
    prereqs: list[str], wiki: Wiki | None
) -> tuple[list[tuple[str, str]], list[str]]:
    """已有知识仅提供参考链接，不推断掌握程度或复习需要。"""
    related, rest = [], []
    for name in prereqs:
        page = wiki.find(name) if wiki else None
        if page is not None and page.is_visible:
            related.append((name, f"/wiki/page/{page.slug}"))
        else:
            rest.append(name)
    return related, rest


def _page_kind(page, conn: sqlite3.Connection) -> str:
    if page.type == "topic":
        return "topic"
    override = page.meta.get("knowledge_kind") or page.meta.get("material_kind")
    if override in KIND_TITLES:
        return override
    if page.type != "material":
        return page.type if page.type in KIND_TITLES else "other"
    item_id = page.meta.get("material_id")
    if not item_id:
        match = re.fullmatch(r"material-(\d+)", page.slug)
        item_id = int(match[1]) if match else None
    row = db.item_detail(conn, int(item_id)) if item_id else None
    return classify_material(row, db.material_bibliography(conn, int(item_id))) if row else "other"


def _source_links(page, conn: sqlite3.Connection) -> list[dict]:
    ids = list(page.meta.get("sources") or [])
    if page.meta.get("material_id"):
        ids.append(page.meta["material_id"])
    result = []
    for item_id in dict.fromkeys(ids):
        row = db.item_detail(conn, int(item_id))
        if row is not None:
            result.append({
                "id": item_id, "title": row["title"],
                "links": _material_destinations(item_id, row["url"], row["resource_path"]),
            })
    return result


def _graph_data(wiki: Wiki, *, include_drafts: bool = False) -> dict:
    graph = build_graph(wiki, include_drafts=include_drafts)
    with _conn() as conn:
        for node in graph["nodes"]:
            page = wiki.pages[node["id"]]
            node["type"] = _page_kind(page, conn)
            sources = _source_links(page, conn)
            node["source_titles"] = {source["id"]: source["title"] for source in sources}
            node["source_links"] = {
                source["id"]: {"href": source["links"]["primary"],
                               "external": source["links"]["external"]}
                for source in sources
            }
    return graph


def _review_rows(start: date, days: int) -> list[sqlite3.Row]:
    if not 2 <= start.year <= 9998:
        raise HTTPException(422, "日期超出回顾范围")
    # Convert each local midnight separately so weeks crossing DST use the correct bounds.
    midnight = datetime.min.time()
    with _conn() as conn:
        return db.reading_review_items(
            conn, datetime.combine(start, midnight),
            datetime.combine(start + timedelta(days=days), midnight),
        )


def _review_material_page(wiki: Wiki, item_id: int):
    try:
        page = wiki.material_page(item_id)
    except WikiError:
        # External edits can leave conflicting pages. The reading record is still valid.
        return None
    return page if page and page.is_visible else None


def _visible_changes(wiki: Wiki, changes: dict) -> list[dict]:
    pages = []
    for change in changes.get("pages", []):
        page = wiki.pages.get(change["slug"]) or wiki.find(change["slug"])
        if page and page.is_visible:
            pages.append({**change, "slug": page.slug, "title": page.title})
    return pages


def _knowledge_pages(wiki: Wiki) -> Iterator[Page]:
    return (
        page for page in wiki.pages.values()
        if page.is_visible and page.kind in {"concept", "entity"}
    )


def _reading_states(conn: sqlite3.Connection) -> dict[int, str]:
    return dict(conn.execute("SELECT id, reading_state FROM items"))


def _unread_related(wiki: Wiki, conn: sqlite3.Connection, rows) -> dict[int, dict]:
    """未读且还没有可见材料页的材料：标题 + 摘要与已有知识的名称匹配（不调用模型）。"""
    ids = [row["id"] for row in rows if row["reading_state"] == "unread"]
    summaries = dict(conn.execute(
        f"SELECT id, summary FROM items WHERE id IN ({','.join('?' * len(ids))})", ids
    )) if ids else {}
    result = {}
    for row in rows:
        if row["id"] not in summaries:
            continue
        try:
            page = wiki.material_page(row["id"])
        except WikiError:
            page = None
        if page is not None and page.is_visible:
            continue
        related = unread_related(wiki, row["title"], summaries[row["id"]])
        if related["pages"]:
            result[row["id"]] = related
    return result


def _material_destinations(
    item_id: int, url: str | None, resource: str | None, page: Page | None = None,
) -> dict:
    original = safe_url(url)
    details = f"/item/{item_id}"
    pdf = f"/vault/{quote(resource)}" if resource and resource.lower().endswith(".pdf") else None
    saved = pdf or f"{details}?original=1"
    knowledge = f"/wiki/page/{quote(page.slug)}" if page else None
    return {
        "primary": knowledge or original or saved,
        "external": bool(original and not knowledge),
        "original": original, "saved": saved, "pdf": pdf, "details": details,
    }


def _review_material_groups(wiki: Wiki, rows: list[sqlite3.Row]) -> dict[date, list[dict]]:
    references = {row["id"]: [] for row in rows}
    for page in sorted(_knowledge_pages(wiki), key=lambda page: page.title.casefold()):
        for item_id in set(page.meta.get("sources") or []) & references.keys():
            references[item_id].append(page)
    groups: dict[date, list[dict]] = {}
    for row in rows:
        registered = datetime.fromisoformat(row["read_at"]).astimezone()
        page = _review_material_page(wiki, row["id"])
        links = _material_destinations(row["id"], row["url"], row["resource_path"], page)
        kind = page.kind if page else classify_material(row)
        if kind == "other" and links["pdf"]:
            kind = "pdf"
        elif kind == "other" and row["extract_method"] == "manual_text":
            kind = "text"
        groups.setdefault(registered.date(), []).append({
            "row": row, "registered": registered, "page": page, "kind": kind,
            "links": links, "references": references[row["id"]],
        })
    return groups


def _related_materials(wiki: Wiki, conn: sqlite3.Connection, item_id: int) -> list[dict]:
    shared: dict[int, list[Page]] = {}
    for page in sorted(_knowledge_pages(wiki), key=lambda page: page.title.casefold()):
        sources = set(page.meta.get("sources") or [])
        if item_id in sources:
            for other in sources - {item_id}:
                shared.setdefault(other, []).append(page)
    related = db.active_material_refs(conn, set(shared))
    related.sort(key=lambda row: len(shared[row["id"]]), reverse=True)
    return [
        {
            "material": row, "topics": shared[row["id"]],
            "links": _material_destinations(
                row["id"], row["url"], row["resource_path"], _review_material_page(wiki, row["id"]),
            ),
        }
        for row in related[:6]
    ]


def _review_excerpt(markdown: str) -> str:
    # Historical excerpts are flattened Markdown, including inline heading markers.
    text = re.sub(r"(?<!\S)#{1,6}\s+", "", markdown)
    text = re.sub(r"!?\[\[([^\]|]+)(?:\|([^\]]+))?\]\]",
                  lambda match: match[2] or match[1], text)
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__|`)(\S.*?)(?<!\s)\1", r"\2", text)
    text = " ".join(text.split())
    return text if len(text) <= 220 else text[:220].rstrip() + "…"


def _review_topic_changes(wiki: Wiki, start: date, end: date) -> dict[date, list[dict]]:
    since = datetime.combine(start, datetime.min.time())
    until = datetime.combine(end, datetime.min.time())
    topics = {page.slug: page for page in _knowledge_pages(wiki)}
    grouped: dict[date, dict[str, dict]] = {}
    used_topics: set[str] = set()
    with _conn() as conn:
        for row in db.wiki_ingests_between(conn, since, until):
            organized = datetime.fromisoformat(row["ts"]).astimezone()
            item_id = row["item_id"]
            links = _material_destinations(
                item_id, row["url"], row["resource_path"], _review_material_page(wiki, item_id),
            )
            changes = _visible_changes(wiki, json.loads(row["changes_json"]))
            for change in changes:
                slug = change["slug"]
                if slug in topics:
                    used_topics.add(slug)
                    day = grouped.setdefault(organized.date(), {})
                    group = day.setdefault(slug, {"page": topics[slug], "changes": []})
                    group["changes"].append({
                        "action": change.get("action"), "material": row, "organized": organized,
                        "excerpt": _review_excerpt(change.get("excerpt") or ""), "links": links,
                    })

        sources = {
            slug: set(topics[slug].meta.get("sources") or []) for slug in used_topics
        }
        until_stamp = db.format_time(until)
        older = {
            row["id"]: row
            for row in db.active_material_refs(conn, set().union(*sources.values()))
            if row["read_at"] and row["read_at"] < until_stamp
        }
    older_links = {
        item_id: _material_destinations(
            item_id, row["url"], row["resource_path"], _review_material_page(wiki, item_id),
        )
        for item_id, row in older.items()
    }
    for date_key, day in grouped.items():
        cutoff = db.format_time(datetime.combine(date_key, datetime.min.time()))
        for slug, group in day.items():
            current = {change["material"]["item_id"] for change in group["changes"]}
            earlier_sources = sources[slug] - current
            group["older_materials"] = [
                {"title": row["title"], "links": older_links[item_id]}
                for item_id, row in older.items()
                if item_id in earlier_sources and row["read_at"] < cutoff
            ][:3]
    return {day: list(groups.values()) for day, groups in grouped.items()}


def _entry(
    row: sqlite3.Row,
    l1: dict,
    l2: dict | None,
    state: str | None,
    wiki: Wiki | None = None,
) -> dict:
    prereqs = (l2 or {}).get("prerequisites", [])
    related, rest = related_prerequisites(prereqs, wiki)
    return {
        "item_id": row["item_id"],
        "title": row["title"],
        "url": row["url"],
        "source_id": row["source_id"],
        "lane": row["lane"],
        "est_minutes": row["est_minutes"],
        "budget_minutes": row["budget"],
        "is_deep_read": bool(row["is_deep_read"]),
        "deferred_from": row["deferred_from"],
        "tldr": (l2 or {}).get("tldr"),
        "reason": (l2 or {}).get("why_for_you") or l1.get("one_line_reason", ""),
        "content_type": l1.get("content_type"),
        "related_prerequisites": related,
        "prerequisites": rest,
        "state": state,
        "has_l2": l2 is not None,
        "no_transcript": row["extract_method"] == "no_transcript",
        "is_backfill": bool(row["is_backfill"]),
        "content_len": row["content_len"] or 0,
    }


def _run_task(task: Task, all_time: bool = False) -> dict:
    report = ops.run_once(task.log, all_time=all_time)
    if report.aborted:
        raise ops.OpsError(report.aborted)
    return {"cost": report.cost_usd}


def _schedule_checks(fs: FilterSettings, at: str) -> list[str]:
    """该本地时间换算成 UTC 后是否落在 DeepSeek 高峰（冬令时 / 夏令时各一行）。"""
    try:
        local = schedule.parse_time(at)
    except ValueError:
        return []
    return [
        f"{c.label}：本地 {local:%H:%M} = UTC {c.utc:%H:%M}，"
        + ("高峰时段（全价）" if c.peak else "非高峰（半价）")
        for c in schedule.utc_checks(local, fs.pricing_schedule)
    ]


def _material_form(row, bibliography: dict) -> str:
    values = dict(row)
    return filters.item_form(
        values.get("source_type"), values.get("url"), values.get("extract_method"),
        doi=values.get("doi"), arxiv_id=values.get("arxiv_id"), bibliography=bibliography,
    )


def _filtered_days(conn: sqlite3.Connection, form: str | None, ctype: str | None) -> list[dict]:
    """历史页：按形式 / 类型筛选后各日期各 lane 的条数（与 db.digest_dates 同样的列）。"""
    l1 = db.latest_assessments(conn, "L1")
    days: dict[str, dict] = {}
    bibliographies = {}
    for r in db.digest_lane_rows(conn):
        if r["item_id"] not in bibliographies:
            bibliographies[r["item_id"]] = db.material_bibliography(conn, r["item_id"])
        item_form = _material_form(r, bibliographies[r["item_id"]])
        content_type = l1.get(r["item_id"], {}).get("content_type")
        if not filters.matches(item_form, content_type, form, ctype):
            continue
        day = days.setdefault(
            r["date"],
            {"date": r["date"], "total": 0}
            | dict.fromkeys(
                ("must_read", "worth_it", "refresher", "serendipity", "deferred", "fyi"), 0
            ),
        )
        day["total"] += 1
        if r["lane"] in day:
            day[r["lane"]] += 1
    return list(days.values())


def _filter_bar(
    path: str, keep: dict[str, str | None], form: str | None, ctype: str | None
) -> dict:
    """两排 chip（形式 / 类型），用普通链接组合筛选，不需要 JS。"""
    params = {**keep, "form": form, "ctype": ctype}
    return {
        "forms": filters.chips(path, params, "form", filters.FORMS),
        "ctypes": filters.chips(path, params, "ctype", filters.CTYPES),
        "active": bool(form or ctype),
    }


def _setting_context() -> dict:
    """运维页"设置"区：只给出 key 是否已设置与来源，绝不包含 key 的值。"""
    config.load_env()
    try:
        settings = config.load_settings()
        fs = config.pipeline_settings(settings)
    except (config.ConfigError, OSError, ValueError):
        settings, fs = {}, FilterSettings()
    backend = config.llm_backend(settings)
    key = ops.KEY_NAMES.get(backend, "DEEPSEEK_API_KEY")
    source = config.env_source(key)
    return {
        "key": key,
        "key_source": source,
        "key_in_dotenv": key in config.parse_env_file(config.env_file()),
        "shell_override": source == "环境变量",
        "backend": backend,
        "backend_setting": config.configured_llm_backend(settings),
        "env_backend": os.environ.get("SB_LLM_BACKEND"),
        # ChatGPT 套餐在「ChatGPT 套餐」区连接账号、选模型后启用；这里只在已启用时列出，
        # 避免保存模型时把后端悄悄换回 DeepSeek。
        "backends": tuple(b for b in config.KNOWN_LLM_BACKENDS
                          if b != config.PLAN_LLM_BACKEND
                          or config.configured_llm_backend(settings) == b),
        "api_backend": ops._example_llm().get("backend") or config.DEFAULT_LLM_BACKEND,
        "models": fs.llm.models,
        "choices": sorted(fs.pricing),
        "env_file": config.env_file(),
        "s2": {
            "source": config.env_source("S2_API_KEY"),
            "in_dotenv": "S2_API_KEY" in config.parse_env_file(config.env_file()),
        },
    }


# 运维页可设置的 key：当前后端的 key（name 留空）与 Semantic Scholar 的可选 key（ADR 0020）
OPTIONAL_KEYS = ("S2_API_KEY",)


def _key_name(name: str) -> str:
    if not name:
        return _setting_context()["key"]
    if name not in OPTIONAL_KEYS:
        raise HTTPException(400, "不支持的 key")
    return name


def _active_sources() -> int:
    try:
        return len(ops.active_sources(config.load_sources()))
    except config.ConfigError:
        return 0


class CostHints:
    """按钮旁的费用提示：按当前配置的模型与价格表估算（高峰全价，非高峰 × off_peak_multiplier）。"""

    def __init__(self, fs: FilterSettings) -> None:
        self.fs = fs

    def _fmt(self, peak: float) -> str:
        if peak <= 0:
            return "费用无法估算（价格表中没有当前模型）"
        low = peak * self.fs.pricing_schedule.off_peak_multiplier

        def money(x: float) -> str:
            return f"${x:.3f}" if x >= 0.01 else f"${x:.4f}"

        return f"约 {money(low)}（非高峰）– {money(peak)}（高峰）"

    def _strong(self, input_chars: int, output_tokens: int) -> str:
        tokens = input_chars // EST_CHARS_PER_TOKEN
        usage = Usage(self.fs.llm.models["strong"], tokens, 0, tokens, output_tokens)
        return self._fmt(full_price(usage, self.fs.pricing))

    def l2(self, content_chars: int | None) -> str:
        chars = min(content_chars or 0, self.fs.l2.max_input_chars) + 3000
        return self._strong(chars, EST_L2_OUTPUT_TOKENS)

    def summary(self, content_chars: int | None) -> str:
        chars = content_chars or 0
        minutes = summary_minutes(chars, self.fs)
        return f"约 {minutes} 分钟，{self._fmt(estimate_summary_cost(chars, self.fs))}"

    def ingest(self) -> str:
        return self._strong(33_000, 8000) + " / 条"

    def profile(self) -> str:
        return self._strong(15_000, 3000)

    def prereq(self, count: int = 3) -> str:
        return self._fmt(estimate_prereq_cost(max(count, 1), self.fs))

    def run(self, sources: int) -> str:
        """一次完整运行的上限估计：每个信源最多 fetch_limit 条新条目进 L1（cheap），
        再选 l1.top_n 条做 L2（strong，按每条约 3 万字符计）。"""
        fs = self.fs
        items = sources * fs.run.fetch_limit
        l1_in = items * (fs.l1.item_chars + 600) + (items // fs.l1.batch_size + 1) * 3000
        l1_tokens = l1_in // EST_CHARS_PER_TOKEN
        l1 = Usage(fs.llm.models["cheap"], l1_tokens, 0, l1_tokens, items * 120)
        tokens = (30_000 + 3000) // EST_CHARS_PER_TOKEN
        l2 = Usage(fs.llm.models["strong"], tokens, 0, tokens, EST_L2_OUTPUT_TOKENS)
        peak = full_price(l1, fs.pricing) + fs.l1.top_n * full_price(l2, fs.pricing)
        return f"最多 {items} 条新条目时{self._fmt(peak)}"


PREVIEW_ENTRIES = 10
SOURCE_FIELDS = (
    "id", "name", "type", "url", "homepage", "query", "trust", "role", "tags", "max_age_days",
)


def _http_client(fs: FetchSettings) -> HttpClient:
    """试抓用的 HTTP 客户端（测试中替换为离线 transport）。"""
    return HttpClient(fs)


def _fetch_settings() -> FetchSettings:
    try:
        return config.fetch_settings(config.load_settings())
    except (config.ConfigError, OSError, ValueError):
        return FetchSettings()


def _source_from_form(form: dict[str, str]) -> SourceConfig:
    """表单 → SourceConfig（空字段不传，tags 用逗号分隔）；不合法时抛 ValueError。"""
    data: dict = {}
    for key in SOURCE_FIELDS:
        value = (form.get(key) or "").strip()
        if value:
            data[key] = value
    if "tags" in data:
        data["tags"] = [t.strip() for t in re.split(r"[,，]", data["tags"]) if t.strip()]
    if data.get("type") == "rss":
        data["rss_categories"] = [
            item.strip() for item in re.split(r"[,，]", form.get("rss_categories", ""))
            if item.strip()
        ]
    if data.get("type") in ("sitemap", "html_index"):
        if (form.get("url_pattern") or "").strip():
            data["url_pattern"] = form["url_pattern"].strip()
    if data.get("type") == "sitemap":
        data["use_lastmod"] = bool(form.get("use_lastmod"))
    if data.get("type") == "html_index" and form.get("max_links"):
        data["max_links"] = int(form["max_links"])
    try:
        return SourceConfig.model_validate(data)
    except ValidationError as exc:
        problems = "；".join(
            f"{'.'.join(str(p) for p in e['loc']) or '配置'}：{e['msg']}" for e in exc.errors()
        )
        raise ValueError(problems) from exc


def _editable_sources() -> tuple[Path, list[SourceConfig]]:
    """个人来源文件及当前关注；缺失时只初始化空列表。"""
    path, _ = ops.ensure_sources_file()
    return path, config.load_sources(path)


# 后台任务：kind → (标题, 函数)
TASKS = {
    "run": ("立即运行（与 sb run 相同）", _run_task),
}


def _usage_rows(conn: sqlite3.Connection, since: datetime) -> tuple[list[sqlite3.Row], float]:
    rows = summarize(conn, since)
    return rows, sum(r["cost_usd"] for r in rows)


# Host 头白名单（防 DNS rebinding，ADR 0017）；`sb serve --host X` 时额外允许 X
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# 会调用 LLM 的入口（ADR 0038 起与知识整理同一后端）：选了 ChatGPT 套餐时与知识整理一样只接受本机
# 请求（ADR 0036）。知识整理、关联整理、同步与快速记录的入口各自已有同样的检查。
PLAN_LLM_PATHS = re.compile(
    r"/(?:tasks/run|run-alert/rerun|summary/\d+|prereq/\d+|deep|profile/propose"
    r"|sources/[^/]+/analyze|wiki/rewrite/(?:start|continue))"
)


def _plan_selected() -> bool:
    try:
        return config.llm_backend(config.load_settings()) == config.PLAN_LLM_BACKEND
    except (config.ConfigError, OSError, ValueError):
        return False


def _hostname(netloc: str) -> str:
    """ "127.0.0.1:8765" → "127.0.0.1"；"[::1]:8765" → "::1"；小写。"""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[1 : netloc.find("]")] if "]" in netloc else netloc
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


def request_problem(
    method: str, host: str | None, origin: str | None, referer: str | None, allowed: frozenset
) -> str | None:
    """返回拒绝原因；放行时返回 None。规则见 ADR 0017：
    - Host 必须是本机地址或显式 --host 的值；
    - 非 GET / HEAD / OPTIONS：有 Origin 时必须与 Host 同源；没有 Origin 时看 Referer；
      两者都没有时放行（非浏览器客户端，如 curl / 测试；CSRF 需要浏览器发起）。"""
    if not host or _hostname(host) not in allowed:
        return "Host 不被允许"
    if method.upper() in SAFE_METHODS:
        return None
    source = origin if origin is not None else referer
    if source is None:
        return None
    parsed = urlsplit(source)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != host.strip().lower():
        return "跨源请求被拒绝"
    return None


def create_app(extra_hosts: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI(title="Second Brain", docs_url=None, redoc_url=None, openapi_url=None)
    allowed = LOCAL_HOSTS | {_hostname(h) for h in extra_hosts}
    chatgpt_login = Login()

    @app.exception_handler(db.MaterialMergedError)
    async def merged_material(request: Request, exc: db.MaterialMergedError):
        return PlainTextResponse(str(exc), status_code=409)

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        h = request.headers
        problem = request_problem(
            request.method, h.get("host"), h.get("origin"), h.get("referer"), allowed
        )
        if problem:
            return PlainTextResponse(f"403 Forbidden：{problem}", status_code=403)
        if (request.method.upper() not in SAFE_METHODS
                and PLAN_LLM_PATHS.fullmatch(request.url.path)
                and not chatgpt_local(request) and _plan_selected()):
            return PlainTextResponse("403 Forbidden：ChatGPT 套餐仅在本机服务中使用",
                                     status_code=403)
        if request.method.upper() not in SAFE_METHODS:
            target = re.fullmatch(r"/(?:item|reading)/(\d+)(?:/.*)?", request.url.path)
            if target:
                item_id = int(target[1])
                with _conn() as conn:
                    canonical_id = db.resolve_material_id(conn, item_id)
                if canonical_id != item_id:
                    return PlainTextResponse(
                        "此材料已归并，请打开主材料后操作",
                        status_code=409,
                    )
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        elif response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    tasks = TaskRegistry(config.data_dir() / "web_tasks.db")
    tasks.recover_papers(db.db_path().resolve())
    app.state.tasks = tasks
    ingest_previews: dict[str, dict] = {}
    capture_previews: dict[str, dict] = {}

    def task_fragment(
        request: Request, kind: str, message: str | None = None, refresh: bool = False,
        view: str = "inline",
    ) -> HTMLResponse:
        """refresh：首页的"开始今日过滤"轮询；任务完成时让 HTMX 刷新整页（HX-Refresh）。"""
        task = tasks.get(kind)
        if request.url.path == "/add" and message and task and not task.running:
            task = None
        kind = task.kind if task else kind
        paper_page = None
        if task and kind.startswith("paper-") and task.result.get("material_id"):
            paper_page = _wiki().material_page(task.result["material_id"])
        response = templates.TemplateResponse(
            request,
            "_task.html",
            {
                "kind": kind, "task": task, "message": message,
                "refresh_on_done": refresh, "paper_page": paper_page,
                "task_view": view,
            },
        )
        if refresh and task is not None and not task.running and (
            task.status == "done" or kind in {"wiki-sync", "wiki-organize"}
            or kind.startswith("rewrite-")
        ):
            response.headers["HX-Refresh"] = "true"
        return response

    def material_filters(values) -> dict:
        return {
            "query": str(values.get("q") or "").strip(),
            "reading": str(values.get("reading") or ""),
            "processing": str(values.get("processing") or ""),
            "completeness": str(values.get("completeness") or ""),
            "view": str(values.get("view") or "active"),
        }

    def materials_location(values) -> str:
        filters = material_filters(values)
        query = urlencode({
            ("q" if key == "query" else key): value
            for key, value in filters.items() if value
        })
        return "/materials" + (f"?{query}" if query else "")

    @app.get("/materials", response_class=HTMLResponse)
    def materials(request: Request) -> HTMLResponse:
        from secondbrain.material_management import list_materials

        filters = material_filters(request.query_params)
        try:
            offset = max(0, int(request.query_params.get("offset", "0")))
            rows = list_materials(**filters, offset=offset)
        except (ValueError, ops.OpsError) as exc:
            raise HTTPException(400, str(exc)) from exc
        with _conn() as conn:
            bibliographies = {
                row["id"]: db.material_bibliography(conn, row["id"]) for row in rows[:50]
            }
        forms = {row["id"]: _material_form(row, bibliographies[row["id"]]) for row in rows[:50]}
        wiki = _wiki()
        destinations = {
            row["id"]: _material_destinations(
                row["id"], row["url"], row["resource_path"],
                None if row["is_trashed"] else _review_material_page(wiki, row["id"]),
            )
            for row in rows[:50]
        }
        return templates.TemplateResponse(
            request, "materials.html",
            {**filters, "rows": rows[:50], "offset": offset,
             "bibliographies": bibliographies, "material_forms": forms,
             "destinations": destinations,
             "next_offset": offset + 50 if len(rows) > 50 else None,
             "filter_url": materials_location(request.query_params),
             "notice": request.query_params.get("notice", "")},
        )

    @app.post("/materials/manage", response_class=HTMLResponse)
    async def materials_manage(request: Request):
        from secondbrain.material_management import manage_materials

        form = await request.form()
        action = str(form.get("action") or "")
        if action not in {"hide", "unhide", "trash", "restore"}:
            raise HTTPException(400, "未知材料管理操作")
        try:
            ids = list(dict.fromkeys(int(value) for value in form.getlist("item_ids")))
        except ValueError as exc:
            raise HTTPException(400, "材料ID必须为整数") from exc
        if not ids:
            raise HTTPException(400, "请先选择材料")
        if action == "trash" and form.get("confirm") != "yes":
            with _conn() as conn:
                rows = [db.item_detail(conn, item_id) for item_id in ids]
            if any(row is None for row in rows):
                raise HTTPException(404, "材料不存在")
            return templates.TemplateResponse(request, "material_manage_confirm.html", {
                "rows": rows, "count": len(rows), "ids": ids, "action": action,
                "filters": material_filters(form), "return_url": materials_location(form),
            })
        try:
            result = manage_materials(ids, action=action)
        except (ValueError, ops.OpsError) as exc:
            raise HTTPException(400, str(exc)) from exc
        target = materials_location(form)
        return RedirectResponse(
            target + "&" + urlencode({"notice": f"已处理 {len(result['changed'])} 份材料"}),
            status_code=303,
        )

    @app.post("/materials/hide-read", response_class=HTMLResponse)
    async def materials_hide_read(request: Request):
        from secondbrain.material_management import hide_read, read_to_hide

        form = await request.form()
        if form.get("confirm") != "yes":
            rows = read_to_hide()
            return templates.TemplateResponse(request, "material_manage_confirm.html", {
                "rows": rows[:50], "count": len(rows), "ids": [], "action": "hide_read",
                "filters": material_filters(form), "return_url": materials_location(form),
            })
        result = hide_read()
        return RedirectResponse(
            "/materials?" + urlencode({"notice": f"已隐藏 {len(result['changed'])} 份已读材料"}),
            status_code=303,
        )

    @app.get("/vault/{relative:path}")
    def vault_resource(relative: str):
        root = config.wiki_dir().resolve()
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise HTTPException(404, "资源不存在或路径越界")
        suffix = path.suffix.lower()
        if suffix in {".md", ".txt"}:
            return PlainTextResponse(
                path.read_text(encoding="utf-8"), headers={"X-Content-Type-Options": "nosniff"}
            )
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            raise HTTPException(400, "不支持在 Web 打开的资源类型")
        return FileResponse(
            path, headers={"X-Content-Type-Options": "nosniff",
                           "Content-Security-Policy": "default-src 'none'; sandbox"}
        )

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        mode = "paper" if request.query_params.get("paper") == "1" else "url"
        state = request.query_params.get("state")
        return capture_form(
            request, mode, state=state if state in {"read", "later"} else None,
            remedy=mode == "url" and request.query_params.get("remedy") == "1",
        )

    @app.get("/healthz", include_in_schema=False)
    def health() -> JSONResponse:
        return JSONResponse(
            {"instance": os.environ.get("SB_SERVICE_INSTANCE", "")},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/recommendations", response_class=HTMLResponse)
    def recommendations(request: Request) -> HTMLResponse:
        day = request.query_params.get("date")
        if day:
            try:
                date.fromisoformat(day)
            except ValueError as exc:
                raise HTTPException(400, "date 格式应为 YYYY-MM-DD") from exc
        wiki = _wiki()
        with _conn() as conn:
            latest = db.latest_digest_date(conn)
            day = day or latest
            rows = db.digest_rows(conn, day) if day else []
            l1 = db.latest_assessments(conn, "L1")
            l2 = db.latest_assessments(conn, "L2")
            states = db.feedback_state(conn, [r["item_id"] for r in rows])
            backlog = len(db.past_must_reads(conn, day)) if day else 0
            later = len(db.reading_list_items(conn))
            summarized = db.ai_item_ids(conn, "summary")
            to_ingest = len(pending_items(conn, wiki))
            bibliographies = {
                row["item_id"]: db.material_bibliography(conn, row["item_id"]) for row in rows
            }
        form, ctype = filters.clean_filters(
            request.query_params.get("form"), request.query_params.get("ctype")
        )
        lanes: dict[str, list[dict]] = {}
        for row in rows:
            content_type = l1.get(row["item_id"], {}).get("content_type")
            item_form = _material_form(row, bibliographies[row["item_id"]])
            if not filters.matches(item_form, content_type, form, ctype):
                continue  # 筛选只影响显示，不改 digest / 预算
            entry = _entry(
                row,
                l1.get(row["item_id"], {}),
                l2.get(row["item_id"]),
                states[row["item_id"]],
                wiki,
            )
            entry["has_summary"] = row["item_id"] in summarized
            lanes.setdefault(row["lane"], []).append(entry)
        used = sum(r["budget"] for r in rows if r["lane"] in TOP_LANES)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "day": day,
                "lanes": lanes,
                "page_lanes": PAGE_LANES,
                "used": used,
                "budget": _budget(),
                "backlog": backlog,
                "later": later,
                "ran_today": latest == datetime.now().date().isoformat(),
                "run_task": tasks.get("run"),
                "run_locked": ops.is_running(),
                "active_sources": _active_sources(),
                "hints": CostHints(_settings()),
                "tasks": tasks,
                "to_ingest": to_ingest,
                "ingest_task": tasks.get("wiki_ingest"),
                "archived": len(lanes.get("archived", [])),
                "filter_bar": _filter_bar(
                    "/recommendations", {"date": request.query_params.get("date")}, form, ctype
                ),
            },
        )

    @app.get("/item/{item_id}", response_class=HTMLResponse)
    def item(request: Request, item_id: int) -> HTMLResponse:
        show_original = request.query_params.get("original") == "1"
        with _conn() as conn:
            canonical_id = db.resolve_material_id(conn, item_id)
            if canonical_id != item_id:
                query = "?original=1" if show_original else ""
                return RedirectResponse(f"/item/{canonical_id}{query}", status_code=307)
            row = db.item_detail(conn, item_id)
            if row is None:
                raise HTTPException(404, "条目不存在")
            links = _material_destinations(item_id, row["url"], row["resource_path"])
            if show_original:
                if links["pdf"]:
                    return RedirectResponse(links["pdf"], status_code=307)
                return templates.TemplateResponse(
                    request, "item_original.html", {"item": row, "links": links},
                )
            lifecycle = db.lifecycle_states(conn).get(item_id, {})
            bibliography = db.material_bibliography(conn, item_id)
            l1 = db.item_assessment(conn, item_id, "L1")
            l2 = db.item_assessment(conn, item_id, "L2")
            history = db.feedback_for(conn, item_id)
            state = db.feedback_state(conn, [item_id])[item_id]
            summary = db.get_ai(conn, item_id, "summary")
            prereq_cached = db.get_ai(conn, item_id, "prereq") is not None
            prereq_count = (
                len(ops.prereq_names(conn, item_id)) if not lifecycle.get("trashed") else 0
            )
            incomplete = item_id in db.incomplete_ids(conn)
            origins = []
            for source in db.material_origins(conn, item_id):
                origin = dict(source)
                origin["metadata"] = json.loads(origin["metadata_json"])
                origin["actual_source_url"] = safe_url(origin["metadata"].get("actual_url"))
                origins.append(origin)
            lanes = conn.execute(
                "SELECT date, lane, est_minutes, is_deep_read FROM digests"
                " WHERE item_id = ? ORDER BY date DESC",
                (item_id,),
            ).fetchall()
            queued = any(r["id"] == item_id for r in db.reading_list_items(conn))
            wiki = _wiki()
            related_materials = [] if lifecycle.get("trashed") else _related_materials(
                wiki, conn, item_id
            )
        reading_record = ops.reading_record(item_id)
        prereqs = (l2 or {}).get("prerequisites", [])
        return templates.TemplateResponse(
            request,
            "item.html",
            {
                "item": row,
                "lifecycle": lifecycle,
                "bibliography": bibliography,
                "material_form": _material_form(row, bibliography),
                "l1": l1,
                "l2": l2,
                "key_points": _key_points(l2, row["url"]),
                "history": history,
                "state": state,
                "digests": lanes,
                "related_prerequisites": related_prerequisites(prereqs, wiki)[0],
                "related_materials": related_materials,
                "summary": summary,
                "summary_points": _summary_points(summary, row["url"]),
                "summary_task": tasks.get(f"summary-{item_id}"),
                "prereq_cached": prereq_cached,
                "prereq_count": prereq_count,
                "incomplete": incomplete,
                "hints": CostHints(_settings()),
                "origins": origins,
                "notes": reading_record.notes,
                "material_page": wiki.material_page(item_id),
                "wiki_task": tasks.get(f"wiki-{item_id}"),
                "queued": queued,
                "discussion_url": reading_record.discussion_url,
                "discussion_link": safe_url(reading_record.discussion_url),
                "reading_revision": reading_record.revision,
                "notes_saved": request.query_params.get("notes_saved") == "1",
                "edit_notes": request.query_params.get("edit_notes") == "1",
                "organize_requested": request.query_params.get("organize") == "1",
                "completed": request.query_params.get("completed") == "1",
                "links": links,
            },
        )

    def record_form(form, name: str) -> str | None:
        value = form.get(name)
        return _normalize_newlines(value) if isinstance(value, str) else None

    def reading_problem(request, item_id, exc, notes, discussion_url, *, conflict=False):
        if not conflict:
            raise HTTPException(422, str(exc)) from exc
        return templates.TemplateResponse(request, "reading_conflict.html", {
            "item_id": item_id, "message": str(exc), "notes": notes,
            "discussion_url": discussion_url,
        }, status_code=409)

    @app.post("/item/{item_id}/reading")
    async def material_reading(request: Request, item_id: int, state: str = Form(...)):
        if state not in {"unread", "reading", "read"}:
            raise HTTPException(400, "阅读状态必须为 unread / reading / read")
        with _conn() as conn:
            if not db.item_exists(conn, item_id):
                raise HTTPException(404, "材料不存在")
            if db.is_trashed(conn, item_id):
                raise HTTPException(409, "材料已回收，请先恢复")
            if state != "read":
                db.set_reading_state(conn, item_id, state)
        form = await request.form()
        notes, discussion_url = (record_form(form, name) for name in ("notes", "discussion_url"))
        if state == "read":
            try:
                ops.register_read(
                    item_id, notes=notes, discussion_url=discussion_url,
                    revision=record_form(form, "revision"), protect_legacy_write=True,
                )
            except ops.ReadingConflict as exc:
                return reading_problem(request, item_id, exc, notes, discussion_url, conflict=True)
            except ops.OpsError as exc:
                return reading_problem(request, item_id, exc, notes, discussion_url)
        if form.get("return_to") == "home":
            return RedirectResponse("/", status_code=303)
        if form.get("return_to") == "later":
            return RedirectResponse("/later", status_code=303)
        if form.get("return_to") == "materials":
            return RedirectResponse(materials_location(form), status_code=303)
        saved = state == "read" and (notes is not None or discussion_url is not None)
        result = "?notes_saved=1#notes" if saved else "#register-read"
        return RedirectResponse(f"/item/{item_id}{result}", status_code=303)

    @app.post("/item/{item_id}/notes")
    async def material_notes_save(request: Request, item_id: int):
        form = await request.form()
        notes, discussion_url = (record_form(form, name) for name in ("notes", "discussion_url"))
        if notes is None:
            raise HTTPException(422, "需要 notes 字段；未修改已有笔记")
        try:
            ops.save_reading_record(
                item_id, notes=notes, discussion_url=discussion_url,
                revision=record_form(form, "revision"), protect_legacy_write=True,
            )
        except ops.ReadingConflict as exc:
            return reading_problem(request, item_id, exc, notes, discussion_url, conflict=True)
        except ops.OpsError as exc:
            return reading_problem(request, item_id, exc, notes, discussion_url)
        return RedirectResponse(f"/item/{item_id}?notes_saved=1#notes", status_code=303)

    def ingest_destination() -> tuple[str, FilterSettings, str]:
        config.load_env()
        settings, fs, _ = ops._settings()
        return ops.llm_destination(settings, fs)

    async def confirm_ingest(request: Request, item_id: int | None = None):
        form = await request.form()
        kind = f"wiki-{item_id}" if item_id is not None else "wiki_ingest"
        action = f"/item/{item_id}/wiki" if item_id is not None else "/tasks/wiki_ingest"
        page_url = f"/item/{item_id}" if item_id is not None else "/wiki"
        destination = page_url + "#wiki-organize"
        single = item_id is not None
        backend, fs, account = ingest_destination()
        if backend == "chatgpt" and not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
        if form.get("confirm") == "yes":
            token = str(form.get("token") or "")
            preview = ingest_previews.get(token)
            if not preview or preview["kind"] != kind:
                raise HTTPException(409, "确认已过期，请返回重新预览")
            if (preview["backend"] != backend or preview["models"] != dict(fs.llm.models)
                    or preview["account"] != account):
                raise HTTPException(409, "模型后端或模型已变更，请重新预览并确认")
            if ops.is_running():
                raise HTTPException(409, "有其他运行或整理任务，请完成后再确认")
            ids = preview["ids"]

            def run(task: Task) -> dict:
                with ops.run_lock():
                    result = ops.ingest_items(
                        ids, task.log, require_read=not single,
                        include_notes=preview["include_notes"], publish=single,
                        force=preview["force"], expected_backend=backend,
                        expected_models=preview["models"],
                        expected_account=preview["account"], maintenance_hint=single,
                    )
                    if not single and (result.created or result.updated):
                        # 批量整理后在同一把锁内接着做批次自动维护（ADR 0037），不留并发空隙。
                        from secondbrain.wiki.auto_organize import after_ingest

                        after_ingest(task.log, locked=True)
                return result.__dict__

            try:
                tasks.start(kind, "AI 整理材料", run)
            except TaskRunning as exc:
                raise HTTPException(409, str(exc)) from exc
            ingest_previews.pop(token, None)
            return RedirectResponse(destination, status_code=303)

        try:
            ids = [item_id] if item_id is not None else list(dict.fromkeys(
                int(value) for value in form.getlist("item_ids")
            ))
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, "材料选择无效") from exc
        if not ids or len(ids) > 100 or any(iid <= 0 or iid > 2**63 - 1 for iid in ids):
            raise HTTPException(422, "请勾选 1 至 100 份已读材料")
        wiki = _wiki()
        rows = []
        with _conn() as conn:
            for iid in ids:
                row = db.item_detail(conn, iid)
                page = wiki.material_page(iid)
                if (row is None or db.resolve_material_id(conn, iid) != iid
                        or (not single and row["reading_state"] != "read")
                        or db.is_trashed(conn, iid)
                        or (page is not None and page.is_trashed)):
                    raise HTTPException(409, "所选材料已变化；请只选择未回收、未归并的已读材料")
                rows.append(row)
        token = uuid.uuid4().hex
        preview = {
            "kind": kind, "ids": ids, "backend": backend, "models": dict(fs.llm.models),
            "account": account,
            "include_notes": form.get("include_notes") == "1", "force": form.get("force") == "1",
        }
        if len(ingest_previews) >= 64:
            ingest_previews.pop(next(iter(ingest_previews)))
        ingest_previews[token] = preview
        return templates.TemplateResponse(request, "wiki_ingest_confirm.html", {
            **preview, "rows": rows, "token": token, "action": action, "cancel": destination,
            "hints": CostHints(fs), "max_cost": fs.run.max_cost_usd,
            "single": single,
        })

    @app.post("/item/{item_id}/wiki", response_class=HTMLResponse)
    async def material_wiki(request: Request, item_id: int):
        return await confirm_ingest(request, item_id)

    @app.get("/history", response_class=HTMLResponse)
    def history(request: Request) -> HTMLResponse:
        form, ctype = filters.clean_filters(
            request.query_params.get("form"), request.query_params.get("ctype")
        )
        with _conn() as conn:
            if form or ctype:
                days = _filtered_days(conn, form, ctype)
            else:
                days = db.digest_dates(conn)
        query = urlencode({k: v for k, v in (("form", form), ("ctype", ctype)) if v})
        return templates.TemplateResponse(
            request,
            "history.html",
            {
                "days": days,
                "filter_bar": _filter_bar("/history", {}, form, ctype),
                "filter_query": f"&{query}" if query else "",
            },
        )

    def capture_authorization() -> dict:
        backend, fs, account = ingest_destination()
        auth = {"backend": backend, "models": dict(fs.llm.models), "max_cost": fs.run.max_cost_usd}
        if account:
            auth["account"] = account
        return auth

    def capture_form(
        request: Request, mode: str, *, error: str = "", values=None,
        state: str | None = None, remedy: bool = False,
    ):
        auth = capture_authorization()
        token = uuid.uuid4().hex
        if len(capture_previews) >= 64:
            capture_previews.pop(next(iter(capture_previews)))
        capture_previews[token] = {"mode": mode, "auth": auth, "state": state, "remedy": remedy}
        recent = []
        if state is None and not remedy:
            wiki = _wiki()
            with _conn() as conn:
                for row in db.recent_ingests(conn, 20):
                    changes = (
                        json.loads(row["changes_json"]) if row["changes_json"] else {
                            "pages": [{"slug": slug} for slug in json.loads(row["pages"])],
                        }
                    )
                    pages = _visible_changes(wiki, changes)
                    if pages:
                        recent.append({
                            "row": row, "pages": pages, "summary": changes.get("summary"),
                        })
                    if len(recent) == 5:
                        break
        batch_open = request.query_params.get("batch") == "1"
        batch_task = tasks.get("manual_add")
        return templates.TemplateResponse(request, "home.html", {
            **auth, "mode": mode, "token": token, "error": error,
            "values": values if values is not None else request.query_params,
            "state": state, "recent": recent,
            "remedy": remedy, "batch_open": batch_open or bool(batch_task and batch_task.running),
            "batch_task": batch_task if batch_task and batch_task.running else None,
            "organize_available": auth["backend"] != "chatgpt" or chatgpt_local(request),
        }, status_code=422 if error else 200)

    @app.get("/quick-capture")
    def quick_capture_page(request: Request) -> RedirectResponse:
        values = request.query_params
        query = {"state": "read"}
        if values.get("mode") == "paper":
            query["paper"] = "1"
            if values.get("query"):
                query["query"] = values["query"]
        elif values.get("url"):
            query.update(remedy="1", url=values["url"])
        elif values.get("input") in {"pdf", "text"}:
            return RedirectResponse("/?state=read#" + (
                "workspace-pdf" if values["input"] == "pdf" else "capture-entry"
            ), status_code=307)
        return RedirectResponse("/?" + urlencode(query), status_code=307)

    def finish_capture(result: dict, item_id: int | None, task: Task, auth: dict) -> dict:
        result.update(task.result, ingest=None, capture_item_id=item_id)
        task.result = result
        task.save()  # AI 失败、进程重启时，仍保留导入结果和原材料。
        if item_id is None:
            return result
        state = result.get("capture_state", "read")
        if state == "read":
            ops.register_read(item_id)
            result["capture_read"] = True
        task.save()
        def completeness() -> str:
            with _conn() as conn:
                row = db.item_detail(conn, item_id)
                if not row or not (row["original_text"] or "").strip():
                    return "missing"
                return row["content_completeness"]

        result["capture_completeness"] = content = completeness()
        if result.get("capture_organize") is False:
            return result
        result["capture_ai"] = "pending" if content in {"full", "partial"} else "skipped"
        task.save()
        if result["capture_ai"] == "skipped":
            return result
        try:
            with ops.run_lock():
                result["capture_completeness"] = content = completeness()
                if content not in {"full", "partial"}:
                    result["capture_ai"] = "skipped"
                    return result
                if capture_authorization() != auth:
                    raise ops.OpsError("模型后端、模型或费用上限已变更，请在材料详情重新确认")
                summary = ops.ingest_items(
                    [item_id], task.log, require_read=state == "read", include_notes=False,
                    expected_backend=auth["backend"], expected_models=auth["models"],
                    expected_account=auth.get("account"),
                    publish=bool(result.get("simple_capture")),
                )
        except Exception:
            result["capture_ai"] = "failed"
            raise
        result["ingest"] = summary.__dict__
        result["capture_ai"] = "failed" if summary.failures else "done"
        return result

    @app.post("/quick-capture", response_class=HTMLResponse)
    async def quick_capture_submit(request: Request):
        from secondbrain import capture, papers

        async with request.form() as form:
            token = str(form.get("token") or "")
            preview = capture_previews.get(token)
            confirmation = form.get("confirm")
            if not preview or confirmation not in {"yes", "save"}:
                raise HTTPException(409, "请重新打开「添加材料」再提交")
            mode, auth = preview["mode"], preview["auth"]
            state, remedy = preview["state"], preview["remedy"]
            organize = confirmation == "yes"
            if organize and auth["backend"] == "chatgpt" and not chatgpt_local(request):
                raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
            if state == "later" and organize:
                raise HTTPException(409, "加入待读只保存材料，请从添加页或材料详情确认整理")
            shared = str(form.get("url") or "").strip()
            query = str(form.get("query") or "").strip()
            title = str(form.get("title") or "").strip() or None
            text = str(form.get("text") or "").strip() or None
            if mode != "paper" and form.get("entry") is not None:
                value = str(form.get("entry") or "").strip()
                if re.fullmatch(r"https?://\S+", value, re.I):
                    shared, text = value, None
                else:
                    shared, text = "", value or None
            upload, pdf = form.get("pdf"), None
            if mode == "url" and upload is not None and not isinstance(upload, str):
                if upload.filename:
                    pdf = await upload.read(ops.MAX_PDF_UPLOAD + 1)
            if capture_previews.pop(token, None) is not preview:
                raise HTTPException(409, "确认已使用，请重新打开「添加材料」")
            if organize and capture_authorization() != auth:
                raise HTTPException(409, "后端、模型或费用上限已变更，请重新打开「添加材料」确认")
            url = ""
            try:
                if mode == "paper":
                    if not 1 <= len(query) <= 1000 or any(ord(c) < 32 for c in query):
                        raise ValueError("请输入有效论文名（1–1000 字符，不含换行或控制字符）")
                    if re.search(r"https?://", query, flags=re.I):
                        raise ValueError("论文名模式不接受链接；请切换到链接模式")
                else:
                    if remedy and (not shared or not (text or pdf)):
                        raise ops.OpsError("请填写原链接，并粘贴正文或上传 PDF")
                    url = capture.parse_shared_url(shared) if shared else ""
                    ops.validate_manual([url] if url else [], state, None, False, text, pdf)
                    if pdf is not None and (
                        len(pdf) > ops.MAX_PDF_UPLOAD or not pdf.startswith(b"%PDF")
                    ):
                        raise ops.OpsError("只接受 30MB 以内的 PDF 文件")
            except (ops.OpsError, ValueError) as exc:
                return capture_form(request, mode, error=str(exc), values=form,
                                    state=state, remedy=remedy)

        initial_result = {"quick_capture": auth, "capture_mode": mode, "simple_capture": True,
                          "capture_state": state, "capture_organize": organize}
        paper_options = {"queue": state == "later"}
        if mode == "paper":
            kind = f"paper-quick-{uuid.uuid4().hex}"
            label = f"添加论文：{query}"

            def run(task: Task) -> dict:
                with _http_client(_fetch_settings()) as client:
                    result = papers.import_by_name(
                        query, task.log, ingest=False, client=client, **paper_options,
                    )
                return finish_capture(result, result.get("material_id"), task, auth)
        else:
            kind = f"capture-{uuid.uuid4().hex}"
            label = "补充材料" if remedy else "添加材料"
            initial_result["capture_url"] = url

            def run(task: Task) -> dict:
                with _http_client(_fetch_settings()) as client:
                    result = capture.import_url_or_content(
                        shared, task.log, title=title, text=text, pdf=pdf, client=client,
                        state=state,
                    )
                added = (result.get("results") or [{}])[0]
                return finish_capture(result, added.get("item_id"), task, auth)

        task = tasks.start(kind, label, run, initial_result=initial_result)
        return capture_redirect(task, True)

    def capture_redirect(task: Task, simple: bool) -> RedirectResponse:
        path = "/capture/result" if simple else "/task-history"
        return RedirectResponse(f"{path}/{task.id}", status_code=303)

    @app.get("/capture/result/{task_id}", response_class=HTMLResponse)
    def capture_result(request: Request, task_id: str, fragment: bool = False) -> HTMLResponse:
        task = tasks.get(task_id)
        if task is None or task.id != task_id or not task.result.get("simple_capture"):
            raise HTTPException(404, "导入记录不存在")
        result = task.result
        changes = next(
            (item["changes"] for item in (result.get("ingest") or {}).get("items", [])
             if item.get("changes")), {},
        )
        pages = _visible_changes(_wiki(), changes) if changes else []
        return templates.TemplateResponse(
            request, "_capture_result.html" if fragment else "capture_result.html",
            {"task": task, "result": result, "pages": pages, "changes": changes},
        )

    @app.post("/quick-capture/papers/{task_id}/choose", response_class=HTMLResponse)
    async def quick_capture_paper_choose(request: Request, task_id: str):
        from secondbrain import papers

        form = await request.form()
        candidate_id = str(form.get("candidate_id") or "")
        prior = tasks.get(task_id)
        if (prior is None or prior.id != task_id or not prior.kind.startswith("paper-quick-")
                or prior.status != "waiting"):
            raise HTTPException(409, "未找到等待选择的已授权快捷任务")
        auth = prior.result.get("quick_capture")
        search_id = prior.result.get("search_id")
        if (not auth or not search_id or not candidate_id
                or not any(c["id"] == candidate_id for c in prior.result.get("candidates", []))):
            raise HTTPException(409, "候选不属于该已授权快捷任务")
        if auth["backend"] == "chatgpt" and not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
        kind = f"paper-quick-choice-{task_id}"
        simple = bool(prior.result.get("simple_capture"))
        state = prior.result.get("capture_state", "read")
        paper_options = {"queue": state == "later"} if simple else {}
        previous_choice = tasks.get(kind)
        if previous_choice and (
            previous_choice.running or previous_choice.result.get("material_id")
        ):
            return capture_redirect(previous_choice, simple)

        def run(task: Task) -> dict:
            with _http_client(_fetch_settings()) as client:
                result = papers.choose_candidate(
                    search_id, candidate_id, task.log, ingest=False, client=client, **paper_options,
                )
            return finish_capture(result, result.get("material_id"), task, auth)

        task = tasks.start(kind, "我读完了 · 导入已选论文", run, initial_result={
            "quick_capture": auth, "capture_choice_of": task_id,
            "simple_capture": simple, "capture_state": state,
            "capture_organize": prior.result.get("capture_organize", True),
        })
        return capture_redirect(task, simple)

    @app.get("/add")
    def add_page(request: Request) -> RedirectResponse:
        values = request.query_params
        query = {key: values[key] for key in ("state", "paper", "batch") if values.get(key)}
        if values.get("remedy") == "1":
            query.update(remedy="1", url=values.get("url", ""))
        elif values.get("url"):
            query["entry"] = values["url"]
        target = "/?" + urlencode(query) if query else "/"
        return RedirectResponse(target, status_code=307)

    def intake_options(form) -> dict:
        state = str(form.get("state") or "later")
        if state not in {"later", "read", "unread"}:
            raise HTTPException(422, "状态必须为 later / read / unread")
        notes = _normalize_newlines(str(form.get("learning_notes") or ""))
        discussion = str(form.get("discussion_url") or "").strip()
        if state == "read":
            try:
                ops._discussion_reference(discussion)
            except ops.OpsError as exc:
                raise HTTPException(422, str(exc)) from exc
        return {
            "state_requested": state, "read_requested": state == "read",
            "learning_notes": notes, "discussion_url": discussion,
        }

    def archive_materials(ids: list[int]) -> None:
        with _conn() as conn:
            for item_id in ids:
                db.set_reading_state(conn, item_id, "unread")
                db.remove_from_reading_list(conn, item_id)
            conn.commit()

    def finish_paper_read(result: dict, task: Task, options: dict) -> dict:
        result.update(options)
        task.result = result
        task.save()
        material_id = result.get("material_id")
        if material_id and options["state_requested"] == "unread":
            archive_materials([material_id])
        if material_id and options["state_requested"] == "read":
            ops.register_read(
                material_id, notes=options["learning_notes"] or None,
                discussion_url=options["discussion_url"] or None, protect_legacy_write=True,
            )
        return result

    @app.post("/papers/add", response_class=HTMLResponse)
    async def paper_add(request: Request) -> HTMLResponse:
        from secondbrain import papers

        form = await request.form()
        query = str(form.get("query") or "").strip()
        if not query:
            raise HTTPException(422, "请输入论文名")
        options = intake_options(form)
        kind = f"paper-{uuid.uuid4().hex}"

        def run(task: Task) -> dict:
            with _http_client(_fetch_settings()) as client:
                result = papers.import_by_name(query, task.log, client=client)
                return finish_paper_read(result, task, options)

        tasks.start(kind, f"论文：{query}", run, initial_result=options)
        return RedirectResponse(f"/papers/result/{kind}", status_code=303)

    @app.get("/papers/result/{kind}", response_class=HTMLResponse)
    def paper_result(request: Request, kind: str) -> HTMLResponse:
        if not kind.startswith("paper-") or tasks.get(kind) is None:
            raise HTTPException(404, "论文任务不存在；可在任务记录中查看历史检索")
        task = tasks.get(kind)
        paper_page = None
        if task.result.get("material_id"):
            paper_page = _wiki().material_page(task.result["material_id"])
        return templates.TemplateResponse(
            request, "paper_result.html",
            {"kind": kind, "task": task, "paper_page": paper_page, "task_view": "result"},
        )

    @app.post("/papers/choose", response_class=HTMLResponse)
    async def paper_choose(request: Request) -> HTMLResponse:
        from secondbrain import papers

        form = await request.form()
        search_id = str(form.get("search_id") or "")
        candidate_id = str(form.get("candidate_id") or "")
        options = intake_options(form)
        kind = f"paper-{uuid.uuid4().hex}"

        def run(task: Task) -> dict:
            with _http_client(_fetch_settings()) as client:
                result = papers.choose_candidate(search_id, candidate_id, task.log, client=client)
                return finish_paper_read(result, task, options)

        tasks.start(kind, "导入已选论文", run, initial_result=options)
        return RedirectResponse(f"/papers/result/{kind}", status_code=303)

    @app.post("/add", response_class=HTMLResponse)
    async def add_submit(request: Request) -> HTMLResponse:
        form = await request.form()
        urls = str(form.get("urls") or "").splitlines()
        state = str(form.get("state") or "later")
        title = str(form.get("title") or "").strip() or None
        feedback = (str(form.get("feedback") or "") or None) if state == "read" else None
        ingest = False  # Web 导入统一只保存材料；AI 由独立的确认流程发起。
        text = str(form.get("text") or "").strip() or None
        reference_only = bool(form.get("reference_only"))
        learning_notes = str(form.get("learning_notes") or "") or None
        discussion_url = str(form.get("discussion_url") or "").strip() or None
        upload, pdf = form.get("pdf"), None
        if upload is not None and not isinstance(upload, str) and upload.filename:
            pdf = await upload.read(ops.MAX_PDF_UPLOAD + 1)
        try:
            urls = ops.validate_manual(urls, state, feedback, ingest, text, pdf)
            if pdf is not None and (len(pdf) > ops.MAX_PDF_UPLOAD or not pdf.startswith(b"%PDF")):
                raise ops.OpsError("只接受 30MB 以内的 PDF 文件")
        except ops.OpsError as exc:
            return task_fragment(request, "manual_add", f"✗ {exc}")

        def run(task: Task) -> dict:
            with _http_client(_fetch_settings()) as client:
                result = ops.add_manual(
                    urls,
                    task.log,
                    state=state,
                    title=title,
                    feedback=feedback,
                    ingest=ingest,
                    text=text,
                    pdf=pdf,
                    client=client,
                    reference_only=reference_only,
                    learning_notes=learning_notes if state == "read" else None,
                    discussion_url=discussion_url if state == "read" else None,
                )
                result["state_requested"] = state
                task.result = result
                task.save()
                if state == "unread":
                    archive_materials([
                        r["item_id"] for r in result["results"] if r.get("item_id")
                    ])
                return result

        try:
            tasks.start(
                "manual_add", f"导入材料 {len(urls) or 1} 篇", run,
                initial_result={"submitted_urls": urls, "state_requested": state},
            )
        except TaskRunning as exc:
            return task_fragment(request, "manual_add", str(exc))
        return task_fragment(request, "manual_add")

    @app.get("/later", response_class=HTMLResponse)
    def later(request: Request) -> HTMLResponse:
        """用户自己维护的稍后清单；信源采集与反馈不会自动填充此列表。"""
        wiki = _wiki()
        with _conn() as conn:
            rows = db.reading_list_items(conn)
            incomplete = db.incomplete_ids(conn)
            related = _unread_related(wiki, conn, rows)
        destinations = {
            row["id"]: _material_destinations(row["id"], row["url"], row["resource_path"])
            for row in rows
        }
        return templates.TemplateResponse(
            request, "later.html",
            {"rows": rows, "incomplete": incomplete, "destinations": destinations,
             "related": related},
        )

    @app.post("/reading/{item_id}/add")
    def reading_add(item_id: int) -> RedirectResponse:
        with _conn() as conn:
            if not db.item_exists(conn, item_id):
                raise HTTPException(404, "材料不存在")
            if db.is_trashed(conn, item_id):
                raise HTTPException(409, "材料已在回收区，请先恢复")
            db.add_to_reading_list(conn, item_id)
            conn.commit()
        return RedirectResponse("/later", status_code=303)

    @app.post("/reading/{item_id}/remove")
    def reading_remove(item_id: int) -> RedirectResponse:
        with _conn() as conn:
            db.remove_from_reading_list(conn, item_id)
            conn.commit()
        return RedirectResponse("/later", status_code=303)

    @app.post("/reading/remove")
    async def reading_remove_many(request: Request):
        form = await request.form()
        try:
            ids = list(dict.fromkeys(int(value) for value in form.getlist("item_ids")))
        except ValueError as exc:
            raise HTTPException(400, "请选择有效材料") from exc
        if not ids:
            raise HTTPException(400, "请先选择材料")
        with _conn() as conn:
            for item_id in ids:
                db.remove_from_reading_list(conn, item_id)
            conn.commit()
        return RedirectResponse("/later", status_code=303)

    @app.post("/reading/import", response_class=HTMLResponse)
    async def reading_import(request: Request) -> HTMLResponse:
        form = await request.form()
        url = str(form.get("url") or "").strip()
        requested_source = str(form.get("origin_source_id") or "")
        origin_source_id = (
            requested_source if requested_source in {s.id for s in config.load_sources()}
            else None
        )
        try:
            ops.validate_manual([url], "later", None, False, None)
        except ops.OpsError as exc:
            raise HTTPException(400, str(exc)) from exc

        def run(task: Task) -> dict:
            with _http_client(_fetch_settings()) as client:
                return ops.add_manual(
                    [url], task.log, state="later", client=client,
                    origin_source_id=origin_source_id,
                )

        try:
            tasks.start(
                "manual_add", "添加到阅读列表", run, initial_result={"submitted_urls": [url]},
            )
        except TaskRunning as exc:
            return task_fragment(request, "manual_add", str(exc))
        return task_fragment(request, "manual_add")

    @app.post("/item/{item_id}/complete")
    async def item_complete(request: Request, item_id: int) -> RedirectResponse:
        """补全正文不完整的条目（粘贴正文或上传 PDF，复用 /add 的兜底处理）。"""
        form = await request.form()
        text = str(form.get("text") or "").strip() or None
        upload, pdf = form.get("pdf"), None
        if upload is not None and not isinstance(upload, str) and upload.filename:
            pdf = await upload.read(ops.MAX_PDF_UPLOAD + 1)
        try:
            ops.complete_item(item_id, text=text, pdf=pdf)
        except ops.OpsError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/item/{item_id}?completed=1", status_code=303)

    @app.post("/item/{item_id}/refetch", response_class=HTMLResponse)
    def item_refetch(request: Request, item_id: int) -> HTMLResponse:
        """手动条目重新抓取（HTMX）：仅在拿到更完整正文时替换，返回结果文字。"""
        try:
            with _http_client(_fetch_settings()) as client:
                message = ops.refetch_item(item_id, client=client)
        except ops.OpsError as exc:
            return HTMLResponse(f'<span class="refresh">✗ {html.escape(str(exc))}</span>')
        return HTMLResponse(f'<span class="saved">{html.escape(message)}</span>')

    @app.post("/feedback", response_class=HTMLResponse)
    def feedback(
        request: Request,
        item_id: str = Form(...),
        kind: str = Form(...),
        note: str | None = Form(None),
        with_note: str | None = Form(None),
    ) -> HTMLResponse:
        if kind not in db.FEEDBACK_KINDS:
            raise HTTPException(400, f"未知的反馈类型：{kind}")
        try:
            item_key = int(item_id)
        except ValueError as exc:
            raise HTTPException(400, "item_id 必须是整数") from exc
        with _conn() as conn:
            if not db.item_exists(conn, item_key):
                raise HTTPException(404, "条目不存在")
            state = db.toggle_feedback(
                conn, item_key, kind, (note or "").strip() or None, datetime.now(UTC)
            )
        return templates.TemplateResponse(
            request,
            "_feedback.html",
            {
                "item_id": item_key,
                "state": state,
                "with_note": bool(with_note),
                "saved": kind,
                "undone": state is None,
            },
        )

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(request: Request, saved: str | None = None) -> HTMLResponse:
        path, _ = config.ensure_profile()
        text = path.read_text(encoding="utf-8")
        return templates.TemplateResponse(
            request,
            "profile.html",
            {
                "profile": parse_profile(text),
                "text": text,
                "saved": saved,
                "path": path,
                "hints": CostHints(_settings()),
            },
        )

    @app.post("/profile")
    def profile_save(text: str = Form(...)) -> RedirectResponse:
        path, _ = config.ensure_profile()
        backup = save_profile(path, _normalize_newlines(text), _history_dir(), datetime.now(UTC))
        return RedirectResponse(f"/profile?saved={backup.name}", status_code=303)

    @app.post("/profile/propose", response_class=HTMLResponse)
    def profile_propose(request: Request) -> HTMLResponse:
        path, _ = config.ensure_profile()
        context: dict = {"error": None, "result": None, "message": None}
        try:
            settings = config.load_settings()
            fs = config.pipeline_settings(settings)
        except (config.ConfigError, OSError, ValueError) as exc:
            context["error"] = str(exc)
            return templates.TemplateResponse(request, "_proposal.html", context)
        pers, now = fs.personalize, datetime.now(UTC)
        with _conn() as conn:
            feedback = recent_feedback(conn, now, pers.feedback_window_days, pers.summary_max_items)
            if len(feedback) < pers.min_feedback_for_update:
                days, count = pers.feedback_window_days, len(feedback)
                context["message"] = f"无足够反馈，不提议修改（近 {days} 天内 {count} 条）"
                return templates.TemplateResponse(request, "_proposal.html", context)
            config.load_env()
            backend_name = config.llm_backend(settings)
            try:
                try:  # 后端与其他 LLM 路径相同（ADR 0038）
                    backend_name, backend, fs = ops.select_backend(settings, fs)
                except ops.OpsError as exc:
                    raise LLMError(str(exc)) from exc
                text = path.read_text(encoding="utf-8")
                result = generate_update(backend, text, feedback)
            except LLMError as exc:
                if exc.usage:
                    record_call(
                        conn,
                        backend_name,
                        "PROFILE",
                        exc.usage,
                        now,
                        fs.pricing,
                        fs.pricing_schedule,
                    )
                    conn.commit()
                context["error"] = str(exc)
                return templates.TemplateResponse(request, "_proposal.html", context)
            cost = record_call(
                conn, backend.name, "PROFILE", result.usage, now, fs.pricing, fs.pricing_schedule
            )
            conn.commit()
        context.update(
            result=result, diff=result.diff(path.name), base_sha=text_sha(text), cost=cost
        )
        return templates.TemplateResponse(request, "_proposal.html", context)

    @app.post("/profile/apply", response_class=HTMLResponse)
    def profile_apply(
        request: Request, new_text: str = Form(...), base_sha: str = Form(...)
    ) -> HTMLResponse:
        path, _ = config.ensure_profile()
        if text_sha(path.read_text(encoding="utf-8")) != base_sha:
            return templates.TemplateResponse(
                request,
                "_proposal.html",
                {
                    "error": "profile 在生成提案之后被修改过，请重新生成提案",
                    "result": None,
                    "message": None,
                },
                status_code=409,
            )
        backup = save_profile(
            path, _normalize_newlines(new_text), _history_dir(), datetime.now(UTC)
        )
        return templates.TemplateResponse(
            request,
            "_proposal.html",
            {
                "result": None,
                "error": None,
                "message": f"已应用；旧版本备份为 {backup.name}，刷新页面查看",
            },
        )

    @app.post("/profile/reject", response_class=HTMLResponse)
    def profile_reject():
        return HTMLResponse('<p class="meta">已拒绝提案，个人画像未修改。</p>')

    @app.post("/deep", response_class=HTMLResponse)
    def deep(request: Request, item_id: str = Form(...)) -> HTMLResponse:
        """按需精读单条（与 sb deep 同一逻辑），返回 TL;DR 片段。"""
        try:
            item_key = int(item_id)
        except ValueError as exc:
            raise HTTPException(400, "item_id 必须是整数") from exc
        context: dict = {"item_id": item_key, "l2": None, "error": None, "cost": 0.0}
        with _conn() as conn:
            row = db.item_detail(conn, item_key)
            if row is None:
                raise HTTPException(404, "条目不存在")
            try:
                settings = config.load_settings()
                fs = config.pipeline_settings(settings)
                config.load_env()
                _, backend, fs = ops.select_backend(settings, fs)
            except (config.ConfigError, OSError, ValueError, LLMError, ops.OpsError) as exc:
                context["error"] = str(exc)
                return templates.TemplateResponse(request, "_deep.html", context)
            outcome = deep_one(conn, fs, backend, _profile(), row, datetime.now(UTC))
        context.update(cost=outcome.cost, error=outcome.error)
        if outcome.response is not None:
            l2 = outcome.response.model_dump()
            context.update(l2=l2, key_points=_key_points(l2, row["url"]))
        return templates.TemplateResponse(request, "_deep.html", context)

    # ---------- 后台任务 ----------

    @app.get("/task-history", response_class=HTMLResponse)
    def task_history(request: Request) -> HTMLResponse:
        include_dismissed = request.query_params.get("closed") == "1"
        manage = request.query_params.get("manage") == "1"
        records = tasks.records(include_dismissed=include_dismissed)
        try:
            offset = max(0, int(request.query_params.get("offset", "0")))
        except ValueError as exc:
            raise HTTPException(400, "分页位置必须为整数") from exc
        groups: dict[date, list] = {}
        for record in records[offset:offset + 30]:
            groups.setdefault(record.started.astimezone().date(), []).append(record)
        with _conn() as conn:
            material_ids = {
                material["id"] for group in groups.values() for record in group
                for material in _task_materials(record) if not material["title"]
            }
            material_titles = {}
            for item_id in material_ids:
                canonical_id = db.resolve_material_id(conn, item_id)
                row = conn.execute(
                    "SELECT title FROM items WHERE id = ?", (canonical_id,),
                ).fetchone()
                if row:
                    material_titles[item_id] = row["title"]
        return templates.TemplateResponse(request, "task_history.html", {
            "groups": groups, "offset": offset, "manage": manage,
            "material_titles": material_titles,
            "has_more": len(records) > offset + 30, "include_dismissed": include_dismissed,
            "cleared": request.query_params.get("cleared"),
        })

    @app.post("/task-history/delete", response_class=HTMLResponse)
    async def task_delete_finished(request: Request):
        form = await request.form()
        delete_all = form.get("all") == "yes"
        ids = list(dict.fromkeys(str(value) for value in form.getlist("task_ids")))
        if not delete_all and not ids:
            raise HTTPException(400, "请先选择已结束任务")
        records = tasks.records(include_dismissed=True)
        selected = records if delete_all else [t for t in records if t.id in ids]
        if not delete_all and len(selected) != len(ids):
            raise HTTPException(404, "任务记录不存在")
        protected = [t for t in selected if t.running or t.status == "waiting"]
        if protected and not delete_all:
            raise HTTPException(409, "运行中或等待选择的任务不能删除")
        finished = [t for t in selected if not t.running and t.status != "waiting"]
        if form.get("confirm") != "yes":
            return templates.TemplateResponse(request, "task_history_clear.html", {
                "records": finished, "finished_count": len(finished),
                "retained_count": len(protected), "delete_all": delete_all,
            })
        try:
            count = tasks.delete_finished(None if delete_all else ids)
        except (ValueError, TaskRunning) as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/task-history?cleared={count}", status_code=303)

    @app.get("/task-history/{task_id}/fragment", response_class=HTMLResponse)
    def task_record_fragment(
        request: Request, task_id: str, refresh: str | None = None, view: str = "detail",
    ) -> HTMLResponse:
        if tasks.get(task_id) is None:
            raise HTTPException(404, "任务记录不存在")
        if view not in {"inline", "result", "detail"}:
            raise HTTPException(400, "未知任务视图")
        return task_fragment(request, task_id, refresh=bool(refresh), view=view)

    @app.post("/task-history/{task_id}/dismiss", response_class=HTMLResponse)
    def task_dismiss(request: Request, task_id: str):
        task = tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "任务记录不存在")
        if not tasks.dismiss(task.id):
            raise HTTPException(409, "运行中或等待选择的任务不能关闭")
        if request.headers.get("HX-Request"):
            return HTMLResponse(f'<div class="task" id="task-{html.escape(task.kind)}"></div>')
        return RedirectResponse("/task-history", status_code=303)

    @app.get("/task-history/{task_id}", response_class=HTMLResponse)
    def task_record(request: Request, task_id: str) -> HTMLResponse:
        task = tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "任务记录不存在")
        paper_page = (
            _wiki().material_page(task.result["material_id"])
            if task.kind.startswith("paper-") and task.result.get("material_id") else None
        )
        return templates.TemplateResponse(request, "paper_result.html", {
            "kind": task.kind, "task": task, "paper_page": paper_page, "task_view": "detail",
        })

    @app.post("/tasks/{kind}", response_class=HTMLResponse)
    async def task_start(request: Request, kind: str) -> HTMLResponse:
        if kind == "wiki_ingest":
            return await confirm_ingest(request)
        if kind not in TASKS:
            raise HTTPException(404, "未知的任务")
        form = await request.form()
        refresh = bool(form.get("refresh"))
        if kind == "run" and ops.is_running():
            message = "已有 sb run 在运行（CLI 或定时任务），请稍后再试"
            return task_fragment(request, kind, message, refresh)
        title, fn = TASKS[kind]
        if kind == "run" and form.get("all_time"):
            title = "立即运行（不限时间窗，只去重）"

            def fn(task: Task) -> dict:
                return _run_task(task, all_time=True)

        try:
            tasks.start(kind, title, fn)
        except TaskRunning as exc:
            return task_fragment(request, kind, str(exc), refresh)
        return task_fragment(request, kind, refresh=refresh)

    @app.post("/run-alert/rerun")
    def run_alert_rerun() -> RedirectResponse:
        """提醒条的“重跑”：与运维页“立即运行”相同的后台任务（run_once 持有 run_lock）；
        成功完成时 run_once 清除提醒。"""
        if ops.is_running():
            raise HTTPException(409, "已有 sb run 在运行（CLI 或定时任务），请稍后再试")
        title, fn = TASKS["run"]
        try:
            tasks.start("run", title, fn)
        except TaskRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/ops#run", status_code=303)

    @app.post("/run-alert/dismiss")
    def run_alert_dismiss(request: Request) -> RedirectResponse:
        run_alert.clear()
        referer = urlsplit(request.headers.get("referer") or "")
        back = (referer.path or "/") + (f"?{referer.query}" if referer.query else "")
        return RedirectResponse(back if back.startswith("/") and not back.startswith("//")
                                else "/", status_code=303)

    @app.get("/tasks/{kind}", response_class=HTMLResponse)
    def task_status(request: Request, kind: str, refresh: str | None = None) -> HTMLResponse:
        known = (
            kind in TASKS or kind in {"manual_add", "wiki-sync", "wiki_ingest", "wiki-organize"}
            or re.fullmatch(r"(summary|wiki|read)-\d+", kind)
            or (kind.startswith(("paper-", "rewrite-")) and tasks.get(kind) is not None)
            or (
                re.fullmatch(r"source-(profile|repair)-[a-z0-9][a-z0-9-]*", kind)
                or kind == "sources-repair"
            ) and tasks.get(kind) is not None
        )
        if not known:
            raise HTTPException(404, "未知的任务")
        return task_fragment(request, kind, refresh=bool(refresh))

    # ---------- 深度速读与补前置（M8） ----------

    @app.post("/summary/{item_id}", response_class=HTMLResponse)
    def summary_start(
        request: Request, item_id: int, force: str | None = Form(None)
    ) -> HTMLResponse:
        """后台生成深度速读；已有结果时直接完成（force=1 时重新生成）。"""
        with _conn() as conn:
            if not db.item_exists(conn, item_id):
                raise HTTPException(404, "条目不存在")
        kind = f"summary-{item_id}"

        def run(task: Task) -> dict:
            out = ops.deep_summary(item_id, task.log, force=bool(force))
            return {"item_id": item_id, "cost": out.cost, "cached": out.cached}

        try:
            tasks.start(kind, "生成深度速读", run)
        except TaskRunning as exc:
            return task_fragment(request, kind, str(exc))
        return task_fragment(request, kind)

    @app.post("/prereq/{item_id}", response_class=HTMLResponse)
    def prereq(request: Request, item_id: int, force: str | None = Form(None)) -> HTMLResponse:
        """补前置（同步，一次 strong 调用；已缓存的讲解不再调用）。"""
        lines: list[str] = []
        context: dict = {"item_id": item_id, "report": None, "error": None, "lines": lines}
        try:
            context["report"] = ops.prerequisites(item_id, lines.append, force=bool(force))
        except ops.OpsError as exc:
            context["error"] = str(exc)
        return templates.TemplateResponse(request, "_prereq.html", context)

    @app.post("/prereq/{item_id}/save", response_class=HTMLResponse)
    def prereq_save(request: Request, item_id: int, name: str = Form(...)) -> HTMLResponse:
        """把 AI 讲解存为概念页（不调用 LLM）；已存在则返回链接。"""
        try:
            slug, created = ops.save_prereq_page(item_id, name)
        except ops.OpsError as exc:
            return HTMLResponse(f'<span class="refresh">✗ {html.escape(str(exc))}</span>')
        label = "已存为概念页" if created else "wiki 已有该页面"
        return HTMLResponse(
            f'<span class="saved">{label}：<a href="/wiki/page/{slug}">{slug}</a></span>'
        )

    # ---------- 运维 ----------

    @app.get("/ops", response_class=HTMLResponse)
    def ops_page(request: Request) -> HTMLResponse:
        fs = _settings()
        now = datetime.now(UTC)
        midnight = datetime.combine(datetime.now().date(), datetime.min.time()).astimezone()
        sources_error = None
        try:
            config.load_sources()
        except config.ConfigError as exc:
            sources_error = str(exc)
        with _conn() as conn:
            today_rows, today_cost = _usage_rows(conn, midnight)
            week_rows, week_cost = _usage_rows(conn, now - timedelta(days=7))
        return templates.TemplateResponse(
            request,
            "ops.html",
            {
                "today_rows": today_rows,
                "today_cost": today_cost,
                "week_rows": week_rows,
                "week_cost": week_cost,
                "peak": is_peak(now, fs.pricing_schedule),
                "multiplier": fs.pricing_schedule.off_peak_multiplier,
                "max_cost": fs.run.max_cost_usd,
                "running": ops.is_running(),
                "run_task": tasks.get("run"),
                "pers": fs.personalize,
                "sources_error": sources_error,
                "sched": schedule.status(),
                "setting": _setting_context(),
                "chatgpt_available": chatgpt_local(request),
                "chatgpt_profiles": Accounts().profiles() if chatgpt_local(request) else [],
                "chatgpt_selected": config.configured_llm_backend(config.load_settings())
                == config.PLAN_LLM_BACKEND,
                "chatgpt_status": request.query_params.get("chatgpt", ""),
                "sched_checks": _schedule_checks(fs, schedule.DEFAULT_TIME),
                "default_time": schedule.DEFAULT_TIME,
            },
        )

    def chatgpt_local(request: Request) -> bool:
        return (
            not any(_hostname(host) not in LOCAL_HOSTS for host in extra_hosts)
            and request.url.hostname in LOCAL_HOSTS
            and request.client is not None and request.client.host in LOCAL_HOSTS
        )

    @app.post("/ops/chatgpt/{action}")
    def chatgpt_settings(
        request: Request, action: str, account: str = Form(""), model: str = Form(""),
    ):
        if not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐连接仅在本机服务中使用")
        accounts = Accounts()
        target = "/ops#chatgpt"
        try:
            if action == "connect":
                auth_url = chatgpt_login.begin(accounts, account, request.url.port or 80)
                return RedirectResponse(auth_url, status_code=303, headers={
                    "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
                })
            with ops.run_lock():
                if action == "select":
                    accounts.select(account)
                elif action == "models":
                    accounts.refresh_models()
                elif action == "disconnect":
                    status = "disconnected" if accounts.disconnect(account) else "local_disconnect"
                    target = f"/ops?chatgpt={status}#chatgpt"
                elif action in {"use", "default"}:
                    # 唯一开关是 llm.backend（ADR 0038）；旧键 wiki_backend 一并去掉。
                    settings = config.user_settings()
                    settings.pop(config.LEGACY_PLAN_KEY, None)
                    llm = dict(settings.get("llm") or {})
                    if action == "use":
                        accounts.select_model(model)
                        llm["backend"] = config.PLAN_LLM_BACKEND
                    elif llm.get("backend") == config.PLAN_LLM_BACKEND:
                        llm.pop("backend")
                    if llm:
                        settings["llm"] = llm
                    else:
                        settings.pop("llm", None)
                    config.save_user_settings(settings)
                elif action == "ping":
                    from secondbrain.llm.chatgpt import ChatGPTBackend

                    account_id, model_id = accounts.selection()
                    ChatGPTBackend(_settings().llm, account_id, model_id).ping()
                    target = "/ops?chatgpt=ping_ok#chatgpt"
                else:
                    raise HTTPException(404, "未知 ChatGPT 设置操作")
        except (LLMError, OSError, ops.RunLocked) as exc:
            message = str(exc) if isinstance(exc, LLMError) else "暂时无法完成操作，请稍后重试"
            return templates.TemplateResponse(request, "chatgpt_error.html", {
                "message": message,
            }, status_code=409)
        return RedirectResponse(target, status_code=303)

    @app.post("/ops/schedule/install", response_class=HTMLResponse)
    def ops_schedule_install(request: Request, at: str = Form(...)) -> HTMLResponse:
        """开启每日自动（= sb schedule install）。按钮上已有确认。"""
        try:
            local = schedule.parse_time(at)
        except ValueError as exc:
            return templates.TemplateResponse(request, "_lines.html", {"lines": [f"✗ {exc}"]})
        target = schedule.install(local, config.PROJECT_ROOT, config.data_dir() / "logs")
        lines = [f"✓ 已开启每日自动：每天本地 {local:%H:%M} 运行 sb run（{target}）"]
        lines += _schedule_checks(_settings(), at)
        lines.append("刷新页面查看当前模式。")
        return templates.TemplateResponse(request, "_lines.html", {"lines": lines})

    @app.post("/ops/schedule/uninstall", response_class=HTMLResponse)
    def ops_schedule_uninstall(request: Request) -> HTMLResponse:
        """改为手动（= sb schedule uninstall）。有运行在进行时直接拒绝：unload 会终止它。"""
        if ops.is_running() or (tasks.get("run") and tasks.get("run").running):
            lines = ["✗ 当前有运行在进行，卸载会终止它；请等运行结束后再改为手动。"]
        elif schedule.uninstall():
            lines = ["✓ 已改为手动：每日自动运行已卸载。刷新页面查看当前模式。"]
        else:
            lines = ["当前已经是手动模式（没有安装定时任务）。"]
        return templates.TemplateResponse(request, "_lines.html", {"lines": lines})

    def lines(request: Request, items: list[str]) -> HTMLResponse:
        return templates.TemplateResponse(request, "_lines.html", {"lines": items})

    def busy_note() -> list[str]:
        if ops.is_running() or (tasks.get("run") and tasks.get("run").running):
            return ["当前有运行在进行：本次保存对下次运行生效。"]
        return []

    @app.post("/ops/settings/key", response_class=HTMLResponse)
    def settings_key(request: Request, value: str = Form(""), name: str = Form("")) -> HTMLResponse:
        """写入 .env（保留其他行与注释，原子写入，chmod 600）。响应中绝不包含 key。"""
        key = _key_name(name)
        value = value.strip()
        if not value:
            return lines(request, ["没有输入，未做修改。"])
        try:
            effective = config.set_env_var(key, value)
        except (config.ConfigError, OSError) as exc:
            reason = exc if isinstance(exc, config.ConfigError) else type(exc).__name__
            return lines(request, [f"✗ 写入 .env 失败：{reason}"])
        out = [f"✓ 已写入 .env：{key} 已设置"]
        if not effective:
            out.append(
                "! 该变量来自环境变量，环境变量优先；.env 的修改需要重启服务或 unset 后才生效。"
            )
        return lines(request, out + busy_note())

    @app.post("/ops/settings/key/clear", response_class=HTMLResponse)
    def settings_key_clear(request: Request, name: str = Form("")) -> HTMLResponse:
        key = _key_name(name)
        try:
            effective = config.set_env_var(key, None)
        except OSError as exc:
            return lines(request, [f"✗ 修改 .env 失败：{type(exc).__name__}"])
        out = [f"✓ 已从 .env 删除 {key}"]
        if not effective:
            out.append("! 该变量仍在环境变量中（环境变量优先），需要重启服务或 unset。")
        return lines(request, out)

    @app.post("/ops/settings/ping", response_class=HTMLResponse)
    def settings_ping(request: Request) -> HTMLResponse:
        r = ops.ping()
        if r["ok"]:
            text = f"✓ 连接正常：{r['backend']} / {r['model']}，耗时 {r['ms']} ms"
        else:
            text = f"✗ 连接失败：{r['backend']} / {r['model']}：{r['error']}"
        return lines(request, [text])

    @app.post("/ops/settings/models", response_class=HTMLResponse)
    def settings_models(
        request: Request, cheap: str = Form(...), strong: str = Form(...), backend: str = Form(...)
    ) -> HTMLResponse:
        try:
            changes = ops.save_llm_choice(cheap, strong, backend)
        except (ops.OpsError, config.ConfigError, OSError, ValueError) as exc:
            return lines(request, [f"✗ {exc}"])
        out = [
            "✓ 已保存（只把与 example 不同的键写入 config/settings.yaml）：" + "，".join(changes)
        ]
        if os.environ.get("SB_LLM_BACKEND"):
            out.append("! 环境变量 SB_LLM_BACKEND 已设置，会覆盖这里的 backend。")
        return lines(request, out + busy_note())

    @app.post("/ops/settings/models/reset", response_class=HTMLResponse)
    def settings_models_reset(request: Request) -> HTMLResponse:
        try:
            ops.reset_llm_choice()
        except (config.ConfigError, OSError, ValueError) as exc:
            return lines(request, [f"✗ {exc}"])
        return lines(
            request, ["✓ 已恢复默认：从 config/settings.yaml 删除了模型与后端设置。"] + busy_note()
        )

    # ---------- 信源管理 ----------

    @app.get("/sources", response_class=HTMLResponse)
    def sources_page(request: Request, saved: str | None = None) -> HTMLResponse:
        from secondbrain.source_analysis import source_analyses, source_contexts
        from secondbrain.source_visuals import read_visual

        path, is_example = config.sources_path()
        try:
            sources, error = config.load_sources(), None
        except config.ConfigError as exc:
            sources, error = [], str(exc)
        pers = _settings().personalize
        with _conn() as conn:
            overview = db.source_overview(conn)
            yields = source_yields(conn, sources, datetime.now(UTC), pers)
            dist = feedback_distribution(conn)
        homepages = {
            s.id: source_homepage(
                s, overview[s.id]["homepage"] if s.id in overview else None
            ) for s in sources
        }
        visual_versions = {
            source_id: cached.version
            for source_id, home in homepages.items()
            if home and (cached := read_visual(home, config.data_dir() / "source-visuals"))
        }
        return templates.TemplateResponse(
            request, "sources.html",
            {
                "sources": sources, "overview": overview, "yields": yields, "dist": dist,
                "dist_kinds": DISTRIBUTION_KINDS,
                "homepages": homepages, "source_visuals": visual_versions,
                "pers": pers, "path": path, "is_example": is_example, "error": error,
                "saved": saved, "types": SourceConfig.model_fields["type"].annotation.__args__,
                "analyses": source_analyses(),
                "source_contexts": source_contexts(),
                "source_tasks": {s.id: tasks.get(f"source-profile-{s.id}") for s in sources},
                "repair_tasks": {s.id: tasks.get(f"source-repair-{s.id}") for s in sources},
                "bulk_repair_task": tasks.get("sources-repair"),
                "source_cost_limit": _settings().run.max_cost_usd,
            },
        )

    @app.post("/sources/home/preview", response_class=HTMLResponse)
    def source_home_preview(request: Request, url: str = Form(...)) -> HTMLResponse:
        from secondbrain.source_discovery import discover_source

        try:
            fs = _fetch_settings()
            with _http_client(fs) as client:
                result = discover_source(url, client, fs)
            return templates.TemplateResponse(
                request, "_home_source_preview.html", {"result": result, "error": None}
            )
        except (ValueError, FetchError, config.ConfigError) as exc:
            return templates.TemplateResponse(
                request, "_home_source_preview.html", {"result": None, "error": str(exc)}
            )

    @app.post("/sources/home/follow")
    def source_home_follow(
        request: Request, url: str = Form(...), source_id: str = Form(""),
        name: str = Form(""),
        candidate_key: str = Form(""), manual_only: bool = Form(False),
    ):
        from secondbrain.source_discovery import follow_source

        try:
            fs = _fetch_settings()
            with _http_client(fs) as client:
                result = follow_source(
                    url, client, fs, source_id=source_id or None, name=name.strip() or None,
                    candidate_key=candidate_key or None, manual_only=manual_only,
                )
            if not result.get("saved_id"):
                return templates.TemplateResponse(
                    request, "_home_source_preview.html",
                    {"result": result, "error": "未保存；请检查发现结果"}, status_code=400,
                )
        except (ValueError, FetchError, config.ConfigError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/sources?saved={result['saved_id']}", status_code=303)

    @app.post("/sources/preview", response_class=HTMLResponse)
    async def sources_preview(request: Request) -> HTMLResponse:
        from secondbrain.source_discovery import preview_source

        form = {k: str(v) for k, v in (await request.form()).items()}
        context: dict = {"form": form, "error": None, "entries": [], "source": None}
        try:
            source = _source_from_form(form)
            if any(s.id == source.id for s in config.load_sources()):
                raise ValueError(f"信源 id 已存在：{source.id}")
            fs = _fetch_settings()
            with _http_client(fs) as client:
                result = preview_source(source, client, fs)
            if result["status"] in ("failed", "rejected", "manual", "incomplete"):
                raise FetchError("；".join(result["warnings"]) or "无法自动列举此来源")
        except (ValueError, FetchError, config.ConfigError) as exc:
            context["error"] = f"试抓失败：{exc}"
            return templates.TemplateResponse(request, "_source_preview.html", context)
        entries = result["entries"]
        context.update(source=source, entries=entries[:PREVIEW_ENTRIES], total=len(entries))
        return templates.TemplateResponse(request, "_source_preview.html", context)

    @app.post("/sources/add")
    async def sources_add(request: Request) -> RedirectResponse:
        from secondbrain.source_discovery import source_matches

        form = {k: str(v) for k, v in (await request.form()).items()}
        try:
            source = _source_from_form(form)
            _, sources = _editable_sources()
            if any(s.id == source.id or source_matches(s, source) for s in sources):
                raise ValueError("此来源已关注，请编辑现有来源，不要重复添加")
            ops.edit_sources(lambda text: sources_file.append_entry(
                text, sources_file.dump_entry(source)
            ))
        except (ValueError, config.ConfigError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/sources?saved={source.id}", status_code=303)

    @app.post("/sources/{source_id}/edit")
    async def sources_edit(request: Request, source_id: str) -> RedirectResponse:
        from secondbrain.source_management import update_source

        for kind in (f"source-profile-{source_id}", f"source-repair-{source_id}", "sources-repair"):
            if tasks.get(kind) is not None and tasks.get(kind).running:
                raise HTTPException(409, "来源任务运行中，请完成后再编辑")
        form = await request.form()
        changes = {key: str(form.get(key, "")).strip() or None
                   for key in ("name", "url", "homepage", "query")}
        changes.update(
            id=str(form.get("id", source_id)).strip(),
            type=str(form.get("type", "")),
            tags=[s.strip() for s in re.split(r"[,，]", str(form.get("tags", ""))) if s.strip()],
            enabled="enabled" in form, needs_scraper="needs_scraper" in form,
            role=str(form.get("role", "core")),
        )
        try:
            changes["trust"] = int(str(form.get("trust", "3")))
            changes["max_age_days"] = int(str(form.get("max_age_days", "7")))
            changes["url_pattern"] = (
                str(form.get("url_pattern", "")).strip() or None
                if changes["type"] in ("sitemap", "html_index") else None
            )
            changes["max_links"] = (
                int(str(form["max_links"]))
                if changes["type"] == "html_index" and form.get("max_links") else None
            )
            changes["use_lastmod"] = changes["type"] == "sitemap" and "use_lastmod" in form
            changes["rss_categories"] = [
                item.strip() for item in re.split(r"[,，]", str(form.get("rss_categories", "")))
                if item.strip()
            ] if changes["type"] == "rss" else []
            source = update_source(source_id, changes)
        except (ValueError, config.ConfigError, sqlite3.Error) as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/sources?saved={source.id}", status_code=303)

    def repair_sources_task(request: Request, ids: list[str], apply: bool, kind: str):
        from secondbrain.source_management import repair_source

        def run(task: Task) -> dict:
            results = []
            for source_id in ids:
                try:
                    summary = repair_source(source_id, task.log, apply=apply)
                    summary.pop("discovery", None)
                    results.append(summary)
                except (ValueError, FetchError, config.ConfigError) as exc:
                    task.log(f"{source_id}：{exc}")
                    results.append({"source_id": source_id, "status": "failed",
                                    "applied": False, "changes": {}, "warnings": [str(exc)]})
            return {"results": results, "apply": apply}

        try:
            tasks.start(kind, "修复来源（保留关注）" if apply else "检查来源（只预览）", run)
        except TaskRunning as exc:
            return task_fragment(request, kind, str(exc))
        return task_fragment(request, kind)

    @app.post("/sources/repair", response_class=HTMLResponse)
    def sources_repair_all(request: Request, apply: bool = Form(False)):
        return repair_sources_task(
            request, [s.id for s in config.load_sources()], apply, "sources-repair"
        )

    @app.post("/sources/{source_id}/repair", response_class=HTMLResponse)
    def sources_repair(request: Request, source_id: str, apply: bool = Form(False)):
        if not any(s.id == source_id for s in config.load_sources()):
            raise HTTPException(404, "信源不存在")
        return repair_sources_task(request, [source_id], apply, f"source-repair-{source_id}")

    @app.post("/sources/{source_id}/analyze", response_class=HTMLResponse)
    def sources_analyze(request: Request, source_id: str, force: bool = Form(False)):
        from secondbrain.source_analysis import analyze_source

        if not any(s.id == source_id for s in config.load_sources()):
            raise HTTPException(404, "信源不存在")
        kind = f"source-profile-{source_id}"

        def run(task: Task) -> dict:
            return analyze_source(source_id, task.log, force=force)

        try:
            tasks.start(kind, "分析来源领域（cheap 模型）", run)
        except TaskRunning as exc:
            return task_fragment(request, kind, str(exc))
        return task_fragment(request, kind)

    @app.post("/sources/{source_id}/toggle")
    def sources_toggle(source_id: str) -> RedirectResponse:
        from secondbrain.source_management import update_source

        target = next((s for s in config.load_sources() if s.id == source_id), None)
        if target is None:
            raise HTTPException(404, "信源不存在")
        update_source(source_id, {"enabled": not target.enabled})
        return RedirectResponse(f"/sources?saved={source_id}", status_code=303)

    def visual_home(source_id: str) -> str:
        source = next((s for s in config.load_sources() if s.id == source_id), None)
        if source is None:
            raise HTTPException(404, "信源不存在")
        with _conn() as conn:
            overview = db.source_overview(conn)
        detected = overview[source_id]["homepage"] if source_id in overview else None
        home = source_homepage(source, detected)
        if not home:
            raise HTTPException(404, "信源没有可用主页")
        return home

    @app.get("/sources/{source_id}/visual")
    def source_visual(source_id: str) -> FileResponse:
        from secondbrain.source_visuals import read_visual

        cached = read_visual(visual_home(source_id), config.data_dir() / "source-visuals")
        if cached is None:
            raise HTTPException(404, "尚无本地封面")
        return FileResponse(
            cached.path, media_type=cached.media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Cache-Control": "private, no-cache",
            },
        )

    @app.post("/sources/{source_id}/visual")
    def source_visual_refresh(source_id: str) -> dict:
        from secondbrain.source_visuals import refresh_visual

        home = visual_home(source_id)
        fs = _fetch_settings()
        with _http_client(fs) as client:
            return refresh_visual(home, client, fs, config.data_dir() / "source-visuals")

    @app.post("/sources/{source_id}/peek", response_class=HTMLResponse)
    def sources_peek(request: Request, source_id: str) -> HTMLResponse:
        from secondbrain.source_discovery import preview_source

        source = next((s for s in config.load_sources() if s.id == source_id), None)
        if source is None:
            raise HTTPException(404, "信源不存在")
        fs = _fetch_settings()
        with _http_client(fs) as client:
            result = preview_source(source, client, fs)
        context = {
            "source": source, "entries": result["entries"][:PREVIEW_ENTRIES],
            "total": len(result["entries"]), "channel": result["homepage"],
            "error": "；".join(result["warnings"])
            if result["status"] in ("failed", "rejected", "incomplete") else None,
            "manual": result["status"] == "manual",
        }
        return templates.TemplateResponse(request, "_peek.html", context)

    @app.post("/sources/{source_id}/delete", response_class=HTMLResponse)
    def sources_delete(
        request: Request, source_id: str, confirm: str | None = Form(None)
    ) -> HTMLResponse:
        path, sources = _editable_sources()
        if not any(s.id == source_id for s in sources):
            raise HTTPException(404, "信源不存在")
        if confirm != "yes":
            return templates.TemplateResponse(
                request, "source_delete.html", {"source_id": source_id, "path": path}
            )
        ops.edit_sources(lambda text: sources_file.remove_entry(text, source_id))
        return RedirectResponse("/sources?saved=deleted", status_code=303)

    # ---------- wiki ----------

    @app.get("/wiki/reading-review", response_class=HTMLResponse)
    def reading_review(
        request: Request, week: date | None = None,
        view: Literal["concepts", "materials"] = "concepts",
    ) -> HTMLResponse:
        today = date.today()
        target = week or today
        # Validate before subtracting to get Monday (the earliest date may underflow).
        if not 2 <= target.year <= 9998:
            raise HTTPException(422, "日期超出回顾范围")
        start = target - timedelta(days=target.weekday())
        end = start + timedelta(days=7)
        rows = _review_rows(start, 7)
        wiki = _wiki()
        return templates.TemplateResponse(request, "reading_review.html", {
            "view": view, "start": start, "end": end - timedelta(days=1),
            "groups": _review_material_groups(wiki, rows) if view == "materials" else {},
            "topic_changes": _review_topic_changes(wiki, start, end) if view == "concepts" else [],
            "prev_week": start - timedelta(days=7), "next_week": end,
            "today": today, "count": len(rows),
        })

    @app.get("/wiki", response_class=HTMLResponse)
    def wiki_index(request: Request) -> HTMLResponse:
        wiki = _wiki()
        query = request.query_params.get("q", "").strip()
        kind = request.query_params.get("kind", "")
        view = request.query_params.get("view", "active")
        manage = request.query_params.get("manage") == "1" or view != "active"
        if (kind and kind not in TYPE_TITLES) or view not in {"active", "trash", "all"}:
            raise HTTPException(400, "未知知识页筛选条件")
        with _conn() as conn:
            read_rows = [row for row in conn.execute(
                "SELECT i.id, i.title, i.processing_status FROM items i"
                " LEFT JOIN material_lifecycle m ON m.item_id = i.id"
                " WHERE i.reading_state = 'read' AND COALESCE(m.trashed, 0) = 0"
                " AND i.id NOT IN (SELECT alias_id FROM material_aliases)"
                " ORDER BY (i.processing_status = 'processed'), i.read_at DESC, i.id DESC"
            ) if not ((page := wiki.material_page(row["id"])) and page.is_trashed)]
            entries = []
            available_kinds = set()
            for page in wiki.pages.values():
                trashed = bool(page.meta.get("trashed"))
                if (view == "trash" and not trashed) or (view == "active" and not page.is_visible):
                    continue
                page_kind = _page_kind(page, conn)
                available_kinds.add(page_kind)
                if kind and page_kind != kind:
                    continue
                if query and query.casefold() not in " ".join(
                    [page.title, *page.aliases, str(page.meta.get("summary") or "")]
                ).casefold():
                    continue
                entries.append({"page": page, "kind": page_kind})
            entries.sort(key=lambda entry: entry["page"].title.casefold())
        return templates.TemplateResponse(
            request,
            "wiki.html",
            {"entries": entries, "count": len(entries), "query": query, "kind": kind,
             "view": view, "available_kinds": available_kinds, "manage": manage,
             "notice": request.query_params.get("notice", ""), "read_rows": read_rows,
              "ingest_task": tasks.get("wiki_ingest")},
        )

    @app.post("/wiki/manage", response_class=HTMLResponse)
    async def wiki_manage(request: Request):
        form = await request.form()
        slugs = [str(value) for value in form.getlist("slugs")]
        action = str(form.get("action") or "")
        wiki = _wiki()
        try:
            if action not in {"trash", "restore"}:
                raise WikiError("未知知识页管理操作")
            impact = removal_impact(wiki, slugs)
            if action == "trash" and form.get("confirm") != "yes":
                return templates.TemplateResponse(request, "wiki_manage_confirm.html", {
                    "impact": impact, "slugs": slugs,
                })
            changed = manage_pages(wiki, slugs, action)
        except WikiError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse("/wiki?" + urlencode({
            "view": "trash" if action == "trash" else "active",
            "notice": f"已{'回收' if action == 'trash' else '恢复'} {len(changed)} 个知识页",
        }), status_code=303)

    @app.post("/wiki/category")
    def wiki_category(slug: str = Form(...), kind: str = Form(...)):
        try:
            set_kind(_wiki(), slug, kind)
        except WikiError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{slug}", status_code=303)

    def rewrite_kind(slug: str) -> str:
        return "rewrite-" + hashlib.sha256(slug.encode()).hexdigest()[:20]

    def rewrite_result(session: dict) -> dict:
        # 会话正文只保存在会话库，任务记录仅保留可恢复的引用与执行结果。
        return {
            "session_id": session["id"], "slug": session["slug"],
            "status": session["status"], "cost": session["cost"], "errors": session["errors"],
        }

    @app.post("/wiki/rewrite/start")
    def wiki_rewrite_start(slug: str = Form(...), context: str = Form(...)):
        from secondbrain.wiki.rewrite import start_session

        if not context.strip():
            raise HTTPException(422, "请输入本轮临时语境")
        if slug not in _wiki().pages:
            raise HTTPException(404, "知识页不存在")
        try:
            tasks.start(
                rewrite_kind(slug), "按临时语境重整知识页",
                lambda task: rewrite_result(start_session(slug, context.strip(), echo=task.log)),
                initial_result={"slug": slug},
            )
        except TaskRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{slug}#rewrite", status_code=303)

    @app.post("/wiki/rewrite/continue")
    def wiki_rewrite_continue(session_id: str = Form(...), message: str = Form(...)):
        from secondbrain.wiki.rewrite import continue_session, get_session

        try:
            session = get_session(session_id)
            if not message.strip():
                raise WikiError("请输入继续讨论的内容")
            tasks.start(
                rewrite_kind(session["slug"]), "继续知识页重整会话",
                lambda task: rewrite_result(
                    continue_session(session_id, message.strip(), echo=task.log)
                ),
                initial_result={"slug": session["slug"], "session_id": session_id},
            )
        except (WikiError, TaskRunning) as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(
            f"/wiki/page/{session['slug']}?" + urlencode({"session": session_id}) + "#rewrite",
            status_code=303,
        )

    @app.post("/wiki/rewrite/apply")
    def wiki_rewrite_apply(session_id: str = Form(...)):
        from secondbrain.wiki.rewrite import apply_revision, get_session

        try:
            session = get_session(session_id)
            task = tasks.get(rewrite_kind(session["slug"]))
            if task and task.running:
                raise WikiError("草稿生成中，请等待完成后再采用")
            apply_revision(session_id)
        except WikiError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(
            f"/wiki/page/{session['slug']}?" + urlencode({"session": session_id}) + "#rewrite",
            status_code=303,
        )

    @app.post("/wiki/rewrite/restore")
    def wiki_rewrite_restore(slug: str = Form(...), revision_id: str = Form(...)):
        from secondbrain.wiki.rewrite import restore_revision

        try:
            task = tasks.get(rewrite_kind(slug))
            if task and task.running:
                raise WikiError("重整生成中，请等待完成后再回退")
            restore_revision(slug, revision_id)
        except WikiError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{slug}#rewrite", status_code=303)

    @app.post("/wiki/rewrite/delete", response_class=HTMLResponse)
    def wiki_rewrite_delete(
        request: Request, session_id: str = Form(...), confirm: str = Form(""),
    ):
        from secondbrain.wiki.rewrite import delete_session, get_session

        try:
            session = get_session(session_id)
            task = tasks.get(rewrite_kind(session["slug"]))
            if task and task.running:
                raise WikiError("生成中不能删除会话，请等待任务结束")
            if confirm != "yes":
                return templates.TemplateResponse(request, "wiki_rewrite_confirm.html", {
                    "slug": session["slug"], "session_id": session_id,
                    "action": "delete", "count": 1,
                })
            delete_session(session_id)
        except WikiError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{session['slug']}#rewrite", status_code=303)

    @app.post("/wiki/rewrite/clear-history", response_class=HTMLResponse)
    def wiki_rewrite_clear_history(
        request: Request, slug: str = Form(...), confirm: str = Form(""),
    ):
        from secondbrain.wiki.rewrite import clear_history, history

        try:
            task = tasks.get(rewrite_kind(slug))
            if task and task.running:
                raise WikiError("生成中不能清空版本历史，请等待任务结束")
            if confirm != "yes":
                return templates.TemplateResponse(request, "wiki_rewrite_confirm.html", {
                    "slug": slug, "action": "clear-history", "count": len(history(slug)),
                })
            clear_history(slug)
        except WikiError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{slug}#rewrite", status_code=303)

    @app.get("/wiki/sync", response_class=HTMLResponse)
    def wiki_sync_preview(request: Request, week: date | None = None) -> HTMLResponse:
        from secondbrain.wiki.sync import preview_sync

        try:
            plan = preview_sync()
        except (ops.OpsError, WikiError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return templates.TemplateResponse(request, "wiki_sync.html", {
            "plan": plan, "task": tasks.get("wiki-sync"), "hints": CostHints(_settings()),
            "backend": _setting_context()["backend"], "review_week": week,
        })

    @app.post("/wiki/sync", response_class=HTMLResponse)
    async def wiki_sync_apply(request: Request, week: date | None = None):
        from secondbrain.wiki.sync import apply_sync

        form = await request.form()
        token = str(form.get("token") or "")
        if not token:
            raise HTTPException(422, "请先预览知识变更")
        if ops.is_running():
            raise HTTPException(409, "有其他整理或运行任务，稍后重新预览并同步")
        if ingest_destination()[0] == "chatgpt" and not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
        try:
            tasks.start("wiki-sync", "同步材料与知识变更",
                        lambda task: apply_sync(token, task.log))
        except TaskRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        target = f"/wiki/sync?week={week}" if week else "/wiki/sync"
        return RedirectResponse(target, status_code=303)

    @app.get("/wiki/organize", response_class=HTMLResponse)
    def wiki_organize_page(request: Request, id: str | None = None,
                           run_id: str | None = Query(None, alias="run")) -> HTMLResponse:
        from secondbrain.wiki import organize

        estimate, estimate_error, proposal, stale = None, None, None, False
        batch_estimate, batch_error = None, None
        try:
            estimate = organize.estimate()
        except organize.OrganizeError as exc:
            estimate_error = str(exc)
        try:
            batch_estimate = organize.estimate(batch=True)
        except organize.OrganizeError as exc:
            batch_error = str(exc)
        try:
            if id:
                proposal = organize.get_proposal(id)
                stale = proposal.get("status") == "proposed" and organize.is_stale(proposal)
        except organize.OrganizeError as exc:
            raise HTTPException(404, str(exc)) from exc
        from secondbrain.wiki import auto_organize

        runs, runs_error, run = [], None, None
        try:
            runs = auto_organize.list_runs()
            if run_id:
                run = auto_organize.get_run(run_id)
        except organize.OrganizeError as exc:
            runs_error = str(exc)
        return templates.TemplateResponse(request, "wiki_organize.html", {
            "estimate": estimate, "estimate_error": estimate_error,
            "batch_estimate": batch_estimate, "batch_error": batch_error,
            "proposals": organize.list_proposals(), "proposal": proposal, "stale": stale,
            "task": tasks.get("wiki-organize"), "runs": runs, "runs_error": runs_error,
            "run": run,
        })

    @app.post("/wiki/organize/preview")
    async def wiki_organize_preview(request: Request) -> RedirectResponse:
        from secondbrain.wiki import organize

        if ops.is_running():
            raise HTTPException(409, "有其他整理或运行任务，稍后再生成提案")
        if ingest_destination()[0] == "chatgpt" and not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
        form = await request.form()
        batch = form.get("mode") == "batch"
        try:
            samples = int(str(form.get("samples") or organize.default_samples(None, batch)))
        except ValueError:
            samples = organize.default_samples(None, batch)
        samples = max(samples, 1)

        def run(task: Task) -> dict:
            proposal = organize.preview(task.log, samples, batch=batch)
            return {"proposal_id": proposal["id"], "cost": proposal.get("cost", 0.0)}

        try:
            tasks.start("wiki-organize",
                        "生成批次维护提案" if batch else "生成全库关联整理提案", run)
        except TaskRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/wiki/organize", status_code=303)

    @app.post("/wiki/organize/auto")
    async def wiki_organize_auto(request: Request) -> RedirectResponse:
        """自动关联整理（ADR 0037）：后台任务，与其他整理共用 run_lock。"""
        from secondbrain.wiki import auto_organize

        if ops.is_running():
            raise HTTPException(409, "有其他整理或运行任务，稍后再运行自动整理")
        if ingest_destination()[0] == "chatgpt" and not chatgpt_local(request):
            raise HTTPException(403, "ChatGPT 套餐整理仅在本机服务中使用")
        form = await request.form()
        batch = form.get("mode") == "batch"

        def run(task: Task) -> dict:
            record = auto_organize.run_auto(task.log, batch=batch)
            return {"run_id": record["id"], "added": len(record["added"]),
                    "removed": len(record["removed"])}

        try:
            tasks.start("wiki-organize", "批次自动维护" if batch else "全库自动重整", run)
        except TaskRunning as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/wiki/organize#auto", status_code=303)

    @app.post("/wiki/organize/undo")
    def wiki_organize_undo(run: str = Form(...)) -> RedirectResponse:
        from secondbrain.wiki import auto_organize, organize

        task = tasks.get("wiki-organize")
        if task and task.running:
            raise HTTPException(409, "整理任务进行中，请等待完成后再撤销")
        try:
            result = auto_organize.undo(run)
        except organize.OrganizeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/wiki/organize?" + urlencode({"run": result["id"]}) + "#auto",
                                status_code=303)

    @app.post("/wiki/organize/block")
    def wiki_organize_block(entry: int = Form(...), run: str = Form("")) -> RedirectResponse:
        from secondbrain.wiki import auto_organize, organize

        task = tasks.get("wiki-organize")
        if task and task.running:
            raise HTTPException(409, "整理任务进行中，请等待完成后再屏蔽")
        try:
            auto_organize.block(entry)
        except organize.OrganizeError as exc:
            raise HTTPException(409, str(exc)) from exc
        query = urlencode({"run": run}) if run else ""
        return RedirectResponse(f"/wiki/organize?{query}#auto", status_code=303)

    @app.post("/wiki/organize/apply")
    async def wiki_organize_apply(request: Request) -> RedirectResponse:
        from secondbrain.wiki import organize

        form = await request.form()
        proposal_id = str(form.get("id") or "")
        selected = [str(value) for value in form.getlist("items")]
        if not selected:
            raise HTTPException(422, "请至少勾选一个主题或链接")
        task = tasks.get("wiki-organize")
        if task and task.running:
            raise HTTPException(409, "提案生成中，请等待完成后再写入")
        try:
            organize.apply(proposal_id, selected)
        except organize.OrganizeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(
            "/wiki/organize?" + urlencode({"id": proposal_id}), status_code=303
        )

    @app.post("/wiki/organize/dismiss")
    def wiki_organize_dismiss(id: str = Form(...)) -> RedirectResponse:
        from secondbrain.wiki import organize

        task = tasks.get("wiki-organize")
        if task and task.running:
            raise HTTPException(409, "提案生成中，请等待完成后再驳回")
        try:
            organize.dismiss(id)
        except organize.OrganizeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/wiki/organize?" + urlencode({"id": id}), status_code=303)

    @app.post("/wiki/organize/delete")
    def wiki_organize_delete(id: str = Form(...)) -> RedirectResponse:
        from secondbrain.wiki import organize

        try:
            organize.delete_proposal(id)
        except organize.OrganizeError as exc:
            raise HTTPException(404, str(exc)) from exc
        return RedirectResponse("/wiki/organize", status_code=303)

    @app.get("/wiki/graph.json")
    def wiki_graph_json(drafts: bool = False, day: date | None = None) -> JSONResponse:
        wiki = _wiki()
        graph = _graph_data(wiki, include_drafts=drafts)
        if day:
            ids = {row["id"] for row in _review_rows(day, 1)}
            material_pages = {
                page.slug for item_id in ids if (page := _review_material_page(wiki, item_id))
            }
            for node in graph["nodes"]:
                if node["id"] in material_pages:
                    node["review_role"] = "material"
                elif (wiki.pages[node["id"]].is_visible and node["type"] in {"concept", "entity"}
                      and ids.intersection(node["sources"])):
                    node["review_role"] = "evidence"
        return JSONResponse(graph)

    @app.get("/wiki/map", response_class=HTMLResponse)
    def wiki_map(request: Request) -> HTMLResponse:
        wiki = _wiki()
        with _conn() as conn:
            atlas = build_atlas(wiki, _reading_states(conn))
        return templates.TemplateResponse(request, "wiki_map.html", {"atlas": atlas})

    @app.get("/wiki/graph", response_class=HTMLResponse)
    def wiki_graph(request: Request, day: date | None = None) -> HTMLResponse:
        wiki = _wiki()
        include_drafts = request.query_params.get("drafts") == "1"
        graph = _graph_data(wiki, include_drafts=include_drafts)
        types = sorted({node["type"] for node in graph["nodes"]})
        topics = sorted(
            ((node["id"], node["label"]) for node in graph["nodes"] if node["type"] == "topic"),
            key=lambda item: item[1].casefold(),
        )
        return templates.TemplateResponse(
            request, "wiki_graph.html",
            {"count": len(graph["nodes"]), "types": types, "include_drafts": include_drafts,
             "review_day": day, "topics": topics,
             "selected_topic": request.query_params.get("topic", ""),
             "color_mode": "topic" if request.query_params.get("color") == "topic" else "kind"},
        )

    @app.post("/wiki/relation")
    def wiki_relation(
        source: str = Form(...), target: str = Form(...), mode: str = Form(...),
        reason: str = Form(""),
    ) -> RedirectResponse:
        from secondbrain.wiki.relations import set_relation

        wiki = _wiki()
        try:
            result = set_relation(wiki, source, target, mode, reason)
        except WikiError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse(f"/wiki/page/{result['source']}", status_code=303)

    @app.post("/wiki/reindex")
    def wiki_reindex() -> RedirectResponse:
        wiki = _wiki()
        sync_topic_members(wiki)
        wiki.rebuild_index()
        return RedirectResponse("/wiki/graph?reindexed=1", status_code=303)

    @app.post("/wiki/lint", response_class=HTMLResponse)
    def wiki_lint(request: Request) -> HTMLResponse:
        """体检（不调用 LLM）：断链、缺失页面、孤立页、缺字段、index 不一致。"""
        sections = report_sections(lint(_wiki()))
        return templates.TemplateResponse(request, "_lint.html", {"sections": sections})

    @app.get("/wiki/page/{slug:path}", response_class=HTMLResponse)
    def wiki_page(request: Request, slug: str) -> HTMLResponse:
        wiki = _wiki()
        candidates = wiki.resolve(slug)
        if len(candidates) > 1:
            return templates.TemplateResponse(
                request, "wiki_choices.html", {"name": slug, "candidates": candidates},
                status_code=409,
            )
        if not candidates:
            raise HTTPException(404, "页面不存在；可以返回知识网络按名称重新定位")
        page = candidates[0]
        connections = page_connections(wiki, page, include_drafts=not page.is_visible)
        from secondbrain.wiki.relations import relation_controls
        from secondbrain.wiki.rewrite import get_session, history, list_sessions

        sessions = list_sessions(page.slug)
        session_id = request.query_params.get("session")
        session = None
        try:
            if session_id:
                session = get_session(session_id)
                if session["slug"] != page.slug:
                    raise WikiError("会话不属于当前知识页")
            elif sessions:
                session = get_session(sessions[0]["id"])
        except WikiError as exc:
            raise HTTPException(404, str(exc)) from exc
        graph = build_graph(wiki, include_drafts=not page.is_visible)
        node = next((node for node in graph["nodes"] if node["id"] == page.slug), None)
        matrix, pending = None, []
        with _conn() as conn:
            page_kind = _page_kind(page, conn)
            source_links = _source_links(page, conn)
            if page.type == "topic" and page.is_visible:
                matrix = topic_matrix(wiki, page, graph)
                members = {member.slug for member in topic_members(wiki, page)}
                rows = db.reading_list_items(conn)
                related = _unread_related(wiki, conn, rows)
                pending = [
                    {"row": row, "related": related[row["id"]],
                     "links": _material_destinations(row["id"], row["url"], row["resource_path"])}
                    for row in rows
                    if row["id"] in related
                    and members & {item["slug"] for item in related[row["id"]]["pages"]}
                ]

        return templates.TemplateResponse(
            request,
            "wiki_page.html",
            {
                "page": page,
                "body_html": render_markdown(migrate_machine_blocks(page.body), wiki, page),
                "connections": connections,
                "page_kind": page_kind, "source_links": source_links,
                "rewrite_task": tasks.get(rewrite_kind(page.slug)),
                "rewrite_session": session, "rewrite_sessions": sessions,
                "revisions": history(page.slug),
                "relation_controls": relation_controls(wiki, page),
                "page_topics": [
                    wiki.pages[slug] for slug in (node["topics"] if node else [])
                ],
                "grouped_connections": grouped_connections(wiki, page, graph),
                "matrix": matrix, "pending": pending,
            },
        )


    return app




def _summary_points(summary: dict | None, url: str) -> dict[str, list[tuple[str, str | None]]]:
    """深度速读中方法 / 结果 / 局限各条及其时间戳链接（仅视频）。"""
    if not summary:
        return {}
    keys = ("method", "results", "limitations")
    return {k: [key_point_link(p, url) for p in summary.get(k, [])] for k in keys}


def _key_points(l2: dict | None, url: str) -> list[tuple[str, str | None]]:
    """要点及其时间戳链接（仅视频）。"""
    return [key_point_link(p, url) for p in (l2 or {}).get("key_points", [])]


def _history_dir() -> Path:
    return config.data_dir() / "profile_history"


def _normalize_newlines(text: str) -> str:
    """浏览器提交的 textarea 使用 CRLF。"""
    return text.replace("\r\n", "\n")
