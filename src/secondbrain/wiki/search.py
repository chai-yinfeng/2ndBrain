"""库内检索（ADR 0034）：SQLite FTS5 全文索引 + 沿主题与有依据链接扩展。

索引是派生数据，存放在数据目录下独立文件 `wiki_search.db`，删除后下次检索自动全量重建；
每次检索前按页面内容哈希增量同步，页面改动后结果随之变化。私人小节（个人笔记、外部讨论、
人工关系等）不进索引。

分词：unicode61 把连续汉字当成一个词，trigram 查不到两字词，故写入与查询时都在每个
汉字/假名两侧插入空格，汉字逐字成词；查询词一律转成短语查询，"缓存" 即 "缓 存" 相邻匹配。
英文由 porter 词干化。排序只用 FTS bm25 rank，不设相关度阈值或最少结果数；
总数受调用方给定的上限约束，超出的数量按来源记录。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from secondbrain import config
from secondbrain.wiki.graph import relation_reasons
from secondbrain.wiki.relations import relation_blocked
from secondbrain.wiki.store import Page, Wiki
from secondbrain.wiki.topics import page_topics, topic_members

INDEX_FILE = "wiki_search.db"
# 结构变化时递增：版本不符的旧索引直接丢弃重建，不迁移。
INDEX_VERSION = 1
SNIPPET_CHARS = 160  # 展示用片段长度（资源边界，不参与排序或筛选）

LITERAL, DIRECT, TOPIC, LINK = "字面提及", "直接命中", "主题扩展", "链接扩展"
SOURCES = (DIRECT, LITERAL, TOPIC, LINK)  # 也是排序层级

# 整理标记等 HTML 注释（含 material-N 与哈希）不是内容，不进索引与片段。
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿]")


def index_path() -> Path:
    return config.data_dir() / INDEX_FILE


def _spaced(text: str) -> str:
    return _CJK.sub(lambda match: f" {match[0]} ", text)


def _document(page: Page) -> dict[str, str]:
    from secondbrain.wiki.ingest import _without_private_sections

    return {
        "title": page.title,
        "aliases": " | ".join(a for a in page.aliases if isinstance(a, str)),
        "summary": str(page.meta.get("summary") or ""),
        "body": _COMMENT.sub(" ", _without_private_sections(page.body)),
    }


def _connect(path: Path | None) -> sqlite3.Connection:
    path = path or index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    if conn.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
        conn.execute("DROP TABLE IF EXISTS pages_fts")
        conn.execute("DROP TABLE IF EXISTS pages_meta")
        conn.execute(
            "CREATE VIRTUAL TABLE pages_fts USING fts5("
            "slug UNINDEXED, title, aliases, summary, body, "
            "tokenize = 'porter unicode61 remove_diacritics 2')"
        )
        conn.execute(
            "CREATE TABLE pages_meta (slug TEXT PRIMARY KEY, hash TEXT NOT NULL, "
            "fts_rowid INTEGER NOT NULL)"
        )
        conn.execute(f"PRAGMA user_version = {INDEX_VERSION}")
        conn.commit()
    return conn


def _sync(conn: sqlite3.Connection, wiki: Wiki) -> int:
    """让索引与当前可见页面一致；返回新增/更新/删除的页面数。"""
    docs = {
        slug: _document(page) for slug, page in wiki.pages.items() if page.is_visible
    }
    hashes = {
        slug: hashlib.sha256(
            json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        for slug, doc in docs.items()
    }
    changed = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        stored = {
            row[0]: (row[1], row[2])
            for row in conn.execute("SELECT slug, hash, fts_rowid FROM pages_meta")
        }
        for slug, (digest, rowid) in stored.items():
            if hashes.get(slug) != digest:
                conn.execute("DELETE FROM pages_fts WHERE rowid = ?", (rowid,))
                conn.execute("DELETE FROM pages_meta WHERE slug = ?", (slug,))
                changed += slug not in hashes
        for slug, doc in docs.items():
            if stored.get(slug, ("",))[0] == hashes[slug]:
                continue
            cursor = conn.execute(
                "INSERT INTO pages_fts (slug, title, aliases, summary, body) "
                "VALUES (?, ?, ?, ?, ?)",
                (slug, *(_spaced(doc[key]) for key in ("title", "aliases", "summary", "body"))),
            )
            conn.execute(
                "INSERT INTO pages_meta (slug, hash, fts_rowid) VALUES (?, ?, ?)",
                (slug, hashes[slug], cursor.lastrowid),
            )
            changed += 1
    return changed


def rebuild_index(wiki: Wiki, path: Path | None = None) -> int:
    """丢弃并全量重建索引；返回索引的页面数。"""
    path = path or index_path()
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    with closing(_connect(path)) as conn:
        _sync(conn, wiki)
        return conn.execute("SELECT count(*) FROM pages_meta").fetchone()[0]


def _match_query(terms: list[str]) -> str:
    phrases = []
    for term in terms:
        text = " ".join(_spaced(term).split())
        if text:
            phrases.append('"' + text.replace('"', '""') + '"')
    return " OR ".join(dict.fromkeys(phrases))


def direct_hits(
    wiki: Wiki, terms: list[str], path: Path | None = None
) -> list[tuple[str, float]]:
    """全部命中页（slug, bm25 rank），按 rank 升序（越小越相关）；不截断。"""
    query = _match_query(terms)
    if not query:
        return []
    with closing(_connect(path)) as conn:
        _sync(conn, wiki)
        rows = conn.execute(
            "SELECT slug, bm25(pages_fts) AS score FROM pages_fts WHERE pages_fts MATCH ? "
            "ORDER BY score, slug",
            (query,),
        ).fetchall()
    return [(slug, score) for slug, score in rows if slug in wiki.pages]


def snippet(page: Page, terms: list[str]) -> str:
    """首个检索词在正文（不含私人小节）中出现处前后的片段；正文未出现时：有摘要则为空
    （摘要另行展示），否则取正文开头。"""
    doc = _document(page)
    body = " ".join(doc["body"].split())
    folded = body.casefold()
    positions = [
        pos for term in terms
        if (key := " ".join(term.split()).casefold()) and (pos := folded.find(key)) >= 0
    ]
    if positions:
        start = max(0, min(positions) - SNIPPET_CHARS // 3)
        text = body[start:start + SNIPPET_CHARS]
        prefix = "…" if start else ""
        suffix = "…" if start + SNIPPET_CHARS < len(body) else ""
        return prefix + text + suffix
    if doc["summary"].strip():
        return ""  # 摘要另行展示，片段不重复
    return body[:SNIPPET_CHARS] + ("…" if len(body) > SNIPPET_CHARS else "")


@dataclass
class Hit:
    page: Page
    sources: list[str]
    rank: float | None
    snippet: str


@dataclass
class SearchResult:
    terms: list[str]
    hits: list[Hit] = field(default_factory=list)
    # 每个来源的候选数与因上限未纳入的数量；页面按首个来源计。
    candidates: dict[str, int] = field(default_factory=dict)
    omitted: dict[str, int] = field(default_factory=dict)

    def summary_line(self) -> str:
        parts = [
            f"{source} {self.candidates[source] - self.omitted.get(source, 0)}"
            + (f"（未纳入 {self.omitted[source]}）" if self.omitted.get(source) else "")
            for source in SOURCES if self.candidates.get(source)
        ]
        return "；".join(parts) or "无"


def _reason_neighbors(wiki: Wiki) -> dict[str, dict[str, str]]:
    """有理由链接的邻居（双向）：{slug: {邻居 slug: 理由}}；人工 block 的不算。"""
    neighbors: dict[str, dict[str, str]] = {}
    for slug in sorted(wiki.pages):
        page = wiki.pages[slug]
        if not page.is_visible:
            continue
        for target, reason in relation_reasons(wiki, page):
            other = wiki.pages.get(target)
            if other is None or not other.is_visible or relation_blocked(wiki, page, other):
                continue
            neighbors.setdefault(slug, {}).setdefault(target, reason)
            neighbors.setdefault(target, {}).setdefault(slug, reason)
    return neighbors


def _topic_neighbors(wiki: Wiki, page: Page) -> dict[str, Page]:
    """同主题成员（命中主题页时为其成员）：{成员 slug: 经由的主题页}。"""
    topics = [page] if page.type == "topic" else page_topics(wiki, page)
    members: dict[str, Page] = {}
    for topic in topics:
        for member in topic_members(wiki, topic):
            if member.slug != page.slug:
                members.setdefault(member.slug, topic)
    return dict(sorted(members.items()))


@dataclass
class Candidate:
    slug: str
    sources: list[str]
    rank: float | None = None
    via: str = ""  # 扩展页：经由哪一页、哪个主题或哪条理由


def candidates(
    wiki: Wiki, terms: list[str], literal: list[Page] | None = None, path: Path | None = None
) -> list[Candidate]:
    """直接命中（FTS rank 序）后接未被检索命中的字面提及页；不截断。

    字面提及（名字出现在材料中）不单独排前：子串类误命中会稳定占名额（ADR 0034），
    按 FTS rank 与检索命中同列排序更能反映相关度；未被检索命中的仍作为候选保留。
    """
    found: dict[str, Candidate] = {}
    for slug, rank in direct_hits(wiki, terms, path):
        found[slug] = Candidate(slug, [DIRECT], rank)
    for page in literal or []:
        if page.slug in found:
            if LITERAL not in found[page.slug].sources:
                found[page.slug].sources.append(LITERAL)
        else:
            found[page.slug] = Candidate(page.slug, [LITERAL])
    return list(found.values())


def expand(wiki: Wiki, seeds: list[str], exclude: set[str]) -> list[Candidate]:
    """从 seeds 沿主题成员与有理由链接各走一步；按 seed 顺序、同 seed 内先主题后链接。"""
    neighbors = _reason_neighbors(wiki)
    found: dict[str, Candidate] = {}

    def add(slug: str, source: str, via: str) -> None:
        if slug in exclude or slug in seeds:
            return
        if slug not in found:
            found[slug] = Candidate(slug, [source], via=via)
        elif source not in found[slug].sources:
            found[slug].sources.append(source)

    for seed in seeds:
        page = wiki.pages[seed]
        for slug, topic in _topic_neighbors(wiki, page).items():
            add(slug, TOPIC, f"与《{page.title}》同属主题《{topic.title}》")
        for slug, reason in sorted(neighbors.get(seed, {}).items()):
            add(slug, LINK, f"与《{page.title}》有关联：{reason}")
    return list(found.values())


def search(
    wiki: Wiki,
    terms: list[str],
    limit: int,
    *,
    literal: list[Page] | None = None,
    path: Path | None = None,
) -> SearchResult:
    """未经判定的检索：直接命中 → 未被检索命中的字面提及页 → 从已纳入页沿主题与有依据链接
    扩展一步，合计最多 limit 页。同一页可有多个来源；排序与未纳入计数按首个来源。"""
    terms = [term.strip() for term in terms if isinstance(term, str) and term.strip()]
    result = SearchResult(terms=list(dict.fromkeys(terms)))
    direct = candidates(wiki, result.terms, literal, path)
    included = [c.slug for c in direct][:max(0, limit)]
    extra = expand(wiki, included, {c.slug for c in direct})
    ordered = direct + extra
    kept = ordered[:max(0, limit)]
    for source in SOURCES:
        primary = [c for c in ordered if c.sources[0] == source]
        result.candidates[source] = len(primary)
        result.omitted[source] = sum(1 for c in primary if c not in kept)
    result.hits = [
        Hit(wiki.pages[c.slug], c.sources, c.rank, snippet(wiki.pages[c.slug], result.terms))
        for c in kept
    ]
    return result


def query_terms(text: str) -> list[str]:
    """命令行输入的检索式：按空白切分，各词之间为 OR。"""
    return text.split()
