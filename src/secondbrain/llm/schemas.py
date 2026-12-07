"""L1 / L2 的结构化输出 schema（pydantic 校验模型输出）。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from secondbrain.llm.base import format_validation_error

ContentType = Literal["frontier", "explainer", "survey", "tutorial", "opinion"]
REFRESHER_TYPES = ("explainer", "survey", "tutorial")

Score = Annotated[float, Field(ge=0, le=10)]


class Scores(BaseModel):
    relevance: Score
    novelty: Score
    quality: Score
    refresher_value: Score


class L1Assessment(Scores):
    id: int
    content_type: ContentType
    topics: list[str] = Field(default_factory=list)
    one_line_reason: str


class L1Response(BaseModel):
    items: list[L1Assessment]


class L2Response(BaseModel):
    tldr: str
    key_points: list[str]
    why_for_you: str
    est_minutes: int = Field(ge=1, le=600)
    prerequisites: list[str] = Field(default_factory=list)
    scores: Scores


# ---------- M4：profile 修改提案 ----------




class SectionEdit(BaseModel):
    """对其他段落的修改：在某个 ## 段落末尾追加一行，或删除其中完全相同的一行。"""

    section: str
    action: Literal["append", "remove"]
    text: str
    reason: str
    evidence: list[int]


class ProfileProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = ""
    section_edits: list[SectionEdit] = Field(default_factory=list)


# ---------- M5：长内容 map-reduce ----------


class ChunkPoint(BaseModel):
    t: str | None = None  # 时间戳 mm:ss / h:mm:ss（视频）；没有则为空
    text: str


class ChunkNotes(BaseModel):
    summary: str
    points: list[ChunkPoint] = Field(default_factory=list)


class SearchTerms(BaseModel):
    """库内检索词（ADR 0034）；非字符串或空白项直接丢弃，允许为空。"""

    terms: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        if isinstance(data, dict):
            items = data.get("terms")
            items = items if isinstance(items, list) else []
            data = {**data, "terms": [
                item.strip() for item in items if isinstance(item, str) and item.strip()
            ]}
        return data


# ---------- M6：wiki ingest / lint ----------

PageType = Literal["concept", "entity", "material"]


class PageCreate(BaseModel):
    slug: str
    type: PageType
    title: str
    summary: str  # 一行摘要，写入 index.md
    aliases: list[str] = Field(default_factory=list)
    body: str  # Markdown 正文（## 小节，可含 [[slug]]）
    topics: list[str] = Field(default_factory=list)  # 归入的已有主题页 slug（追加，不新建主题）


class PageUpdate(BaseModel):
    """对已有页面的受限修改。"""

    slug: str
    action: Literal["append_section", "replace_section", "add_links", "add_aliases", "set_topics"]
    section: str | None = None  # append_section / replace_section 的小节标题
    text: str | None = None
    links: list[str] = Field(default_factory=list)  # add_links：要链接的 slug
    reasons: list[str] = Field(default_factory=list)  # add_links：可选，与 links 等长的关联依据
    aliases: list[str] = Field(default_factory=list)  # add_aliases
    topics: list[str] = Field(default_factory=list)  # set_topics：追加归入的已有主题页 slug

    @model_validator(mode="after")
    def _reasons_match_links(self):
        if self.reasons and len(self.reasons) != len(self.links):
            raise ValueError("reasons 必须与 links 等长")
        return self


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    return value


def _coerce_op(op):
    """可安全修正的偏差：类型 / 动作大小写与空白、别名 / 链接写成字符串、缺 slug 时用标题、
    缺一行摘要时留空。其余问题交给 schema 校验。"""
    if not isinstance(op, dict):
        return op
    op = dict(op)
    for key in ("type", "action"):
        if isinstance(op.get(key), str):
            op[key] = op[key].strip().lower()
    for key in ("aliases", "links", "reasons", "topics", "members", "duplicates"):
        if key in op:
            op[key] = _as_list(op[key])
    if not op.get("slug") and op.get("title"):
        op["slug"] = op["title"]
    if "title" in op and op.get("summary") is None:
        op["summary"] = ""
    return op


class WikiPlan(BaseModel):
    """ingest 的编辑计划。宽容解析（ADR 0011）：单个操作不合法时只丢弃该操作，
    原因记在 dropped 中（由 apply_plan 报告），不让整份计划作废。"""

    summary: str = ""
    creates: list[PageCreate] = Field(default_factory=list)
    updates: list[PageUpdate] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        dropped = list(_as_list(data.get("dropped")))
        if not isinstance(data.get("summary", ""), str):
            data["summary"] = str(data["summary"])
        for key, model in (("creates", PageCreate), ("updates", PageUpdate)):
            ops = data.get(key)
            if isinstance(ops, dict):
                ops = [ops]
            if ops is None:
                ops = []
            if not isinstance(ops, list):
                dropped.append(f"{key}：应为列表，已忽略")
                ops = []
            kept = []
            for i, op in enumerate(ops):
                try:
                    kept.append(model.model_validate(_coerce_op(op)))
                except ValidationError as exc:
                    dropped.append(f"{key}[{i}]：{format_validation_error(exc)}")
            data[key] = kept
        data["dropped"] = dropped
        return data


# ---------- M17：全库关联整理（ADR 0033） ----------


class OrganizeTopic(BaseModel):
    """slug 已存在表示向该主题追加成员，否则新建主题。"""

    slug: str = Field(min_length=1)
    title: str = ""
    summary: str = ""
    members: list[str] = Field(min_length=1)


class OrganizeLink(BaseModel):
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class OrganizeMerge(BaseModel):
    """疑似重复页；只展示，不执行合并。"""

    keep: str = Field(min_length=1)
    duplicates: list[str] = Field(min_length=1)
    reason: str = ""


class OrganizePlan(BaseModel):
    """宽容解析同 WikiPlan：单项不合法只丢弃该项并记入 dropped。"""

    summary: str = ""
    topics: list[OrganizeTopic] = Field(default_factory=list)
    links: list[OrganizeLink] = Field(default_factory=list)
    merges: list[OrganizeMerge] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        dropped = list(_as_list(data.get("dropped")))
        if not isinstance(data.get("summary", ""), str):
            data["summary"] = str(data["summary"])
        for key, model in (
            ("topics", OrganizeTopic), ("links", OrganizeLink), ("merges", OrganizeMerge),
        ):
            items = data.get(key)
            if isinstance(items, dict):
                items = [items]
            if items is None:
                items = []
            if not isinstance(items, list):
                dropped.append(f"{key}：应为列表，已忽略")
                items = []
            kept = []
            for i, item in enumerate(items):
                try:
                    kept.append(model.model_validate(_coerce_op(item)))
                except ValidationError as exc:
                    dropped.append(f"{key}[{i}]：{format_validation_error(exc)}")
            data[key] = kept
        data["dropped"] = dropped
        return data


def _lenient_lists(data, fields: dict[str, type[BaseModel]]):
    """各列表字段逐项校验：单项不合法只丢弃该项并记入 dropped。"""
    if not isinstance(data, dict):
        return data
    data = dict(data)
    dropped = list(_as_list(data.get("dropped")))
    for key, model in fields.items():
        items = data.get(key)
        if isinstance(items, dict):
            items = [items]
        if items is None:
            items = []
        if not isinstance(items, list):
            dropped.append(f"{key}：应为列表，已忽略")
            items = []
        kept = []
        for i, item in enumerate(items):
            try:
                kept.append(model.model_validate(_coerce_op(item)))
            except ValidationError as exc:
                dropped.append(f"{key}[{i}]：{format_validation_error(exc)}")
        data[key] = kept
    data["dropped"] = dropped
    return data


class OrganizeTopicLinks(BaseModel):
    """一个主题内成员之间缺失的直接关联；允许为空。"""

    links: list[OrganizeLink] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"links": OrganizeLink})


class OrganizeAssignment(BaseModel):
    """批次维护：一个待关联页归入哪些已有主题；topics 可为空（不归入）。"""

    page: str = Field(min_length=1)
    topics: list[str] = Field(default_factory=list)
    reason: str = ""


class OrganizeAssignments(BaseModel):
    assignments: list[OrganizeAssignment] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"assignments": OrganizeAssignment})


class OrganizeMembershipVerdict(BaseModel):
    id: str = Field(min_length=1)
    member: bool
    reason: str = ""


class OrganizeMembershipVerdicts(BaseModel):
    """逐项判定页面是否也归入另一主题（候选由代码按通过的证据桥接生成）。"""

    verdicts: list[OrganizeMembershipVerdict] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"verdicts": OrganizeMembershipVerdict})


class RelatedVerdict(BaseModel):
    id: str = Field(min_length=1)
    related: bool
    reason: str = ""


class RelatedVerdicts(BaseModel):
    """逐页判定检索候选是否与材料相关（ADR 0034）；单项不合法只丢弃该项。"""

    verdicts: list[RelatedVerdict] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"verdicts": RelatedVerdict})


class OrganizeLinkVerdict(BaseModel):
    id: str = Field(min_length=1)
    link: bool
    reason: str = ""


class OrganizeEvidenceVerdicts(BaseModel):
    """逐对判定代码按证据找出的跨主题候选是否值得建立链接。"""

    verdicts: list[OrganizeLinkVerdict] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"verdicts": OrganizeLinkVerdict})


class OrganizeReviewVerdict(BaseModel):
    id: str = Field(min_length=1)
    supported: bool
    quote: str = ""
    reason: str = ""


class OrganizeReviewVerdicts(BaseModel):
    """自动关联整理的独立复核（ADR 0037）：逐条判断正文是否支持断言，并逐字摘出依据原文。"""

    verdicts: list[OrganizeReviewVerdict] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"verdicts": OrganizeReviewVerdict})


class OrganizeVerdict(BaseModel):
    id: str = Field(min_length=1)
    duplicate: bool
    keep: str = ""
    reason: str = ""


class OrganizeDuplicates(BaseModel):
    """逐对判断代码给出的重复候选；只提示，不合并。"""

    verdicts: list[OrganizeVerdict] = Field(default_factory=list)
    dropped: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _lenient(cls, data):
        return _lenient_lists(data, {"verdicts": OrganizeVerdict})


class LintIssue(BaseModel):
    pages: list[str]
    description: str


class LintFindings(BaseModel):
    issues: list[LintIssue] = Field(default_factory=list)


# ---------- M8：深度速读与补前置（ADR 0015） ----------


class SectionToRead(BaseModel):
    name: str
    reason: str


class PrereqNeed(BaseModel):
    name: str
    why: str  # 为什么这篇需要它


class DeepSummary(BaseModel):
    problem: str  # 问题与动机
    method: list[str] = Field(default_factory=list)  # 核心方法：关键算法步骤 / 公式
    results: list[str] = Field(default_factory=list)  # 关键结果与数字
    limitations: list[str] = Field(default_factory=list)  # 局限与争议
    relation_to_known: str = ""  # 与用户已有知识的关系
    sections_to_read: list[SectionToRead] = Field(default_factory=list)
    prerequisites: list[PrereqNeed] = Field(default_factory=list)


class PrereqExplanation(BaseModel):
    name: str
    explanation: str  # 约 300–500 字，讲到"读懂这篇需要的程度"


class PrereqExplanations(BaseModel):
    items: list[PrereqExplanation] = Field(default_factory=list)


class SourceProfile(BaseModel):
    """基于有限内容样本的领域 / 内容性质建议；与获取方式、人工 tags 分开。"""

    domains: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(max_length=6)
    content_kinds: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(max_length=4)
    summary: str = Field(min_length=1, max_length=600)
    confidence: Literal["low", "medium", "high"]
