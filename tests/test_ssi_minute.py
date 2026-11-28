"""Sổ lệnh SSI lấy mẫu mỗi phút, và quy tắc "ngày SSI không làm mốc cho ngày NEO"."""
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from analytics.baseline import detect_anomalies_tod  # noqa: E402
from data import ssi  # noqa: E402
from data.storage import _connect, live_stamp  # noqa: E402
from finance.liquidity import add_liquidity_metrics  # noqa: E402


def _make_db(tmp_path, rows):
    db = tmp_path / "m.db"
    con = sqlite3.connect(db)
    cols = ssi.SSI_QUOTE_COLS
    con.execute("CREATE TABLE ssi_quotes (ts TEXT, symbol TEXT, " + ", ".join(f"{c} REAL" for c in cols) + ")")
    for ts, sym, bid in rows:
        vals = [bid, bid - 50, bid - 100, 1000, 2000, 3000, bid + 50, bid + 100, bid + 150, 1100, 2100, 3100]
        con.execute(f"INSERT INTO ssi_quotes VALUES (?,?,{','.join('?' * 12)})", (ts, sym, *vals))
    con.commit()
    con.close()
    return db


def test_minute_sampling_takes_latest_bar_not_after_mark_and_drops_stale(tmp_path):
    d = "2026-11-12"
    rows = [
        (f"{d}T09:15:55+07:00", "AAA", 20000), (f"{d}T09:16:00+07:00", "AAA", 20100),   # đúng phút: lấy 20100
        (f"{d}T09:16:05+07:00", "AAA", 20200),                                           # sau phút 09:16: không dùng cho 09:16
        (f"{d}T09:16:55+07:00", "AAA", 20300),                                           # phút 09:17: lấy 20300
        (f"{d}T10:00:00+07:00", "AAA", 20500),                                           # 10:00; sau đó im lặng >60 giây
    ]
    out = ssi.load_ssi_minute_quotes(_make_db(tmp_path, rows), [d]).set_index("ts")
    t = lambda hm: pd.Timestamp(f"{d} {hm}:00", tz="Asia/Ho_Chi_Minh")  # noqa: E731
    assert out.loc[t("09:16"), "bid_px1"] == 20100
    assert out.loc[t("09:17"), "bid_px1"] == 20300
    assert t("10:00") in out.index and out.loc[t("10:00"), "bid_px1"] == 20500
    assert t("10:02") not in out.index                                                    # quá 60 giây không có thanh mới: bỏ, không điền
    assert t("09:15") not in out.index                                                    # chỉ các phút có lần chụp NEO (từ 09:16)


AT = lambda d, hms: pd.Timestamp(f"{d} {hms}", tz="Asia/Ho_Chi_Minh")  # noqa: E731


def _add_bar(db, ts, symbol="AAA", bid=20000.0):
    """Thêm một thanh như bộ ghi SSI (tạo đủ bảng nếu chưa có)."""
    row = {"ts": ts, "symbol": symbol, "bid_px1": bid, "bid_qty1": 100.0, "ask_px1": bid + 50, "ask_qty1": 200.0}
    conn = _connect(db)
    with conn:
        conn.execute(f"INSERT INTO ssi_quotes ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", list(row.values()))
    conn.close()


def test_a_minute_appears_only_after_data_reaches_it(tmp_path):
    d, db = "2026-11-30", tmp_path / "m.db"
    for hms in ("09:59:55", "10:00:00", "10:00:05"):
        _add_bar(db, f"{d}T{hms}+07:00")
    got = ssi.load_ssi_minute_quotes(db, [d])["ts"]
    assert got.max() == AT(d, "10:00:00")                       # đang giữa phút 10:00-10:01: chưa hiện 10:01
    _add_bar(db, f"{d}T10:00:55+07:00")
    assert ssi.load_ssi_minute_quotes(db, [d])["ts"].max() == AT(d, "10:00:00")
    _add_bar(db, f"{d}T10:01:00+07:00", bid=20100.0)
    out = ssi.load_ssi_minute_quotes(db, [d]).set_index("ts")
    assert out.index.max() == AT(d, "10:01:00") and out.loc[AT(d, "10:01:00"), "bid_px1"] == 20100.0


@pytest.mark.parametrize("last,shown", [("11:29:30", "11:29:00"), ("11:29:50", "11:30:00"), ("11:29:55", "11:30:00")])
def test_last_morning_minute_does_not_wait_for_the_afternoon(tmp_path, last, shown):
    d, db = "2026-11-30", tmp_path / "m.db"
    for hms in ("11:28:55", "11:29:00", last):                  # bộ ghi không ghi thanh trong giờ nghỉ trưa
        _add_bar(db, f"{d}T{hms}+07:00")
    assert ssi.load_ssi_minute_quotes(db, [d])["ts"].max() == AT(d, shown)


def test_each_day_is_cut_at_its_own_latest_bar(tmp_path):
    db = tmp_path / "m.db"
    _add_bar(db, "2026-11-27T14:59:55+07:00")
    _add_bar(db, "2026-11-27T14:30:00+07:00")
    _add_bar(db, "2026-11-30T09:17:30+07:00")
    _add_bar(db, "2026-11-30T09:17:00+07:00")
    got = ssi.load_ssi_minute_quotes(db, ["2026-11-27", "2026-11-30"])["ts"]
    assert got[got.dt.day == 27].max() == AT("2026-11-27", "14:30:00") and got[got.dt.day == 30].max() == AT("2026-11-30", "09:17:00")


def test_live_stamp_moves_once_per_finished_ssi_minute(tmp_path):
    d, db = "2026-11-30", tmp_path / "m.db"
    _add_bar(db, f"{d}T10:00:00+07:00")
    first = live_stamp(db)
    _add_bar(db, f"{d}T10:00:05+07:00")
    _add_bar(db, f"{d}T10:00:55+07:00")
    assert live_stamp(db) == first                               # thanh 5 giây trong cùng phút: không chạy lại trang
    _add_bar(db, f"{d}T10:01:00+07:00")
    second = live_stamp(db)
    assert second != first
    _add_bar(db, f"{d}T11:29:00+07:00")
    third = live_stamp(db)
    _add_bar(db, f"{d}T11:29:55+07:00")
    assert live_stamp(db) != third                               # phút 11:30 vừa trọn: chạy lại một lần nữa


def test_live_stamp_ignores_ssi_on_a_day_neo_is_recording(tmp_path):
    d, db = "2026-11-30", tmp_path / "m.db"
    _add_bar(db, f"{d}T10:00:00+07:00")
    conn = _connect(db)
    with conn:
        conn.execute("INSERT INTO quotes (ts, symbol) VALUES (?, ?)", (f"{d}T10:00:00+07:00", "AAA"))
    conn.close()
    first = live_stamp(db)
    _add_bar(db, f"{d}T10:01:00+07:00")
    assert live_stamp(db) == first                               # ngày có NEO dùng NEO, thanh SSI mới không đổi gì trên trang


def test_columns_without_ssi_source_are_absent():
    cols = set(ssi.SSI_QUOTE_COLS)
    assert "last_px" not in cols and "total_vol" not in cols   # SSI không có: để trống khi chuẩn hóa, không đoán


def _frame(days, depth_by_day):
    rows = []
    for d in days:
        for m in range(60):
            ts = pd.Timestamp(f"{d} 10:{m:02d}:00", tz="Asia/Ho_Chi_Minh")
            rows.append({"ts": ts, "symbol": "AAA", "bid_px1": 20000.0, "ask_px1": 20050.0,
                         "bid_px2": 19950.0, "ask_px2": 20100.0, "bid_px3": 19900.0, "ask_px3": 20150.0,
                         "bid_qty1": depth_by_day[d], "ask_qty1": depth_by_day[d], "bid_qty2": depth_by_day[d],
                         "ask_qty2": depth_by_day[d], "bid_qty3": depth_by_day[d], "ask_qty3": depth_by_day[d],
                         "last_px": 20000.0, "total_vol": float(m * 1000)})
    return add_liquidity_metrics(pd.DataFrame(rows))


def test_excluded_day_is_not_baseline_and_empty_exclusion_changes_nothing():
    days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]
    depth = {"2026-11-02": 1000, "2026-11-03": 2000, "2026-11-04": 9000, "2026-11-05": 1000}
    df = _frame(days, depth)
    plain = detect_anomalies_tod(df, min_sessions=2)      # 4 phiên: đặt min 2 để kiểm cơ chế loại ngày (mặc định là 5)
    same = detect_anomalies_tod(df, min_sessions=2, no_baseline_days=set())
    pd.testing.assert_frame_equal(plain, same, check_exact=True)                 # rỗng: y hệt trước đây
    excl = detect_anomalies_tod(df, min_sessions=2, no_baseline_days={pd.Timestamp("2026-11-04").date()})
    d5 = lambda x: x[x["ts"].dt.date == pd.Timestamp("2026-11-05").date()]       # noqa: E731
    assert d5(plain)["n_base_sessions"].dropna().iloc[0] == 3
    assert d5(excl)["n_base_sessions"].dropna().iloc[0] == 2                      # ngày loại không làm mốc
    assert d5(excl)["base_depth"].dropna().iloc[0] < d5(plain)["base_depth"].dropna().iloc[0]   # mốc không còn ngày 9000
    d4 = excl[excl["ts"].dt.date == pd.Timestamp("2026-11-04").date()]
    assert d4["n_base_sessions"].dropna().iloc[0] == 2                            # chính ngày loại vẫn được so với mốc
