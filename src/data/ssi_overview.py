"""Dữ liệu SSI cho trang Tổng quan, CHỈ dùng cho ngày NEO không ghi được: 4 thẻ chỉ số, bảng giá VN30 và độ sâu VN30.

Nguồn: bảng ssi_index_daily (tổng kết ngày của chỉ số), ssi_daily (tổng kết ngày của mã), ssi_quotes (sổ lệnh 3 mức) trong market.db,
và nến 1 phút của chỉ số trong candles.db. Nạp bằng scripts/fetch_ssi_overview.py. Ngày có NEO luôn dùng NEO (quy tắc ở DESIGN.md mục 3).

Đối chiếu với NEO ngày 19 và 20/11/2026 (60 cặp ngày x mã, 30 mã VN30):
- Khớp 100%: giá khớp, tham chiếu (= giá đóng cửa - mức thay đổi của SSI), mở/cao/thấp, tổng khối lượng và giá trị khớp, khối lượng NN mua/bán.
- Sổ lệnh 3 mức: thanh SSI cuối ngày (14:59:55) trùng ảnh chụp NEO 15:02 ở 30/30 mã, cả 12 cột (ngày 13 và 16/11).
- VN-Index, VN30, HNX-Index: điểm và mức thay đổi trùng. UPCoM-Index: SSI lệch số chốt NEO 0,01 đến 0,72 điểm (8 phiên 10 đến 20/11).
- Số mã tăng/giảm của NEO gồm cả trần/sàn (= SSI tăng + trần, giảm + sàn). SSI trả toàn 0 cho VN30, HNX, UPCoM: để trống.
- Khối lượng/giá trị chỉ số của NEO gần với SSI "khớp + thỏa thuận" (lệch vài phần trăm).
- KHÔNG khớp: giá trị NN mua/bán (lệch tới 3,6%) nên cột NN ròng để trống. Tổng kết ngày không có giá trần/sàn: để trống, không tự tính.

Ngày CHƯA có tổng kết (đang trong phiên): số lấy từ luồng trực tiếp (ssi_live, ssi_index_ticks), gồm cả trần, sàn, tham chiếu.
Luồng này CHƯA đối chiếu với NEO hay với tổng kết ngày (scripts/check_ssi_live.py làm việc đó); giá trị khớp từng mã và nước ngoài
ròng vẫn để trống. Có tổng kết ngày thì tổng kết thay cho số trực tiếp.
Thuần pandas, không import streamlit (để kiểm thử được).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd

from neo_api.config import TZ

from .candle_store import load_candles
from .overview import MAIN_INDICES, board_view
from .schema import ASK_PX, ASK_QTY, BID_PX, BID_QTY
from .ssi import load_ssi_daily, load_ssi_index, load_ssi_live, load_ssi_ticks, ssi_quote_days

# mã trong ứng dụng -> mã SSI dùng để hỏi tổng kết ngày và nến (nến UPCoM phải hỏi bằng "HNXUpcomIndex")
SSI_SUMMARY_CODES = {"VNINDEX": "VNINDEX", "VN30": "VN30", "HNXINDEX": "HNXINDEX", "UPCOMINDEX": "UPCOMINDEX"}
SSI_OHLC_CODES = {"VNINDEX": "VNINDEX", "VN30": "VN30", "HNXINDEX": "HNXINDEX", "UPCOMINDEX": "HNXUpcomIndex"}
INDEX_FRAME = "1m"                # khung nến của đường chỉ số trong ngày trong candles.db
AFTER_CLOSE = dt.time(14, 45)     # sổ lệnh chỉ coi là cuối ngày khi thanh mới nhất từ 14:45
# Giờ bắt đầu từng pha của mỗi sàn và mã phiên tương ứng, lấy theo mã NEO ghi trong bảng market_index ngày 19 và 20/11/2026.
_HOSE_PHASES = (("09:00", "ATO"), ("09:15", "LO"), ("11:30", "L"), ("13:00", "LO"), ("14:30", "ATC"), ("14:45", "PT"), ("15:00", "C"))
SESSION_PHASES = {
    "VNINDEX": _HOSE_PHASES, "VN30": _HOSE_PHASES,
    "HNXINDEX": (("09:00", "LO"), ("11:30", "L"), ("13:00", "LO"), ("14:30", "ATC"), ("14:45", "PLO"), ("15:00", "C")),
    "UPCOMINDEX": (("09:00", "LO"), ("11:30", "L"), ("13:00", "LO"), ("15:00", "C")),
}


def ssi_overview_days(db_path: Path, neo_days: list[str]) -> list[str]:
    """Ngày hiện được bằng SSI: NEO không có dữ liệu, có sổ lệnh SSI VÀ có đủ 4 chỉ số, từ tổng kết ngày hoặc từ luồng trực tiếp (ngày
    mới có vài chỉ số từ lần lấy lịch sử cũ thì không hiện, để trang không thiếu thẻ và đường trong ngày). YYYY-MM-DD, tăng dần."""
    quote_days = set(ssi_quote_days(Path(db_path))) - set(neo_days)
    full = _summary_days(db_path)
    live = {d for d in quote_days - full if set(MAIN_INDICES) <= set(load_ssi_ticks(Path(db_path), d)["index_code"])}
    return sorted((quote_days & full) | live)


def _summary_days(db_path: Path) -> set[str]:
    """Các ngày đã nạp tổng kết ngày của đủ 4 chỉ số."""
    idx = load_ssi_index(Path(db_path))
    if idx.empty:
        return set()
    have = idx[idx["index_code"].isin(MAIN_INDICES)].groupby("day")["index_code"].nunique()
    return set(have[have == len(MAIN_INDICES)].index)


def ssi_overview_complete(db_path: Path, day: str) -> bool:
    """Ngày đã nạp đủ số cho trang Tổng quan: tổng kết của 4 chỉ số VÀ của mọi mã có sổ lệnh SSI ngày đó. Chỉ đọc."""
    idx = load_ssi_index(Path(db_path))
    if idx.empty or not set(MAIN_INDICES) <= set(idx.loc[idx["day"] == day, "index_code"]):
        return False
    book = ssi_last_book(db_path, dt.date.fromisoformat(day))
    daily = load_ssi_daily(Path(db_path))
    return set(book["symbol"]) <= set(daily.loc[daily["day"] == day, "symbol"])


def ssi_last_time(db_path: Path, day: str) -> pd.Timestamp | None:
    """Giờ thanh sổ lệnh SSI mới nhất của một ngày (cho dòng trạng thái ở đầu trang); None nếu chưa có. Chỉ đọc."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=5)
        try:
            ts = con.execute("SELECT MAX(ts) FROM ssi_quotes WHERE ts >= ? AND ts < ?", (day, day + "~")).fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return None if ts is None else pd.Timestamp(ts).tz_convert(TZ)


def load_index_minutes(candle_db: Path, day: dt.date) -> pd.DataFrame:
    """Nến 1 phút trong ngày của 4 chỉ số, cùng dạng bảng market_index tối thiểu: ts (UTC+7), index_code, index_value, low, high."""
    parts = []
    for code in MAIN_INDICES:
        c = load_candles(Path(candle_db), INDEX_FRAME, code)
        if c.empty:
            continue
        c = c[c["ts"].dt.date == day]
        if c.empty:
            continue
        parts.append(pd.DataFrame({"ts": c["ts"].dt.tz_localize(TZ), "index_code": code, "index_value": c["close"],
                                   "low": c["low"], "high": c["high"]}))
    if not parts:
        return pd.DataFrame(columns=["ts", "index_code", "index_value", "low", "high"])
    return pd.concat(parts, ignore_index=True)


def ssi_index_cards(index_daily: pd.DataFrame, minutes: pd.DataFrame, day: dt.date) -> pd.DataFrame:
    """Một dòng mỗi chỉ số, cùng cột với index_cards (NEO) cộng thêm low, high. Số mã tăng/giảm đã gồm trần/sàn như NEO;
    SSI không có thì để trống."""
    d = index_daily[index_daily["day"] == f"{day:%Y-%m-%d}"] if not index_daily.empty else index_daily
    rows = []
    for code in MAIN_INDICES:
        r = d[d["index_code"] == code] if not d.empty else d
        if r.empty:
            continue
        # cột trống đọc từ SQLite là None: đổi sang số (NaN) trước khi cộng
        r = pd.to_numeric(r.iloc[-1].drop(["day", "index_code", "fetched_at"]), errors="coerce")
        m = minutes[minutes["index_code"] == code]
        rows.append({
            "index_code": code, "index_value": r["index_value"], "index_change": r["index_change"], "pct_change": r["index_pct"],
            # thiếu một trong hai phần thì tổng để trống (không coi phần thiếu là 0)
            "sum_volume": r["total_match"] + r["total_deal"], "sum_value": r["total_match_value"] + r["total_deal_value"],
            "advances": r["advances"] + r["ceilings"], "no_change": r["no_change"], "declines": r["declines"] + r["floors"],
            "ceilings": r["ceilings"], "floors": r["floors"], "status": "C",
            "ts": m["ts"].max() if not m.empty else pd.Timestamp(f"{day:%Y-%m-%d} 15:00", tz=TZ),
            "low": m["low"].min() if not m.empty else np.nan, "high": m["high"].max() if not m.empty else np.nan,
        })
    out = pd.DataFrame(rows)
    if not out.empty:
        num = out.columns.drop(["index_code", "status", "ts"])
        out[num] = out[num].astype(float)
    return out


def _session_code(session: object, index_code: str, ts: pd.Timestamp, now: pd.Timestamp | None = None) -> str:
    """Mã phiên của SSI -> mã mà bảng nhãn dùng chung hiểu. SSI gửi "C" suốt ngày (thấy thật 30/11/2026), còn NEO dùng "C" cho
    đóng cửa, nên "C" của SSI được đọc theo giờ của sàn (SESSION_PHASES). Mã khác giữ nguyên, không đoán.
    ts: giờ của số mới nhất. now: giờ hiện tại, để nghỉ trưa (SSI không gửi tin) vẫn ra đúng; now sang ngày khác thì đã đóng cửa."""
    code = str(session or "").upper()
    if code != "C":
        return code
    when = ts
    if now is not None and now > ts:
        if now.date() != ts.date():
            return "C"
        when = now
    clock = f"{when:%H:%M}"
    return next((phase for start, phase in reversed(SESSION_PHASES[index_code]) if clock >= start), "PRE")


def ssi_live_cards(ticks: pd.DataFrame, day: dt.date, now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Thẻ chỉ số từ luồng trực tiếp: bản mới nhất của mỗi chỉ số; Thấp–Cao tính trên các điểm ĐÃ GHI trong ngày.
    Số mã tăng/giảm gồm trần/sàn như NEO; tất cả bằng 0 nghĩa là SSI không có (để trống)."""
    rows = []
    for code in MAIN_INDICES:
        t = ticks[ticks["index_code"] == code] if not ticks.empty else ticks
        if t.empty:
            continue
        last = t.iloc[-1]
        n = lambda c: float(pd.to_numeric(last[c], errors="coerce"))  # noqa: E731
        breadth = [n(c) for c in ("advances", "declines", "no_change", "ceilings", "floors")]
        if all(x == 0 for x in breadth if not np.isnan(x)):
            breadth = [np.nan] * 5
        adv, dec, flat, ce, fl = breadth
        values = pd.to_numeric(t["index_value"], errors="coerce")
        rows.append({
            "index_code": code, "index_value": n("index_value"), "index_change": n("index_change"), "pct_change": n("index_pct"),
            "sum_volume": n("total_match") + n("total_deal"), "sum_value": n("total_match_value") + n("total_deal_value"),
            "advances": adv + ce, "no_change": flat, "declines": dec + fl, "ceilings": ce, "floors": fl,
            "status": _session_code(last["session"], code, last["ts"], now), "ts": last["ts"], "low": values.min(), "high": values.max(),
        })
    return pd.DataFrame(rows)


def live_as_daily(live: pd.DataFrame, day: dt.date) -> pd.DataFrame:
    """Số trực tiếp của các mã theo dạng bảng tổng kết ngày để dùng chung ssi_board. Giá trị khớp từng mã luồng không có: để trống."""
    if live.empty:
        return pd.DataFrame(columns=["day", "symbol", "close", "price_change", "total_match", "total_match_value",
                                     "ref_px", "ceil_px", "floor_px", "last_vol"])
    num = lambda c: pd.to_numeric(live[c], errors="coerce")  # noqa: E731
    return pd.DataFrame({
        "day": f"{day:%Y-%m-%d}", "symbol": live["symbol"], "close": num("last_px"), "price_change": num("last_px") - num("ref_px"),
        "total_match": num("total_vol"), "total_match_value": np.nan, "ref_px": num("ref_px"), "ceil_px": num("ceil_px"),
        "floor_px": num("floor_px"), "last_vol": num("last_vol"),
    })


def ssi_last_book(db_path: Path, day: dt.date) -> pd.DataFrame:
    """Thanh sổ lệnh MỚI NHẤT trong ngày của mỗi mã (ts, symbol, 3 mức mua bán). Chỉ đọc."""
    import sqlite3
    cols = ["ts", "symbol", *BID_PX, *BID_QTY, *ASK_PX, *ASK_QTY]
    if not Path(db_path).exists():
        return pd.DataFrame(columns=cols)
    sel = ", ".join(f"q.{c}" for c in cols)
    day_s = f"{day:%Y-%m-%d}"
    try:
        con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
        try:
            df = pd.read_sql_query(
                f"SELECT {sel} FROM ssi_quotes q JOIN (SELECT symbol, MAX(ts) AS ts FROM ssi_quotes WHERE ts >= ? AND ts < ? GROUP BY symbol) m "
                "ON q.symbol = m.symbol AND q.ts = m.ts", con, params=(day_s, day_s + "~"))
        finally:
            con.close()
    except (sqlite3.Error, pd.errors.DatabaseError):
        return pd.DataFrame(columns=cols)
    if not df.empty:
        df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert(TZ)
    return df


def ssi_board(book: pd.DataFrame, daily: pd.DataFrame, day: dt.date, blank_stale: bool = True) -> pd.DataFrame:
    """Bảng giá VN30 của ngày: cùng cột với board_view. Danh sách mã là các mã có trong sổ lệnh. Sổ lệnh chỉ hiện khi thanh mới nhất
    từ 14:45 (bộ ghi dừng sớm hơn thì để trống, không ghép sổ lệnh giữa phiên với giá đóng cửa). Trần, sàn, KL khớp lệnh cuối chỉ có khi
    `daily` là số trực tiếp (live_as_daily); NN ròng luôn để trống."""
    if book.empty:
        return pd.DataFrame()
    book = book.copy()
    stale = book["ts"].dt.time < AFTER_CLOSE
    book_cols = [*BID_PX, *BID_QTY, *ASK_PX, *ASK_QTY]
    book[book_cols] = book[book_cols].apply(pd.to_numeric, errors="coerce").astype(float)
    if blank_stale:
        book.loc[stale, book_cols] = np.nan
    # mức không có lệnh SSI có thể ghi giá 0: để trống thay vì hiện "0,00"
    for px, qty in zip([*BID_PX, *ASK_PX], [*BID_QTY, *ASK_QTY]):
        empty = ~(book[px] > 0)
        book.loc[empty, [px, qty]] = np.nan
    d = daily[daily["day"] == f"{day:%Y-%m-%d}"] if not daily.empty else daily
    extra = [c for c in ("ref_px", "ceil_px", "floor_px", "last_vol") if c in d.columns]
    d = d[["symbol", "close", "price_change", "total_match", "total_match_value", *extra]]
    m = book[["symbol", *book_cols]].merge(d, on="symbol", how="left")
    for c in ("close", "price_change", "total_match", "total_match_value", *extra):
        m[c] = pd.to_numeric(m[c], errors="coerce")
    if "ref_px" not in extra:
        m["ref_px"] = m["close"] - m["price_change"]
    m["last_px"], m["total_vol"], m["total_value"] = m["close"], m["total_match"], m["total_match_value"]
    for c in ("ceil_px", "floor_px", "last_vol"):
        if c not in extra:
            m[c] = np.nan
    m["foreign_net_val"] = np.nan
    return board_view(m)


def ssi_symbol_day(book: pd.DataFrame, daily: pd.DataFrame, day: dt.date, symbol: str,
                   live: pd.DataFrame | None = None) -> dict | None:
    """Số SSI của MỘT mã trong một ngày, cho trang Chi tiết mã: đúng dòng của bảng giá Tổng quan (ssi_board).
    Trả row, book_ts (giờ thanh sổ lệnh), book_stale (đã có tổng kết ngày mà bộ ghi dừng trước 14:45 nên sổ lệnh để trống),
    has_summary (đã nạp tổng kết ngày), has_live (giá lấy từ luồng trực tiếp); None nếu mã không có sổ lệnh SSI ngày đó.
    Chưa có tổng kết ngày (đang trong phiên) thì hiện sổ lệnh mới nhất, kèm số trực tiếp nếu có."""
    one = book[book["symbol"] == symbol]
    if one.empty:
        return None
    row = ssi_board(one, daily, day).iloc[0]
    summary = bool(pd.notna(row["last_px"]))
    has_live = False
    if not summary:
        mine = live[live["symbol"] == symbol] if live is not None and not live.empty else pd.DataFrame()
        now = live_as_daily(mine, day) if not mine.empty else daily
        row = ssi_board(one, now, day, blank_stale=False).iloc[0]
        has_live = not mine.empty and bool(pd.notna(row["last_px"]) or pd.notna(row["ref"]))
    ts = one["ts"].iloc[-1]
    return {"row": row, "book_ts": ts, "book_stale": summary and ts.time() < AFTER_CLOSE, "has_summary": summary, "has_live": has_live}


def ssi_symbol_note(info: dict) -> str:
    """Câu ghi nguồn cho trang Chi tiết mã: số nào lấy từ SSI, số nào để trống và vì sao."""
    at = f"{info['book_ts']:%H:%M}"
    why = "(NEO không ghi được phiên này)"
    if info.get("has_live"):
        return (f"giá khớp, tổng khối lượng, trần, sàn và sổ lệnh trực tiếp từ SSI lúc {at} {why}; chưa đối chiếu với số cuối ngày; "
                "giá trị khớp và nước ngoài để trống")
    if not info["has_summary"]:
        return f"sổ lệnh SSI lúc {at} {why}; chưa nạp tổng kết ngày của SSI nên giá và khối lượng để trống"
    book = (f"sổ lệnh để trống vì bộ ghi SSI dừng lúc {at}" if info["book_stale"] else f"sổ lệnh SSI lúc {at}")
    return f"giá và khối lượng là tổng kết ngày của SSI, {book} {why}; giá trần, sàn và nước ngoài để trống"


def load_ssi_overview(db_path: Path, candle_db: Path, day: dt.date, now: pd.Timestamp | None = None) -> dict:
    """Mọi thứ trang Tổng quan cần cho một ngày SSI: cards, minutes, board, book_ts (giờ thanh sổ lệnh mới nhất), live
    (True: ngày chưa có tổng kết, số lấy từ luồng trực tiếp). now: giờ hiện tại, chỉ dùng cho nhãn phiên của số trực tiếp."""
    day_s = f"{day:%Y-%m-%d}"
    if day_s not in _summary_days(db_path):
        ticks = load_ssi_ticks(Path(db_path), day_s)
        book = ssi_last_book(db_path, day)
        board = ssi_board(book, live_as_daily(load_ssi_live(Path(db_path), day_s), day), day, blank_stale=False)
        return {"cards": ssi_live_cards(ticks, day, now), "minutes": ticks[["ts", "index_code", "index_value"]], "board": board,
                "book_ts": book["ts"].max() if not book.empty else None, "live": True}
    minutes = load_index_minutes(candle_db, day)
    cards = ssi_index_cards(load_ssi_index(Path(db_path)), minutes, day)
    book = ssi_last_book(db_path, day)
    return {"cards": cards, "minutes": minutes, "board": ssi_board(book, load_ssi_daily(Path(db_path)), day),
            "book_ts": book["ts"].max() if not book.empty else None, "live": False}
