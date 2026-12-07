"""推荐运行（sb run，手动、Web 或定时任务触发）因 LLM 原因未完成时的提醒记录（ADR 0038）。

存放在数据目录下独立的小文件 `run-alert.json`，不改 brain.db 的表。记录时间、失败阶段、
原因类别与原因、没做完的阶段、后端与是否为定时任务；Web 任意页面据此显示提醒条，
重跑成功（run_once 正常完成）或用户关闭后删除。原因来自 LLM 后端的错误消息，消息本身不含密钥。
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from secondbrain import config

ALERT_FILE = "run-alert.json"
CATEGORIES = {
    "quota": "ChatGPT 套餐额度暂不可用",
    "account": "ChatGPT 账号未连接或凭据缺失",
    "limit": "达到资源上限",
    "llm": "LLM 调用失败",
}
# 按错误消息归类；消息来自 llm/chatgpt.py、llm/chatgpt_auth.py 与 ops 的固定文案。
_QUOTA = ("额度",)
_ACCOUNT = ("未连接", "凭据缺失", "选择 ChatGPT 账号", "账号或模型已变更")
_LIMIT = ("上限",)


def alert_path() -> Path:
    return config.data_dir() / ALERT_FILE


def classify(message: str) -> str:
    if any(word in message for word in _QUOTA):
        return "quota"
    if any(word in message for word in _ACCOUNT):
        return "account"
    if any(word in message for word in _LIMIT):
        return "limit"
    return "llm"


def record(*, category: str, reason: str, stage: str, unfinished: list[str], backend: str,
           scheduled: bool | None = None) -> dict:
    data = {
        "at": datetime.now(UTC).isoformat(), "category": category, "reason": reason,
        "stage": stage, "unfinished": unfinished, "backend": backend,
        "scheduled": os.environ.get("SB_SCHEDULED_RUN") == "1" if scheduled is None
        else scheduled,
    }
    path = alert_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     delete=False) as handle:
        staging = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)
    return data


def load() -> dict | None:
    """当前提醒；没有或无法读取时为 None。附 title（原因类别）与本地时间 local_at。"""
    try:
        data = json.loads(alert_path().read_text(encoding="utf-8"))
        at = datetime.fromisoformat(data["at"])
        title = CATEGORIES[data["category"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {**data, "title": title, "local_at": at.astimezone().strftime("%Y-%m-%d %H:%M")}


def clear() -> bool:
    try:
        alert_path().unlink()
    except FileNotFoundError:
        return False
    return True
