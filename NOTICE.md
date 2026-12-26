# Notices and Attribution / 开源致谢

InkPick（墨选）是对开源项目 InkTime 照片分析部分的重构，使用了其代码思路、提示词和数据。以下声明与致谢适用于本项目：

## InkTime

- 项目：**InkTime · 墨水屏回忆相框**
- 仓库：<https://github.com/dai-hongtao/InkTime>
- 作者与版权：Copyright (c) 2025 dai-hongtao
- 许可证：MIT License（许可全文保留在仓库根目录 [LICENSE](LICENSE) 中）
- 本项目使用/改编的内容：
  - 照片分析流程（图片预处理、EXIF/GPS 读取、VLM 打分与描述、一句话文案、离线城市匹配、异地加分）；
  - 内置的「值得回忆度 / 美观程度」打分系统提示词与「一句话文案」系统提示词（system + user）；
  - 默认评分与后处理参数（并发、超时、冷却、温度、图片长边、JPEG 质量、城市匹配参数、常驻地与异地加分等）；
  - 离线中文城市名索引 `data/world_cities_zh.csv`；
  - 电子相框的“历史上的今天”选片规则（阈值、5 张候选后随机 1 张、365 天回溯、全局兜底）与 480×700 照片 + 100px 底部文案布局；
  - 部分实现思路与配置字段。
- 本项目**未包含** InkTime 的 ESP32 固件、PCB/硬件设计及原来的 WebUI 代码；`.bin` 渲染由 InkPick 按 Waveshare E6 4bpp 规格独立实现。
- 依据 MIT License，原版权声明与许可声明已保留，详见 [LICENSE](LICENSE)。本项目新增的 Docker 封装、PostgreSQL 存储、任务队列/调度、Web 控制台、模型渠道管理、多相册挂载等为新增或重写内容。

## GeoNames

- 项目：**GeoNames**
- 网站：<https://www.geonames.org/>
- 版权：© GeoNames contributors
- 许可证：[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/)
- 使用内容：`data/world_cities_zh.csv` 中的离线中文城市索引基于 GeoNames 数据制作（该文件复制自 InkTime 的 `data/` 目录）。

## InsightFace（人脸识别）

- 项目：**InsightFace**（<https://github.com/deepinsight/insightface>）
- 使用内容：`insightface` Python 包（2.2）；本地人脸检测/识别使用 `buffalo_sc`、`buffalo_s`、`buffalo_l`、`antelopev2` 等模型包。
- 代码许可证：**MIT License**（见上游项目 README 的 License 说明）。
- **模型许可证**：上游 README 声明其训练数据及由此训练的模型（包括手动下载/自动下载的模型）**仅限非商业研究用途**；商业使用需向 InsightFace 取得授权（如 open-sourced face recognition models 的联系邮箱 `recognition-oss-pack@insightface.ai`，以官方最新说明为准）。本项目不随镜像分发这些模型，首次启用/手动下载时从用户配置的加速镜像（默认 `hf-mirror.com` 社区镜像）或 GitHub 官方源下载到数据卷 `/data/models/insightface`；镜像只提供下载加速，不改变模型许可。请自行确认使用场景符合模型许可。
- 说明：若需商业部署，请自行替换为获得商业授权的模型/服务，或取得 InsightFace 授权。

## OpenDisplay epaper-dithering

- 项目：**epaper-dithering**（<https://github.com/OpenDisplay/epaper-dithering>）
- 作者与版权：Copyright (c) 2026 OpenDisplay.org
- 许可证：MIT License
- 使用内容：6 色墨水屏抖动、OKLab 感知匹配、Burkes 初始误差扩散与 DBS 精修（`epaper-dithering` 7.1.0）。
- 调色板：`data/spectra_7_3_6color_v2.json` 基于该项目 `examples/palettes/` 中 Waveshare 7.3 英寸 Spectra 6 的实测示例；本项目用它作为默认 6 色调色板，可按自己的屏幕重新测量替换。

## Noto CJK 字体

- 项目：**Noto CJK**（Google / Adobe）
- 许可证：SIL Open Font License 1.1
- 使用方式：Docker 镜像通过 Debian `fonts-noto-cjk` 包提供 Noto Serif/Sans CJK，用于电子相框底部文案；字体文件不随源码仓库分发。

## 第三方运行时组件

本项目运行时使用以下开源软件/镜像，它们遵循各自许可证，镜像构建时会从各自的软件源安装：

- Flask、requests、Pillow、pillow-heif、psycopg2-binary、gunicorn、psutil
- numpy、onnx、onnxruntime、opencv-python、scipy、scikit-image、insightface（见上）
- epaper-dithering 7.1.0（见上）
- exiftool（libimage-exiftool-perl）
- fonts-noto-cjk（见上）
- PostgreSQL 16（`postgres:16-alpine` 镜像）
- 前端为原生 HTML/CSS/JavaScript，无外部运行时依赖
