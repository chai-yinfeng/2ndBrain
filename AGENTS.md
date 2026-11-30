# Second Brain 项目约定

## 项目与文档

Second Brain 是本地个人信源、稍后阅读与知识网络工作区。主流程是在外部阅读、登记已读，再由用户选择是否用 AI 整理进 Markdown 知识库。过滤与推荐是辅助入口。项目使用 Python 3.12、uv、Typer（`sb`）、FastAPI、Jinja2、HTMX 和 SQLite。LLM 默认使用 DeepSeek，离线开发和测试使用 `fake`。

- `README.md` 记录实际操作。`docs/design.md` 说明架构和行为边界，`docs/roadmap.md` 记录计划，`docs/progress.md` 记录交付与验收。按需阅读 `docs/decisions/` 中相关 ADR。
- `src/secondbrain/` 是应用代码，`tests/fixtures/` 存放离线夹具。文档默认用中文，保留代码标识符和原文标题。
- 修改业务行为时同步相关文档。里程碑验收后更新路线图与进度，区分已实现和已验收。偏离已接受的设计时在 `docs/decisions/` 记录取舍。新增依赖需说明理由。
- 开工前检查分支、工作区与暂存区。里程碑使用 `mN-<name>` 分支，验证后独立提交。合并前走项目的审阅流程，推送和创建 PR 依用户授权执行。

## 本地运行与验证

```sh
uv sync
uv run sb --help
uv run sb doctor
uv run sb serve
uv run pytest -q -W error::pytest.PytestUnhandledThreadExceptionWarning
uv run ruff check .
git diff --check
```

`sb serve` 默认监听 `127.0.0.1:8000`。预览和验收优先使用隔离的工作区与 `SB_LLM_BACKEND=fake`。需要网络或真实 LLM 的测试标记 `@pytest.mark.live`，默认跳过。运行浏览器验收、真实模型测试或 Obsidian 兼容性验证时，分别记录实际结果。

## 配置与数据

- `SB_DATA_DIR`、`SB_CONFIG_DIR`、`SB_ENV_FILE` 分别覆盖默认 `data/`、`config/` 与 `.env`。`settings.yaml` 深合并到 `settings.example.yaml`，字典递归合并，列表和标量替换。`SB_LLM_BACKEND` 优先于配置文件中的后端，已有环境变量优先于 `.env`。`sources.example.yaml` 是示例，没有个人 `sources.yaml` 时没有默认订阅。
- 提交配置示例。个人配置、数据库、Markdown vault、原件、笔记与 `.env` 留在个人工作区，避免打印或提交密钥。默认 `data/` 与个人持久工作区可能是两套数据。本机持久工作区的路径和启动命令见 README。
- 备份前停止写入，按 README 使用 `sb workspace backup/restore --offline`，整套校验 SQLite、vault、原件、笔记和配置，并恢复到新目录。涉及结构升级的分支先在副本上验证。
- 保持导入、已读登记、笔记和 AI 整理的行为边界。普通导入和已读登记独立于模型调用，AI 整理由用户明确授权。保留既有阅读事实、原件、个人笔记和人工知识关系。
