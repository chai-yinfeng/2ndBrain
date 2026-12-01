"""SQLite 存储：连接、schema 迁移（PRAGMA user_version）、sources / items 读写。"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from secondbrain import config
from secondbrain.bibliography import compare_bibliography, split_authors
from secondbrain.models import SourceConfig

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class MaterialMergedError(ValueError):
    """A historical material ID cannot receive writes after a merge."""

    def __init__(self, item_id: int, canonical_id: int) -> None:
        self.item_id = item_id
        self.canonical_id = canonical_id
        super().__init__(f"材料 #{item_id} 已归并至主材料 #{canonical_id}，请对主 ID 操作")


# 每个元素是一个版本的迁移脚本；只能追加，不能修改已发布的脚本。
MIGRATIONS: list[str] = [
    """
    CREATE TABLE sources (
        id            TEXT PRIMARY KEY,
        type          TEXT NOT NULL,
        url           TEXT,
        query         TEXT,
        trust         INTEGER NOT NULL,
        role          TEXT NOT NULL,
        tags          TEXT NOT NULL,          -- JSON 数组
        max_age_days  INTEGER NOT NULL,
        enabled       INTEGER NOT NULL,
        backfill      INTEGER NOT NULL,
        needs_scraper INTEGER NOT NULL,
        updated_at    TEXT NOT NULL
    );
    CREATE TABLE items (
        id             INTEGER PRIMARY KEY,
        source_id      TEXT NOT NULL REFERENCES sources(id),
        url            TEXT NOT NULL,
        url_canonical  TEXT NOT NULL UNIQUE,
        content_hash   TEXT NOT NULL,
        title          TEXT NOT NULL,
        author         TEXT,
        summary        TEXT,
        content        TEXT NOT NULL DEFAULT '',
        extract_method TEXT NOT NULL,         -- feed | html | arxiv_html | pdf | summary | none
        published_at   TEXT,
        fetched_at     TEXT NOT NULL,
        status         TEXT NOT NULL DEFAULT 'new'
    );
    CREATE INDEX idx_items_content_hash ON items(content_hash);
    CREATE INDEX idx_items_published_at ON items(published_at);
    CREATE INDEX idx_items_source_id ON items(source_id);
    """,
    # v2（M2）：评估、分级、LLM 调用记录。items.status 新增取值见 ITEM_STATUSES。
    """
    CREATE TABLE assessments (
        id         INTEGER PRIMARY KEY,
        item_id    INTEGER NOT NULL REFERENCES items(id),
        stage      TEXT NOT NULL,             -- L0 | L1 | L2
        model      TEXT,
        data       TEXT NOT NULL,             -- JSON：该阶段的全部输出字段
        score      REAL,                      -- 该阶段的排序分（L0 为空）
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_assessments_item_stage ON assessments(item_id, stage);
    CREATE TABLE digests (
        id            INTEGER PRIMARY KEY,
        date          TEXT NOT NULL,          -- 本地日期 YYYY-MM-DD
        item_id       INTEGER NOT NULL REFERENCES items(id),
        lane          TEXT NOT NULL,          -- must_read | worth_it | refresher | serendipity
                                              -- | fyi | archived | deferred
        rank          INTEGER NOT NULL,
        est_minutes   INTEGER NOT NULL,
        is_deep_read  INTEGER NOT NULL,
        deferred_from TEXT,                   -- 首次被顺延的日期
        created_at    TEXT NOT NULL,
        UNIQUE (date, item_id)
    );
    CREATE INDEX idx_digests_lane ON digests(lane);
    CREATE TABLE llm_calls (
        id                 INTEGER PRIMARY KEY,
        ts                 TEXT NOT NULL,
        backend            TEXT NOT NULL,
        stage              TEXT NOT NULL,
        model              TEXT NOT NULL,
        prompt_tokens      INTEGER NOT NULL,
        cache_hit_tokens   INTEGER NOT NULL,
        cache_miss_tokens  INTEGER NOT NULL,
        completion_tokens  INTEGER NOT NULL,
        cost_usd           REAL NOT NULL,
        is_peak            INTEGER NOT NULL
    );
    CREATE INDEX idx_llm_calls_ts ON llm_calls(ts);
    """,
    # v3（M3）：用户反馈；items.read_at 记录"已读"时间，积压只统计未读的必读。
    """
    CREATE TABLE feedback (
        id      INTEGER PRIMARY KEY,
        item_id INTEGER NOT NULL REFERENCES items(id),
        kind    TEXT NOT NULL,  -- 见 FEEDBACK_KINDS
        note    TEXT,
        ts      TEXT NOT NULL
    );
    CREATE INDEX idx_feedback_item ON feedback(item_id);
    ALTER TABLE items ADD COLUMN read_at TEXT;
    """,
    # v4（M5）：经典回补标记、视频时长（秒，来自字幕的最后时间戳）。
    """
    ALTER TABLE items ADD COLUMN is_backfill INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE items ADD COLUMN duration_seconds INTEGER;
    CREATE INDEX idx_items_backfill_status ON items(is_backfill, status);
    """,
    # v5（M6）：wiki ingest 记录；digest 中的概念复习条目（概念不是 items，单独存放）。
    """
    CREATE TABLE wiki_ingests (
        item_id INTEGER PRIMARY KEY REFERENCES items(id),
        ts      TEXT NOT NULL,
        pages   TEXT NOT NULL            -- JSON：本次新建 / 更新的页面 slug
    );
    CREATE TABLE digest_concepts (
        id              INTEGER PRIMARY KEY,
        date            TEXT NOT NULL,
        slug            TEXT NOT NULL,
        title           TEXT NOT NULL,
        mastery         TEXT,
        est_minutes     INTEGER NOT NULL,
        related_item_id INTEGER REFERENCES items(id),  -- 近期讲到该概念的条目（可空）
        created_at      TEXT NOT NULL,
        UNIQUE (date, slug)
    );
    """,
    # v6（M7）：每个信源最近一次抓取的结果（Web /sources 展示）。
    """
    ALTER TABLE sources ADD COLUMN last_fetch_at TEXT;
    ALTER TABLE sources ADD COLUMN last_fetch_status TEXT;     -- ok | failed
    ALTER TABLE sources ADD COLUMN last_fetch_added INTEGER;
    ALTER TABLE sources ADD COLUMN last_fetch_message TEXT;
    """,
    # v7（M8）：digest 中条目占用的预算分钟数（深读按速读时间，ADR 0015；旧行取 est_minutes）；
    # 按需生成的 AI 内容缓存：kind = summary（深度速读）| prereq（补前置的讲解）。
    """
    ALTER TABLE digests ADD COLUMN budget_minutes INTEGER;
    UPDATE digests SET budget_minutes = est_minutes;
    CREATE TABLE item_ai (
        item_id    INTEGER NOT NULL REFERENCES items(id),
        kind       TEXT NOT NULL,
        data       TEXT NOT NULL,      -- JSON
        model      TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (item_id, kind)
    );
    """,
    # v8（M10）：从 feed 读到的信源主页（RSS channel <link>），配置中没写 homepage 时使用。
    """
    ALTER TABLE sources ADD COLUMN homepage TEXT;
    """,
    # v9（M12）：论文标识，用于跨链接形式去重（ADR 0020）；旧行按规范 URL 回填。
    """
    ALTER TABLE items ADD COLUMN doi TEXT;
    ALTER TABLE items ADD COLUMN arxiv_id TEXT;
    UPDATE items SET arxiv_id = substr(url_canonical, 23)
        WHERE url_canonical LIKE 'https://arxiv.org/abs/%';
    UPDATE items SET doi = lower(substr(url_canonical, 17))
        WHERE url_canonical LIKE 'https://doi.org/%';
    CREATE INDEX idx_items_doi ON items(doi);
    CREATE INDEX idx_items_arxiv_id ON items(arxiv_id);
    """,
    # v10（M13）：材料身份独立于信源；重建时不重命名旧表，保留子表外键目标与 ID。
    """
    PRAGMA foreign_keys = OFF;
    BEGIN;
    CREATE TABLE items_material (
        id INTEGER PRIMARY KEY,
        source_id TEXT REFERENCES sources(id),
        url TEXT NOT NULL,
        url_canonical TEXT NOT NULL UNIQUE,
        content_hash TEXT NOT NULL,
        title TEXT NOT NULL,
        author TEXT,
        summary TEXT,
        content TEXT NOT NULL DEFAULT '',
        extract_method TEXT NOT NULL,
        published_at TEXT,
        fetched_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'new',
        read_at TEXT,
        is_backfill INTEGER NOT NULL DEFAULT 0,
        duration_seconds INTEGER,
        doi TEXT,
        arxiv_id TEXT,
        reading_state TEXT NOT NULL DEFAULT 'unread'
            CHECK (reading_state IN ('unread', 'reading', 'read')),
        processing_status TEXT NOT NULL DEFAULT 'pending'
            CHECK (processing_status IN ('pending', 'processed')),
        original_text TEXT NOT NULL DEFAULT '',
        content_completeness TEXT NOT NULL DEFAULT 'missing'
            CHECK (content_completeness IN ('missing', 'abstract', 'partial', 'full')),
        content_truncated INTEGER NOT NULL DEFAULT 0 CHECK (content_truncated IN (0, 1)),
        resource_path TEXT,
        text_hash TEXT
    );
    INSERT INTO items_material
        (id, source_id, url, url_canonical, content_hash, title, author, summary, content,
         extract_method, published_at, fetched_at, status, read_at, is_backfill,
         duration_seconds, doi, arxiv_id, reading_state, processing_status, original_text,
         content_completeness)
    SELECT id, CASE WHEN source_id IN
           (SELECT id FROM sources WHERE id = 'manual' AND type = 'manual')
           THEN NULL ELSE source_id END,
           url, url_canonical, content_hash, title, author, summary, content, extract_method,
           published_at, fetched_at, status, read_at, is_backfill, duration_seconds,
           doi, arxiv_id, CASE WHEN read_at IS NULL THEN 'unread' ELSE 'read' END,
           CASE WHEN id IN (SELECT item_id FROM wiki_ingests) THEN 'processed' ELSE 'pending' END,
           content, CASE WHEN content = '' THEN 'missing'
                         WHEN extract_method IN ('summary', 'abstract_only') THEN 'abstract'
                         ELSE 'partial' END
    FROM items;
    DROP TABLE items;
    ALTER TABLE items_material RENAME TO items;
    CREATE INDEX idx_items_content_hash ON items(content_hash);
    CREATE INDEX idx_items_published_at ON items(published_at);
    CREATE INDEX idx_items_source_id ON items(source_id);
    CREATE INDEX idx_items_backfill_status ON items(is_backfill, status);
    CREATE INDEX idx_items_doi ON items(doi);
    CREATE INDEX idx_items_arxiv_id ON items(arxiv_id);
    CREATE INDEX idx_items_text_hash ON items(text_hash);
    CREATE TABLE item_sources (
        id INTEGER PRIMARY KEY,
        item_id INTEGER NOT NULL REFERENCES items(id),
        source_id TEXT REFERENCES sources(id),
        kind TEXT NOT NULL,
        locator TEXT NOT NULL,
        canonical TEXT,
        original_path TEXT,
        text_path TEXT,
        raw_path TEXT,
        total_pages INTEGER,
        extracted_pages INTEGER,
        original_chars INTEGER,
        content_chars INTEGER,
        completeness TEXT NOT NULL,
        truncated INTEGER NOT NULL DEFAULT 0,
        method TEXT NOT NULL,
        content_hash TEXT,
        text_hash TEXT,
        pdf_hash TEXT,
        imported_at TEXT NOT NULL
    );
    CREATE INDEX idx_item_sources_item ON item_sources(item_id);
    CREATE INDEX idx_item_sources_canonical ON item_sources(canonical);
    CREATE INDEX idx_item_sources_hash ON item_sources(text_hash);
    CREATE INDEX idx_item_sources_pdf_hash ON item_sources(pdf_hash);
    INSERT INTO item_sources
        (item_id, source_id, kind, locator, canonical, completeness, method,
         content_hash, imported_at)
    SELECT id, source_id, CASE WHEN source_id IS NULL THEN 'url' ELSE 'subscription' END,
           url, url_canonical, content_completeness, extract_method, content_hash, fetched_at
    FROM items;
    DELETE FROM sources WHERE id = 'manual' AND type = 'manual';
    COMMIT;
    PRAGMA foreign_keys = ON;
    """,
    # v11：论文名检索会话/不可变候选与导入尝试；来源元数据和失败的 LLM 调用。
    """
    CREATE TABLE paper_searches (
        id TEXT PRIMARY KEY,
        query TEXT NOT NULL,
        candidates_json TEXT NOT NULL,
        errors_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE paper_import_attempts (
        id INTEGER PRIMARY KEY,
        search_id TEXT NOT NULL REFERENCES paper_searches(id),
        candidate_id TEXT,
        result_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_paper_attempts_search ON paper_import_attempts(search_id);
    ALTER TABLE item_sources ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}';
    ALTER TABLE llm_calls ADD COLUMN error TEXT;
    ALTER TABLE llm_calls ADD COLUMN usage_known INTEGER NOT NULL DEFAULT 1;
    """,
    # v12：稍后阅读清单独立于偏好；只迁移当前明确的 later，不自动收录其他材料。
    """
    CREATE TABLE reading_list (
        item_id INTEGER PRIMARY KEY REFERENCES items(id),
        added_at TEXT NOT NULL
    );
    INSERT INTO reading_list (item_id, added_at)
    SELECT f.item_id, f.ts FROM feedback f
    WHERE f.kind = 'later'
      AND f.id = (SELECT MAX(latest.id) FROM feedback latest WHERE latest.item_id = f.item_id);
    """,
    # v13：来源语义分析与参考目录的个人显示状态，不改已关注来源或材料。
    """
    CREATE TABLE source_analyses (
        source_id TEXT PRIMARY KEY REFERENCES sources(id) ON UPDATE CASCADE ON DELETE CASCADE,
        input_hash TEXT NOT NULL,
        data TEXT NOT NULL,
        model TEXT NOT NULL,
        ts TEXT NOT NULL
    );
    CREATE TABLE source_catalog_hidden (
        source_id TEXT PRIMARY KEY
    );
    """,
    # v14：可恢复的材料生命周期；阅读、清单、来源与知识历史均保留。
    """
    CREATE TABLE material_lifecycle (
        item_id INTEGER PRIMARY KEY REFERENCES items(id),
        hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1)),
        trashed INTEGER NOT NULL DEFAULT 0 CHECK (trashed IN (0, 1)),
        revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
        synced_revision INTEGER NOT NULL DEFAULT 0
            CHECK (synced_revision >= 0 AND synced_revision <= revision),
        updated_at TEXT NOT NULL
    );
    """,
    # v15: append-only identity redirects; source rows and historical IDs survive.
    """
    CREATE TABLE material_aliases (
        alias_id INTEGER PRIMARY KEY REFERENCES items(id),
        canonical_id INTEGER NOT NULL REFERENCES items(id),
        created_at TEXT NOT NULL,
        CHECK(alias_id != canonical_id)
    );
    CREATE INDEX idx_material_aliases_canonical ON material_aliases(canonical_id);
    CREATE TABLE material_merges (
        token TEXT PRIMARY KEY,
        canonical_id INTEGER NOT NULL REFERENCES items(id),
        duplicate_id INTEGER NOT NULL REFERENCES items(id),
        evidence_json TEXT NOT NULL,
        snapshot_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
    # v16：保留最近一次实际整理的摘要、知识页变动及正文摘录。
    "ALTER TABLE wiki_ingests ADD COLUMN changes_json TEXT;",
    # v17：保留每次实际整理，供按知识变动日期回顾。
    """
    CREATE TABLE wiki_ingest_history (
        id INTEGER PRIMARY KEY,
        item_id INTEGER NOT NULL REFERENCES items(id),
        ts TEXT NOT NULL,
        changes_json TEXT NOT NULL
    );
    CREATE INDEX idx_wiki_ingest_history_ts ON wiki_ingest_history(ts);
    INSERT INTO wiki_ingest_history (item_id, ts, changes_json)
        SELECT item_id, ts, changes_json FROM wiki_ingests WHERE changes_json IS NOT NULL;
    """,
]

# 文章反馈（ADR 0013）：反馈类型 → 按钮文字（顺序即页面上的按钮顺序）。
# 每个条目的当前状态 = 最新的一次反馈；CLEAR_KIND 表示撤销（状态回到无）。
BEFORE_READ_KINDS = ("later", "dismiss")
AFTER_READ_KINDS = ("too_easy", "gained", "too_hard", "worthless")
FEEDBACK_KINDS = {
    "later": "稍后读",
    "dismiss": "不感兴趣",
    "too_easy": "太浅",
    "gained": "有收获",
    "too_hard": "太难",
    "worthless": "没价值",
}
FEEDBACK_HINTS = {
    "later": "先放进「稍后再看」列表；不计入积压，没有期限",
    "dismiss": "不想读：作为负面信号，并移出积压",
    "too_easy": "读完了，内容对你来说太浅（已掌握）",
    "gained": "读完了，有收获：作为正面信号，并进入「编进 wiki」队列",
    "too_hard": "读完了，觉得太难：会提示补哪些前置知识",
    "worthless": "读完了，没价值：作为负面信号",
}
CLEAR_KIND = "clear"

# items.status：new（待处理）→ l0_rejected | l1（已粗筛）→ l2（已精读）→ tiered | deferred
# 回补条目（is_backfill = 1）：new → backfill_l1（已粗筛、留在回补池）→ l2 → tiered | deferred
# manual（M11）：手动添加的条目，不进 L1 / L2 / 分级 / 预算
ITEM_STATUSES = ("new", "l0_rejected", "l1", "l2", "tiered", "deferred", "backfill_l1", "manual")


def format_time(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(TIME_FORMAT)


def db_path() -> Path:
    return config.data_dir() / "brain.db"


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


_SQL_PREFIX = re.compile(r"(?:\s+|--[^\n]*(?:\n|$)|/\*.*?\*/)*", re.S)
_MIGRATION_VERBS = {"ALTER", "CREATE", "DELETE", "DROP", "INSERT", "REPLACE", "UPDATE", "WITH"}


def _run_migration(conn: sqlite3.Connection, number: int, script: str) -> None:
    if number == 10:
        # 历史 v10 可独立执行，保留已发布脚本；运行器接管其事务及外键开关。
        prefix = "PRAGMA foreign_keys = OFF;\n    BEGIN;"
        suffix = "COMMIT;\n    PRAGMA foreign_keys = ON;"
        script = script.strip()
        if not script.startswith(prefix) or not script.endswith(suffix):
            raise sqlite3.DatabaseError("无法识别 v10 历史迁移的事务边界")
        script = script[len(prefix) : -len(suffix)]

    # executescript 会先隐式提交已有事务；用 SQLite 的语句边界识别器逐条执行，
    # 从而支持引号中的分号与多语句 trigger，又不允许脚本提前结束外层事务。
    start = 0
    for match in re.finditer(";", script):
        end = match.end()
        statement = script[start:end]
        if not sqlite3.complete_statement(statement):
            continue
        start = end
        body = statement[_SQL_PREFIX.match(statement).end() :]
        if body == ";":
            continue
        verb = re.match(r"[A-Za-z]+", body)
        if verb is None or verb[0].upper() not in _MIGRATION_VERBS:
            raise sqlite3.DatabaseError(f"迁移 v{number} 包含不支持的 SQL 语句")
        conn.execute(statement)
    if script[start:][_SQL_PREFIX.match(script[start:]).end() :]:
        raise sqlite3.DatabaseError(f"迁移 v{number} 包含不完整的 SQL 语句")


def migrate(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        raise sqlite3.ProgrammingError("不能在已有事务中迁移数据库")
    if conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS):
        return  # 已升级库的普通读取不争夺写锁；实际迁移仍在锁内重读版本。
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    # v10 重建被引用的表，必须在事务开始前关外键；提交前显式检查全部外键。
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= len(MIGRATIONS):
            raise sqlite3.DatabaseError(
                f"不支持的数据库 schema v{version}（当前最高 v{len(MIGRATIONS)}）"
            )
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            _run_migration(conn, number, script)
            conn.execute(f"PRAGMA user_version = {number}")
        if version < len(MIGRATIONS) and conn.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("迁移后的数据库有外键不一致")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute(f"PRAGMA foreign_keys = {foreign_keys}")


def upsert_sources(conn: sqlite3.Connection, sources: list[SourceConfig]) -> None:
    now = format_time(datetime.now(UTC))
    conn.executemany(
        """
        INSERT INTO sources (id, type, url, query, trust, role, tags, max_age_days,
                             enabled, backfill, needs_scraper, updated_at)
        VALUES (:id, :type, :url, :query, :trust, :role, :tags, :max_age_days,
                :enabled, :backfill, :needs_scraper, :updated_at)
        ON CONFLICT(id) DO UPDATE SET
            type = excluded.type, url = excluded.url, query = excluded.query,
            trust = excluded.trust, role = excluded.role, tags = excluded.tags,
            max_age_days = excluded.max_age_days, enabled = excluded.enabled,
            backfill = excluded.backfill, needs_scraper = excluded.needs_scraper,
            updated_at = excluded.updated_at
        """,
        [
            {**s.model_dump(), "tags": json.dumps(s.tags, ensure_ascii=False), "updated_at": now}
            for s in sources
        ],
    )
    conn.commit()


def record_fetch(
    conn: sqlite3.Connection,
    source_id: str,
    status: str,
    added: int,
    message: str,
    ts: datetime,
    homepage: str | None = None,
) -> None:
    conn.execute(
        "UPDATE sources SET last_fetch_at = ?, last_fetch_status = ?, last_fetch_added = ?,"
        " last_fetch_message = ?, homepage = COALESCE(?, homepage) WHERE id = ?",
        (format_time(ts), status, added, message or None, homepage, source_id),
    )


def source_overview(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """各信源：最近一次抓取结果、入库条数、当前反馈中的正（有收获）/ 负（不感兴趣 / 没价值）数。"""
    rows = conn.execute(
        f"""
        SELECT s.id, s.last_fetch_at, s.last_fetch_status, s.last_fetch_added,
               s.last_fetch_message, s.homepage,
               (SELECT COUNT(*) FROM items i WHERE i.source_id = s.id) AS items,
               (SELECT COUNT(*) FROM ({LATEST_FEEDBACK}) f JOIN items i ON i.id = f.item_id
                WHERE i.source_id = s.id AND f.kind = 'gained') AS positive,
               (SELECT COUNT(*) FROM ({LATEST_FEEDBACK}) f JOIN items i ON i.id = f.item_id
                WHERE i.source_id = s.id AND f.kind IN ('dismiss', 'worthless')) AS negative
        FROM sources s
        """
    ).fetchall()
    return {r["id"]: r for r in rows}


@dataclass
class NewItem:
    source_id: str | None
    url: str
    url_canonical: str
    content_hash: str
    title: str
    author: str | None
    summary: str | None
    content: str
    extract_method: str
    published_at: datetime | None
    is_backfill: bool = False
    duration_seconds: int | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    original_text: str | None = None
    completeness: str | None = None
    truncated: bool = False
    pdf_data: bytes | None = None
    origin_kind: str | None = None
    origin_locator: str | None = None
    raw_data: bytes | None = None
    origin_canonical: str | None = None
    total_pages: int | None = None
    extracted_pages: int | None = None
    provenance: dict | None = None
    origin_source_id: str | None = None


def text_fingerprint(text: str) -> str | None:
    normalized = " ".join(text.split()).casefold()
    return hashlib.sha256(normalized.encode()).hexdigest() if normalized else None


def discover_ids(text: str) -> tuple[str | None, str | None]:
    """只认材料开头显式标注的标识；多个不同标识或参考文献不用于猜测身份。"""
    header = re.split(r"(?im)^\s*(?:references|bibliography|参考文献)\s*$", text[:6000])[0]
    header = re.split(r"(?im)^\s*(?:1[.\s]+)?introduction\s*$", header)[0]
    dois = {
        match.rstrip(".,;)]}").lower()
        for match in re.findall(
            r"^\s*(?:doi\s*:\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,9}/[^\s<>\"]+)",
            header,
            re.I | re.M,
        )
    }
    arxiv_ids = {
        re.sub(r"v\d+$", "", match, flags=re.I)
        for match in re.findall(
            r"^\s*(?:arxiv\s*:\s*|https?://arxiv\.org/(?:abs|pdf)/)"
            r"(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)",
            header,
            re.I | re.M,
        )
    }
    return (
        next(iter(dois)) if len(dois) == 1 else None,
        next(iter(arxiv_ids)) if len(arxiv_ids) == 1 else None,
    )


def material_origins(conn: sqlite3.Connection, item_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM item_sources WHERE item_id = ? ORDER BY id", (item_id,)
    ).fetchall()


def _save_original(data: bytes, suffix: str) -> str:
    relative = Path("resources") / f"{hashlib.sha256(data).hexdigest()}.{suffix}"
    path = config.wiki_dir() / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return relative.as_posix()


def persist_material(
    conn: sqlite3.Connection,
    item: NewItem,
    fetched_at: datetime,
    *,
    item_id: int | None = None,
) -> tuple[int, bool, bool]:
    """唯一材料写入口，返回 (ID, 是否新增, 是否补全)；不提交事务。

    多个标识指向不同材料时拒绝写入，不擅自合并已存在的身份或转移来源。
    item_id 仅供显式补全已有材料，仍执行相同的身份冲突校验。
    """
    if item_id is not None:
        require_canonical(conn, item_id)
    incoming = dict((item.provenance or {}).get("bibliography") or {})
    explicit = {"doi": item.doi, "arxiv_id": item.arxiv_id}
    conflicts = compare_bibliography(incoming, explicit)["conflicts"]
    if conflicts:
        raise ValueError("材料身份冲突：" + "、".join(conflicts))
    item.doi = item.doi or incoming.get("doi")
    item.arxiv_id = item.arxiv_id or incoming.get("arxiv_id")
    original = item.original_text if item.original_text is not None else item.content
    doi, arxiv_id = discover_ids(original)
    if item.doi and doi and item.doi.lower() != doi:
        raise ValueError("材料身份冲突：正文 DOI 与输入标识不同")
    if item.arxiv_id and arxiv_id and re.sub(r"v\d+$", "", item.arxiv_id, flags=re.I) != arxiv_id:
        raise ValueError("材料身份冲突：正文 arXiv 与输入标识不同")
    item.doi = (item.doi or doi or "").lower() or None
    item.arxiv_id = re.sub(r"v\d+$", "", item.arxiv_id or arxiv_id or "", flags=re.I) or None
    fingerprint = text_fingerprint(original)
    pdf_hash = hashlib.sha256(item.pdf_data).hexdigest() if item.pdf_data else None
    completeness = item.completeness or (
        "missing" if not original.strip() else
        "abstract" if item.extract_method in ("summary", "abstract_only") else
        "partial" if item.truncated else "full"
    )
    ranks = {"missing": 0, "abstract": 1, "partial": 2, "full": 3}
    if completeness not in ranks:
        raise ValueError(f"未知正文完整度：{completeness}")
    candidates = set()
    if item_id is not None:
        if not item_exists(conn, item_id):
            raise ValueError(f"条目不存在：{item_id}")
        candidates.add(item_id)
    for canonical in {item.url_canonical, item.origin_canonical} - {None, ""}:
        candidates.update(
            r[0] for r in conn.execute(
                """SELECT id FROM items WHERE url_canonical = ?
                   UNION SELECT item_id FROM item_sources WHERE canonical = ?""",
                (canonical, canonical),
            )
        )
    for column, value in (("doi", item.doi), ("arxiv_id", item.arxiv_id)):
        if value:
            candidates.update(
                r[0] for r in conn.execute(f"SELECT id FROM items WHERE {column} = ?", (value,))
            )
    # 页数限制后的相同开头不能证明是同一个文件；原件哈希仍可确认身份。
    identity_text = fingerprint if not (
        item.total_pages is not None and item.extracted_pages is not None
        and item.total_pages > item.extracted_pages
    ) else None
    if identity_text or pdf_hash:
        candidates.update(
            r[0] for r in conn.execute(
                """SELECT id FROM items
                   WHERE ((? IS NOT NULL AND (text_hash = ? OR original_text = ?))
                      OR (? IS NOT NULL AND content_hash = ?))
                     AND NOT EXISTS (
                         SELECT 1 FROM item_sources o WHERE o.item_id = items.id
                         AND o.text_hash = items.text_hash AND o.total_pages > o.extracted_pages
                     )
                   UNION SELECT item_id FROM item_sources
                   WHERE (? IS NOT NULL AND text_hash = ?
                          AND (total_pages IS NULL OR total_pages <= extracted_pages))
                      OR (? IS NOT NULL AND pdf_hash = ?)""",
                (identity_text, identity_text, original, identity_text, item.content_hash,
                 identity_text, identity_text, pdf_hash, pdf_hash),
            )
        )
    candidates = {resolve_material_id(conn, candidate) for candidate in candidates}
    from secondbrain.material_identity import resolve_existing

    incoming.update(doi=item.doi, arxiv_id=item.arxiv_id)
    bibliographic = resolve_existing(conn, incoming)
    if bibliographic is not None:
        candidates.add(bibliographic)
    if len(candidates) > 1:
        raise ValueError("材料身份冲突：" + "、".join(f"#{i}" for i in sorted(candidates)))
    item_id = next(iter(candidates), None)
    old = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if old is not None:
        if is_trashed(conn, item_id):
            raise ValueError(f"材料 #{item_id} 已回收，请先恢复后再导入或补全")
        for column, value in (("doi", item.doi), ("arxiv_id", item.arxiv_id)):
            if value and old[column] and value != old[column]:
                raise ValueError(f"材料身份冲突：#{item_id} 的 {column} 不同")
        previous_bibliography = material_bibliography(conn, item_id)
        compared = compare_bibliography(incoming, previous_bibliography)
        if compared["conflicts"]:
            raise ValueError("材料身份冲突：" + "、".join(compared["conflicts"]))
    resource = _save_original(item.pdf_data, "pdf") if item.pdf_data else None
    text_resource = _save_original(original.encode(), "txt") if original else None
    raw_resource = _save_original(item.raw_data, "html") if item.raw_data else None
    created = item_id is None
    improved = False
    now = format_time(fetched_at)
    if created:
        cur = conn.execute(
            """INSERT INTO items
               (source_id, url, url_canonical, content_hash, title, author, summary,
                content, extract_method, published_at, fetched_at, is_backfill,
                duration_seconds, doi, arxiv_id, status, original_text,
                content_completeness, content_truncated, resource_path, text_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (item.source_id, item.url, item.url_canonical, item.content_hash,
             item.title, item.author, item.summary, item.content, item.extract_method,
             format_time(item.published_at) if item.published_at else None, now,
             int(item.is_backfill), item.duration_seconds, item.doi, item.arxiv_id,
             "new" if item.source_id else "manual", original, completeness,
             int(item.truncated), resource or text_resource, fingerprint),
        )
        item_id = cur.lastrowid
    else:
        old_rank, new_rank = ranks[old["content_completeness"]], ranks[completeness]
        old_text = " ".join(old["original_text"].split()).casefold()
        new_text = " ".join(original.split()).casefold()
        expanded = bool(old_text) and old_text in new_text and len(new_text) > len(old_text)
        pdf_upgrade = (
            item.extract_method in ("pdf", "manual_pdf")
            and old["extract_method"] not in ("pdf", "manual_pdf")
            and len(original) > len(old["original_text"])
        )
        improved = new_rank > old_rank or (
            new_rank == old_rank and (expanded or pdf_upgrade)
        )
        if improved:
            conn.execute(
                """UPDATE items SET content = ?, original_text = ?, extract_method = ?,
                   content_hash = ?, text_hash = ?, content_completeness = ?,
                   content_truncated = ?, resource_path = ?, processing_status = 'pending'
                   WHERE id = ?""",
                (item.content, original, item.extract_method, item.content_hash, fingerprint,
                 completeness, int(item.truncated), resource or text_resource, item_id),
            )
        elif resource and not str(old["resource_path"] or "").endswith(".pdf"):
            conn.execute("UPDATE items SET resource_path = ? WHERE id = ?", (resource, item_id))
        fill_ids(conn, item_id, item.doi, item.arxiv_id)
        custom = any(json.loads(row["metadata_json"]).get("display_title_custom")
                     for row in material_origins(conn, item_id))
        placeholder = (not old["title"] or old["title"] == old["url"]
                       or old["title"].startswith(("http://", "https://", "urn:")))
        if placeholder and not custom and item.title:
            conn.execute("UPDATE items SET title = ? WHERE id = ?", (item.title, item_id))
        if not old["author"] and item.author:
            conn.execute("UPDATE items SET author = ? WHERE id = ?", (item.author, item_id))
        preprint_upgrade = (
            previous_bibliography.get("preprint_year") and not previous_bibliography.get("year")
            and incoming.get("year")
        )
        if item.published_at and (not old["published_at"] or preprint_upgrade):
            conn.execute("UPDATE items SET published_at = ? WHERE id = ?",
                         (format_time(item.published_at), item_id))
    kind = item.origin_kind or ("subscription" if item.source_id else "url")
    locator = item.origin_locator or item.url or f"sha256:{pdf_hash or fingerprint}"
    conn.execute(
        """INSERT INTO item_sources
           (item_id, source_id, kind, locator, canonical, original_path, text_path,
            raw_path, total_pages, extracted_pages, original_chars, content_chars,
            completeness, truncated, method, content_hash, text_hash, pdf_hash, imported_at,
            metadata_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (item_id, item.origin_source_id or item.source_id, kind, locator,
         item.origin_canonical or item.url_canonical or None,
         resource or text_resource, text_resource, raw_resource, item.total_pages,
         item.extracted_pages, len(original), len(item.content), completeness,
         int(item.truncated), item.extract_method, item.content_hash, fingerprint, pdf_hash, now,
         json.dumps(item.provenance or {}, ensure_ascii=False)),
    )
    return item_id, created, improved


def insert_item(conn: sqlite3.Connection, item: NewItem, fetched_at: datetime) -> bool:
    """订阅与主动输入共用材料写入、去重、补全和来源记录。"""
    return persist_material(conn, item, fetched_at)[1]


def list_items(
    conn: sqlite3.Connection, since: datetime | None = None, source_id: str | None = None
) -> list[sqlite3.Row]:
    clauses, params = ["id NOT IN (SELECT alias_id FROM material_aliases)"], []
    if since is not None:
        clauses.append("COALESCE(published_at, fetched_at) >= ?")
        params.append(format_time(since))
    if source_id is not None:
        clauses.append("source_id = ?")
        params.append(source_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT id, source_id, title, url, extract_method, length(content) AS content_len,
               COALESCE(published_at, fetched_at) AS ts
        FROM items {where}
        ORDER BY ts DESC, id DESC
    """
    return conn.execute(sql, params).fetchall()


# ---------- M2：评估与分级 ----------

ITEM_COLUMNS = """
    i.id, i.source_id, i.url, i.url_canonical, i.title, i.summary, i.content, i.extract_method,
    i.published_at, i.fetched_at, i.status, length(i.content) AS content_len,
    i.is_backfill, i.duration_seconds, COALESCE(s.trust, 3) AS trust,
    COALESCE(s.role, 'core') AS role, i.reading_state, i.processing_status,
    i.original_text, i.content_completeness, i.content_truncated, i.resource_path,
    i.doi, i.arxiv_id
"""


def items_by_status(
    conn: sqlite3.Connection, statuses: tuple[str, ...], backfill: bool | None = None
) -> list[sqlite3.Row]:
    """backfill：None 不区分；False 只要常规条目；True 只要回补池条目。"""
    marks = ",".join("?" * len(statuses))
    extra = "" if backfill is None else f" AND i.is_backfill = {int(backfill)}"
    return conn.execute(
        f"""
        SELECT {ITEM_COLUMNS} FROM items i JOIN sources s ON s.id = i.source_id
        WHERE i.status IN ({marks}){extra}
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
          AND NOT EXISTS (
              SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
          )
        ORDER BY COALESCE(i.published_at, i.fetched_at) DESC, i.id DESC
        """,
        statuses,
    ).fetchall()


def backfill_placed(conn: sqlite3.Connection, day: str) -> int:
    """某天 digest 中已放入温故栏（或顺延）的回补条目数。"""
    return conn.execute(
        """
        SELECT COUNT(*) FROM digests d JOIN items i ON i.id = d.item_id
        WHERE d.date = ? AND i.is_backfill = 1 AND d.lane IN ('refresher', 'deferred')
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
          AND NOT EXISTS (
              SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
          )
        """,
        (day,),
    ).fetchone()[0]


def set_status(conn: sqlite3.Connection, item_ids: list[int], status: str) -> None:
    assert status in ITEM_STATUSES
    for item_id in item_ids:
        require_canonical(conn, item_id)
    conn.executemany("UPDATE items SET status = ? WHERE id = ?", [(status, i) for i in item_ids])


def add_assessment(
    conn: sqlite3.Connection,
    item_id: int,
    stage: str,
    data: dict,
    ts: datetime,
    model: str | None = None,
    score: float | None = None,
) -> None:
    require_canonical(conn, item_id)
    conn.execute(
        "INSERT INTO assessments (item_id, stage, model, data, score, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, stage, model, json.dumps(data, ensure_ascii=False), score, format_time(ts)),
    )


def latest_assessments(conn: sqlite3.Connection, stage: str) -> dict[int, dict]:
    """每个条目在该阶段最新的一条评估：item_id → {**data, "_score", "_model"}。"""
    rows = conn.execute(
        """
        SELECT a.item_id, a.data, a.score, a.model FROM assessments a
        JOIN (SELECT item_id, MAX(id) AS id FROM assessments WHERE stage = ? GROUP BY item_id) m
          ON m.id = a.id
        WHERE a.item_id NOT IN (SELECT alias_id FROM material_aliases)
        """,
        (stage,),
    ).fetchall()
    return {
        r["item_id"]: {**json.loads(r["data"]), "_score": r["score"], "_model": r["model"]}
        for r in rows
    }


def deferred_since(conn: sqlite3.Connection) -> dict[int, str]:
    """当前处于顺延状态的条目 → 首次顺延日期。"""
    rows = conn.execute(
        """
        SELECT d.item_id, COALESCE(d.deferred_from, d.date) AS since FROM digests d
        JOIN items i ON i.id = d.item_id
        WHERE i.status = 'deferred' AND d.lane = 'deferred'
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
          AND NOT EXISTS (
              SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
          )
        """
    ).fetchall()
    result: dict[int, str] = {}
    for r in rows:
        if r["item_id"] not in result or r["since"] < result[r["item_id"]]:
            result[r["item_id"]] = r["since"]
    return result


def day_usage(
    conn: sqlite3.Connection, day: str, lanes: frozenset[str], exclude: set[int]
) -> tuple[dict[str, int], int]:
    """某天前排 lane 已占用的 (各 lane 条数, 总分钟数)，不含 exclude 中的条目。"""
    counts: dict[str, int] = {}
    minutes = 0
    rows = conn.execute(
        "SELECT item_id, lane, COALESCE(budget_minutes, est_minutes) AS budget FROM digests d"
        " WHERE date = ? AND NOT EXISTS ("
        " SELECT 1 FROM material_lifecycle m WHERE m.item_id = d.item_id AND m.trashed = 1)"
        " AND d.item_id NOT IN (SELECT alias_id FROM material_aliases)",
        (day,),
    )
    for r in rows:
        if r["lane"] in lanes and r["item_id"] not in exclude:
            counts[r["lane"]] = counts.get(r["lane"], 0) + 1
            minutes += r["budget"]
    return counts, minutes


def upsert_digest(conn: sqlite3.Connection, day: str, placement, ts: datetime) -> None:
    require_canonical(conn, placement.item_id)
    conn.execute(
        """
        INSERT INTO digests (date, item_id, lane, rank, est_minutes, is_deep_read, deferred_from,
                             created_at, budget_minutes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, item_id) DO UPDATE SET
            lane = excluded.lane, rank = excluded.rank, est_minutes = excluded.est_minutes,
            is_deep_read = excluded.is_deep_read, deferred_from = excluded.deferred_from,
            created_at = excluded.created_at, budget_minutes = excluded.budget_minutes
        """,
        (
            day,
            placement.item_id,
            placement.lane,
            placement.rank,
            placement.est_minutes,
            int(placement.is_deep_read),
            placement.deferred_from,
            format_time(ts),
            getattr(placement, "budget", placement.est_minutes),  # 没有速读时间时按全文计
        ),
    )


def past_must_reads(conn: sqlite3.Connection, before_day: str) -> list[tuple[int, str]]:
    """此前各日仍未读（items.read_at 为空）的必读条目；当前状态为稍后读 / 不感兴趣的不算积压。"""
    rows = conn.execute(
        f"""
        SELECT d.item_id, d.date FROM digests d JOIN items i ON i.id = d.item_id
        LEFT JOIN ({LATEST_FEEDBACK}) lf ON lf.item_id = d.item_id
        WHERE d.lane = 'must_read' AND d.date < ? AND i.read_at IS NULL
          AND COALESCE(lf.kind, '') NOT IN ('later', 'dismiss')
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
          AND NOT EXISTS (
              SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
          )
        """,
        (before_day,),
    ).fetchall()
    return [(r["item_id"], r["date"]) for r in rows]


def demote_must_reads(conn: sqlite3.Connection, item_ids: list[int], before_day: str) -> None:
    for item_id in item_ids:
        require_canonical(conn, item_id)
    conn.executemany(
        "UPDATE digests SET lane = 'fyi' WHERE item_id = ? AND lane = 'must_read' AND date < ?",
        [(i, before_day) for i in item_ids],
    )


def digest_rows(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT d.*, COALESCE(d.budget_minutes, d.est_minutes) AS budget, i.title, i.url,
               i.source_id, i.extract_method, i.is_backfill, length(i.content) AS content_len,
               s.type AS source_type
        FROM digests d JOIN items i ON i.id = d.item_id LEFT JOIN sources s ON s.id = i.source_id
        WHERE d.date = ? AND NOT EXISTS (
            SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
        )
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
        ORDER BY d.lane, d.rank
        """,
        (day,),
    ).fetchall()


def latest_digest_date(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(date) FROM digests").fetchone()
    return row[0] if row else None


# ---------- M3：反馈 ----------


def item_exists(conn: sqlite3.Connection, item_id: int) -> bool:
    return conn.execute("SELECT 1 FROM items WHERE id = ?", (item_id,)).fetchone() is not None


def reading_list_items(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """用户显式维护的清单；订阅、抓取和偏好状态不决定成员资格。"""
    return conn.execute(
        """SELECT i.id, i.title, i.url, i.source_id, i.resource_path, r.added_at,
                  length(COALESCE(NULLIF(i.original_text, ''), i.content)) AS content_len,
                  i.reading_state, i.processing_status
           FROM reading_list r JOIN items i ON i.id = r.item_id
           WHERE NOT EXISTS (
               SELECT 1 FROM material_aliases a WHERE a.alias_id = i.id
           ) AND NOT EXISTS (
               SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
           )
           ORDER BY r.added_at DESC, i.id DESC"""
    ).fetchall()


def add_to_reading_list(
    conn: sqlite3.Connection, item_id: int, ts: datetime | None = None
) -> None:
    """幂等加入清单，不创建反馈、不改变阅读状态。"""
    require_canonical(conn, item_id)
    if is_trashed(conn, item_id):
        raise ValueError(f"材料 #{item_id} 已回收，请先恢复")
    conn.execute(
        "INSERT OR IGNORE INTO reading_list (item_id, added_at) VALUES (?, ?)",
        (item_id, format_time(ts or datetime.now(UTC))),
    )
    conn.commit()


def remove_from_reading_list(conn: sqlite3.Connection, item_id: int) -> None:
    """移出清单，不改变偏好或已读事实。"""
    require_canonical(conn, item_id)
    conn.execute("DELETE FROM reading_list WHERE item_id = ?", (item_id,))
    conn.commit()


def add_feedback(
    conn: sqlite3.Connection, item_id: int, kind: str, note: str | None, ts: datetime
) -> None:
    """记录评价；读后反馈同步已读，读前意愿/撤销不撤销阅读事实。"""
    require_canonical(conn, item_id)
    assert kind in FEEDBACK_KINDS or kind == CLEAR_KIND
    previous = feedback_state(conn, [item_id])[item_id]
    conn.execute(
        "INSERT INTO feedback (item_id, kind, note, ts) VALUES (?, ?, ?, ?)",
        (item_id, kind, note or None, format_time(ts)),
    )
    if kind in AFTER_READ_KINDS:
        conn.execute(
            "UPDATE items SET read_at = COALESCE(read_at, ?), reading_state = 'read' WHERE id = ?",
            (format_time(ts), item_id),
        )
        conn.execute("DELETE FROM reading_list WHERE item_id = ?", (item_id,))
    elif kind == "later":
        conn.execute(
            "INSERT OR IGNORE INTO reading_list (item_id, added_at) VALUES (?, ?)",
            (item_id, format_time(ts)),
        )
    elif kind == CLEAR_KIND and previous == "later":
        conn.execute("DELETE FROM reading_list WHERE item_id = ?", (item_id,))
    # 读前反馈仅表达意愿，不撤销已读事实，也不把 reading 改回 unread。
    conn.commit()


def toggle_feedback(
    conn: sqlite3.Connection, item_id: int, kind: str, note: str | None, ts: datetime
) -> str | None:
    """点击一个反馈按钮：与当前状态相同则撤销（记录 clear），否则记录该反馈。返回新状态。"""
    current = feedback_state(conn, [item_id])[item_id]
    new = CLEAR_KIND if current == kind else kind
    add_feedback(conn, item_id, new, note, ts)
    return None if new == CLEAR_KIND else new


def feedback_for(conn: sqlite3.Connection, item_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT id, kind, note, ts, item_id FROM feedback
           WHERE item_id = ? OR item_id IN
               (SELECT alias_id FROM material_aliases WHERE canonical_id = ?) ORDER BY id""",
        (item_id, item_id),
    ).fetchall()


# 每个条目最新的一条反馈（即当前状态；kind 为 clear 时表示无状态）
LATEST_FEEDBACK = """
    SELECT f.id, COALESCE(a.canonical_id, f.item_id) AS item_id, f.kind, f.note, f.ts
    FROM feedback f LEFT JOIN material_aliases a ON a.alias_id = f.item_id
    WHERE f.id = (
        SELECT MAX(f2.id) FROM feedback f2
        LEFT JOIN material_aliases a2 ON a2.alias_id = f2.item_id
        WHERE COALESCE(a2.canonical_id, f2.item_id) = COALESCE(a.canonical_id, f.item_id)
    )
"""


def feedback_state(conn: sqlite3.Connection, item_ids: list[int]) -> dict[int, str | None]:
    """各条目的当前反馈状态（FEEDBACK_KINDS 之一；无反馈或已撤销为 None）。"""
    result: dict[int, str | None] = {i: None for i in item_ids}
    if not item_ids:
        return result
    marks = ",".join("?" * len(item_ids))
    rows = conn.execute(
        f"SELECT item_id, kind FROM ({LATEST_FEEDBACK}) WHERE item_id IN ({marks})", item_ids
    ).fetchall()
    for r in rows:
        result[r["item_id"]] = None if r["kind"] == CLEAR_KIND else r["kind"]
    return result


def items_in_state(conn: sqlite3.Connection, kind: str) -> list[sqlite3.Row]:
    """当前状态为 kind 的条目，按进入该状态的时间新到旧。"""
    return conn.execute(
        f"""
        SELECT i.id, i.title, i.url, i.source_id, length(i.content) AS content_len,
               lf.ts AS state_ts
        FROM ({LATEST_FEEDBACK}) lf JOIN items i ON i.id = lf.item_id
        WHERE lf.kind = ? AND NOT EXISTS (
            SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
        ) ORDER BY lf.id DESC
        """,
        (kind,),
    ).fetchall()


def digest_dates(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT date,
               SUM(lane = 'must_read') AS must_read, SUM(lane = 'worth_it') AS worth_it,
               SUM(lane = 'refresher') AS refresher, SUM(lane = 'serendipity') AS serendipity,
               SUM(lane = 'deferred') AS deferred, SUM(lane = 'fyi') AS fyi, COUNT(*) AS total
        FROM digests GROUP BY date ORDER BY date DESC
        """
    ).fetchall()


def digest_lane_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """所有 digest 行（日期、lane、条目形式判断所需字段），供历史页按形式 / 类型筛选计数。"""
    return conn.execute(
        """
        SELECT d.date, d.lane, d.item_id, i.url, i.extract_method, s.type AS source_type
        FROM digests d JOIN items i ON i.id = d.item_id LEFT JOIN sources s ON s.id = i.source_id
        ORDER BY d.date DESC
        """
    ).fetchall()


def item_detail(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT {ITEM_COLUMNS}, i.author, i.read_at FROM items i"
        " LEFT JOIN sources s ON s.id = i.source_id WHERE i.id = ?",
        (item_id,),
    ).fetchone()


def reading_review_items(
    conn: sqlite3.Connection, start: datetime, end: datetime
) -> list[sqlite3.Row]:
    """Current read registrations in a half-open period, excluding trash and aliases."""
    return conn.execute(
        """
        SELECT i.id, i.title, i.url, i.read_at, i.source_id, s.type AS source_type,
               i.doi, i.arxiv_id, i.extract_method, i.content_completeness,
               i.processing_status, i.resource_path
        FROM items i
        LEFT JOIN material_lifecycle m ON m.item_id = i.id
        LEFT JOIN sources s ON s.id = i.source_id
        WHERE i.reading_state = 'read' AND i.read_at >= ? AND i.read_at < ?
          AND COALESCE(m.trashed, 0) = 0
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
        ORDER BY i.read_at DESC, i.id DESC
        """,
        (format_time(start), format_time(end)),
    ).fetchall()


def item_assessment(conn: sqlite3.Connection, item_id: int, stage: str) -> dict | None:
    row = conn.execute(
        "SELECT data, score, model FROM assessments WHERE item_id = ? AND stage = ?"
        " ORDER BY id DESC LIMIT 1",
        (item_id, stage),
    ).fetchone()
    if row is None:
        return None
    return {**json.loads(row["data"]), "_score": row["score"], "_model": row["model"]}


# ---------- M6：wiki ----------


def ingested_ids(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute(
        "SELECT item_id FROM wiki_ingests WHERE item_id NOT IN "
        "(SELECT alias_id FROM material_aliases)"
    )}


def record_ingest(
    conn: sqlite3.Connection, item_id: int, pages: list[str], ts: datetime,
    *, changes: dict | None = None,
) -> None:
    require_canonical(conn, item_id)
    stamp = format_time(ts)
    change_data = json.dumps(changes, ensure_ascii=False) if changes else None
    conn.execute(
        "INSERT OR REPLACE INTO wiki_ingests (item_id, ts, pages, changes_json)"
        " VALUES (?, ?, ?, ?)",
        (item_id, stamp, json.dumps(pages, ensure_ascii=False), change_data),
    )
    if change_data is not None:
        conn.execute(
            "INSERT INTO wiki_ingest_history (item_id, ts, changes_json) VALUES (?, ?, ?)",
            (item_id, stamp, change_data),
        )


def wiki_ingests_between(
    conn: sqlite3.Connection, start: datetime, end: datetime
) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT w.item_id, w.ts, w.changes_json, i.title, i.url, i.resource_path
        FROM wiki_ingest_history w JOIN items i ON i.id = w.item_id
        LEFT JOIN material_lifecycle m ON m.item_id = i.id
        WHERE w.ts >= ? AND w.ts < ? AND i.reading_state = 'read'
          AND COALESCE(m.trashed, 0) = 0
          AND w.item_id NOT IN (SELECT alias_id FROM material_aliases)
        ORDER BY w.ts DESC, w.id DESC
        """,
        (format_time(start), format_time(end)),
    ).fetchall()


def active_material_refs(conn: sqlite3.Connection, item_ids: set[int]) -> list[sqlite3.Row]:
    if not item_ids:
        return []
    return conn.execute(
        """
        SELECT i.id, i.title, i.url, i.resource_path, i.read_at FROM items i
        LEFT JOIN material_lifecycle m ON m.item_id = i.id
        WHERE i.id IN (SELECT value FROM json_each(?))
          AND COALESCE(m.trashed, 0) = 0
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
        ORDER BY i.read_at DESC, i.id DESC
        """,
        (json.dumps(sorted(item_ids)),),
    ).fetchall()


def recent_ingests(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT i.id, i.title, w.pages, w.changes_json FROM wiki_ingests w
        JOIN items i ON i.id = w.item_id
        LEFT JOIN material_lifecycle m ON m.item_id = i.id
        WHERE COALESCE(m.trashed, 0) = 0
          AND i.id NOT IN (SELECT alias_id FROM material_aliases)
        ORDER BY w.ts DESC, i.id DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()


def gained_item_ids(conn: sqlite3.Connection) -> list[int]:
    """当前状态为"有收获"的条目，按标记时间先后。"""
    rows = conn.execute(
        f"SELECT item_id FROM ({LATEST_FEEDBACK}) f WHERE kind = 'gained'"
        " AND NOT EXISTS (SELECT 1 FROM material_lifecycle m"
        " WHERE m.item_id = f.item_id AND m.trashed = 1) ORDER BY id"
    ).fetchall()
    return [r[0] for r in rows]


def upsert_digest_concept(
    conn: sqlite3.Connection,
    day: str,
    slug: str,
    title: str,
    mastery: str | None,
    minutes: int,
    related: int | None,
    ts: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO digest_concepts (date, slug, title, mastery, est_minutes, related_item_id,
                                     created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, slug) DO UPDATE SET
            title = excluded.title, mastery = excluded.mastery,
            est_minutes = excluded.est_minutes, related_item_id = excluded.related_item_id
        """,
        (day, slug, title, mastery, minutes, related, format_time(ts)),
    )


def digest_concepts(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT c.*, i.title AS related_title, i.url AS related_url
        FROM digest_concepts c LEFT JOIN items i ON i.id = c.related_item_id
        WHERE c.date = ? ORDER BY c.id
        """,
        (day,),
    ).fetchall()


# ---------- M8：按需生成的 AI 内容（ADR 0015） ----------


def get_ai(conn: sqlite3.Connection, item_id: int, kind: str) -> dict | None:
    """item_ai 中的缓存：{**data, "_model", "_created_at"}；没有时返回 None。"""
    row = conn.execute(
        "SELECT data, model, created_at FROM item_ai WHERE item_id = ? AND kind = ?",
        (item_id, kind),
    ).fetchone()
    if row is None:
        return None
    return {**json.loads(row["data"]), "_model": row["model"], "_created_at": row["created_at"]}


def set_ai(
    conn: sqlite3.Connection, item_id: int, kind: str, data: dict, model: str | None, ts: datetime
) -> None:
    require_canonical(conn, item_id)
    conn.execute(
        """
        INSERT INTO item_ai (item_id, kind, data, model, created_at) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(item_id, kind) DO UPDATE SET
            data = excluded.data, model = excluded.model, created_at = excluded.created_at
        """,
        (item_id, kind, json.dumps(data, ensure_ascii=False), model, format_time(ts)),
    )


def ai_item_ids(conn: sqlite3.Connection, kind: str) -> set[int]:
    return {r[0] for r in conn.execute("SELECT item_id FROM item_ai WHERE kind = ?", (kind,))}


# ---------- M9：信源产出率（ADR 0016） ----------


def source_yield(conn: sqlite3.Connection, since: datetime) -> dict[str, sqlite3.Row]:
    """各信源在 fetched_at ≥ since 的条目中：入库数、经过 L2 的数（通过 L1 被选中精读）、
    进入前排 lane 的数，当前反馈的正 / 负数；first_fetched 为该信源最早的入库时间。"""
    rows = conn.execute(
        f"""
        SELECT s.id,
               (SELECT MIN(fetched_at) FROM items i WHERE i.source_id = s.id) AS first_fetched,
               COUNT(i.id) AS items,
               COUNT(DISTINCT CASE WHEN EXISTS (
                   SELECT 1 FROM assessments a WHERE a.item_id = i.id AND a.stage = 'L2'
               ) THEN i.id END) AS l2,
               COUNT(DISTINCT CASE WHEN EXISTS (
                   SELECT 1 FROM digests d WHERE d.item_id = i.id
                   AND d.lane IN ('must_read', 'worth_it', 'refresher', 'serendipity')
               ) THEN i.id END) AS front,
               COUNT(DISTINCT CASE WHEN lf.kind = 'gained' THEN i.id END) AS positive,
               COUNT(DISTINCT CASE WHEN lf.kind IN ('dismiss', 'worthless') THEN i.id END)
                   AS negative
        FROM sources s
        LEFT JOIN items i ON i.source_id = s.id AND i.fetched_at >= ?
        LEFT JOIN ({LATEST_FEEDBACK}) lf ON lf.item_id = i.id
        GROUP BY s.id
        """,
        (format_time(since),),
    ).fetchall()
    return {r["id"]: r for r in rows}




def item_by_canonical(conn: sqlite3.Connection, url_canonical: str) -> int | None:
    row = conn.execute(
        """SELECT id FROM items WHERE url_canonical = ?
           UNION SELECT item_id FROM item_sources WHERE canonical = ? LIMIT 1""",
        (url_canonical, url_canonical),
    ).fetchone()
    return resolve_material_id(conn, row[0]) if row else None


def item_by_hash(conn: sqlite3.Connection, content_hash: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM items WHERE content_hash = ? LIMIT 1", (content_hash,)
    ).fetchone()
    return resolve_material_id(conn, row[0]) if row else None


def set_reading_state(conn: sqlite3.Connection, item_id: int, state: str) -> None:
    require_canonical(conn, item_id)
    if state not in ("unread", "reading", "read"):
        raise ValueError(f"非法阅读状态：{state}")
    conn.execute(
        """UPDATE items SET reading_state = ?,
           read_at = CASE WHEN ? = 'read' THEN COALESCE(read_at, ?) ELSE NULL END
           WHERE id = ?""",
        (state, state, format_time(datetime.now(UTC)), item_id),
    )
    if state == "read":
        conn.execute("DELETE FROM reading_list WHERE item_id = ?", (item_id,))
    conn.commit()


def mark_read(conn: sqlite3.Connection, item_id: int, ts: datetime) -> None:
    """显式已读，不添加或覆盖评价。"""
    require_canonical(conn, item_id)
    conn.execute(
        "UPDATE items SET read_at = COALESCE(read_at, ?), reading_state = 'read' WHERE id = ?",
        (format_time(ts), item_id),
    )
    conn.execute("DELETE FROM reading_list WHERE item_id = ?", (item_id,))
    conn.commit()


def record_homepage(conn: sqlite3.Connection, source_id: str, homepage: str) -> None:
    """记录 feed 中读到的主页（预览时也会调用）；信源还没有 DB 行时不做任何事。"""
    conn.execute("UPDATE sources SET homepage = ? WHERE id = ?", (homepage, source_id))




# ---------- M12：论文标识与正文完整度（ADR 0020） ----------


def item_by_doi(conn: sqlite3.Connection, doi: str) -> int | None:
    row = conn.execute("SELECT id FROM items WHERE doi = ? LIMIT 1", (doi.lower(),)).fetchone()
    return resolve_material_id(conn, row[0]) if row else None


def item_by_arxiv(conn: sqlite3.Connection, arxiv_id: str) -> int | None:
    row = conn.execute("SELECT id FROM items WHERE arxiv_id = ? LIMIT 1", (arxiv_id,)).fetchone()
    return resolve_material_id(conn, row[0]) if row else None


def fill_ids(conn: sqlite3.Connection, item_id: int, doi: str | None, arxiv_id: str | None) -> None:
    """补上缺失的 doi / arxiv_id（已有的不覆盖）。"""
    require_canonical(conn, item_id)
    conn.execute(
        "UPDATE items SET doi = COALESCE(doi, ?), arxiv_id = COALESCE(arxiv_id, ?) WHERE id = ?",
        (doi.lower() if doi else None, arxiv_id, item_id),
    )


# 完整性是材料采集事实，不从标题、长度或信源类型猜测。
INCOMPLETE_SQL = "i.content_completeness != 'full' OR i.content_truncated = 1"


def incomplete_items(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"""
        SELECT i.id, i.title, i.url, i.source_id, i.extract_method,
               length(i.content) AS content_len, i.doi, i.arxiv_id
        FROM items i WHERE ({INCOMPLETE_SQL}) AND NOT EXISTS (
            SELECT 1 FROM material_aliases a WHERE a.alias_id = i.id
        ) AND NOT EXISTS (
            SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1
        ) ORDER BY i.id DESC
        """
    ).fetchall()


def incomplete_ids(conn: sqlite3.Connection) -> set[int]:
    return {
        r[0] for r in conn.execute(
            f"SELECT i.id FROM items i WHERE ({INCOMPLETE_SQL}) AND NOT EXISTS ("
            "SELECT 1 FROM material_aliases a WHERE a.alias_id = i.id) AND NOT EXISTS ("
            "SELECT 1 FROM material_lifecycle m WHERE m.item_id = i.id AND m.trashed = 1)"
        )
    }


def _has_lifecycle(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'material_lifecycle'"
    ).fetchone() is not None


def lifecycle_states(conn: sqlite3.Connection) -> dict[int, dict]:
    """所有材料的生命周期快照；旧材料没有状态行时默认为 active / revision 0。"""
    if not _has_lifecycle(conn):
        return {
            row[0]: {"hidden": False, "trashed": False, "revision": 0, "synced_revision": 0}
            for row in conn.execute("SELECT id FROM items")
        }
    rows = conn.execute(
        """SELECT i.id, COALESCE(m.hidden, 0) AS hidden, COALESCE(m.trashed, 0) AS trashed,
                  COALESCE(m.revision, 0) AS revision,
                  COALESCE(m.synced_revision, 0) AS synced_revision
           FROM items i LEFT JOIN material_lifecycle m ON m.item_id = i.id"""
    )
    return {
        row["id"]: {
            "hidden": bool(row["hidden"]),
            "trashed": bool(row["trashed"]),
            "revision": row["revision"],
            "synced_revision": row["synced_revision"],
        }
        for row in rows
    }


def is_trashed(conn: sqlite3.Connection, item_id: int) -> bool:
    if not _has_lifecycle(conn):
        return False
    return conn.execute(
        "SELECT 1 FROM material_lifecycle WHERE item_id = ? AND trashed = 1", (item_id,)
    ).fetchone() is not None


def acknowledge_lifecycle(conn: sqlite3.Connection, item_id: int, revision: int) -> bool:
    """只确认同步所见的版本；不提交事务，不覆盖同步期间的新操作。"""
    require_canonical(conn, item_id)
    changed = conn.execute(
        """UPDATE material_lifecycle SET synced_revision = ?
           WHERE item_id = ? AND revision = ?""",
        (revision, item_id, revision),
    ).rowcount
    if changed:
        return True
    return revision == 0 and item_exists(conn, item_id) and conn.execute(
        "SELECT 1 FROM material_lifecycle WHERE item_id = ?", (item_id,)
    ).fetchone() is None


def resolve_material_id(conn: sqlite3.Connection, item_id: int) -> int:
    seen = set()
    while item_id not in seen:
        seen.add(item_id)
        row = conn.execute(
            "SELECT canonical_id FROM material_aliases WHERE alias_id = ?", (item_id,)
        ).fetchone()
        if row is None:
            return item_id
        item_id = row[0]
    raise ValueError("材料归并映射存在循环")


def require_canonical(conn: sqlite3.Connection, item_id: int) -> None:
    canonical = resolve_material_id(conn, item_id)
    if canonical != item_id:
        raise MaterialMergedError(item_id, canonical)


def material_bibliography(conn: sqlite3.Connection, item_id: int) -> dict:
    row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        return {}
    facts = {}
    for source in material_origins(conn, item_id):
        record = json.loads(source["metadata_json"]).get("bibliography") or {}
        conflicts = compare_bibliography(facts, record)["conflicts"]
        if conflicts:
            raise ValueError(f"材料 #{item_id} 的来源书目冲突：" + "、".join(conflicts))
        evidence = list(dict.fromkeys([*facts.get("evidence", []), *record.get("evidence", [])]))
        facts.update({key: value for key, value in record.items() if value})
        if evidence:
            facts["evidence"] = evidence
    # Only identifier-backed stored metadata supplies bibliographic evidence.
    stored = {"doi": row["doi"], "arxiv_id": row["arxiv_id"]}
    if row["doi"] or row["arxiv_id"]:
        stored.update(
            title=row["title"], authors=split_authors(row["author"] or ""),
            year=(int(row["published_at"][:4]) if row["published_at"] and not (
                facts.get("preprint_year") and not facts.get("year")
            ) else None),
            evidence=["stored:public-identifier"],
        )
    conflicts = compare_bibliography(facts, stored)["conflicts"]
    if conflicts:
        raise ValueError(f"材料 #{item_id} 的保存书目冲突：" + "、".join(conflicts))
    for key, value in stored.items():
        if value and not facts.get(key):
            facts[key] = value
    return facts
