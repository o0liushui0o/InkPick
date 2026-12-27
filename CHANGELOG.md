# Changelog

## [1.7.0] - 2026-12-27

### Added

- **重复照片与连拍去重**：扫描时为照片计算 SHA-256、dHash 感知哈希、清晰度和拍摄时间（EXIF 优先，缺失时用文件 mtime）。升级后对相册执行一次扫描/增量分析即可补齐旧照片所需字段。
- **完全相同文件**：同一 SHA-256 只保留一条主记录参与分析，其他记录标记为 `status=duplicate` 并记录 `duplicate_of`；重复副本不进行分析、不进入人脸识别、不进入电子相框候选池。
- **连拍相似组**：拍摄时间相差 ≤3 秒且 dHash 汉明距离 ≤10 bit 的照片归为一个连拍组；所有组员仍参与分析，但电子相框选片每组只取一张代表。
- **连拍代表选择**：按 `beauty_score` → 清晰度 → `memory_score` → `face_count` 排序，尽量选择视觉最佳的一张；同组其余照片保留在图库，但不会作为相框候选。
- 图库新增“去重状态”筛选（正常 / 连拍组 / 重复副本）和“重复副本”状态筛选；照片卡片/详情显示重复副本与连拍组标识。
- 新增 `scripts/make_dedupe_images.py` 端到端测试夹具生成器（完全重复 + 3 张同时间连拍）。

### Changed

- `photos` 增加 `content_hash`、`perceptual_hash`、`sharpness`、`capture_ts`、`duplicate_of`、`burst_group` 字段及索引；旧库启动时自动补列。
- 任务分析目标、人脸识别候选与电子相框候选都会排除完全重复副本。
- 端到端测试扩展到 217 项，新增完全重复不分析、连拍分组、图库去重筛选、重复副本状态过滤、人脸任务总数排除重复等校验；`inkframe_selftest.py` 增加到 35 项，新增扫描签名与连拍代表选择校验。
- 版本号升至 1.7.0。

### Notes

- 连拍/完全重复去重当前只做自动分组与自动选代表，尚未提供“解除连拍组”或“手动指定组员”的界面按钮。
- 现有照片的 SHA-256/dHash/清晰度/拍摄时间需要由下一次相册扫描补齐；在补齐前，旧照片不会参与新的去重分组。
- 截图仍默认按路径/文件名包含 `screenshot` 在扫描阶段跳过；未增加内容级截图识别。

## [1.6.0] - 2026-12-27

### Added

- **电子相框展示去重**：自动补齐/每日选片选中的照片标记为“已展示”（`photos.frame_displayed` / `frame_displayed_at`）；后续选片优先只用未展示照片，未展示候选耗尽后才允许回退已展示照片；手动“重新选片”生成的新照片保持未展示。图库新增“相框展示”筛选与角标，照片详情显示已展示/未展示。
- **人物关系注入分析提示词**：分析照片时，除已识别人物姓名/标签外，还会附上该照片相关的人物关系（方向、备注以及未出现在本照片中的关联人物），供视觉模型参考。
- **全类型任务队列**：任务与调度页的任务队列同时展示人脸识别、分析任务和电子相框选片；每类任务显示任务总量、已完成、失败数和进度条，并随后台任务轮询更新。`/api/faces/status` 增加 `progress`，电子相框状态增加 `total/completed/failed/percent`。
- **模型渠道可用时段**：每个模型渠道可设置多条“星期 + 时间”规则（如 `1-5 18:00-09:00`、`6-7 00:00-24:00`），支持跨午夜与 `24:00`，留空为全天可用。新增 `GET /api/ai/availability`；自动分析/每日选片只使用当前可用渠道，无可用渠道时明确失败并等待下次调度；手动开始分析、单张/相册分析、电子相框补齐与重新选片会在非可用时段弹出费用/时段确认，确认后通过 `allow_outside_window` 继续并写入任务日志。

### Changed

- 应用日志与任务日志改为**最新事件在上**（多行堆栈仍保持组内顺序），方便直接查看最新日志。
- 不再创建或检查“今日留白”文件；每日任务只维护 `YYYY-MM-DD.bin` 日期文件，不再对留白文件做存在性检查。
- 旧数据库自动增加 `channels.availability`、`photos.frame_displayed`、`photos.frame_displayed_at` 列及索引。
- 端到端测试扩展到 207 项，新增已展示/重新选片状态、人物关系、AI 时段校验与手动覆盖、任务进度、日志倒序等校验；`inkframe_selftest.py` 增加 AI 可用时段解析（含跨午夜、周末全天）校验。
- 版本号升至 1.6.0。

### Notes

- 手动“重新选片”按需求保持“未展示”：它仍优先从未展示照片中选，但不会把新选中照片标记为已展示；自动补齐/每日选片会标记。
- AI 可用时段以容器本地时间（`Asia/Shanghai`）判断；手动确认只对当次任务有效，任务会使用全部启用渠道执行。自动任务无可用渠道时会失败，等待下一次调度；如需在某时段内补跑，可在确认后手动开始。
- 示例规则：周一至周五 `18:00-09:00`（跨午夜到次日）、周六至周日 `00:00-24:00`；对应文本为 `1-5 18:00-09:00` 与 `6-7 00:00-24:00`。

## [1.5.0] - 2026-12-27

### Added

- 新增“电子相框”页面与后台服务：面向 Waveshare 7.3 英寸 6 色 E Ink Spectra 6（480×800）选片、预览和输出 `.bin`。
- 复刻 InkTime 的“历史上的今天”选片规则：可配置记忆分阈值（默认 70，严格大于）、按目标日期的月日回溯最多 365 天、候选不足 5 张时用同月日高分照片补齐、5 张候选随机选 1 张、全局回忆分兜底。
- 裁剪与质检：照片区域按 InkTime 方案铺满裁剪为 480×700，底部 100px 保留文案/拍摄日期/地点；将原图与裁剪图拼图后发给已启用的视觉模型检查，只有人物半张脸、主体被严重裁掉等大问题才退回；首次退回时按 AI 给出的归一化裁剪框重裁并二次校验，二次仍有大问题则放弃该照片，继续从剩余合格照片补选。
- 6 色处理链路：实测 Waveshare 7.3" Spectra 6 调色板 + OKLab 匹配 + Burkes 初始误差扩散 + DBS 精修，按 Waveshare E6 4bpp 输出 192,000 字节 `.bin`（黑/白/黄/红/蓝/绿 = 0/1/2/3/5/6）；文字和留白保持纯色。
- 坚果云 WebDAV：设置中新增 WebDAV 地址、账号、应用密码、数据目录；密码只保存在数据库，接口不回显；每日 0 点（Asia/Shanghai）删除今天之前的日期文件（不删 `今日留白.bin`），检查今天起未来 30 天，缺失日期自动选片、生成并上传 `<YYYY-MM-DD>.bin`。
- 控制台电子相框页：设置表单、完整状态、未来 30 天卡片和最终抖动预览；每个日期有“重新选片”按钮，重新选片会替换坚果云对应文件。
- 新增 `GET /api/inkframe/status`、`POST /api/inkframe/run`、`POST /api/inkframe/reselect`、`GET /api/inkframe/preview/<date>.png`、`GET /api/inkframe/bin/<filename>.bin`。
- 新增 `frame_outputs`、`frame_state` 表，保存每天选片/裁剪/AI 校验结果、预览与上传状态；`frame_outputs.photo_id` 在照片删除后置空，历史预览保留。
- 新增 `scripts/inkframe_selftest.py`（选片规则、阈值、回溯、兜底、裁剪框、4bpp 编解码、抖动/DBS、AI 重裁与放弃逻辑）和 `scripts/mock_webdav.py`（端到端测试用 WebDAV 服务）。

### Changed

- 端到端测试扩展到 186 项，新增 WebDAV 密码掩码/空密码保留、概览接口不泄露密码、30 天生成、上传字节数、过期清理、`今日留白.bin` 保留、重新选片替换云端、自动调度、旧库迁移后相框表仍可用等校验。
- Dockerfile 增加 `fonts-noto-cjk`（中文文案渲染）；requirements 增加 `epaper-dithering==7.1.0`。
- 版本号升至 1.5.0。

### Notes

- 首次使用需在“电子相框”页填写坚果云 WebDAV 地址、登录邮箱、应用密码和数据目录；应用密码不是账号登录密码，在坚果云“安全选项 → 第三方应用管理”生成。
- 每天 0 点的补齐窗口为今天起 30 天（含今天）；若某日期已存在字节数正确的 `.bin` 则跳过；重新选片会重新生成并覆盖该日期文件。
- 选片/裁剪/抖动在服务端计算，单张 7.3 寸屏的 DBS 通常需要数秒；完整 30 天首次生成耗时更长。选片只使用已分析完成且带拍摄日期的照片。
- `.bin` 格式按 Waveshare E6 4bpp：192,000 字节，每字节两个像素，高 4 位为前一个像素；已有 `今日留白.bin` 不会被程序删除或改写，缺失时每日检查会创建一个全白留白文件。

## [1.4.0] - 2026-12-26

### Added

- 人脸模型下载默认改用 Hugging Face 镜像加速：默认 `download_accelerator_url=https://hf-mirror.com`，可改成其他 HF 兼容镜像，留空则回退 GitHub 官方 zip；国内网络无需再直连 GitHub 下载模型。
- 加速源只下载 InsightFace 识别所需的检测+识别模型文件（`buffalo_sc`/`buffalo_s` 约 16MB、`buffalo_l` 约 191MB、`antelopev2` 约 278MB），不再下载关键点/年龄性别等未使用的模型。
- 人脸设置新增“下载模型”按钮：不需要先启用人脸识别；点击后先保存当前设置，再后台下载当前模型包，并实时显示进度、已下载/总量、下载速度、当前文件与失败原因。
- 新增 `GET /api/faces/model/status` 和 `POST /api/faces/model/download`；手动下载与自动加载共用下载状态和进度。
- 加速源清单：`buffalo_sc` 使用 `WePrompt/buffalo_sc`，`buffalo_s`/`buffalo_l` 使用 `deepghs/insightface`，`antelopev2` 使用 `Arpit-Bansal/insightface_models`（均为 Hugging Face 仓库，通过配置的镜像根地址访问）。

### Changed

- 人脸模型下载支持“加速地址 + HTTP/HTTPS 代理”同时配置；加速下载失败可在界面看到原因，已有完整模型时跳过重复下载。
- 下载时按检测+识别文件逐个校验；只有模型文件齐全才标记为已安装。
- 日志简洁模式会把模型下载失败的长错误折叠为“请检查加速地址或代理，详情请切换到调试模式”，下载来源和进度日志也做友好化显示。
- 端到端测试扩展到 160 项，新增加速地址默认值/规范化/非法拒绝、模型状态接口、手动下载启动与失败状态等校验。

### Notes

- 已实测从 `hf-mirror.com` 下载 `buffalo_sc`（约 16MB）成功，并可用下载后的模型实际加载 InsightFace、识别测试图片中的人脸；下载速度取决于用户网络/代理。
- 默认镜像 `hf-mirror.com` 为社区镜像，可自行更换；模型文件许可仍以 InsightFace 上游声明为准（预训练模型仅限非商业研究用途）。

## [1.3.0] - 2026-12-26

### Added

- “打分与文案”页改为紧凑摘要卡片：打分提示词、一句话文案提示词和分析参数不再常驻展开，点击“编辑”分别在弹窗中修改；弹窗内保留字符计数、“填入内置默认”和保存。
- 人脸识别设置新增“模型下载代理（可选）”：支持 HTTP/HTTPS（可写 `host:port`，自动补 `http://`），在首次下载 InsightFace 模型包时使用；代理只作用于模型下载，不影响 AI 接口请求。模型下载改为应用自带的代理感知下载器，先下载并校验解压到 `/data/models/insightface/models/<pack>`，再交给 InsightFace 加载。
- 日志页新增“简洁模式 / 调试模式”开关：默认简洁模式展示中文运行事件并隐藏堆栈；打开调试模式可查看原始日志和完整错误堆栈。开关偏好保存在浏览器本地，首次访问默认简洁模式。

### Changed

- `GET /api/logs` 新增 `mode` 参数（默认 `simple`，`mode=debug` 返回原始行）；`/api/logs/download` 仍下载原始日志。
- 日志简洁模式会翻译常见后台事件（启动、数据库、人脸模型下载/识别、任务队列、接口错误等），并把任务日志格式化为“任务 #N：…”。
- 版本号升至 1.3.0；端到端测试扩展到 151 项，新增模型下载代理设置校验（规范化、拒绝非法协议、清空）与日志简单/调试模式校验。

### Notes

- 模型下载代理仅用于模型 zip 下载。Docker 容器访问宿主机代理通常填 `http://host.docker.internal:7890`，端口按本机代理修改；本机已有模型目录时不会重复下载。
- 代理地址可包含认证信息；它会保存在 `settings.face` 中（如需保密请自行保护控制台与数据库访问）。日志中只记录脱敏后的代理主机名。

## [1.2.1] - 2026-12-26

### Fixed

- 修复从旧版本（含 1.1.0 及更早）升级到 1.2.0 时启动失败的问题：`CREATE INDEX idx_photos_face_status` 原本写在 `ALTER TABLE photos ADD COLUMN face_status` 之前，旧 `photos` 表没有该列会导致 `column "face_status" does not exist`，进而让 scheduler、FaceManager 和 API 全部报错。
- 现在先补 `photos` 的人脸列，再创建 `idx_photos_face_status` 索引；旧数据库第一次启动会自动补列、创建 `persons` / `faces` / `person_relations` 表和索引，并恢复 `face` 默认设置，不需要手动 SQL 或删除数据卷。
- e2e 新增旧版结构迁移验证：删除 1.2 新增的列/表和 face 设置后重启应用，验证自动迁移与 API 恢复；测试总数从 137 增至 145。

## [1.2.0] - 2026-12-26

### Added

- 可选本地人脸识别（默认关闭）：使用 InsightFace + ONNX Runtime 在本机 CPU 推理；模型包可选 buffalo_sc（极轻量）、buffalo_s、buffalo_l（默认均衡）、antelopev2（高精度）；模型不随镜像发布，首次启用下载到 `/data/models/insightface`。
- 人脸后台线程 `FaceManager`：单线程低资源处理新增/变更照片；照片新增 `face_status`、`face_attempts`、`face_error`、`face_count`、`face_recognized_at` 标识；识别结果写入 `faces` 表。
- 资源保护：按整机 CPU、内存占用和最少可用内存自动暂停人脸识别，恢复后继续；阈值、暂停重试间隔、线程数、模型检测尺寸等均可配置。
- 新表 `persons`、`faces`、`person_relations`：人物姓名/标签/备注/封面、人脸 embedding/缩略图、人物关系。
- 人脸管理页：人物卡片与详情、未分组人脸、自动聚合、合并为新人物、指定到人物、重新匹配、重新识别人脸（失败/全部）、写标签、添加/删除人物关系、合并人物、移出人脸、设封面。
- 分析集成：“仅对已人脸识别的照片打分”开关；开启后分析任务等待该照片人脸识别完成；识别到的姓名、标签会注入打分 user 提示词（不注入一句话文案）。
- 图库人脸状态筛选与照片详情人脸区；新增 `/api/faces/status`、`/api/persons`、`/api/faces/*` 等 API。
- 导航按“照片与人物 / AI 分析 / 系统”分组，新增“人脸管理”入口，并为后续“输出（选片/墨水屏）”预留分组位置。
- 端到端测试扩展到 137 项，覆盖人脸识别、聚合、标签/关系、合并、资源暂停/恢复、等待人脸识别与分析上下文注入。

### Changed

- `PUT /api/settings/<section>` 改为以当前设置为基准做局部更新，避免只提交部分字段时把同分区其它设置重置为默认值。
- 相册扫描发现文件变更/删除时同步重置或清理人脸数据；删除照片时清理人脸缩略图。
- 分析任务支持“跳过”计数（人脸失败达到上限等不阻塞其他照片）。
- Docker 镜像安装 InsightFace 2.2 及依赖；增加 OpenCV 需要的系统库。
- `.env.example` / compose 增加测试用 `INKPICK_FACE_MOCK`（正式部署默认 0）。

### Notes

- InsightFace 代码为 MIT；其预训练模型按上游声明仅限非商业研究用途，商业使用需向 InsightFace 取得授权。InkPick 不随镜像分发模型，致谢与限制见 [NOTICE.md](NOTICE.md)。
- 小孩跨年龄识别准确率受模型训练数据限制；可用多张样本人脸、调低阈值、自动聚合/手动合并或尝试 antelopev2。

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
