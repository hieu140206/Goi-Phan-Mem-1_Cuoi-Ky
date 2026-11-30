"""Giá khớp, chỉ số, trần sàn, nước ngoài từ luồng SSI (bộ ghi -> bảng ssi_live, ssi_index_ticks -> Tổng quan và Chi tiết mã).

Tin dựng theo định dạng trong tài liệu SSI (chủ đề trade, room, market, indexsummary, trade.index); CHƯA đối chiếu với luồng thật.
Tệp tạm, không gọi mạng, không đụng data/market.db."""
import asyncio
import datetime as dt
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from data import ssi, ssi_overview as so, ssi_recorder as rec_mod
from data.ssi_recorder import SsiBarRecorder
from data.storage import save_quotes
from data.schema import QUOTE_COLUMNS
from neo_api.config import TZ

ROOT = Path(__file__).resolve().parents[1]
DAY = dt.date(2026, 11, 30)
D = "2026-11-30"
SD = "2026/11/30"
INDEXES = ["VNINDEX", "VN30", "HNXINDEX", "UPCOMINDEX"]


def T(h, m, s=0):
    return pd.Timestamp(2026, 11, 30, h, m, s, tz=TZ)


def msg(topic, **data):
    return json.dumps({"channel": "DATA", "topic": topic, "data": data})


def quote(sym="FPT", bid="44500", ask="44600"):
    return msg(f"quote.{sym}", s=sym, t=f"{SD} 10:00:01", bids=[[bid, "100"]], asks=[[ask, "200"]])


def trade(sym="FPT", p="44600", v="12000", **extra):
    base = dict(s=sym, t=f"{SD} 10:00:02", p=p, q="500", a="44550", si="B", o="44000", h="44700", l="43900", v=v)
    return msg(f"trade.{sym}", **{**base, **extra})


def market(sym="FPT", **extra):
    return msg(f"market.{sym}", **{**dict(s=sym, b="HOSE", t=SD, ce="46500", fl="40500", ref="43500"), **extra})


def room(sym="FPT"):
    return msg(f"room.{sym}", s=sym, t=f"{SD} 10:00:02", tr="1000", cr="400", bq="50", bv="2230000", sq="20", sv="892000")


def summary(code, value="1650.5", s=None, **extra):
    base = dict(s=s or code, b="HOSE", ss="LO", t=f"{SD} 10:00:03", v=value, c="20.5", cr="1.26", adv="200", dec="80", nc="50",
                ce="5", fl="2", tmv="5000000000000", tmq="200000000", tvp="100000000000", tqp="3000000", tq="203000000",
                tv="5100000000000")
    return msg(f"indexsummary.{code}", **{**base, **extra})


def recorder(tmp_path):
    return SsiBarRecorder(tmp_path / "m.db", tmp_path, interval=5)


def test_trade_market_and_room_become_one_live_row_per_symbol(tmp_path):
    rec = recorder(tmp_path)
    for m in (quote(), market(), trade(), room()):
        rec.on_raw(m, T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    row = ssi.load_ssi_live(tmp_path / "m.db", D).set_index("symbol").loc["FPT"]
    assert (row["last_px"], row["last_vol"], row["total_vol"], row["high_px"]) == (44600, 500, 12000, 44700)
    assert (row["ref_px"], row["ceil_px"], row["floor_px"]) == (43500, 46500, 40500)
    assert (row["foreign_buy_vol"], row["foreign_sell_val"], row["room_left"]) == (50, 892000, 400)
    rec.on_raw(trade(p="44700", v="13000"), T(10, 0, 7))
    rec.tick(T(10, 0, 10))
    live = ssi.load_ssi_live(tmp_path / "m.db", D)
    assert len(live) == 1 and live.iloc[0]["last_px"] == 44700                  # giữ bản mới nhất, không cộng dồn dòng
    assert live.iloc[0]["ref_px"] == 43500                                       # tin cũ về trần sàn vẫn còn


def test_missing_channels_stay_blank_and_other_days_are_ignored(tmp_path):
    rec = recorder(tmp_path)
    rec.on_raw(trade(sym="VCB", t="2026/11/27 14:45:00"), T(10, 0, 1))          # ảnh chụp của phiên trước: bỏ
    rec.on_raw(market(sym="VCB", t="2026/11/27"), T(10, 0, 1))
    rec.on_raw(trade(), T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    live = ssi.load_ssi_live(tmp_path / "m.db", D).set_index("symbol")
    assert list(live.index) == ["FPT"]
    assert pd.isna(live.loc["FPT", "ref_px"]) and pd.isna(live.loc["FPT", "foreign_buy_vol"])
    assert rec.stats["other_day"] == 2


def test_price_not_in_dong_is_left_blank_and_counted(tmp_path):
    rec = recorder(tmp_path)
    rec.on_raw(trade(p="44.6", o="0"), T(10, 0, 3))
    rec.on_raw(market(ce="46.5", fl="40.5", ref="43.5"), T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    row = ssi.load_ssi_live(tmp_path / "m.db", D).iloc[0]
    assert all(pd.isna(row[c]) for c in ("last_px", "ref_px", "ceil_px", "floor_px", "open_px"))
    assert row["total_vol"] == 12000 and rec.stats["unit_suspect"] > 0


def test_index_messages_are_stored_by_topic_and_only_when_changed(tmp_path):
    rec = recorder(tmp_path)
    rec.on_raw(summary("VNINDEX", s="VNIND"), T(10, 0, 3))                      # tài liệu có mẫu "s" bị cắt: lấy mã từ chủ đề
    rec.on_raw(summary("UPCOMINDEX", s="HNXUPCOMINDEX", value="118.2"), T(10, 0, 3))
    rec.on_raw(msg("trade.index.VN30", s="VN30", t=f"{SD} 10:00:03", p="1750.25", v="100"), T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    rec.tick(T(10, 0, 10))                                                       # không có tin mới: không thêm dòng
    got = ssi.load_ssi_ticks(tmp_path / "m.db", D)
    assert sorted(got["index_code"]) == ["UPCOMINDEX", "VN30", "VNINDEX"]
    vn = got.set_index("index_code").loc["VNINDEX"]
    assert (vn["index_value"], vn["index_change"], vn["advances"], vn["total_deal_value"], vn["session"]) == (1650.5, 20.5, 200, 1e11, "LO")
    vn30 = got.set_index("index_code").loc["VN30"]
    assert vn30["index_value"] == 1750.25 and pd.isna(vn30["index_change"]) and pd.isna(vn30["total_match"])
    rec.on_raw(summary("VN30", value="1751.0"), T(10, 0, 12))
    rec.on_raw(msg("trade.index.VN30", s="VN30", t=f"{SD} 10:00:13", p="1999", v="1"), T(10, 0, 13))
    rec.tick(T(10, 0, 15))
    last = ssi.load_ssi_ticks(tmp_path / "m.db", D).query("index_code == 'VN30'").iloc[-1]
    assert last["index_value"] == 1751.0 and last["index_change"] == 20.5        # đã có bản tổng hợp thì không trộn tick lẻ vào


def test_lunch_writes_nothing_and_channels_are_counted(tmp_path):
    rec = recorder(tmp_path)
    for m in (quote(), trade(), market(), room(), summary("VNINDEX"), msg("la.lung", x=1)):
        rec.on_raw(m, T(11, 40, 1))
    rec.tick(T(11, 40, 5))
    assert ssi.load_ssi_live(tmp_path / "m.db", D).empty and ssi.load_ssi_ticks(tmp_path / "m.db", D).empty
    assert dict(rec.stats["channels"]) == {"quote": 1, "trade": 1, "market": 1, "room": 1, "indexsummary": 1, "unknown": 1}
    rec.write_stats(T(11, 40, 5))
    saved = json.loads((tmp_path / "raw" / D / "ssi_stats.json").read_text(encoding="utf-8"))
    assert saved["channels"]["trade"] == 1 and saved["quotes"] == 1


def test_each_topic_group_is_subscribed_separately(tmp_path, monkeypatch):
    sent = []

    class Ws:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def send(self, text):
            sent.append(json.loads(text))

        async def recv(self):
            stop.set()
            return quote()

    import threading
    stop = threading.Event()
    monkeypatch.setattr(rec_mod, "_connect", lambda token: Ws())
    client = type("C", (), {"token": lambda self: "t", "invalidate": lambda self: None})()
    rec = SsiBarRecorder(tmp_path / "m.db", tmp_path, now_fn=lambda: T(10, 0, 1))
    groups = rec_mod.subscription_groups(["FPT", "VCB"])
    asyncio.run(rec_mod.stream_forever(rec, client, groups, stop))
    assert [m["topics"] for m in sent] == groups
    assert groups[0] == ["quote.VN30@*"]                                          # sổ lệnh đăng ký trước, một mình
    flat = [t for g in groups for t in g]
    assert {"trade.VN30@*", "room.VN30@*", "market.FPT", "market.VCB"} <= set(flat)
    assert all(f"indexsummary.{c}" in flat and f"trade.index.{c}" in flat for c in INDEXES)
    assert rec_mod.subscription_groups(["FPT"], only_quotes=True) == [["quote.VN30@*"]]


# ---------------------------------------------------------------- phát hiện từ luồng thật ngày 30/11/2026
class MasterClient:
    """Trả đúng dạng masterdata thật (hai trang)."""

    def get(self, path, params):
        assert path.endswith("/data/masterdata") and params["from"] == params["to"] == SD
        rows = [[{"board": "HOSE", "symbol": "FPT", "tradingDate": SD, "ceiling": 47700, "floor": 41500, "refPrice": 44600}],
                [{"board": "HOSE", "symbol": "VCB", "tradingDate": SD, "ceiling": 52600, "floor": 45800, "refPrice": 49200},
                 {"board": "HNX", "symbol": "CAR", "tradingDate": SD, "ceiling": 133500, "floor": 109300, "refPrice": 0}]]
        return {"data": rows[params["pageIndex"] - 1], "pagesCount": 2}


def test_reference_prices_come_from_master_data_because_the_stream_sends_none(tmp_path):
    master = ssi.fetch_master(MasterClient(), D)
    assert master.set_index("symbol").loc["VCB", ["ref_px", "ceil_px", "floor_px"]].tolist() == [49200, 52600, 45800]
    rec = recorder(tmp_path)
    assert rec.seed_reference(master, D, ["FPT", "VCB", "HPG"]) == 2               # chỉ mã cần theo dõi, HPG không có thì bỏ
    rec.tick(T(10, 0, 5))                                                          # chưa có tin nào: vẫn ghi trần sàn
    rec.on_raw(trade(p="45100"), T(10, 0, 7))
    rec.tick(T(10, 0, 10))
    live = ssi.load_ssi_live(tmp_path / "m.db", D).set_index("symbol")
    assert sorted(live.index) == ["FPT", "VCB"]
    assert (live.loc["FPT", "last_px"], live.loc["FPT", "ref_px"], live.loc["FPT", "ceil_px"]) == (45100, 44600, 47700)
    assert live.loc["VCB", "floor_px"] == 45800 and pd.isna(live.loc["VCB", "last_px"])


def test_reference_of_another_day_is_not_used(tmp_path):
    master = ssi.fetch_master(MasterClient(), D)
    rec = recorder(tmp_path)
    rec.seed_reference(master, "2026-11-27", ["FPT"])
    rec.on_raw(trade(), T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    row = ssi.load_ssi_live(tmp_path / "m.db", D).iloc[0]
    assert pd.isna(row["ref_px"]) and row["last_px"] == 44600


def test_trade_time_with_milliseconds_is_read(tmp_path):
    rec = recorder(tmp_path)
    rec.on_raw(trade(t=f"{SD} 10:52:12.515"), T(10, 52, 17))
    rec.tick(T(10, 52, 20))
    assert ssi.load_ssi_live(tmp_path / "m.db", D).iloc[0]["trade_ts"].startswith("2026-11-30T10:52:12.515")


def session_card(index_code, ts, session="C", now=None):
    ticks = pd.DataFrame([{**dict.fromkeys(ssi.SSI_TICK_COLUMNS, 1.0), "ts": ts, "index_code": index_code, "session": session}])
    return so.ssi_live_cards(ticks, DAY, now=now).iloc[0]["status"]


@pytest.mark.parametrize("index_code,hour,minute,shown", [
    ("VNINDEX", 8, 55, "PRE"), ("VNINDEX", 9, 5, "ATO"), ("VNINDEX", 9, 15, "LO"), ("VNINDEX", 10, 53, "LO"), ("VNINDEX", 11, 30, "L"),
    ("VNINDEX", 13, 0, "LO"), ("VNINDEX", 14, 30, "ATC"), ("VNINDEX", 14, 45, "PT"), ("VNINDEX", 15, 0, "C"), ("VN30", 14, 35, "ATC"),
    ("HNXINDEX", 9, 5, "LO"), ("HNXINDEX", 14, 35, "ATC"), ("HNXINDEX", 14, 50, "PLO"),
    ("UPCOMINDEX", 14, 35, "LO"), ("UPCOMINDEX", 14, 50, "LO"), ("UPCOMINDEX", 15, 0, "C")])
def test_session_code_c_is_read_from_each_exchange_timetable(index_code, hour, minute, shown):
    """SSI gửi ss="C" suốt ngày (thấy thật 30/11/2026), còn bảng nhãn hiểu "C" là đóng cửa. Giờ đổi pha của từng sàn lấy theo mã
    phiên NEO ghi ngày 19 và 20/11/2026."""
    assert session_card(index_code, T(hour, minute)) == shown


def test_session_follows_the_clock_when_the_stream_goes_quiet():
    """Nghỉ trưa SSI không gửi tin chỉ số: bản cuối 11:29:55 nhưng lúc 12:00 phải là nghỉ trưa."""
    last = T(11, 29, 55)
    assert session_card("VNINDEX", last) == "LO"
    assert session_card("VNINDEX", last, now=T(12, 0)) == "L"
    assert session_card("VNINDEX", last, now=last - pd.Timedelta(seconds=30)) == "LO"      # đồng hồ chậm hơn dữ liệu: theo dữ liệu
    assert session_card("VNINDEX", last, now=last + pd.Timedelta(days=1)) == "C"           # xem lại ngày cũ: đã đóng cửa


def test_other_session_codes_are_kept_as_sent():
    assert session_card("VNINDEX", T(12, 0), session="ATO") == "ATO"


def test_live_overview_takes_the_clock_for_the_session(tmp_path):
    rec = recorder(tmp_path)
    for code in INDEXES:
        rec.on_raw(summary(code, ss="C"), T(10, 0, 3))                    # mã phiên SSI gửi thật
    rec.tick(T(10, 0, 5))
    data = so.load_ssi_overview(tmp_path / "m.db", tmp_path / "khong-co.db", DAY, now=T(12, 0))
    assert set(data["cards"]["status"]) == {"L"}


# ---------------------------------------------------------------- trang
def live_db(tmp_path, indexes=INDEXES):
    rec = recorder(tmp_path)
    for m in (quote(), quote("VCB", "60000", "60100"), market(), trade(), room()):
        rec.on_raw(m, T(10, 0, 3))
    for code in indexes:
        rec.on_raw(summary(code), T(10, 0, 3))
    rec.tick(T(10, 0, 5))
    zero = dict(adv="0", dec="0", nc="0", ce="0", fl="0")
    for code in indexes:
        rec.on_raw(summary(code, value="1640.0", **(zero if code == "VN30" else {})), T(10, 0, 8))
    rec.tick(T(10, 0, 10))
    return tmp_path / "m.db"


def test_live_day_is_offered_only_with_all_four_indices_and_no_neo(tmp_path):
    db = live_db(tmp_path)
    assert so.ssi_overview_days(db, []) == [D]
    assert so.ssi_overview_days(db, [D]) == []
    assert so.ssi_overview_days(live_db(tmp_path / "b", INDEXES[:3]), []) == []


def test_live_overview_uses_stream_numbers_and_blanks_the_rest(tmp_path):
    db = live_db(tmp_path)
    data = so.load_ssi_overview(db, tmp_path / "khong-co.db", DAY)
    assert data["live"] is True
    card = data["cards"].set_index("index_code")
    assert card.loc["VNINDEX", "index_value"] == 1640.0 and card.loc["VNINDEX", "pct_change"] == 1.26
    assert (card.loc["VNINDEX", "low"], card.loc["VNINDEX", "high"]) == (1640.0, 1650.5)
    assert card.loc["VNINDEX", "advances"] == 205 and card.loc["VNINDEX", "declines"] == 82      # gồm trần, sàn như NEO
    assert card.loc["VNINDEX", "sum_volume"] == 203000000 and card.loc["VNINDEX", "status"] == "LO"
    assert pd.isna(card.loc["VN30", "advances"])                                                # toàn 0: để trống
    assert len(data["minutes"].query("index_code == 'VNINDEX'")) == 2
    b = data["board"].set_index("symbol")
    assert (b.loc["FPT", "ref"], b.loc["FPT", "ceil"], b.loc["FPT", "floor"]) == (43500, 46500, 40500)
    assert (b.loc["FPT", "last_px"], b.loc["FPT", "change"], b.loc["FPT", "total_vol"], b.loc["FPT", "last_vol"]) == (44600, 1100, 12000, 500)
    assert b.loc["FPT", "bid_px1"] == 44500                                                     # đang trong phiên: hiện sổ lệnh
    assert pd.isna(b.loc["FPT", "total_value"]) and pd.isna(b.loc["FPT", "foreign_net"])        # chưa đối chiếu: để trống
    assert b.loc["VCB", "bid_px1"] == 60000 and pd.isna(b.loc["VCB", "last_px"]) and pd.isna(b.loc["VCB", "ref"])


def test_end_of_day_summary_replaces_the_live_numbers(tmp_path):
    db = live_db(tmp_path)
    for code in INDEXES:
        ssi.save_ssi_index(ssi.parse_index([{"tradingDate": SD, "indexValue": "1700", "indexChange": "1"}], code, D), db)
    ssi.save_ssi_daily(ssi.parse_summary([{"tradingDate": SD, "symbol": s, "close": "45000", "priceChange": "1500",
                                           "totalMatch": "99", "totalMatchValue": "100"} for s in ("FPT", "VCB")]), db)
    data = so.load_ssi_overview(db, tmp_path / "khong-co.db", DAY)
    assert data["live"] is False
    assert set(data["cards"]["index_value"]) == {1700.0}
    assert data["board"].set_index("symbol").loc["FPT", "last_px"] == 45000


def test_symbol_page_uses_live_row_until_the_summary_exists(tmp_path):
    db = live_db(tmp_path)
    book, daily, live = so.ssi_last_book(db, DAY), ssi.load_ssi_daily(db), ssi.load_ssi_live(db, D)
    info = so.ssi_symbol_day(book, daily, DAY, "FPT", live)
    assert info["has_live"] and not info["has_summary"] and not info["book_stale"]
    assert info["row"]["last_px"] == 44600 and info["row"]["ceil"] == 46500 and pd.isna(info["row"]["total_value"])
    note = so.ssi_symbol_note(info)
    assert "trực tiếp từ SSI lúc 10:00" in note and "giá trị khớp và nước ngoài để trống" in note
    other = so.ssi_symbol_day(book, daily, DAY, "VCB", live)                     # chưa có tin khớp: chỉ có sổ lệnh
    assert not other["has_live"] and "chưa nạp tổng kết ngày" in so.ssi_symbol_note(other)


def load_check():
    spec = importlib.util.spec_from_file_location("check_ssi_live", ROOT / "scripts" / "check_ssi_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_script_reports_missing_channels_and_mismatches(tmp_path):
    db = live_db(tmp_path)
    mod = load_check()
    text = "\n".join(mod.report(db, D, {"channels": {"quote": 2, "trade": 1}}))
    assert "THIẾU kênh: indexsummary, market, room, trade.index" in text
    assert "1/1 mã có giá khớp nằm trong sàn-trần" in text and "chưa có tổng kết ngày" in text
    ssi.save_ssi_daily(ssi.parse_summary([{"tradingDate": SD, "symbol": "FPT", "close": "44600", "priceChange": "1100",
                                           "totalMatch": "12500"}]), db)
    text = "\n".join(mod.report(db, D, {"channels": {}}))
    assert "giá đóng cửa khớp 1/1" in text and "tổng khối lượng khớp 0/1" in text and "FPT" in text
