"""CLI 与 Web 共用的运维流程：完整运行（带进程间锁）、编入 wiki、应用信源 trust 建议（ADR 0013）。

每个流程通过 echo 回调输出进度文字：CLI 传 typer.echo，Web 后台任务传任务日志。
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from secondbrain import config, db, ingest
from secondbrain.bibliography import apply_bibliography, entry_bibliography
from secondbrain.llm.base import LLMError, Usage, make_backend
from secondbrain.llm.usage import record_call
from secondbrain.net import HttpClient
from secondbrain.pipeline.run import RunReport, run_pipeline
from secondbrain.profile.loader import load_profile
from secondbrain.wiki.store import open_wiki

Echo = Callable[[str], None]
OK, FAIL, WARN = "✓", "✗", "!"
RUN_LANES = {
    "must_read": "必读",
    "worth_it": "值得读",
    "refresher": "温故",
    "serendipity": "意外",
    "deferred": "顺延的深读",
    "fyi": "速览",
    "archived": "归档",
}


NO_SOURCES = "还没有启用的信源，去 /sources 添加（信源目录里可以逐个预览、添加）"


def active_sources(sources: list) -> list:
    """会被抓取的信源：启用且不是 needs_scraper。"""
    return [s for s in sources if s.enabled and not s.needs_scraper]


class OpsError(Exception):
    """配置、后端或锁的问题；消息可直接展示给用户。"""


def _require_active(conn, item_id: int) -> None:
    try:
        db.require_canonical(conn, item_id)
    except ValueError as exc:
        raise OpsError(str(exc)) from exc
    if db.is_trashed(conn, item_id):
        raise OpsError("材料已回收，请先恢复后再处理")


class RunLocked(OpsError):
    """已有一次 sb run（CLI、定时任务或 Web）在运行。"""


# ---------- 进程间锁 ----------


def lock_path() -> Path:
    return config.data_dir() / "run.lock"


@contextmanager
def run_lock(path: Path | None = None) -> Iterator[None]:
    """非阻塞的排他锁（fcntl.flock）。进程退出或崩溃时内核自动释放，不会留下死锁。"""
    path = path or lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.close()
        raise RunLocked(f"已有 sb run 在运行（锁 {path}），本次不执行") from exc
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


def is_running(path: Path | None = None) -> bool:
    try:
        with run_lock(path):
            return False
    except RunLocked:
        return True


# ---------- 完整运行（sb run） ----------


def _settings():
    try:
        settings = config.load_settings()
        return settings, config.pipeline_settings(settings), config.fetch_settings(settings)
    except (config.ConfigError, OSError, ValueError) as exc:
        raise OpsError(str(exc)) from exc


def _backend(settings, fs):
    """按 API key 计费的后端（deepseek、fake）的构造点；ChatGPT 套餐见 llm_backend_for。"""
    name = config.llm_backend(settings)
    try:
        return name, make_backend(name, fs.llm, os.environ.get("DEEPSEEK_API_KEY"))
    except LLMError as exc:
        raise OpsError(str(exc)) from exc


def select_backend(settings, fs, model: str | None = None):
    """所有 LLM 路径共用的后端（ADR 0038）：返回 (后端名, 后端, 按后端调整后的 fs)。
    选了 ChatGPT 套餐时 fs 的 cheap / strong 都换成所选模型、价格表为空（不按 token 计价）。
    构造失败抛出 OpsError，不切换到其他后端。"""
    name, fs, account = llm_destination(settings, fs, model)
    return name, llm_backend_for(name, settings, fs, account, override=bool(model)), fs


class CallLimit:
    """ChatGPT 套餐下 sb run 的调用数上限（run.plan_max_calls，ADR 0038）：达到上限后不再发起
    调用，之后的调用直接报错（各阶段照常记为失败），运行结束时记入失败提醒。
    线程安全（L1 / L2 并发）。"""

    def __init__(self, backend, limit: int):
        self.backend, self.limit = backend, limit
        self.name = backend.name
        self.calls = 0
        self.exhausted = False
        self._lock = threading.Lock()

    def model_name(self, tier):
        return self.backend.model_name(tier)

    def ping(self):
        return self.backend.ping()

    def complete_json(self, messages, schema, tier):
        with self._lock:
            if self.calls >= self.limit:
                self.exhausted = True
                raise LLMError(f"调用数达到上限 run.plan_max_calls={self.limit}，未发起本次调用")
            self.calls += 1
        return self.backend.complete_json(messages, schema, tier)


RUN_STAGES = ["抓取", "L1 粗筛", "L2 精读", "回补", "分级"]


def _settle_alert(r: RunReport, limiter: CallLimit | None, backend_name: str) -> None:
    """LLM 原因（额度、账号、资源上限、调用失败）使本次运行未完成时记入提醒；完整完成时清除。"""
    from secondbrain import run_alert

    if limiter is not None and limiter.exhausted:
        r.errors.append(f"调用数达到上限 run.plan_max_calls={limiter.limit}，"
                        "之后的调用未发起")
    messages = ([r.aborted] if r.aborted else []) + list(r.errors)
    if not messages:
        run_alert.clear()
        return
    unfinished = []
    if r.l1_failed:
        unfinished.append(f"L1 粗筛 {r.l1_failed}/{r.l1_selected} 条")
    if r.aborted:
        unfinished.append("L2 精读、回补与分级（未执行）")
    elif r.l2_failed:
        unfinished.append(f"L2 精读 {r.l2_failed}/{r.l2_selected} 条")
    if any(message.startswith("回补") for message in r.errors):
        unfinished.append("回补")
    first = messages[0]
    stage = ("L2 精读" if first is r.aborted or first.startswith("L2")
             else "L1 粗筛" if first.startswith("L1") else "回补" if first.startswith("回补")
             else "运行")
    category = ("limit" if limiter is not None and limiter.exhausted
                else run_alert.classify(first))
    run_alert.record(category=category, reason=first, stage=stage,
                     unfinished=unfinished or ["部分条目"], backend=backend_name)


def run_once(
    echo: Echo, *, limit: int | None = None, no_fetch: bool = False, all_time: bool = False
) -> RunReport:
    """抓取 → L0 → L1 → L2 → 分级，写入当天 digest。持有 run 锁期间执行。
    all_time：抓取不按 max_age_days 截断、L0 不排除超出时间窗的新条目（ADR 0016）。

    后端与其他 LLM 路径相同（ADR 0038），失败不切换后端；因 LLM 原因未完成时记入
    run_alert（Web 显示提醒条），完整完成时清除。"""
    from secondbrain import run_alert

    config.load_env()
    settings, fs, fetch_fs = _settings()
    try:
        backend_name, backend, fs = select_backend(settings, fs)
    except OpsError as exc:
        run_alert.record(category=run_alert.classify(str(exc)), reason=str(exc), stage="启动",
                         unfinished=list(RUN_STAGES), backend=config.llm_backend(settings))
        raise
    limiter = None
    if backend_name == PLAN_BACKEND:
        backend = limiter = CallLimit(backend, fs.run.plan_max_calls)
    with run_lock():
        profile_file, created = config.ensure_profile()
        if created:
            echo(f"{WARN} 已从 example 生成 {profile_file}，请按自己的情况修改")
        profile = load_profile(profile_file)
        for warning in profile.warnings:
            echo(f"{WARN} profile：{warning}")
        echo(f"LLM 后端：{backend_name}；profile 解析到 {len(profile.domains)} 个领域")
        if all_time:
            echo("不限时间窗：只去重，信源与 L0 都不按时间窗排除")
        try:
            sources = config.load_sources()
        except config.ConfigError as exc:
            raise OpsError(str(exc)) from exc
        if not active_sources(sources):
            echo(NO_SOURCES)  # 空信源：友好提示，不抓取、不调用 LLM（ADR 0018）
            return RunReport()

        conn = db.connect()
        added = 0
        failed = []
        try:
            if not no_fetch:
                with HttpClient(fetch_fs) as client:
                    results = ingest.fetch_sources(
                        conn, sources, client, fetch_fs, limit=fs.run.fetch_limit, all_time=all_time
                    )
                added = sum(r.added for r in results)
                failed = [r for r in results if r.status == "failed"]
                echo(f"抓取：新增 {added} 条，失败 {len(failed)} 个信源")
                for r in failed:
                    echo(f"  {FAIL} {r.source_id}：{r.message}")
            now = datetime.now(UTC)
            report = run_pipeline(
                conn,
                fs,
                backend,
                profile,
                limit=limit,
                now=now,
                today=datetime.now().date(),
                clock=lambda: datetime.now(UTC),
                wiki=open_wiki(config.wiki_dir(), config.raw_dir()),
                all_time=all_time,
            )
        finally:
            conn.close()

    r = report
    r.fetch_added = added
    r.fetch_failures = len(failed)
    rejected = "，".join(f"{k} {v}" for k, v in r.l0_rejected.most_common()) or "无"
    echo(f"L0：检查 {r.l0_checked} 条，排除 {sum(r.l0_rejected.values())} 条（{rejected}）")
    echo(f"L1：送入 {r.l1_selected} 条，完成 {r.l1_assessed} 条，失败 {r.l1_failed} 条")
    echo(f"L2：选中 {r.l2_selected} 条，完成 {r.l2_assessed} 条，失败 {r.l2_failed} 条")
    if r.backfill_screened or r.backfill_picked:
        echo(
            f"回补：粗筛 {r.backfill_screened} 条，选中 {r.backfill_picked} 条，"
            f"放入温故 {r.backfill_placed} 条"
        )
    _settle_alert(r, limiter, backend_name)
    for error in r.errors:
        echo(f"  {FAIL} {error}")
    echo(f"本次 LLM 调用 {r.calls} 次，" + ("ChatGPT 套餐内（不按 token 计价）" if limiter
                                         else f"估算费用 ${r.cost_usd:.4f}"))
    if r.aborted:
        echo(f"{FAIL} {r.aborted}")
        return r
    lanes = "，".join(f"{label} {r.lanes[k]}" for k, label in RUN_LANES.items() if r.lanes[k])
    echo(f"分级：{lanes or '无新条目'}")
    echo(
        f"今日已排 {r.minutes_used} / {fs.daily_budget_minutes} 分钟；"
        f"积压必读 {r.backlog_kept} 条，降级 {r.backlog_demoted} 条"
    )
    return r


# ---------- 编入 wiki ----------


@dataclass
class IngestSummary:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    cost: float = 0.0
    failures: int = 0
    pages: int = 0  # wiki 现有页面数
    errors: list[str] = field(default_factory=list)
    cached: list[int] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    # ChatGPT 套餐不按 token 计价（ADR 0036）：billing 为 "plan" 时 cost 恒为 0，看调用数与 token。
    billing: str = "usd"
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def cost_text(self) -> str:
        if self.billing == "plan":
            return (f"套餐内（不按 token 计价）：{self.calls} 次调用，输入 {self.prompt_tokens} / "
                    f"输出 {self.completion_tokens} tokens")
        return f"估算费用 ${self.cost:.4f}"


PLAN_BACKEND = config.PLAN_LLM_BACKEND


def llm_destination(settings, fs, model: str | None = None):
    """所有 LLM 调用（sb run 的 L1 / L2、材料整理、知识同步、关联整理、速读、重整等）的后端，
    唯一来源是 config.llm_backend（ADR 0038）。返回 (后端名, 调整后的 fs, ChatGPT 账号)。

    选了 ChatGPT 套餐时 cheap 与 strong 用同一个模型（ADR 0032 的约定）；model 给出时按次覆盖，
    须在当前账号的模型目录中。没有选 ChatGPT 时不接受 model。"""
    if config.llm_backend(settings) != PLAN_BACKEND:
        if model:
            raise OpsError("--model 只用于 ChatGPT 套餐后端（设置中 llm.backend 为 chatgpt 时）")
        return config.llm_backend(settings), fs, ""
    from secondbrain.llm.chatgpt_auth import Accounts

    accounts = Accounts()
    account, selected = accounts.selection()
    if model:
        profile = next((p for p in accounts.profiles() if p["id"] == account), None)
        choices = [choice["id"] for choice in (profile or {}).get("models", [])]
        if model not in choices:
            raise OpsError(
                f"模型 {model} 不在当前 ChatGPT 账号的模型目录中"
                + (f"（可用：{'、'.join(choices)}）" if choices else "（目录为空）")
                + "；可在本机 Web 设置中刷新模型列表"
            )
    model = model or selected
    llm = fs.llm.model_copy(update={"models": {"cheap": model, "strong": model}})
    return PLAN_BACKEND, fs.model_copy(update={"llm": llm, "pricing": {}}), account


def llm_backend_for(destination: str, settings, fs, account: str, *, override: bool = False):
    """按 llm_destination 的结果构造后端；失败抛出 OpsError，不切换到其他后端。
    ChatGPT 套餐经现有 Accounts 接口取账号（无人值守进程同样如此），不另读凭据。"""
    if destination != PLAN_BACKEND:
        return _backend(settings, fs)[1]
    from secondbrain.llm.chatgpt import ChatGPTBackend
    from secondbrain.llm.chatgpt_auth import Accounts

    profile = next((p for p in Accounts().profiles() if p["id"] == account), None)
    if not account or profile is None or not profile["connected"]:
        raise OpsError("ChatGPT 账号未连接或凭据缺失：请在本机 Web 设置中连接并选择账号")
    try:
        return ChatGPTBackend(fs.llm, account, fs.llm.models["strong"], override=override)
    except LLMError as exc:
        raise OpsError(str(exc)) from exc


def ingest_items(
    ids: list[int], echo: Echo, *, force: bool = False, include_notes: bool = False,
    require_read: bool = False, expected_backend: str | None = None,
    expected_models: dict[str, str] | None = None,
    publish: bool = False,
    expected_account: str | None = None,
    model: str | None = None,
    maintenance_hint: bool = True,
) -> IngestSummary:
    """逐项复用已有模型流程与缓存，共享单次运行费用上限。

    maintenance_hint=False：调用方随后运行批次自动维护（auto_organize.after_ingest），
    待关联提示由它给出，这里不再打印手动提示。

    按设置的 LLM 后端（可为 ChatGPT 套餐，ADR 0038）运行，一次运行内所有调用（检索词、
    相关性判定、整理）都走同一个后端；失败直接报错，不切换后端。"""
    from secondbrain.wiki.ingest import ingest_item, material_input_hash, promote_material
    from secondbrain.wiki.store import WikiError

    summary = IngestSummary()
    config.load_env()
    settings, fs, _ = _settings()
    destination, fs, account_id = llm_destination(settings, fs, model)
    plan = destination == PLAN_BACKEND
    if plan:
        summary.billing = "plan"
    if expected_backend is not None and expected_backend != destination:
        raise OpsError("模型后端已变更，请重新预览并确认")
    if expected_models is not None and expected_models != dict(fs.llm.models):
        raise OpsError("模型已变更，请重新预览并确认")
    if expected_account is not None and expected_account != account_id:
        raise OpsError("ChatGPT 账号已变更，请重新预览并确认")
    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    if not ids:
        summary.pages = len(wiki.pages)
        return summary
    backend = None
    profile = None
    conn = db.connect()

    def account(stage: str, usage: Usage) -> None:
        summary.calls += 1
        summary.prompt_tokens += usage.prompt_tokens if usage else 0
        summary.completion_tokens += usage.completion_tokens if usage else 0
        summary.cost += record_call(
            conn, backend.name, stage, usage, datetime.now(UTC), fs.pricing, fs.pricing_schedule
        )
        conn.commit()
        if summary.cost > fs.run.max_cost_usd:
            message = f"实际费用已超过 run.max_cost_usd=${fs.run.max_cost_usd}，停止"
            conn.execute(
                "UPDATE llm_calls SET error = ? WHERE id = last_insert_rowid()", (message,)
            )
            conn.commit()
            error = LLMError(message)
            error.stage = stage
            error.accounted = True
            raise error

    def fail(item: dict, message: str) -> None:
        echo(f"{FAIL} {item['title']}：{message}")
        summary.errors.append(message)
        summary.failures += 1
        item.update(status="failed", error=message)

    stop = None
    try:
        for iid in dict.fromkeys(ids):
            row = db.item_detail(conn, iid)
            item = {"id": iid, "title": row["title"] if row else str(iid)}
            summary.items.append(item)
            if stop:
                item.update(status="skipped", error=stop)
                continue
            if row is None:
                fail(item, "条目不存在")
                continue
            if db.resolve_material_id(conn, iid) != iid:
                fail(item, "材料已归并，请选择主材料")
                continue
            if db.is_trashed(conn, iid):
                fail(item, "材料已回收，请先恢复后再整理")
                continue
            if require_read and row["reading_state"] != "read":
                fail(item, "材料未读，不能整理")
                continue
            notes = material_notes(iid) if include_notes else ""
            material = wiki.material_page(iid)
            if material is not None and material.meta.get("trashed"):
                fail(item, "知识页已回收，请先恢复后再整理")
                continue
            supported_hashes = {material_input_hash(row, notes, include_notes=include_notes)}
            if (not include_notes and material is not None
                    and "input_includes_notes" not in material.meta):
                # Legacy clean input can still be promoted locally without accessing the backend.
                supported_hashes.add(material_input_hash(row, ""))
            compiled = (
                row["processing_status"] == "processed"
                and material is not None
                and material.meta.get("input_hash") in supported_hashes
            )
            if compiled and not force:
                _require_active(conn, iid)
                if row["reading_state"] == "read" or publish:
                    status = "recorded" if row["reading_state"] == "read" else "curated"
                    summary.updated += [
                        slug for slug in promote_material(wiki, iid, status=status)
                        if slug not in summary.updated
                    ]
                summary.cached.append(iid)
                item["status"] = "cached"
                echo(f"{row['title']}：整理结果未变，复用已有页面（无模型调用）")
                continue
            if not compiled:
                conn.execute("UPDATE items SET processing_status = 'pending' WHERE id = ?", (iid,))
                conn.commit()
            if backend is None:
                try:
                    backend = llm_backend_for(destination, settings, fs, account_id,
                                              override=bool(model))
                except (OpsError, LLMError) as exc:
                    fail(item, str(exc))
                    stop = "后端不可用，未尝试"
                    continue
                profile_file, _ = config.ensure_profile()
                profile = load_profile(profile_file)
            today = datetime.now().date()
            try:
                _, estimate, _ = ingest_item(
                    conn, wiki, backend, profile, row, fs, today,
                    estimate_only=True, user_notes=notes, include_notes=include_notes,
                )
            except (LLMError, WikiError) as exc:
                fail(item, str(exc))
                continue
            if plan:
                echo(f"{row['title']}：ChatGPT 套餐 / {backend.model_name('strong')}，"
                     "不按 token 计价")
            else:
                echo(f"{row['title']}：预估 ${estimate:.4f}")
            if summary.cost + estimate > fs.run.max_cost_usd:
                fail(item, f"预估费用超过上限 run.max_cost_usd=${fs.run.max_cost_usd}，停止")
                stop = "费用预算约束，未尝试"
                continue
            before = summary.cost
            try:
                result, _, _ = ingest_item(
                    conn, wiki, backend, profile, row, fs, today,
                    on_usage=account, user_notes=notes, include_notes=include_notes,
                    publish=publish,
                )
            except LLMError as exc:
                if not getattr(exc, "accounted", False):
                    summary.calls += 1
                    summary.cost += record_call(
                        conn, backend.name, getattr(exc, "stage", "WIKI"), exc.usage,
                        datetime.now(UTC), fs.pricing, fs.pricing_schedule,
                        error=str(exc), model=backend.model_name("strong"),
                    )
                    conn.commit()
                fail(item, str(exc))
                # 用量未知时无法确认剩余预算；不继续发起付费调用。
                if exc.usage is None or summary.cost >= fs.run.max_cost_usd:
                    stop = "无法确认剩余费用预算，未尝试"
                continue
            except (WikiError, OSError) as exc:
                fail(item, str(exc))
                continue
            cost = summary.cost - before
            item.update(status="processed", created=result.created, updated=result.updated,
                        rejected=result.rejected, cost=cost, changes=result.changes)
            summary.created += [s for s in result.created if s not in summary.created]
            summary.updated += [s for s in result.updated if s not in summary.updated]
            echo(f"  新建：{', '.join(result.created) or '无'}")
            echo(f"  更新：{', '.join(result.updated) or '无'}")
            if result.related:
                echo(f"  参考已有页：{result.related['summary']}")
            for line in result.rejected:
                echo(f"  {FAIL} 已拒绝：{line}")
            echo(f"  费用 ${cost:.4f}" if not plan else "  费用：套餐内")
    finally:
        conn.close()
    summary.pages = len(wiki.pages)
    if maintenance_hint and (summary.created or summary.updated):
        from secondbrain.wiki.maintenance import hint

        wiki.reload_pages()
        message = hint(wiki)
        if message:
            echo(message)
    return summary


class ReadingConflict(OpsError):
    """表单读取后笔记或讨论引用有更新。"""


@dataclass(frozen=True)
class ReadingRecord:
    notes: str
    discussion_url: str
    revision: str


def _reading_notes_path(item_id: int) -> Path:
    return config.wiki_dir() / "notes" / f"material-{item_id}-notes.md"


def _read_record(conn, item_id: int, path: Path) -> tuple[ReadingRecord, dict, bytes | None]:
    fields = db.get_ai(conn, item_id, "reading_record") or {}
    if path.with_name(f"material-{item_id}.md").exists():
        open_wiki(config.wiki_dir(), config.raw_dir())  # Existing no-overwrite migration.
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    notes = (raw or b"").decode("utf-8")
    url = fields.get("discussion_url") or ""
    revision = hashlib.sha256(
        repr((item_id, fields.get("revision"), url, raw)).encode("utf-8")
    ).hexdigest()
    return ReadingRecord(notes, url, revision), fields, raw


def reading_record(item_id: int) -> ReadingRecord:
    conn = db.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not db.item_exists(conn, item_id):
            raise OpsError(f"材料不存在：{item_id}")
        return _read_record(conn, item_id, _reading_notes_path(item_id))[0]
    finally:
        conn.close()


def _replace_notes(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(raw)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def material_notes(item_id: int, text: str | None = None) -> str:
    """兼容原有笔记读写接口和 Markdown 路径。"""
    if text is not None:
        return save_reading_record(item_id, notes=text).notes
    return reading_record(item_id).notes


def _discussion_reference(value: str) -> str | None:
    """仅保存公开格式的链接，不请求外部讨论，也不把无效值或凭据带入错误消息。"""
    from urllib.parse import urlsplit

    value = value.strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and "\\" not in value
            and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value)
        )
        _ = parsed.port  # 验证端口格式与范围。
    except ValueError:
        valid = False
    if not valid:
        raise OpsError("讨论链接须为不含账号密码的有效 http(s) 链接")
    return value


def save_reading_record(
    item_id: int,
    *,
    notes: str | None = None,
    discussion_url: str | None = None,
    revision: str | None = None,
    mark_read: bool = False,
    protect_legacy_write: bool = False,
) -> ReadingRecord:
    """本地保存记录；None 字段不修改，空字符串明确清空。"""
    reference = _discussion_reference(discussion_url) if discussion_url is not None else None
    conn = db.connect()
    path = _reading_notes_path(item_id)
    wrote_notes = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not db.item_exists(conn, item_id):
            raise OpsError(f"材料不存在：{item_id}")
        _require_active(conn, item_id)
        record, fields, raw = _read_record(conn, item_id, path)
        modifies_record = notes is not None or discussion_url is not None
        if (revision is not None and revision != record.revision) or (
            protect_legacy_write and modifies_record and revision is None
            and fields.get("versioned_edit")
        ):
            raise ReadingConflict("未保存：已有较新的阅读记录，请核对后再保存。")
        now = datetime.now(UTC)
        if modifies_record:
            fields = {k: v for k, v in fields.items() if not k.startswith("_")}
            if discussion_url is not None:
                fields["discussion_url"] = reference
            fields["revision"] = uuid.uuid4().hex
            if revision is not None:
                fields["versioned_edit"] = True
            db.set_ai(conn, item_id, "reading_record", fields, None, now)
        if notes is not None and notes != record.notes:
            _replace_notes(path, notes.encode("utf-8"))
            wrote_notes = True
        record = _read_record(conn, item_id, path)[0]
        if mark_read:
            db.mark_read(conn, item_id, now)  # 同一次提交登记状态和讨论引用。
        else:
            conn.commit()
        return record
    except Exception:
        if wrote_notes:
            if raw is None:
                path.unlink(missing_ok=True)
            else:
                _replace_notes(path, raw)
        raise
    finally:
        conn.close()


def register_read(
    item_id: int,
    echo: Echo | None = None,
    *,
    notes: str | None = None,
    discussion_url: str | None = None,
    force: bool = False,
    revision: str | None = None,
    protect_legacy_write: bool = False,
) -> dict:
    """仅登记外部阅读；兼容旧参数，整理须另行发起。"""
    if notes is None and discussion_url is None and revision is None:
        conn = db.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if not db.item_exists(conn, item_id):
                raise OpsError(f"材料不存在：{item_id}")
            _require_active(conn, item_id)
            db.mark_read(conn, item_id, datetime.now(UTC))
        finally:
            conn.close()
        return {"item_id": item_id, "revision": None, "ingest": None, "cached": False}
    record = save_reading_record(
        item_id, notes=notes, discussion_url=discussion_url, revision=revision, mark_read=True,
        protect_legacy_write=protect_legacy_write,
    )
    return {"item_id": item_id, "revision": record.revision, "ingest": None, "cached": False}


# ---------- 信源 trust 建议 ----------


def ensure_sources_file() -> tuple[Path, bool]:
    """返回 (config/sources.yaml, 是否刚初始化)；初始关注为空，已有文件不动。"""
    target = config.config_dir() / "sources.yaml"
    if target.exists():
        return target, False
    from secondbrain import sources_file

    sources_file.write("sources: []\n")
    return target, True


def edit_sources(edit) -> list:
    """按文本编辑 config/sources.yaml（保留注释）：不存在时先初始化空关注清单，
    edit(text) 返回新文本，校验通过后原子写入（ADR 0018）。"""
    from secondbrain import sources_file
    from secondbrain.source_management import source_lock

    with source_lock():
        path, _ = ensure_sources_file()
        return sources_file.write(edit(path.read_text(encoding="utf-8")))


# ---------- 深度速读与补前置（M8，ADR 0015） ----------

NO_TRANSCRIPT = "no_transcript"


@dataclass
class SummaryOutcome:
    data: dict
    cached: bool
    cost: float = 0.0


def _record(conn, backend, fs, calls, now) -> float:
    total = 0.0
    for stage, usage in calls:
        if usage is not None:
            total += record_call(
                conn, backend.name, stage, usage, now, fs.pricing, fs.pricing_schedule
            )
    return total


def _peak_guard(estimate: float, fs, now: datetime) -> float:
    """预估按高峰全价；当前不是高峰时乘以 off_peak_multiplier 再与 run.max_cost_usd 比较。"""
    from secondbrain.llm.usage import is_peak

    actual = (
        estimate
        if is_peak(now, fs.pricing_schedule)
        else estimate * (fs.pricing_schedule.off_peak_multiplier)
    )
    if actual > fs.run.max_cost_usd:
        raise OpsError(f"预估费用 ${actual:.3f} 超过上限 run.max_cost_usd=${fs.run.max_cost_usd}")
    return actual


def deep_summary(item_id: int, echo: Echo, *, force: bool = False) -> SummaryOutcome:
    """深度速读：已有结果直接返回（force 时重新生成）。读全文，长内容分块 map-reduce。"""
    from secondbrain.pipeline.run import system_prompt
    from secondbrain.pipeline.summary import deep_summary as run_summary
    from secondbrain.pipeline.summary import estimate_summary_cost
    from secondbrain.wiki.loop import related_knowledge

    config.load_env()
    settings, fs, _ = _settings()
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            raise OpsError(f"条目不存在：{item_id}")
        _require_active(conn, item_id)
        cached = db.get_ai(conn, item_id, "summary")
        if cached and not force:
            echo(f"已有深度速读（{cached['_created_at']}），直接显示")
            return SummaryOutcome(cached, cached=True)
        if row["extract_method"] == NO_TRANSCRIPT or not (row["content"] or row["summary"]):
            raise OpsError("该条目没有正文（或视频没有字幕），无法速读")
        now = datetime.now(UTC)
        name, backend, fs = select_backend(settings, fs)
        estimate = _peak_guard(estimate_summary_cost(len(row["content"] or ""), fs), fs, now)
        echo(f"{row['title']}：" + ("ChatGPT 套餐，不按 token 计价" if name == PLAN_BACKEND
                                     else f"预估 ${estimate:.4f}"))
        profile_file, _ = config.ensure_profile()
        wiki = open_wiki(config.wiki_dir(), config.raw_dir())
        known = related_knowledge(wiki, [row], fs.l1.item_chars, fs.wiki.related_max_chars)
        system = system_prompt("summary_system", load_profile(profile_file))
        result = run_summary(backend, system, row, fs, known, progress=echo)
        cost = _record(conn, backend, fs, result.calls, now)
        conn.commit()
        if result.response is None:
            raise OpsError(f"{result.error}（已花费约 ${cost:.4f}）")
        data = result.response.model_dump()
        db.set_ai(conn, item_id, "summary", data, backend.model_name("strong"), now)
        conn.commit()
        echo(f"完成，费用 ${cost:.4f}")
        return SummaryOutcome(db.get_ai(conn, item_id, "summary"), cached=False, cost=cost)
    finally:
        conn.close()


@dataclass
class PrereqEntry:
    name: str
    why: str = ""
    page_slug: str | None = None  # wiki 中已有的页面
    page_title: str | None = None
    explanation: str | None = None  # AI 生成的讲解（wiki 中没有时）
    explainers: list[dict] = field(default_factory=list)  # 已入库的讲解类条目


@dataclass
class PrereqReport:
    entries: list[PrereqEntry]
    cost: float = 0.0
    generated: int = 0  # 本次新生成的讲解数


def _prereq_key(name: str) -> str:
    """去重用的轻量归一：小写、去首尾空白、去掉末尾复数 s（induction heads ≡ induction head）。"""
    key = name.strip().lower()
    return key[:-1] if len(key) > 3 and key.endswith("s") else key


def prereq_names(conn, item_id: int) -> list[tuple[str, str]]:
    """前置知识 [(名字, 为什么需要)]：已有深度速读时只用速读的（更具体、带 why），
    否则用 L2 的 prerequisites；按名字轻量归一后去重。"""
    summary = db.get_ai(conn, item_id, "summary")
    if summary is not None:
        pairs = [(p["name"].strip(), p.get("why", "")) for p in summary.get("prerequisites", [])]
    else:
        l2 = db.item_assessment(conn, item_id, "L2") or {}
        pairs = [(name.strip(), "") for name in l2.get("prerequisites", [])]
    merged: dict[str, tuple[str, str]] = {}
    for name, why in pairs:
        if name:
            merged.setdefault(_prereq_key(name), (name, why))
    return list(merged.values())


def find_explainers(conn, item_id: int, name: str, limit: int) -> list[dict]:
    """已入库条目中讲这个知识点的 explainer / survey / tutorial（标题或 L1 topics 匹配）。"""
    from secondbrain.llm.schemas import REFRESHER_TYPES

    if limit <= 0:
        return []
    target = name.lower()
    l1 = db.latest_assessments(conn, "L1")
    ids = [i for i, a in l1.items() if i != item_id and a.get("content_type") in REFRESHER_TYPES]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, title, url FROM items i WHERE id IN ({marks})"
        " AND NOT EXISTS (SELECT 1 FROM material_lifecycle m"
        " WHERE m.item_id = i.id AND m.trashed = 1) ORDER BY id DESC", ids
    ).fetchall()
    found = []
    for r in rows:
        topics = [t.replace("-", " ").lower() for t in l1[r["id"]].get("topics", [])]
        if target in r["title"].lower() or any(t == target or target in t for t in topics):
            found.append({"id": r["id"], "title": r["title"], "url": r["url"]})
            if len(found) >= limit:
                break
    return found


def prerequisites(item_id: int, echo: Echo, *, force: bool = False) -> PrereqReport:
    """补前置：已有知识页给链接；缺少的讲解用一次 strong 调用批量生成并缓存。"""
    from secondbrain.pipeline.summary import STAGE_PREREQ, estimate_prereq_cost, explain_prereqs

    config.load_env()
    settings, fs, _ = _settings()
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            raise OpsError(f"条目不存在：{item_id}")
        _require_active(conn, item_id)
        wiki = open_wiki(config.wiki_dir(), config.raw_dir())
        entries = []
        for name, why in prereq_names(conn, item_id):
            entry = PrereqEntry(name, why)
            page = wiki.find(name)
            if page is not None and not page.meta.get("trashed"):
                entry.page_slug, entry.page_title = page.slug, page.title
            entry.explainers = find_explainers(
                conn, item_id, name, fs.summary.explainers_per_prereq
            )
            entries.append(entry)
        report = PrereqReport(entries)
        if not entries:
            echo("没有前置知识（L2 与深度速读都没有列出）")
            return report
        cache = (db.get_ai(conn, item_id, "prereq") or {}).get("explanations", {})
        missing = [e for e in entries if e.page_slug is None]
        need = missing if force else [e for e in missing if e.name not in cache]
        if need:
            now = datetime.now(UTC)
            name, backend, fs = select_backend(settings, fs)
            estimate = _peak_guard(estimate_prereq_cost(len(need), fs), fs, now)
            echo(f"为 {len(need)} 个知识点生成讲解：" + (
                "ChatGPT 套餐，不按 token 计价" if name == PLAN_BACKEND
                else f"预估 ${estimate:.4f}"))
            needs = [{"name": e.name, "why": e.why} for e in need]
            try:
                generated, usage = explain_prereqs(backend, row, needs)
            except LLMError as exc:
                report.cost = _record(conn, backend, fs, [(STAGE_PREREQ, exc.usage)], now)
                conn.commit()
                raise OpsError(str(exc)) from exc
            report.cost = _record(conn, backend, fs, [(STAGE_PREREQ, usage)], now)
            report.generated = len(generated)
            cache = {**cache, **generated}
            model = backend.model_name("strong")
            db.set_ai(conn, item_id, "prereq", {"explanations": cache}, model, now)
            conn.commit()
        for e in missing:
            e.explanation = cache.get(e.name)
        return report
    finally:
        conn.close()


def save_prereq_page(item_id: int, name: str) -> tuple[str, bool]:
    """把前置讲解存为概念页，不调用模型；保留来源，已存在则返回其稳定路径。"""
    import hashlib

    from secondbrain.wiki.ingest import _append_machine
    from secondbrain.wiki.store import Page, WikiError, add_list_items, new_meta, slugify

    wiki = open_wiki(config.wiki_dir(), config.raw_dir())
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        _require_active(conn, item_id)
        existing = wiki.find(name)
        if existing is not None:
            if existing.meta.get("trashed"):
                raise OpsError("该知识页已在回收区，请先恢复")
            return existing.slug, False
        cache = (db.get_ai(conn, item_id, "prereq") or {}).get("explanations", {})
    finally:
        conn.close()
    if row is None:
        raise OpsError(f"条目不存在：{item_id}")
    explanation = cache.get(name)
    if not explanation:
        raise OpsError(f"还没有「{name}」的讲解，请先点「补前置」")
    try:
        slug = slugify(name)
    except WikiError:  # 中文等无法转成 slug 的名字
        slug = "concept-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    if slug in wiki.pages and wiki.pages[slug].meta.get("trashed"):
        raise OpsError("同名知识页已在回收区，请先恢复")
    today = datetime.now().date()
    summary = explanation.replace("\n", " ").strip()[:80]
    meta = new_meta(
        name,
        "concept",
        today,
        summary=summary,
        sources=[item_id],
    )
    meta["generated_by"] = "wiki_ingest"
    meta["knowledge_status"] = "recorded" if row["reading_state"] == "read" else "draft"
    page = Page(slug, meta, f"# {name}\n\n## 个人笔记\n")
    _append_machine(page, item_id, explanation.strip(), wiki=wiki)
    page.body = add_list_items(page.body, "来源", [f"[{row['title']}]({row['url']})"])
    wiki.save_page(page)
    wiki.rebuild_index()
    wiki.append_log(today, "prereq", name, [f"新建 [[{slug}]]（AI 讲解，来源 #{item_id}）"])
    return slug, True


# ---------- 运维页设置（M10，ADR 0017） ----------

KEY_NAMES = {"deepseek": "DEEPSEEK_API_KEY"}


def ping() -> dict:
    """测试连接：当前后端 + cheap 模型的极小调用，记入用量（stage PING）。
    返回 {ok, backend, model, ms, error}；error 只含错误类型 / 状态码。"""
    import time as time_mod

    config.load_env()
    settings, fs, _ = _settings()
    name = config.llm_backend(settings)
    model = fs.llm.models["cheap"] if name != "fake" else "fake-cheap"
    try:
        _, backend, fs = select_backend(settings, fs)
    except OpsError as exc:
        return {"ok": False, "backend": name, "model": model, "ms": 0, "error": str(exc)}
    start = time_mod.monotonic()
    try:
        usage = backend.ping()
    except LLMError as exc:
        ms = round((time_mod.monotonic() - start) * 1000)
        return {"ok": False, "backend": name, "model": model, "ms": ms, "error": str(exc)}
    ms = round((time_mod.monotonic() - start) * 1000)
    conn = db.connect()
    try:
        now = datetime.now(UTC)
        record_call(conn, backend.name, "PING", usage, now, fs.pricing, fs.pricing_schedule)
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "backend": name, "model": backend.model_name("cheap"), "ms": ms}


def _example_llm() -> dict:
    path = config.config_dir() / "settings.example.yaml"
    return (config._read_mapping(path).get("llm") or {}) if path.is_file() else {}


def save_llm_choice(cheap: str, strong: str, backend: str) -> list[str]:
    """把模型 / 后端写进 config/settings.yaml：与 example 相同的键从文件中删除，
    不同的才写入（不复制整份 example）。返回改动说明。"""
    merged = config.pipeline_settings(config.load_settings())
    prices = set(merged.pricing)
    for model in (cheap, strong):
        if model not in prices:
            raise OpsError(f"未知模型：{model}（应为价格表中的模型）")
    if backend not in config.KNOWN_LLM_BACKENDS:
        raise OpsError(f"未知后端：{backend}")
    if (backend == PLAN_BACKEND
            and config.configured_llm_backend(config.load_settings()) != PLAN_BACKEND):
        raise OpsError("ChatGPT 套餐请在「ChatGPT 套餐」区连接账号并选择模型后启用")
    example = _example_llm()
    defaults = example.get("models") or {}
    user = config.user_settings()
    llm = dict(user.get("llm") or {})
    models = dict(llm.get("models") or {})
    changes = []
    for key, value in (("cheap", cheap), ("strong", strong)):
        if value == defaults.get(key):
            models.pop(key, None)
        else:
            models[key] = value
        changes.append(f"{key} = {value}")
    # 后端只有一个开关（llm.backend，ADR 0038）：旧键 wiki_backend 一并去掉。
    user.pop(config.LEGACY_PLAN_KEY, None)
    if backend == (example.get("backend") or config.DEFAULT_LLM_BACKEND):
        llm.pop("backend", None)
    else:
        llm["backend"] = backend
    changes.append(f"backend = {backend}")
    _store_llm(user, llm, models)
    return changes


def reset_llm_choice() -> None:
    """恢复默认：从 config/settings.yaml 删除 llm.models.cheap / strong 与 llm.backend。"""
    user = config.user_settings()
    llm = dict(user.get("llm") or {})
    models = dict(llm.get("models") or {})
    for key in ("cheap", "strong"):
        models.pop(key, None)
    llm.pop("backend", None)
    user.pop(config.LEGACY_PLAN_KEY, None)
    _store_llm(user, llm, models)


def _store_llm(user: dict, llm: dict, models: dict) -> None:
    if models:
        llm["models"] = models
    else:
        llm.pop("models", None)
    if llm:
        user["llm"] = llm
    else:
        user.pop("llm", None)
    if not user and not (config.config_dir() / "settings.yaml").exists():
        return  # 与 example 相同：不创建个人设置文件
    config.save_user_settings(user)


# ---------- 统一材料导入（M13，ADR 0021） ----------

MANUAL_STATES = ("unread", "reading", "read", "later")
READ_FEEDBACK = ("gained", "too_easy", "too_hard", "worthless")
_ARXIV_URL = re.compile(
    r"^https?://(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/"
    r"([^\s?#]+?)(v\d+)?(?:\.pdf)?/?$", re.I,
)


@dataclass
class AddResult:
    url: str
    status: str  # 新增 | 已存在 | 失败
    item_id: int | None = None
    title: str = ""
    message: str = ""
    acquisition: dict = field(default_factory=dict)
    bibliography: dict = field(default_factory=dict)
    content_completeness: str = ""
    capture_fallback: bool = False


MAX_PDF_UPLOAD = 30 * 1024 * 1024


def pdf_upload_text(data: bytes, max_pages: int, *, metadata: dict | None = None) -> str:
    """上传的 PDF（≤ 30MB，必须以 %PDF 开头）→ 文本；不合格或提取不到文本时抛 OpsError。"""
    from secondbrain.extract.pdf import extract_pdf_text

    if len(data) > MAX_PDF_UPLOAD:
        raise OpsError(f"PDF 超过 {MAX_PDF_UPLOAD // 1024 // 1024}MB 上限")
    if not data.startswith(b"%PDF"):
        raise OpsError("上传的文件不是 PDF")
    try:
        text = extract_pdf_text(data, max_pages, metadata=metadata)
    except Exception as exc:  # pypdf 对损坏文件的各种异常
        raise OpsError(f"PDF 无法解析：{type(exc).__name__}") from exc
    if not text:
        raise OpsError("PDF 中提取不到文本（可能是扫描件）")
    return text


def validate_manual(
    urls: list[str],
    state: str | None,
    feedback: str | None,
    ingest: bool,
    text: str | None,
    pdf: bytes | None = None,
) -> list[str]:
    """检查表单 / 命令行参数；返回去重后的 URL 列表，不合法时抛 OpsError。"""
    from urllib.parse import urlsplit

    from secondbrain.sources.homepage import safe_url

    cleaned = []
    for raw in urls:
        url = raw.strip()
        if not url:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError as exc:
            raise OpsError("不是有效的 http(s) 链接") from exc
        if parsed.username is not None or parsed.password is not None:
            raise OpsError("材料链接不接受 URL 中的账号或密码")
        if safe_url(url) is None:
            raise OpsError("不是有效的 http(s) 链接")
        if url not in cleaned:
            cleaned.append(url)
    if not cleaned and not (text and text.strip()) and not pdf:
        raise OpsError("请至少给出一个 URL、PDF 或正文")
    if state is not None and state not in MANUAL_STATES:
        raise OpsError(f"状态应为 unread / reading / read / later：{state}")
    if feedback and (state != "read" or feedback not in READ_FEEDBACK):
        raise OpsError("读后反馈只能在「已读」时选择：gained / too_easy / too_hard / worthless")
    if text and text.strip() and len(cleaned) > 1:
        raise OpsError("正文粘贴只能用于单个 URL")
    if pdf and len(cleaned) > 1:
        raise OpsError("PDF 上传只能用于单个 URL")
    if text and text.strip() and pdf is not None:
        raise OpsError("正文粘贴与 PDF 上传二选一")
    return cleaned


class ManualFetchError(Exception):
    """手动添加时抓取失败；消息是给用户看的具体原因。"""

    def __init__(self, message: str, acquisition: dict | None = None):
        super().__init__(message)
        self.acquisition = acquisition or {}


@dataclass
class ManualFetched:
    entry: object  # RawEntry（entry.doi / entry.arxiv_id 带论文标识）
    content: str
    method: str
    canonical: str
    note: str = ""  # 如"仅摘要"
    pdf_data: bytes | None = None
    truncated: bool = False
    raw_data: bytes | None = None
    total_pages: int | None = None
    extracted_pages: int | None = None
    completeness: str | None = None
    acquisition: dict = field(default_factory=dict)


_CHALLENGE = re.compile(
    r"just a moment\.\.\.|cf-chl|challenge-platform|attention required! \| cloudflare"
    r"|captcha-delivery|please verify you are a human",
    re.I,
)
_ACCESS_GATE = re.compile(
    r'type\s*=\s*["\']password|sign in to (?:access|continue)|'
    r'log in to (?:access|continue)|institutional login|access denied|'
    r'purchase (?:this |the )?(?:article|paper)', re.I,
)
FALLBACK_HINT = "可粘贴正文或上传 PDF"
MIN_ARTICLE_CHARS = 200  # 网页提取到的正文短于该值时视为不是文章页（导航页、登录页等）


def manual_canonical(url: str) -> str:
    """去重用的规范 URL：arXiv → abs 页；含 DOI → https://doi.org/<doi>；其余规范化。"""
    from secondbrain.sources.arxiv import abs_url
    from secondbrain.sources.semantic_scholar import doi_in_url
    from secondbrain.urls import canonicalize_url

    m = _ARXIV_URL.search(url)
    if m:
        return canonicalize_url(abs_url(m.group(1)))
    doi = doi_in_url(url)
    return f"https://doi.org/{doi}" if doi else canonicalize_url(url)


def _url_ids(url: str) -> tuple[str | None, str | None]:
    """URL 本身带的 (doi, arxiv_id)。"""
    from secondbrain.sources.semantic_scholar import doi_in_url

    m = _ARXIV_URL.search(url)
    return (None, m.group(1) + (m.group(2) or "")) if m else (doi_in_url(url), None)


def _fetch_reason(exc: Exception) -> str:
    text = str(exc)
    if "HTTP 401" in text:
        return "HTTP 401：站点要求登录，未取得公开正文"
    if "HTTP 403" in text:
        return "HTTP 403：站点拒绝机器访问（被拦截）"
    if "HTTP 404" in text:
        return "HTTP 404：页面不存在"
    if "HTTP 429" in text:
        return "HTTP 429：被限流"
    if "Timeout" in text:
        return "超时：站点没有及时响应"
    return f"抓取失败：{text}"


def _identity(entry, content: str, expected) -> None:
    """明确冲突立即拒绝，不能把错误论文静默降级成所选论文的摘要。"""
    doi, aid = db.discover_ids(content)
    for label, wanted, actuals in (
        ("DOI", expected.doi, (entry.doi, doi)),
        ("arXiv", expected.arxiv_id, (entry.arxiv_id, aid)),
    ):
        wanted = re.sub(r"v\d+$", "", wanted or "", flags=re.I).casefold()
        for actual in actuals:
            actual = re.sub(r"v\d+$", "", actual or "", flags=re.I).casefold()
            if wanted and actual and wanted != actual:
                raise ValueError(f"材料身份冲突：下载记录的 {label} 与请求不同")


def _acquisition(url: str, capture, method="none", status="missing") -> dict:
    actual = capture.actual_url
    version = re.search(r"arxiv\.org/(?:pdf|html|abs)/[^?#]+?(v\d+)(?:\.pdf)?(?:[?#]|$)",
                        actual or "")
    return {
        "requested_url": url, "actual_url": actual, "status": status,
        "method": method, "version": version.group(1) if version else "unknown",
        "attempts": list(capture.client.attempts),
    }


def _captured(fetched: ManualFetched, capture, requested: str) -> ManualFetched:
    if fetched.method in ("pdf", "manual_pdf"):
        apply_bibliography(fetched.entry, capture.pdf_metadata.get("bibliography", {}))
    fetched.pdf_data = capture.pdf_data if fetched.method in ("pdf", "manual_pdf") else None
    fetched.raw_data = capture.raw_data
    fetched.truncated = fetched.method == "pdf" and capture.pdf_truncated
    fetched.total_pages = capture.pdf_metadata.get("total_pages") if fetched.pdf_data else None
    fetched.extracted_pages = (
        capture.pdf_metadata.get("extracted_pages") if fetched.pdf_data else None
    )
    fetched.completeness = fetched.completeness or capture.completeness or (
        "missing" if not fetched.content.strip() else
        "abstract" if fetched.method == "abstract_only" else
        "partial" if fetched.truncated else "full"
    )
    if fetched.completeness == "abstract" and not fetched.note:
        fetched.note = "仅摘要"
    fetched.acquisition = _acquisition(
        requested, capture, fetched.method, fetched.completeness
    )
    return fetched


def _pdf_text(client, url: str, fs, *, expected=None) -> str:
    """只接受真正 PDF；成功后才切换实际正文响应。"""
    from secondbrain.net import FetchError

    try:
        resp = client.get(url, max_bytes=fs.pdf_max_bytes)
        if not resp.content.startswith(b"%PDF"):
            raise ManualFetchError("公开 PDF 链接未返回 PDF（可能是登录页或验证页）")
        text = client.pdf_text(resp.content, fs.pdf_max_pages)
        if not text.strip():
            raise ManualFetchError("PDF 中没有可提取正文")
        if expected is not None:
            _identity(expected, text, expected)
        client.select(resp)
        return text
    except ValueError:
        raise
    except Exception as exc:
        # HTTP 拒绝不重试该地址；其它候选仍可继续。
        reason = _fetch_reason(exc) if isinstance(exc, FetchError) else str(exc)
        client.client.note(url, "unavailable", reason)
        return ""


def _fetch_page(url: str, client, fs, *, expected=None, metadata_only=False):
    """通用公开页面与 citation_pdf_url，摘要页不冒充完整论文。"""
    from urllib.parse import urljoin

    from secondbrain.extract.html import citation_meta, extract_main_text
    from secondbrain.models import RawEntry
    from secondbrain.net import FetchError
    from secondbrain.sources import sitemap
    from secondbrain.sources.base import parse_iso_datetime

    try:
        resp = client.get(url, max_bytes=fs.pdf_max_bytes)
    except FetchError as exc:
        raise ManualFetchError(_fetch_reason(exc)) from exc
    entry = RawEntry(url=url, title=url, page_meta=True)
    if resp.content.startswith(b"%PDF"):
        try:
            text = client.pdf_text(resp.content, fs.pdf_max_pages)
        except Exception as exc:
            raise ManualFetchError(f"PDF 无法解析：{type(exc).__name__}") from exc
        if not text.strip():
            raise ManualFetchError("PDF 中没有可提取正文")
        apply_bibliography(entry, client.pdf_metadata.get("bibliography", {}))
        if expected is not None:
            _identity(entry, text, expected)
        client.select(resp)
        return entry, text, "pdf"
    if "pdf" in resp.headers.get("content-type", ""):
        raise ManualFetchError("PDF 响应不是有效 PDF")
    html = resp.text
    if _CHALLENGE.search(html[:20_000]):
        raise ManualFetchError("被拦截：站点返回了机器人验证页")
    if _ACCESS_GATE.search(html[:20_000]):
        raise ManualFetchError("站点返回登录、订阅或访问限制页面，未取得公开正文")
    text = extract_main_text(html, url=str(resp.url)) or ""
    sitemap.apply_page_meta(entry, html, str(resp.url))
    meta = citation_meta(html)
    if meta.get("title"):
        entry.title = " ".join(meta["title"].split())
    if meta.get("authors"):
        entry.author = ", ".join(meta["authors"])
    if meta.get("date"):
        entry.published_at = (
            parse_iso_datetime(meta["date"].replace("/", "-")) or entry.published_at
        )
    entry.doi, entry.arxiv_id = meta.get("doi"), meta.get("arxiv_id")
    if meta.get("title") and (meta.get("authors") or entry.doi or entry.arxiv_id):
        facts = entry_bibliography(entry, evidence="html:citation-meta")
        facts["venue"] = meta.get("venue")
        if meta.get("preprint_year"):
            facts["preprint_year"], facts["year"] = meta["preprint_year"], None
            facts["evidence"].append("html:citation-preprint-date")
        apply_bibliography(entry, facts)
    if expected is not None:
        _identity(entry, "", expected)
        if (meta.get("title") and expected.title and expected.title != expected.url
                and not expected.title.startswith(("http://", "https://", "urn:"))
                and re.findall(r"\w+", entry.title.casefold())
                != re.findall(r"\w+", expected.title.casefold())):
            raise ValueError("材料身份冲突：落地页标题与请求不同")
    if metadata_only:
        return entry, "", "none"
    if meta.get("pdf_url"):
        pdf_url = urljoin(str(resp.url), meta["pdf_url"])
        pdf = _pdf_text(client, pdf_url, fs, expected=expected or entry)
        if pdf:
            client.raw_data = resp.content
            return entry, pdf, "pdf"
    if len(text.strip()) < MIN_ARTICLE_CHARS:
        raise ManualFetchError(f"不是文章页：提取到的正文太短（{len(text.strip())} 字符）")
    paper = bool(entry.doi or entry.arxiv_id or meta.get("pdf_url")
                 or (expected is not None and (expected.doi or expected.arxiv_id)))
    completeness = "full"
    if paper:
        summary = (expected.summary or "") if expected is not None else ""
        completeness = "abstract" if len(text) < max(2000, 2 * len(summary)) else "partial"
    client.select(resp, raw_data=resp.content, completeness=completeness)
    if expected is not None:
        _identity(entry, text, expected)
    return entry, text, "html"


def _fetch_arxiv(arxiv_id: str, client, fs, fallback_title: str, *, metadata_only=False):
    from secondbrain.ingest import FAILED_METHODS, extract_content
    from secondbrain.models import RawEntry
    from secondbrain.net import FetchError
    from secondbrain.sources import arxiv

    expected = RawEntry(url=arxiv.abs_url(arxiv_id), title=fallback_title, arxiv_id=arxiv_id)
    entry = None
    try:
        resp = client.get(arxiv.API_URL, params={"id_list": arxiv_id})
        found = arxiv.parse_api_response(resp.content)
        if found:
            expected_id = re.sub(r"v\d+$", "", arxiv_id, flags=re.I)
            entry = next((item for item in found if item.arxiv_id == expected_id), None)
            if entry is None:
                raise ValueError("材料身份冲突：arXiv API 未返回所请求的论文")
            _identity(entry, "", expected)
    except FetchError:
        pass
    if entry is None:
        try:
            page, _, _ = _fetch_page(
                expected.url, client, fs, expected=expected, metadata_only=True
            )
            if page.bibliography:
                entry = page
        except ManualFetchError:
            pass
    if entry is not None and not entry.bibliography:
        apply_bibliography(entry, entry_bibliography(entry, evidence="arxiv:api"))
    entry = entry or expected
    # 保留用户明确指定的版本；API 记录通常省略版本。
    entry.arxiv_id = arxiv_id
    if metadata_only:
        return entry, "", "none"
    content, method = extract_content(entry, client, fs)
    if method in FAILED_METHODS or not content:
        if entry.summary:
            if entry is not expected:
                client.select(resp)
            client.completeness = "abstract"
            return entry, f"{entry.title}\n\n{entry.summary}", "abstract_only"
        raise ManualFetchError("arXiv 正文获取失败（HTML 与 PDF 都取不到）")
    _identity(entry, content, expected)
    return entry, content, method


def _fetch_doi(doi: str, url: str, client, fs, *, metadata_only=False) -> ManualFetched:
    """摘要只是回退：继续尝试明确 PDF / arXiv 及原始与 DOI 公开落地页。"""
    from secondbrain.models import RawEntry
    from secondbrain.net import FetchError
    from secondbrain.sources import crossref
    from secondbrain.sources.semantic_scholar import lookup_doi

    reasons, metadata = [], []
    s2 = cr = None
    try:
        s2 = lookup_doi(client, doi)
        supplied = (s2.get("externalIds") or {}).get("DOI")
        if supplied and supplied.casefold() != doi.casefold():
            raise ValueError("材料身份冲突：Semantic Scholar 返回了不同 DOI")
        metadata.append((s2.get("abstract") or "", client.last_response))
    except FetchError as exc:
        reasons.append(str(exc))
    # 即便 S2 有摘要，也需要 Crossref 的已索引公开地址。
    try:
        cr = crossref.lookup_doi(client, doi)
        message = client.last_response.json().get("message") or {}
        supplied = message.get("DOI")
        if supplied and supplied.casefold() != doi.casefold():
            raise ValueError("材料身份冲突：Crossref 返回了不同 DOI")
        if (s2 and re.findall(r"\w+", s2["title"].casefold())
                != re.findall(r"\w+", cr["title"].casefold())):
            raise ValueError("材料身份冲突：Crossref 与 Semantic Scholar 标题不同")
        metadata.append((cr.get("abstract") or "", client.last_response))
    except FetchError as exc:
        reasons.append(str(exc))
    title = (s2 or {}).get("title") or (cr or {}).get("title") or url
    abstract, abstract_response = max(metadata, key=lambda pair: len(pair[0]), default=("", None))
    authors = ", ".join(a["name"] for a in (s2 or {}).get("authors") or [] if a.get("name"))
    authors = authors or ", ".join((cr or {}).get("authors") or [])
    year = (s2 or {}).get("year")
    published = (cr or {}).get("published") or (
        datetime(int(year), 1, 1, tzinfo=UTC) if year else None
    )
    entry = RawEntry(url=url, title=title, author=authors or None, summary=abstract or None,
                     published_at=published, doi=doi)
    if s2 or cr:
        apply_bibliography(entry, entry_bibliography(entry, evidence="doi:registry"))
    canonical = f"https://doi.org/{doi}"
    if not metadata_only:
        arxiv_id = ((s2 or {}).get("externalIds") or {}).get("ArXiv")
        if arxiv_id:
            try:
                found, text, method = _fetch_arxiv(arxiv_id, client, fs, title)
                _identity(found, text, entry)
                if method != "abstract_only":
                    found.doi = doi
                    found.summary = max((found.summary or "", abstract), key=len) or None
                    found.url = url
                    return ManualFetched(found, text, method, manual_canonical(
                        f"https://arxiv.org/abs/{arxiv_id}"
                    ))
            except ManualFetchError as exc:
                reasons.append(str(exc))
        pdf_urls = [((s2 or {}).get("openAccessPdf") or {}).get("url"),
                    *(cr or {}).get("pdf_urls", [])]
        for pdf_url in dict.fromkeys(u for u in pdf_urls if u):
            text = _pdf_text(client, pdf_url, fs, expected=entry)
            if text:
                return ManualFetched(entry, text, "pdf", canonical)
        partial = None
        for landing in dict.fromkeys([url, canonical]):
            try:
                page, text, method = _fetch_page(landing, client, fs, expected=entry)
                if entry.title == url:
                    entry.title = page.title
                entry.author = entry.author or page.author
                entry.published_at = entry.published_at or page.published_at
                fetched = _captured(ManualFetched(entry, text, method, canonical), client, url)
                if fetched.completeness == "full":
                    return fetched
                if partial is None or len(text) > len(partial.content):
                    partial = fetched
            except ManualFetchError as exc:
                reasons.append(str(exc))
        if partial is not None and (
            partial.completeness != "abstract" or len(partial.content) > len(abstract)
        ):
            return partial
    if not s2 and not cr:
        raise ManualFetchError("；".join(reasons) or "未取得论文元数据或公开正文")
    if abstract_response is not None:
        client.select(abstract_response, completeness="abstract" if abstract else "missing")
    content = title + ("\n\n" + abstract if abstract else "")
    return ManualFetched(entry, content, "abstract_only", canonical,
                         note="仅摘要" if abstract else "仅标题，S2 / Crossref 都没有摘要",
                         completeness="abstract" if abstract else "missing")


def _fetch_manual(
    url: str, client, fs, fallback: str | None = None, fallback_method: str = "manual_text"
) -> ManualFetched:
    """所有 URL 共用公开获取；显式正文 / PDF 只借助网络补元数据。"""
    from secondbrain.ingest import ContentCapture
    from secondbrain.models import RawEntry

    if not isinstance(client, ContentCapture):
        client = ContentCapture(client)
    canonical = manual_canonical(url)
    doi, arxiv_id = _url_ids(url)
    result, reasons = None, []
    try:
        if arxiv_id:
            entry, content, method = _fetch_arxiv(
                arxiv_id, client, fs, url, metadata_only=bool(fallback)
            )
            result = ManualFetched(entry, content, method, canonical)
        elif doi:
            result = _fetch_doi(doi, url, client, fs, metadata_only=bool(fallback))
        elif not fallback:
            entry, content, method = _fetch_page(url, client, fs)
            result = ManualFetched(entry, content, method, canonical)
    except ValueError as exc:
        exc.acquisition = _acquisition(url, client)
        exc.acquisition["actual_url"] = None
        raise
    except ManualFetchError as exc:
        client.client.note(url, "unavailable", str(exc))
        reasons.append(str(exc))
    if fallback:
        entry = result.entry if result else RawEntry(url=url, title=url, doi=doi)
        if entry.title == url:
            first = next((ln.strip() for ln in fallback.splitlines() if ln.strip()), url)
            entry.title = first[:120]
        result = ManualFetched(entry, fallback, fallback_method, canonical)
        client.actual_url, client.raw_data, client.completeness = None, None, "full"
    if result is None:
        raise ManualFetchError("；".join(reasons) + f"。{FALLBACK_HINT}",
                               _acquisition(url, client))
    result.entry.doi = (result.entry.doi or doi or "").lower() or None
    result.entry.arxiv_id = result.entry.arxiv_id or arxiv_id
    # _fetch_doi 可已保存较早的最佳页面，不能用后续失败请求覆盖其原件/来源。
    if result.acquisition:
        result.acquisition["attempts"] = list(client.client.attempts)
        return result
    return _captured(result, client, url)


def _material(fetched: ManualFetched, fs, *, title: str | None = None, kind="url"):
    """保留完整原文，正文处理窗口与原件完整度单独记录。"""
    from secondbrain.urls import content_hash

    entry = fetched.entry
    original = fetched.content
    truncated = fetched.truncated or len(original) > fs.content_max_chars
    return db.NewItem(
        source_id=None,
        url=entry.url,
        url_canonical=fetched.canonical,
        content_hash=content_hash(title or entry.title, original or entry.url),
        title=title or entry.title,
        author=entry.author,
        summary=entry.summary,
        content=original[:fs.content_max_chars],
        extract_method=fetched.method,
        published_at=entry.published_at,
        doi=entry.doi,
        arxiv_id=entry.arxiv_id,
        original_text=original,
        completeness=fetched.completeness or (
            "missing" if not original.strip() else
            "abstract" if fetched.method == "abstract_only" else
            "partial" if fetched.truncated else "full"
        ),
        truncated=truncated,
        pdf_data=fetched.pdf_data,
        origin_kind=kind,
        origin_locator=entry.url or f"sha256:{db.text_fingerprint(original)}",
        raw_data=fetched.raw_data,
        total_pages=fetched.total_pages,
        extracted_pages=fetched.extracted_pages,
        provenance={"acquisition": fetched.acquisition, "bibliography": entry.bibliography,
                    "display_title_custom": bool(title)},
    )


REFETCH_NO_GAIN = "重新抓取未获得更完整正文"


def _refetch(conn, item_id: int, url: str, client, fs) -> tuple[bool, str]:
    _require_active(conn, item_id)
    if not url:
        return False, "本地材料没有可重新抓取的 URL；请上传 PDF 或粘贴正文"
    try:
        fetched = _fetch_manual(url, client, fs)
        _, _, improved = db.persist_material(
            conn, _material(fetched, fs), datetime.now(UTC), item_id=item_id
        )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return False, f"{REFETCH_NO_GAIN}：{exc}"
    return improved, "" if improved else REFETCH_NO_GAIN


def add_manual(
    urls: list[str],
    echo: Echo,
    *,
    state: str | None = None,
    feedback: str | None = None,
    ingest: bool = False,
    text: str | None = None,
    pdf: bytes | None = None,
    refetch: bool = False,
    client=None,
    title: str | None = None,
    reference_only: bool = False,
    learning_notes: str | None = None,
    discussion_url: str | None = None,
    origin_source_id: str | None = None,
    fallback_to_reference: bool = False,
) -> dict:
    """URL / 独立 PDF / 文本共用去重、补全、来源记录；默认不改变已有阅读状态。"""
    import hashlib

    from secondbrain.models import RawEntry

    urls = validate_manual(urls, state, feedback, ingest, text, pdf)
    if reference_only and (not urls or text or pdf is not None):
        raise OpsError("网页引用只接受 URL；不抓取正文，请在登记阅读时提供学习笔记")
    if fallback_to_reference and (len(urls) > 1 or state not in (None, "later", "read") or ingest):
        raise OpsError("快捷补救仅用于单份材料，整理必须另行授权")
    if learning_notes is not None or discussion_url is not None:
        if state != "read" or len(urls) > 1:
            raise OpsError("学习记录仅用于单份已读材料")
        if discussion_url is not None:
            _discussion_reference(discussion_url)
    selected_source = None
    if origin_source_id:
        selected_source = next(
            (s for s in config.load_sources() if s.id == origin_source_id), None
        )
        if selected_source is None:
            raise OpsError("该来源不在已关注信源中；未伪造材料来源")
    config.load_env()
    _, _, fetch_fs = _settings()
    fallback = text if text and text.strip() else None
    fallback_method = "manual_text"
    pdf_metadata: dict = {}
    if pdf is not None:
        fallback = pdf_upload_text(pdf, fetch_fs.pdf_max_pages, metadata=pdf_metadata)
        fallback_method = "manual_pdf"
    own_client = client is None
    client = client or HttpClient(fetch_fs)
    results: list[AddResult] = []
    conn = db.connect()
    try:
        if selected_source is not None:
            db.upsert_sources(conn, [selected_source])
        for url in urls or [""]:
            label = url or ("本地 PDF" if pdf is not None else "文本")
            try:
                refetch_note = ""
                failed_acquisition = {}
                capture_fallback = False
                reuse_capture = False
                if reference_only:
                    row, must_fetch = None, False
                    doi, arxiv_id = _url_ids(url)
                    fetched = ManualFetched(
                        RawEntry(url=url, title=title or url, doi=doi, arxiv_id=arxiv_id),
                        "", "none",
                        manual_canonical(url), completeness="missing",
                        note="仅保存网页引用，未获取正文",
                    )
                elif not url:
                    digest = (
                        hashlib.sha256(pdf).hexdigest() if pdf is not None
                        else db.text_fingerprint(fallback)
                    )
                    display_title = title or next(
                        (line.strip()[:120] for line in fallback.splitlines() if line.strip()),
                        label,
                    )
                    fetched = ManualFetched(
                        RawEntry(url="", title=display_title),
                        fallback, fallback_method, f"urn:sha256:{digest}",
                    )
                elif fallback:
                    existing = db.item_by_canonical(conn, manual_canonical(url))
                    if existing:
                        _require_active(conn, existing)
                    row = db.item_detail(conn, existing) if existing else None
                    must_fetch = True
                    doi, arxiv_id = _url_ids(url)
                    display_title = title or (row["title"] if row else next(
                        (line.strip()[:120] for line in fallback.splitlines() if line.strip()),
                        url,
                    ))
                    fetched = ManualFetched(
                        RawEntry(url=url, title=display_title, doi=doi, arxiv_id=arxiv_id),
                        fallback, fallback_method, manual_canonical(url),
                        note="使用提供的正文；原链接仅作来源引用，未请求原站",
                    )
                else:
                    existing = db.item_by_canonical(conn, manual_canonical(url))
                    if existing:
                        _require_active(conn, existing)
                    row = db.item_detail(conn, existing) if existing else None
                    must_fetch = (
                        row is None or fallback or refetch or existing in db.incomplete_ids(conn)
                    )
                    fetched = None
                    if must_fetch:
                        try:
                            fetched = _fetch_manual(
                                url, client, fetch_fs, fallback, fallback_method
                            )
                        except ManualFetchError as exc:
                            failed_acquisition = exc.acquisition
                            if row is None:
                                if not fallback_to_reference or fallback:
                                    raise
                                doi, arxiv_id = _url_ids(url)
                                fetched = ManualFetched(
                                    RawEntry(
                                        url=url, title=title or url, doi=doi, arxiv_id=arxiv_id,
                                    ),
                                    "", "none", manual_canonical(url), completeness="missing",
                                )
                                capture_fallback = True
                                refetch_note = f"未取得正文，已保留原链接：{exc}"
                            else:
                                refetch_note = f"{REFETCH_NO_GAIN}：{exc}"
                    if fetched is None:
                        # Repeating capture of the same locator is not a new origin.
                        reuse_capture = fallback_to_reference and row["url"] == url
                        fetched = ManualFetched(
                            RawEntry(
                                url=url, title=row["title"], author=row["author"],
                                doi=row["doi"], arxiv_id=row["arxiv_id"],
                            ),
                            row["original_text"], row["extract_method"], manual_canonical(url),
                            truncated=bool(row["content_truncated"]),
                            completeness=row["content_completeness"],
                        )
                if not fetched.acquisition:
                    fetched.acquisition = {
                        "requested_url": url, "actual_url": None,
                        "status": fetched.completeness or (
                            "missing" if not fetched.content.strip() else
                            "abstract" if fetched.method == "abstract_only" else "full"
                        ),
                        "method": fetched.method, "version": "unknown",
                        "attempts": failed_acquisition.get("attempts", []),
                    }
                    if capture_fallback:
                        fetched.acquisition["fallback_reason"] = refetch_note
                if fallback:
                    fetched.content, fetched.method = fallback, fallback_method
                    fetched.pdf_data = pdf
                    fetched.truncated = pdf_metadata.get("total_pages", 0) > pdf_metadata.get(
                        "extracted_pages", 0
                    )
                    fetched.total_pages = pdf_metadata.get("total_pages")
                    fetched.extracted_pages = pdf_metadata.get("extracted_pages")
                    fetched.completeness = "partial" if fetched.truncated else "full"
                    apply_bibliography(fetched.entry, pdf_metadata.get("bibliography", {}))
                    if not title and pdf_metadata.get("bibliography", {}).get("title"):
                        fetched.entry.title = pdf_metadata["bibliography"]["title"]
                    fetched.acquisition.update(
                        status=fetched.completeness, method=fallback_method, actual_url=None
                    )
                kind = (
                    "reference" if reference_only or capture_fallback else "pdf" if pdf is not None
                    else "text" if fallback else "url"
                )
                material = _material(fetched, fetch_fs, title=title, kind=kind)
                material.origin_locator = url or fetched.canonical
                material.origin_canonical = manual_canonical(url) if url else None
                material.origin_source_id = origin_source_id
                if origin_source_id:
                    material.origin_kind = "source_selection"
                if reuse_capture:
                    item_id, created, improved = row["id"], False, False
                    fetched.acquisition["reused_existing"] = True
                else:
                    item_id, created, improved = db.persist_material(
                        conn, material, datetime.now(UTC)
                    )
                    conn.commit()
                status = (
                    (f"新增（{fetched.note}）" if fetched.note else "新增") if created else
                    "已存在（补全正文）" if improved else "已存在"
                )
                message = refetch_note
                if url and row is not None and must_fetch and not improved and not fallback:
                    message = message or REFETCH_NO_GAIN
                if not url and not (material.doi or material.arxiv_id or
                                    fetched.entry.bibliography.get("year")):
                    message = "身份尚不确定：缺少足够书目证据，仅按文件/正文指纹去重"
                if state in ("unread", "reading", "read"):
                    db.set_reading_state(conn, item_id, state)
                if state == "later":
                    db.add_to_reading_list(conn, item_id)
                if feedback:
                    db.add_feedback(conn, item_id, feedback, None, datetime.now(UTC))
                row = db.item_detail(conn, item_id)
                result = AddResult(
                    label, status, item_id, row["title"], message, fetched.acquisition,
                    fetched.entry.bibliography, row["content_completeness"], capture_fallback,
                )
            except Exception as exc:
                conn.rollback()
                result = AddResult(label, "失败", message=str(exc),
                                   acquisition=getattr(exc, "acquisition", {}))
            results.append(result)
            if result.item_id is None:
                echo(f"✗ {label}：{result.message}")
            else:
                extra = f"（{result.message}）" if result.message else ""
                echo(f"✓ {label}：{result.status} {result.title}{extra}")
    finally:
        conn.close()
        if own_client:
            client.close()
    summary = None
    ids = list(dict.fromkeys(r.item_id for r in results if r.item_id is not None))
    if state == "read" and len(ids) == 1 and (learning_notes or discussion_url):
        try:
            register_read(
                ids[0], notes=learning_notes, discussion_url=discussion_url,
                protect_legacy_write=True,
            )
        except ReadingConflict as exc:
            echo(f"{WARN} {exc}")
            for result in results:
                if result.item_id == ids[0]:
                    result.message = str(exc)
    if ingest and ids:
        echo(f"编入 wiki：{len(ids)} 条")
        summary = ingest_items(ids, echo)
    return {
        "results": [r.__dict__ for r in results],
        "ingest": summary.__dict__ if summary else None,
    }


def refetch_item(item_id: int, client=None) -> str:
    """详情页"重新抓取"：对条目的链接重新走一遍 _fetch_manual，仅在更完整时替换正文。
    返回给用户看的结果文字。"""
    config.load_env()
    _, _, fetch_fs = _settings()
    own_client = client is None
    client = client or HttpClient(fetch_fs)
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            raise OpsError(f"条目不存在：{item_id}")
        _require_active(conn, item_id)
        replaced, note = _refetch(conn, item_id, row["url"], client, fetch_fs)
        if not replaced:
            return note
        row = db.item_detail(conn, item_id)
        return f"已补全正文：{row['extract_method']}，{row['content_len']} 字符（刷新页面查看）"
    finally:
        conn.close()
        if own_client:
            client.close()


def complete_item(item_id: int, *, text: str | None = None, pdf: bytes | None = None) -> str:
    """显式补全仍走统一持久化；保留每次原件，不以摘要或较差正文覆盖全文。"""
    from secondbrain.models import RawEntry

    if bool(text and text.strip()) == bool(pdf):
        raise OpsError("请粘贴正文或上传 PDF（二选一）")
    _, _, fetch_fs = _settings()
    metadata: dict = {}
    if pdf:
        content = pdf_upload_text(pdf, fetch_fs.pdf_max_pages, metadata=metadata)
        method = "manual_pdf"
    else:
        content, method = text, "manual_text"
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            raise OpsError(f"条目不存在：{item_id}")
        _require_active(conn, item_id)
        fetched = ManualFetched(
            RawEntry(
                url=row["url"], title=row["title"], author=row["author"],
                doi=row["doi"], arxiv_id=row["arxiv_id"],
            ),
            content, method, row["url_canonical"], pdf_data=pdf,
            truncated=metadata.get("total_pages", 0) > metadata.get("extracted_pages", 0),
            total_pages=metadata.get("total_pages"),
            extracted_pages=metadata.get("extracted_pages"),
        )
        apply_bibliography(fetched.entry, metadata.get("bibliography", {}))
        db.persist_material(
            conn, _material(fetched, fetch_fs, kind="pdf" if pdf else "text"),
            datetime.now(UTC), item_id=item_id,
        )
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        raise OpsError(str(exc)) from exc
    finally:
        conn.close()
    return method
