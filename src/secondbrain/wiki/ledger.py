"""机器关联的来源记录（ADR 0037）：自动关联整理写入的每条主题归属与链接，以及每次运行的变更记录。

存放在数据目录下的独立 SQLite 文件 `wiki_ledger.db`（不改 brain.db 的表）。它不是派生数据：
文件丢失后无法从知识库重建。退化方向是安全的——没有来源记录的条目一律按人写的对待，
机器永不自动撤除；旧流程写入的机器关联同样没有记录。

- runs：每次自动运行、撤销或屏蔽一条记录；record 为变更明细（JSON）。
- pending（版本 2 起）：已判定为待定的条目（如样本不一致）及当时相关页面的内容哈希。
  页面可在有待定条目时记为已维护；待定条目只在相关页面内容变化或全库自动重整时重新判定。
  status：open（有效）、closed（相关页面已变或全库重整，之后按新生成的结果判定）。
- entries：每条机器写入。text 是写入的确切文本（链接为「机器关联」小节中去掉 "- " 的行，
  归属为 frontmatter topics 中的 "[[主题]]"），用于判断之后是否被人改过；quote / quote_page /
  quote_hash 是依据原文、所在页面及该页内容哈希（maintenance.page_hash）；hashes 是写入时
  相关页面的内容哈希。status：active（由机器维护）、removed（复核撤除）、undone（整批撤销）、
  blocked（用户屏蔽）、human（写入的文本已被人改动或页面已不可见，不再由机器处理）。

写入顺序：先写页面，再写记录。两者之间中断时，页面上的条目没有记录，按人写的对待；
撤除时先改页面再改记录，中断时记录仍为 active 但文本已不在，下次运行标为 human。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from secondbrain import config

LEDGER_FILE = "wiki_ledger.db"
VERSION = 2
ACTIVE = "active"
OPEN = "open"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    backend TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    record TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('link', 'membership')),
    page TEXT NOT NULL,
    target TEXT NOT NULL,
    text TEXT NOT NULL,
    quote TEXT NOT NULL,
    quote_page TEXT NOT NULL,
    quote_hash TEXT NOT NULL,
    hashes TEXT NOT NULL,
    support INTEGER NOT NULL,
    samples INTEGER NOT NULL,
    backend TEXT NOT NULL,
    model TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    review_reason TEXT NOT NULL DEFAULT '',
    topic_created INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    ended_run TEXT,
    ended_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_status ON entries(status);
CREATE INDEX IF NOT EXISTS entries_run ON entries(run_id);
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('link', 'membership')),
    page TEXT NOT NULL,
    target TEXT NOT NULL,
    check_name TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    hashes TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    ended_run TEXT,
    ended_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS pending_status ON pending(status);
"""


class LedgerError(Exception):
    """来源记录不可读（损坏或版本不符）；自动模式拒绝运行，不覆盖原文件。"""


def ledger_path() -> Path:
    return config.data_dir() / LEDGER_FILE


def _now() -> str:
    return datetime.now(UTC).isoformat()


def connect() -> sqlite3.Connection:
    """打开（不存在时新建）来源记录。损坏或版本不符时抛出 LedgerError，不重建、不覆盖。
    版本 1 只缺 pending 表：原地补建并升到版本 2，已有记录不变。"""
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1, VERSION):
            raise LedgerError(f"来源记录 {path} 的版本 {version} 不受支持")
        if version == 0:
            existing = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
            ).fetchone()[0]
            if existing:
                raise LedgerError(f"来源记录 {path} 缺少版本号，无法确认结构")
        if version != VERSION:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {VERSION}")
            conn.commit()
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise LedgerError(f"来源记录 {path} 无法读取：{exc}；请检查或移走该文件后重试"
                          "（移走后此前的机器写入都按人写的对待）") from exc
    except LedgerError:
        conn.close()
        raise
    return conn


def start_run(conn, run_id: str, kind: str, backend: str = "", model: str = "") -> None:
    conn.execute(
        "INSERT INTO runs (id, created_at, kind, backend, model, status) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, _now(), kind, backend, model, "running"),
    )
    conn.commit()


def finish_run(conn, run_id: str, record: dict, status: str = "done") -> None:
    conn.execute("UPDATE runs SET status = ?, record = ? WHERE id = ?",
                 (status, json.dumps(record, ensure_ascii=False), run_id))
    conn.commit()


def add_entry(conn, run_id: str, *, kind: str, page: str, target: str, text: str, quote: str,
              quote_page: str, quote_hash: str, hashes: dict[str, str], support: int,
              samples: int, backend: str, model: str, reason: str = "",
              review_reason: str = "", topic_created: bool = False) -> int:
    now = _now()
    cursor = conn.execute(
        """INSERT INTO entries (run_id, created_at, kind, page, target, text, quote, quote_page,
               quote_hash, hashes, support, samples, backend, model, reason, review_reason,
               topic_created, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (run_id, now, kind, page, target, text, quote, quote_page, quote_hash,
         json.dumps(hashes, sort_keys=True), support, samples, backend, model, reason,
         review_reason, int(topic_created), now),
    )
    return int(cursor.lastrowid)


def _entry(row) -> dict:
    data = dict(row)
    data["hashes"] = json.loads(data["hashes"] or "{}")
    data["topic_created"] = bool(data["topic_created"])
    return data


def active_entries(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM entries WHERE status = ? ORDER BY id", (ACTIVE,))
    return [_entry(row) for row in rows]


def run_entries(conn, run_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM entries WHERE run_id = ? ORDER BY id", (run_id,))
    return [_entry(row) for row in rows]


def get_entry(conn, entry_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    return _entry(row) if row is not None else None


def end_entry(conn, entry_id: int, status: str, run_id: str, reason: str) -> None:
    conn.execute(
        "UPDATE entries SET status = ?, ended_run = ?, ended_reason = ?, updated_at = ? "
        "WHERE id = ?", (status, run_id, reason, _now(), entry_id),
    )


def update_quote(conn, entry_id: int, quote: str, quote_page: str, quote_hash: str,
                 review_reason: str | None = None) -> None:
    if review_reason is None:
        conn.execute(
            "UPDATE entries SET quote = ?, quote_page = ?, quote_hash = ?, updated_at = ? "
            "WHERE id = ?", (quote, quote_page, quote_hash, _now(), entry_id),
        )
    else:
        conn.execute(
            "UPDATE entries SET quote = ?, quote_page = ?, quote_hash = ?, review_reason = ?, "
            "updated_at = ? WHERE id = ?",
            (quote, quote_page, quote_hash, review_reason, _now(), entry_id),
        )


def list_runs(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC")
    return [{**dict(row), "record": json.loads(row["record"] or "{}")} for row in rows]


def get_run(conn, run_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return {**dict(row), "record": json.loads(row["record"] or "{}")} if row else None


def add_pending(conn, run_id: str, *, kind: str, page: str, target: str, check: str,
                reason: str, hashes: dict[str, str]) -> int:
    now = _now()
    cursor = conn.execute(
        """INSERT INTO pending (run_id, created_at, kind, page, target, check_name, reason,
               hashes, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (run_id, now, kind, page, target, check, reason, json.dumps(hashes, sort_keys=True),
         now),
    )
    return int(cursor.lastrowid)


def open_pending(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM pending WHERE status = ? ORDER BY id", (OPEN,))
    return [{**dict(row), "hashes": json.loads(row["hashes"] or "{}")} for row in rows]


def close_pending(conn, pending_id: int, run_id: str, reason: str) -> None:
    conn.execute(
        "UPDATE pending SET status = 'closed', ended_run = ?, ended_reason = ?, updated_at = ? "
        "WHERE id = ?", (run_id, reason, _now(), pending_id),
    )
