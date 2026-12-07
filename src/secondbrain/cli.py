"""`sb` 命令行入口。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer

from secondbrain import __version__, config, db, ingest, schedule
from secondbrain.llm.base import LLMError
from secondbrain.llm.usage import summarize
from secondbrain.net import HttpClient
from secondbrain.profile.loader import load_profile
from secondbrain.wiki.store import open_wiki

app = typer.Typer(help="Second Brain：信源、稍后阅读列表与 AI 知识库。", no_args_is_help=True)
sources_app = typer.Typer(help="信源管理。", no_args_is_help=True)
items_app = typer.Typer(help="已采集条目。", no_args_is_help=True)
digest_app = typer.Typer(help="每日分级推荐。", no_args_is_help=True)
schedule_app = typer.Typer(help="macOS launchd 定时运行 sb run。", no_args_is_help=True)
profile_app = typer.Typer(help="用户画像（profile.md）。", no_args_is_help=True)
wiki_app = typer.Typer(help="知识 wiki（data/wiki，Obsidian 兼容）。", no_args_is_help=True)
paper_app = typer.Typer(help="按论文名检索、消歧并导入材料。", no_args_is_help=True)
reading_app = typer.Typer(help="自己维护的稍后清单与外部阅读登记。", no_args_is_help=True)
rewrite_app = typer.Typer(help="按临时上下文调整知识页，显式采用并保留版本。", no_args_is_help=True)
app.add_typer(sources_app, name="sources")
app.add_typer(items_app, name="items")
app.add_typer(digest_app, name="digest")
app.add_typer(schedule_app, name="schedule")
app.add_typer(profile_app, name="profile")
app.add_typer(wiki_app, name="wiki")
app.add_typer(paper_app, name="paper")
app.add_typer(reading_app, name="reading")
workspace_app = typer.Typer(help="停服后备份和恢复个人工作区。", no_args_is_help=True)
app.add_typer(workspace_app, name="workspace")
wiki_app.add_typer(rewrite_app, name="rewrite")
topic_app = typer.Typer(help="主题页与页面的主题归属。", no_args_is_help=True)
wiki_app.add_typer(topic_app, name="topic")

OK, FAIL, WARN = "✓", "✗", "!"


@app.callback()
def main() -> None:
    """Second Brain 命令行工具。"""


def _show_acquisition(acquisition: dict) -> None:
    if not acquisition:
        return
    status = {
        "full": "全文", "partial": "正文不完整", "abstract": "仅摘要", "missing": "未取得正文"
    }.get(acquisition.get("status"), "未知")
    typer.echo(
        f"取得内容：{status} · 提取方式：{acquisition.get('method') or '无'}"
        f" · 实际版本：{acquisition.get('version') or 'unknown'}"
    )
    typer.echo(f"实际内容来源：{acquisition.get('actual_url') or '无可核对的正文响应地址'}")
    for attempt in acquisition.get("attempts") or []:
        typer.echo(
            f"  [{attempt.get('status', 'unknown')}] {attempt.get('url', '')}"
            f" · {attempt.get('reason') or '未提供原因'}"
        )


def _paper_result(result: dict, ingest: bool, *, read: bool = False) -> None:
    typer.echo(f"{result['status']}：{result['message']}")
    _show_acquisition(result.get("acquisition") or {})
    for error in result.get("errors", []):
        typer.echo(f"! {error}", err=True)
    for error in (result.get("ingest") or {}).get("errors", []):
        typer.echo(f"wiki 整理失败：{error}", err=True)
    candidates = (
        result.get("candidates", []) if result["status"] == "ambiguous"
        else [result["selected"]] if result.get("selected") else []
    )
    for candidate in candidates:
        typer.echo(
            f"{candidate['id']}  {candidate['title']}\n"
            f"  {', '.join(candidate.get('authors', []))} · {candidate.get('year') or '?'}"
            f" · {candidate.get('venue', '')} · {candidate.get('version', '')}\n"
            f"  DOI={candidate.get('doi') or '-'} arXiv={candidate.get('arxiv_id') or '-'}"
            f" · {candidate.get('provider', '')}"
        )
        if result["status"] == "ambiguous":
            typer.echo(
                f"  sb paper choose {result['search_id']} {candidate['id']}"
                + (" --read" if read else "") + (" --ingest" if ingest else "")
            )
    if result.get("material_id"):
        item_id = result["material_id"]
        typer.echo(f"材料：/item/{item_id}")
        page = open_wiki(config.wiki_dir(), config.raw_dir()).find(f"material-{item_id}")
        if page:
            label = "机器草稿" if page.knowledge_status == "draft" else "知识页"
            typer.echo(f"{label}：/wiki/page/{page.slug}")
            if page.knowledge_status != "draft":
                typer.echo(f"局部网络：/wiki/graph?focus={page.slug}")
    if (
        result["status"] in {"failed", "not_found"}
        or (result.get("ingest") or {}).get("failures")
        or (result.get("ingest") or {}).get("errors")
    ):
        raise typer.Exit(code=1)


@paper_app.command("add")
def paper_add(
    query: str = typer.Argument(..., help="论文标题或名称"),
    ingest: bool = typer.Option(False, "--ingest", help="独立整理入 wiki，不标记已读"),
    read: bool = typer.Option(False, "--read", help="已在外部读过；默认仅登记，不调用模型"),
) -> None:
    """检索论文；身份不明确时只列出候选，不自动导入。"""
    from secondbrain import ops, papers

    try:
        result = papers.import_by_name(query, typer.echo, ingest=ingest and not read)
        if read and result.get("material_id"):
            ops.register_read(result["material_id"])
            if ingest:
                result["ingest"] = vars(ops.ingest_items([result["material_id"]], typer.echo))
    except (ValueError, ops.OpsError) as exc:
        typer.echo(f"✗ {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _paper_result(result, ingest, read=read)


@paper_app.command("choose")
def paper_choose(
    search_id: str,
    candidate_id: str,
    ingest: bool = typer.Option(False, "--ingest", help="独立整理入 wiki，不标记已读"),
    read: bool = typer.Option(False, "--read", help="已在外部读过；默认仅登记，不调用模型"),
) -> None:
    """从已保存的检索结果中选择；不会重新搜索或接收候选 URL。"""
    from secondbrain import ops, papers

    try:
        result = papers.choose_candidate(
            search_id, candidate_id, typer.echo, ingest=ingest and not read
        )
        if read and result.get("material_id"):
            ops.register_read(result["material_id"])
            if ingest:
                result["ingest"] = vars(ops.ingest_items([result["material_id"]], typer.echo))
    except (ValueError, ops.OpsError) as exc:
        typer.echo(f"✗ {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _paper_result(result, ingest, read=read)


@sources_app.command("follow")
def source_follow(
    url: str, apply: bool = typer.Option(False, "--apply", help="确认关注；默认只识别预览"),
    source_id: str | None = typer.Option(None, "--id"),
    name: str | None = typer.Option(None, "--name", help="来源显示名称"),
    candidate: str | None = typer.Option(None, "--candidate", help="预览列出的候选范围 key"),
    manual_only: bool = typer.Option(
        False, "--manual-only", help="明确仅保存主页，不表示自动识别成功"
    ),
) -> None:
    """输入普通主页，发现 RSS/HTML 列表；不可枚举时明确保存为手动浏览入口。"""
    from secondbrain.net import FetchError
    from secondbrain.source_discovery import discover_source, follow_source

    settings = config.fetch_settings(config.load_settings())
    try:
        with HttpClient(settings) as client:
            result = (
                follow_source(url, client, settings, source_id=source_id, name=name,
                              candidate_key=candidate, manual_only=manual_only)
                if apply else discover_source(url, client, settings)
            )
    except (ValueError, FetchError, config.ConfigError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{result['title']} · {result['method']} · {result['homepage']}")
    for warning in result["warnings"]:
        typer.echo(f"! {warning}")
    for entry in result["entries"]:
        typer.echo(f"- {entry.title} · {entry.url}")
    for choice in result.get("candidates", []):
        typer.echo(
            f"候选 {choice['key']} · {choice['source'].url} · "
            f"分类：{', '.join(choice['source'].rss_categories) or '综合RSS'}"
        )
        typer.echo(choice["note"])
    if result["source"] is None or result["status"] in ("failed", "rejected", "incomplete"):
        raise typer.Exit(code=1)
    typer.echo(
        f"已关注：{result['saved_id']}" if apply
        else "仅预览；加 --apply 才保存，不自动加入阅读材料"
    )


@sources_app.command("edit")
def source_edit(
    source_id: str,
    fields: Annotated[list[str] | None, typer.Option(
        "--set", help='字段=值，可重复；列表/布尔值用 JSON，如 tags=["AI","systems"]',
    )] = None,
) -> None:
    """原位编辑来源；改 ID 同步迁移历史引用，不删除材料。"""
    from secondbrain.source_management import update_source

    changes = {}
    for field in fields or []:
        key, separator, value = field.partition("=")
        if not separator or not key.strip():
            raise typer.BadParameter("--set 需要 字段=值")
        try:
            changes[key.strip()] = json.loads(value)
        except json.JSONDecodeError:
            changes[key.strip()] = value
    if not changes:
        raise typer.BadParameter("至少提供一个 --set 字段=值")
    try:
        source = update_source(source_id, changes)
    except (ValueError, config.ConfigError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"已更新：{source.name or source.id} · {source.id}")


@sources_app.command("repair")
def source_repair(
    source_id: str | None = typer.Argument(None, help="省略则检查所有关注来源"),
    apply: bool = typer.Option(False, "--apply", help="仅修复已验证的采集字段，保留关注与人工配置"),
) -> None:
    """复用已有适配重新识别；默认只预览，不调用模型。"""
    from secondbrain.source_management import repair_source

    ids = [source_id] if source_id else [s.id for s in _load_sources_or_exit()]
    failed = False
    for source in ids:
        try:
            result = repair_source(source, typer.echo, apply=apply)
        except (ValueError, config.ConfigError) as exc:
            typer.echo(f"{source}：{exc}")
            failed = True
            continue
        typer.echo(
            f"{source} · {result['status']} · "
            f"{'已更新' if result['applied'] else '未改配置'} · "
            f"字段：{', '.join(result['changes']) or '无需更改'}"
        )
        for warning in result["warnings"]:
            typer.echo(f"! {warning}")
        failed |= result["status"] in ("failed", "rejected", "incomplete")
    if failed:
        raise typer.Exit(code=1)


@sources_app.command("analyze")
def source_analyze(
    source_id: str, force: bool = typer.Option(False, "--force", help="不复用同输入的已有分类"),
) -> None:
    """显式分析来源领域和内容性质；可能调用 cheap 模型，不覆盖人工标签。"""
    from secondbrain.source_analysis import analyze_source

    try:
        result = analyze_source(source_id, typer.echo, force=force)
    except (LLMError, ValueError, config.ConfigError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    profile = result["profile"]
    typer.echo(f"领域：{', '.join(profile['domains']) or '证据不足'}")
    typer.echo(f"性质：{', '.join(profile['content_kinds']) or '证据不足'}")
    typer.echo(profile["summary"])
    typer.echo(f"{'复用' if result['cached'] else '新分析'} · 估算费用 ${result['cost']:.4f}")
    for evidence in profile["evidence"]:
        typer.echo(f"- {evidence['title']} · {evidence['url']}")


@reading_app.command("list")
def reading_list() -> None:
    conn = db.connect()
    try:
        rows = db.reading_list_items(conn)
        for row in rows:
            typer.echo(f"#{row['id']} {row['title']} · {row['url'] or '本地材料'}")
        if not rows:
            typer.echo("阅读列表为空；信源发现不会自动加入。")
    finally:
        conn.close()


@reading_app.command("add")
def reading_add(item_id: int) -> None:
    conn = db.connect()
    try:
        if not db.item_exists(conn, item_id):
            raise typer.BadParameter("材料不存在")
        db.add_to_reading_list(conn, item_id)
        conn.commit()
    finally:
        conn.close()
    typer.echo(f"#{item_id} 已加入阅读列表")


@reading_app.command("remove")
def reading_remove(item_id: int) -> None:
    conn = db.connect()
    try:
        db.remove_from_reading_list(conn, item_id)
        conn.commit()
    finally:
        conn.close()
    typer.echo(f"#{item_id} 已移出清单，材料和知识保留")


@reading_app.command("read")
def reading_read(
    item_id: int, notes_file: str | None = typer.Option(None, "--notes-file"),
    discussion_url: str | None = typer.Option(None, "--discussion-url"),
) -> None:
    """只登记外部已读并保存可选本地记录；不调用模型。"""
    from secondbrain import ops

    try:
        notes = Path(notes_file).read_text(encoding="utf-8") if notes_file else None
        ops.register_read(item_id, notes=notes, discussion_url=discussion_url)
    except (OSError, ops.OpsError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"#{item_id} 已登记阅读（未调用模型）；需要时运行 sb wiki ingest --pending")


@workspace_app.command("backup")
def workspace_backup(
    destination: Path,
    offline: bool = typer.Option(
        False, "--offline", help="确认 Web、CLI、定时任务及外部编辑器均已停写"
    ),
) -> None:
    """备份当前 data 与 config，生成完整性清单；不覆盖已存在目标。"""
    from secondbrain.workspace import WorkspaceError, backup_workspace

    try:
        path = backup_workspace(
            config.data_dir(), config.config_dir(), destination, offline=offline,
        )
    except (WorkspaceError, OSError) as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"{OK} 已备份并校验：{path}")


@workspace_app.command("restore")
def workspace_restore(
    backup: Path,
    destination: Path,
    offline: bool = typer.Option(False, "--offline", help="确认工作区及其外部编辑器均已停写"),
) -> None:
    """验证备份并恢复到新的独立目录；不改运行配置或现有工作区。"""
    from secondbrain.workspace import WorkspaceError, restore_workspace

    try:
        path = restore_workspace(backup, destination, offline=offline)
    except (WorkspaceError, OSError) as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"{OK} 已恢复并校验：{path}（启动时显式指向其中的 data/ 和 config/）")


@app.command()
def doctor() -> None:
    """检查运行环境与配置。真正的错误返回非 0；API key 未设置只警告。"""
    config.load_env()
    errors = 0

    def report(symbol: str, message: str) -> None:
        nonlocal errors
        if symbol == FAIL:
            errors += 1
        typer.echo(f"{symbol} {message}")

    typer.echo(f"secondbrain {__version__}")

    py = sys.version_info
    py_str = f"{py.major}.{py.minor}.{py.micro}"
    if py >= (3, 12):
        report(OK, f"Python {py_str}")
    else:
        report(FAIL, f"Python {py_str}（需要 >= 3.12）")

    settings: dict = {}
    path, is_example = config.settings_path()
    kind = "example" if is_example else "正式"
    try:
        settings = config.load_settings()
        report(OK, f"settings 可读（{kind}）：{path}")
    except Exception as exc:  # 汇报任何读取/解析错误
        report(FAIL, f"settings 不可读（{kind}）：{path}（{exc}）")

    for name in ("sources.example.yaml", "profile.example.md"):
        example = config.config_dir() / name
        if example.is_file():
            report(OK, f"{name} 存在")
        else:
            report(FAIL, f"{name} 缺失：{example}")

    data = config.data_dir()
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / f".sb-write-test-{uuid.uuid4().hex}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        report(OK, f"data 目录可写：{data}")
    except OSError as exc:
        report(FAIL, f"data 目录不可写：{data}（{exc}）")

    backend = config.llm_backend(settings)
    if backend in config.KNOWN_LLM_BACKENDS:
        report(OK, f"SB_LLM_BACKEND = {backend}")
    else:
        known = ", ".join(config.KNOWN_LLM_BACKENDS)
        report(FAIL, f"SB_LLM_BACKEND = {backend}（未知后端，可选：{known}）")

    # 只报告是否设置，绝不打印值。
    if os.environ.get("DEEPSEEK_API_KEY"):
        report(OK, "DEEPSEEK_API_KEY 已设置")
    elif backend == "deepseek":
        report(WARN, "DEEPSEEK_API_KEY 未设置（在 .env 中填写；离线可用 SB_LLM_BACKEND=fake）")
    else:
        report(OK, f"DEEPSEEK_API_KEY 未设置（当前后端 {backend} 不需要）")

    if errors:
        typer.echo(f"\n{errors} 项检查失败")
        raise typer.Exit(code=1)
    typer.echo("\n检查通过")


def _load_sources_or_exit() -> list:
    try:
        return config.load_sources()
    except config.ConfigError as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _truncate(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


@sources_app.command("list")
def sources_list() -> None:
    """列出配置中的信源。"""
    from secondbrain.source_analysis import source_contexts

    path, is_example = config.sources_path()
    sources = _load_sources_or_exit()
    label = "尚未建立关注列表，示例仅供参考" if is_example else f"正式：{path.name}"
    typer.echo(f"{len(sources)} 个已关注信源（{label}）")
    width = max(len(s.id) for s in sources) if sources else 0
    contexts = source_contexts() if sources else {}
    for s in sources:
        status = "停用" if not s.enabled else "手动浏览主页" if s.needs_scraper else "启用"
        location = s.query if s.type == "arxiv" else s.url
        typer.echo(
            f"{s.id.ljust(width)}  {'homepage' if s.needs_scraper else s.type:<9}  "
            f"{s.role:<9}  trust={s.trust}  "
            f"{status:<20}  {_truncate(location or '', 70)}"
        )
        if s.name or s.tags:
            typer.echo(f"  {s.name or s.id} · 标签：{', '.join(s.tags) or '未设置'}")
        hints = contexts.get(s.id, {})
        if hints.get("existing_topics"):
            typer.echo("  历史文章主题：" + "、".join(hints["existing_topics"]))
        elif hints.get("catalog_tags"):
            typer.echo("  已知规则标签：" + "、".join(hints["catalog_tags"]))


@app.command()
def fetch(
    source: str | None = typer.Option(None, "--source", help="只抓取该 id 的信源"),
    limit: int | None = typer.Option(None, "--limit", min=1, help="每个信源最多新增的条目数"),
) -> None:
    """抓取信源并入库。单个信源失败不影响其他信源，也不改变返回码。"""
    from secondbrain import ops

    sources = _load_sources_or_exit()
    if source:
        sources = [s for s in sources if s.id == source]
        if not sources:
            typer.echo(f"{FAIL} 未找到信源：{source}", err=True)
            raise typer.Exit(code=1)
    elif not ops.active_sources(sources):
        typer.echo(ops.NO_SOURCES)
        return
    try:
        fs = config.fetch_settings(config.load_settings())
    except (config.ConfigError, OSError, ValueError) as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc

    width = max(len(s.id) for s in sources)

    def show(result: ingest.SourceResult) -> None:
        name = result.source_id.ljust(width)
        if result.status == "ok":
            line = f"{OK} {name}  新增 {result.added} / 跳过重复 {result.duplicates}"
            if result.backfilled:
                line += f"（其中回补池 {result.backfilled}）"
            if result.extract_failed:
                line += f"（正文 / 字幕提取失败 {result.extract_failed}）"
        elif result.status == "failed":
            line = f"{FAIL} {name}  失败：{result.message}"
        else:
            line = f"- {name}  跳过：{result.message}"
        typer.echo(line)
        for note in result.notes:
            typer.echo(f"    {WARN} {note}")

    conn = db.connect()
    try:
        with HttpClient(fs) as client:
            results = ingest.fetch_sources(conn, sources, client, fs, limit=limit, on_result=show)
    finally:
        conn.close()
    added = sum(r.added for r in results)
    failed = sum(r.status == "failed" for r in results)
    skipped = sum(r.status == "skipped" for r in results)
    typer.echo(f"\n合计新增 {added} 条；失败 {failed} 个信源，跳过 {skipped} 个信源")


_SINCE_RE = re.compile(r"^(\d+)([hdw])$")
_SINCE_UNITS = {"h": "hours", "d": "days", "w": "weeks"}


def parse_since(value: str) -> timedelta:
    """`12h` / `2d` / `1w` → timedelta。"""
    m = _SINCE_RE.match(value.strip())
    if not m:
        raise typer.BadParameter("格式应为 <数字><h|d|w>，如 2d")
    return timedelta(**{_SINCE_UNITS[m.group(2)]: int(m.group(1))})


@items_app.command("manage")
def items_manage(
    action: str = typer.Argument(help="hide / unhide / trash / restore"),
    item_ids: Annotated[list[int], typer.Argument(help="材料ID，可多个")] = ...,
) -> None:
    """批量隐藏、回收或恢复；原件与笔记保留，知识变更需单独同步。"""
    from secondbrain import ops
    from secondbrain.material_management import manage_materials

    try:
        result = manage_materials(item_ids, action=action)
    except (ops.OpsError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"已处理 {len(result['changed'])} 份，未变化 {len(result['unchanged'])} 份")


@items_app.command("merge")
def items_merge(
    canonical_id: int = typer.Argument(help="保留的主材料ID"),
    duplicate_id: int = typer.Argument(help="重复材料ID；旧ID保留为只读映射"),
    apply: str | None = typer.Option(None, "--apply", help="应用预览返回的检查点token"),
) -> None:
    """凭身份依据预览归并；确认后保留主ID、原件、笔记和历史，不调用模型。"""
    from secondbrain import material_identity, ops

    try:
        result = (
            material_identity.apply_merge(canonical_id, duplicate_id, apply)
            if apply else material_identity.preview_merge(canonical_id, duplicate_id)
        )
    except (ops.OpsError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    if not apply:
        typer.echo(
            f"确认后执行：sb items merge {canonical_id} {duplicate_id} --apply {result['token']}"
        )


@items_app.command("hide-read")
def items_hide_read() -> None:
    """隐藏全部已读材料；不改变阅读事实或知识内容，可在已隐藏视图恢复。"""
    from secondbrain.material_management import hide_read

    result = hide_read()
    typer.echo(f"已隐藏 {len(result['changed'])} 份已读材料")


@items_app.command("incomplete")
def items_incomplete() -> None:
    """列出"正文不完整"的条目：只有摘要，或手动添加的论文类正文短于 1500 字符（ADR 0020）。"""
    conn = db.connect()
    try:
        rows = db.incomplete_items(conn)
    finally:
        conn.close()
    if not rows:
        typer.echo("没有正文不完整的条目")
        return
    for r in rows:
        ids = [
            f"doi:{r['doi']}" if r["doi"] else "",
            f"arXiv:{r['arxiv_id']}" if r["arxiv_id"] else "",
        ]
        tail = "  " + " ".join(x for x in ids if x) if any(ids) else ""
        kind = f"{r['extract_method']} · {r['content_len']} 字符"
        typer.echo(f"#{r['id']}  {_truncate(r['title'], 60)}  [{kind}]{tail}")
    typer.echo(
        f"\n共 {len(rows)} 条；补全：sb add <url> --pdf FILE / --text-file FILE，"
        "或在条目详情页粘贴正文 / 上传 PDF"
    )


@items_app.command("list")
def items_list(
    since: str | None = typer.Option(None, "--since", help="只看该时间段内的条目，如 2d、12h、1w"),
    source: str | None = typer.Option(None, "--source", help="只看该 id 的信源"),
) -> None:
    """列出已采集条目：时间、信源、标题、正文长度。"""
    cutoff = datetime.now(UTC) - parse_since(since) if since else None
    conn = db.connect()
    try:
        rows = db.list_items(conn, since=cutoff, source_id=source)
    finally:
        conn.close()
    for row in rows:
        ts = row["ts"].replace("T", " ")[:16]
        typer.echo(
            f"{ts}  {row['source_id']:<22}  {_truncate(row['title'], 60)}  "
            f"[{row['content_len']} 字符]"
        )
    if not rows:
        typer.echo("（没有条目）")


@items_app.command("show")
def item_show(item_id: int) -> None:
    """阅读材料原文，不要求推荐或机器评估。"""
    from secondbrain import ops

    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            raise typer.BadParameter(f"材料不存在：{item_id}")
        typer.echo(f"# {row['title']}\n")
        typer.echo(
            f"阅读：{row['reading_state']} · 处理：{row['processing_status']}"
            f" · 完整性：{row['content_completeness']}\n"
        )
        for origin in db.material_origins(conn, item_id):
            typer.echo(f"来源：{origin['kind']} · {origin['locator']}")
            metadata = json.loads(origin["metadata_json"])
            if metadata:
                typer.echo(
                    f"  请求版本：{metadata.get('requested_version') or '未指定'}"
                    f"；实际版本：{metadata.get('actual_version') or '未知'}"
                    f"；实际地址：{metadata.get('actual_url') or '未获得正文'}"
                )
        typer.echo("\n" + (row["original_text"] or row["content"]))
        notes = ops.material_notes(item_id)
        if notes:
            typer.echo("\n## 个人笔记\n\n" + notes)
    finally:
        conn.close()


@items_app.command("read-state")
def item_read_state(item_id: int, state: str) -> None:
    """设置 unread / reading / read；不改变推荐或机器处理状态。"""
    if state not in {"unread", "reading", "read"}:
        raise typer.BadParameter("阅读状态必须为 unread / reading / read")
    if state == "read":
        reading_read(item_id, None, None, False)
        return
    conn = db.connect()
    try:
        if not db.item_exists(conn, item_id):
            raise typer.BadParameter(f"材料不存在：{item_id}")
        db.set_reading_state(conn, item_id, state)
    finally:
        conn.close()
    typer.echo(f"#{item_id} 阅读状态：{state}")


@items_app.command("notes")
def item_notes(item_id: int, file: str | None = typer.Option(None, "--file")) -> None:
    """查看个人笔记；--file 从文件保存笔记到 vault。"""
    from pathlib import Path

    from secondbrain import ops

    try:
        text = Path(file).read_text(encoding="utf-8") if file else None
        typer.echo(ops.material_notes(item_id, text))
    except (OSError, ops.OpsError) as exc:
        raise typer.BadParameter(str(exc)) from exc


LANE_TITLES = {
    "must_read": "必读 must_read",
    "worth_it": "值得读 worth_it",
    "refresher": "温故 refresher",
    "serendipity": "意外 serendipity",
    "deferred": "顺延的深读 deferred",
    "fyi": "速览 fyi",
    "archived": "归档 archived",
}
DETAIL_LANES = ("must_read", "worth_it", "refresher", "serendipity", "deferred")
TOP_LANES = ("must_read", "worth_it", "refresher", "serendipity")
FYI_SHOWN = 15


def _load_pipeline_settings():
    try:
        settings = config.load_settings()
        return settings, config.pipeline_settings(settings), config.fetch_settings(settings)
    except (config.ConfigError, OSError, ValueError) as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def run(
    limit: int | None = typer.Option(None, "--limit", min=1, help="进入 L1 的候选条目上限"),
    no_fetch: bool = typer.Option(False, "--no-fetch", help="跳过抓取，只处理库中已有条目"),
    all_time: bool = typer.Option(
        False, "--all-time", help="不限时间窗，只去重（每个信源仍只取最新 fetch_limit 条）"
    ),
) -> None:
    """抓取 → L0 规则 → L1 粗筛 → L2 精读 → 分级，写入当天 digest。

    与 Web /ops 的"立即运行"、定时任务共用一把锁（data/run.lock），已在运行时直接退出。"""
    from secondbrain import ops

    def remember(status: str) -> None:
        if os.environ.get("SB_SCHEDULED_RUN") != "1":
            return
        try:
            schedule.record_result(status)
        except OSError:
            typer.echo("! 无法保存定时运行状态，请检查工作区写入权限。", err=True)

    try:
        report = ops.run_once(typer.echo, limit=limit, no_fetch=no_fetch, all_time=all_time)
    except ops.OpsError as exc:
        remember("locked" if isinstance(exc, ops.RunLocked) else "failed")
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except Exception:
        remember("failed")
        raise
    if report.aborted:
        remember("failed")
        raise typer.Exit(code=1)
    has_work = bool(report.fetch_added or report.l0_checked or report.lanes)
    if report.fetch_failures or report.l1_failed or report.l2_failed or report.errors:
        remember("partial" if has_work else "failed")
    else:
        remember("success" if has_work else "empty")


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def _lane_line(position: int, row, l1: dict, l2: dict | None) -> list[str]:
    deep = " · 深读" if row["is_deep_read"] else ""
    minutes = f"{row['est_minutes']} 分钟"
    if row["budget"] < row["est_minutes"]:
        minutes = f"速读约 {row['budget']} 分钟 · 全文约 {row['est_minutes']} 分钟"
    deferred = f" · 顺延自 {row['deferred_from']}" if row["deferred_from"] else ""
    if row["extract_method"] == "no_transcript":
        deep += " · 无字幕"
    if row["is_backfill"]:
        deep += " · 经典回补"
    lines = [
        f"{position}. {_flat(row['title'])}",
        f"   {row['source_id']} · {minutes}{deep}{deferred}",
    ]
    if l2:
        lines.append(f"   TL;DR：{_flat(l2['tldr'])}")
        lines.append(f"   理由：{_flat(l2['why_for_you'])}")
        if l2.get("prerequisites"):
            lines.append(f"   前置知识：{'、'.join(l2['prerequisites'])}")
    else:
        lines.append(f"   理由：{_flat(l1.get('one_line_reason', ''))}")
    lines.append(f"   {row['url']}")
    return lines


@digest_app.command("show")
def digest_show(
    day: str | None = typer.Option(None, "--date", help="日期 YYYY-MM-DD，默认最近一次 digest"),
) -> None:
    """按 lane 展示某天的分级推荐。"""
    _, fs, _ = _load_pipeline_settings()
    conn = db.connect()
    try:
        day = day or db.latest_digest_date(conn)
        if not day:
            typer.echo("（还没有 digest，先运行 sb run）")
            return
        rows = db.digest_rows(conn, day)
        l1 = db.latest_assessments(conn, "L1")
        l2 = db.latest_assessments(conn, "L2")
        backlog = [d for _, d in db.past_must_reads(conn, day)]
    finally:
        conn.close()
    if not rows:
        typer.echo(f"（{day} 没有 digest）")
        return
    by_lane: dict[str, list] = {}
    for row in rows:
        by_lane.setdefault(row["lane"], []).append(row)
    typer.echo(f"# Digest {day}\n")
    for lane in DETAIL_LANES:
        entries = by_lane.get(lane, [])
        if lane == "deferred" and not entries:
            continue
        typer.echo(f"## {LANE_TITLES[lane]}（{len(entries)}）")
        if not entries:
            typer.echo("（空）")
        for position, row in enumerate(entries, start=1):
            item = row["item_id"]
            for line in _lane_line(position, row, l1.get(item, {}), l2.get(item)):
                typer.echo(line)
        typer.echo("")
    fyi = by_lane.get("fyi", [])
    typer.echo(f"## {LANE_TITLES['fyi']}（{len(fyi)}）")
    for row in fyi[:FYI_SHOWN]:
        reason = l1.get(row["item_id"], {}).get("one_line_reason", "")
        typer.echo(f"- {_truncate(_flat(row['title']), 70)}（{row['source_id']}）{_flat(reason)}")
    if len(fyi) > FYI_SHOWN:
        typer.echo(f"- …… 另有 {len(fyi) - FYI_SHOWN} 条")
    typer.echo(f"\n归档 {len(by_lane.get('archived', []))} 条")
    used = sum(r["budget"] for r in rows if r["lane"] in TOP_LANES)
    typer.echo(
        f"总耗时 {used} / 预算 {fs.daily_budget_minutes} 分钟；此前未读的必读积压 {len(backlog)} 条"
    )


@app.command()
def usage(
    since: str | None = typer.Option(None, "--since", help="统计该时间段，如 1d、7d；默认全部"),
) -> None:
    """按阶段与模型汇总 LLM token 用量与估算费用。"""
    cutoff = datetime.now(UTC) - parse_since(since) if since else None
    conn = db.connect()
    try:
        rows = summarize(conn, cutoff)
    finally:
        conn.close()
    if not rows:
        typer.echo("（没有 LLM 调用记录）")
        return
    typer.echo(
        f"{'stage':<6} {'model':<18} {'calls':>5} {'prompt':>10} {'cache_hit':>10} "
        f"{'completion':>10} {'cost_usd':>10}"
    )
    total = 0.0
    for r in rows:
        total += r["cost_usd"]
        typer.echo(
            f"{r['stage']:<6} {r['model']:<18} {r['calls']:>5} {r['prompt_tokens']:>10} "
            f"{r['cache_hit_tokens']:>10} {r['completion_tokens']:>10} {r['cost_usd']:>10.4f}"
        )
    typer.echo(f"合计估算费用：${total:.4f}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="监听地址（默认只监听本机）"),
    port: int = typer.Option(8000, "--port", help="端口"),
) -> None:
    """启动本地 Web UI。"""
    import uvicorn

    from secondbrain.web.app import create_app

    if host not in ("127.0.0.1", "localhost", "::1"):
        typer.echo(f"{WARN} 监听 {host}：局域网内其他设备也能访问，且没有登录保护")
    typer.echo(f"Second Brain：http://{host}:{port}/  （Ctrl+C 退出）")
    uvicorn.run(create_app(extra_hosts=(host,)), host=host, port=port, log_level="info")


def _peak_note(local, fs) -> list[str]:
    lines = []
    for check in schedule.utc_checks(local, fs.pricing_schedule):
        status = "高峰时段（全价）" if check.peak else "非高峰（半价）"
        lines.append(f"  {check.label}：本地 {local:%H:%M} = UTC {check.utc:%H:%M}，{status}")
    return lines


@schedule_app.command("install")
def schedule_install(
    at: str = typer.Option(schedule.DEFAULT_TIME, "--time", help="每天运行的本地时间 HH:MM"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印将写入的 plist 与命令，不做改动"),
) -> None:
    """生成 LaunchAgent，每天在指定本地时间运行 `uv run sb run`。"""
    try:
        local = schedule.parse_time(at)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    _, fs, _ = _load_pipeline_settings()
    log_dir = config.data_dir() / "logs"
    plist = schedule.build_plist(local, config.PROJECT_ROOT, log_dir, schedule.find_uv())
    target = schedule.plist_path()
    notes = _peak_note(local, fs)
    tz = datetime.now().astimezone().tzname()
    typer.echo(f"每天本地 {local:%H:%M}（本机时区 {tz}）运行 `uv run sb run`；高峰按 UTC 判断：")
    for line in notes:
        typer.echo(line)
    if any("高峰时段" in line for line in notes):
        typer.echo(f"{WARN} 该时间落在 DeepSeek 高峰时段（UTC 周一至周五 01–04、06–10），费用翻倍")
    typer.echo(f"日志：{log_dir}/run.log、run.err.log")
    command = ["launchctl", "load", "-w", str(target)]
    if dry_run:
        typer.echo(f"\n[dry-run] 将写入 {target}：\n")
        typer.echo(plist.decode())
        typer.echo(f"[dry-run] 将执行：{' '.join(command)}")
        return
    schedule.install(local, config.PROJECT_ROOT, log_dir, runner=subprocess.run)
    typer.echo(f"{OK} 已安装 {target}")


@schedule_app.command("uninstall")
def schedule_uninstall(
    dry_run: bool = typer.Option(False, "--dry-run", help="只打印将执行的操作，不做改动"),
) -> None:
    """卸载 LaunchAgent。"""
    target = schedule.plist_path()
    command = ["launchctl", "unload", "-w", str(target)]
    if dry_run:
        exists = "存在" if target.exists() else "不存在"
        typer.echo(f"[dry-run] 将执行：{' '.join(command)}")
        typer.echo(f"[dry-run] 将删除：{target}（当前{exists}）")
        return
    if not schedule.uninstall(runner=subprocess.run):
        typer.echo(f"{WARN} 未安装：{target} 不存在")
        return
    typer.echo(f"{OK} 已卸载 {target}")


@profile_app.command("update")
def profile_update(
    dry_run: bool = typer.Option(
        True, "--dry-run/--apply", help="默认只打印 diff；--apply 备份旧版后写入"
    ),
) -> None:
    """根据近期反馈，让 strong 模型提出 profile.md 修改提案，打印 unified diff。"""
    from secondbrain import ops
    from secondbrain.llm.usage import record_call
    from secondbrain.profile.feedback import recent_feedback
    from secondbrain.profile.rewrite import generate_update, save_profile

    config.load_env()
    settings, fs, _ = _load_pipeline_settings()
    pers = fs.personalize
    now = datetime.now(UTC)
    conn = db.connect()
    try:
        feedback = recent_feedback(conn, now, pers.feedback_window_days, pers.summary_max_items)
        if len(feedback) < pers.min_feedback_for_update:
            typer.echo(
                f"无足够反馈，不提议修改（近 {pers.feedback_window_days} 天内 "
                f"不感兴趣 / 太浅 / 有收获 / 太难 / 没价值 共 {len(feedback)} 条，"
                f"至少需要 {pers.min_feedback_for_update} 条）"
            )
            return
        try:
            backend_name, backend, fs = ops.select_backend(settings, fs)
        except ops.OpsError as exc:
            typer.echo(f"{FAIL} {exc}", err=True)
            raise typer.Exit(code=1) from exc
        path, created = config.ensure_profile()
        if created:
            typer.echo(f"{WARN} 已从 example 生成 {path}")
        typer.echo(f"LLM 后端：{backend_name}；依据 {len(feedback)} 条反馈生成提案")
        try:
            result = generate_update(backend, path.read_text(encoding="utf-8"), feedback)
        except LLMError as exc:
            if exc.usage:
                record_call(
                    conn, backend.name, "PROFILE", exc.usage, now, fs.pricing, fs.pricing_schedule
                )
                conn.commit()
            typer.echo(f"{FAIL} {exc}", err=True)
            raise typer.Exit(code=1) from exc
        cost = record_call(
            conn, backend.name, "PROFILE", result.usage, now, fs.pricing, fs.pricing_schedule
        )
        conn.commit()
    finally:
        conn.close()

    typer.echo(f"本次估算费用 ${cost:.4f}")
    if result.summary:
        typer.echo(f"提案摘要：{result.summary}")
    for line in result.applied:
        typer.echo(f"{OK} {line}")
    for line in result.rejected:
        typer.echo(f"{FAIL} 已拒绝：{line}")
    if not result.changed:
        typer.echo("提案没有可应用的修改，profile 不变")
        return
    typer.echo("")
    typer.echo(result.diff(path.name), nl=False)
    if dry_run:
        typer.echo("\n（dry-run：未写入；确认后用 --apply 应用）")
        return
    backup = save_profile(path, result.new_text, config.data_dir() / "profile_history", now)
    typer.echo(f"\n{OK} 已写入 {path}；旧版本备份为 {backup}")


@sources_app.command("tune")
def sources_tune() -> None:
    """只读的信源统计：反馈分布、近期产出与低产出停用建议（ADR 0018）。
    反馈不再用来调整 trust；trust 请在 config/sources.yaml 或 Web /sources 中手动设置。"""
    from secondbrain.profile.tune import DISTRIBUTION_KINDS, feedback_distribution, source_yields

    _, fs, _ = _load_pipeline_settings()
    sources = _load_sources_or_exit()
    pers = fs.personalize
    conn = db.connect()
    try:
        dist = feedback_distribution(conn)
        yields = source_yields(conn, sources, datetime.now(UTC), pers)
    finally:
        conn.close()
    if not sources:
        typer.echo("还没有信源，去 /sources 添加")
        return
    labels = "  ".join(db.FEEDBACK_KINDS[k] for k in DISTRIBUTION_KINDS)
    width = max(len(s.id) for s in sources)
    typer.echo(
        f"反馈分布（各条目当前状态：{labels}）与近 {pers.yield_window_days} 天产出；只供参考"
    )
    for s in sources:
        counts = dist.get(s.id, {})
        shown = " ".join(f"{counts.get(k, 0):>3}" for k in DISTRIBUTION_KINDS)
        y = yields[s.id]
        typer.echo(
            f"{s.id.ljust(width)}  trust {s.trust}  反馈 {shown}  "
            f"入库 {y.items:>3} 精读 {y.l2:>3} 进入推荐 {y.front:>3}"
        )
    low = [y for y in yields.values() if y.low_yield]
    typer.echo(
        f"\n低产出信源（近 {pers.yield_window_days} 天入库 ≥ {pers.low_yield_min_items} 条、"
        f"进入推荐 0 条）：{len(low)} 个"
    )
    for y in low:
        typer.echo(
            f"{WARN} {y.source_id}：入库 {y.items}，精读 {y.l2}，进入推荐 0 —— 建议停用"
            "（在 Web /sources 一键停用，或改 config/sources.yaml）"
        )


@app.command()
def deep(
    item_id: int = typer.Argument(..., help="条目 id（见 sb items list 或 Web 详情页）"),
    force: bool = typer.Option(False, "--force", help="已有精读结果时仍重新精读"),
) -> None:
    """按需精读单条：长内容自动分块 map-reduce，视频要点带时间戳链接。"""
    from secondbrain import ops
    from secondbrain.extract.transcript import key_point_link
    from secondbrain.pipeline.run import deep_one

    config.load_env()
    settings, fs, _ = _load_pipeline_settings()
    conn = db.connect()
    try:
        row = db.item_detail(conn, item_id)
        if row is None:
            typer.echo(f"{FAIL} 条目不存在：{item_id}", err=True)
            raise typer.Exit(code=1)
        existing = db.item_assessment(conn, item_id, "L2")
        typer.echo(f"#{item_id} {row['title']}（{row['source_id']}）")
        if existing and not force:
            typer.echo(f"{WARN} 已有精读结果（如需重新精读加 --force）：\n")
            _print_l2(existing, row["url"], key_point_link)
            return
        try:
            _, backend, fs = ops.select_backend(settings, fs)
        except ops.OpsError as exc:
            typer.echo(f"{FAIL} {exc}", err=True)
            raise typer.Exit(code=1) from exc
        profile_file, _ = config.ensure_profile()
        outcome = deep_one(conn, fs, backend, load_profile(profile_file), row, datetime.now(UTC))
    finally:
        conn.close()
    typer.echo(f"预估 ${outcome.estimate:.4f}；实际估算费用 ${outcome.cost:.4f}")
    if outcome.response is None:
        typer.echo(f"{FAIL} {outcome.error}", err=True)
        raise typer.Exit(code=1)
    typer.echo("")
    _print_l2(outcome.response.model_dump(), row["url"], key_point_link)


@app.command()
def add(
    urls: Annotated[list[str] | None, typer.Argument(help="文章 URL；本地 PDF/文本可省略")] = None,
    read: bool = typer.Option(False, "--read/--later", help="只登记已读；默认加入稍后清单"),
    title: str | None = typer.Option(None, "--title", help="本地材料标题"),
    feedback: str | None = typer.Option(
        None, "--feedback", help="读后反馈（仅 --read）：gained | too_easy | too_hard | worthless"
    ),
    ingest: bool = typer.Option(False, "--ingest", help="导入后整理入 wiki，不改变阅读状态"),
    text_file: str | None = typer.Option(None, "--text-file", help="独立文本或单个 URL 的正文"),
    pdf_file: str | None = typer.Option(None, "--pdf", help="独立 PDF 或单个 URL 的原文件，≤30MB"),
    reference_only: bool = typer.Option(False, "--reference", help="仅保存网页引用，不抓取正文"),
    notes_file: str | None = typer.Option(None, "--notes-file", help="已读材料的外部学习笔记"),
    discussion_url: str | None = typer.Option(None, "--discussion-url"),
    refetch: bool = typer.Option(
        False, "--refetch", help="已存在的条目也重新抓取（仅在拿到更完整正文时替换）"
    ),
) -> None:
    """导入 URL、本地 PDF 或文本到材料库；不要求信源、推荐或读后反馈。"""
    from pathlib import Path

    from secondbrain import ops

    try:
        text = Path(text_file).read_text(encoding="utf-8") if text_file else None
        pdf = Path(pdf_file).read_bytes() if pdf_file else None
        learning_notes = Path(notes_file).read_text(encoding="utf-8") if notes_file else None
    except OSError as exc:
        raise typer.BadParameter(f"无法读取材料文件：{exc}") from exc
    try:
        out = ops.add_manual(
            urls or [],
            typer.echo,
            state="read" if read else "later",
            title=title,
            feedback=feedback,
            ingest=ingest,
            text=text,
            pdf=pdf,
            refetch=refetch,
            reference_only=reference_only, learning_notes=learning_notes,
            discussion_url=discussion_url,
        )
    except ops.OpsError as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    results = out["results"]
    for result in results:
        _show_acquisition(result.get("acquisition") or {})
    counts = {
        k: sum(r["status"].startswith(k) for r in results) for k in ("新增", "已存在", "失败")
    }
    typer.echo("合计：" + "，".join(f"{k} {v}" for k, v in counts.items()))
    if out["ingest"]:
        typer.echo(f"编入 wiki 费用 ${out['ingest']['cost']:.4f}")
    if counts["失败"] or (out["ingest"] and out["ingest"]["failures"]):
        raise typer.Exit(code=1)


@app.command()
def summary(
    item_id: int = typer.Argument(..., help="条目 id"),
    force: bool = typer.Option(False, "--force", help="已有深度速读时重新生成"),
) -> None:
    """深度速读：读全文（长内容分块提要后汇总），输出方法、结果、局限、前置知识等。"""
    from secondbrain import ops
    from secondbrain.extract.transcript import key_point_link

    try:
        out = ops.deep_summary(item_id, typer.echo, force=force)
    except ops.OpsError as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    conn = db.connect()
    try:
        url = db.item_detail(conn, item_id)["url"]
    finally:
        conn.close()
    d = out.data
    typer.echo(f"\n## 问题与动机\n{_flat(d['problem'])}")
    for title, key in (
        ("核心方法", "method"),
        ("关键结果", "results"),
        ("局限与争议", "limitations"),
    ):
        typer.echo(f"\n## {title}")
        for point in d[key]:
            text, link = key_point_link(_flat(point), url)
            typer.echo(f"- {text}" + (f"  {link}" if link else ""))
    typer.echo(f"\n## 与已有知识的关系\n{_flat(d['relation_to_known'])}")
    typer.echo("\n## 值得精读的章节")
    for s in d["sections_to_read"] or [{"name": "（无）", "reason": ""}]:
        typer.echo(f"- {s['name']}" + (f"：{_flat(s['reason'])}" if s["reason"] else ""))
    typer.echo("\n## 需要补的前置知识")
    for p in d["prerequisites"] or [{"name": "（无）", "why": ""}]:
        typer.echo(f"- {p['name']}" + (f"：{_flat(p['why'])}" if p["why"] else ""))
    note = "（缓存）" if out.cached else f"（本次费用 ${out.cost:.4f}）"
    typer.echo(f"\n生成于 {d['_created_at']} · {d['_model']}{note}")


@app.command()
def prereq(
    item_id: int = typer.Argument(..., help="条目 id"),
    force: bool = typer.Option(False, "--force", help="重新生成 AI 讲解"),
) -> None:
    """补前置：链接已有知识页，为缺少的知识点生成简短讲解。"""
    from secondbrain import ops

    try:
        report = ops.prerequisites(item_id, typer.echo, force=force)
    except ops.OpsError as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for e in report.entries:
        typer.echo(f"\n## {e.name}" + (f"（{_flat(e.why)}）" if e.why else ""))
        if e.page_slug:
            typer.echo(f"{OK} wiki 已有：[[{e.page_slug}]] {e.page_title}")
        elif e.explanation:
            typer.echo(_flat(e.explanation))
        else:
            typer.echo(f"{WARN} 没有生成讲解")
        for x in e.explainers:
            typer.echo(f"  讲解类条目 #{x['id']} {x['title']}  {x['url']}")
    typer.echo(
        f"\n共 {len(report.entries)} 个前置知识；"
        f"本次新生成 {report.generated} 条讲解，费用 ${report.cost:.4f}"
    )


def _print_l2(l2: dict, url: str, key_point_link) -> None:
    typer.echo(f"TL;DR：{_flat(l2['tldr'])}")
    typer.echo("要点：")
    for point in l2["key_points"]:
        text, link = key_point_link(_flat(point), url)
        typer.echo(f"  - {text}" + (f"\n    {link}" if link else ""))
    typer.echo(f"理由：{_flat(l2['why_for_you'])}")
    typer.echo(f"预计 {l2['est_minutes']} 分钟")
    if l2.get("prerequisites"):
        typer.echo(f"前置知识：{'、'.join(l2['prerequisites'])}")


def _open_wiki():
    return open_wiki(config.wiki_dir(), config.raw_dir())


@wiki_app.command("sync")
def wiki_sync(
    apply: str | None = typer.Option(None, "--apply", help="确认应用预览token；省略则只读预览"),
    model: str | None = typer.Option(
        None, "--model", help="与 --apply 同用：ChatGPT 套餐后端下本次使用的模型"
    ),
) -> None:
    """预览并显式同步材料变更；回收/恢复不删除个人内容。"""
    from secondbrain import ops
    from secondbrain.wiki.store import WikiError
    from secondbrain.wiki.sync import apply_sync, preview_sync

    try:
        if apply is not None:
            result = apply_sync(apply, typer.echo, model=model)
            typer.echo(
                f"新建 {len(result['created'])} 页，更新 {len(result['updated'])} 页，"
                f"撤下 {len(result['withdrawn'])} 页，待复核 {len(result['review'])} 页，"
                f"恢复 {len(result['restored'])} 页；{result['cost_text']}"
            )
            for error in result["errors"]:
                typer.echo(error, err=True)
            if result["failures"]:
                raise typer.Exit(code=1)
            return
        plan = preview_sync()
        for change in plan["changes"]:
            typer.echo(f"#{change['item_id']} {change['title']}：{change['reason']}")
            for page in change["pages"]:
                typer.echo(f"  {page['slug']} · {page['effect']}")
        if not plan["changes"]:
            typer.echo("没有待同步变更")
        if any(change["needs_ingest"] for change in plan["changes"]):
            typer.echo("确认后包含模型增量整理，仍受既有单次费用上限约束。")
        typer.echo(f"预览token：{plan['token']}")
        typer.echo(f"应用：sb wiki sync --apply {plan['token']}")
    except (ops.OpsError, WikiError, ValueError) as exc:
        raise typer.BadParameter(str(exc)) from exc


@wiki_app.command("reindex")
def wiki_reindex() -> None:
    """从同一 vault 的 Markdown 重建目录；图谱与反向链接实时派生。"""
    from secondbrain.wiki.classification import sync_material_kinds
    from secondbrain.wiki.graph import build_graph
    from secondbrain.wiki.topics import sync_topic_members

    wiki = _open_wiki()
    conn = db.connect()
    try:
        sync_material_kinds(wiki, conn)
    finally:
        conn.close()
    sync_topic_members(wiki)
    wiki.rebuild_index()
    graph = build_graph(wiki)
    typer.echo(f"已重新索引：{len(graph['nodes'])} 页，{len(graph['edges'])} 条页面链接")


@wiki_app.command("show")
def wiki_show(name: str) -> None:
    """打开知识页正文、关联与反向链接；同名时要求使用稳定 ID。"""
    from secondbrain.wiki.graph import page_connections

    wiki = _open_wiki()
    candidates = wiki.resolve(name)
    if len(candidates) != 1:
        choices = "、".join(page.slug for page in candidates) or "无匹配页面"
        raise typer.BadParameter(f"无法唯一定位 {name}：{choices}")
    page = candidates[0]
    typer.echo(page.body)
    connections = page_connections(wiki, page)
    for key, label in (("outgoing", "关联"), ("backlinks", "反向链接")):
        typer.echo(f"\n{label}：" + "、".join(p.slug for p in connections[key]))
    for key, label in (("missing", "缺失"), ("ambiguous", "歧义")):
        if connections[key]:
            typer.echo(f"{label}：" + "、".join(connections[key]))


@wiki_app.command("search")
def wiki_search(
    query: str | None = typer.Argument(None, help="检索词，空白分隔，各词之间为“或”"),
    limit: int | None = typer.Option(
        None, "--limit", help="最多显示的页数（默认 wiki.related_pages）"
    ),
    rebuild: bool = typer.Option(False, "--rebuild", help="先丢弃并全量重建检索索引"),
) -> None:
    """库内检索（只读知识页，不调用模型）：直接命中，并沿主题与有依据链接扩展。"""
    from secondbrain.wiki import search
    from secondbrain.wiki.organize import load_wiki

    if query is None and not rebuild:
        raise typer.BadParameter("请给出检索词，或使用 --rebuild 重建索引")
    wiki = load_wiki()
    if rebuild:
        count = search.rebuild_index(wiki)
        typer.echo(f"已重建检索索引：{count} 页（{search.index_path()}）")
    if query is None:
        return
    if limit is None:
        limit = _load_pipeline_settings()[1].wiki.related_pages
    result = search.search(wiki, search.query_terms(query), limit)
    typer.echo(f"检索词：{'、'.join(result.terms)}")
    typer.echo(f"来源：{result.summary_line()}")
    for i, hit in enumerate(result.hits, 1):
        rank = f"，rank {hit.rank:.2f}" if hit.rank is not None else ""
        typer.echo(f"\n{i}. {hit.page.title}（{hit.page.slug}）· {'、'.join(hit.sources)}{rank}")
        if hit.page.meta.get("summary"):
            typer.echo(f"   摘要：{_flat(str(hit.page.meta['summary']))}")
        if hit.snippet:
            typer.echo(f"   片段：{hit.snippet}")
    if not result.hits:
        typer.echo("没有命中的页面")


@wiki_app.command("graph")
def wiki_graph(
    focus: str | None = typer.Option(None, "--focus", help="以名称或稳定 ID 为中心"),
    depth: int = typer.Option(1, "--depth", min=1, help="局部网络的直接邻居展开层数"),
    drafts: bool = typer.Option(False, "--drafts", help="额外显示未登记阅读的机器草稿"),
) -> None:
    """列出全局或局部网络；普通连线仅表示 Markdown 页面链接。"""
    from secondbrain.wiki.graph import build_graph

    wiki = _open_wiki()
    graph = build_graph(wiki, include_drafts=drafts)
    selected = {node["id"] for node in graph["nodes"]}
    if focus:
        candidates = wiki.resolve(focus)
        if len(candidates) != 1:
            choices = "、".join(page.slug for page in candidates) or "无匹配页面"
            raise typer.BadParameter(f"无法唯一定位 {focus}：{choices}")
        if candidates[0].slug not in selected:
            raise typer.BadParameter("这是机器草稿；先登记阅读，或显式加 --drafts 查看")
        selected = {candidates[0].slug}
        adjacent = {node["id"]: set() for node in graph["nodes"]}
        for edge in graph["edges"]:
            adjacent[edge["source"]].add(edge["target"])
            adjacent[edge["target"]].add(edge["source"])
        frontier = selected.copy()
        for _ in range(depth):
            frontier = {neighbor for node in frontier for neighbor in adjacent[node]} - selected
            selected.update(frontier)
            if not frontier:
                break
    for node in graph["nodes"]:
        if node["id"] in selected:
            typer.echo(f"{node['id']} · {node['label']} · {node['url']}")
    for edge in graph["edges"]:
        if edge["source"] in selected and edge["target"] in selected:
            typer.echo(f"[[{edge['source']}]] — [[{edge['target']}]]")
    if not selected:
        typer.echo("知识网络为空；可先导入材料并整理入 wiki。")


@wiki_app.command("ingest")
def wiki_ingest(
    item_ids: Annotated[list[int] | None, typer.Argument(help="要编入 wiki 的材料 ID")] = None,
    pending: bool = typer.Option(
        False, "--pending", help="整理已登记阅读且尚未完成整理的材料"
    ),
    force: bool = typer.Option(False, "--force", help="已编入过的条目也重新编入"),
    include_notes: bool = typer.Option(
        False, "--include-notes", help="允许将个人学习记录发送给模型"
    ),
    model: str | None = typer.Option(
        None, "--model", help="ChatGPT 套餐后端下本次使用的模型（须在账号模型目录中）"
    ),
) -> None:
    """显式调用模型整理知识；默认不发送独立的个人学习记录。

    走设置中的 LLM 后端（llm.backend，所有 LLM 路径共用；选了 ChatGPT 套餐时用套餐，
    失败不切换后端）。"""
    from secondbrain import ops
    from secondbrain.wiki.ingest import pending_items

    if bool(item_ids) == pending:
        raise typer.BadParameter("请给出材料 ID，或使用 --pending（二选一）")
    wiki = _open_wiki()
    conn = db.connect()
    try:
        if pending:
            ids = pending_items(conn, wiki)
        else:
            ids = list(dict.fromkeys(item_ids or []))
        typer.echo(f"wiki：{wiki.root}（{len(wiki.pages)} 个页面）")
        if not ids:
            typer.echo("没有需要整理的已读材料")
            return
    finally:
        conn.close()
    try:
        summary = ops.ingest_items(
            ids, typer.echo, force=force, include_notes=include_notes, require_read=pending,
            model=model, maintenance_hint=False,
        )
    except ops.OpsError as exc:
        typer.echo(f"{FAIL} {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"\n合计{summary.cost_text()}；wiki 现有 {summary.pages} 个页面")
    if summary.created or summary.updated:
        from secondbrain.wiki.auto_organize import after_ingest

        after_ingest(typer.echo, model=model)
    if summary.failures:
        raise typer.Exit(code=1)


@wiki_app.command("lint")
def wiki_lint(
    use_llm: bool = typer.Option(False, "--llm", help="另用 cheap 模型检查可能矛盾的说法"),
) -> None:
    """检查断链 / 缺失页面、孤立页、frontmatter 缺字段、index 不一致。只报告，不修改。"""
    from secondbrain import ops
    from secondbrain.wiki.lint import lint, llm_contradictions, report_sections

    wiki = _open_wiki()
    report = lint(wiki)
    typer.echo(f"wiki：{wiki.root}（{len(wiki.pages)} 个页面）")
    sections = report_sections(report)
    if use_llm and wiki.pages:
        config.load_env()
        settings, fs, _ = _load_pipeline_settings()
        try:
            _, backend, fs = ops.select_backend(settings, fs)
            findings = llm_contradictions(wiki, backend)
            sections.append(
                (
                    "可能矛盾（LLM）",
                    [f"{', '.join(i.pages)}：{i.description}" for i in findings.issues],
                )
            )
        except (LLMError, ops.OpsError) as exc:
            typer.echo(f"{FAIL} LLM 检查失败：{exc}")
    for title, lines in sections:
        typer.echo(f"\n## {title}（{len(lines)}）")
        for line in lines:
            typer.echo(f"- {line}")
    typer.echo(f"\n共 {sum(len(lines) for _, lines in sections)} 项")


@wiki_app.command("relation")
def wiki_relation(
    source: str, target: str, mode: str,
    reason: str = typer.Option("", "--reason", help="人工关联依据或禁止原因"),
) -> None:
    """pin / block / reset 人工关联；不调用模型，后续 AI 必须遵守。"""
    from secondbrain.wiki.relations import set_relation
    from secondbrain.wiki.store import WikiError

    try:
        result = set_relation(_open_wiki(), source, target, mode, reason)
    except WikiError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{result['source']} ↔ {result['target']}：{result['mode']} · {result['reason']}")


def _rewrite_output(result: dict) -> None:
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("status") in {"failed", "interrupted"}:
        raise typer.Exit(code=1)


@rewrite_app.command("start")
def rewrite_start(
    page: str = typer.Argument(help="页面名称或稳定路径"),
    context: str = typer.Option(..., "--context", help="仅本轮使用的语境与调整要求"),
) -> None:
    """生成新草稿；不改画像、不写回原页面。"""
    from secondbrain.wiki.rewrite import start_session
    from secondbrain.wiki.store import WikiError

    try:
        result = start_session(page, context, echo=typer.echo)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("continue")
def rewrite_continue(session: str, message: str) -> None:
    """在同一会话继续调整草稿；仍不修改页面。"""
    from secondbrain.wiki.rewrite import continue_session
    from secondbrain.wiki.store import WikiError

    try:
        result = continue_session(session, message, echo=typer.echo)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("show")
def rewrite_show(session: str) -> None:
    """读取持久会话，不重放模型请求。"""
    from secondbrain.wiki.rewrite import get_session
    from secondbrain.wiki.store import WikiError

    try:
        result = get_session(session)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("sessions")
def rewrite_sessions(page: str) -> None:
    """查找该知识页的会话。"""
    from secondbrain.wiki.rewrite import list_sessions
    from secondbrain.wiki.store import WikiError

    try:
        result = list_sessions(page)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@rewrite_app.command("apply")
def rewrite_apply(session: str) -> None:
    """采用草稿，先核对页面未变化并保存旧版本。"""
    from secondbrain.wiki.rewrite import apply_revision
    from secondbrain.wiki.store import WikiError

    try:
        result = apply_revision(session, echo=typer.echo)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("history")
def rewrite_history(page: str) -> None:
    """查看此页可恢复的版本。"""
    from secondbrain.wiki.rewrite import history
    from secondbrain.wiki.store import WikiError

    try:
        result = history(page)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@rewrite_app.command("restore")
def rewrite_restore(page: str, revision: str) -> None:
    """恢复一个历史版本；当前版本仍保留，不调用模型。"""
    from secondbrain.wiki.rewrite import restore_revision
    from secondbrain.wiki.store import WikiError

    try:
        result = restore_revision(page, revision, echo=typer.echo)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("delete-session")
def rewrite_delete_session(session: str) -> None:
    """删除会话与草稿，不改已采用正文、版本或用量记录。"""
    from secondbrain.wiki.rewrite import delete_session
    from secondbrain.wiki.store import WikiError

    try:
        result = delete_session(session)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@rewrite_app.command("clear-history")
def rewrite_clear_history(page: str, yes: bool = typer.Option(False, "--yes")) -> None:
    """显式清空回退点，不改当前页面或会话。"""
    from secondbrain.wiki.rewrite import clear_history
    from secondbrain.wiki.store import WikiError

    if not yes:
        raise typer.BadParameter("此操作移除旧版本回退点；确认后加 --yes，当前正文保留")
    try:
        result = clear_history(page)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    _rewrite_output(result)


@wiki_app.command("manage")
def wiki_manage(
    action: str = typer.Argument(help="trash / restore"),
    pages: Annotated[list[str], typer.Argument(help="一个或多个知识页稳定路径")] = ...,
    yes: bool = typer.Option(False, "--yes", help="确认回收；不删除正文或来源"),
) -> None:
    """回收前展示受影响反链；恢复不生成模型请求。"""
    from secondbrain.wiki.management import manage_pages, removal_impact
    from secondbrain.wiki.store import WikiError

    wiki = _open_wiki()
    try:
        if action == "trash" and not yes:
            for impact in removal_impact(wiki, pages):
                typer.echo(f"{impact['page'].title}：{len(impact['backlinks'])} 个引用页面")
                for source in impact["backlinks"]:
                    typer.echo(f"  {source.title}")
            typer.echo("确认回收后加 --yes；正文、个人笔记与原材料保留。")
            return
        changed = manage_pages(wiki, pages, action)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"已{'回收' if action == 'trash' else '恢复'} {len(changed)} 个知识页")


@wiki_app.command("kind")
def wiki_kind(page: str, kind: str) -> None:
    """手动归类：concept / entity / paper / article / video / other。"""
    from secondbrain.wiki.management import set_kind
    from secondbrain.wiki.store import WikiError

    try:
        set_kind(_open_wiki(), page, kind)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo("知识页类别已更新；正文和链接保持不变")


@topic_app.command("create")
def wiki_topic_create(
    slug: str,
    title: str = typer.Option(..., "--title", help="主题标题"),
    summary: str = typer.Option("", "--summary", help="一行摘要，写入 index.md"),
) -> None:
    """新建人工主题页（含空的成员清单小节）；不调用模型。"""
    from secondbrain.wiki.store import WikiError
    from secondbrain.wiki.topics import create_topic

    try:
        page = create_topic(_open_wiki(), slug, title, summary)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"已新建主题：{page.slug} · {page.title}")


@topic_app.command("set")
def wiki_topic_set(
    page: str,
    topics: Annotated[list[str], typer.Argument(help="一个或多个主题页名称或稳定 ID")],
) -> None:
    """覆盖该页的主题列表；只改 frontmatter，再重建主题页成员清单与目录。"""
    from secondbrain.wiki.store import WikiError
    from secondbrain.wiki.topics import set_topics

    try:
        result = set_topics(_open_wiki(), page, topics)
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"{page} 的主题：" + "、".join(result))


@topic_app.command("clear")
def wiki_topic_clear(page: str) -> None:
    """移除该页的全部主题归属。"""
    from secondbrain.wiki.store import WikiError
    from secondbrain.wiki.topics import set_topics

    try:
        set_topics(_open_wiki(), page, [])
    except (WikiError, ValueError, OSError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(f"已移除 {page} 的主题归属")


@topic_app.command("list")
def wiki_topic_list() -> None:
    """列出主题及成员数，以及未归入任何主题的可见页面数量。"""
    from secondbrain.wiki.topics import page_topics, topic_members

    wiki = _open_wiki()
    topics = sorted(
        (page for page in wiki.pages.values() if page.type == "topic" and page.is_visible),
        key=lambda page: (page.title.casefold(), page.slug),
    )
    for topic in topics:
        typer.echo(f"{topic.slug} · {topic.title} · {len(topic_members(wiki, topic))} 个页面")
    if not topics:
        typer.echo("暂无主题页；可用 sb wiki topic create 新建。")
    unassigned = sum(
        1 for page in wiki.pages.values()
        if page.is_visible and page.type != "topic" and not page_topics(wiki, page)
    )
    typer.echo(f"未归入任何主题：{unassigned} 个页面")


def _print_organize(proposal: dict) -> None:
    titles = proposal.get("titles") or {}

    samples = proposal.get("samples") or 1

    def name(slug: str) -> str:
        return f"{titles[slug]}（{slug}）" if slug in titles else slug

    def support(value: int | None) -> str:
        """支持度：出现在几份样本中；未在全部样本中出现的标为不稳定。"""
        if samples == 1 or value is None:
            return ""
        return f"（{value}/{samples}{'，不稳定' if value < samples else ''}）"

    typer.echo(f"提案 {proposal['id']} · {proposal.get('status')} · {proposal.get('summary', '')}")
    if proposal.get("mode") == "batch":
        typer.echo(
            f"批次维护：{len(proposal.get('scope') or {})} 个待关联页"
            f"（连同本批新归属的页面共 {len(proposal.get('focus') or [])} 页参与后续步骤）"
        )
    if samples > 1:
        typer.echo(
            f"{samples} 份样本合并：主题以第 {proposal.get('base_sample', 0) + 1} 份为基准；"
            "括号内为支持度（出现在几份样本中），未在全部样本中出现的标为“不稳定”，仍可勾选"
        )
    typer.echo(f"\n## 主题及成员（{len(proposal['topics'])}）")
    for topic in proposal["topics"]:
        label = name(topic["slug"]) if topic["slug"] in titles else (
            f"新建《{topic['title']}》（{topic['slug']}）"
        )
        values = topic.get("support") or {}
        bridged = set(topic.get("bridged") or [])
        typer.echo(f"[{topic['id']}] {label}：" + "、".join(
            name(m) + ("［双主题归属］" if m in bridged else "") + support(values.get(m))
            for m in topic["members"]
        ))
        for member, reason in (topic.get("reasons") or {}).items():
            if reason:
                typer.echo(f"    {name(member)}：{reason}")
    typer.echo(f"\n## 建议链接（{len(proposal['links'])}）")
    for link in proposal["links"]:
        typer.echo(
            f"[{link['id']}] {name(link['source'])} → {name(link['target'])}"
            f"{support(link.get('support'))}：{link['reason']}"
        )
    typer.echo(f"\n## 疑似重复（{len(proposal['merges'])}，只提示，不合并）")
    for merge in proposal["merges"]:
        typer.echo(
            f"[{merge['id']}] 保留 {name(merge['keep'])}；疑似重复 "
            + "、".join(name(slug) for slug in merge["duplicates"])
            + f"{support(merge.get('support'))}：{merge['reason']}"
        )
    for line in proposal.get("dropped") or []:
        typer.echo(f"{FAIL} 解析时丢弃：{line}")
    candidates = proposal.get("merge_candidates") or []
    if candidates:
        typer.echo(f"\n## 重复候选与判定（{len(candidates)}）")
        verdicts = {True: "重复", False: "不重复", None: "未判定"}
        for candidate in candidates:
            typer.echo(
                f"[{candidate['id']}] {name(candidate['a'])} ↔ {name(candidate['b'])}"
                f"（{'、'.join(candidate['signals'])}）：{verdicts[candidate.get('verdict')]}"
                + (f"，{candidate['reason']}" if candidate.get("reason") else "")
            )
    if "bridge_candidates" in proposal:
        from secondbrain.wiki.organize_metrics import link_origins

        origins = link_origins(proposal)
        typer.echo(
            "\n## 链接来源：" + "、".join(f"{stage} {count}" for stage, count in origins.items())
        )
        evidence = proposal["bridge_candidates"]
        kinds = {"mutual_mention": "互相提及", "mention": "单向提及", "search": "检索命中",
                 "shared_source": "仅共同来源"}
        by_kind = {label: sum(1 for c in evidence if c["kind"] == kind)
                   for kind, label in kinds.items()}
        typer.echo(
            f"## 证据候选与判定（{len(evidence)}："
            + "、".join(f"{label} {count}" for label, count in by_kind.items())
            + f"；判为链接 {sum(1 for c in evidence if c.get('verdict'))}）"
        )
        verdicts = {True: "链接", False: "不链接", None: "未判定"}
        for candidate in evidence:
            typer.echo(
                f"[{candidate['id']}] {name(candidate['a'])} ↔ {name(candidate['b'])}"
                f"（{kinds[candidate['kind']]}）：{verdicts[candidate.get('verdict')]}"
                + (support(candidate.get("support")) if candidate.get("verdict") else "")
                + (f"，{candidate['reason']}" if candidate.get("reason") else "")
            )
            for item in candidate["evidence"]:
                typer.echo(f"    证据 {item['type']}：{item['text']}")
        empty = [p["pair"] for p in proposal.get("evidence_pairs") or [] if not p["candidates"]]
        if empty:
            typer.echo(
                f"无证据候选的主题对（{len(empty)}）：" + "、".join(f"{a} × {b}" for a, b in empty)
            )
    memberships = proposal.get("membership_candidates") or []
    if memberships:
        typer.echo(f"\n## 双主题归属候选与判定（{len(memberships)}）")
        verdicts = {True: "归入", False: "不归入", None: "未判定"}
        for entry in memberships:
            typer.echo(
                f"[{entry['id']}] {name(entry['page'])} 也归入 {name(entry['topic'])}："
                f"{verdicts[entry.get('verdict')]}"
                + (support(entry.get("support")) if entry.get("verdict") else "")
                + (f"，{entry['reason']}" if entry.get("reason") else "")
            )
            for item in entry["evidence"]:
                typer.echo(f"    关联 {name(item['member'])}：{item['reason']}")
    rejected = proposal.get("rejected") or []
    if rejected:
        typer.echo(f"\n## 代码校验丢弃（{len(rejected)}）")
        counts: dict[str, int] = {}
        for entry in rejected:
            key = f"{entry['stage']} · {entry.get('kind', '')} · {entry['reason']}"
            counts[key] = counts.get(key, 0) + 1
        for key, count in sorted(counts.items()):
            typer.echo(f"  {count} × {key}")
    for entry in proposal.get("adjusted") or []:
        typer.echo(f"代码调整 {entry['item']}：{entry['reason']}")
    for entry in proposal.get("skipped") or []:
        typer.echo(f"{FAIL} 未完成 {entry['stage']} {entry['key']}：{entry['reason']}")
    stages = proposal.get("stages") or []
    if stages:
        from secondbrain.wiki.organize import cost_text

        plan = proposal.get("billing") == "plan"
        typer.echo(f"\n## 调用（{proposal.get('backend')} / {proposal.get('model')}）")
        for stage in stages:
            tokens = (f"输入 {stage.get('prompt_tokens', 0)} / 输出 "
                      f"{stage.get('completion_tokens', 0)} tokens")
            typer.echo(
                f"  {stage['title']}：{stage['calls']} 次（失败 {stage['errors']}），"
                + (f"套餐内，{tokens}" if plan else f"${stage['cost']:.4f}，{tokens}")
                + f"，{stage['seconds']} 秒"
            )
        typer.echo(
            f"  合计 {proposal.get('calls')} 次，{cost_text(proposal)}，"
            f"{proposal.get('seconds')} 秒"
        )


def _print_organize_metrics(proposal: dict | None = None) -> None:
    from secondbrain.wiki.organize import load_wiki
    from secondbrain.wiki.organize_metrics import (
        batch_outliers,
        metrics,
        metrics_lines,
        outlier_lines,
        outliers,
        proposal_state,
        support_counts,
        vault_state,
    )

    state = vault_state(load_wiki())
    titles = {slug: node["title"] for slug, node in state["nodes"].items()}
    if proposal is None:
        typer.echo("## 当前知识库指标")
        lines = metrics_lines(metrics(state))
        report = outliers(state)
    else:
        typer.echo("\n## 指标：当前 → 全部写入后预期")
        if proposal.get("status") == "applied":
            typer.echo("（该提案已写入，当前值已包含其结果）")
        expected = proposal_state(state, proposal)
        lines = metrics_lines(metrics(state), metrics(expected))
        report = outliers(expected)
        if proposal.get("mode") == "batch":
            report = batch_outliers(report, proposal, expected)
        titles |= {slug: node["title"] for slug, node in expected["nodes"].items()}
        counts = support_counts(proposal)
        if (proposal.get("samples") or 1) > 1 and counts:
            typer.echo("  支持度分布：" + "；".join(
                f"{kind} " + "、".join(f"{key} {n}" for key, n in sorted(
                    values.items(), key=lambda item: -int(item[0].split("/")[0])))
                for kind, values in counts.items()
            ))
    for line in lines:
        typer.echo(f"  {line}")
    scope = "，只列本批相关" if proposal is not None and proposal.get("mode") == "batch" else ""
    typer.echo(f"\n## 待看（离群提示，只列出，不处理{scope}）" + ("" if report else "：无"))
    for line in outlier_lines(report, titles):
        typer.echo(f"  {line}")


def _export_organize(proposal: dict, path: Path) -> None:
    from secondbrain.wiki.organize import load_wiki
    from secondbrain.wiki.organize_metrics import export_proposal, vault_state

    data = export_proposal(proposal, vault_state(load_wiki()))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=sorted),
                    encoding="utf-8")
    typer.echo(f"已导出提案 {proposal['id']} 到 {path}")


def _print_organize_compare(paths: list[Path], export: Path | None) -> None:
    from secondbrain.wiki.organize_metrics import compare_proposals

    try:
        items = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(f"无法读取导出文件：{exc}") from exc
    result = compare_proposals(items)
    for index, meta in enumerate(result["proposals"]):
        cost = ("套餐内" if meta["billing"] == "plan" else f"${meta['cost'] or 0:.4f}")
        typer.echo(
            f"[{index}] {paths[index].name} · {meta['backend']} / {meta['model']} · "
            f"{meta['mode'] or 'full'} · {meta['samples']} 份样本 · {meta['calls']} 次调用 · "
            f"{cost} · 输入 {meta['prompt_tokens']} / 输出 {meta['completion_tokens']} tokens · "
            f"{meta['seconds']} 秒"
        )

    def pairs(title: str, block: dict) -> None:
        typer.echo(f"\n## {title}（各份数量 {block['counts']}）")
        for entry in block["pairwise"]:
            typer.echo(f"  [{entry['a']}] × [{entry['b']}]：共有 {entry['shared']}，"
                       f"Jaccard {entry['jaccard']}")

    pairs("主题归属（页面, 主题）", result["assignments"])
    pairs("同主题页面对（与主题命名无关）", result["co_members"])
    links = result["links"]
    pairs("链接", links)
    typer.echo(f"  并集 {len(links['union'])}，交集 {len(links['intersection'])}")
    for origin, block in result["links_by_origin"].items():
        typer.echo(f"  来源 {origin}：各份 {block['counts']}，并集 {len(block['union'])}，"
                   f"交集 {len(block['intersection'])}")
    evidence = result["evidence"]
    typer.echo(f"\n## 证据判定（候选 {evidence['candidates']}，判定不同 "
               f"{len(evidence['differing'])}）")
    labels = {True: "链接", False: "不链接", None: "无"}
    for entry in evidence["differing"]:
        typer.echo(f"  {' ↔ '.join(entry['pair'])}："
                   + " / ".join(labels[v] for v in entry["verdicts"]))
    if export is not None:
        export.parent.mkdir(parents=True, exist_ok=True)
        export.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        typer.echo(f"\n已写入对照结果 {export}")


def _print_auto_run(run: dict) -> None:
    from secondbrain.wiki import auto_organize

    record = run["record"]
    kinds = {"auto_full": "全库自动重整", "auto_batch": "批次自动维护", "undo": "撤销",
             "block": "屏蔽"}
    kind = kinds.get(run["kind"], run["kind"])
    typer.echo(f"{run['id']} · {auto_organize.run_time(run)} · {kind} · {run['status']}"
               + (f" · {run['backend']} / {run['model']}" if run.get("backend") else ""))
    if record.get("undone_by"):
        typer.echo(f"已被撤销：{record['undone_by']}")
    if record.get("undoes"):
        typer.echo(f"撤销的批次：{record['undoes']}")
    if "calls" in record:
        price = (f"套餐内（输入 {record['prompt_tokens']} / 输出 {record['completion_tokens']} "
                 "tokens）" if record.get("billing") == "plan" else f"${record['cost']:.4f}")
        typer.echo(f"{record['calls']} 次调用，{price}，{record['seconds']} 秒；"
                   f"{record.get('samples', '-')} 份样本")
    if record.get("error"):
        typer.echo(f"{FAIL} 失败：{record['error']}")
    status = {entry["id"]: entry["status"] for entry in run.get("entries") or []}

    def section(title: str, rows: list[str]) -> None:
        if rows:
            typer.echo(f"\n## {title}（{len(rows)}）")
            for row in rows:
                typer.echo(f"  {row}")

    section("新建主题", [f"[[{slug}]]" for slug in record.get("created_topics") or []])
    section("新增", [
        f"#{e['entry']} [{status.get(e['entry'], '')}] "
        + (f"[[{e['page']}]] 归入 [[{e['target']}]]" if e["kind"] == "membership"
           else f"[[{e['page']}]] → [[{e['target']}]]")
        + f"（{e['support']}/{record.get('samples')}）依据《{e['quote_page']}》：{e['quote'][:80]}"
        for e in record.get("added") or []])
    section("撤除", [f"#{e['entry']} [[{e['page']}]] → [[{e['target']}]]：{e['reason']}"
                    for e in record.get("removed") or []])
    section("保留", [f"#{e['entry']} [[{e['page']}]] → [[{e['target']}]]：{e['reason']}"
                    for e in record.get("kept") or []])
    section("按人写的对待", [f"#{e['entry']} [[{e['page']}]] → [[{e['target']}]]：{e['reason']}"
                          for e in record.get("human") or []])
    section("被核对拦下", [f"[{e['check']}] [[{e['page']}]] → [[{e['target']}]]：{e['reason']}"
                         for e in record.get("rejected") or []])
    section("待定", [f"[{e['check']}] [[{e['page']}]] → [[{e['target']}]]：{e['reason']}"
                    for e in record.get("pending") or []])
    section("冲突", [f"{e.get('page') or e.get('slug')}：{e['reason']}"
                    for e in record.get("conflicts") or []])
    section("疑似重复（只提示）", [
        f"[[{m['keep']}]] ≈ " + "、".join(f"[[{d}]]" for d in m["duplicates"])
        + f"：{m.get('reason', '')}" for m in record.get("merges") or []])
    section("空主题（保留页面）", [f"[[{slug}]]" for slug in record.get("empty_topics") or []])
    section("未创建的候选主题", [f"{e['slug']}（{e['title']}）：{e['reason']}"
                            for e in record.get("uncreated_topics") or []])
    section("生成阶段校验拒绝", [f"{reason}：{count}" for reason, count in
                              sorted((record.get("generation_rejected") or {}).items())])
    section("未完成", [f"{e.get('stage', '')} {e.get('key', '')}：{e['reason']}"
                     for e in record.get("skipped") or []])
    section("说明", list(record.get("notes") or []))


def _organize_auto_commands(auto: bool, batch: bool, samples: int | None, model: str | None,
                            yes: bool, log: bool, run_id: str | None, undo: str | None,
                            block_entry: int | None) -> None:
    """自动关联整理与其变更记录、撤销、屏蔽（ADR 0037）。"""
    from secondbrain.wiki import auto_organize, maintenance, organize

    try:
        if log:
            runs = auto_organize.list_runs()
            for run in runs:
                record = run["record"]
                typer.echo(
                    f"{run['id']} · {auto_organize.run_time(run)} · {run['kind']} · "
                    f"{run['status']} · 新增 {len(record.get('added') or [])} / 撤除 "
                    f"{len(record.get('removed') or [])} / 待定 {len(record.get('pending') or [])}"
                    f" / 拦下 {len(record.get('rejected') or [])}"
                    + (" · 已撤销" if record.get("undone_by") else "")
                )
            if not runs:
                typer.echo("还没有自动整理的变更记录")
            return
        if run_id:
            _print_auto_run(auto_organize.get_run(run_id))
            return
        if undo:
            result = auto_organize.undo(undo, typer.echo)
            for entry in result["conflicts"]:
                typer.echo(f"  未撤销 #{entry['entry']} {entry['page']} → {entry['target']}："
                           f"{entry['reason']}")
            for note in result["notes"]:
                typer.echo(f"  {note}")
            return
        if block_entry is not None:
            auto_organize.block(block_entry, typer.echo)
            return
        samples = organize.default_samples(samples, batch, auto=True)
        if samples < 2:
            raise organize.OrganizeError(auto_organize.SINGLE_SAMPLE)
        if batch:
            wiki = organize.load_wiki()
            auto_organize.check_batch(wiki)
            if not maintenance.pending(wiki):
                typer.echo("没有待关联页面：上次维护之后没有新增或改动的页面，未调用模型")
                return
        info = organize.estimate(samples, batch=batch, model=model, auto=True)
        limit = (f"ChatGPT 套餐内，{info['samples']} 份样本合计调用上限 {info['max_calls']} 次"
                 "（wiki.plan_max_calls）" if info["billing"] == "plan"
                 else f"第一步预估 ${info['estimate']:.4f}（单次上限 ${info['max_cost']}）")
        typer.echo(f"自动关联整理（{'批次' if batch else '全库'}，{samples} 份样本）："
                   f"{info['backend']} / {info['model']}；{limit}")
        typer.echo(info["note"])
        typer.echo("之后对全部样本都提出的条目做独立复核（发送相关页面去掉个人笔记与关系陈述"
                   "小节的正文，按 wiki.organize_max_chars 分批），依据原文由代码核对；全部通过"
                   "才直接写入，不再生成待勾选的提案。样本不一致等待定条目不写入，记入变更记录，"
                   "相关页面内容变化或全库自动重整时重新判定。"
                   "写入可用 sb wiki organize --log 查看、--undo 撤销、--block 屏蔽。")
        if not yes and not typer.confirm("开始自动关联整理？", default=False):
            typer.echo("已取消，未调用模型")
            return
        result = auto_organize.run_auto(typer.echo, samples, batch=batch, model=model)
        _print_auto_run(auto_organize.get_run(result["id"]))
    except organize.OrganizeError as exc:
        raise typer.BadParameter(str(exc)) from exc


@wiki_app.command("organize")
def wiki_organize(
    show: str | None = typer.Option(None, "--show", help="查看已保存的提案（不调用模型）"),
    apply: str | None = typer.Option(None, "--apply", help="确认写入该提案的所选条目"),
    delete: str | None = typer.Option(None, "--delete", help="删除该提案"),
    dismiss: str | None = typer.Option(
        None, "--dismiss", help="驳回该提案：不写入，范围内页面记为已维护"
    ),
    batch: bool = typer.Option(
        False, "--batch", help="批次维护：只为待关联页（上次维护后新增或改动）生成提案"
    ),
    mark_maintained: bool = typer.Option(
        False, "--mark-maintained", help="把当前全部页面记为已维护（不调用模型）"
    ),
    list_all: bool = typer.Option(False, "--list", help="列出已保存的提案"),
    show_metrics: bool = typer.Option(
        False, "--metrics", help="只看当前知识库的关联指标（不调用模型）"
    ),
    select_all: bool = typer.Option(False, "--all", help="与 --apply 同用：写入全部主题与链接"),
    topics: Annotated[
        list[str] | None, typer.Option("--topics", help="与 --apply 同用：主题条目 ID，如 t0")
    ] = None,
    links: Annotated[
        list[str] | None, typer.Option("--links", help="与 --apply 同用：链接条目 ID，如 l0")
    ] = None,
    yes: bool = typer.Option(False, "--yes", help="预览时跳过费用确认"),
    samples: int | None = typer.Option(
        None, "--samples", min=1,
        help="预览时对同一输入独立生成几份样本并合并（显示支持度）；默认批次维护 3、全库重整 1",
    ),
    model: str | None = typer.Option(
        None, "--model", help="预览时：ChatGPT 套餐后端下本次使用的模型（须在账号模型目录中）"
    ),
    export: Annotated[
        Path | None,
        typer.Option("--json", help="与 --show、预览或 --compare 同用：导出到该路径（JSON）"),
    ] = None,
    compare: Annotated[
        list[Path] | None,
        typer.Option("--compare", help="离线对照多份导出的提案（重复使用本选项，不调用模型）"),
    ] = None,
    auto: bool = typer.Option(
        False, "--auto",
        help="自动模式：多样本一致、独立复核、依据原文核对都通过的条目直接写入（可撤销）",
    ),
    log: bool = typer.Option(False, "--log", help="列出自动整理的变更记录"),
    run_id: str | None = typer.Option(None, "--run", help="查看一条变更记录的明细"),
    undo: str | None = typer.Option(None, "--undo", help="整批撤销一次自动整理"),
    block_entry: int | None = typer.Option(
        None, "--block", help="屏蔽一条机器写入（来源记录编号）：撤除并设为禁止关联"
    ),
) -> None:
    """关联整理：预览（分步调用模型生成一份提案）→ 勾选 → 确认写入；疑似重复只提示。

    默认全库重整；--batch 只处理待关联页（ADR 0035）。知识整理后端为 ChatGPT 套餐时
    整个预览都用套餐（--model 可按次指定模型），失败直接报错，不切换后端（ADR 0036）。"""
    from secondbrain.wiki import organize

    if compare:
        _print_organize_compare(compare, export)
        return

    actions = [bool(show), bool(apply), bool(delete), bool(dismiss), list_all, show_metrics,
               mark_maintained, log, bool(run_id), bool(undo), block_entry is not None]
    if sum(actions) > 1:
        raise typer.BadParameter(
            "--show / --apply / --delete / --dismiss / --list / --metrics / --mark-maintained / "
            "--log / --run / --undo / --block 只能选一个"
        )
    if (batch or auto) and any(actions):
        raise typer.BadParameter("--batch / --auto 只用于生成提案或自动整理")
    if log or run_id or undo or block_entry is not None or auto:
        _organize_auto_commands(auto, batch, samples, model, yes, log, run_id, undo, block_entry)
        return
    try:
        if mark_maintained:
            count = organize.mark_maintained()
            typer.echo(f"已把当前 {count} 个页面记为已维护")
            return
        if dismiss:
            count = organize.dismiss(dismiss)
            typer.echo(
                f"已驳回提案 {dismiss}；{count} 个页面记为已维护（预览后又改动的页面仍待关联）"
            )
            return
        if show_metrics:
            _print_organize_metrics()
            return
        if show:
            proposal = organize.get_proposal(show)
            if export is not None:
                _export_organize(proposal, export)
            _print_organize(proposal)
            if proposal.get("status") == "proposed" and organize.is_stale(proposal):
                typer.echo("知识库在预览后已变化；该提案不能再写入，请重新预览。")
            _print_organize_metrics(proposal)
            return
        if delete:
            organize.delete_proposal(delete)
            typer.echo(f"已删除提案 {delete}")
            return
        if list_all:
            for item in organize.list_proposals():
                typer.echo(
                    f"{item['id']} · {item['created_at']} · {item['status']} · "
                    f"{'批次' if item['mode'] == 'batch' else '全库'} · "
                    f"{item['topics']} 主题 / {item['links']} 链接 / {item['merges']} 重复"
                )
            return
        if apply:
            chosen = [*(topics or []), *(links or [])]
            if select_all == bool(chosen):
                raise typer.BadParameter("请用 --all，或用 --topics / --links 指定条目（二选一）")
            result = organize.apply(apply, None if select_all else chosen, typer.echo)
            for entry in result["skipped"]:
                typer.echo(f"  跳过 {entry['id']}：{entry['reason']}")
            for entry in result["conflicts"]:
                typer.echo(f"  {FAIL} 未处理 {entry['slug']}（页面已变化）：{entry['reason']}")
            if result["conflicts"]:
                raise typer.Exit(code=1)
            return
        info = organize.estimate(samples, batch=batch, model=model)
        scope = (f"{info['pages']} 个待关联页与已有主题" if batch
                 else f"{info['pages']} 个可见页面")
        limit = (f"ChatGPT 套餐内，不按 token 计价；{info['samples']} 份样本合计调用上限 "
                 f"{info['max_calls']} 次（wiki.plan_max_calls）" if info["billing"] == "plan"
                 else f"预估上限 ${info['estimate']:.4f}（单次上限 ${info['max_cost']}）")
        typer.echo(
            f"将把 {scope}的目录（约 {info['chars']} 字符，不含正文和个人笔记）"
            f"发送到 {info['backend']} / {info['model']}；{limit}"
        )
        typer.echo(info["note"])
        if not yes and not typer.confirm("生成关联整理提案？", default=False):
            typer.echo("已取消，未调用模型")
            return
        proposal = organize.preview(typer.echo, info["samples"], batch=batch, model=model)
        if export is not None:
            _export_organize(proposal, export)
    except organize.OrganizeError as exc:
        raise typer.BadParameter(str(exc)) from exc
    _print_organize(proposal)
    _print_organize_metrics(proposal)
    typer.echo(f"\n写入全部：sb wiki organize --apply {proposal['id']} --all")
    typer.echo(f"驳回（不写入，范围内页面记为已维护）：sb wiki organize --dismiss {proposal['id']}")
