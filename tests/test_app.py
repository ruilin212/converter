"""converter 全栈版测试：用 Flask test client + 临时 SQLite 数据库。"""
import json
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


@pytest.fixture()
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    app = create_app(db_path=path)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c
    os.unlink(path)


def convert(c, category, amount, from_unit, to_unit, **extra):
    return c.post("/api/convert", json={
        "category": category, "amount": amount,
        "from": from_unit, "to": to_unit, **extra})


def test_length_convert_and_history(client):
    r = convert(client, "length", 1, "km", "m")
    assert r.status_code == 200
    data = r.get_json()
    assert data["result"] == pytest.approx(1000)
    hist = client.get("/api/history").get_json()
    assert len(hist) == 1 and hist[0]["category"] == "length"
    assert hist[0]["result"] == pytest.approx(1000)


def test_temperature_convert(client):
    r = convert(client, "temperature", 25, "C", "F")
    assert r.status_code == 200
    assert r.get_json()["result"] == pytest.approx(77)


def test_new_units_area_volume_speed_data(client):
    assert convert(client, "area", 1, "ha", "m2").get_json()["result"] == pytest.approx(10000)
    assert convert(client, "volume", 1, "m3", "L").get_json()["result"] == pytest.approx(1000)
    assert convert(client, "speed", 36, "km/h", "m/s").get_json()["result"] == pytest.approx(10)
    assert convert(client, "data", 1, "GB", "MB").get_json()["result"] == pytest.approx(1024)


def test_currency_with_manual_rate(client):
    r = convert(client, "currency", 100, "CNY", "USD", rate=0.14)
    assert r.status_code == 200
    data = r.get_json()
    assert data["result"] == pytest.approx(14)
    assert data["source"] == "fixed"


def test_currency_without_rate_fails_gracefully(client, monkeypatch):
    # 模拟在线汇率接口失败，且无缓存：应返回 502，而不是假装成功
    import app as app_module
    monkeypatch.setattr(app_module, "requests", _FailingRequests())
    r = convert(client, "currency", 100, "CNY", "USD")
    assert r.status_code == 502


class _FailingRequests:
    def get(self, *a, **kw):
        raise ConnectionError("no network")


def test_invalid_category_and_unit(client):
    assert convert(client, "nope", 1, "m", "ft").status_code == 400
    assert convert(client, "length", 1, "m", "parsec").status_code == 400
    assert convert(client, "length", "abc", "m", "ft").status_code == 400


def test_rates_override_then_convert_uses_it(client):
    r = client.post("/api/rates/override", json={
        "base": "CNY", "from": "CNY", "to": "USD", "rate": 0.15})
    assert r.status_code == 201
    r = convert(client, "currency", 100, "CNY", "USD")
    assert r.status_code == 200
    assert r.get_json()["result"] == pytest.approx(15)
    assert r.get_json()["source"] == "manual"


def test_history_clear_and_delete_one(client):
    convert(client, "length", 1, "m", "cm")
    convert(client, "weight", 1, "kg", "g")
    assert len(client.get("/api/history").get_json()) == 2
    first = client.get("/api/history").get_json()[0]
    assert client.delete(f"/api/history/{first['id']}").status_code == 200
    assert len(client.get("/api/history").get_json()) == 1
    assert client.delete("/api/history").status_code == 200
    assert client.get("/api/history").get_json() == []


def test_favorites_add_list_delete_and_duplicate(client):
    r = client.post("/api/favorites", json={
        "category": "length", "from": "m", "to": "ft"})
    assert r.status_code == 201
    fav_id = r.get_json()["id"]
    assert client.post("/api/favorites", json={
        "category": "length", "from": "m", "to": "ft"}).status_code == 409
    assert len(client.get("/api/favorites").get_json()) == 1
    assert client.delete(f"/api/favorites/{fav_id}").status_code == 200
    assert client.get("/api/favorites").get_json() == []


def test_stats(client):
    convert(client, "length", 1, "m", "cm")
    convert(client, "length", 2, "m", "cm")
    convert(client, "weight", 1, "kg", "g")
    stats = client.get("/api/stats").get_json()
    assert stats["total"] == 3
    by_cat = {x["category"]: x["c"] for x in stats["by_category"]}
    assert by_cat == {"length": 2, "weight": 1}
    assert stats["top_pairs"][0]["c"] == 2


def test_rates_uses_stale_cache_when_online_fails(client, monkeypatch):
    import app as app_module
    import sqlite3
    client.get("/api/stats")  # 先触发一次请求，让应用创建数据库表
    # 先往缓存里写一条过期（2 小时前）的汇率
    from datetime import datetime, timedelta, timezone
    fetched = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    conn = sqlite3.connect(client.application.config["DB_PATH"])
    conn.execute(
        "INSERT INTO rates_cache (base, rates_json, rate_date, fetched_at)"
        " VALUES (?, ?, ?, ?)",
        ("CNY", json.dumps({"USD": 0.14, "CNY": 1}), "2026-12-05", fetched))
    conn.commit()
    conn.close()
    monkeypatch.setattr(app_module, "requests", _FailingRequests())
    r = client.get("/api/rates?base=CNY")
    assert r.status_code == 200
    data = r.get_json()
    assert data["stale"] is True
    assert data["rates"]["USD"] == pytest.approx(0.14)
    assert data["rate_date"] == "2026-12-05"


def test_index_page_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "换算小工具" in r.get_data(as_text=True)
