# Changelog

## [1.1.0] - 2026-12-26

### Added

- 模型渠道页新增“服务商”下拉框：内置 DeepSeek、阿里云百炼、智谱 AI、OpenAI、月之暗面、硅基流动、OpenRouter、本地 LM Studio、本地 Ollama 与“自定义”。
- 选择内置服务商时自动填入默认 API 地址和一个默认模型（两者均可修改）；选择“自定义”时可自行填写服务商名称、API 地址和模型。
- 新增 DeepSeek 内置服务商，默认地址 `https://api.deepseek.com/chat/completions`，默认模型 `deepseek-flash`。
- 新增“额外请求体参数（`extra_body`）”高级字段，可为任意自定义渠道补充请求体字段（例如关闭思考）。
- 模型请求自动关闭思考/推理模式：DeepSeek / 智谱使用 `thinking: {"type":"disabled"}`，阿里云百炼 / 硅基流动使用 `enable_thinking: false`，OpenRouter 使用 `reasoning: {"effort":"none"}`，OpenAI 推理模型使用 `reasoning_effort: "none"`。
- `docker-compose.yml` 新增 `pull_policy: ${INKPICK_PULL_POLICY:-always}`；执行 `docker compose up -d` 会检查并拉取最新 `latest` 镜像。本地构建覆盖文件设置 `pull_policy: never`。

### Changed

- 移除大量内置模型列表，内置服务商只保留一个可修改的默认模型，避免模型升级/下线后配置过时；模型渠道页因此更简洁。
- 内置服务商默认模型改为非思考或可关闭思考的型号（如 DeepSeek `deepseek-flash`、智谱 `glm-4.5v`、本地 `qwen2.5-vl` 系列），并自动附带关闭思考参数。
- `GET /api/providers` 返回内置服务商列表；保留 `/api/presets` 作为兼容别名。
- 数据库 `channels` 表新增 `extra_body` JSONB 列（启动时自动迁移）。

### Notes

- 少数强制思考且不支持关闭的模型（例如智谱 GLM-5.3 / 5.4 系列）无法关闭思考；请使用支持关闭思考的默认型号，或在“额外请求体参数”中按服务商文档配置。
- 很旧的 compose 文件没有 `pull_policy`；此时需 `docker compose pull inkpick && docker compose up -d` 或更新 compose 文件后才会自动检查最新镜像。

## [1.0.0] - 2026-12-25

- 首个公开版本：InkTime 照片分析流程重构为独立 Docker 应用，含 Web 控制台、多相册挂载、模型渠道、提示词、任务调度、图库与 PostgreSQL。
