# 换算小工具 · 全栈版

货币 / 长度 / 重量 / 温度 / 面积 / 体积 / 速度 / 数据量换算。

技术栈：**Python 3 + Flask + SQLite**（后端）+ 原生 HTML / CSS / JavaScript（前端，无构建步骤）。

## 功能

- **8 类换算**：货币（12 种）、长度、重量、温度、面积、体积、速度、数据量
  - 货币汇率优先从 exchangerate-api.com 免费接口获取（以 CNY 为基准）
  - 后端把汇率缓存进 SQLite，**有效期 1 小时**；过期后重新获取
  - 在线获取失败时返回过期缓存并明确标注 `stale: true`，页面显示“过期缓存，仅供参考”；完全没有缓存时返回 502 并提示手动输入汇率，**绝不把过期数字冒充实时牌价**
  - 支持手动汇率：`POST /api/rates/override`，存入数据库，换算时优先使用
- **换算历史**：每次换算都存入 SQLite，可查看最近记录、删除单条、清空全部
- **收藏**：收藏常用换算组合（类别 + 单位对），一点即用，重复收藏会返回 409
- **使用统计**：累计次数、各类别次数柱状图、最常用换算组合
- 前端已拆分为 `static/index.html` + `static/app.js` + `static/style.css`，通过 API 与后端通信

## API 一览

| 接口 | 说明 |
| --- | --- |
| `GET /` | 前端页面 |
| `GET /api/units` | 全部单位表 |
| `GET /api/rates?base=CNY` | 汇率（含 `rate_date`、`fetched_at`、`stale`、`source`） |
| `POST /api/rates/override` | 手动汇率 `{base, from, to, rate}` |
| `POST /api/convert` | 换算 `{category, amount, from, to, rate?}`，结果写入历史 |
| `GET /api/history?limit=50` | 换算历史 |
| `DELETE /api/history` / `DELETE /api/history/<id>` | 清空 / 删除单条历史 |
| `GET` / `POST /api/favorites`、`DELETE /api/favorites/<id>` | 收藏管理 |
| `GET /api/stats` | 统计 |

## 运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
# 打开 http://127.0.0.1:5000
```

数据库默认在 `data/converter.db`（已加入 `.gitignore`，不入库），可用环境变量 `CONVERTER_DB` 指定其他路径。

## 测试

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest tests/ -q
# 12 passed
```

测试用 Flask test client + 临时 SQLite 数据库，覆盖：长度/温度/面积/体积/速度/数据量换算、手动汇率、在线失败时返回 502、过期缓存标注、历史增删清、收藏去重、使用统计、首页服务。

## 关于汇率

汇率来自 exchangerate-api.com 的免费接口，每次返回都带 `rate_date`（接口给出的日期）和 `fetched_at`（获取时间）。汇率会随市场波动，本工具不保证实时准确，涉及付款请以银行实际牌价为准。

## 作者

Terry — X: [@skyxxzam](https://x.com/skyxxzam) — skyxxzam@gmail.com
