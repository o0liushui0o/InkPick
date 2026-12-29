# InkPick · 墨选

把 [InkTime](https://github.com/dai-hongtao/InkTime) 的「照片分析」部分重构为独立的 Docker 应用：多相册挂载、Web 控制台、AI 模型渠道管理、打分/文案提示词在线修改、全量与增量分析任务、定时调度、图库查看与编辑、可选本地人脸识别与人物管理、数据库连通性检测，以及面向 6 色墨水屏的电子相框选片与 `.bin` 输出。

- 仓库：<https://github.com/o0liushui0o/InkPick>
- 应用名：**InkPick**，中文名：**墨选**
- 镜像：`ghcr.io/o0liushui0o/inkpick:latest`（本地可简称为 `inkpick:latest`），容器：`inkpick`
- 数据库：PostgreSQL 16（容器 `inkpick-db`），由 `docker-compose.yml` 一并部署
- 许可证：MIT（见 [LICENSE](LICENSE) 与 [NOTICE.md](NOTICE.md)）

> 1.5.0 起包含与 InkTime 同规则的选片、AI 裁剪复检、6 色抖动与 `.bin` 输出；1.6.0 起增加模型可用时段、全类型任务队列、已展示照片去重、人物关系上下文与最新日志置顶；1.7.0 起增加完全重复文件与连拍相似照片去重；1.7.1 起自动/手动选中的照片都会立即标记已展示，并在启动时回填旧日期状态；1.7.2 起相册扫描分批提交、可取消并优化大图解码；1.8.0 起人脸自动聚合、小脸组折叠、相册人脸识别按钮与分析任务队列序号；1.8.1 起人脸推理线程可调（默认2）、无任务时自动释放人脸模型；1.9.0 起电子相框改用 Spectra 6 v2（Sierra + 轻 DBS）、新增扣分照片人工审核和坚果云数据库备份/恢复；1.10.0 起电子相框设置收进弹窗、未来 N 天成品默认展示，并新增选片库人工确认门槛；1.10.1 起选片库卡片在按钮上方显示一句话文案；1.10.2 起文案改为黑色背景、纯白大字并允许两行。ESP32 固件、PCB 硬件设计和原项目的 8765 WebUI 仍不包含在本项目中。

---

## 功能一览

| 模块 | 能力 |
| --- | --- |
| 相册 | 挂载目录自动发现（`/albums/*`）、添加/编辑/删除、启停、递归/跳过截图/自定义扩展名、单独扫描、分析未分析/全量重分析、数量统计与进度 |
| 模型渠道 | 内置服务商下拉选择（DeepSeek、阿里云百炼、智谱、OpenAI、月之暗面、硅基流动、OpenRouter、本地 LM Studio / Ollama、自定义）：内置服务商只带默认 API 地址和一个默认模型（均可修改），自定义可自由填写服务商名称/地址/模型；自动关闭模型思考模式；优先级、启停、超时、温度、额外请求头/请求体；**AI 可用时段（按星期/时间，多条规则，支持跨午夜与 24:00）**；失败自动切换 + 冷却；单渠道“测试” |
| 打分与文案 | 原项目内置的打分提示词（system + user）与一句话文案提示词（system + user）默认原样导入；提示词与分析参数以摘要卡片展示，点击“编辑”在弹窗中修改、填入默认、保存；字符计数 |
| 分析参数 | 并发线程、单次上限、超时、失败冷却、图片长边缩放、JPEG 质量、主/文案温度、文案最大 tokens、启用一句话文案、失败重试、最大尝试次数 |
| 打分规则参数 | 异地加分（离开常驻地半径后加到 memory_score）、常驻地经纬度/半径、城市匹配最大距离、城市网格大小 |
| 扫描设置 | 支持扩展名、排除关键字（默认含 screenshot）、跳过截图、递归、清理已删除文件记录 |
| 任务 | 增量分析（新增/变更/重试失败）、全量分析（全部重分析）、相册分析、单张重分析；任务队列汇总**分析 / 人脸识别 / 电子相框选片**全部类型，显示总量、已完成、进度条；实时进度；取消；历史记录；每张照片/渠道失败日志；**相册扫描按小批提交，扫描中的任务显示扫描批次与数量，不再用 ?/100% 表示未知总量；分析任务按当前分析队列显示任务 1、2、3（前一个完成后自动补位），人脸识别/电子相框选片是独立后台任务不占分析序号** |
| 调度 | 定时增量（周期分钟）、每日定时全量（HH:MM）；上次/下次时间显示；有任务运行时不会重复入队 |
| 图库 | 缩略图网格、筛选（相册/状态含重复副本/人脸状态/相框展示/去重状态/最低回忆分/最低美观分/有无一句话/有无 GPS/类型/拍摄日期/分析日期/全文搜索）、排序、分页、导出 CSV；照片卡片与详情显示“相框已展示”“重复副本”“连拍组”；点击查看大图与全部信息（描述、一句话、理由、EXIF、原始模型返回 JSON） |
| 图库编辑 | 直接修改 caption、side_caption、reason、type、memory_score、beauty_score；单张重新分析；删除记录（不删原图） |
| 人脸识别 | 可选开启（默认关闭）的本地 InsightFace 人脸检测/识别；后台按单张顺序处理，模型推理线程数可调（默认 2、最大 16）；无待识别照片达到空闲阈值后自动销毁模型释放内存；CPU/内存超阈值自动暂停、恢复后继续；模型默认走 HF 镜像加速（可改地址、可配代理），可手动下载并显示进度/速度；**后台自动聚合未分组人脸**、按人脸数降序展示人物、可选把小脸人物折叠为“人脸少于 N 张”组；相册行有独立“人脸识别”优先按钮；合并、重新匹配/重新识别、标签、人物关系；得分时把人物姓名、标签与**人物关系**注入提示词；完全本地 CPU，不上传人脸服务 |
| 扣分审核 | 无“家人/亲属”标签且人脸照片被扣 20 分、扣前 >70（最终分 50-55）进入待审核队列；页面只显示照片与“弃片 / 以上全弃片 / 优质片”三个按钮，点击图片打开详情；优质片恢复 20 分；处理历史可撤销；接近底部预加载，无分页 |
| 数据库备份与恢复 | 坚果云 WebDAV 备份 PostgreSQL 16 数据库（pg_dump custom format）与元数据（PG/InkPick 版本、表数量、大小、SHA-256）；固定覆盖 `inkpick-database.dump/.json`；支持手动或周期（默认10天、默认关闭）自动备份；恢复前显示云端/本机版本、二次确认，恢复时校验 SHA-256；复用电子相框的坚果云账号 |
| 数据库与系统 | 连接状态、延迟、PostgreSQL 版本、库名、脱敏连接串、数据库大小、各表数量与占用空间；应用/Python/平台/CPU/内存/磁盘/运行时长/路径/后台调度状态；坚果云数据库备份/版本识别/恢复；`/healthz` 健康检查 |
| 日志 | 应用日志与任务日志**最新在上**；默认“简洁模式”（把运行事件整理成中文，折叠错误堆栈），可切换“调试模式”查看原始日志与堆栈；下载原始日志；5MB 轮转保留 3 份；任务日志在任务行内查看 |
| 安全 | 可选控制台密码（`INKPICK_ADMIN_PASSWORD`）；相册路径默认限制在 `/albums` 内；所有相册只读挂载；图片仅通过已入库记录读取 |
| 电子相框 | 面向 Waveshare 7.3 英寸 6 色 E Ink Spectra 6（480×800）；复刻 InkTime“历史上的今天”选片（阈值可改、5 选 1）；**完全重复文件与连拍相似组每组只选一张最佳代表**；**控制台默认展示未来 N 天成品，设置收进“电子相框设置”弹窗**；Spectra 6 v2 固定取景（中心 0.49/0.52、1× cover，默认不 AI 裁剪）；OKLab 最近色 + Sierra 误差扩散 + 轻 DBS（50cm/127ppi/4 passes）；E6 4bpp `.bin`；坚果云 WebDAV 上传/清理/未来 30 天补齐；控制台 30 天预览与逐日重新选片 |
| 选片库 | 回忆分高于相框阈值的照片进入选片库；只有人工“确认”后的照片才参与自动选片；支持“确认 / 以上全部确认 / 移除选片库”，处理历史可撤销；未确认或已移除的照片不会成为相框候选 |

## 目录结构

```
InkPick/
├── app.py                  # Flask 应用与控制台 API
├── analyzer.py             # 取图/EXIF/城市/模型调用/相册扫描/单张分析
├── jobs.py                 # 任务队列 + 调度器
├── backup.py               # 坚果云数据库备份、版本元数据与恢复
├── db.py                   # PostgreSQL 连接、建表、设置读写
├── defaults.py             # 默认设置（含人脸）、提示词、内置服务商与关闭思考参数
├── faces.py                # 本地人脸识别引擎、资源保护、后台识别人脸、人物/标签/关系
├── inkframe.py             # 电子相框选片、固定取景/可选 AI 裁剪、布局、6 色抖动、.bin、每日调度
├── webdav.py               # 轻量 WebDAV 客户端（坚果云）
├── config.py               # 环境变量
├── data/
│   ├── default_prompts.json    # 从原项目精确提取的提示词
│   ├── spectra_7_3_6color_v2.json # Waveshare 7.3" Spectra 6 实测调色板
│   └── world_cities_zh.csv     # 离线中文城市库（来自原项目）
├── templates/              # index.html / login.html
├── static/                 # app.css / app.js
├── scripts/
│   ├── mock_vlm.py         # 测试用 OpenAI 兼容 mock 模型
│   ├── mock_webdav.py      # 测试用内存 WebDAV 服务
│   ├── make_test_images.py # 生成带 EXIF/GPS 的测试图
│   ├── inkframe_selftest.py # 相框选片/裁剪/抖动/.bin/去重代表的自测
│   ├── make_dedupe_images.py # 连拍/完全重复夹具生成
│   └── e2e_test.py         # 端到端验证脚本
├── Dockerfile
├── docker-compose.yml          # 默认拉取 GHCR 已发布镜像 + PostgreSQL
├── docker-compose.build.yml    # 本地源码构建覆盖文件
├── docker-entrypoint.sh
├── .github/workflows/docker-publish.yml   # GitHub Actions 自动构建并推送 GHCR
├── .env.example
├── CHANGELOG.md                # 版本变更记录
├── LICENSE                     # MIT（含 InkTime 原版权声明）
├── NOTICE.md                   # 上游项目/数据源/人脸模型致谢与许可声明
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
# {"app":"InkPick","db":"connected","status":"ok","version":"1.10.2"}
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
- 版本标签：`1.10.2`、`1.10` 等（推送 `v1.10.2` 标签时生成）。

`docker-compose.yml` 已设置 `pull_policy: always`，因此（使用本仓库最新 compose 文件时）执行 `docker compose up -d` 会先检查并拉取最新的 `latest` 镜像；如果手里的 compose 是旧版本（没有 `pull_policy`），请用下面的命令或同步更新 compose：

```bash
docker compose pull inkpick
docker compose up -d
# 或者直接：
docker compose up -d --pull always
```

固定某个版本（不随 latest 变化）：

```bash
INKPICK_IMAGE=ghcr.io/o0liushui0o/inkpick:1.10.2 docker compose up -d
```

更新日志见 [CHANGELOG.md](CHANGELOG.md)。注意：更新镜像不会更新 `docker-compose.yml` 本身；如果新版本增加了 compose 配置项，请同步更新 compose 文件。

### 5. Linux 开机自启动

`docker-compose.yml` 已为 `db` 和 `inkpick` 设置 `restart: unless-stopped`，因此只要 Docker 服务开机启动，已有容器通常会自动恢复。若要在开机时确保执行一次 `docker compose up -d`（例如容器被删除、挂载盘就绪较慢或 compose 项目从未启动），建议安装 systemd 服务。

示例文件：[deploy/inkpick.service.example](deploy/inkpick.service.example)，说明：[deploy/README.md](deploy/README.md)。把 `WorkingDirectory` 改成你自己的 compose 目录，然后执行：

```bash
sudo cp /opt/inkpick/deploy/inkpick.service.example /etc/systemd/system/inkpick.service
sudo nano /etc/systemd/system/inkpick.service   # 修改 WorkingDirectory
sudo systemctl enable --now docker
sudo systemctl daemon-reload
sudo systemctl enable --now inkpick.service
systemctl status inkpick.service
```

如果相册 bind mount 位于独立/网络文件系统，在 unit 中启用并填写 `RequiresMountsFor=/你的/相册挂载/路径`，让 systemd 等挂载完成后再启动。详细说明和故障排查见 [deploy/README.md](deploy/README.md)。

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
- **AI 可用时段**：每个渠道可填写多条规则，每行一条，例如 `1-5 18:00-09:00`、`6-7 00:00-24:00`（1=周一，7=周日；开始大于结束表示跨午夜到次日；留空=全天可用）。自动任务只使用当前处于可用时段的渠道；如果当前没有任何可用渠道，任务会明确失败并等待下次调度。手动开始分析、单张重分析、相册分析、电子相框补齐/重新选片时，如果当前不在任何已启用模型的可用时段，会弹出费用/时段确认，确认后才允许继续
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

### 人脸管理
- 默认关闭，在“打分与文案 → 本地人脸识别”中开启；开启后后台自动处理 `face_status` 为 pending 的新增/变更照片，不占用分析任务队列
- 顶部状态面板：后台状态（未启用/空闲/加载模型/识别中/资源暂停/出错）、进度、照片数/已识别/待识别/失败、人物数、人脸数、未分组数、最近 CPU/内存/可用内存采样
- **人物**：卡片列表（封面、姓名、标签、人脸数、关系数），按人脸数量从多到少排列；已命名人物在上，未命名人物在下；点击打开人物详情，可修改姓名、标签、备注、封面、删除人物
- **自动聚合**：默认开启（`face.auto_cluster=true`）；识别完一批后，后台会把未分组人脸先匹配现有人物，再把剩余相似人脸自动聚成未命名人物；也可在页面手动点“自动聚合”。从未命名人物开始命名/合并即可快速整理
- **小脸组**：`face.small_group_size`（默认 3）以下的未命名人物自动折叠到“人脸少于 N 张”可展开组；组内同样已完成人脸聚合，点开后仍可命名/合并；已命名人物不会因为人脸少而被折叠
- **相册人脸识别**：相册行有独立“人脸识别”按钮，会扫描后优先处理该相册尚未识别人脸/失败的照片；新增但尚未扫描的照片请先点“扫描”。该按钮不占用分析任务队列
- **人物关系**：在人物详情中为两个人添加/删除关系（带方向和备注，存入数据库）；照片分析时会把该照片人物及其关系一并附在打分提示词后，供模型参考
- **未分组人脸**：缩略图网格；可勾选后“合并为新人物”“指定到人物”；开启自动聚合后通常会被后台自动处理，保留此区域用于兜底和手工调整
- **重新识别**：顶部“重新识别人脸”可重新识别失败照片或全部照片（全部会清空人脸分组后重检，人物姓名/标签/关系保留）；照片详情中可对单张重新识别人脸；另有“重新匹配”只重跑未分组人脸的身份匹配
- **人脸页面状态**：`face_status`（待识别 / 识别中 / 已识别 / 失败）与 `face_count`；图库可按人脸状态筛选，照片详情展示人脸缩略图、人物姓名与标签
- **资源保护**：默认开启。系统 CPU 占用、内存占用、可用内存任一项超过阈值时人脸后台自动暂停（页面显示原因），资源恢复后继续；推理线程数可调（1-16，默认 2），后台仍按单张顺序处理，不会并发多张照片
- **空闲释放**：默认无待处理照片 300 秒后销毁 InsightFace/ONNX 模型并触发 Python GC + glibc `malloc_trim`，降低常驻内存；下次有新的待识别照片会自动重新加载模型。设为 0 可一直保留模型；模型没有任务时也不再在启动阶段提前加载
- **线程数**：在“本地人脸识别”主设置中直接调整；改变线程数/模型包/检测尺寸会触发模型按新参数重载。线程越多速度越快，但 CPU 占用也更高，建议 2-4 或按容器可用核数设置
- **模型下载**：设置页有“下载模型”按钮，不需要先启用人脸识别；下载前会保存当前设置，后台下载并显示进度、已下载/总量、速度、当前文件和失败原因。默认加速地址 `https://hf-mirror.com`（可由 `face.download_accelerator_url` 修改为其他 HF 兼容镜像；留空使用 GitHub 官方 zip），只下载识别所需的检测+识别文件：`buffalo_sc` / `buffalo_s` 约 16MB、`buffalo_l` 约 191MB、`antelopev2` 约 278MB；官方完整 zip 约 14 / 122 / 275 / 344MB。默认镜像源仓库：`buffalo_sc → WePrompt/buffalo_sc`，`buffalo_s` / `buffalo_l → deepghs/insightface`，`antelopev2 → Arpit-Bansal/insightface_models`。
- **模型下载代理**：设置页“模型下载代理”可填 `http://host.docker.internal:7890`（按实际代理修改），只用于模型下载，不影响 AI 接口请求；宿主机代理在 Docker 里通常通过 `host.docker.internal` 访问（compose 已配置 host-gateway）。代理可与加速地址同时使用，也可以只用加速地址。
- **宝宝跨年龄**：识别时按已有人脸的最大相似度匹配（不是只看一个平均脸）；可调低匹配/聚合阈值，使用“自动聚合 + 手动合并”纠正；`antelopev2` 精度更高也更慢更占内存
- 隐私：人脸识别完全在本机 CPU 上执行，照片不会上传到外部人脸服务

### 扣分审核
- 适用对象：照片检测到人脸、没有任何精确“家人/亲属”标签、姓名为跃跃的例外不适用；分析结果 `memory_score` 在 50~55 之间（扣 20 分前 >70）的 `review_status=pending` 照片
- 页面：顶部显示待审核总数与“处理历史”；每张卡片只显示缩略图和三个按钮：**弃片**（黄色，不再审核）、**以上全弃片**（红色，当前及之前所有待审核照片都不再审核）、**优质片**（绿色，恢复 20 分并不再审核）；点击图片打开照片详情；不显示一句话、描述和理由
- 顺序：按照片 ID 升序；`以上全弃片` 会影响当前 ID 及更小 ID 的待审核照片；“处理历史”记录每次操作、影响张数和撤销按钮，撤销会恢复原分数与待审核状态
- 滚动：每批 10 张；接近底部或剩余 ≤10 张时预加载下一批，无分页
- 旧照片：升级后在启动时回填 `memory_score` 在 50~55 的无标签人脸照片；更早的 70+ 旧分数不会被自动重算，仍需先重新分析
- `photo_review_history` 保存每次操作的 details（照片 ID、分数前后、状态前后）供撤销

### 打分与文案
- **打分标准提示词**：`scoring_system`（要求模型输出 JSON：`caption` / `type` / `memory_score` / `beauty_score` / `reason`）与 `scoring_user`；内置内容与原项目 `call_vlm()` 完全一致
- **一句话文案标准提示词**：`side_system` 与 `side_user`；内置内容与原项目 `generate_side_caption()` 完全一致
- **人物无家人/亲属标签封顶**：画面检测到人脸，但没有任何人物带精确标签“家人”或“亲属”、且姓名不含“跃跃”时，重新分析时后端把 `memory_score` 封顶为 55；未分组/未命名人脸按“既不是家人也不是亲属”处理。当前实例的定制提示词中，-5 只认标签原文“亲属”，不按“爸爸/妈妈”等称谓，也不按人物关系字段推断。后端封顶和提示词规则都只在重新分析时应用，已有旧分数不会自动改写
- **分析参数**：并发、单次上限、超时、冷却、缩放长边、JPEG 质量、温度、文案 tokens、启用文案、失败重试、最大尝试次数
- **本地人脸识别设置**：启用开关、仅对已人脸识别照片打分、自动聚合开关、小脸组阈值（少于 N 张人脸的未命名人物折叠）、模型包（buffalo_sc / buffalo_s / buffalo_l / antelopev2）、模型下载加速地址（默认 HF 镜像，可修改或留空回退 GitHub 官方）、模型下载代理（可选，HTTP/HTTPS）、匹配/聚合阈值、检测尺寸/置信度/最小人脸/单图最多人脸/缩放长边/推理线程数（1-16，默认 2）/无任务释放模型秒数（0=不释放，默认 300）/失败最大尝试；可展开高级识别参数与资源保护（CPU/内存阈值、最少可用内存、暂停后重试间隔）
- **打分规则参数**：异地加分、常驻地、半径、城市匹配距离与网格
- **扫描设置**：扩展名、排除关键字、跳过截图、递归、清理已删除记录
- 提示词与分析参数默认不展开编辑器，点击卡片右上角“编辑”在弹窗里修改；每个区块支持“保存”，提示词支持“填入内置默认”；所有数值有服务端范围校验

### 任务与调度
- 开始分析：增量/全量、选择相册（默认勾选启用相册，不勾选则处理全部启用相册）、可选并发与本次上限覆盖
- 任务队列（全部类型）：人脸识别、电子相框选片、分析任务分区展示；分析任务按当前队列显示“任务 1、2、3……”（前一个完成后自动补位，内部数据库 ID 不在界面显示）；人脸识别和电子相框选片是独立后台任务，不占分析序号，也不要求等分析任务结束；分析任务支持取消，人脸/选片任务显示后台状态
- 自动化调度：定时增量（启用 + 周期分钟）、每日全量（启用 + HH:MM）；保存；立即执行增量
- AI 可用时段：自动任务只使用当前可用渠道；手动开始会在非可用时段弹出提醒，确认后以 `allow_outside_window` 执行，并在任务日志记录
- 历史任务表：状态、进度、结果、开始/结束时间；每行“日志”弹窗（实时刷新）
- 说明：分析任务开始时会对所选/全部启用相册做一次扫描同步：
  - 新文件：新增为 `pending`
  - 文件大小或 mtime 变化：重置为 `pending`（重新分析）
  - 1.7.2 起扫描按 32 张一批提交；每批提交后，新照片立即对人脸识别后台可见；任务卡显示“扫描相册「…」：一批/总数”，扫描中的未知分析总量显示为“扫描/准备中…”，不再显示 `?` 或错误的 100%；取消扫描会在当前批完成时停止，已提交批次保留，未完整扫描不更新 `last_scan_at`
  - 扫描仍是一个串行过程，分析任务仍由一个 worker 顺序执行；如果相册正在大量拷贝，扫描的是开始时的文件快照，后续新增文件由下一次扫描处理。建议大量拷贝完成后再启动一次扫描/分析，避免重复排队
  - 大图扫描使用流式 SHA-256，JPEG 的 dHash/清晰度先通过 `draft()` 降到约 1024px；HEIC/PNG 没有 draft 支持时按原尺寸解码
  - 磁盘上已删除的文件：删除数据库记录（相册目录存在且扫描到至少一张图片时才会清理，防止挂载异常误删）
  - 增量任务处理 `pending` 与可重试的 `failed`（受 `retry_failed` / `max_attempts` 控制）；全量处理全部照片
  - 每张照片成功后立即写库；中途失败的照片保持 `failed`，不会阻塞其他照片
  - 开启“仅对已人脸识别的照片打分”后，分析任务会等待对应照片人脸识别完成（后台资源保护暂停时任务显示“等待人脸识别”）；关闭时直接分析，仍会使用已有识别结果

### 电子相框
- 默认关闭。面向 Waveshare 7.3 英寸 6 色 E Ink Spectra 6（480×800）；页面在“输出 → 电子相框”
- 页面默认先展示“未来 N 天成品”；WebDAV、阈值、候选数、AI 裁剪等设置收进顶部的“电子相框设置”按钮，点击后才打开弹窗，不占用页面主体
- 设置：启停、回忆分阈值（默认 70，严格大于）、候选照片数（默认 5）、未来覆盖天数（默认 30，含今天）、坚果云 WebDAV 地址/账号/应用密码/数据目录、字体路径、是否启用 AI 裁剪复检（默认关闭）；WebDAV 密码只在服务端保存，接口只返回是否已设置
- **选片库**：回忆分高于阈值、有拍摄日期、已分析且非重复/非截图的照片进入待确认库；页面按 ID 升序、每批 10 张滚动预加载；缩略图下方显示照片的一句话文案（`side_caption`，无则显示“暂无一句话文案”），其下是“确认 / 以上全部确认 / 移除选片库”三个按钮；卡片不显示其他描述，点击图片打开详情；处理历史支持撤销。`确认` 标记当前照片可参与选片，`以上全部确认` 标记当前及之前所有待确认照片，`移除选片库` 排除当前照片；历史撤销会恢复到待确认。**只有 `frame_selection_status='approved'` 的照片才会被自动选片使用，未确认或已移除都不会选片**；升级后已有照片默认待确认，重新分析或修改回忆分也会回到待确认
- 选片规则与 InkTime 一致：按目标显示日期的月日找“历史上的今天”候选；没有候选就逐日回溯最多 365 天；候选不足 5 张时用同月日其余高分照片补齐；先随机选 5 张，再随机 1 张；整年都没有超阈值照片时回退到全局回忆分最高者
- 取景：按 Spectra 6 v2 规格，480×700 铺满裁切（cover，1×），固定取景中心 (0.49, 0.52)，Lanczos 缩到 480×700；上传手机照片先按 EXIF 转正。默认关闭 AI 裁剪；开启“AI 裁剪复检”后才会把原图+裁剪拼图发视觉模型并允许重裁一次
- 成品布局：480×700 照片区域 + 底部 100px 文案/拍摄日期/地点；与 InkTime 的排版一致，但底部文字使用实色，不参与抖动
- 6 色成片：实测 Waveshare 7.3" Spectra 6 v2 调色板，OKLab 最近色匹配；Sierra 误差扩散（serpentine），固定曝光 0.05EV、饱和度 0.96、阴影 0.16、高光 0.14、tone 0.08、gamut 0.45、anchor/snap；轻 DBS（观看距离 50cm、127ppi、4 passes）。输出 Waveshare E6 4bpp，192,000 字节，每字节两个像素，高 4 位在前；黑/白/黄/红/蓝/绿索引为 0/1/2/3/5/6
- 去重：完全相同的文件只分析主记录；连拍相似组按“拍摄时间 ≤3 秒 + 感知哈希相近”分组，所有组员参与分析，但相框选片每组只保留美观分/清晰度/回忆分最佳的一张代表
- 文件：坚果云数据目录下每天一个 `<YYYY-MM-DD>.bin`（日期是准备显示这张照片的日期）；程序只维护日期文件，不创建、不检查留白文件
- 展示去重：自动补齐、每日选片和手动重新选片后都立即把选中的照片标记为“已展示”（照片详情、图库与筛选可见）；启动时按 `frame_outputs` 回填旧日期的展示状态。后续选片优先只用未展示照片；选片会按目标月日回溯最多 365 天，所有相册的未展示候选都不可用时才允许回退到已展示照片。手动重新选片时，旧照片若不再被任何其他日期使用则改为“未展示”，若仍被其他日期占用则保持“已展示”
- 每天 0 点（Asia/Shanghai）：先删除数据目录中今天之前的日期文件，再检查今天起未来 30 天；缺失（或字节数不对）的日期自动选片、生成、上传；已有正确尺寸的日期文件跳过
- 控制台：显示未来 30 天成品预览（最终 6 色效果）、本地/云端状态、选中照片与回忆分；点击预览图可放大查看 480×800 成品；每张卡片有“重新选片”，使用已保存的设置重新选片并替换坚果云对应文件；手动重新选片会把新照片标记为已展示，并释放不再被其他日期使用的旧照片；失败时保留云端旧文件
- “立即补齐未来 30 天”：手动执行与每日相同的过期清理 + 缺失补齐流程
- 选片只使用已分析完成（`status=analyzed`）、有拍摄日期、回忆分非空且**已人工确认进入选片库**的照片；截图文件名会被排除
- WebDAV 应用密码不是坚果云登录密码：在坚果云网页“账户信息 → 安全选项 → 第三方应用管理”生成；WebDAV 地址默认 `https://dav.jianguoyun.com/dav/`，数据目录示例 `/InkPick`
- 说明：首次完整生成 30 天会执行 30 天左右的 Sierra+DBS 抖动；AI 裁剪默认关闭，只有启用后才会额外调用视觉模型。选片、裁剪、抖动全部在服务端完成，不占 ESP32 算力
- 相关实现：`inkframe.py`（选片/裁剪/布局/抖动/调度）、`webdav.py`、`scripts/inkframe_selftest.py`

### 重复与连拍去重
- 扫描时对新照片/变更照片计算：SHA-256（完全相同文件）、dHash（感知哈希）、清晰度、拍摄时间；已有照片在下一次扫描时补齐这些字段（升级后请对相册执行一次扫描/增量分析）
- **完全相同文件**：同一 SHA-256 只保留一条主记录参与分析；其他记录标记为 `status=duplicate` 和 `duplicate_of=主记录`，不进入分析、人脸识别或电子相框候选；图库状态筛选可见
- **连拍相似照片**：拍摄时间相差 ≤3 秒且 dHash 汉明距离 ≤10 bit 的照片归为一个连拍组（跨相册全身分组）；组内全部参与分析，但电子相框选片只保留一个代表
- 连拍代表按 `beauty_score` → 清晰度 → `memory_score` → `face_count` 排序选择；其他组员仍在图库中可见、可筛选，但不会作为相框候选
- 图库新增“去重状态”筛选（正常 / 连拍组 / 重复副本），照片卡片和详情显示“重复副本 #id”“连拍组”；截图仍按路径/文件名关键字在扫描阶段跳过
- 说明：当前版本只做自动去重，暂未提供“解除分组/手动改选某张组员”的界面按钮；完全重复文件跨相册去重。老照片必须先扫描补齐哈希/拍摄时间后才会进入分组
- 相关实现：`analyzer.py`（`photo_signature`）、`db.py`（`recompute_photo_groups`）、`inkframe.py`（连拍代表过滤）

### 照片图库
- 筛选：相册、状态（含重复副本）、人脸状态、相框展示（已展示/未展示）、去重状态（正常/连拍组/重复副本）、最低回忆分、最低美观分、有无一句话文案、有无 GPS、类型、拍摄日期范围、分析日期范围、全文搜索（也会搜人物姓名/标签）
- 排序：最近分析、回忆分/美观分升降序、拍摄日期升降序、文件名
- 网格：缩略图（按需生成并缓存到 `/data/thumbnails`）、回忆分/美观分角标、一句话文案、描述摘要、相册/文件名/城市
- 点击打开详情：原图、可编辑文字与分数、人脸状态与人物标签、EXIF 摘要、EXIF 原始 JSON、模型原始 JSON；按钮：保存修改、重新分析、重新识别人脸、删除记录
- 导出当前筛选结果为 CSV（UTF-8 BOM，Excel 可直接打开）
- 手工修改不会触发重新分析；重新分析会覆盖文字/分数并清除 `edited_at`

### 数据库与系统
- 数据库连接状态、响应延迟、PostgreSQL 版本、库名、数据库大小、脱敏连接串
- 各表数量：相册、照片（已分析/待分析/失败）、人物/人脸、渠道（启用/总数）、任务、任务日志、设置
- 数据表与占用空间
- 系统：应用版本、Python、平台、主机名、CPU、内存、`/data` 与相册盘剩余空间、运行时长、目录与日志路径
- “重新检测”按钮

### 数据库备份与恢复（坚果云）
- 入口：“数据库与系统页”的“数据库备份与恢复（坚果云）”；复用电子相框里配置的坚果云 WebDAV 账号/应用密码
- 备份格式：`pg_dump --format=custom` 的 `inkpick-database.dump` + `inkpick-database.json`；元数据含 PostgreSQL 版本、InkPick 版本、数据库名/大小、表数量、备份大小和 SHA-256；固定覆盖这两个文件，不保留历史版本
- 备份周期：`backup.interval_days` 默认 10 天；`backup.enabled` 默认关闭；支持“立即备份”，自动备份由后台线程按最后成功时间判断，失败至少间隔 1 小时再重试
- 恢复：页面显示云端与本机 PostgreSQL/InkPick 版本和数据库内容；选中云端备份后点“恢复”，二次确认；服务端校验 SHA-256；有分析任务运行时拒绝恢复
- 恢复方式：`pg_restore --clean --if-exists --single-transaction` 覆盖当前数据库；恢复后重新执行兼容建表迁移并刷新人脸索引；建议恢复前先点“立即备份”
- 运行环境需要 PostgreSQL 16 客户端（镜像已安装 `/usr/bin/pg_dump` 与 `/usr/bin/pg_restore`）
- 备份文件包含数据库全部内容（包括设置中的 WebDAV/API 凭据），请确认坚果云账号安全

### 日志
- **简洁模式（默认）**：显示整理后的中文运行事件，隐藏时间戳后的级别/模块名与错误堆栈；适合日常查看
- **调试模式**：页面开关打开后显示原始日志（含完整错误堆栈），适合排查问题；开关偏好保存在浏览器本地，首次默认简洁
- 应用日志与任务日志均按**最新在上**展示，便于直接看到最新事件；刷新与下载原始日志（5MB 轮转保留 3 份）
- 任务日志见“概览/任务与调度”的任务行弹窗

---

## 分析流程（与 InkTime 保持一致）

对每张待分析照片：

0. **人脸识别（可选，默认关闭）**
   - 开启后由独立后台线程 `faces.manager` 处理：新照片/文件变更时 `face_status='pending'`，识别完成保存人脸 bbox/embedding/缩略图到 `faces` 表
   - 开启“仅对已人脸识别的照片打分”时，分析任务对 `face_status != 'done'` 的照片会等待（任务信息显示“等待人脸识别”）；资源保护暂停时会一起等待
   - 识别结果按人物匹配：查询已有人脸的最大余弦相似度；未达到阈值的照片人脸进入“未分组”，可在人脸管理页自动聚合/手动合并
   - 资源保护：在每张照片开始前检查整机 CPU、内存占比和可用内存；超过阈值时暂停人脸后台，等待 `guard_resume_seconds` 后继续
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
   - 若照片已关联人物，会在 user 提示词末尾追加“已识别人物（姓名、标签）与人物关系（方向、备注）仅供参考”的上下文；没有识别结果时不追加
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

与原项目差异：数据库改为 PostgreSQL；可挂载多个相册；支持任务队列/取消/进度/调度；记录每个任务的日志；图片元数据保留原始 JSON 字段；增加了站点级筛选/编辑/导出；新增可选的本地人脸识别、人物/标签/关系、人脸管理页与打分上下文；新增电子相框选片、可选 AI 裁剪复检、Spectra v2 Sierra+DBS 抖动与 `.bin` 输出、坚果云 WebDAV 每日补齐、扣分审核、数据库备份恢复；`used_at` 等 ESP32 相关字段不再需要。

## 数据保存

### 表结构（节选）

- `settings(key, value jsonb, updated_at)`：分区配置（analysis / scoring / scan / schedule / face / photo_frame / backup / prompts / general）
- `channels`：模型渠道（name、provider、base_url、api_key、model_name、priority、enabled、timeout_sec、temperature_main、temperature_side、extra_headers、extra_body、**availability**、note）；`availability` 是 `[{days:[1..7], start:"HH:MM", end:"HH:MM"}]` 列表
- `albums`：相册（name、path、enabled、recursive、skip_screenshots、extensions、last_scan_at、last_scan_found）
- `photos`：每张照片（album_id、path 唯一、filename、file_size、file_mtime、status、attempts、error、caption、type、memory_score、beauty_score、reason、side_caption、width/height/orientation、exif_json、raw_json、exif_datetime、exif_date、exif_make/model/iso/exposure_time/f_number/focal_length、exif_gps_lat/lon/alt、exif_city、model_used、side_model_used、cost_seconds、analyzed_at、edited_at，以及人脸标识 `face_status`（pending/processing/done/failed）、`face_attempts`、`face_error`、`face_count`、`face_recognized_at`，相框展示标记 `frame_displayed`、`frame_displayed_at`，去重字段 `content_hash`、`perceptual_hash`、`sharpness`、`capture_ts`、`duplicate_of`、`burst_group`，人工审核字段 `family_penalty`（20/0）、`review_status`（none/pending/approved/discarded）、`reviewed_at`，选片库字段 `frame_selection_status`（pending/approved/removed）；`status` 可为 pending/analyzed/failed/duplicate）
- `persons`：人物（name、tags jsonb、note、cover_face_id）
- `faces`：检测到的人脸（photo_id、person_id、bbox 归一化坐标、det_score、quality、embedding jsonb 512 维、thumb_name、source_width/source_height）；`person_id` 为空表示未分组
- `person_relations`：人物关系（person_id、related_person_id、relation、note，方向为 A 是 B 的 relation）
- `jobs`：分析任务（kind、album_ids、options、status、total、processed、succeeded、failed、skipped、current_path、message、error、cancel_requested、时间）
- `job_logs`：任务日志（job_id、ts、level、message）
- `frame_outputs`：每个展示日期的成品（display_date、photo_id、photo_path、selection_json、crop_json、ai_json、bin_path、preview_path、bin_size、webdav_path、status、uploaded_at）；`photo_id` 在照片删除后置空，历史成品仍保留
- `frame_state`：电子相框调度状态（最近成功日期、最近尝试时间、最近错误与摘要）
- `photo_review_history`：扣分审核处理历史（action、trigger_photo_id、trigger_filename、affected_count、details JSON、created_at、undone_at），撤销时按 details 恢复分数与待审核状态
- `frame_selection_history`：选片库处理历史（action=confirm/confirm_above/remove、trigger_photo_id、trigger_filename、affected_count、details JSON、created_at、undone_at），撤销时把所有受影响照片恢复为待确认
- `photos` 的唯一键是 `(album_id, path)`；删除相册会级联删除该相册的照片记录。

### 持久化卷

- `inkpick-pgdata`: PostgreSQL 数据（`docker-compose down` 不删除；`down -v` 才会删除）
- `inkpick-data`: 缩略图缓存、人脸缩略图（`/data/faces`）、人脸模型（`/data/models/insightface`）、电子相框本地成品（`/data/frame/bin`、`/data/frame/previews`）、日志、会话密钥

备份数据库：

- 推荐使用“数据库与系统 → 数据库备份与恢复（坚果云）”：会生成 custom-format dump + 版本元数据、校验 SHA-256，并支持页面恢复；默认周期 10 天，自动备份默认关闭。
- 手工应急备份可执行：

```bash
docker exec inkpick-db pg_dump -U inkpick inkpick > inkpick-backup.sql
# 恢复
cat inkpick-backup.sql | docker exec -i inkpick-db psql -U inkpick inkpick
```

> 应用内恢复会先检查当前没有运行中的分析任务；恢复期间不要同时执行分析。恢复后页面刷新，应用会重新执行数据库兼容建表。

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
| PUT | `/api/settings/<section>` | 保存 analysis / scoring / scan / schedule / face / photo_frame / backup / prompts / general（支持局部字段，未传字段保持当前值）；photo_frame 的 `webdav_password` 留空保持原密码 |
| POST | `/api/settings/<section>/reset` | 重置某分区为默认 |
| GET/POST | `/api/channels` | 渠道列表 / 新建（`api_key` 不回显） |
| PUT/DELETE | `/api/channels/<id>` | 修改 / 删除（留空 `api_key` 保持原值，`clear_api_key:true` 清空） |
| POST | `/api/channels/<id>/test` | 测试渠道（返回 ok、latency_ms、reply、error） |
| GET | `/api/ai/availability` | 当前启用的 AI 渠道及是否处于可用时段；用于手动操作前的费用/时段提醒 |
| GET | `/api/providers`（兼容 `/api/presets`） | 内置服务商列表（默认 API 地址 + 一个默认模型） |
| GET/POST | `/api/albums` | 相册列表 + 挂载发现 / 新建相册 |
| PATCH/DELETE | `/api/albums/<id>` | 修改 / 删除（级联删记录） |
| POST | `/api/albums/<id>/scan` | 仅扫描同步（不调模型） |
| POST | `/api/albums/<id>/analyze` | `{"mode":"pending"|"full","allow_outside_window":true}` 发起相册分析（后者可选，用于确认非可用时段） |
| POST | `/api/albums/<id>/face` | 将相册内已扫描、待识别/识别失败的照片加入人脸识别优先队列；不启动 AI 分析，不影响分析任务队列 |
| GET/POST | `/api/jobs` | 任务列表 / 创建（`{"kind":"full"|"incremental"|"album","album_ids":[...],"options":{"concurrency":..,"batch_limit":..,"allow_outside_window":..}}`） |
| GET | `/api/jobs/<id>` | 任务详情 + 日志 |
| POST | `/api/jobs/<id>/cancel` | 取消任务（排队中立即取消，运行中等待当前照片完成） |
| GET | `/api/photos` | 图库查询（分页、筛选、排序；支持 `face_status`、`person_id`、`displayed=yes/no`、`dedupe=normal\|burst\|duplicate`、`status=duplicate` 过滤，搜索含人物姓名/标签） |
| GET | `/api/photos/<id>` | 照片详情（含 EXIF/原始 JSON、`faces` 人脸列表） |
| PATCH | `/api/photos/<id>` | 修改文字/分数 |
| DELETE | `/api/photos/<id>` | 删除记录（不删除文件） |
| POST | `/api/photos/<id>/analyze` | 单张重新分析任务；可选 `{"allow_outside_window":true}` |
| POST | `/api/photos/<id>/face` | 重置该照片人脸状态并让后台重新识别（清空该照片人脸记录） |
| GET | `/api/faces/status` | 人脸后台状态、进度计数、`progress`（total/completed/percent）、资源采样与当前设置 |
| GET | `/api/faces/model/status?pack=` | 模型下载状态（含 state、进度、速度、当前文件、来源）与模型是否已安装 |
| POST | `/api/faces/model/download` | 按已保存的人脸设置启动后台模型下载（人脸关闭时也可用） |
| GET | `/api/inkframe/status?refresh=1` | 电子相框状态、未来 30 天本地/云端信息、WebDAV 连接错误、调度状态 |
| POST | `/api/inkframe/run` | 手动清理过期并补齐未来日期（后台执行）；可选 `allow_outside_window` |
| POST | `/api/inkframe/reselect` | `{"date":"YYYY-MM-DD","allow_outside_window":false}` 重新选片并替换对应云端文件 |
| GET | `/api/inkframe/preview/<date>.png` | 最终 480×800 抖动预览；本地没有时从 WebDAV 下载 `.bin` 解码 |
| GET | `/api/inkframe/bin/<filename>` | 下载对应日期的 `.bin` |
| GET | `/api/persons?search=` | 人物列表（含标签、人脸数、关系数） |
| POST | `/api/persons` | 新建人物（可带 `face_ids`） |
| GET/PATCH/DELETE | `/api/persons/<id>` | 人物详情（含人脸与关系）/ 修改姓名标签备注封面 / 删除人物 |
| POST | `/api/persons/merge` | 合并人物（`source_id` → `target_id`） |
| POST/DELETE | `/api/person-relations/...` | 添加（POST `/api/person-relations`）/ 删除（DELETE `/api/person-relations/<id>`）人物关系 |
| GET | `/api/faces?limit=&offset=` | 未分组人脸列表（含照片信息与缩略图路径） |
| GET | `/api/faces/<id>/thumb` | 人脸缩略图 |
| POST | `/api/faces/cluster` | 自动聚合：未分组人脸先匹配现有人物，剩余聚为新人物 |
| POST | `/api/faces/rematch` | 只重新匹配未分组人脸（不重新检测） |
| POST | `/api/faces/assign` / `/api/faces/unassign` | 人脸指定到人物 / 移出人物 |
| POST | `/api/faces/redetect` | 重新识别人脸（`{photo_ids:[...]}` 或 `{scope:"failed"|"all"}`） |
| GET | `/api/photos/<id>/image` | 原图（inline） |
| GET | `/api/photos/<id>/thumbnail?w=480` | 缩略图（缓存） |
| GET | `/api/photos/export` | 导出 CSV（支持相同筛选参数） |
| GET | `/api/db/status` | 数据库连通性与统计 |
| GET | `/api/database/backups` | 云端备份列表（含 PG/InkPick 版本、数据库内容、dump 是否存在）、本地数据库版本、备份设置与最近状态 |
| POST | `/api/database/backups/run` | 立即备份数据库到坚果云（后台执行，返回 202）；需配置电子相框的坚果云 WebDAV |
| POST | `/api/database/backups/restore` | `{"confirm":true,"meta_name":"...","dump_name":"..."}` 校验 SHA-256 后用 pg_restore 覆盖当前数据库 |
| GET | `/api/photo-reviews?after_id=&limit=` | 待审核扣分照片列表（ID 升序、游标分页）与总数 |
| POST | `/api/photo-reviews/<id>/action` | `{"action":"discard"|"discard_above"|"approve"}` 处理审核；approve 恢复 20 分 |
| GET | `/api/photo-reviews/history` | 审核处理历史 |
| POST | `/api/photo-reviews/history/<id>/undo` | 撤销一条审核处理历史 |
| GET | `/api/frame-selection?after_id=&limit=` | 选片库待确认列表（回忆分 > 相框阈值，ID 升序、游标分页）与总数 |
| POST | `/api/frame-selection/<id>/action` | `{"action":"confirm"|"confirm_above"|"remove"}`；确认/移除选片库照片 |
| GET | `/api/frame-selection/history` | 选片库处理历史 |
| POST | `/api/frame-selection/history/<id>/undo` | 撤销一条选片库处理历史 |
| GET | `/api/system` | 运行环境与磁盘 |
| GET | `/api/logs?lines=300&mode=simple` | 应用日志尾部；`mode=simple` 默认返回整理后的中文事件，`mode=debug` 返回原始日志；`/api/logs/download` 下载原始日志文件 |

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
| `INKPICK_DATA_DIR` | `/data` | 缩略图、人脸缩略图/模型、日志、会话密钥 |
| `INKPICK_ALBUMS_DIR` | `/albums` | 相册根目录（只读） |
| `INKPICK_ADMIN_PASSWORD` | 空 | 非空则要求登录控制台（密码即该值） |
| `INKPICK_SECRET_KEY` | 自动生成并保存到 `/data/.secret_key` | Flask session 密钥 |
| `INKPICK_ALLOW_ANY_ALBUM_PATH` | `0` | 是否允许添加 `/albums` 以外的目录 |
| `INKPICK_DISABLE_BACKGROUND` | `0`（仅在测试时设 1） | 禁用任务管理器、调度器与人脸后台 |
| `INKPICK_SCHEDULER_TICK_SECONDS` | `30` | 调度器检查间隔 |
| `INKPICK_FACE_MOCK` | `0`（仅自动化测试设 1） | 启用确定性假人脸引擎，不下载/不推理真实模型 |

`docker-compose.yml` 变量（放在 `.env`）：`INKPICK_PORT`、`INKPICK_DB_PASSWORD`、`INKPICK_ADMIN_PASSWORD`、`INKPICK_SECRET_KEY`、`INKPICK_ALLOW_ANY_ALBUM_PATH`、`INKPICK_IMAGE`、`INKPICK_PULL_POLICY`、`INKPICK_FACE_MOCK`（测试用）。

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
- **人脸识别没反应/一直待识别**：确认“本地人脸识别”已启用；首次启用会在后台下载模型到 `/data/models/insightface`（需要联网，`/api/faces/status` 会显示加载/错误状态）。查看人脸管理页顶部状态与原因。
- **模型下载慢 / 下载不了**：默认已改用 `https://hf-mirror.com` 加速，可在“模型下载加速地址”改成其他 HF 兼容镜像；也可以在“模型下载代理”填 `http://host.docker.internal:7890`（改为你本机代理的端口），两者可同时使用。点击人脸设置里的“下载模型”会手动开始并显示进度/速度；不需要先启用人脸识别。加速地址留空则下载 GitHub 官方 zip；镜像/官方源文件都来自 InsightFace 上游。
- **想强制重新下载模型**：先清理 `/data/models/insightface/models/<模型包>`，再点击“下载模型”或重新启用识别。已有完整模型文件时不会重复下载。
- **电子相框选不了片 / 30 天没有新文件**：确认“电子相框”已开启、WebDAV 账号/应用密码/目录正确，并至少有一张已分析完成、带拍摄日期且回忆分高于阈值的照片；看页面顶部状态或日志中的 `电子相框` 事件。
- **电子相框的 AI 裁剪校验失败**：AI 裁剪默认关闭；只有勾选“AI 裁剪复检”后才会使用“模型渠道”中启用的视觉模型。如果所有渠道都不可用，该日期会失败并保留云端旧文件；可以先在“模型渠道”测试一个支持图片输入的模型，或关闭 AI 裁剪后重新选片。
- **坚果云 407/401 / WebDAV 连接失败**：账号要填登录邮箱，密码必须是“第三方应用管理”生成的应用密码，不是登录密码；WebDAV 地址通常是 `https://dav.jianguoyun.com/dav/`，数据目录填已有或允许创建的路径。
- **`.bin` 文件名/日期怎么理解**：文件名是准备在相框上显示这张照片的日期（如 `2026-12-27.bin`），不是拍摄日期；底部文字中的日期才是拍摄日期。
- **日志看不懂**：日志页默认“简洁模式”已经隐藏堆栈；需要排查时打开“调试模式”，或下载原始日志。
- **人脸识别被暂停**：资源保护检测到整机 CPU、内存或可用内存超过阈值；等资源恢复或到设置里调整阈值/最少可用内存。模型加载与首次推理也会占用资源。
- **分析任务卡在“等待人脸识别”**：说明开启了“仅对已人脸识别的照片打分”且该照片还没识别完（可能模型在下载或资源保护暂停）。到人脸管理页看状态；也可以先取消任务、关闭该开关再分析。
- **宝宝跨年龄识别不准**：本地模型对儿童跨年龄没有专门训练；可在启用前/后给自己宝宝的照片手动建人物并归并样本，降低匹配阈值、使用自动聚合 + 手动合并，或选 antelopev2 并接受更慢的推理。人脸识别结果只是给打分的参考，不会替代看片。
- **想更换人脸模型包**：模型包切换后后台会重新加载/下载到 `/data/models/insightface`；旧模型文件夹保留在 `/data`，可手动清理不用的包以节省空间。
- **离线环境预下载模型**：先用可联网环境在测试栈启用一次人脸识别（选择需要的模型包），然后把 `inkpick-data` 卷里的 `/data/models/insightface` 目录复制到离线环境相同位置；也可用 `docker run` 挂载 `/data` 执行 InsightFace 的下载。

## 本地开发 / 验证

本地直接跑需要 Python 3.10+ 与一个 PostgreSQL：

```bash
pip install -r requirements.txt
DATABASE_URL=postgresql://inkpick:inkpick@localhost:5432/inkpick python app.py
```

端到端验证（**仅在全新部署的测试栈运行**；脚本会创建测试相册/渠道、停用其他已启用渠道、覆盖测试设置，结束时恢复提示词默认值）：

```bash
# 测试栈临时开启确定性假人脸引擎（正式部署请保持 0 或删除此项）
echo 'INKPICK_FACE_MOCK=1' >> .env
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

docker run -d --name inkpick-mock-vlm --network inkpick-net \
  -v "$(pwd)/scripts:/scripts:ro" python:3.12-slim python /scripts/mock_vlm.py
docker run -d --name inkpick-mock-webdav --network inkpick-net -p 127.0.0.1:18081:8080 \
  -v "$(pwd)/scripts:/scripts:ro" python:3.12-slim python /scripts/mock_webdav.py
# 注意：容器内 /albums 是只读挂载，测试图要用一次性容器写到宿主机 ./albums
docker run --rm --entrypoint python -v "$(pwd)/albums:/out" ghcr.io/o0liushui0o/inkpick:latest \
  /app/scripts/make_test_images.py /out
python scripts/e2e_test.py --base http://localhost:8765 \
  --mock http://inkpick-mock-vlm:18080/v1/chat/completions --albums-host ./albums \
  --webdav-host http://127.0.0.1:18081/dav/InkPick

# 纯逻辑自测（选片规则、阈值/回溯/兜底、裁剪框、4bpp 编解码、6 色抖动、AI 重裁/放弃）
docker run --rm --entrypoint python ghcr.io/o0liushui0o/inkpick:latest /app/scripts/inkframe_selftest.py
```

`inkframe_selftest.py` 当前共 36 项，覆盖选片规则、阈值/回溯/兜底、Spectra v2 固定中心裁剪、4bpp 编解码、6 色抖动、可选 AI 重裁/放弃、扫描签名（SHA-256/dHash/清晰度/拍摄时间）、连拍代表选择，以及 AI 可用时段解析（含跨午夜、周末全天与星期/时间边界）。

Windows 上宿主机的 `docker` 可能由 `~/.local/bin/docker.cmd` 提供，可加 `--docker "C:\Users\<你>\.local\bin\docker.cmd"`（脚本用它停/启 `inkpick-db` 验证数据库断连检测）。

> Windows Git Bash 下 `$(pwd)` 得到的是 `/c/...`，本机 Docker 包装器不会转换这种路径；绑定挂载请直接写 `C:/Users/...`。脚本内的 `--albums-host` 仍是宿主机路径。

测试脚本会：添加测试相册、mock 渠道、执行增量/全量分析、验证打分/文案/EXIF/GPS 城市/异地加分、图库筛选与导出、手工编辑、重新分析、删除文件后的记录清理、渠道失败切换、定时增量与每日全量调度、人脸识别/聚合/标签/关系/合并/重新匹配、资源保护暂停与恢复、等待人脸识别后打分、人脸上下文注入、模型下载加速地址/代理设置校验、手动下载失败状态、**完全重复文件不分析/状态关联、连拍分组、相框每组只选最佳代表、启动回填旧日期已展示状态、手动重新选片标记新照片并正确释放旧照片、无家人/亲属标签的人脸照片封顶 55、相册人脸识别优先队列、扣分审核的弃片/以上全弃片/优质片 +20/历史撤销、选片库未确认不进相框候选/确认/以上全部确认/移除/历史撤销、坚果云数据库备份/版本元数据/恢复、推理线程数设置与上限校验、无任务时释放人脸模型并保持释放**、电子相框 WebDAV 密码掩码与保留、未来 30 天生成、4bpp 字节数与调色板、过期清理、不创建留白文件、AI 可用时段与手动覆盖、人物关系上下文、日志最新在前、全类型任务进度、自动调度、日志简洁/调试模式、数据库断连/恢复检测、页面与静态资源、旧版数据库结构自动迁移等（当前共 **264** 项）。测试完成后删除测试卷、测试相册与 mock 容器，回到干净状态（并移除测试用的 `INKPICK_FACE_MOCK=1`）：

```bash
docker rm -f inkpick-mock-vlm inkpick-mock-webdav
docker compose down -v
rm -rf albums/test_family albums/test_trip albums/test_dedupe
sed -i '/^INKPICK_FACE_MOCK=1$/d' .env   # 或者手工删除/设回 0
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

## 开源许可与致谢

本项目以 **MIT License** 发布，详见 [LICENSE](LICENSE)；上游项目与数据来源声明见 [NOTICE.md](NOTICE.md)。

- **InkTime**（<https://github.com/dai-hongtao/InkTime>，MIT License，Copyright (c) 2025 dai-hongtao）：InkPick 的照片分析流程、打分与一句话文案提示词、默认评分参数、离线中文城市库、选片规则（历史上的今天/5 选 1）与 480×700 裁剪 + 100px 底部文案布局均来自或改编自 InkTime。原版权与许可声明已保留在 `LICENSE` 与 `NOTICE.md` 中。ESP32 固件、PCB 硬件设计未包含在本项目中；`.bin` 渲染由 InkPick 按 Waveshare E6 4bpp 规格独立实现。
- **GeoNames**（<https://www.geonames.org/>，© GeoNames contributors，CC BY 4.0）：`data/world_cities_zh.csv` 中的城市数据基于 GeoNames 数据制作。
- **InsightFace**（<https://github.com/deepinsight/insightface>）：本地人脸识别使用 InsightFace Python 包。其**代码**以 MIT License 发布；其**预训练模型**（buffalo_sc / buffalo_s / buffalo_l / antelopev2 等）按上游 README 声明仅限**非商业研究用途**，商业使用需联系 InsightFace 取得授权（`recognition-oss-pack@insightface.ai` 等，以官方最新说明为准）。InkPick 镜像**不随附**这些模型，首次启用/手动下载时从用户配置的加速镜像（默认 `hf-mirror.com` 社区镜像）或 GitHub 官方源下载到数据卷 `/data/models/insightface`；镜像只提供下载加速，不改变模型许可，请自行确认使用场景符合模型许可。
- **OpenDisplay epaper-dithering**（<https://github.com/OpenDisplay/epaper-dithering>，MIT License，Copyright (c) 2026 OpenDisplay.org）：6 色抖动、OKLab 匹配与 DBS 精修；Waveshare 7.3" Spectra 6 实测调色板文件 `data/spectra_7_3_6color_v2.json` 来自该项目示例（见 [`examples/palettes/`](https://github.com/OpenDisplay/epaper-dithering/tree/main/examples/palettes)）。
- **Noto CJK 字体**（Google / Adobe，SIL Open Font License 1.1）：Docker 镜像通过 Debian `fonts-noto-cjk` 包提供中文排版字体，用于电子相框底部文案。
- **第三方运行时组件**：Flask、requests、Pillow、pillow-heif、psycopg2、gunicorn、psutil、NumPy、ONNX Runtime、OpenCV、scikit-image、SciPy、exiftool、PostgreSQL 等遵循各自许可证。

如果你再次分发或以本项目为基础发布新版本，请保留 `LICENSE` 与 `NOTICE.md`，并在说明中注明对 InkTime、GeoNames 与 InsightFace 的致谢；如涉及人脸模型的商业用途，请先取得 InsightFace 模型授权。

## 后续规划（未实现）

- 目前电子相框固定为 Waveshare 7.3 英寸 6 色 480×800 / E6 4bpp；其他尺寸或九色 Spectra 6 面板需要新增调色板与像素打包。
- 已展示照片去重保留“未展示优先；全库未展示候选耗尽/不可用时回退已展示”的兜底；1.7.1 起自动和手动生成都会标记新照片，手动重选的旧照片仅在没有其他日期使用时才释放为未展示。
- 连拍/完全重复去重目前是自动分组与自动选代表；尚未提供解除连拍组、手动指定某张组员作为相框候选的界面按钮。
- ESP32 端如何读取坚果云 WebDAV、何时取文件由使用者固件决定；InkPick 只负责生成并维护日期 `.bin` 文件，不创建或检查留白文件。
- 当前导航分为“照片与人物 / AI 分析 / 输出 / 系统”四组。

## 设计说明与取舍

- **PostgreSQL 而非 SQLite**：满足“数据库也用 Docker 部署”，支持 Web 控制台并发、任务队列与多相册查询；同一套 compose 负责 `inkpick` 与 `inkpick-db` 的连接。
- **单个应用进程**（gunicorn 1 worker + 多线程）：任务管理器与调度器在应用内运行；`--workers 1` 保证不重复执行调度。若未来横向扩容，应把调度/任务拆为独立 worker。
- **模型配置存数据库**：控制台修改后立即生效（下次任务/下次调用），无需重启；`api_key` 在界面和 API 中只返回掩码。
- **提示词可编辑**：默认值从原项目 AST 提取保存于 `data/default_prompts.json`；重启后以数据库 `settings.prompts` 为准，点“填入内置默认”可恢复。
- **相册扫描与任务**：扫描在工作线程任务中进行（除手动“扫描”按钮外不阻塞页面）；照片记录用 `(album_id, path)` 唯一键；文件路径为容器内路径，请保持挂载路径稳定，否则会被视为新照片。
- **原始字段兼容**：保留 InkTime 的 `exif_json`、`raw_json` 与所有主要 EXIF 列；电子相框的选片/裁剪/抖动在服务端完成，输出 E6 `.bin`；ESP32 与 PCB 硬件代码仍不在本项目中。
- **人脸识别为什么单独后台线程**：避免阻塞模型打分的 API 请求队列；默认 2 线程 ONNX 推理（可设 1-16）+ 每张照片前资源采样；人脸识别失败/暂停不影响原有分析流程。无待处理照片时会在 `idle_unload_seconds` 后释放模型，避免空闲常驻内存。
- **人物匹配用最大相似度**：一个宝宝可能有多张不同年龄的人脸，按每张已有样本取最大相似度，比单一脸部均值更宽容；再配合自动聚合与手动合并，避免跨年龄误判。
- **人脸模型不随镜像分发**：模型体积大且许可有限制；改为首次启用时下载到 `/data`，默认不启用时不会占用空间。
