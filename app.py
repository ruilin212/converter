"""换算小工具 · 全栈版

后端：Python 3 + Flask + SQLite（标准库 sqlite3）
- GET  /api/rates?base=CNY        汇率：在线获取并缓存 1 小时，失败时返回过期缓存并标注 stale
- POST /api/rates/override        手动汇率（存入数据库，优先于缓存汇率）
- POST /api/convert               换算（货币/长度/重量/温度/面积/体积/速度/数据量），结果写入历史
- GET  /api/history               换算历史（?limit=50）
- DELETE /api/history             清空历史
- DELETE /api/history/<id>        删除单条历史
- GET/POST/DELETE /api/favorites  收藏的换算组合
- GET  /api/stats                 统计：总数、各类别次数、最常用组合
- GET  /                         前端页面（static/index.html）

汇率说明：汇率来自 exchangerate-api.com 免费接口，每次返回都带上
rate_date（接口给出的日期）和 fetched_at（本次获取时间），过期缓存
会明确标注 stale: true，绝不把过期汇率冒充实时牌价。
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, g, jsonify, request, send_from_directory

RATES_TTL = timedelta(hours=1)          # 汇率缓存有效期
RATES_URL = "https://api.exchangerate-api.com/v4/latest/{base}"
CURRENCIES = ["CNY", "USD", "EUR", "JPY", "HKD", "GBP",
              "KRW", "TWD", "AUD", "CAD", "SGD", "THB"]

# 单位表：以基准单位为 1 的换算系数
LINEAR_UNITS = {
    "length": {  # 基准：米
        "m": ("米", 1), "km": ("千米", 1000), "cm": ("厘米", 0.01),
        "mm": ("毫米", 0.001), "mi": ("英里", 1609.344),
        "yd": ("码", 0.9144), "ft": ("英尺", 0.3048),
        "in": ("英寸", 0.0254), "nmi": ("海里", 1852),
    },
    "weight": {  # 基准：千克
        "kg": ("千克", 1), "g": ("克", 0.001), "t": ("吨", 1000),
        "mg": ("毫克", 0.000001), "jin": ("斤", 0.5), "liang": ("两", 0.05),
        "lb": ("磅", 0.45359237), "oz": ("盎司", 0.028349523125),
    },
    "area": {  # 基准：平方米
        "m2": ("平方米", 1), "km2": ("平方千米", 1_000_000),
        "cm2": ("平方厘米", 0.0001), "ha": ("公顷", 10_000),
        "mu": ("亩", 666.6666667), "ft2": ("平方英尺", 0.09290304),
        "ac": ("英亩", 4046.8564224),
    },
    "volume": {  # 基准：升
        "L": ("升", 1), "mL": ("毫升", 0.001), "m3": ("立方米", 1000),
        "gal": ("加仑（美）", 3.785411784), "qt": ("夸脱（美）", 0.946352946),
        "cup": ("杯（美）", 0.2365882365),
    },
    "speed": {  # 基准：米/秒
        "m/s": ("米/秒", 1), "km/h": ("千米/时", 1 / 3.6),
        "mph": ("英里/时", 0.44704), "kn": ("节", 0.5144444444),
    },
    "data": {  # 基准：字节
        "B": ("字节", 1), "KB": ("KB", 1024), "MB": ("MB", 1024 ** 2),
        "GB": ("GB", 1024 ** 3), "TB": ("TB", 1024 ** 4),
        "Kb": ("千比特", 125), "Mb": ("兆比特", 125_000),
    },
}
TEMPERATURES = {"C": "摄氏度 °C", "F": "华氏度 °F", "K": "开尔文 K"}
CATEGORIES = ["currency", *LINEAR_UNITS, "temperature"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS rates_cache (
    base TEXT PRIMARY KEY,
    rates_json TEXT NOT NULL,
    rate_date TEXT,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS manual_rates (
    base TEXT NOT NULL,
    from_unit TEXT NOT NULL,
    to_unit TEXT NOT NULL,
    rate REAL NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (base, from_unit, to_unit)
);
CREATE TABLE IF NOT EXISTS conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    amount REAL NOT NULL,
    from_unit TEXT NOT NULL,
    to_unit TEXT NOT NULL,
    result REAL NOT NULL,
    rate REAL,
    source TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS favorites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    from_unit TEXT NOT NULL,
    to_unit TEXT NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (category, from_unit, to_unit)
);
"""


def create_app(db_path=None, test_config=None):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config["DB_PATH"] = db_path or os.environ.get(
        "CONVERTER_DB",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "data", "converter.db"))

    def get_db():
        if "db" not in g:
            os.makedirs(os.path.dirname(app.config["DB_PATH"]) or ".",
                        exist_ok=True)
            conn = sqlite3.connect(app.config["DB_PATH"])
            conn.row_factory = sqlite3.Row
            conn.executescript(SCHEMA)
            g.db = conn
        return g.db

    @app.teardown_appcontext
    def close_db(exc=None):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    # ---------- 换算核心（纯函数，便于测试） ----------
    def convert_value(category, amount, from_unit, to_unit, rate=None):
        """返回 (result, rate, formula)。rate 仅货币用。"""
        if category == "temperature":
            if from_unit not in TEMPERATURES or to_unit not in TEMPERATURES:
                raise ValueError("不支持的温度单位")
            c = {"C": amount, "F": (amount - 32) * 5 / 9,
                 "K": amount - 273.15}[from_unit]
            result = {"C": c, "F": c * 9 / 5 + 32, "K": c + 273.15}[to_unit]
            return result, None, f"{amount} {from_unit} → {result} {to_unit}"
        if category == "currency":
            if from_unit not in CURRENCIES or to_unit not in CURRENCIES:
                raise ValueError("不支持的货币代码")
            if from_unit == to_unit:
                return amount, 1.0, "同一币种"
            if rate is None:
                raise ValueError("缺少汇率")
            return amount * rate, rate, f"1 {from_unit} = {rate} {to_unit}"
        table = LINEAR_UNITS.get(category)
        if table is None or from_unit not in table or to_unit not in table:
            raise ValueError("不支持的单位或类别")
        r = table[from_unit][1] / table[to_unit][1]
        return amount * r, r, f"1 {from_unit} = {r} {to_unit}"

    # ---------- 汇率 ----------
    def fetch_rates_online(base):
        resp = requests.get(RATES_URL.format(base=base), timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if not data.get("rates"):
            raise ValueError("接口未返回汇率")
        return data["rates"], data.get("date", "")

    def get_rates(base):
        """返回 (rates, rate_date, fetched_at, stale, source)。"""
        db = get_db()
        row = db.execute(
            "SELECT rates_json, rate_date, fetched_at FROM rates_cache "
            "WHERE base = ?", (base,)).fetchone()
        now = datetime.now(timezone.utc)
        if row:
            fetched = datetime.fromisoformat(row["fetched_at"])
            if now - fetched < RATES_TTL:
                return json.loads(row["rates_json"]), row["rate_date"], \
                    row["fetched_at"], False, "cache"
        try:
            rates, rate_date = fetch_rates_online(base)
        except Exception:
            if row:  # 在线失败：返回过期缓存并标注
                return json.loads(row["rates_json"]), row["rate_date"], \
                    row["fetched_at"], True, "stale-cache"
            raise
        fetched_at = now.isoformat()
        db.execute(
            "INSERT INTO rates_cache (base, rates_json, rate_date, fetched_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT(base) DO UPDATE SET"
            " rates_json=excluded.rates_json, rate_date=excluded.rate_date,"
            " fetched_at=excluded.fetched_at",
            (base, json.dumps(rates), rate_date, fetched_at))
        db.commit()
        return rates, rate_date, fetched_at, False, "online"

    # ---------- 路由 ----------
    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/api/rates")
    def rates():
        base = request.args.get("base", "CNY").upper()
        if base not in CURRENCIES:
            return jsonify({"error": "不支持的基准货币"}), 400
        try:
            r, rate_date, fetched_at, stale, source = get_rates(base)
        except Exception as exc:  # noqa: BLE001 - 向前端说明失败原因
            return jsonify({"error": f"汇率获取失败：{exc}，请手动输入汇率",
                            "stale": True}), 502
        db = get_db()
        manual = db.execute(
            "SELECT from_unit, to_unit, rate FROM manual_rates "
            "WHERE base = ?", (base,)).fetchall()
        return jsonify({
            "base": base, "rates": r, "rate_date": rate_date,
            "fetched_at": fetched_at, "stale": stale, "source": source,
            "currencies": CURRENCIES,
            "manual_rates": [dict(m) for m in manual],
        })

    @app.route("/api/rates/override", methods=["POST"])
    def rates_override():
        data = request.get_json(force=True, silent=True) or {}
        base = str(data.get("base", "CNY")).upper()
        from_unit, to_unit = data.get("from"), data.get("to")
        try:
            rate = float(data.get("rate"))
        except (TypeError, ValueError):
            return jsonify({"error": "rate 必须是一个大于 0 的数字"}), 400
        if base not in CURRENCIES or from_unit not in CURRENCIES \
                or to_unit not in CURRENCIES or rate <= 0:
            return jsonify({"error": "币种不支持或汇率无效"}), 400
        db = get_db()
        db.execute(
            "INSERT INTO manual_rates (base, from_unit, to_unit, rate, created_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(base, from_unit, to_unit)"
            " DO UPDATE SET rate=excluded.rate, created_at=excluded.created_at",
            (base, from_unit, to_unit, rate,
             datetime.now(timezone.utc).isoformat()))
        db.commit()
        return jsonify({"ok": True, "base": base, "from": from_unit,
                        "to": to_unit, "rate": rate}), 201

    @app.route("/api/convert", methods=["POST"])
    def convert():
        data = request.get_json(force=True, silent=True) or {}
        category = data.get("category")
        try:
            amount = float(data.get("amount"))
        except (TypeError, ValueError):
            return jsonify({"error": "amount 必须是一个数字"}), 400
        from_unit, to_unit = data.get("from"), data.get("to")
        if category not in CATEGORIES:
            return jsonify({"error": "不支持的换算类别"}), 400

        rate = data.get("rate")  # 前端可传手动汇率
        source = "fixed"
        if category == "currency":
            db = get_db()
            if rate is None:
                m = db.execute(
                    "SELECT rate FROM manual_rates WHERE base=? AND "
                    "from_unit=? AND to_unit=?",
                    ("CNY", from_unit, to_unit)).fetchone()
                if m:
                    rate, source = m["rate"], "manual"
            if rate is None and from_unit != to_unit:
                try:
                    rates, rate_date, _f, stale, _s = get_rates("CNY")
                    rate = rates[to_unit] / rates[from_unit]
                    source = "stale-cache" if stale else "online"
                except Exception as exc:  # noqa: BLE001
                    return jsonify({"error": f"汇率不可用：{exc}"}), 502
            if rate is not None:
                try:
                    rate = float(rate)
                except (TypeError, ValueError):
                    return jsonify({"error": "汇率无效"}), 400
                if rate <= 0:
                    return jsonify({"error": "汇率必须大于 0"}), 400
        try:
            result, used_rate, formula = convert_value(
                category, amount, from_unit, to_unit, rate)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        db = get_db()
        cur = db.execute(
            "INSERT INTO conversions (category, amount, from_unit, to_unit,"
            " result, rate, source, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (category, amount, from_unit, to_unit, result, used_rate, source,
             datetime.now(timezone.utc).isoformat()))
        db.commit()
        return jsonify({"category": category, "amount": amount,
                        "from": from_unit, "to": to_unit, "result": result,
                        "rate": used_rate, "formula": formula,
                        "source": source, "history_id": cur.lastrowid})

    @app.route("/api/history")
    def history():
        limit = request.args.get("limit", 50, type=int)
        limit = max(1, min(limit, 200))
        rows = get_db().execute(
            "SELECT * FROM conversions ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.route("/api/history", methods=["DELETE"])
    def clear_history():
        get_db().execute("DELETE FROM conversions")
        get_db().commit()
        return jsonify({"ok": True})

    @app.route("/api/history/<int:conv_id>", methods=["DELETE"])
    def delete_history(conv_id):
        db = get_db()
        cur = db.execute("DELETE FROM conversions WHERE id = ?", (conv_id,))
        db.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "记录不存在"}), 404
        return jsonify({"ok": True})

    @app.route("/api/favorites", methods=["GET", "POST"])
    def favorites():
        db = get_db()
        if request.method == "GET":
            rows = db.execute(
                "SELECT * FROM favorites ORDER BY id DESC").fetchall()
            return jsonify([dict(r) for r in rows])
        data = request.get_json(force=True, silent=True) or {}
        category, from_unit, to_unit = (data.get("category"),
                                        data.get("from"), data.get("to"))
        if category not in CATEGORIES or not from_unit or not to_unit:
            return jsonify({"error": "类别或单位无效"}), 400
        cur = db.execute(
            "INSERT OR IGNORE INTO favorites (category, from_unit, to_unit,"
            " label, created_at) VALUES (?, ?, ?, ?, ?)",
            (category, from_unit, to_unit, data.get("label", ""),
             datetime.now(timezone.utc).isoformat()))
        db.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "已收藏过该组合"}), 409
        return jsonify({"ok": True, "id": cur.lastrowid}), 201

    @app.route("/api/favorites/<int:fav_id>", methods=["DELETE"])
    def delete_favorite(fav_id):
        db = get_db()
        cur = db.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
        db.commit()
        if cur.rowcount == 0:
            return jsonify({"error": "收藏不存在"}), 404
        return jsonify({"ok": True})

    @app.route("/api/stats")
    def stats():
        db = get_db()
        total = db.execute("SELECT COUNT(*) c FROM conversions").fetchone()["c"]
        by_cat = db.execute(
            "SELECT category, COUNT(*) c FROM conversions GROUP BY category"
        ).fetchall()
        top = db.execute(
            "SELECT category, from_unit, to_unit, COUNT(*) c FROM conversions"
            " GROUP BY category, from_unit, to_unit ORDER BY c DESC LIMIT 5"
        ).fetchall()
        return jsonify({"total": total,
                        "by_category": [dict(r) for r in by_cat],
                        "top_pairs": [dict(r) for r in top]})

    @app.route("/api/units")
    def units():
        out = {}
        for cat, table in LINEAR_UNITS.items():
            out[cat] = {k: v[0] for k, v in table.items()}
        out["temperature"] = TEMPERATURES
        out["currency"] = {c: c for c in CURRENCIES}
        return jsonify(out)

    if test_config:
        app.config.update(test_config)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=True)
