"""自动关联整理（ADR 0037）：机器核对后自动写入，每条写入都有来源记录，之后可复核撤除或撤销。

一次自动运行（持有 run_lock，全程单写者）：
1. 事后复核：来源记录（ledger）中由机器维护的条目——
   - 写入的文本已不在页面上（被人改过或删掉）、相关页面已不可见：之后按人写的对待，不再处理；
   - 被人工禁止关联：撤除；
   - 批次模式只看依据所在页面内容哈希变化的条目：依据原文仍在 → 保留并更新哈希；
     不在 → 独立复核（模型给新的依据原文，代码核对），通过则更新，不通过则撤除；
   - 全库模式对全部条目做独立复核。
   撤除只撤页面上文本与记录完全一致的条目。
2. 生成：沿用关联整理的分步流程（organize._preview）生成多样本提案。
3. 写入前三道核对，全过才写：
   - 多次采样一致：条目须出现在全部样本中（成员归属须在每份样本里都归到与基准主题对齐的
     主题），否则记为待定：不写，条目连同相关页面的内容哈希存入来源记录，页面照常记为已维护；
     之后只在相关页面内容变化或全库自动重整时重新判定；
   - 独立复核：另起调用，只给相关页面正文（或成员页正文 + 主题说明）与断言，
     不给生成阶段的理由；模型判断正文是否支持并逐字摘出依据原文；
   - 依据可查：代码在页面正文（去个人笔记与关系陈述类小节，规范化空白）中做子串匹配，
     找不到就不写。
   新主题只在至少一个成员通过三道核对时创建；通过的成员都属于同一个已有主题时视为改名或
   拆分，不自动处理。重复页只提示。
4. 写入（organize._write），每条写入记入 ledger，整次运行记一条变更记录。

撤销（undo）只恢复该批写入且之后未被改动的条目；屏蔽（block）复用人工禁止关联。
"""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from collections.abc import Callable
from datetime import UTC, date, datetime
from uuid import uuid4

from secondbrain import config, db
from secondbrain.llm.schemas import OrganizeReviewVerdicts
from secondbrain.ops import OpsError, RunLocked, run_lock
from secondbrain.wiki import ledger, maintenance
from secondbrain.wiki import organize as org
from secondbrain.wiki.relations import relation_blocked, set_relation
from secondbrain.wiki.store import Page, Wiki, WikiError, _section_bounds
from secondbrain.wiki.topics import page_topics, rebuild_derived, topic_members

Echo = Callable[[str], None]
MACHINE_SECTION = "机器关联"
AUTO_NO_TOPICS = "知识库还没有主题：请先运行一次全库自动重整 sb wiki organize --auto"
SINGLE_SAMPLE = ("单样本无法做一致性核对：自动模式需要至少 2 份样本"
                 "（不指定 --samples 时默认 3 份）")
LOCKED = ("已有整理或运行任务持有运行锁，本次自动关联整理未执行；"
          "待关联页面保持待关联，稍后可重新运行")
# 核对结果的类别：前两类是被核对拦下（不写），其余为待定（不写，之后的运行重新生成或复核）。
QUOTE_FAILED = "依据原文核对未通过"
REVIEW_FAILED = "独立复核未通过"
NOT_UNANIMOUS = "样本不一致"
REVIEW_INCOMPLETE = "复核未完成"
RENAME_OR_SPLIT = "疑似改名或拆分"
JUST_REMOVED = "本轮刚被撤除"
CHANGED_DURING_RUN = "生成后知识库被修改"
# 已判定的待定：存入来源记录（连同相关页面哈希），页面照常记为已维护；相关页面内容变化或
# 全库自动重整时才重新判定。其余待定（复核未完成、生成后被修改）未完成判定，相关页面保持待关联。
DECIDED_PENDING = frozenset({NOT_UNANIMOUS, RENAME_OR_SPLIT, JUST_REMOVED})


# ---------- 正文与依据原文 ----------


def review_text(page: Page) -> str:
    """交给复核、用于引文核对的正文（与证据桥接取提及片段的正文相同）：去个人笔记、关系陈述类
    小节（「关联依据」「相关页面」「机器关联」「人工关系」等，任意层级，见
    ingest.RELATION_SECTIONS）、主题成员块与一级标题，双链替换为显示文字。"""
    return org._mention_text(page).strip()


_CJK_SPACE = re.compile(r"(?<=[^\x00-\x7f]) | (?=[^\x00-\x7f])")


def _norm(text: str) -> str:
    """规范化空白：连续空白（含换行）折成一个空格；与非 ASCII 字符（中文等）相邻的空格去掉，
    因为中文换行或排版空格不改变文字。"""
    return _CJK_SPACE.sub("", " ".join(unicodedata.normalize("NFC", text).split()))


def clean_quote(quote: str) -> str:
    return _norm(quote).strip("…").strip()


def quote_location(quote: str, pages: list[Page]) -> str | None:
    """依据原文所在页面的 slug：规范化空白后在正文中做子串匹配；找不到或为空时为 None。"""
    text = clean_quote(quote)
    if not text:
        return None
    for page in pages:
        if text in _norm(review_text(page)):
            return page.slug
    return None


# ---------- 页面上的机器写入 ----------


def _topic_values(page: Page) -> list:
    values = page.meta.get("topics")
    return [values] if isinstance(values, str) else list(values or [])


def written_present(page: Page, entry: dict) -> bool:
    """写入的确切文本是否仍在页面上（链接：「机器关联」小节中的整行；归属：topics 中的项）。"""
    if entry["kind"] == "membership":
        return entry["text"] in _topic_values(page)
    lines = page.body.rstrip().splitlines()
    bounds = _section_bounds(lines, MACHINE_SECTION)
    return bool(bounds) and f"- {entry['text']}" in lines[bounds[0]:bounds[1]]


def _without_line(body: str, text: str) -> str | None:
    """去掉「机器关联」小节中的这一行；小节因此变空时连同标题一起去掉。找不到时为 None。"""
    lines = body.rstrip().splitlines()
    bounds = _section_bounds(lines, MACHINE_SECTION)
    if not bounds:
        return None
    start, end = bounds
    try:
        index = lines.index(f"- {text}", start, end)
    except ValueError:
        return None
    del lines[index]
    end -= 1
    if not any(line.strip() for line in lines[start + 1:end]):
        cut = start
        while cut > 0 and not lines[cut - 1].strip():
            cut -= 1
        del lines[cut:end]
        if 0 < cut < len(lines):
            lines.insert(cut, "")
    return "\n".join(lines).strip() + "\n"


def _digest(page: Page) -> str:
    return hashlib.sha256(page.path.read_bytes()).hexdigest()


def remove_written(wiki: Wiki, entry: dict) -> str | None:
    """撤除一条机器写入；只在页面上的文本与记录完全一致时改动。返回不能撤除的原因或 None。"""
    page = wiki.pages.get(entry["page"])
    if page is None or page.path is None:
        return "页面不存在"
    before = _digest(page)
    try:
        if entry["kind"] == "link":
            body = _without_line(page.body, entry["text"])
            if body is None:
                return "写入的文本已被修改或删除"
            page.body = body
            if _digest(page) != before:
                return "页面在处理中被修改"
            wiki.save_page(page)
        else:
            values = _topic_values(page)
            if entry["text"] not in values:
                return "写入的主题归属已被修改或删除"
            values.remove(entry["text"])
            if values:
                page.meta["topics"] = values
            else:
                page.meta.pop("topics", None)
            wiki.save_metadata(page, expected_hash=before)
    except (WikiError, OSError) as exc:
        return f"写入失败：{exc}"
    return None


# ---------- 独立复核 ----------


def _claim_text(wiki: Wiki, kind: str, pages: list[str], topic: dict | None) -> str:
    titles = [f"《{wiki.pages[slug].title}》" for slug in pages]
    if kind == "link":
        return f"{titles[0]}与{titles[1]}之间有值得建立链接的实质关系"
    return f"{titles[0]}属于主题《{topic['title']}》"


def review(wiki: Wiki, claims: list[dict], calls, fs, skipped: list[dict]) -> dict[str, dict]:
    """独立复核一组断言。claims 每项：id、kind（link / membership）、pages（slug）、
    topic（membership 时为 {slug, title, summary}）、quote（可选的候选依据）。

    按 wiki.organize_max_chars 字符预算分批合并到调用中；单条断言自身超出预算时不复核，
    记入 skipped。返回 {claim id: 判定}，判定含 status（pass / quote / review / pending）、
    quote、quote_page、reason。"""
    texts: dict[str, dict] = {}

    def payload(batch: list[dict]) -> dict:
        pages, topics = {}, {}
        for claim in batch:
            for slug in claim["pages"]:
                if slug not in texts:
                    texts[slug] = {"title": wiki.pages[slug].title,
                                   "text": review_text(wiki.pages[slug])}
                pages[slug] = texts[slug]
            if claim.get("topic"):
                topics[claim["topic"]["slug"]] = {"title": claim["topic"]["title"],
                                                  "summary": claim["topic"]["summary"]}
        return {"pages": pages, "topics": topics, "claims": [
            {"id": claim["id"], "kind": claim["kind"],
             "claim": _claim_text(wiki, claim["kind"], claim["pages"], claim.get("topic")),
             "pages": claim["pages"],
             **({"topic": claim["topic"]["slug"]} if claim.get("topic") else {}),
             **({"quote": claim["quote"]} if claim.get("quote") else {})}
            for claim in batch
        ]}

    def messages(batch: list[dict]) -> list[dict]:
        return org._stage_messages("wiki_organize_review.md",
                                   "请逐条复核以下断言是否被页面正文支持", payload(batch))

    batches: list[list[dict]] = []
    current: list[dict] = []
    for claim in claims:
        if not org._too_long(messages([*current, claim]), fs):
            current.append(claim)
            continue
        if current:
            batches.append(current)
        current = []
        if org._too_long(messages([claim]), fs):
            skipped.append({"stage": "review", "key": claim["id"],
                            "reason": "相关页面正文超过 wiki.organize_max_chars，未复核"})
        else:
            current = [claim]
    if current:
        batches.append(current)
    result = {claim["id"]: {"status": "pending", "reason": "未复核（超出字符预算）",
                            "quote": "", "quote_page": None} for claim in claims}
    if not batches:
        return result
    calls.echo(f"独立复核：{len(claims)} 条断言，分 {len(batches)} 批调用")
    jobs = [(index, messages(batch), OrganizeReviewVerdicts)
            for index, batch in enumerate(batches)]
    results, failed = calls.run("review", jobs, workers=org.BRIDGE_WORKERS)
    skipped += [{**entry, "key": org._key(entry["key"])} for entry in failed]
    by_id = {claim["id"]: claim for claim in claims}
    for index, batch in enumerate(batches):
        plan = results.get(index)
        if plan is None:
            for claim in batch:
                result[claim["id"]]["reason"] = "复核调用未完成（失败或超出资源上限）"
            continue
        verdicts = {verdict.id: verdict for verdict in plan.verdicts}
        for claim in batch:
            verdict = verdicts.get(claim["id"])
            if verdict is None:
                result[claim["id"]]["reason"] = "复核未给出结论"
                continue
            reason = " ".join(verdict.reason.split())
            if not verdict.supported:
                result[claim["id"]] = {"status": "review", "reason": reason,
                                       "quote": verdict.quote, "quote_page": None}
                continue
            allowed = by_id[claim["id"]]["pages"]
            if claim["kind"] == "membership":
                allowed = allowed[:1]
            location = quote_location(verdict.quote, [wiki.pages[slug] for slug in allowed])
            if location is None:
                result[claim["id"]] = {
                    "status": "quote", "quote": verdict.quote, "quote_page": None,
                    "reason": "依据原文在正文中找不到："
                              + (clean_quote(verdict.quote)[:80] or "（空）"),
                }
                continue
            result[claim["id"]] = {"status": "pass", "reason": reason,
                                   "quote": clean_quote(verdict.quote), "quote_page": location}
    return result


# ---------- 运行 ----------


def _topic_info(wiki: Wiki, slug: str, item: dict | None = None) -> dict:
    page = wiki.pages.get(slug)
    if page is not None:
        return {"slug": slug, "title": page.title, "summary": str(page.meta.get("summary") or "")}
    return {"slug": slug, "title": (item or {}).get("title") or slug,
            "summary": (item or {}).get("summary") or ""}


def _brief(entry: dict) -> dict:
    return {"entry": entry["id"], "kind": entry["kind"], "page": entry["page"],
            "target": entry["target"], "text": entry["text"]}


class _Run:
    """一次运行的变更记录。"""

    def __init__(self, run_id: str, kind: str, backend: str = "", model: str = ""):
        self.id = run_id
        self.record: dict = {
            "kind": kind, "backend": backend, "model": model,
            "added": [], "created_topics": [], "removed": [], "kept": [], "human": [],
            "pending": [], "rejected": [], "merges": [], "empty_topics": [],
            "uncreated_topics": [],
            "generation_rejected": {}, "skipped": [], "conflicts": [], "notes": [],
        }
        self.touched: set[str] = set()

    def counts(self) -> dict:
        counts: dict[str, int] = {}
        for key in ("pending", "rejected"):
            for entry in self.record[key]:
                counts[entry["check"]] = counts.get(entry["check"], 0) + 1
        return counts


def check_batch(wiki: Wiki) -> None:
    """批次自动模式的前提：已有主题、已有维护记录；不满足时抛出 OrganizeError。"""
    if not any(page.type == "topic" and page.is_visible for page in wiki.pages.values()):
        raise org.OrganizeError(AUTO_NO_TOPICS)
    if maintenance.load_state() is None:
        raise org.OrganizeError(
            "尚无关联维护记录，不能确定哪些页面待关联：请先运行一次全库自动重整 "
            "sb wiki organize --auto（或 --mark-maintained 把当前状态记为已维护）")


def run_auto(echo: Echo = lambda _: None, samples: int | None = None, batch: bool = False,
             model: str | None = None, today: date | None = None) -> dict:
    """自动关联整理（全库或批次）；持有 run_lock。返回变更记录。"""
    samples = org.default_samples(samples, batch, auto=True)
    if samples < 2:
        raise org.OrganizeError(SINGLE_SAMPLE)
    try:
        with run_lock():
            return run_auto_locked(echo, samples, batch, model, today)
    except RunLocked as exc:
        raise org.OrganizeError(LOCKED) from exc
    except OpsError as exc:
        raise org.OrganizeError(str(exc)) from exc


def run_auto_locked(echo: Echo, samples: int, batch: bool, model: str | None = None,
                    today: date | None = None) -> dict:
    """调用方已持有 run_lock（例如 Web 批量整理任务在同一把锁内接着运行）。"""
    if samples < 2:
        raise org.OrganizeError(SINGLE_SAMPLE)
    today = today or date.today()
    wiki = org.load_wiki()
    if batch:
        check_batch(wiki)
    fs, backend = org._context(model)
    try:
        lconn = ledger.connect()
    except ledger.LedgerError as exc:
        raise org.OrganizeError(str(exc)) from exc
    conn = db.connect()
    started = time.monotonic()
    run = _Run(uuid4().hex, "auto_batch" if batch else "auto_full", backend.name,
               backend.model_name("strong"))
    run.record.update(mode="batch" if batch else "full", samples=samples,
                      billing="plan" if org._plan(backend) else "usd")
    ledger.start_run(lconn, run.id, run.record["kind"], backend.name,
                     backend.model_name("strong"))
    calls = org._Calls(backend, fs, conn, echo)
    unreviewed: set[int] = set()
    try:
        echo(f"自动关联整理（{'批次' if batch else '全库'}，{samples} 份样本）："
             "先复核已有的机器写入")
        removed = _recheck(wiki, lconn, calls, fs, run, full=not batch, unreviewed=unreviewed)
        wiki = org.load_wiki()
        carried = _open_pending(wiki, lconn, run, full=not batch)
        proposal = None
        if batch and not maintenance.pending(wiki):
            run.record["notes"].append("没有待关联页面，未生成新条目")
        else:
            proposal = org._preview(echo, samples, batch, model, calls=calls)
            run.record["proposal_id"] = proposal["id"]
            _gate_and_write(proposal, samples, removed, carried, calls, fs, lconn, run, echo,
                            today)
        wiki = org.load_wiki()
        _refresh_hashes(wiki, lconn, run.touched, unreviewed)
        status = "done"
    except Exception as exc:
        run.record["error"] = str(exc)
        status = "failed"
        raise
    finally:
        stages = list(calls.stats.values())
        run.record.update(
            stages=stages, calls=sum(stage["calls"] for stage in stages),
            prompt_tokens=sum(stage.get("prompt_tokens", 0) for stage in stages),
            completion_tokens=sum(stage.get("completion_tokens", 0) for stage in stages),
            cost=calls.spent, seconds=round(time.monotonic() - started, 2),
            counts=run.counts(),
        )
        ledger.finish_run(lconn, run.id, run.record, status)
        lconn.close()
        conn.close()
    record = {"id": run.id, **run.record}
    echo(summary_line(record))
    return record


def _by_check(entries: list[dict]) -> str:
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["check"]] = counts.get(entry["check"], 0) + 1
    return "、".join(f"{key} {value}" for key, value in sorted(counts.items()))


def summary_line(record: dict) -> str:
    pending, rejected = _by_check(record["pending"]), _by_check(record["rejected"])
    price = (f"套餐内（输入 {record['prompt_tokens']} / 输出 {record['completion_tokens']} tokens）"
             if record.get("billing") == "plan" else f"费用 ${record['cost']:.4f}")
    return (
        f"自动整理 {record['id'][:8]}：新增 {len(record['added'])} 条"
        f"（新建主题 {len(record['created_topics'])} 个），撤除 {len(record['removed'])} 条，"
        f"待定 {len(record['pending'])} 条" + (f"（{pending}）" if pending else "")
        + f"，被核对拦下 {len(record['rejected'])} 条" + (f"（{rejected}）" if rejected else "")
        + f"；{record['calls']} 次调用，{price}，{record['seconds']} 秒"
    )


def _end(lconn, run: _Run, entry: dict, status: str, reason: str, bucket: str) -> None:
    ledger.end_entry(lconn, entry["id"], status, run.id, reason)
    run.record[bucket].append({**_brief(entry), "reason": reason})


def _recheck(wiki: Wiki, lconn, calls, fs, run: _Run, *, full: bool,
             unreviewed: set[int]) -> set[tuple]:
    """事后复核由机器维护的条目；返回本轮撤除的条目键（供生成阶段排除）。"""
    removed: set[tuple] = set()
    to_review: list[dict] = []

    def remove(entry: dict, status: str, reason: str) -> None:
        problem = remove_written(wiki, entry)
        if problem is not None:
            _end(lconn, run, entry, "human", f"{problem}，按人写的对待", "human")
            return
        _end(lconn, run, entry, status, reason, "removed")
        run.touched.add(entry["page"])
        removed.add(_entry_key(entry))
        wiki.reload_pages()

    for entry in ledger.active_entries(lconn):
        page, target = wiki.pages.get(entry["page"]), wiki.pages.get(entry["target"])
        if page is None or target is None or not page.is_visible or not target.is_visible:
            _end(lconn, run, entry, "human", "页面已不可见或已删除，不再由机器维护", "human")
            continue
        if not written_present(page, entry):
            _end(lconn, run, entry, "human", "写入的文本已被修改或删除，按人写的对待", "human")
            continue
        if relation_blocked(wiki, page, target):
            remove(entry, "blocked", "人工禁止关联")
            continue
        source = wiki.pages.get(entry["quote_page"])
        visible = source is not None and source.is_visible
        digest = maintenance.page_hash(source) if visible else None
        if not full and digest == entry["quote_hash"]:
            continue
        if not full and visible and quote_location(entry["quote"], [source]):
            ledger.update_quote(lconn, entry["id"], entry["quote"], source.slug, digest)
            run.record["kept"].append({**_brief(entry), "reason": "依据原文仍在，保留"})
            continue
        to_review.append(entry)
    lconn.commit()
    if to_review:
        claims = []
        for index, entry in enumerate(to_review):
            pages = ([entry["page"]] if entry["kind"] == "membership"
                     else [entry["page"], entry["target"]])
            claims.append({
                "id": f"k{index}", "kind": entry["kind"], "pages": pages,
                "topic": (_topic_info(wiki, entry["target"])
                          if entry["kind"] == "membership" else None),
                "quote": entry["quote"],
            })
        verdicts = review(wiki, claims, calls, fs, run.record["skipped"])
        for claim, entry in zip(claims, to_review, strict=True):
            verdict = verdicts[claim["id"]]
            if verdict["status"] == "pass":
                source = wiki.pages[verdict["quote_page"]]
                ledger.update_quote(lconn, entry["id"], verdict["quote"], source.slug,
                                    maintenance.page_hash(source), verdict["reason"])
                run.record["kept"].append({**_brief(entry), "reason": "复核通过，依据已更新"})
            elif verdict["status"] in ("quote", "review"):
                check = QUOTE_FAILED if verdict["status"] == "quote" else REVIEW_FAILED
                remove(entry, "removed", f"{check}：{verdict['reason']}")
            else:
                unreviewed.add(entry["id"])
                run.record["kept"].append({**_brief(entry),
                                           "reason": f"未复核（{verdict['reason']}），暂时保留"})
        lconn.commit()
    if removed:
        wiki.reload_pages()
        rebuild_derived(wiki)
        wiki.reload_pages()
        for entry in run.record["removed"]:
            topic = wiki.pages.get(entry["target"])
            if (entry["kind"] == "membership" and topic is not None
                    and not topic_members(wiki, topic)
                    and entry["target"] not in run.record["empty_topics"]):
                run.record["empty_topics"].append(entry["target"])
        lines = [f"撤除 [[{entry['page']}]] → [[{entry['target']}]]：{entry['reason']}"
                 for entry in run.record["removed"]]
        wiki.append_log(date.today(), "organize", f"自动复核 {run.id[:8]}", lines)
    return removed


def _entry_key(entry: dict) -> tuple:
    if entry["kind"] == "link":
        return ("link", frozenset((entry["page"], entry["target"])))
    return ("membership", entry["page"], entry["target"])


def _pending_hashes(wiki: Wiki, kind: str, page: str, target: str) -> dict[str, str]:
    """待定条目相关页面的内容哈希：归属看成员页，链接看两端（主题页的变化由全库重整处理）。"""
    slugs = [page] if kind == "membership" else [page, target]
    return {slug: maintenance.page_hash(wiki.pages[slug]) for slug in slugs
            if slug in wiki.pages and wiki.pages[slug].is_visible}


def _open_pending(wiki: Wiki, lconn, run: _Run, *, full: bool) -> dict[tuple, dict]:
    """来源记录中仍有效的待定条目 {条目键: 记录}。全库模式全部关闭、重新判定；批次模式关闭
    相关页面内容已变化（或已不可见）的条目。主题归属另按成员页索引（("membership_page", 页)）：
    成员页未变时，该页的归属不论提议哪个主题都沿用待定——批次维护每次都会为全部未归属页重新
    建议新主题（slug 每次不同），不按页沿用就等于反复重抽直到通过。"""
    carried: dict[tuple, dict] = {}
    for row in ledger.open_pending(lconn):
        if full:
            ledger.close_pending(lconn, row["id"], run.id, "全库自动重整，重新判定")
        elif _pending_hashes(wiki, row["kind"], row["page"], row["target"]) != row["hashes"]:
            ledger.close_pending(lconn, row["id"], run.id, "相关页面内容已变化，重新判定")
        else:
            carried[_entry_key(row)] = row
            if row["kind"] == "membership":
                carried[("membership_page", row["page"])] = row
    lconn.commit()
    return carried


def _save_pending(wiki: Wiki, lconn, run: _Run) -> None:
    """本轮新判定的待定条目存入来源记录（相关页面哈希取写入之后的状态）。"""
    seen: set[tuple] = set()
    for entry in run.record["pending"]:
        key = _entry_key(entry)
        if entry["check"] not in DECIDED_PENDING or entry.get("carried") or key in seen:
            continue
        seen.add(key)
        ledger.add_pending(lconn, run.id, kind=entry["kind"], page=entry["page"],
                           target=entry["target"], check=entry["check"],
                           reason=entry["reason"],
                           hashes=_pending_hashes(wiki, entry["kind"], entry["page"],
                                                  entry["target"]))
    lconn.commit()


def _gate_and_write(proposal: dict, samples: int, removed: set[tuple], carried: dict[tuple, dict],
                    calls, fs, lconn, run: _Run, echo: Echo, today: date) -> None:
    wiki = org.load_wiki()
    record = run.record
    for entry in proposal.get("rejected") or []:
        reason = entry["reason"]
        record["generation_rejected"][reason] = record["generation_rejected"].get(reason, 0) + 1
    record["merges"] = proposal.get("merges") or []
    record["skipped"] += proposal.get("skipped") or []
    current = {page.slug: {topic.slug for topic in page_topics(wiki, page)}
               for page in wiki.pages.values() if page.is_visible and page.type != "topic"}
    claims: list[dict] = []
    info: dict[str, dict] = {}  # claim id → 写入所需信息

    def pending(kind: str, page: str, target: str, check: str, reason: str) -> None:
        record["pending"].append({"kind": kind, "page": page, "target": target,
                                  "check": check, "reason": reason})

    def carry(key: tuple, kind: str, page: str, target: str) -> bool:
        """此前已判定为待定、相关页面未变：沿用待定，不再复核。"""
        row = carried.get(key)
        if row is None and kind == "membership":
            row = carried.get(("membership_page", page))
        if row is None:
            return False
        was = "" if row["target"] == target else f"，当时为归入 {row['target']}"
        record["pending"].append({
            "kind": kind, "page": page, "target": target, "check": row["check_name"],
            "carried": True,
            "reason": f"相关页面未变，沿用 {row['run_id'][:8]} 的待定（{row['reason']}{was}）",
        })
        return True

    for item in proposal["topics"]:
        slug = org._topic_slug(wiki, item["slug"])
        if slug is None:
            continue
        topic = _topic_info(wiki, slug, item)
        for member in org._member_slugs(wiki, item["members"]):
            if slug in current.get(member, set()):
                continue
            support = int((item.get("support") or {}).get(member, 0))
            if ("membership", member, slug) in removed:
                pending("membership", member, slug, JUST_REMOVED, "本轮刚被复核撤除，暂不写回")
            elif carry(("membership", member, slug), "membership", member, slug):
                continue
            elif support < samples:
                pending("membership", member, slug, NOT_UNANIMOUS,
                        f"{support}/{samples} 份样本支持")
            elif any(c["kind"] == "membership" and c["pages"][0] == member
                     and c["topic"]["slug"] == slug for c in claims):
                continue
            else:
                claim_id = f"r{len(claims)}"
                claims.append({"id": claim_id, "kind": "membership", "pages": [member],
                               "topic": topic})
                info[claim_id] = {"item": item["id"], "support": support,
                                  "new": slug not in wiki.pages, "slug": slug,
                                  "reason": (item.get("reasons") or {}).get(member, "")}
    for link in proposal["links"]:
        source, target = link["source"], link["target"]
        support = int(link.get("support") or 0)
        if ("link", frozenset((source, target))) in removed:
            pending("link", source, target, JUST_REMOVED, "本轮刚被复核撤除，暂不写回")
            continue
        if carry(("link", frozenset((source, target))), "link", source, target):
            continue
        if support < samples:
            pending("link", source, target, NOT_UNANIMOUS, f"{support}/{samples} 份样本支持")
            continue
        quote = next((clean_quote(e["text"]) for e in link.get("evidence") or []
                      if e.get("type") in ("mention", "mutual_mention")), "")
        claim_id = f"r{len(claims)}"
        claims.append({"id": claim_id, "kind": "link", "pages": [source, target],
                       "quote": quote})
        info[claim_id] = {"item": link["id"], "support": support, "reason": link["reason"]}
    verdicts = review(wiki, claims, calls, fs, record["skipped"]) if claims else {}
    passed: dict[str, dict] = {}
    for claim in claims:
        verdict = verdicts[claim["id"]]
        page, target = claim["pages"][0], (claim["topic"]["slug"] if claim["kind"] ==
                                           "membership" else claim["pages"][1])
        if verdict["status"] == "pass":
            passed[claim["id"]] = verdict
        elif verdict["status"] in ("quote", "review"):
            record["rejected"].append({
                "kind": claim["kind"], "page": page, "target": target,
                "check": QUOTE_FAILED if verdict["status"] == "quote" else REVIEW_FAILED,
                "reason": verdict["reason"],
            })
        else:
            pending(claim["kind"], page, target, REVIEW_INCOMPLETE, verdict["reason"])
    # 新主题：通过的成员都属于同一个已有主题 → 改名或拆分，不自动处理。
    members_of: dict[str, set[str]] = {}
    for page, topics in current.items():
        for topic in topics:
            members_of.setdefault(topic, set()).add(page)
    new_members: dict[str, set[str]] = {}
    for claim_id in passed:
        if info[claim_id].get("new"):
            new_members.setdefault(info[claim_id]["slug"], set()).add(
                next(c for c in claims if c["id"] == claim_id)["pages"][0])
    renamed = {slug for slug, pages in new_members.items()
               if any(pages <= group for group in members_of.values())}
    for claim in claims:
        if claim["id"] in passed and info[claim["id"]].get("slug") in renamed:
            passed.pop(claim["id"])
            pending("membership", claim["pages"][0], info[claim["id"]]["slug"], RENAME_OR_SPLIT,
                    "新主题的成员都已属于同一个已有主题，自动模式不改名、不拆分")
    changed = bool(passed) and org.fingerprint(wiki) != proposal["fingerprint"]
    if changed:
        for claim_id in list(passed):
            claim = next(c for c in claims if c["id"] == claim_id)
            pending(claim["kind"], claim["pages"][0],
                    claim["topic"]["slug"] if claim.get("topic") else claim["pages"][1],
                    CHANGED_DURING_RUN, "生成提案后页面被修改，本轮不写入")
    # 未完成判定的待定条目所涉页面保持待关联；已判定的待定不妨碍记为已维护。
    undecided = [entry for entry in record["pending"] if entry["check"] not in DECIDED_PENDING]
    held = {entry["page"] for entry in undecided} | {
        entry["target"] for entry in undecided if entry["kind"] == "link"}
    scope = set(proposal.get("scope") or {}) - held
    if not passed or changed:
        # 没有可写的条目：范围内、生成后未再改动且没有未完成判定条目的页面记为已维护。
        echo("没有通过全部核对的新条目" if not passed else "生成后知识库被修改，本轮不写入")
        maintenance.mark(wiki, expected={slug: proposal["scope"][slug] for slug in scope})
        if not changed:
            _save_pending(wiki, lconn, run)
        _finish_proposal(proposal, run, calls)
        return
    by_claim = {claim["id"]: claim for claim in claims}
    membership_pass = {(by_claim[c]["pages"][0], info[c]["slug"]) for c in passed
                       if by_claim[c]["kind"] == "membership"}
    filtered_topics = []
    for item in proposal["topics"]:
        slug = org._topic_slug(wiki, item["slug"])
        members = [m for m in org._member_slugs(wiki, item["members"])
                   if (m, slug) in membership_pass]
        if members:
            filtered_topics.append({**item, "members": members})
            membership_pass -= {(m, slug) for m in members}
    link_ids = {info[c]["item"] for c in passed if by_claim[c]["kind"] == "link"}
    filtered = {**proposal, "topics": filtered_topics,
                "links": [link for link in proposal["links"] if link["id"] in link_ids]}
    chosen = {item["id"] for item in filtered_topics} | link_ids
    result = org._write(wiki, filtered, chosen, scope, echo, today, f"自动整理 {run.id[:8]}")
    record["conflicts"] += result["conflicts"] + [
        {"slug": entry["id"], "reason": entry["reason"]} for entry in result["skipped"]]
    record["created_topics"] = result["created_topics"]
    wiki = org.load_wiki()
    created = set(result["created_topics"])
    claim_of = {}
    for claim_id in passed:
        claim = by_claim[claim_id]
        if claim["kind"] == "membership":
            claim_of[("membership", claim["pages"][0], info[claim_id]["slug"])] = claim_id
        else:
            claim_of[("link", info[claim_id]["item"])] = claim_id

    def add(kind: str, page: str, target: str, text: str, claim_id: str) -> None:
        verdict = passed[claim_id]
        hashes = {slug: maintenance.page_hash(wiki.pages[slug])
                  for slug in (page, target) if slug in wiki.pages}
        entry_id = ledger.add_entry(
            lconn, run.id, kind=kind, page=page, target=target, text=text,
            quote=verdict["quote"], quote_page=verdict["quote_page"],
            quote_hash=maintenance.page_hash(wiki.pages[verdict["quote_page"]]), hashes=hashes,
            support=info[claim_id]["support"], samples=samples, backend=run.record["backend"],
            model=run.record["model"], reason=info[claim_id].get("reason") or "",
            review_reason=verdict["reason"],
            topic_created=kind == "membership" and target in created,
        )
        record["added"].append({"entry": entry_id, "kind": kind, "page": page,
                                "target": target, "text": text, "quote": verdict["quote"],
                                "quote_page": verdict["quote_page"],
                                "support": info[claim_id]["support"]})
        run.touched.add(page)

    for page, topics in result["assigned"].items():
        for topic in topics:
            claim_id = claim_of.get(("membership", page, topic))
            if claim_id is not None:
                add("membership", page, topic, f"[[{topic}]]", claim_id)
    for link in filtered["links"]:
        line = result["written_lines"].get(link["id"])
        if line is not None:
            add("link", link["source"], link["target"], line, claim_of[("link", link["id"])])
    lconn.commit()
    _save_pending(wiki, lconn, run)
    _finish_proposal(proposal, run, calls)


def _finish_proposal(proposal: dict, run: _Run, calls) -> None:
    # 主题清单中本轮新列出、但没有成员通过全部核对的主题不创建，列入变更记录。
    proposed = {item["slug"] for item in proposal.get("topics") or [] if item.get("members")}
    run.record["uncreated_topics"] = [
        {"slug": topic["slug"], "title": topic["title"],
         "reason": "没有成员通过全部核对" if topic["slug"] in proposed else "没有页面被归入"}
        for topic in proposal.get("candidate_topics") or []
        if topic["slug"] not in run.record["created_topics"]
    ]
    proposal.update(status="auto", run_id=run.id, stages=list(calls.stats.values()))
    org._save(proposal)


def _refresh_hashes(wiki: Wiki, lconn, touched: set[str], unreviewed: set[int]) -> None:
    """本轮机器自己改过的页面：依据取自这些页面、且仍能找到依据原文的条目更新哈希，
    避免把机器自己的写入当成之后的内容变化。未复核的条目保持旧哈希，下次继续复核。"""
    for entry in ledger.active_entries(lconn):
        if entry["quote_page"] not in touched or entry["id"] in unreviewed:
            continue
        page = wiki.pages.get(entry["quote_page"])
        if page is not None and page.is_visible and quote_location(entry["quote"], [page]):
            ledger.update_quote(lconn, entry["id"], entry["quote"], page.slug,
                                maintenance.page_hash(page))
    lconn.commit()


# ---------- 批量整理后自动触发 ----------


def after_ingest(echo: Echo, *, locked: bool = False, model: str | None = None) -> dict | None:
    """批量整理材料后的批次自动维护；可用设置 wiki.auto_organize_after_ingest 关闭。
    locked=True 表示调用方已持有 run_lock。不能运行或失败时只报告，不影响整理结果。"""
    try:
        fs = config.pipeline_settings(config.load_settings())
    except config.ConfigError as exc:
        echo(f"自动关联维护未运行：设置不可用（{exc}）")
        return None
    wiki = org.load_wiki()
    if not fs.wiki.auto_organize_after_ingest:
        message = maintenance.hint(wiki)  # 关闭自动维护时沿用手动提示
        if message:
            echo(message)
        return None
    if not any(page.type == "topic" and page.is_visible for page in wiki.pages.values()):
        echo(f"自动关联维护未运行：{AUTO_NO_TOPICS}")
        return None
    if maintenance.load_state() is None:
        echo("自动关联维护未运行：尚无关联维护记录，请先运行一次全库自动重整 "
             "sb wiki organize --auto")
        return None
    count = len(maintenance.pending(wiki))
    if not count:
        return None
    echo(f"有 {count} 页待关联：批量整理后自动运行批次关联维护，通过核对的条目直接写入"
         "（可在变更记录中撤销；设置 wiki.auto_organize_after_ingest 可关闭）")
    try:
        if locked:
            return run_auto_locked(echo, org.BATCH_SAMPLES, True, model)
        return run_auto(echo, batch=True, model=model)
    except org.OrganizeError as exc:
        echo(f"自动关联维护未完成：{exc}")
        return None


# ---------- 变更记录、撤销、屏蔽 ----------


def _ledger():
    try:
        return ledger.connect()
    except ledger.LedgerError as exc:
        raise org.OrganizeError(str(exc)) from exc


def list_runs() -> list[dict]:
    if not ledger.ledger_path().exists():
        return []
    lconn = _ledger()
    try:
        return ledger.list_runs(lconn)
    finally:
        lconn.close()


def get_run(run_id: str) -> dict:
    lconn = _ledger()
    try:
        run = ledger.get_run(lconn, run_id)
        if run is None:
            raise org.OrganizeError("变更记录不存在")
        run["entries"] = ledger.run_entries(lconn, run_id)
        return run
    finally:
        lconn.close()


def undo(run_id: str, echo: Echo = lambda _: None, today: date | None = None) -> dict:
    """整批撤销：只撤该批写入、仍由机器维护且页面上文本未被改动的条目；冲突逐条报告。
    该批新建的主题页保留（删除文件需用户同意），在记录中列出。"""
    try:
        with run_lock():
            return _undo(run_id, echo, today or date.today())
    except RunLocked as exc:
        raise org.OrganizeError(LOCKED) from exc
    except OpsError as exc:
        raise org.OrganizeError(str(exc)) from exc


def _undo(run_id: str, echo: Echo, today: date) -> dict:
    lconn = _ledger()
    try:
        target_run = ledger.get_run(lconn, run_id)
        if target_run is None:
            raise org.OrganizeError("变更记录不存在")
        if target_run["kind"] not in ("auto_full", "auto_batch"):
            raise org.OrganizeError("只能撤销自动整理的批次")
        if target_run["record"].get("undone_by"):
            raise org.OrganizeError(f"该批次已由 {target_run['record']['undone_by'][:8]} 撤销")
        run = _Run(uuid4().hex, "undo")
        run.record["undoes"] = run_id
        ledger.start_run(lconn, run.id, "undo")
        wiki = org.load_wiki()
        for entry in ledger.run_entries(lconn, run_id):
            if entry["status"] != ledger.ACTIVE:
                run.record["conflicts"].append({**_brief(entry), "reason": (
                    f"已不由机器维护（{entry['status']}：{entry['ended_reason']}），未处理")})
                continue
            page = wiki.pages.get(entry["page"])
            problem = ("页面不存在" if page is None
                       else None if written_present(page, entry)
                       else "写入的文本已被修改或删除")
            problem = problem or remove_written(wiki, entry)
            if problem is not None:
                _end(lconn, run, entry, "human", f"{problem}，未撤销，按人写的对待", "conflicts")
                continue
            _end(lconn, run, entry, "undone", "整批撤销", "removed")
            run.touched.add(entry["page"])
            wiki.reload_pages()
        rebuild_derived(wiki)
        wiki.reload_pages()
        for slug in target_run["record"].get("created_topics") or []:
            topic = wiki.pages.get(slug)
            if topic is not None and not topic_members(wiki, topic):
                run.record["empty_topics"].append(slug)
        if run.record["empty_topics"]:
            run.record["notes"].append(
                "该批新建的主题页保留为空主题（删除文件需要你确认）："
                + "、".join(run.record["empty_topics"]))
        # 撤销改动过的页面记为已维护，避免下一次批次维护立刻重新生成同样的条目。
        maintenance.mark(wiki, slugs=run.touched & set(maintenance.current(wiki)))
        lines = [f"撤销 [[{entry['page']}]] → [[{entry['target']}]]"
                 for entry in run.record["removed"]]
        lines += [f"未撤销 [[{entry['page']}]] → [[{entry['target']}]]：{entry['reason']}"
                  for entry in run.record["conflicts"]]
        wiki.append_log(today, "organize", f"撤销自动整理 {run_id[:8]}", lines or ["无改动"])
        target_run["record"]["undone_by"] = run.id
        ledger.finish_run(lconn, run_id, target_run["record"], target_run["status"])
        run.record["counts"] = {}
        ledger.finish_run(lconn, run.id, run.record)
        echo(f"撤销批次 {run_id[:8]}：恢复 {len(run.record['removed'])} 条，"
             f"冲突 {len(run.record['conflicts'])} 条")
        return {"id": run.id, **run.record}
    finally:
        lconn.close()


def block(entry_id: int, echo: Echo = lambda _: None, today: date | None = None) -> dict:
    """屏蔽一条机器写入：撤除（页面上文本未被改动时）并设为人工禁止关联，之后不再写回。"""
    try:
        with run_lock():
            return _block(entry_id, echo, today or date.today())
    except RunLocked as exc:
        raise org.OrganizeError(LOCKED) from exc
    except OpsError as exc:
        raise org.OrganizeError(str(exc)) from exc


def _block(entry_id: int, echo: Echo, today: date) -> dict:
    lconn = _ledger()
    try:
        entry = ledger.get_entry(lconn, entry_id)
        if entry is None:
            raise org.OrganizeError("来源记录中没有这条写入")
        wiki = org.load_wiki()
        if entry["page"] not in wiki.pages or entry["target"] not in wiki.pages:
            raise org.OrganizeError("相关页面已不存在，无法设置禁止关联")
        run = _Run(uuid4().hex, "block")
        ledger.start_run(lconn, run.id, "block")
        if entry["status"] == ledger.ACTIVE:
            problem = remove_written(wiki, entry)
            if problem is None:
                run.record["removed"].append({**_brief(entry), "reason": "用户屏蔽"})
            else:
                run.record["conflicts"].append({**_brief(entry), "reason": problem})
        try:
            set_relation(wiki, entry["page"], entry["target"], "block",
                         reason=f"屏蔽自动整理写入（记录 #{entry_id}）", today=today)
        except WikiError as exc:
            raise org.OrganizeError(f"设置禁止关联失败：{exc}") from exc
        ledger.end_entry(lconn, entry_id, "blocked", run.id, "用户屏蔽")
        run.record["notes"].append(f"[[{entry['page']}]] 与 [[{entry['target']}]] 设为禁止关联")
        run.record["counts"] = {}
        ledger.finish_run(lconn, run.id, run.record)
        echo(f"已屏蔽 #{entry_id}：{entry['page']} ↔ {entry['target']}"
             + ("（已撤除）" if run.record["removed"] else ""))
        return {"id": run.id, **run.record}
    finally:
        lconn.close()


def run_time(run: dict) -> str:
    try:
        return datetime.fromisoformat(run["created_at"]).astimezone(UTC).strftime(
            "%Y-%m-%d %H:%M")
    except (KeyError, ValueError):
        return str(run.get("created_at") or "")
