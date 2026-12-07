"""主题层（ADR 0033）：归属以成员页 frontmatter `topics` 为事实来源，主题页成员清单为派生。

成员页：`topics: ["[[distributed-storage]]"]`（Obsidian Properties 链接写法，兼容裸 slug）。
主题页正文中两个标记之间的成员清单由 `sync_topic_members` 重建，标记外的文字不改动。
"""

from __future__ import annotations

import hashlib
import re
from datetime import date

from secondbrain.wiki.relations import relation_blocked
from secondbrain.wiki.store import (
    TYPE_TITLES,
    Page,
    Wiki,
    WikiError,
    _name_key,
    markdown_without_code,
    new_meta,
)

MEMBERS_START = "<!-- topic-members:start -->"
MEMBERS_END = "<!-- topic-members:end -->"
MEMBERS_HEADING = "## 页面"
_FRONTMATTER = re.compile(r"\A---\r?\n.*?\r?\n---(?=\r?\n|\Z)", re.S)


def page_topics(wiki: Wiki, page: Page) -> list[Page]:
    """解析成员页声明的主题；只认唯一、类型为 topic 且可见的页面，主题页自身不归属主题。"""
    if page.type == "topic":
        return []
    result: dict[str, Page] = {}
    for name in page.topics:
        matches = wiki.resolve(name, source=page)
        if len(matches) == 1 and matches[0].type == "topic" and matches[0].is_visible:
            result.setdefault(matches[0].slug, matches[0])
    return list(result.values())


def topic_members(wiki: Wiki, topic: Page) -> list[Page]:
    """可见且未被人工禁止关联的成员页。"""
    return [
        page for page in wiki.pages.values()
        if page.is_visible and page.type != "topic"
        and any(item.slug == topic.slug for item in page_topics(wiki, page))
        and not relation_blocked(wiki, page, topic)
    ]


def link_label(text: str) -> str:
    """wikilink 显示名：替换会破坏链接语法的字符。"""
    return text.replace("|", "｜").replace("[", "［").replace("]", "］").replace("\n", " ")


def members_block(wiki: Wiki, topic: Page) -> str:
    groups: dict[str, list[Page]] = {}
    for page in topic_members(wiki, topic):
        groups.setdefault(page.kind, []).append(page)
    lines = []
    for kind, heading in TYPE_TITLES.items():
        pages = sorted(groups.get(kind, []), key=lambda p: (p.title.casefold(), p.slug))
        if not pages:
            continue
        lines.append(f"### {heading}")
        lines += [f"- [[{page.slug}|{link_label(page.title)}]]" for page in pages]
    return "\n".join(lines)


def _with_members(text: str, block: str) -> str | None:
    """返回替换成员清单后的全文；标记残缺或顺序错误时返回 None（不猜测、不写入）。"""
    front = _FRONTMATTER.match(text)
    offset = front.end() if front else 0
    masked = markdown_without_code(text)
    starts, ends = (
        [m.start() for m in re.finditer(re.escape(marker), masked) if m.start() >= offset]
        for marker in (MEMBERS_START, MEMBERS_END)
    )
    inner = f"\n{block}\n" if block else "\n"
    if not starts and not ends:
        return (
            text.rstrip() + f"\n\n{MEMBERS_HEADING}\n\n{MEMBERS_START}{inner}{MEMBERS_END}\n"
        )
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        return None
    begin = starts[0] + len(MEMBERS_START)
    return text[:begin] + inner + text[ends[0]:]


def sync_topic_members(wiki: Wiki) -> list[str]:
    """重建每个主题页的派生成员清单；内容未变不写文件。返回实际改写的主题页。"""
    wiki.reload_pages()
    changed = []
    for slug, topic in sorted(wiki.pages.items()):
        if topic.type != "topic" or topic.is_trashed or topic.path is None:
            continue
        original = topic.path.read_bytes().decode("utf-8")
        updated = _with_members(original, members_block(wiki, topic))
        if updated is None or updated == original:
            continue
        topic.path.write_bytes(updated.encode("utf-8"))
        changed.append(slug)
    if changed:
        wiki.reload_pages()
    return changed


def rebuild_derived(wiki: Wiki) -> list[str]:
    """重建从 Markdown 派生的内容：主题页成员清单与 index；可见性或类别变化后调用。"""
    changed = sync_topic_members(wiki)
    wiki.rebuild_index()
    return changed


def merge_topics(wiki: Wiki, page: Page, names: list[str]) -> tuple[list[str], list[str]]:
    """把主题归属追加到页面 frontmatter（仅内存，不写文件），与已有 topics 取并集、不移除。

    返回 (新增的主题 slug, 跳过原因)。只接受唯一、可见、无人工禁止的主题页。
    """
    if page.type == "topic":
        return [], ["主题页不能归属其他主题"]
    current = {topic.slug for topic in page_topics(wiki, page)}
    added, problems = [], []
    for name in dict.fromkeys(name.strip() for name in names if name and name.strip()):
        matches = wiki.resolve(name, source=page)
        if len(matches) != 1:
            problems.append(f"{name}：{'主题不存在' if not matches else '名称有歧义'}")
            continue
        topic = matches[0]
        if topic.type != "topic":
            problems.append(f"{name}：不是主题页")
        elif not topic.is_visible:
            problems.append(f"{name}：主题页已回收或不可见")
        elif relation_blocked(wiki, page, topic):
            problems.append(f"{name}：与该主题有人工禁止关联")
        elif topic.slug not in current:
            current.add(topic.slug)
            added.append(topic.slug)
    if added:
        values = page.meta.get("topics")
        values = [values] if isinstance(values, str) else list(values or [])
        page.meta["topics"] = [*values, *(f"[[{slug}]]" for slug in added)]
    return added, problems


def _unique_page(wiki: Wiki, name: str) -> Page:
    matches = wiki.resolve(name)
    if len(matches) != 1:
        detail = "页面不存在" if not matches else "名称有歧义，请使用页面 ID/路径"
        raise WikiError(f"{name!r}：{detail}")
    return matches[0]


def create_topic(
    wiki: Wiki,
    slug: str,
    title: str,
    summary: str = "",
    aliases: list[str] | None = None,
    today: date | None = None,
    *,
    generated_by: str | None = None,
) -> Page:
    """新建主题页（含空成员小节）；同 slug 或同文件名已存在时拒绝。

    人工新建不带 generated_by；全库关联整理确认写入时标为 wiki_organize。"""
    if not title.strip():
        raise WikiError("主题标题不能为空")
    wiki.reload_pages()
    path = wiki.page_path(slug, "topic")
    key = _name_key(slug)
    if path.exists() or any(
        _name_key(page.slug) == key or (page.path is not None and _name_key(page.path.stem) == key)
        for page in wiki.pages.values()
    ):
        raise WikiError(f"页面已存在：{slug}")
    day = today or date.today()
    meta = new_meta(title.strip(), "topic", day, summary=summary.strip(), aliases=aliases)
    meta["knowledge_status"] = "curated"
    if generated_by:
        meta["generated_by"] = generated_by
    body = (
        f"# {title.strip()}\n\n{MEMBERS_HEADING}\n\n{MEMBERS_START}\n{MEMBERS_END}\n"
    )
    page = Page(slug, meta, body)
    wiki.save_page(page)
    rebuild_derived(wiki)
    wiki.append_log(day, "topic", title.strip(), [f"新建主题 [[{slug}]]"])
    return wiki.pages[slug]


def set_topics(
    wiki: Wiki, name: str, topic_names: list[str], today: date | None = None,
) -> list[str]:
    """覆盖页面的主题归属（空列表表示移除）；任一校验失败都不落盘。返回主题页 slug。"""
    wiki.reload_pages()
    page = _unique_page(wiki, name)
    if page.is_trashed:
        raise WikiError("知识页已回收，请先恢复")
    if page.type == "topic" and topic_names:
        raise WikiError("主题页不能归属其他主题（主题暂不嵌套）")
    topics: dict[str, Page] = {}
    for topic_name in topic_names:
        topic = _unique_page(wiki, topic_name)
        if topic.type != "topic":
            raise WikiError(f"{topic_name!r} 不是主题页")
        if not topic.is_visible:
            raise WikiError(f"主题页《{topic.title}》已回收或不可见")
        topics.setdefault(topic.slug, topic)
    if page.path is None or not wiki._is_page_path(page.path):
        raise WikiError("知识页尚未保存或路径已变化")
    expected = hashlib.sha256(page.path.read_bytes()).hexdigest()
    value = [f"[[{slug}]]" for slug in topics]
    if page.meta.get("topics", []) != value:
        if value:
            page.meta["topics"] = value
        else:
            page.meta.pop("topics", None)
        wiki.save_metadata(page, expected_hash=expected)
    rebuild_derived(wiki)
    day = today or date.today()
    detail = "、".join(f"[[{slug}]]" for slug in topics) or "无"
    wiki.append_log(day, "topic", page.title, [f"主题归属：{detail}"])
    return list(topics)


def unread_related(wiki: Wiki, title: str, summary: str | None = None, limit: int = 3) -> dict:
    """未读材料与已有知识的字面相关性：标题 + 摘要（没有摘要只用标题）做名称匹配。

    不调用模型、不代表语义理解或阅读顺序。返回最多 limit 个可见知识页（不含主题页）
    及它们所属的主题。
    """
    text = " ".join(part for part in (title, summary or "") if part)
    pages = [
        page for page in wiki.mentioned_in(text, len(wiki.pages)) if page.type != "topic"
    ][:limit]
    topics: dict[str, Page] = {}
    for page in pages:
        for topic in page_topics(wiki, page):
            if not relation_blocked(wiki, page, topic):
                topics.setdefault(topic.slug, topic)
    return {
        "pages": [{"slug": page.slug, "title": page.title} for page in pages],
        "topics": [{"slug": topic.slug, "title": topic.title} for topic in topics.values()],
    }
