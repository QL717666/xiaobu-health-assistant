---
title: 小步 · 校园生活健康助手
emoji: 🐰
colorFrom: green
colorTo: mint
sdk: docker
app_port: 7860
pinned: false
---

# 小步 · 校园生活健康助手

面向大学生的「天气-日程-健康」联动主动提醒智能体（《人工智能导论》课程设计）。

## 功能

- 天气查询与降温/降雨/高温/大风提醒（和风天气 + Open-Meteo 双源）
- 自然语言日程增改查、定时提醒、每日 21:00 简报
- 健康与校园知识问答（8 个知识域、约 4 万字，BM25 检索并标注来源）
- 学术/AI 概念问答、心理健康危机转介（12356）

## 部署（Hugging Face Spaces）

1. 新建一个 Space，SDK 选 **Docker**，模板选 **Blank**；
2. 上传本目录全部文件（`.env` 不要上传）；
3. 在 Space 的 **Settings → Variables and secrets** 里添加：
   - `DEEPSEEK_API_KEY`（必填，Secret）
   - `QWEATHER_KEY`、`QWEATHER_HOST`（可选，不填则自动用 Open-Meteo）
4. 等待构建完成，访问 Space 页面即可（地址形如 `https://<用户名>-<空间名>.hf.space`）。

## 本地运行

```bash
python run.py
# 打开 http://127.0.0.1:8765
```

无第三方依赖，Python 3.9+ 即可运行。
