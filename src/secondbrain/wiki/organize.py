"""全库关联整理（ADR 0033）：预览时分步调用模型生成一份提案并持久化，用户勾选后确认写入。

分步流程（ADR 0033「分步关联整理」「证据桥接」「去掉形状先验」）：
1. 主题划分：输入只含页面目录（slug、类别、标题、别名、摘要、来源标题、已有链接数量、主题归属）、
   已有主题与相关人工关系；不发送页面正文和个人笔记。超出字符上限时拒绝，不截断。
2. 主题内链接：每个主题一次调用，只发该主题成员目录与成员间已有链接；代码校验两端都是成员。
3. 证据桥接：代码从正文（去掉个人笔记）找跨主题的提及 / 共同来源候选，按主题对交给模型判定；
   页面与另一主题多个成员都有通过的证据时，再判定是否也归入该主题（只追加）。
4. 重复页：代码按名称生成候选对，一次调用逐对判定；候选对附去掉个人笔记的正文节选。
不预设主题数量、大小等形状；--samples N 对同一输入独立生成 N 份样本并合并，条目记录支持度。
累计费用受 run.max_cost_usd 约束：将超限时停止后续调用并把未完成部分记入提案的 skipped；
候选数、片段长度等资源上限的超出部分同样记入 skipped。

- 提案存在 data/wiki_organize/<id>.json，带生成时的 vault 指纹；写入前指纹不符则拒绝。
  查看提案不重放付费调用；提案可删除。
- 写入只追加：主题归属与已有 topics 取并集，链接写入「机器关联」并附理由；
  疑似重复页只展示，不合并。人工禁止的关联不能被绕过。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import UTC, date, datetime
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from uuid import uuid4

from secondbrain import config, db
from secondbrain.llm.base import LLMError
from secondbrain.llm.schemas import (
    OrganizeAssignments,
    OrganizeDuplicates,
    OrganizeEvidenceVerdicts,
    OrganizeMembershipVerdicts,
    OrganizePlan,
    OrganizeTopicLinks,
)
from secondbrain.llm.usage import record_call
from secondbrain.ops import OpsError, run_lock
from secondbrain.pipeline.run import PROMPTS_DIR
from secondbrain.wiki import maintenance, search
from secondbrain.wiki.graph import build_graph, link_index
from secondbrain.wiki.ingest import (
    RELATION_SECTIONS,
    _without_private_sections,
    estimate_ingest_cost,
    without_sections,
)
from secondbrain.wiki.relations import (
    filter_machine_links,
    human_relations,
    page_identity,
    relation_blocked,
    relation_context,
)
from secondbrain.wiki.store import (
    Page,
    Wiki,
    WikiError,
    _case_sensitive,
    _name_key,
    add_list_items,
    name_pattern,
    slugify_safe,
)
from secondbrain.wiki.topics import (
    create_topic,
    link_label,
    merge_topics,
    page_topics,
    rebuild_derived,
)

Echo = Callable[[str], None]
STAGE = "WIKI_ORGANIZE"
STAGES = {
    "topics": STAGE, "topic_links": "WIKI_ORGANIZE_TOPIC_LINKS",
    "bridge_evidence": "WIKI_ORGANIZE_BRIDGE_EVIDENCE", "memberships": "WIKI_ORGANIZE_MEMBERSHIP",
    "duplicates": "WIKI_ORGANIZE_DUPLICATES",
    "assign": "WIKI_ORGANIZE_ASSIGN", "batch_topics": "WIKI_ORGANIZE_BATCH_TOPICS",
    "review": "WIKI_ORGANIZE_REVIEW",
}
STAGE_TITLES = {"topics": "主题划分", "assign": "归入已有主题", "batch_topics": "新主题建议",
                "topic_links": "主题内链接",
                "bridge_evidence": "跨主题证据判定", "memberships": "双主题归属判定",
                "duplicates": "重复页判定", "review": "独立复核"}
BRIDGE_WORKERS = 4
MAX_SHARED_SOURCES = 3
MAX_EVIDENCE_PER_PAIR = 8
MAX_EVIDENCE_CANDIDATES = 150
EVIDENCE_CHARS = 200
MAX_MERGE_CANDIDATES = 40
EXCERPT_CHARS = 600
_ID = re.compile(r"[0-9a-f]{32}\Z")


class OrganizeError(WikiError):
    """可以直接展示给用户的提案、上限或并发问题。"""


class OrganizeConflict(OrganizeError):
    """预览后 vault 已变化，必须重新预览。"""


def _root() -> Path:
    return config.data_dir() / "wiki_organize"


def _path(proposal_id: str) -> Path:
    if not _ID.fullmatch(proposal_id or ""):
        raise OrganizeError("提案 ID 无效")
    return _root() / f"{proposal_id}.json"


def _save(proposal: dict) -> None:
    path = _path(proposal["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_wiki() -> Wiki:
    # 与重整相同：只读预览不迁移、不建目录。
    wiki = Wiki(config.wiki_dir(), config.raw_dir())
    wiki.reload_pages()
    return wiki


def _file_hashes(wiki: Wiki) -> dict[str, str]:
    return {
        page.path.relative_to(wiki.root).as_posix(): hashlib.sha256(
            page.path.read_bytes()
        ).hexdigest()
        for page in wiki.pages.values() if page.path is not None
    }


def fingerprint(wiki: Wiki) -> str:
    """知识页文件的指纹；index / log 是派生或追加记录，不计入。"""
    return hashlib.sha256(
        json.dumps(_file_hashes(wiki), sort_keys=True).encode("utf-8")
    ).hexdigest()


# ---------- 模型输入 ----------


def _source_titles(conn, page: Page) -> list[str]:
    ids = list(page.meta.get("sources") or [])
    if page.meta.get("material_id"):
        ids.append(page.meta["material_id"])
    titles = []
    for item_id in dict.fromkeys(ids):
        if type(item_id) is not int or conn is None:
            continue
        row = db.item_detail(conn, item_id)
        if row is not None:
            titles.append(row["title"])
    return titles


def organize_payload(wiki: Wiki, conn) -> dict:
    """只含目录信息；不含页面正文与个人笔记。每页只给已有链接的数量，不给链接明细。"""
    graph = build_graph(wiki)
    neighbors: dict[str, set[str]] = {node["id"]: set() for node in graph["nodes"]}
    for edge in graph["edges"]:
        neighbors[edge["source"]].add(edge["target"])
        neighbors[edge["target"]].add(edge["source"])
    visible = sorted(
        (page for page in wiki.pages.values() if page.is_visible), key=lambda page: page.slug
    )
    topics = [page for page in visible if page.type == "topic"]
    members: dict[str, list[str]] = {topic.slug: [] for topic in topics}
    pages = []
    for page in visible:
        if page.type == "topic":
            continue
        assigned = [topic.slug for topic in page_topics(wiki, page)]
        for slug in assigned:
            members.setdefault(slug, []).append(page.slug)
        pages.append({
            "slug": page.slug, "kind": page.kind, "title": page.title,
            "aliases": page.aliases, "summary": str(page.meta.get("summary") or ""),
            "sources": _source_titles(conn, page),
            "links": len(neighbors.get(page.slug, set()) - set(members)),
            "topics": assigned,
        })
    return {
        "pages": pages,
        "topics": [
            {"slug": topic.slug, "title": topic.title,
             "summary": str(topic.meta.get("summary") or ""), "members": members[topic.slug]}
            for topic in topics
        ],
        "human_relations": relation_context(wiki, visible),
    }


def _relation_limits(wiki: Wiki, payload: dict) -> list[dict]:
    """人工关系提示有字数上限（relation_context）；超出时记录未发送与被截断的条数。"""
    visible = [page for page in wiki.pages.values() if page.is_visible]
    identities = {page_identity(wiki, page) for page in visible}
    entries = [
        entry for page in sorted(wiki.pages.values(), key=lambda p: p.slug)
        for entry in human_relations(page)
        if page_identity(wiki, page) in identities or entry["target"] in identities
    ]
    sent = payload["human_relations"]
    result = []
    if len(sent) < len(entries):
        result.append({"stage": "topics", "key": "human_relations", "reason": (
            f"人工关系提示超过字数上限，{len(entries) - len(sent)} 条未发送给模型"
            "（禁止规则仍由代码强制）")})
    cut = sum(1 for item, entry in zip(sent, entries, strict=False)
              if len(item["reason"]) < len(str(entry.get("reason") or "")))
    if cut:
        result.append({"stage": "topics", "key": "human_relations_reason",
                       "reason": f"{cut} 条人工关系的理由过长，只发送开头"})
    return result


def organize_messages(wiki: Wiki, conn, fs, payload: dict | None = None) -> list[dict]:
    payload = payload if payload is not None else organize_payload(wiki, conn)
    user = "请为以下知识库目录划分主题，按规定格式输出 json：\n" + json.dumps(
        payload, ensure_ascii=False
    )
    limit = fs.wiki.organize_max_chars
    if len(user) > limit:
        raise OrganizeError(
            f"知识库目录约 {len(user)} 字符，超过 wiki.organize_max_chars={limit}；"
            "请在设置中提高上限后重试（不会截断目录）"
        )
    system = (PROMPTS_DIR / "wiki_organize.md").read_text(encoding="utf-8")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _context(model: str | None = None):
    """设置与后端：所有 LLM 路径共用的后端（llm.backend，可为 ChatGPT 套餐，ADR 0036 / 0038）；
    model 为本次覆盖的 ChatGPT 模型。后端不可用时报错，不切换到其他后端。"""
    from secondbrain import ops

    try:
        config.load_env()
        settings = config.load_settings()
        fs = config.pipeline_settings(settings)
        destination, fs, account = ops.llm_destination(settings, fs, model)
        # 关联整理的推理量大（reasoning token 计入 max_tokens），各阶段直接以 max_tokens_cap 起步，
        # 避免必然被截断的首轮；只影响本模块的后端实例与费用预估，不改其他功能。
        llm = fs.llm.model_copy(update={"max_tokens": {
            **fs.llm.max_tokens, "strong": max(fs.llm.max_tokens["strong"], fs.llm.max_tokens_cap),
        }})
        fs = fs.model_copy(update={"llm": llm})
        backend = ops.llm_backend_for(destination, settings, fs, account, override=bool(model))
    except (config.ConfigError, LLMError, OpsError, OSError, ValueError) as exc:
        raise OrganizeError(f"模型后端或设置不可用：{exc}") from exc
    return fs, backend


def _plan(backend) -> bool:
    """ChatGPT 套餐：不按 token 计价，费用显示为“套餐内”，以调用数上限代替费用上限。"""
    from secondbrain.ops import PLAN_BACKEND

    return backend.name == PLAN_BACKEND


# 未指定样本数时的默认值：批次维护 3 份（ADR 0035「默认样本数」：还原测试中 1 份样本漏 6/19、
# 3 份漏 2/19），全库重整 1 份；自动模式（ADR 0037）要做多样本一致性核对，全库也用 3 份。
BATCH_SAMPLES = 3
FULL_SAMPLES = 1


def default_samples(samples: int | None, batch: bool, auto: bool = False) -> int:
    if samples is None:
        return BATCH_SAMPLES if batch or auto else FULL_SAMPLES
    return samples


def estimate(samples: int | None = None, batch: bool = False, model: str | None = None,
             auto: bool = False) -> dict:
    """不调用模型：返回页面数、输入字符与主题划分的保守费用预估；超出字符上限时抛出 OrganizeError。

    后续阶段的调用数取决于主题划分的结果，按实际数量追加，累计费用受 run.max_cost_usd 约束。
    batch=True 时预估批次维护第一步（归入已有主题）；不能运行批次维护时抛出 OrganizeError。
    samples 为 None 时取默认值（default_samples）。
    """
    samples = default_samples(samples, batch, auto)
    fs, backend = _context(model)
    wiki = load_wiki()
    conn = db.connect()
    try:
        if batch:
            payload = organize_payload(wiki, conn)
            scope = batch_scope(wiki, payload)
            messages = assign_messages(wiki, payload, scope, fs)
        else:
            messages = organize_messages(wiki, conn, fs)
    finally:
        conn.close()
    cost = estimate_ingest_cost(messages, backend.model_name("strong"), fs) * samples
    plan = _plan(backend)
    if batch:
        return {
            "pages": len(scope), "chars": len(messages[1]["content"]), "estimate": cost,
            "samples": samples, "max_cost": fs.run.max_cost_usd, "backend": backend.name,
            "model": backend.model_name("strong"), "batch": True,
            "billing": "plan" if plan else "usd", "max_calls": fs.wiki.plan_max_calls,
            "note": (
                f"以上为批次维护第一步“归入已有主题”（{samples} 份样本）的预估，输入为已有主题"
                "（标题、摘要、成员标题）与待关联页面目录，不发全库目录。之后按结果追加："
                "未归属页的新主题建议一次、含待关联页的主题各一次主题内链接、"
                "涉及待关联页的证据候选按主题对判定、双主题归属判定一次、涉及待关联页的重复判定一次"
                "（证据与重复判定会发送已去掉个人笔记的正文片段）。"
                f"累计费用受单次上限 ${fs.run.max_cost_usd} 约束。"
            ),
        }
    if auto:
        return {
            "pages": sum(1 for page in wiki.pages.values() if page.is_visible),
            "chars": len(messages[1]["content"]), "estimate": cost / samples,
            "samples": samples, "max_cost": fs.run.max_cost_usd, "backend": backend.name,
            "model": backend.model_name("strong"),
            "billing": "plan" if plan else "usd", "max_calls": fs.wiki.plan_max_calls,
            "note": (
                "以上为主题划分（1 次调用，只取主题清单：已有主题全部保留，只可新增）的预估；"
                f"之后全部非主题页对着这份清单逐页归属，{samples} 份样本"
                "（输入超过 wiki.organize_max_chars 时按页分批），再按归属结果做主题内链接、"
                "证据判定与重复判定。"
                f"累计费用受单次上限 ${fs.run.max_cost_usd} 约束。"
            ),
        }
    return {
        "pages": sum(1 for page in wiki.pages.values() if page.is_visible),
        "chars": len(messages[1]["content"]), "estimate": cost, "samples": samples,
        "max_cost": fs.run.max_cost_usd, "backend": backend.name,
        "model": backend.model_name("strong"),
        "billing": "plan" if plan else "usd", "max_calls": fs.wiki.plan_max_calls,
        "note": (
            f"以上为主题划分（{samples} 份样本）的预估；之后每份样本按结果追加："
            "主题内链接每个主题一次、"
            "有证据候选的主题对各判定一次、双主题归属候选判定一次、重复页判定一次"
            "（证据判定与双主题归属判定会发送代码找到的正文提及片段，重复判定会发送候选页面的"
            "正文开头节选，均已去掉个人笔记）。"
            f"{samples} 份样本的费用累计受单次上限 ${fs.run.max_cost_usd} 约束，"
            "将超限时停止后续调用并在提案中列出未完成部分。"
        ),
    }


# ---------- 批次维护（ADR 0035） ----------


BATCH_NO_STATE = ("尚无关联维护记录，不能确定哪些页面待关联：请先运行一次全库重整 sb wiki organize"
                  "（写入或驳回后即建立记录），或用 sb wiki organize --mark-maintained "
                  "把当前状态记为已维护")
BATCH_NO_TOPICS = ("知识库还没有主题：批次维护只把新页面归入已有主题、为剩余页面建议新主题，"
                   "请先运行一次全库重整 sb wiki organize")


def batch_scope(wiki: Wiki, payload: dict) -> dict[str, str]:
    """批次维护的范围：待关联页面及其内容哈希；不能运行时抛出 OrganizeError。"""
    state = maintenance.load_state()
    if state is None:
        raise OrganizeError(BATCH_NO_STATE)
    if not payload["topics"]:
        raise OrganizeError(BATCH_NO_TOPICS)
    hashes = maintenance.current(wiki)
    scope = {slug: hashes[slug] for slug in maintenance.pending(wiki, state)}
    if not scope:
        raise OrganizeError("没有待关联页面：上次维护之后没有新增或改动的页面")
    return scope


def _page_entry(entry: dict, wiki: Wiki) -> dict:
    page = wiki.pages[entry["slug"]]
    return {"slug": entry["slug"], "kind": entry["kind"], "title": entry["title"],
            "aliases": page.aliases, "summary": entry["summary"], "sources": entry["sources"]}


def _assign_stage_messages(wiki: Wiki, payload: dict, topics: list[dict],
                           pages: list[str]) -> list[dict]:
    """归属阶段的输入：主题清单（标题、摘要、当前成员标题；本轮新列出的候选主题没有成员）
    与待归属页目录。"""
    catalog = {entry["slug"]: entry for entry in payload["pages"]}
    titles = {slug: entry["title"] for slug, entry in catalog.items()}
    return _stage_messages("wiki_organize_assign.md", "请把以下页面归入合适的主题", {
        "topics": [{"slug": topic["slug"], "title": topic["title"], "summary": topic["summary"],
                    "members": [titles.get(slug, slug) for slug in topic.get("members") or []]}
                   for topic in topics],
        "pages": [{**_page_entry(catalog[slug], wiki), "topics": catalog[slug]["topics"]}
                  for slug in pages if slug in catalog],
    })


def assign_messages(wiki: Wiki, payload: dict, scope: dict[str, str], fs) -> list[dict]:
    """归入已有主题：发已有主题（标题、摘要、成员标题）与待关联页目录；不发全库目录。
    超出字符上限时拒绝，不截断。"""
    messages = _assign_stage_messages(wiki, payload, payload["topics"], list(scope))
    if _too_long(messages, fs):
        raise OrganizeError(
            f"待关联页面与主题目录约 {len(messages[1]['content'])} 字符，超过 "
            f"wiki.organize_max_chars={fs.wiki.organize_max_chars}；请在设置中提高上限后重试"
            "（不会截断）"
        )
    return messages


def _assignments(wiki, payload, scope, plan, sample, proposal,
                 topic_list: list[dict] | None = None) -> dict[tuple[str, str], str]:
    """一份样本中通过校验的 {(页面, 主题): 理由}。topic_list 给出时以它为主题清单
    （可含本轮新列出、尚未创建的候选主题），否则为已有主题。"""
    topics = {topic["slug"]: topic for topic in (topic_list or payload["topics"])}
    current = {entry["slug"]: set(entry["topics"]) for entry in payload["pages"]}
    result: dict[tuple[str, str], str] = {}
    for assignment in plan.assignments:
        page = _visible_page(wiki, assignment.page)
        for name in assignment.topics:
            topic = _topic_slug(wiki, name)
            item = {"page": assignment.page, "topic": name}
            reason = None
            if page is None or page.slug not in scope:
                reason = "页面不是本批待关联页"
            elif topic not in topics:
                reason = "不是已有主题" if topic_list is None else "不在主题清单中"
            elif topic in current.get(page.slug, set()):
                reason = "已归入该主题"
            elif topic in wiki.pages and relation_blocked(wiki, page, wiki.pages[topic]):
                reason = "人工禁止关联"
            if reason is not None:
                proposal["rejected"].append({"stage": "assign", "pair": [name], "sample": sample,
                                             "kind": "membership", "reason": reason,
                                             "item": item})
                continue
            result.setdefault((page.slug, topic), " ".join(assignment.reason.split()))
    return result


def _new_topics(wiki, unassigned, plan, sample, proposal, first: bool) -> dict:
    """一份样本中的新主题建议：成员只能是 unassigned 中的页面，slug 不能是已有页面或主题。"""
    plan_items = _items(plan)
    adjusted = _rename_colliding_topics(wiki, plan_items)
    if first:
        proposal["adjusted"] += adjusted
    kept = []
    for topic in plan_items["topics"]:
        slug = _topic_slug(wiki, topic["slug"])
        problem = None
        if slug is None or slug in wiki.pages:
            problem = "新主题 slug 与已有主题或页面相同（归入已有主题由上一步处理）"
        if problem is None:
            members = []
            for name in topic["members"]:
                page = _visible_page(wiki, name)
                if page is None or page.slug not in unassigned:
                    proposal["rejected"].append({
                        "stage": "batch_topics", "pair": [topic["slug"]], "sample": sample,
                        "kind": "membership", "reason": "成员不在未归属页中",
                        "item": {"page": name, "topic": topic["slug"]},
                    })
                elif page.slug not in members:
                    members.append(page.slug)
            if not members:
                problem = "没有有效成员"
            topic["members"] = members
        if problem is not None:
            proposal["rejected"].append({"stage": "batch_topics", "pair": [topic["slug"]],
                                         "sample": sample, "kind": "topic", "reason": problem,
                                         "item": {"slug": topic["slug"]}})
            continue
        topic["slug"] = slug
        kept.append(topic)
    return {**plan_items, "topics": kept}


def _assign_chunks(wiki: Wiki, payload: dict, topics: list[dict], pages: list[str], fs,
                   proposal: dict) -> list[tuple[list[str], list[dict]]]:
    """归属阶段的输入超过 wiki.organize_max_chars 时按页对半分批（不截断）；单页仍超出时
    记入 skipped。分批数记入 proposal["assign_batches"]。"""
    chunks, queue = [], [pages]
    while queue:
        group = queue.pop(0)
        messages = _assign_stage_messages(wiki, payload, topics, group)
        if not _too_long(messages, fs):
            chunks.append((group, messages))
        elif len(group) == 1:
            proposal["skipped"].append({"stage": "assign", "key": group[0],
                                        "reason": "主题清单加单页输入仍超过 "
                                                  "wiki.organize_max_chars，未调用"})
        else:
            middle = len(group) // 2
            queue[:0] = [group[:middle], group[middle:]]
    proposal.setdefault("assign_batches", []).append(len(chunks))
    return chunks


def fixed_assign(wiki, payload, topics: list[dict], pages: list[str], calls, fs, proposal,
                 samples: int, echo: Echo) -> dict:
    """自动模式（ADR 0037「13c」）：把 pages 对着固定的主题清单 topics 逐页归属，独立采样
    samples 次。支持度 = 把该页归入该主题的样本数（一页归入多个主题时逐个主题分别计），
    条目取自每批第一份成功的样本。清单里的主题不因样本而改变，所以不需要样本之间对齐主题。
    返回与全库重整相同结构的 items；没有页面被归入的主题不出现在 items 中。"""
    chunks = _assign_chunks(wiki, payload, topics, pages, fs, proposal)
    if not chunks:
        return {"summary": "", "topics": [], "links": [], "merges": []}
    echo(f"逐页归属：{len(pages)} 页 × {len(topics)} 个主题，分 {len(chunks)} 批，"
         f"{len(chunks) * samples} 次调用")
    results, failed = calls.run(
        "assign", [((index, sample), messages, OrganizeAssignments)
                   for index, (_, messages) in enumerate(chunks) for sample in range(samples)],
        workers=BRIDGE_WORKERS,
    )
    if not results:
        entry = failed[0] if failed else {"reason": "模型调用失败"}
        raise OrganizeError(f"逐页归属失败，未生成提案：{entry['reason']}")
    _skip(proposal, failed)
    votes: dict[tuple[int, int], dict] = {}
    for (index, sample), plan in sorted(results.items()):
        proposal["dropped"] += [f"逐页归属：{line}" for line in plan.dropped]
        votes[(index, sample)] = _assignments(wiki, payload, set(chunks[index][0]), plan, sample,
                                              proposal, topics)
    info = {topic["slug"]: topic for topic in topics}
    by_topic: dict[str, dict] = {}
    for index in range(len(chunks)):
        done = [sample for sample in range(samples) if (index, sample) in votes]
        if not done:
            continue
        for (page, topic), reason in votes[(index, min(done))].items():
            entry = by_topic.setdefault(topic, {
                "slug": topic, "title": info[topic]["title"], "summary": info[topic]["summary"],
                "members": [], "support": {}, "reasons": {},
                **({"new": True} if info[topic].get("new") else {}),
            })
            entry["members"].append(page)
            entry["support"][page] = sum(1 for sample in done
                                         if (page, topic) in votes[(index, sample)])
            entry["reasons"][page] = reason
    return {"summary": "", "topics": [by_topic[slug] for slug in sorted(by_topic)],
            "links": [], "merges": []}


def candidate_topics(wiki: Wiki, plan_items: dict, existing: list[dict], proposal: dict) -> list:
    """主题划分只用来产出新主题清单（slug、标题、说明）；成员不采用。与已有主题同名的条目
    就是已有主题本身，已有主题全部保留（自动模式不推翻、不改名、不拆分已有主题）。"""
    proposal["adjusted"] += _rename_colliding_topics(wiki, plan_items)
    taken = {topic["slug"] for topic in existing}
    result = []
    for topic in plan_items["topics"]:
        slug = _topic_slug(wiki, topic["slug"])
        if slug is None or slug in taken:
            continue
        taken.add(slug)
        result.append({"slug": slug, "title": topic["title"] or slug,
                       "summary": topic["summary"], "members": [], "new": True})
    return result


def _batch_topics(wiki, payload, scope, messages, calls, fs, proposal, samples, echo,
                  auto: bool = False) -> dict:
    """批次维护的主题步骤：1. 待关联页归入已有主题；2. 没有合适主题的页面（含之前遗留的
    未归属页）另行建议新主题。返回与全库重整相同结构的 items。"""
    results, failed = calls.run(
        "assign", [(sample, messages, OrganizeAssignments) for sample in range(samples)],
        workers=min(samples, BRIDGE_WORKERS),
    )
    if not results:
        entry = failed[0] if failed else {"reason": "模型调用失败"}
        raise OrganizeError(f"归入已有主题失败，未生成提案：{entry['reason']}")
    _skip(proposal, failed)
    base = min(results)
    proposal["base_sample"] = base
    votes = {}
    for sample, plan in sorted(results.items()):
        proposal["dropped"] += [f"归入已有主题：{line}" for line in plan.dropped]
        votes[sample] = _assignments(wiki, payload, scope, plan, sample, proposal)
    info = {topic["slug"]: topic for topic in payload["topics"]}
    by_topic: dict[str, dict] = {}
    for (page, topic), reason in votes[base].items():
        entry = by_topic.setdefault(topic, {
            "slug": topic, "title": info[topic]["title"], "summary": info[topic]["summary"],
            "members": [], "support": {}, "reasons": {},
        })
        entry["members"].append(page)
        entry["support"][page] = sum(1 for vote in votes.values() if (page, topic) in vote)
        entry["reasons"][page] = reason
    items = {"summary": "", "topics": [by_topic[slug] for slug in sorted(by_topic)],
             "links": [], "merges": []}
    assigned = {page for page, _ in votes[base]}
    unassigned = {entry["slug"] for entry in payload["pages"]
                  if not entry["topics"] and entry["slug"] not in assigned}
    proposal["unassigned"] = sorted(unassigned)
    if not unassigned:
        return items
    catalog = {entry["slug"]: entry for entry in payload["pages"]}
    topic_messages = _stage_messages(
        "wiki_organize_batch_topics.md", "请为以下没有合适主题的页面建议新主题", {
            "topics": [{key: topic[key] for key in ("slug", "title", "summary")}
                       for topic in payload["topics"]],
            "unassigned": [_page_entry(catalog[slug], wiki) for slug in sorted(unassigned)],
        })
    if _too_long(topic_messages, fs):
        proposal["skipped"].append({"stage": "batch_topics", "key": "unassigned",
                                    "reason": "输入超过 wiki.organize_max_chars，未调用"})
        return items
    if auto:
        # 自动模式：新主题建议只调用一次，只取主题清单；未归属页再对着这份清单逐页归属。
        echo(f"新主题建议：{len(unassigned)} 个未归属页，1 次调用（只取主题清单）")
        results, failed = calls.run("batch_topics", [(0, topic_messages, OrganizePlan)])
        _skip(proposal, failed)
        if not results:
            return items
        proposal["dropped"] += [f"新主题建议：{line}" for line in results[0].dropped]
        listed = candidate_topics(wiki, _new_topics(wiki, unassigned, results[0], 0, proposal,
                                                    True), payload["topics"], proposal)
        proposal["candidate_topics"] = listed
        if listed:
            new = fixed_assign(wiki, payload, listed, sorted(unassigned), calls, fs, proposal,
                               samples, echo)
            items["topics"] += new["topics"]
        items["summary"] = results[0].summary
        return items
    echo(f"新主题建议：{len(unassigned)} 个未归属页，{samples} 次调用")
    results, failed = calls.run(
        "batch_topics", [(sample, topic_messages, OrganizePlan) for sample in range(samples)],
        workers=min(samples, BRIDGE_WORKERS),
    )
    _skip(proposal, failed)
    if not results:
        return items
    plans = {}
    for sample, plan in sorted(results.items()):
        proposal["dropped"] += [f"新主题建议：{line}" for line in plan.dropped]
        plans[sample] = _new_topics(wiki, unassigned, plan, sample, proposal, not plans)
    first = min(plans)
    base_members = {topic["slug"]: set(topic["members"]) for topic in plans[first]["topics"]}
    support = [topic_support(base_members, {topic["slug"]: set(topic["members"])
                                            for topic in plan["topics"]})
               for plan in plans.values()]
    for topic in plans[first]["topics"]:
        topic["support"] = {member: sum(1 for vote in support
                                        if vote.get(topic["slug"], {}).get(member))
                            for member in topic["members"]}
        topic["new"] = True
        items["topics"].append(topic)
    items["summary"] = plans[first]["summary"]
    return items


# ---------- 分步调用 ----------


class _Calls:
    """按阶段执行模型调用并累计费用；将超过 run.max_cost_usd 时停止提交后续调用。

    并发调用只在线程中请求模型；费用记录与数据库写入在调用线程中完成。
    预留额度按保守预估计算（已花费 + 进行中调用的预估 + 下一次调用的预估）。
    """

    def __init__(self, backend, fs, conn, echo: Echo):
        self.backend, self.fs, self.conn, self.echo = backend, fs, conn, echo
        self.model = backend.model_name("strong")
        self.spent = 0.0
        self.stats: dict[str, dict] = {}
        self.plan = _plan(backend)
        self.calls = 0

    def run(self, stage: str, jobs: list[tuple], workers: int = 1) -> tuple[dict, list[dict]]:
        stats = self.stats.setdefault(stage, {
            "stage": stage, "title": STAGE_TITLES[stage], "calls": 0, "errors": 0,
            "cost": 0.0, "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0,
        })
        started = time.monotonic()
        results: dict = {}
        skipped: list[dict] = []
        queue = list(jobs)
        inflight: dict = {}
        limit = self.fs.run.max_cost_usd
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            while queue or inflight:
                while queue and len(inflight) < workers:
                    key, messages, schema = queue[0]
                    estimate_cost = estimate_ingest_cost(messages, self.model, self.fs)
                    reserved = sum(cost for _, cost in inflight.values())
                    cap = self.fs.wiki.plan_max_calls
                    if self.plan and self.calls + len(inflight) + 1 > cap:
                        skipped += [
                            {"stage": stage, "key": job[0],
                             "reason": f"调用数将超过 wiki.plan_max_calls={cap}（ChatGPT 套餐的"
                                       "调用上限），未调用"}
                            for job in queue
                        ]
                        queue = []
                        break
                    if self.spent + reserved + estimate_cost > limit:
                        skipped += [
                            {"stage": stage, "key": job[0],
                             "reason": f"累计费用将超过 run.max_cost_usd=${limit}，未调用"}
                            for job in queue
                        ]
                        queue = []
                        break
                    queue.pop(0)
                    future = pool.submit(self.backend.complete_json, messages, schema, "strong")
                    inflight[future] = (key, estimate_cost)
                if not inflight:
                    break
                done, _ = wait(inflight, return_when=FIRST_COMPLETED)
                for future in done:
                    key, _ = inflight.pop(future)
                    stats["calls"] += 1
                    self.calls += 1
                    try:
                        plan, usage = future.result()
                    except LLMError as exc:
                        cost = record_call(
                            self.conn, self.backend.name, STAGES[stage], exc.usage,
                            datetime.now(UTC), self.fs.pricing, self.fs.pricing_schedule,
                            error=str(exc), model=self.model,
                        )
                        stats["errors"] += 1
                        skipped.append({
                            "stage": stage, "key": key, "reason": f"模型调用失败：{exc}",
                            "completion_tokens": exc.usage.completion_tokens if exc.usage else 0,
                            "cost": cost,
                        })
                    else:
                        cost = record_call(
                            self.conn, self.backend.name, STAGES[stage], usage,
                            datetime.now(UTC), self.fs.pricing, self.fs.pricing_schedule,
                        )
                        stats["prompt_tokens"] += usage.prompt_tokens
                        stats["completion_tokens"] += usage.completion_tokens
                        results[key] = plan
                    self.conn.commit()
                    self.spent += cost
                    stats["cost"] += cost
        stats["seconds"] = round(stats["seconds"] + time.monotonic() - started, 2)
        return results, skipped


def _visible_page(wiki: Wiki, name: str) -> Page | None:
    """唯一解析到的可见非主题页。"""
    page = wiki.pages.get(name)
    if page is None:
        matches = wiki.resolve(name)
        page = matches[0] if len(matches) == 1 else None
    return page if page is not None and page.is_visible and page.type != "topic" else None


def _topic_slug(wiki: Wiki, name: str) -> str | None:
    """已有可见主题页的 slug，或可新建的主题 slug；被非主题页占用或不可见时返回 None。"""
    slug = slugify_safe(name)
    page = wiki.pages.get(slug) if slug else None
    if page is None:
        matches = wiki.resolve(name)
        page = matches[0] if len(matches) == 1 else None
    if page is not None:
        return page.slug if page.type == "topic" and page.is_visible else None
    return slug or None


def _member_slugs(wiki: Wiki, names: list[str]) -> list[str]:
    result = []
    for name in names:
        page = _visible_page(wiki, name)
        if page is not None and page.slug not in result:
            result.append(page.slug)
    return result


def _catalog_entry(entry: dict) -> dict:
    return {key: entry[key] for key in ("slug", "kind", "title", "summary", "sources")}


def _stage_messages(prompt: str, instruction: str, payload: dict) -> list[dict]:
    system = (PROMPTS_DIR / prompt).read_text(encoding="utf-8")
    user = instruction + "，按规定格式输出 json：\n" + json.dumps(payload, ensure_ascii=False)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _too_long(messages: list[dict], fs) -> bool:
    return len(messages[1]["content"]) > fs.wiki.organize_max_chars


def _rename_colliding_topics(wiki: Wiki, items: dict) -> list[dict]:
    """新主题 slug 被已有非主题页占用时改名（加 -topic 后缀），否则写入时整条主题会被跳过。"""
    adjusted = []
    taken = {slugify_safe(item["slug"]) for item in items["topics"]}
    for item in items["topics"]:
        slug = slugify_safe(item["slug"])
        page = wiki.pages.get(slug) if slug else None
        if page is None or page.type == "topic":
            continue
        candidate, number = f"{slug}-topic", 2
        while candidate in wiki.pages or candidate in taken:
            candidate, number = f"{slug}-topic-{number}", number + 1
        taken.add(candidate)
        adjusted.append({"stage": "topics", "item": item["slug"],
                         "reason": f"主题 slug 与已有页面《{page.title}》冲突，改为 {candidate}"})
        item["slug"] = candidate
    return adjusted


def _memberships(wiki: Wiki, payload: dict, items: dict) -> tuple[dict, dict]:
    """当前归属与提案主题条目合并后的成员表，以及主题的标题与摘要。"""
    members = {topic["slug"]: set(topic["members"]) for topic in payload["topics"]}
    info = {topic["slug"]: {"slug": topic["slug"], "title": topic["title"],
                            "summary": topic["summary"]} for topic in payload["topics"]}
    for item in items["topics"]:
        slug = _topic_slug(wiki, item["slug"])
        if slug is None:
            continue
        members.setdefault(slug, set()).update(_member_slugs(wiki, item["members"]))
        info.setdefault(slug, {"slug": slug, "title": item["title"] or slug,
                               "summary": item["summary"]})
    return members, info


def _link_keys(wiki: Wiki, items: dict) -> set[frozenset]:
    keys = {
        frozenset((slug, target.slug))
        for slug, links in link_index(wiki).items() for target in links["outgoing"]
    }
    for link in items["links"]:
        source, target = _visible_page(wiki, link["source"]), _visible_page(wiki, link["target"])
        if source is not None and target is not None:
            keys.add(frozenset((source.slug, target.slug)))
    return keys


def _key(key):
    """skipped 等记录里的键转为 JSON 友好的形式（tuple → list）。"""
    return [_key(part) for part in key] if isinstance(key, tuple) else key


def _skip(proposal: dict, entries: list[dict]) -> None:
    proposal["skipped"] += [{**entry, "key": _key(entry["key"])} for entry in entries]


class _Links:
    """多份样本的链接合并：同一页面对只保留一条，记录来源阶段与出现在哪些样本中。"""

    def __init__(self, wiki: Wiki, items: dict):
        self.items = items
        self.vault = {
            frozenset((slug, target.slug))
            for slug, links in link_index(wiki).items() for target in links["outgoing"]
        }
        self.by_key = {frozenset((link["source"], link["target"])): link
                       for link in items["links"]}

    def add(self, sample: int, source: str, target: str, reason: str, stage: str,
            **extra) -> str | None:
        """加入一条已通过其他校验的链接；返回拒绝原因或 None。"""
        key = frozenset((source, target))
        if key in self.vault:
            return "已有链接或与本提案其他链接重复"
        link = self.by_key.get(key)
        if link is None:
            link = {"source": source, "target": target, "reason": " ".join(reason.split()),
                    "stage": stage, "origins": [stage], "samples": [], **extra}
            self.by_key[key] = link
            self.items["links"].append(link)
        elif stage not in link["origins"]:
            link["origins"].append(stage)
            if stage == "bridge_evidence":  # 证据版理由优先
                link.update(reason=" ".join(reason.split()), stage=stage, **extra)
        elif sample in link["samples"]:
            return "已有链接或与本提案其他链接重复"
        if sample not in link["samples"]:
            link["samples"].append(sample)
        return None


def _topic_links(wiki, payload, items, catalog, calls, fs, proposal, links, samples,
                 focus: set[str] | None = None) -> None:
    """主题内链接：每个主题（至少 2 个成员才有页面对）每份样本一次调用；
    代码校验两端都是该主题成员。focus 给出时（批次维护）只处理含 focus 成员的主题，
    只要至少一端在 focus 中的链接。"""
    members, info = _memberships(wiki, payload, items)
    index = link_index(wiki)
    jobs = []
    for topic in sorted(members):
        group = sorted(members[topic])
        if len(group) < 2 or (focus is not None and not focus & set(group)):
            continue
        inside = set(group)
        existing_pairs = sorted({
            tuple(sorted((slug, target.slug)))
            for slug in group for target in index.get(slug, {}).get("outgoing", [])
            if target.slug in inside and target.slug != slug
            and (focus is None or {slug, target.slug} & focus)
        })
        stage_payload = {
            "topic": info[topic], "members": [_catalog_entry(catalog[slug]) for slug in group],
            "links": [list(pair) for pair in existing_pairs],
        }
        if focus is not None:
            stage_payload["focus"] = sorted(focus & inside)
        messages = _stage_messages(
            "wiki_organize_topic_links.md",
            f"请找出主题「{info[topic]['title']}」成员之间缺失的直接关联", stage_payload,
        )
        if _too_long(messages, fs):
            proposal["skipped"].append({"stage": "topic_links", "key": topic,
                                        "reason": "输入超过 wiki.organize_max_chars，未调用"})
            continue
        jobs += [((sample, topic), messages, OrganizeTopicLinks) for sample in range(samples)]
    if not jobs:
        return
    calls.echo(f"主题内链接：{len(jobs)} 次调用（并发 {BRIDGE_WORKERS}）")
    results, skipped = calls.run("topic_links", jobs, workers=BRIDGE_WORKERS)
    _skip(proposal, skipped)
    for (sample, topic), plan in sorted(results.items()):
        proposal["dropped"] += [f"主题内链接 {topic}：{line}" for line in plan.dropped]
        for link in plan.links:
            item = link.model_dump()
            source, target = _visible_page(wiki, link.source), _visible_page(wiki, link.target)
            reason = None
            if source is None or target is None:
                reason = "页面不存在、有歧义或不可见"
            elif source.slug == target.slug or not {source.slug, target.slug} <= members[topic]:
                reason = "两端不都是该主题成员"
            elif focus is not None and not {source.slug, target.slug} & focus:
                reason = "两端都不是本批待关联页"
            elif relation_blocked(wiki, source, target):
                reason = "人工禁止关联"
            else:
                reason = links.add(sample, source.slug, target.slug, link.reason, "topic_links")
            if reason is not None:
                proposal["rejected"].append({"stage": "topic_links", "pair": [topic],
                                             "sample": sample, "kind": "link",
                                             "reason": reason, "item": item})


def _mention_names(page: Page) -> set[str]:
    """用于正文提及匹配的名称：标题、别名及其括号内外部分；至少 3 个字符。

    全小写的单个英文单词（如别名 lease、chunk、pod）是普通名词，太通用，不作为提及证据。
    别名括号内多是限定词（如 `chunk（GFS）` 的 GFS），不单独作为名称；标题括号内的内容照旧使用。
    """
    names = set()
    for index, text in enumerate((page.title, *page.aliases)):
        if not isinstance(text, str):
            continue
        inner = _PAREN.findall(text) if index == 0 else []
        for part in (text, _PAREN.sub(" ", text), *inner):
            if re.fullmatch(r"[a-z]+", part.strip()):
                continue
            name = _name_key(part)
            if len(name) >= 3:
                names.add(name)
    return names


def _sensitive_names(page: Page) -> dict[str, str]:
    """提及名称中按原样大小写匹配的写法（缩写与驼峰，规则同 `store._case_sensitive`）：
    {折叠后的名称: 原写法}。例如 ZeRO 不命中 zero-copy，TAO 不命中 Y. Tao。"""
    result = {}
    for index, text in enumerate((page.title, *page.aliases)):
        if not isinstance(text, str):
            continue
        inner = _PAREN.findall(text) if index == 0 else []
        for part in (text, _PAREN.sub(" ", text), *inner):
            raw = unicodedata.normalize("NFC", part).strip()
            if _case_sensitive(raw):
                result.setdefault(_name_key(raw), raw)
    return result


def _mention_text(page: Page) -> str:
    """去掉个人笔记、关系陈述类小节（RELATION_SECTIONS，任意层级）、主题成员块与一级标题后的
    正文（NFC）。关系陈述是对关联的说明，不能当作新关联的提及证据或依据原文。"""
    body = without_sections(_without_private_sections(page.body), RELATION_SECTIONS)
    body = re.sub(r"(?s)<!-- topic-members:start -->.*?<!-- topic-members:end -->", "", body)
    body = re.sub(r"(?m)^# .*\n?", "", body, count=1)
    body = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", body)  # 片段里只留链接显示文字
    body = re.sub(r"\[\[([^\]]*)\]\]", r"\1", body)
    return unicodedata.normalize("NFC", body)


_SENTENCE_END = re.compile(r"[。！？!?\n]|\.(?=\s)")


def _snippet(text: str, start: int, end: int) -> tuple[str, bool]:
    """提及所在的句子；句子过长时取提及前后约 EVIDENCE_CHARS/2 个字符，截断的一端标 …。"""
    half = EVIDENCE_CHARS // 2
    left = max(0, start - half)
    head_cut = left > 0
    for match in _SENTENCE_END.finditer(text, left, start):
        left, head_cut = match.end(), False
    right = min(len(text), end + half)
    tail_cut = right < len(text)
    match = _SENTENCE_END.search(text, end, right)
    if match:
        right, tail_cut = match.end(), False
    snippet = " ".join(text[left:right].split()).lstrip("-*#> ").strip()
    return ("…" if head_cut else "") + snippet + ("…" if tail_cut else ""), head_cut or tail_cut


def _find_mention(text: str, folded: str, names: set[str],
                  sensitive: dict[str, str] | None = None) -> tuple[str, bool] | None:
    """text 中第一次出现 names 之一处的句子片段与是否截断（优先较长的名称）。
    sensitive 中的名称按原写法区分大小写在 text 中匹配。"""
    for name in sorted(names, key=lambda n: (-len(n), n)):
        if name not in folded:
            continue
        if sensitive and name in sensitive:
            match = name_pattern(sensitive[name]).search(text)
            if match:
                return _snippet(text, match.start(), match.end())
            continue
        match = name_pattern(name).search(folded)
        if match and len(folded) == len(text):
            return _snippet(text, match.start(), match.end())
        if match:
            return _snippet(folded, match.start(), match.end())
    return None


def _page_sources(page: Page) -> set[int]:
    ids = set(item for item in page.meta.get("sources") or [] if type(item) is int)
    if type(page.meta.get("material_id")) is int:
        ids.add(page.meta["material_id"])
    return ids


def bridge_candidates(
    wiki: Wiki, members: dict[str, set[str]], existing: set[frozenset] | None = None,
    source_title: Callable[[int], str | None] | None = None,
    per_pair: int = MAX_EVIDENCE_PER_PAIR, limit: int = MAX_EVIDENCE_CANDIDATES,
    focus: set[str] | None = None,
    search_hits: Callable[[Page], list[tuple[str, str]]] | None = None,
) -> tuple[list[dict], list[dict], dict]:
    """代码找出有文本证据的跨主题页面对（不调用模型）。

    页面对须分属不同主题（主题集合不相交）、当前没有直接链接、未被人工禁止关联。
    证据：一方正文（已去个人笔记）提到另一方的标题或别名（名称至少 3 个字符，ASCII 名称按词边界），
    或两页引用同一份来源且至少一方是概念 / 实体页。
    强度：互相提及 > 单向提及 > 检索命中 > 仅共同来源。
    每对主题最多 per_pair 个，总数最多 limit 个；超出的返回在 overflow 中。

    focus 给出时（批次维护）只看至少一端在 focus 中的页面对；search_hits(page) 返回
    [(命中页 slug, 证据文字)]，作为 focus 页的检索命中证据（ADR 0035）。

    返回 (candidates, overflow, counts)：counts 为 {(主题a, 主题b): 候选总数}，含 0 候选的主题对
    （批次维护时只含涉及 focus 页所在主题的主题对）。
    """
    existing = existing or set()
    topics_of: dict[str, set[str]] = {}
    for topic, slugs in members.items():
        for slug in slugs:
            topics_of.setdefault(slug, set()).add(topic)
    pages = sorted(
        (wiki.pages[slug] for slug in topics_of
         if slug in wiki.pages and wiki.pages[slug].is_visible
         and wiki.pages[slug].type != "topic"),
        key=lambda page: page.slug,
    )
    texts = {page.slug: _mention_text(page) for page in pages}
    folded = {slug: text.casefold() for slug, text in texts.items()}
    names = {page.slug: _mention_names(page) for page in pages}
    sensitive = {page.slug: _sensitive_names(page) for page in pages}
    sources = {page.slug: _page_sources(page) for page in pages}
    if focus is None:
        pairs = combinations(pages, 2)
    else:
        by_slug = {page.slug: page for page in pages}
        keys = {frozenset((slug, other.slug)) for slug in focus & set(by_slug)
                for other in pages if other.slug != slug}
        pairs = sorted((tuple(sorted((by_slug[s] for s in key), key=lambda p: p.slug))
                        for key in keys), key=lambda pair: (pair[0].slug, pair[1].slug))
    searched: dict[frozenset, dict] = {}
    for slug in sorted(focus or ()) if search_hits is not None else ():
        if slug not in texts:
            continue
        for other, text in search_hits(wiki.pages[slug]):
            if other in texts and other != slug:
                searched.setdefault(frozenset((slug, other)),
                                    {"type": "search", "from": other, "text": text})
    by_pair: dict[tuple[str, str], list[dict]] = {}
    for a, b in pairs:
        if topics_of[a.slug] & topics_of[b.slug]:
            continue
        if frozenset((a.slug, b.slug)) in existing or relation_blocked(wiki, a, b):
            continue
        evidence = []
        a_mentions_b = _find_mention(texts[a.slug], folded[a.slug], names[b.slug],
                                     sensitive[b.slug])
        b_mentions_a = _find_mention(texts[b.slug], folded[b.slug], names[a.slug],
                                     sensitive[a.slug])
        mutual = bool(a_mentions_b and b_mentions_a)
        for source, found in ((a.slug, a_mentions_b), (b.slug, b_mentions_a)):
            if found:
                entry = {"type": "mutual_mention" if mutual else "mention",
                         "from": source, "text": found[0]}
                if found[1]:
                    entry["truncated"] = True
                evidence.append(entry)
        hit = searched.get(frozenset((a.slug, b.slug)))
        if hit is not None and not (a_mentions_b or b_mentions_a):
            evidence.append(dict(hit))
        shared = sources[a.slug] & sources[b.slug]
        if shared and "concept" not in (a.kind, b.kind) and "entity" not in (a.kind, b.kind):
            shared = set()
        for item_id in sorted(shared)[:MAX_SHARED_SOURCES]:
            title = source_title(item_id) if source_title else None
            evidence.append({"type": "shared_source", "text": title or f"来源 #{item_id}"})
        if not evidence:
            continue
        extra = {"sources_omitted": len(shared) - MAX_SHARED_SOURCES} if (
            len(shared) > MAX_SHARED_SOURCES) else {}
        strength = (3.0 if mutual else 2.0 if (a_mentions_b or b_mentions_a)
                    else 1.5 if hit is not None else 1.0)
        if shared and strength > 1:
            strength += 0.5
        pair = tuple(sorted((min(topics_of[a.slug]), min(topics_of[b.slug]))))
        by_pair.setdefault(pair, []).append({
            "a": a.slug, "b": b.slug, "topics": list(pair), "strength": strength,
            "kind": "mutual_mention" if mutual else evidence[0]["type"], "evidence": evidence,
            **extra,
        })
    topics = sorted(slug for slug in members if members[slug])
    focus_topics = None if focus is None else set().union(
        *(topics_of.get(slug, set()) for slug in focus))
    counts = {pair: len(by_pair.get(pair, [])) for pair in combinations(topics, 2)
              if focus_topics is None or set(pair) & focus_topics}
    kept, overflow = [], []
    for pair in sorted(by_pair):
        ranked = sorted(by_pair[pair], key=lambda c: (-c["strength"], c["a"], c["b"]))
        kept += ranked[:per_pair]
        overflow += [{**c, "reason": f"超过每对主题候选上限 {per_pair}"}
                     for c in ranked[per_pair:]]
    kept.sort(key=lambda c: (-c["strength"], c["topics"], c["a"], c["b"]))
    overflow += [{**c, "reason": f"超过候选总数上限 {limit}"} for c in kept[limit:]]
    kept = sorted(kept[:limit], key=lambda c: (c["topics"], -c["strength"], c["a"], c["b"]))
    for index, candidate in enumerate(kept):
        candidate["id"] = f"e{index}"
    return kept, overflow, counts


def _side(wiki: Wiki, slug: str) -> dict:
    page = wiki.pages[slug]
    return {"slug": slug, "kind": page.kind, "title": page.title,
            "summary": str(page.meta.get("summary") or "")}


def _evidence_jobs(wiki, candidates, info, fs, proposal) -> list[tuple]:
    """每对主题一次判定调用；输入超长时从强度最低的候选开始去掉。"""
    grouped: dict[tuple, list[dict]] = {}
    for candidate in candidates:
        grouped.setdefault(tuple(candidate["topics"]), []).append(candidate)
    jobs = []
    for pair, group in grouped.items():
        group = sorted(group, key=lambda c: -c["strength"])
        while group:
            messages = _stage_messages(
                "wiki_organize_evidence.md",
                f"请逐对判断主题「{info[pair[0]]['title']}」与「{info[pair[1]]['title']}」"
                "之间的候选是否值得建立链接",
                {"topic_a": info[pair[0]], "topic_b": info[pair[1]], "candidates": [
                    {"id": c["id"], "a": _side(wiki, c["a"]), "b": _side(wiki, c["b"]),
                     "evidence": [{"type": e["type"], "text": e["text"]} for e in c["evidence"]]}
                    for c in group
                ]},
            )
            if not _too_long(messages, fs):
                break
            dropped = group.pop()
            proposal["skipped"].append({"stage": "bridge_evidence", "key": dropped["id"],
                                        "reason": "输入超过 wiki.organize_max_chars，候选未发送"})
        if group:
            jobs.append((pair, messages, OrganizeEvidenceVerdicts))
    return jobs


def _search_hits(wiki: Wiki) -> Callable[[Page], list[tuple[str, str]]]:
    """批次维护的检索证据：以页面标题与别名为检索词（短语匹配）查全文索引，
    返回命中的其他页面及证据文字（“命中页标题：命中片段或其摘要”）。"""

    def hits(page: Page) -> list[tuple[str, str]]:
        terms = [name for name in (page.title, *page.aliases) if isinstance(name, str)]
        result = []
        for slug, _ in search.direct_hits(wiki, terms):
            other = wiki.pages[slug]
            if slug == page.slug or not other.is_visible or other.type == "topic":
                continue
            text = search.snippet(other, terms) or str(other.meta.get("summary") or "")
            result.append((slug, f"{other.title}：{text}"))
        return result

    return hits


def _bridges(wiki, payload, items, calls, fs, proposal, links, samples, conn=None,
             focus: set[str] | None = None) -> None:
    """证据桥接：代码找有正文证据的跨主题页面对，有候选的主题对每份样本各判定一次；
    之后按通过的证据找双主题归属候选，再判定一次。focus 给出时只看涉及 focus 页的页面对，
    并加入 focus 页的检索命中证据。"""
    members, info = _memberships(wiki, payload, items)

    def source_title(item_id: int) -> str | None:
        row = db.item_detail(conn, item_id) if conn is not None else None
        return row["title"] if row is not None else None

    candidates, overflow, counts = bridge_candidates(
        wiki, members, links.vault, source_title, focus=focus,
        search_hits=_search_hits(wiki) if focus is not None else None,
    )
    for candidate in candidates:
        candidate.update(verdict=None, reason="", votes=[None] * samples,
                         reasons=[""] * samples)
    proposal["bridge_candidates"] = candidates
    proposal["evidence_pairs"] = [
        {"pair": list(pair), "candidates": count} for pair, count in counts.items()
    ]
    proposal["skipped"] += [
        {"stage": "bridge_evidence", "key": [c["a"], c["b"]], "reason": c["reason"]}
        for c in overflow
    ]
    truncated = sum(1 for c in candidates for e in c["evidence"] if e.get("truncated"))
    if truncated:
        proposal["skipped"].append({
            "stage": "bridge_evidence", "key": "snippet",
            "reason": f"{truncated} 条提及片段所在句子过长，只取提及前后约 "
                      f"{EVIDENCE_CHARS // 2} 字（片段两端标 …）",
        })
    omitted = sum(c.get("sources_omitted", 0) for c in candidates)
    if omitted:
        proposal["skipped"].append({
            "stage": "bridge_evidence", "key": "shared_source",
            "reason": f"{omitted} 份共同来源未列入证据（每对页面最多列 {MAX_SHARED_SOURCES} 份）",
        })
    jobs = [((sample, pair), messages, schema)
            for pair, messages, schema in _evidence_jobs(wiki, candidates, info, fs, proposal)
            for sample in range(samples)]
    if not jobs:
        return
    calls.echo(f"证据判定：{len(candidates)} 个候选，{len(jobs)} 次调用（并发 {BRIDGE_WORKERS}）")
    verdicts, skipped = calls.run("bridge_evidence", jobs, workers=BRIDGE_WORKERS)
    _skip(proposal, skipped)
    approved: dict[int, list[dict]] = {}
    for (sample, pair), plan in sorted(verdicts.items()):
        proposal["dropped"] += [f"证据判定 {pair[0]} × {pair[1]}：{line}" for line in plan.dropped]
        answers = {verdict.id: verdict for verdict in plan.verdicts}
        for candidate in candidates:
            verdict = answers.get(candidate["id"]) if tuple(candidate["topics"]) == pair else None
            if verdict is None:
                continue
            reason = " ".join(verdict.reason.split())
            candidate["votes"][sample] = verdict.link
            candidate["reasons"][sample] = reason
            if not verdict.link:
                continue
            problem = links.add(sample, candidate["a"], candidate["b"], reason,
                                "bridge_evidence", evidence=candidate["evidence"])
            if problem is not None:
                proposal["rejected"].append({
                    "stage": "bridge_evidence", "pair": list(pair), "sample": sample,
                    "kind": "link", "reason": problem,
                    "item": {"source": candidate["a"], "target": candidate["b"]},
                })
                continue
            approved.setdefault(sample, []).append({**candidate, "reason": reason})
    for candidate in candidates:
        judged = [vote for vote in candidate["votes"] if vote is not None]
        candidate["verdict"] = any(judged) if judged else None
        candidate["support"] = sum(1 for vote in judged if vote)
        chosen = [r for vote, r in zip(candidate["votes"], candidate["reasons"], strict=True)
                  if vote is candidate["verdict"]]
        candidate["reason"] = chosen[0] if chosen else ""
    _memberships_from_evidence(wiki, items, members, info, approved, calls, fs, proposal,
                               samples)


def membership_candidates(members: dict[str, set[str]], approved: list[dict]) -> list[dict]:
    """通过判定的证据桥接中，页面 P 与主题 B 的至少 2 个不同成员相连、且 P 不属于 B 时，
    P 成为“也归入 B”的候选（纯函数）。"""
    topics_of: dict[str, set[str]] = {}
    for topic, slugs in members.items():
        for slug in slugs:
            topics_of.setdefault(slug, set()).add(topic)
    found: dict[tuple[str, str], list[dict]] = {}
    for candidate in approved:
        for page, other in ((candidate["a"], candidate["b"]), (candidate["b"], candidate["a"])):
            for topic in topics_of.get(other, set()) - topics_of.get(page, set()):
                found.setdefault((page, topic), []).append({
                    "member": other, "reason": candidate["reason"],
                    "evidence": [e["text"] for e in candidate["evidence"]],
                })
    result = []
    for (page, topic), evidence in sorted(found.items()):
        if len({item["member"] for item in evidence}) >= 2:
            result.append({"page": page, "topic": topic,
                           "from_topics": sorted(topics_of.get(page, set())),
                           "evidence": evidence})
    return result


def _memberships_from_evidence(wiki, items, members, info, approved, calls, fs, proposal,
                               samples) -> None:
    """双主题归属候选逐份样本交给模型判定；通过的追加到对应主题条目（只追加）。"""
    found: dict[tuple[str, str], dict] = {}
    jobs = []
    for sample in range(samples):
        current = membership_candidates(members, approved.get(sample, []))
        for candidate in current:
            key = (candidate["page"], candidate["topic"])
            entry = found.setdefault(key, {
                "id": f"b{len(found)}", "page": candidate["page"], "topic": candidate["topic"],
                "from_topics": candidate["from_topics"], "evidence": [],
                "votes": [None] * samples, "reasons": [""] * samples,
            })
            known = {item["member"] for item in entry["evidence"]}
            entry["evidence"] += [item for item in candidate["evidence"]
                                  if item["member"] not in known]
        if not current:
            continue
        payload = {"candidates": [
            {"id": found[(c["page"], c["topic"])]["id"], "page": _side(wiki, c["page"]),
             "page_topics": [info[t] for t in c["from_topics"]], "topic": info[c["topic"]],
             "links": [{"member": _side(wiki, e["member"]), "reason": e["reason"],
                        "evidence": e["evidence"]} for e in c["evidence"]]}
            for c in current
        ]}
        messages = _stage_messages("wiki_organize_membership.md",
                                   "请逐项判断以下页面是否也应归入对应主题", payload)
        if _too_long(messages, fs):
            proposal["skipped"].append({"stage": "memberships", "key": sample,
                                        "reason": "输入超过 wiki.organize_max_chars，未调用"})
            continue
        jobs.append((sample, messages, OrganizeMembershipVerdicts))
    proposal["membership_candidates"] = list(found.values())
    if not jobs:
        return
    calls.echo(f"双主题归属：{len(found)} 个候选，{len(jobs)} 次调用")
    results, skipped = calls.run("memberships", jobs, workers=BRIDGE_WORKERS)
    _skip(proposal, skipped)
    by_id = {entry["id"]: entry for entry in found.values()}
    for sample, plan in sorted(results.items()):
        proposal["dropped"] += [f"双主题归属：{line}" for line in plan.dropped]
        for verdict in plan.verdicts:
            entry = by_id.get(verdict.id)
            if entry is None:
                continue
            entry["votes"][sample] = verdict.member
            entry["reasons"][sample] = " ".join(verdict.reason.split())
    by_topic = {_topic_slug(wiki, item["slug"]): item for item in items["topics"]}
    for entry in found.values():
        judged = [vote for vote in entry["votes"] if vote is not None]
        entry["verdict"] = any(judged) if judged else None
        entry["support"] = sum(1 for vote in judged if vote)
        chosen = [r for vote, r in zip(entry["votes"], entry["reasons"], strict=True)
                  if vote is entry["verdict"]]
        entry["reason"] = chosen[0] if chosen else ""
        if not entry["verdict"]:
            continue
        page, topic = wiki.pages[entry["page"]], entry["topic"]
        topic_page = wiki.pages.get(topic)
        if topic_page is not None and relation_blocked(wiki, page, topic_page):
            proposal["rejected"].append({"stage": "memberships", "pair": [topic],
                                         "kind": "membership", "reason": "人工禁止关联",
                                         "item": {"page": page.slug, "topic": topic}})
            continue
        target = by_topic.get(topic)
        if target is None:
            target = {"slug": topic, "title": info[topic]["title"],
                      "summary": info[topic]["summary"], "members": []}
            items["topics"].append(target)
            by_topic[topic] = target
        if page.slug not in target["members"]:
            target["members"].append(page.slug)
            target.setdefault("bridged", []).append(page.slug)
            target.setdefault("support", {})[page.slug] = entry["support"]


_PAREN = re.compile(r"[（(]([^）)]*)[）)]")


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def _tokens(text: str) -> set[str]:
    return set(re.findall(
        r"[a-z0-9]+|[一-鿿]", unicodedata.normalize("NFKC", text).casefold()
    ))


def _names(page: Page) -> set[str]:
    names = set()
    for text in (page.title, *page.aliases):
        for part in (_PAREN.sub(" ", text), *_PAREN.findall(text)):
            name = _norm(part)
            if len(name) >= 3:
                names.add(name)
    return names


def _group(page: Page) -> str:
    return "knowledge" if page.kind in {"concept", "entity"} else "material"


def duplicate_candidates(
    wiki: Wiki, members: dict[str, set[str]] | None = None,
    limit: int | None = MAX_MERGE_CANDIDATES, focus: set[str] | None = None,
) -> list[dict]:
    """按名称生成疑似重复候选对（同为资料或同为概念 / 实体），按得分降序取前 limit 个。

    依据：互为别名或同名、一方名称是另一方前缀、名称相似度、标题词重合、同主题且相近。
    focus 给出时（批次维护）只看至少一端在 focus 中的页面对。
    """
    pages = sorted(
        (page for page in wiki.pages.values() if page.is_visible and page.type != "topic"),
        key=lambda page: page.slug,
    )
    topics: dict[str, set[str]] = {}
    for topic, slugs in (members or {}).items():
        for slug in slugs:
            topics.setdefault(slug, set()).add(topic)
    names = {page.slug: _names(page) for page in pages}
    titles = {page.slug: _norm(_PAREN.sub(" ", page.title)) for page in pages}
    tokens = {page.slug: _tokens(page.title) for page in pages}
    candidates = []
    for a, b in combinations(pages, 2):
        if _group(a) != _group(b) or (focus is not None and not {a.slug, b.slug} & focus):
            continue
        signals = []
        score = 0.0
        if names[a.slug] & names[b.slug]:
            signals.append("同名或互为别名")
            score = 1.0
        short, long = sorted((titles[a.slug], titles[b.slug]), key=len)
        if len(short) >= 4 and short != long and long.startswith(short):
            signals.append("名称前缀")
            score = max(score, 0.9)
        ratio = max(
            (SequenceMatcher(None, x, y).ratio() for x in names[a.slug] for y in names[b.slug]),
            default=0.0,
        )
        union = tokens[a.slug] | tokens[b.slug]
        jaccard = len(tokens[a.slug] & tokens[b.slug]) / len(union) if union else 0.0
        if ratio >= 0.8:
            signals.append(f"名称相似 {ratio:.2f}")
        if jaccard >= 0.5:
            signals.append(f"标题词重合 {jaccard:.2f}")
        shared = topics.get(a.slug, set()) & topics.get(b.slug, set())
        if shared and (ratio >= 0.6 or jaccard >= 0.3):
            signals.append("同主题且名称相近")
        if not signals:
            continue
        score = max(score, ratio, jaccard) + (0.1 if shared else 0.0)
        candidates.append({"a": a.slug, "b": b.slug, "signals": signals, "score": round(score, 3)})
    candidates.sort(key=lambda c: (-c["score"], c["a"], c["b"]))
    candidates = candidates[:limit] if limit is not None else candidates
    for index, candidate in enumerate(candidates):
        candidate["id"] = f"c{index}"
    return candidates


def _excerpt(page: Page) -> str:
    body = _without_private_sections(page.body)
    body = re.sub(r"(?s)<!-- topic-members:start -->.*?<!-- topic-members:end -->", "", body)
    body = re.sub(r"(?m)^# .*\n?", "", body, count=1)
    text = " ".join(body.split())
    return text[:EXCERPT_CHARS] + "…" if len(text) > EXCERPT_CHARS else text


def _duplicates(wiki, payload, items, calls, fs, proposal, samples,
                focus: set[str] | None = None) -> None:
    """重复页：代码生成候选对，每份样本一次调用逐对判定；判为重复的进入 merges（只提示）。"""
    members, _ = _memberships(wiki, payload, items)
    candidates = duplicate_candidates(wiki, members, limit=None, focus=focus)
    proposal["skipped"] += [
        {"stage": "duplicates", "key": [c["a"], c["b"]],
         "reason": f"超过重复候选上限 {MAX_MERGE_CANDIDATES}，未判定"}
        for c in candidates[MAX_MERGE_CANDIDATES:]
    ]
    candidates = candidates[:MAX_MERGE_CANDIDATES]
    proposal["merge_candidates"] = candidates
    if not candidates:
        return
    for candidate in candidates:
        candidate.update(verdict=None, votes=[None] * samples, reasons=[""] * samples)
    excerpts = {}

    def side(slug: str) -> dict:
        page = wiki.pages[slug]
        excerpts[slug] = excerpt = _excerpt(page)
        return {"slug": slug, "kind": page.kind, "title": page.title, "aliases": page.aliases,
                "summary": str(page.meta.get("summary") or ""), "excerpt": excerpt}

    sent = list(candidates)
    while True:
        messages = _stage_messages("wiki_organize_duplicates.md", "请逐对判断以下候选是否重复", {
            "candidates": [
                {"id": c["id"], "a": side(c["a"]), "b": side(c["b"]), "signals": c["signals"]}
                for c in sent
            ],
        })
        if not _too_long(messages, fs) or not sent:
            break
        dropped = sent.pop()
        proposal["skipped"].append({"stage": "duplicates", "key": dropped["id"],
                                    "reason": "输入超过 wiki.organize_max_chars，候选未发送"})
    cut = sum(1 for text in excerpts.values() if text.endswith("…"))
    if cut:
        proposal["skipped"].append({
            "stage": "duplicates", "key": "excerpt",
            "reason": f"{cut} 个页面的正文节选超过 {EXCERPT_CHARS} 字，只发送开头（末尾标 …）",
        })
    if not sent:
        return
    calls.echo(f"重复判定：{len(sent)} 对候选，{samples} 次调用")
    results, skipped = calls.run(
        "duplicates", [((sample, "duplicates"), messages, OrganizeDuplicates)
                       for sample in range(samples)], workers=BRIDGE_WORKERS,
    )
    _skip(proposal, skipped)
    for (sample, _), plan in sorted(results.items()):
        proposal["dropped"] += [f"重复判定：{line}" for line in plan.dropped]
        verdicts = {verdict.id: verdict for verdict in plan.verdicts}
        for candidate in sent:
            verdict = verdicts.get(candidate["id"])
            if verdict is None:
                continue
            candidate["votes"][sample] = verdict.duplicate
            candidate["reasons"][sample] = verdict.reason
            if verdict.duplicate and "keep" not in candidate:
                keep = verdict.keep if verdict.keep in (candidate["a"], candidate["b"]) else (
                    candidate["a"])
                candidate["keep"] = keep
    for candidate in sent:
        judged = [vote for vote in candidate["votes"] if vote is not None]
        candidate["verdict"] = any(judged) if judged else None
        candidate["support"] = sum(1 for vote in judged if vote)
        chosen = [r for vote, r in zip(candidate["votes"], candidate["reasons"], strict=True)
                  if vote is candidate["verdict"]]
        candidate["reason"] = chosen[0] if chosen else ""
        if candidate["verdict"]:
            keep = candidate["keep"]
            other = candidate["b"] if keep == candidate["a"] else candidate["a"]
            items["merges"].append({"keep": keep, "duplicates": [other],
                                    "reason": candidate["reason"], "support": candidate["support"]})


# ---------- 提案 ----------


def _items(plan: OrganizePlan) -> dict:
    """阶段一的条目：只取主题与成员；阶段一的 links / merges 不采用（由后续阶段负责）。"""
    return {
        "summary": plan.summary,
        "topics": [topic.model_dump() for topic in plan.topics],
        "links": [],
        "merges": [],
        "dropped": plan.dropped,
    }


def _number(items: dict) -> None:
    for key, prefix in (("topics", "t"), ("links", "l"), ("merges", "m")):
        items[key] = [{**item, "id": f"{prefix}{i}"} for i, item in enumerate(items[key])]


def preview(echo: Echo = lambda _: None, samples: int | None = None, batch: bool = False,
            model: str | None = None) -> dict:
    """分步调用模型生成一份提案并持久化；不修改知识库。

    samples > 1 时对同一份输入独立生成多份样本并合并（主题以第一份成功的样本为基准），
    每个条目记录支持度（出现在几份样本中）。batch=True 为批次维护（ADR 0035）：
    只处理待关联页面。samples 为 None 时取默认值（批次维护 3、全库重整 1）。
    """
    samples = default_samples(samples, batch)
    if samples < 1:
        raise OrganizeError("样本数至少为 1")
    try:
        with run_lock():
            return _preview(echo, samples, batch, model)
    except OpsError as exc:
        raise OrganizeError(str(exc)) from exc


def topic_support(base: dict[str, set[str]], sample: dict[str, set[str]]) -> dict[str, dict]:
    """某份样本是否支持基准主题的每个成员归属（纯函数）。

    先把基准主题与样本主题对齐：样本主题包含基准主题过半数成员、且自身过半数成员属于该基准
    主题时两者对齐（满足条件的样本主题至多一个）。成员须在对齐的样本主题中，且该主题包含基准
    主题其他成员的过半数，才算这份样本支持。找不到对齐的样本主题（样本把它拆开、并入更大的
    主题或粒度不同）时，该主题的成员在这份样本中都不算支持。单成员基准主题只与恰好只含该页的
    样本主题对齐。"""
    result = {}
    for topic, slugs in base.items():
        aligned = next((group for group in sample.values()
                        if len(group & slugs) * 2 > len(slugs)
                        and len(group & slugs) * 2 > len(group)), None)
        result[topic] = {}
        for slug in slugs:
            others = slugs - {slug}
            result[topic][slug] = aligned is not None and slug in aligned and (
                not others or len(aligned & others) * 2 > len(others))
    return result


def _preview(echo: Echo, samples: int, batch: bool = False, model: str | None = None,
             calls: _Calls | None = None) -> dict:
    """calls 给出时（自动模式，ADR 0037）沿用其后端、费用与调用数累计；此时生成的是候选，
    经核对后由自动模式写入。"""
    fs, backend = _context(model) if calls is None else (calls.fs, calls.backend)
    plan = _plan(backend)
    wiki = load_wiki()
    conn = db.connect()
    started = time.monotonic()
    try:
        payload = organize_payload(wiki, conn)
        if batch:
            scope = batch_scope(wiki, payload)
            messages = assign_messages(wiki, payload, scope, fs)
        else:
            scope = maintenance.current(wiki)
            messages = organize_messages(wiki, conn, fs, payload)
        auto = calls is not None
        # 全库自动模式：主题划分只调用一次（只取主题清单），一致性由逐页归属的样本判定。
        first_samples = 1 if auto and not batch else samples
        cost_estimate = estimate_ingest_cost(messages, backend.model_name("strong"), fs)
        if cost_estimate * first_samples > fs.run.max_cost_usd:
            raise OrganizeError(
                f"预估费用 ${cost_estimate * first_samples:.4f}（{first_samples} 份样本）"
                f"超过 run.max_cost_usd=${fs.run.max_cost_usd}"
            )
        first_stage = "归入已有主题" if batch else "主题划分"
        price = (f"ChatGPT 套餐 / {backend.model_name('strong')}，不按 token 计价，"
                 f"调用上限 {fs.wiki.plan_max_calls} 次" if plan
                 else f"预估 ${cost_estimate * first_samples:.4f}")
        echo(f"关联整理{'（批次维护，' + str(len(scope)) + ' 个待关联页）' if batch else ''}"
             f"{first_stage}{price}（{first_samples} 份样本）；"
             + ("生成候选条目，通过核对的由自动模式写入" if auto
                else "只生成提案，不改知识库"))
        proposal = {
            "id": uuid4().hex, "created_at": datetime.now(UTC).isoformat(),
            "fingerprint": fingerprint(wiki), "estimate": cost_estimate * first_samples,
            "backend": backend.name, "model": backend.model_name("strong"),
            "mode": "batch" if batch else "full", "scope": scope,
            "billing": "plan" if plan else "usd",
            "titles": {
                page.slug: page.title for page in wiki.pages.values() if page.is_visible
            },
            "status": "proposed", "samples": samples,
            "skipped": [] if batch else _relation_limits(wiki, payload),
            "rejected": [], "dropped": [], "adjusted": [],
            "input_chars": {"assign" if batch else "topics": len(messages[1]["content"])},
        }
        calls = calls or _Calls(backend, fs, conn, echo)
        if batch:
            items = _batch_topics(wiki, payload, scope, messages, calls, fs, proposal, samples,
                                  echo, auto)
            focus = set(scope) | {slug for topic in items["topics"] for slug in topic["members"]}
            proposal["focus"] = sorted(focus)
            catalog = {entry["slug"]: entry for entry in payload["pages"]}
            links = _Links(wiki, items)
            _topic_links(wiki, payload, items, catalog, calls, fs, proposal, links, samples,
                         focus)
            _bridges(wiki, payload, items, calls, fs, proposal, links, samples, conn, focus)
            _duplicates(wiki, payload, items, calls, fs, proposal, samples, focus)
            return _finish(proposal, items, calls, started, echo)
        results, failed = calls.run(
            "topics", [(sample, messages, OrganizePlan) for sample in range(first_samples)],
            workers=min(first_samples, BRIDGE_WORKERS),
        )
        if not results:
            entry = failed[0] if failed else {"reason": "模型调用失败"}
            raise OrganizeError(
                f"主题划分失败，未生成提案：{entry['reason']}；"
                f"本阶段用量 completion {entry.get('completion_tokens', 0)} tokens"
                f"（含 reasoning，单次上限 max_tokens={fs.llm.max_tokens['strong']}），"
                f"费用 ${entry.get('cost', 0):.4f}"
            )
        if calls.spent > fs.run.max_cost_usd:
            message = f"实际费用超过 run.max_cost_usd=${fs.run.max_cost_usd}，提案未保存"
            conn.execute(
                "UPDATE llm_calls SET error = ? WHERE id = last_insert_rowid()", (message,)
            )
            conn.commit()
            raise OrganizeError(message)
        _skip(proposal, failed)
        base = min(results)
        proposal["base_sample"] = base
        items = _items(results[base])
        proposal["dropped"] = items.pop("dropped")
        if auto:
            listed = candidate_topics(wiki, items, payload["topics"], proposal)
            proposal["candidate_topics"] = listed
            summary = items["summary"]
            items = fixed_assign(wiki, payload, payload["topics"] + listed,
                                 [entry["slug"] for entry in payload["pages"]], calls, fs,
                                 proposal, samples, echo)
            items["summary"] = summary
            assigned = {slug for topic in items["topics"] for slug in topic["members"]}
            proposal["unassigned"] = sorted(
                entry["slug"] for entry in payload["pages"]
                if not entry["topics"] and entry["slug"] not in assigned)
            catalog = {entry["slug"]: entry for entry in payload["pages"]}
            links = _Links(wiki, items)
            _topic_links(wiki, payload, items, catalog, calls, fs, proposal, links, samples)
            _bridges(wiki, payload, items, calls, fs, proposal, links, samples, conn)
            _duplicates(wiki, payload, items, calls, fs, proposal, samples)
            return _finish(proposal, items, calls, started, echo)
        proposal["adjusted"] = _rename_colliding_topics(wiki, items)
        base_members, _ = _memberships(wiki, payload, items)
        votes = []
        for plan in results.values():
            sample_items = _items(plan)
            _rename_colliding_topics(wiki, sample_items)
            votes.append(topic_support(base_members, _memberships(wiki, payload, sample_items)[0]))
        for item in items["topics"]:
            slug = _topic_slug(wiki, item["slug"])
            item["support"] = {
                member: sum(1 for vote in votes if vote.get(slug, {}).get(member))
                for member in _member_slugs(wiki, item["members"])
            }
        catalog = {entry["slug"]: entry for entry in payload["pages"]}
        links = _Links(wiki, items)
        _topic_links(wiki, payload, items, catalog, calls, fs, proposal, links, samples)
        _bridges(wiki, payload, items, calls, fs, proposal, links, samples, conn)
        _duplicates(wiki, payload, items, calls, fs, proposal, samples)
    finally:
        conn.close()
    return _finish(proposal, items, calls, started, echo)


def _finish(proposal: dict, items: dict, calls: _Calls, started: float, echo: Echo) -> dict:
    for link in items["links"]:
        link["support"] = len(link.pop("samples"))
    _number(items)
    proposal.update(items)
    proposal["stages"] = list(calls.stats.values())
    proposal["cost"] = calls.spent
    proposal["calls"] = sum(stage["calls"] for stage in proposal["stages"])
    for key in ("prompt_tokens", "completion_tokens"):
        proposal[key] = sum(stage.get(key, 0) for stage in proposal["stages"])
    proposal["seconds"] = round(time.monotonic() - started, 2)
    _save(proposal)
    echo(
        f"提案 {proposal['id']}：{len(proposal['topics'])} 个主题、"
        f"{len(proposal['links'])} 条链接、{len(proposal['merges'])} 组疑似重复；"
        f"{proposal['calls']} 次调用，{cost_text(proposal)}"
        + (f"；{len(proposal['skipped'])} 项未完成" if proposal["skipped"] else "")
    )
    return proposal


def cost_text(proposal: dict) -> str:
    """费用口径：ChatGPT 套餐为“套餐内”加 token 数，不显示金额；其他后端为估算美元。"""
    if proposal.get("billing") == "plan":
        return (f"套餐内（输入 {proposal.get('prompt_tokens', 0)} / "
                f"输出 {proposal.get('completion_tokens', 0)} tokens）")
    return f"费用 ${proposal.get('cost', 0):.4f}"


def get_proposal(proposal_id: str) -> dict:
    """读取已保存提案；不重放模型调用。"""
    try:
        return json.loads(_path(proposal_id).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise OrganizeError("提案不存在或已删除") from exc


def list_proposals() -> list[dict]:
    root = _root()
    proposals = []
    for path in root.glob("*.json") if root.is_dir() else []:
        if not _ID.fullmatch(path.stem):
            continue
        try:
            proposal = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        proposals.append({
            key: proposal.get(key)
            for key in ("id", "created_at", "status", "summary", "cost")
        } | {"mode": proposal.get("mode") or "full"}
            | {key: len(proposal.get(key) or []) for key in ("topics", "links", "merges")})
    return sorted(proposals, key=lambda item: item["created_at"] or "", reverse=True)


def delete_proposal(proposal_id: str) -> None:
    try:
        _path(proposal_id).unlink()
    except FileNotFoundError as exc:
        raise OrganizeError("提案不存在或已删除") from exc


def is_stale(proposal: dict) -> bool:
    return proposal.get("fingerprint") != fingerprint(load_wiki())


def dismiss(proposal_id: str) -> int:
    """明确驳回提案（ADR 0035）：不写入任何条目，但范围内内容未再变化的页面记为已维护。
    返回记为已维护的页面数。"""
    try:
        with run_lock():
            proposal = get_proposal(proposal_id)
            if proposal.get("status") != "proposed":
                raise OrganizeError("只能驳回尚未处理的提案")
            scope = proposal.get("scope")
            if not isinstance(scope, dict):
                raise OrganizeError("该提案没有记录处理范围（旧版提案），请删除后重新预览")
            marked = maintenance.mark(load_wiki(), expected=scope)
            proposal.update(status="dismissed", dismissed_at=datetime.now(UTC).isoformat(),
                            marked=marked)
            _save(proposal)
            return marked
    except OpsError as exc:
        raise OrganizeError(str(exc)) from exc


def mark_maintained() -> int:
    """把当前全部页面记为已维护（建立或重建维护记录，不调用模型）；返回页面数。"""
    try:
        with run_lock():
            return maintenance.mark(load_wiki())
    except OpsError as exc:
        raise OrganizeError(str(exc)) from exc


# ---------- 确认写入 ----------


def apply(
    proposal_id: str, selected: list[str] | None = None, echo: Echo = lambda _: None,
    today: date | None = None,
) -> dict:
    """写入所选条目（None 表示全部主题与链接）；合并候选从不写入。返回分项结果。"""
    try:
        with run_lock():
            return _apply(proposal_id, selected, echo, today or date.today())
    except OpsError as exc:
        raise OrganizeError(str(exc)) from exc


def _apply(proposal_id: str, selected: list[str] | None, echo: Echo, today: date) -> dict:
    proposal = get_proposal(proposal_id)
    wiki = load_wiki()
    if proposal.get("fingerprint") != fingerprint(wiki):
        raise OrganizeConflict("知识库在预览后已变化，请重新生成关联整理提案")
    choosable = {item["id"] for key in ("topics", "links") for item in proposal[key]}
    chosen = choosable if selected is None else set(selected)
    unknown = chosen - choosable
    if unknown:
        raise OrganizeError("所选条目不属于该提案：" + "、".join(sorted(unknown)))
    # 指纹相符，说明各页与预览时一致；旧版提案没有 scope 时按当前页面计。
    scope = proposal.get("scope")
    scope = set(scope) if isinstance(scope, dict) else set(maintenance.current(wiki))
    result = _write(wiki, proposal, chosen, scope, echo, today, f"提案 {proposal_id[:8]}")
    proposal.update(
        status="applied", applied_at=datetime.now(UTC).isoformat(), result=result,
        selected=sorted(chosen),
    )
    _save(proposal)
    echo(
        f"新建主题 {len(result['created_topics'])} 个，归属 {len(result['assigned'])} 页，"
        f"新增链接 {len(result['links'])} 条，跳过 {len(result['skipped'])} 项，"
        f"冲突 {len(result['conflicts'])} 页"
    )
    return result


def _write(wiki: Wiki, proposal: dict, chosen: set[str], scope: set[str], echo: Echo,
           today: date, title: str) -> dict:
    """写入 proposal 中 chosen 的主题与链接条目（调用方已核对指纹）；scope 与本次写入改动过的
    页面记为已维护。返回分项结果；written_lines 为 {链接条目 ID: 写入「机器关联」的确切行}。"""
    expected = _file_hashes(wiki)
    written_lines: dict[str, str] = {}
    result = {
        "created_topics": [], "assigned": {}, "links": [], "skipped": [], "conflicts": [],
        "merges_shown": len(proposal["merges"]),
    }

    def skip(item_id: str, reason: str) -> None:
        result["skipped"].append({"id": item_id, "reason": reason})

    def unique(name: str) -> Page | None:
        matches = wiki.resolve(name)
        return matches[0] if len(matches) == 1 else None

    def write(page: Page, *, metadata: bool) -> bool:
        """逐页 hash 校验：外部改动过的页面跳过并报告，不覆盖。"""
        relative = page.path.relative_to(wiki.root).as_posix()
        try:
            if metadata:
                wiki.save_metadata(page, expected_hash=expected.get(relative))
            else:
                current = hashlib.sha256(page.path.read_bytes()).hexdigest()
                if current != expected.get(relative):
                    raise WikiError("wiki 页面已变化")
                wiki.save_page(page)
        except (WikiError, OSError) as exc:
            result["conflicts"].append({"slug": page.slug, "reason": str(exc)})
            return False
        expected[relative] = hashlib.sha256(page.path.read_bytes()).hexdigest()
        return True

    # 1. 主题：新建或沿用；成员归属追加。
    assignments: dict[str, list[tuple[str, str]]] = {}
    for item in proposal["topics"]:
        if item["id"] not in chosen:
            continue
        slug = slugify_safe(item["slug"])
        topic = wiki.pages.get(slug) if slug else None
        if topic is None and slug:
            topic = unique(item["slug"])
        if topic is not None and topic.type != "topic":
            skip(item["id"], f"{item['slug']} 已被非主题页占用")
            continue
        if topic is not None and not topic.is_visible:
            skip(item["id"], f"主题页《{topic.title}》已回收或不可见")
            continue
        if topic is None:
            if not slug or not item["title"].strip():
                skip(item["id"], "新建主题需要有效的 slug 与标题")
                continue
            try:
                topic = create_topic(
                    wiki, slug, item["title"], item["summary"], today=today,
                    generated_by="wiki_organize",
                )
            except WikiError as exc:
                skip(item["id"], f"新建主题失败：{exc}")
                continue
            result["created_topics"].append(topic.slug)
            echo(f"新建主题：{topic.title}")
        for name in item["members"]:
            assignments.setdefault(name, []).append((topic.slug, item["id"]))

    for name, targets in assignments.items():
        page = unique(name)
        ids = sorted({item_id for _, item_id in targets})
        if page is None or not page.is_visible or page.type == "topic":
            for item_id in ids:
                skip(item_id, f"成员 {name}：页面不存在、有歧义、不可见或是主题页")
            continue
        added, problems = merge_topics(wiki, page, [slug for slug, _ in targets])
        for problem in problems:
            skip(ids[0] if len(ids) == 1 else "、".join(ids), f"成员 {page.slug} 的{problem}")
        if added and write(page, metadata=True):
            result["assigned"][page.slug] = added

    # 2. 链接：两端唯一、可见、非主题、互不相同、无人工禁止且当前不存在边。
    wiki.reload_pages()
    connections = link_index(wiki)
    existing = {
        frozenset((slug, target.slug))
        for slug, links in connections.items() for target in links["outgoing"]
    }
    for item in proposal["links"]:
        if item["id"] not in chosen:
            continue
        source, target = unique(item["source"]), unique(item["target"])
        if source is None or target is None:
            skip(item["id"], "页面不存在或名称有歧义")
        elif not (source.is_visible and target.is_visible):
            skip(item["id"], "页面已回收或不可见")
        elif "topic" in (source.type, target.type):
            skip(item["id"], "主题归属请用主题条目，不用链接")
        elif source.slug == target.slug:
            skip(item["id"], "不能链接页面自身")
        elif relation_blocked(wiki, source, target):
            skip(item["id"], "人工禁止关联")
        elif frozenset((source.slug, target.slug)) in existing:
            skip(item["id"], "两页之间已有链接")
        else:
            reason = " ".join(item["reason"].split())
            line = filter_machine_links(
                wiki, source, f"[[{target.slug}|{link_label(target.title)}]]：{reason}"
            )
            source.body = add_list_items(source.body, "机器关联", [line])
            if write(source, metadata=False):
                existing.add(frozenset((source.slug, target.slug)))
                result["links"].append({"source": source.slug, "target": target.slug})
                written_lines[item["id"]] = line
            wiki.reload_pages()

    rebuild_derived(wiki)
    # 范围内页面与本次写入改动过的页面记为已维护；写入时冲突（外部改动）的页面保持待关联。
    wiki.reload_pages()
    written = set(result["assigned"]) | {link["source"] for link in result["links"]}
    conflicted = {entry["slug"] for entry in result["conflicts"]}
    result["maintained"] = maintenance.mark(wiki, slugs=(scope | written) - conflicted)
    lines = [f"新建主题 [[{slug}]]" for slug in result["created_topics"]]
    lines += [
        f"[[{slug}]] 归入 " + "、".join(f"[[{topic}]]" for topic in topics)
        for slug, topics in result["assigned"].items()
    ]
    lines += [f"链接 [[{link['source']}]] → [[{link['target']}]]" for link in result["links"]]
    lines += [f"跳过 {entry['id']}：{entry['reason']}" for entry in result["skipped"]]
    lines += [f"冲突 [[{entry['slug']}]]：{entry['reason']}" for entry in result["conflicts"]]
    wiki.append_log(today, "organize", title, lines or ["无改动"])
    result["written_lines"] = written_lines
    return result
