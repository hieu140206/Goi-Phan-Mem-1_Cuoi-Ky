"""Kiểm số trực tiếp của SSI đã ghi (CHỈ ĐỌC): kênh nào có tin, số có hợp lý không, và sau phiên thì so với tổng kết ngày.

Chạy trong thư mục gốc dự án:  python scripts/check_ssi_live.py            (hôm nay)
                               python scripts/check_ssi_live.py --day 2026-11-30
Trong giờ giao dịch: chạy sau khi bộ ghi chạy được vài phút. Sau 15:05, chạy scripts/fetch_ssi_overview.py cho ngày đó rồi chạy
lại để so số trực tiếp với tổng kết ngày. Không gọi mạng, không cần khóa.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from data.ssi import load_ssi_daily, load_ssi_index, load_ssi_live, load_ssi_ticks  # noqa: E402
from neo_api.config import TZ, get_settings  # noqa: E402

CHANNELS = ("quote", "trade", "room", "market", "indexsummary", "trade.index")
INDEXES = ("VNINDEX", "VN30", "HNXINDEX", "UPCOMINDEX")


def report(db: Path, day: str, stats: dict) -> list[str]:
    """Các dòng nhận xét cho một ngày. stats: nội dung data/raw/<ngày>/ssi_stats.json (rỗng nếu không có)."""
    channels = stats.get("channels") or {}
    out = [f"Ngày {day}", "Số tin theo kênh: " + (", ".join(f"{k} {v}" for k, v in sorted(channels.items())) or "chưa có thống kê")]
    missing = sorted(c for c in CHANNELS if not channels.get(c))
    out.append("THIẾU kênh: " + ", ".join(missing) if missing else "Đủ 6 kênh.")
    for key, label in (("parse_errors", "tin không đọc được"), ("unit_suspect", "giá nghi không phải đơn vị đồng (đã để trống)"),
                       ("other_day", "tin của ngày khác (đã bỏ)")):
        if stats.get(key):
            out.append(f"{stats[key]} {label}")

    live = load_ssi_live(db, day)
    if live.empty:
        out.append("Bảng ssi_live chưa có dòng nào.")
    else:
        cols = ["last_px", "total_vol", "ref_px", "ceil_px", "floor_px", "foreign_buy_vol"]
        num = live[cols].apply(pd.to_numeric, errors="coerce")
        out.append(f"ssi_live: {len(live)} mã; có giá khớp {num['last_px'].notna().sum()}, tổng khối lượng {num['total_vol'].notna().sum()}, "
                   f"trần-sàn {(num['ceil_px'].notna() & num['floor_px'].notna()).sum()}, tham chiếu {num['ref_px'].notna().sum()}, "
                   f"nước ngoài {num['foreign_buy_vol'].notna().sum()}")
        both = num.dropna(subset=["last_px", "ceil_px", "floor_px"])
        inside = both["last_px"].between(both["floor_px"], both["ceil_px"])
        out.append(f"{inside.sum()}/{len(both)} mã có giá khớp nằm trong sàn-trần"
                   + (": NGOÀI " + ", ".join(live.loc[both.index[~inside], "symbol"]) if (~inside).any() else ""))
    ticks = load_ssi_ticks(db, day)
    counts = ticks["index_code"].value_counts() if not ticks.empty else {}
    out.append("Chỉ số: " + ", ".join(f"{c} {int(counts.get(c, 0))} dòng" for c in INDEXES))

    daily = load_ssi_daily(db)
    daily = daily[daily["day"] == day] if not daily.empty else daily
    if live.empty:
        out.append("Đối chiếu cuối ngày: không có số trực tiếp để so.")
        return out
    if daily.empty:
        out.append("Đối chiếu cuối ngày: chưa có tổng kết ngày (sau 15:05 chạy fetch_ssi_overview.py rồi chạy lại).")
        return out
    m = live.merge(daily, on="symbol", suffixes=("", "_ngay"))
    for mine, theirs, label in (("last_px", "close", "giá đóng cửa"), ("total_vol", "total_match", "tổng khối lượng")):
        a, b = pd.to_numeric(m[mine], errors="coerce"), pd.to_numeric(m[theirs], errors="coerce")
        have = a.notna() & b.notna()
        same = have & ((a - b).abs() < 0.5)
        bad = m.loc[have & ~same, "symbol"]
        out.append(f"{label} khớp {same.sum()}/{have.sum()}" + (" | lệch: " + ", ".join(bad) if len(bad) else ""))
    idx = load_ssi_index(db)
    for code in INDEXES:
        d = idx[(idx["day"] == day) & (idx["index_code"] == code)] if not idx.empty else idx
        t = ticks[ticks["index_code"] == code] if not ticks.empty else ticks
        if len(d) and len(t):
            gap = float(t["index_value"].iloc[-1]) - float(d["index_value"].iloc[-1])
            out.append(f"{code}: số trực tiếp cuối lệch tổng kết ngày {gap:+.2f} điểm")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", default=pd.Timestamp.now(tz=TZ).strftime("%Y-%m-%d"), help="YYYY-MM-DD (mặc định hôm nay)")
    ap.add_argument("--db", type=Path, help="Tệp SQLite (mặc định như bộ ghi)")
    args = ap.parse_args(argv)
    db = args.db or Path(get_settings().db_path)
    path = ROOT / "data" / "raw" / args.day / "ssi_stats.json"
    stats = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    print("\n".join(report(db, args.day, stats)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
