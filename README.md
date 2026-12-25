# InkPick · 墨选

把 [InkTime](https://github.com/dai-hongtao/InkTime) 的「照片分析」部分重构为独立的 Docker 应用：多相册挂载、Web 控制台、AI 模型渠道管理、打分/文案提示词在线修改、全量与增量分析任务、定时调度、图库查看与编辑、数据库连通性检测。

- 仓库：<https://github.com/o0liushui0o/InkPick>
- 应用名：**InkPick**，中文名：**墨选**
- 镜像：`ghcr.io/o0liushui0o/inkpick:latest`（本地可简称为 `inkpick:latest`），容器：`inkpick`
- 数据库：PostgreSQL 16（容器 `inkpick-db`），由 `docker-compose.yml` 一并部署
- 许可证：MIT（见 [LICENSE](LICENSE) 与 [NOTICE.md](NOTICE.md)）

> 只做照片分析，不包含 ESP32、墨水屏渲染 `.bin` 和原项目的 8765 WebUI。

---

## 功能一览

| 模块 | 能力 |
| --- | --- |
| 相册 | 挂载目录自动发现（`/albums/*`）、添加/编辑/删除、启停、递归/跳过截图/自定义扩展名、单独扫描、分析未分析/全量重分析、数量统计与进度 |
| 模型渠道 | 内置服务商下拉选择（DeepSeek、阿里云百炼、智谱、OpenAI、月之暗面、硅基流动、OpenRouter、本地 LM Studio / Ollama、自定义）：内置服务商只带默认 API 地址和一个默认模型（均可修改），自定义可自由填写服务商名称/地址/模型；自动关闭模型思考模式；优先级、启停、超时、温度、额外请求头/请求体；失败自动切换 + 冷却；单渠道“测试” |
| 打分与文案 | 原项目内置的打分提示词（system + user）与一句话文案提示词（system + user）默认原样导入，可在控制台直接编辑、恢复默认、保存；字符计数 |
| 分析参数 | 并发线程、单次上限、超时、失败冷却、图片长边缩放、JPEG 质量、主/文案温度、文案最大 tokens、启用一句话文案、失败重试、最大尝试次数 |
| 打分规则参数 | 异地加分（离开常驻地半径后加到 memory_score）、常驻地经纬度/半径、城市匹配最大距离、城市网格大小 |
| 扫描设置 | 支持扩展名、排除关键字（默认含 screenshot）、跳过截图、递归、清理已删除文件记录 |
| 任务 | 增量分析（新增/变更/重试失败）、全量分析（全部重分析）、相册分析、单张重分析；任务队列；实时进度；取消；历史记录；每张照片/渠道失败日志 |
| 调度 | 定时增量（周期分钟）、每日定时全量（HH:MM）；上次/下次时间显示；有任务运行时不会重复入队 |
| 图库 | 缩略图网格、筛选（相册/状态/最低回忆分/最低美观分/有无一句话/有无 GPS/类型/拍摄日期/分析日期/全文搜索）、排序、分页、导出 CSV；点击查看大图与全部信息（描述、一句话、理由、EXIF、原始模型返回 JSON） |
| 图库编辑 | 直接修改 caption、side_caption、reason、type、memory_score、beauty_score；单张重新分析；删除记录（不删原图） |
| 数据库与系统 | 连接状态、延迟、PostgreSQL 版本、库名、脱敏连接串、数据库大小、各表数量与占用空间；应用/Python/平台/CPU/内存/磁盘/运行时长/路径/后台调度状态；`/healthz` 健康检查 |
| 日志 | 应用日志查看与下载（5MB 轮转保留 3 份）；任务日志在任务行内查看 |
| 安全 | 可选控制台密码（`INKPICK_ADMIN_PASSWORD`）；相册路径默认限制在 `/albums` 内；所有相册只读挂载；图片仅通过已入库记录读取 |

## 目录结构

```
InkPick/
├── app.py                  # Flask 应用与控制台 API
├── analyzer.py             # 取图/EXIF/城市/模型调用/相册扫描/单张分析
├── jobs.py                 # 任务队列 + 调度器
├── db.py                   # PostgreSQL 连接、建表、设置读写
├── defaults.py             # 默认设置、提示词、内置服务商与关闭思考参数
├── config.py               # 环境变量
├── data/
│   ├── default_prompts.json    # 从原项目精确提取的提示词
│   └── world_cities_zh.csv     # 离线中文城市库（来自原项目）
├── templates/              # index.html / login.html
├── static/                 # app.css / app.js
├── scripts/
│   ├── mock_vlm.py         # 测试用 OpenAI 兼容 mock 模型
│   ├── make_test_images.py # 生成带 EXIF/GPS 的测试图
│   └── e2e_test.py         # 端到端验证脚本
├── Dockerfile
├── docker-compose.yml          # 默认拉取 GHCR 已发布镜像 + PostgreSQL
├── docker-compose.build.yml    # 本地源码构建覆盖文件
├── docker-entrypoint.sh
├── .github/workflows/docker-publish.yml   # GitHub Actions 自动构建并推送 GHCR
├── .env.example
├── LICENSE                     # MIT（含 InkTime 原版权声明）
├── NOTICE.md                   # 上游项目与 GeoNames 致谢声明
└── requirements.txt
```

---

## 快速开始

### 1. 准备目录与环境变量

```bash
cd InkPick
cp .env.example .env            # 修改 INKPICK_DB_PASSWORD（建议只用字母数字）
mkdir -p albums                 # 或使用下面“挂载多个相册”的方式
```

### 2. 启动应用 + PostgreSQL

**方式 A：直接拉取已发布镜像（推荐，无需本地构建）**

```bash
docker compose up -d
```

默认使用 GitHub Container Registry 上的镜像 `ghcr.io/o0liushui0o/inkpick:latest`（由 GitHub Actions 在本仓库每次推送 `main` / `v*` 标签时自动构建并发布）。首次启动会拉取 `postgres:16-alpine` 和应用镜像，等待数据库健康后启动应用（入口脚本会等数据库就绪）。

也可以单独拉取镜像：

```bash
docker pull ghcr.io/o0liushui0o/inkpick:latest
```

**方式 B：从源码本地构建镜像（修改代码后）**

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

本地构建使用清华 PyPI 镜像和阿里云 Debian 镜像（见 `Dockerfile`），构建产物同样标记为 `ghcr.io/o0liushui0o/inkpick:latest`。

打开控制台：<http://localhost:8765>

健康检查：

```bash
curl http://localhost:8765/healthz
# {"app":"InkPick","db":"connected","status":"ok","version":"1.1.0"}
```

停止 / 删除（**`-v` 会删除数据库与缩略图数据**）：

```bash
docker compose down
docker compose down -v
```

> 镜像：`ghcr.io/o0liushui0o/inkpick:latest`（本地别名 `inkpick:latest`）；应用容器：`inkpick`；数据库容器：`inkpick-db`；网络：`inkpick-net`。
> GHCR 镜像第一次发布后可匿名 `docker pull`；如果包被设为私有，请先在仓库的 Packages 页面把 `inkpick` 包可见性改为 Public（或 `docker login ghcr.io` 后拉取）。
> 首次构建使用清华 PyPI 镜像和阿里云 Debian 镜像；如网络环境不同可修改 `Dockerfile` 里的 `PIP_INDEX_URL` 与 apt 源。

### 3. 挂载多个相册目录

应用只扫描容器内 `/albums` 下的目录。两种方式：

**方式 A（推荐）：** 在 `docker-compose.yml` 的 `inkpick.volumes` 里追加多行只读挂载：

```yaml
    volumes:
      - ./albums:/albums:ro
      - /mnt/nas/family:/albums/family:ro
      - /mnt/nas/travel:/albums/travel:ro
      - D:/Photos/2024:/albums/2024:ro      # Windows Docker Desktop 也可用盘符路径
      - inkpick-data:/data
```

然后 `docker compose up -d`，在控制台 **相册** 页的“挂载发现”里点“添加相册”即可（也可以手动填写容器路径 `/albums/family`）。

**方式 B：** 把相册直接放在项目下的 `./albums/xxx` 目录（已映射到 `/albums/xxx`）。

> 应用不会修改相册目录；建议一律 `:ro`。路径必须位于 `/albums` 内（除非设置 `INKPICK_ALLOW_ANY_ALBUM_PATH=1`）。

### 4. 更新到新版本

镜像标签：

- `latest`：每次推送到 `main` 自动更新；
- 版本标签：`1.1.0`、`1.1` 等（推送 `v1.1.0` 标签时生成）。

`docker-compose.yml` 已设置 `pull_policy: always`，因此（使用本仓库最新 compose 文件时）执行 `docker compose up -d` 会先检查并拉取最新的 `latest` 镜像；如果手里的 compose 是旧版本（没有 `pull_policy`），请用下面的命令或同步更新 compose：

```bash
docker compose pull inkpick
docker compose up -d
# 或者直接：
docker compose up -d --pull always
```

固定某个版本（不随 latest 变化）：

```bash
INKPICK_IMAGE=ghcr.io/o0liushui0o/inkpick:1.1.0 docker compose up -d
```

更新日志见 [CHANGELOG.md](CHANGELOG.md)。注意：更新镜像不会更新 `docker-compose.yml` 本身；如果新版本增加了 compose 配置项，请同步更新 compose 文件。

---

## 控制台页面

### 概览
- 统计卡片：相册数、照片总数、已分析、待分析、失败、已写一句话文案、有 GPS 数量
- 一键“增量分析”“全量重分析”（全量会二次确认）
- 当前运行/排队任务（进度、成功/失败、当前文件、取消）
- 自动化计划摘要、最近任务、数据库状态

### 相册
- “挂载发现”自动列出 `/albums` 下的一级子目录、估算图片数、一键添加
- 添加相册表单：名称、容器内路径、递归、跳过截图、备注
- 已配置相册：启停、扫描（同步文件清单到数据库）、分析未分析、全量重分析、编辑（名称/启停/递归/跳过截图/扩展名/备注）、删除（同时删除其照片记录）
- 每个相册显示总数 / 已分析 / 待分析 / 失败、上次扫描时间与进度条

### 模型渠道
- 渠道列表：显示名称、服务商、模型、API 地址、Key 掩码、超时、温度、优先级、启停状态
- 操作：启用/停用、测试（发送一张 48×48 测试图，返回模型回复与延迟）、编辑、删除
- **添加模型渠道**：点击后选择“服务商”下拉框（DeepSeek、阿里云百炼、智谱 AI、OpenAI、月之暗面、硅基流动、OpenRouter、本地 LM Studio、本地 Ollama 或“自定义”）；内置服务商会自动填入默认 API 地址和一个默认模型，**两者都可以修改**；选择“自定义”时可自己填写服务商名称、API 地址和模型
- 其余字段：API Key（编辑时留空保持、可勾选清除）、优先级、启用；高级设置折叠区包含显示名称（可选，留空自动生成）、超时、主分析温度、文案温度、额外请求头 JSON、额外请求体参数 JSON、备注
- 内置服务商的默认地址与默认模型（只保留一组默认值，避免模型更新/下线后配置过时；都可以在控制台直接改）：
  - DeepSeek：`https://api.deepseek.com/chat/completions` · 默认模型 `deepseek-flash`
  - 阿里云百炼 · DashScope：`https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` · 默认模型 `qwen3-vl-plus`
  - 智谱 AI · BigModel：`https://open.bigmodel.cn/api/paas/v4/chat/completions` · 默认模型 `glm-4.5v`
  - OpenAI：`https://api.openai.com/v1/chat/completions` · 默认模型 `gpt-4o`
  - 月之暗面 · Moonshot：`https://api.moonshot.cn/v1/chat/completions` · 默认模型 `moonshot-v1-8k-vision-preview`
  - 硅基流动 · SiliconFlow：`https://api.siliconflow.cn/v1/chat/completions` · 默认模型 `Qwen/Qwen2.5-VL-72B-Instruct`
  - OpenRouter：`https://openrouter.ai/api/v1/chat/completions` · 默认模型 `qwen/qwen2.5-vl-72b-instruct`
  - 本地 LM Studio：`http://host.docker.internal:1234/v1/chat/completions` · 默认模型 `qwen2.5-vl-7b-instruct`
  - 本地 Ollama：`http://host.docker.internal:11434/v1/chat/completions` · 默认模型 `qwen2.5vl:7b`

> API 地址可填到 `/v1` 或完整 `/v1/chat/completions`，程序会自动补全；必须兼容 OpenAI `chat/completions` 且支持图片 `image_url`（data URL）。
> 多个启用渠道按优先级从小到大调用；HTTP 错误、网络错误、返回不是有效 JSON 都会切换到下一个渠道，失败渠道进入冷却（默认 300 秒）；并发时优先使用空闲渠道。
> 测试图片请求只发一张小图，不会影响分析数据。

**思考模式**：InkPick 不使用思考/推理模式。每次模型请求会自动附带对应服务商的关闭思考字段：

- DeepSeek、智谱 AI：`thinking: {"type": "disabled"}`
- 阿里云百炼、硅基流动：`enable_thinking: false`
- OpenRouter：`reasoning: {"effort": "none"}`
- OpenAI：默认模型 `gpt-4o` 本身不思考；若手动改成推理模型（`o*` / `gpt-5*` 等）会自动附带 `reasoning_effort: "none"`
- 其他服务商/手动选择的强制思考模型：可在渠道“高级设置 → 额外请求体参数（JSON）”中补充关闭思考的字段（例如 `{"thinking":{"type":"disabled"}}`，以该服务商文档为准）

少数模型强制开启思考且不支持关闭（例如智谱 GLM-5.3/5.4 系列），使用这些模型时应换用支持关闭思考的型号；本应用的默认模型均选用非思考或可关闭思考的模型。

### 打分与文案
- **打分标准提示词**：`scoring_system`（要求模型输出 JSON：`caption` / `type` / `memory_score` / `beauty_score` / `reason`）与 `scoring_user`；内置内容与原项目 `call_vlm()` 完全一致
- **一句话文案标准提示词**：`side_system` 与 `side_user`；内置内容与原项目 `generate_side_caption()` 完全一致
- **分析参数**：并发、单次上限、超时、冷却、缩放长边、JPEG 质量、温度、文案 tokens、启用文案、失败重试、最大尝试次数
- **打分规则参数**：异地加分、常驻地、半径、城市匹配距离与网格
- **扫描设置**：扩展名、排除关键字、跳过截图、递归、清理已删除记录
- 每个区块支持“保存”；提示词支持“填入内置默认”；所有数值有服务端范围校验

### 任务与调度
- 开始分析：增量/全量、选择相册（默认勾选启用相册，不勾选则处理全部启用相册）、可选并发与本次上限覆盖
- 任务队列：实时进度条、成功/失败/跳过、当前文件、取消按钮
- 自动化调度：定时增量（启用 + 周期分钟）、每日全量（启用 + HH:MM）；保存；立即执行增量
- 历史任务表：状态、进度、结果、开始/结束时间；每行“日志”弹窗（实时刷新）
- 说明：分析任务开始时会对所选/全部启用相册做一次扫描同步：
  - 新文件：新增为 `pending`
  - 文件大小或 mtime 变化：重置为 `pending`（重新分析）
  - 磁盘上已删除的文件：删除数据库记录（相册目录存在且扫描到至少一张图片时才会清理，防止挂载异常误删）
  - 增量任务处理 `pending` 与可重试的 `failed`（受 `retry_failed` / `max_attempts` 控制）；全量处理全部照片
  - 每张照片成功后立即写库；中途失败的照片保持 `failed`，不会阻塞其他照片

### 照片图库
- 筛选：相册、状态、最低回忆分、最低美观分、有无一句话文案、有无 GPS、类型、拍摄日期范围、分析日期范围、全文搜索
- 排序：最近分析、回忆分/美观分升降序、拍摄日期升降序、文件名
- 网格：缩略图（按需生成并缓存到 `/data/thumbnails`）、回忆分/美观分角标、一句话文案、描述摘要、相册/文件名/城市
- 点击打开详情：原图、可编辑文字与分数、EXIF 摘要、EXIF 原始 JSON、模型原始 JSON；按钮：保存修改、重新分析、删除记录
- 导出当前筛选结果为 CSV（UTF-8 BOM，Excel 可直接打开）
- 手工修改不会触发重新分析；重新分析会覆盖文字/分数并清除 `edited_at`

### 数据库与系统
- 数据库连接状态、响应延迟、PostgreSQL 版本、库名、数据库大小、脱敏连接串
- 各表数量：相册、照片（已分析/待分析/失败）、渠道（启用/总数）、任务、任务日志、设置
- 数据表与占用空间
- 系统：应用版本、Python、平台、主机名、CPU、内存、`/data` 与相册盘剩余空间、运行时长、目录与日志路径
- “重新检测”按钮

### 日志
- 应用日志尾部（默认 300 行），刷新与下载
- 任务日志见“概览/任务与调度”的任务行弹窗

---

## 分析流程（与 InkTime 保持一致）

对每张待分析照片：

1. **读图并预处理**（`analyzer.encode_image_to_b64`）
   - PIL 打开（支持 HEIC/HEIF，经 `pillow-heif`）
   - 按 EXIF 方向旋转
   - RGBA/LA 透明图白底合成，其他模式转 RGB
   - 长边超过 `vlm_max_long_edge`（默认 2560）等比缩小
   - 重新编码为 JPEG（默认 quality 92）→ base64 data URL
2. **读取 EXIF**（`analyzer.read_exif`）
   - 宽高、方向、DateTimeOriginal、相机厂商/型号、ISO、曝光时间、光圈、焦距
   - GPS：Pillow GPS IFD（度分秒转十进制度，S/W 取负）→ 缺失时 `exiftool -n -json` 兜底
   - 解析出 `exif_date`（YYYY-MM-DD）用于图库筛选
3. **第 1 次 VLM 调用（打分与描述）**
   - 使用可编辑的 `prompts.scoring_system` / `prompts.scoring_user`
   - `temperature` 来自渠道或设置，`stream=false`
   - 解析 `choices[0].message.content`，容错去除 Markdown 代码围栏后 JSON 解析；解析失败按渠道失败处理并切换
   - 取 `caption` / `type` / `memory_score` / `beauty_score` / `reason`；分数限制在 0–100
4. **第 2 次 VLM 调用（一句话文案）**（可关闭）
   - 使用 `prompts.side_system` / `prompts.side_user`
   - `max_tokens` 默认 64，失败只让 `side_caption` 为空，不影响打分入库
5. **后处理**
   - 有 GPS：离线城市库 `data/world_cities_zh.csv` 找最近城市（网格索引、距离阈值）
   - GPS 距常驻地超过 `home_radius_km`：`memory_score += travel_bonus`（封顶 100）
6. **写入 `photos` 表**（PostgreSQL，每张成功即提交），失败更新 `status='failed'`、`attempts+1`、`error`

与原项目差异：数据库改为 PostgreSQL；可挂载多个相册；支持任务队列/取消/进度/调度；记录每个任务的日志；图片元数据保留原始 JSON 字段；增加了站点级筛选/编辑/导出；`used_at` 等 ESP32 相关字段不再需要。

## 数据保存

### 表结构（节选）

- `settings(key, value jsonb, updated_at)`：分区配置（analysis / scoring / scan / schedule / prompts / general）
- `channels`：模型渠道（name、provider、base_url、api_key、model_name、priority、enabled、timeout_sec、temperature_main、temperature_side、extra_headers、extra_body、note）
- `albums`：相册（name、path、enabled、recursive、skip_screenshots、extensions、last_scan_at、last_scan_found）
- `photos`：每张照片（album_id、path 唯一、filename、file_size、file_mtime、status、attempts、error、caption、type、memory_score、beauty_score、reason、side_caption、width/height/orientation、exif_json、raw_json、exif_datetime、exif_date、exif_make/model/iso/exposure_time/f_number/focal_length、exif_gps_lat/lon/alt、exif_city、model_used、side_model_used、cost_seconds、analyzed_at、edited_at）
- `jobs`：分析任务（kind、album_ids、options、status、total、processed、succeeded、failed、skipped、current_path、message、error、cancel_requested、时间）
- `job_logs`：任务日志（job_id、ts、level、message）
- `photos` 的唯一键是 `(album_id, path)`；删除相册会级联删除该相册的照片记录。

### 持久化卷

- `inkpick-pgdata`: PostgreSQL 数据（`docker-compose down` 不删除；`down -v` 才会删除）
- `inkpick-data`: 缩略图缓存、日志、会话密钥

备份数据库：

```bash
docker exec inkpick-db pg_dump -U inkpick inkpick > inkpick-backup.sql
# 恢复
cat inkpick-backup.sql | docker exec -i inkpick-db psql -U inkpick inkpick
```

导出分析结果为 CSV：图库页“导出当前筛选为 CSV”，或直接请求：

```bash
curl -o photos.csv 'http://localhost:8765/api/photos/export?album_id=1&has_side=yes'
```

---

## API（方便脚本化调用）

所有 `/api/*` 返回 JSON（除导出与图片）。设置 `INKPICK_ADMIN_PASSWORD` 后 API 需要登录会话，脚本可先 `POST /login` 保存 cookie（或直接调用时先登录）。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查（含 DB 连通性，200/503） |
| GET | `/api/overview` | 概览统计、任务、数据库状态、调度 |
| GET | `/api/settings`、`/api/defaults` | 当前设置 / 内置默认与内置服务商 |
| PUT | `/api/settings/<section>` | 保存 analysis / scoring / scan / schedule / prompts / general |
| POST | `/api/settings/<section>/reset` | 重置某分区为默认 |
| GET/POST | `/api/channels` | 渠道列表 / 新建（`api_key` 不回显） |
| PUT/DELETE | `/api/channels/<id>` | 修改 / 删除（留空 `api_key` 保持原值，`clear_api_key:true` 清空） |
| POST | `/api/channels/<id>/test` | 测试渠道（返回 ok、latency_ms、reply、error） |
| GET | `/api/providers`（兼容 `/api/presets`） | 内置服务商列表（默认 API 地址 + 一个默认模型） |
| GET/POST | `/api/albums` | 相册列表 + 挂载发现 / 新建相册 |
| PATCH/DELETE | `/api/albums/<id>` | 修改 / 删除（级联删记录） |
| POST | `/api/albums/<id>/scan` | 仅扫描同步（不调模型） |
| POST | `/api/albums/<id>/analyze` | `{"mode":"pending"|"full"}` 发起相册分析 |
| GET/POST | `/api/jobs` | 任务列表 / 创建（`{"kind":"full"|"incremental"|"album","album_ids":[...],"options":{"concurrency":..,"batch_limit":..}}`） |
| GET | `/api/jobs/<id>` | 任务详情 + 日志 |
| POST | `/api/jobs/<id>/cancel` | 取消任务（排队中立即取消，运行中等待当前照片完成） |
| GET | `/api/photos` | 图库查询（分页、筛选、排序，参数同上） |
| GET | `/api/photos/<id>` | 照片详情（含 EXIF/原始 JSON） |
| PATCH | `/api/photos/<id>` | 修改文字/分数 |
| DELETE | `/api/photos/<id>` | 删除记录（不删除文件） |
| POST | `/api/photos/<id>/analyze` | 单张重新分析任务 |
| GET | `/api/photos/<id>/image` | 原图（inline） |
| GET | `/api/photos/<id>/thumbnail?w=480` | 缩略图（缓存） |
| GET | `/api/photos/export` | 导出 CSV（支持相同筛选参数） |
| GET | `/api/db/status` | 数据库连通性与统计 |
| GET | `/api/system` | 运行环境与磁盘 |
| GET | `/api/logs?lines=300` | 应用日志尾部；`/api/logs/download` 下载 |

示例：

```bash
# 添加相册
curl -X POST http://localhost:8765/api/albums \
  -H 'Content-Type: application/json' \
  -d '{"name":"家庭","path":"/albums/family"}'

# 添加一个模型渠道并启用
curl -X POST http://localhost:8765/api/channels \
  -H 'Content-Type: application/json' \
  -d '{"name":"通义千问VL","provider":"阿里云百炼","base_url":"https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions","model_name":"qwen3-vl-plus","api_key":"sk-xxx","enabled":true,"priority":10}'

# 增量分析
curl -X POST http://localhost:8765/api/jobs -H 'Content-Type: application/json' -d '{"kind":"incremental"}'

# 全量分析
curl -X POST http://localhost:8765/api/jobs -H 'Content-Type: application/json' -d '{"kind":"full"}'

# 查询任务
curl http://localhost:8765/api/jobs/1
```

---

## 配置项（环境变量）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://inkpick:inkpick@db:5432/inkpick`（compose 中由 `INKPICK_DB_PASSWORD` 拼接） | PostgreSQL 连接串 |
| `INKPICK_DATA_DIR` | `/data` | 缩略图、日志、会话密钥 |
| `INKPICK_ALBUMS_DIR` | `/albums` | 相册根目录（只读） |
| `INKPICK_ADMIN_PASSWORD` | 空 | 非空则要求登录控制台（密码即该值） |
| `INKPICK_SECRET_KEY` | 自动生成并保存到 `/data/.secret_key` | Flask session 密钥 |
| `INKPICK_ALLOW_ANY_ALBUM_PATH` | `0` | 是否允许添加 `/albums` 以外的目录 |
| `INKPICK_DISABLE_BACKGROUND` | `0`（仅在测试时设 1） | 禁用任务管理器与调度器 |
| `INKPICK_SCHEDULER_TICK_SECONDS` | `30` | 调度器检查间隔 |

`docker-compose.yml` 变量（放在 `.env`）：`INKPICK_PORT`、`INKPICK_DB_PASSWORD`、`INKPICK_ADMIN_PASSWORD`、`INKPICK_SECRET_KEY`、`INKPICK_ALLOW_ANY_ALBUM_PATH`。

安全提醒：默认不设登录密码，任何能访问 8765 端口的人都能打开控制台。暴露到公网前请设置 `INKPICK_ADMIN_PASSWORD`，并配置 HTTPS/反向代理或只允许内网访问。

## 常见问题

- **启动后相册发现为空**：确认 `docker-compose.yml` 的 volumes 已把照片挂到 `/albums/<名称>`（`docker compose config` 可检查），然后刷新“相册”页。
- **模型“测试”失败**：检查 API 地址是否包含正确路径（程序会自动补 `/v1/chat/completions`）、Key 是否有效、模型名是否支持图片输入；本地 LM Studio/Ollama 需确保监听地址允许容器访问，并已加载视觉模型。
- **本地 Ollama 在容器里访问不到**：`host.docker.internal` 已在 compose 中通过 `extra_hosts: host-gateway` 配置；若仍失败，把地址改成宿主机局域网 IP。
- **没有分析出新照片**：确认相册“启用”、路径存在、不是截图；在“任务与调度”看任务日志会记录扫描统计与过滤结果。
- **想重跑失败的照片**：把 `retry_failed` 打开（默认开）并执行增量；或执行全量；或在图库里对单张“重新分析”。
- **定时增量何时触发**：调度器每 30 秒检查一次；距上次增量完成/入队超过周期且当前没有排队/运行任务时入队。修改周期后按“上次时间 + 新周期”计算。
- **改了提示词没生效**：保存后对后续分析生效；已分析照片需要重新分析（单张/相册/全量）才会更新。
- **数据库连接不上**：先看 `docker compose ps` 的 db 健康状态与 `docker compose logs db`；控制台“数据库与系统”页会显示连接错误与延迟；`/healthz` 返回 503 表示数据库不可用。
- **相册目录被误删记录**：仅当相册目录存在且扫描到至少一张图片时才会清理“库里存在、磁盘不存在”的记录；挂载缺失时只跳过并记录警告。
- **数据库备份**：见上文 `pg_dump`；`docker compose down -v` 会删除卷，请勿误用。
- **扩展名**：支持 `jpg jpeg png bmp webp heic heif`（可在扫描设置里增删），HEIC 依赖 pillow-heif。

## 本地开发 / 验证

本地直接跑需要 Python 3.10+ 与一个 PostgreSQL：

```bash
pip install -r requirements.txt
DATABASE_URL=postgresql://inkpick:inkpick@localhost:5432/inkpick python app.py
```

端到端验证（**仅在全新部署的测试栈运行**；脚本会创建测试相册/渠道、停用其他已启用渠道、覆盖测试设置，结束时恢复提示词默认值）：

```bash
docker run -d --name inkpick-mock-vlm --network inkpick-net \
  -v "$(pwd)/scripts:/scripts:ro" python:3.12-slim python /scripts/mock_vlm.py
# 注意：容器内 /albums 是只读挂载，测试图要用一次性容器写到宿主机 ./albums
docker run --rm --entrypoint python -v "$(pwd)/albums:/out" ghcr.io/o0liushui0o/inkpick:latest \
  /app/scripts/make_test_images.py /out
python scripts/e2e_test.py --base http://localhost:8765 \
  --mock http://inkpick-mock-vlm:18080/v1/chat/completions --albums-host ./albums
```

Windows 上宿主机的 `docker` 可能由 `~/.local/bin/docker.cmd` 提供，可加 `--docker "C:\Users\<你>\.local\bin\docker.cmd"`（脚本用它停/启 `inkpick-db` 验证数据库断连检测）。

测试脚本会：添加测试相册、mock 渠道、执行增量/全量分析、验证打分/文案/EXIF/GPS 城市/异地加分、图库筛选与导出、手工编辑、重新分析、删除文件后的记录清理、渠道失败切换、定时增量与每日全量调度、数据库断连/恢复检测、页面与静态资源等。测试完成后删除测试卷、测试相册与 mock 容器，回到干净状态：

```bash
docker rm -f inkpick-mock-vlm
docker compose down -v
rm -rf albums/test_family albums/test_trip
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

## 开源许可与致谢

本项目以 **MIT License** 发布，详见 [LICENSE](LICENSE)；上游项目与数据来源声明见 [NOTICE.md](NOTICE.md)。

- **InkTime**（<https://github.com/dai-hongtao/InkTime>，MIT License，Copyright (c) 2025 dai-hongtao）：InkPick 的照片分析流程、打分与一句话文案提示词、默认评分参数、离线中文城市库以及部分实现思路均来自或改编自 InkTime 的照片分析部分。原版权与许可声明已保留在 `LICENSE` 与 `NOTICE.md` 中。ESP32 固件、墨水屏 `.bin` 渲染、PCB 硬件设计等未包含在本项目中。
- **GeoNames**（<https://www.geonames.org/>，© GeoNames contributors，CC BY 4.0）：`data/world_cities_zh.csv` 中的城市数据基于 GeoNames 数据制作。
- **第三方运行时组件**：Flask、requests、Pillow、pillow-heif、psycopg2、gunicorn、psutil、exiftool、PostgreSQL 等遵循各自许可证。

如果你再次分发或以本项目为基础发布新版本，请保留 `LICENSE` 与 `NOTICE.md`，并在说明中注明对 InkTime 与 GeoNames 的致谢。

## 设计说明与取舍

- **PostgreSQL 而非 SQLite**：满足“数据库也用 Docker 部署”，支持 Web 控制台并发、任务队列与多相册查询；同一套 compose 负责 `inkpick` 与 `inkpick-db` 的连接。
- **单个应用进程**（gunicorn 1 worker + 多线程）：任务管理器与调度器在应用内运行；`--workers 1` 保证不重复执行调度。若未来横向扩容，应把调度/任务拆为独立 worker。
- **模型配置存数据库**：控制台修改后立即生效（下次任务/下次调用），无需重启；`api_key` 在界面和 API 中只返回掩码。
- **提示词可编辑**：默认值从原项目 AST 提取保存于 `data/default_prompts.json`；重启后以数据库 `settings.prompts` 为准，点“填入内置默认”可恢复。
- **相册扫描与任务**：扫描在工作线程任务中进行（除手动“扫描”按钮外不阻塞页面）；照片记录用 `(album_id, path)` 唯一键；文件路径为容器内路径，请保持挂载路径稳定，否则会被视为新照片。
- **原始字段兼容**：保留 InkTime 的 `exif_json`、`raw_json` 与所有主要 EXIF 列，便于以后接回 ESP32/渲染脚本；目前不包含渲染与 ESP32 代码。
