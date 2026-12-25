# data/ 说明与来源

- `default_prompts.json`：从 InkTime `analyze_photos.py` 的 `call_vlm()` / `generate_side_caption()` 中提取的默认 system/user 提示词，用于在控制台展示与恢复默认。
  - 来源：<https://github.com/dai-hongtao/InkTime>，MIT License，Copyright (c) 2025 dai-hongtao。
- `world_cities_zh.csv`：离线中文城市名索引，复制自 InkTime 的 `data/world_cities_zh.csv`；城市数据基于 GeoNames 数据制作（© GeoNames contributors，CC BY 4.0，<https://creativecommons.org/licenses/by/4.0/>）。字段：`geonameid,lat,lon,country_code,name_en,name_zh`。

完整声明见仓库根目录的 [NOTICE.md](../NOTICE.md) 与 [LICENSE](../LICENSE)。
