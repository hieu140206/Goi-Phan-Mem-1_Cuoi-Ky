"""Ghi sổ lệnh SSI MỘT MÌNH, ở cửa sổ riêng (không cần tắt hay chạy lại bộ ghi NEO):  python scripts/record_ssi.py

Chạy trong thư mục gốc dự án, đã kích hoạt .venv, bất cứ lúc nào trong giờ giao dịch (tốt nhất trước 9:15). Tự dừng lúc 15:02;
bấm Ctrl+C để dừng sớm. Ghi vào bảng ssi_quotes của data/market.db (thanh 5 giây), tin thô vào data/raw/<ngày>/ssi.jsonl.gz
và thống kê vào ssi_stats.json. Ghi thêm giá khớp, trần sàn, nước ngoài (bảng ssi_live) và 4 chỉ số (ssi_index_ticks) cho trang
Tổng quan và Chi tiết mã; thêm --chi-so-lenh để chỉ ghi sổ lệnh như bản cũ. Cần SSI_API_KEY và SSI_API_SECRET trong .env. Chỉ ĐỌC dữ liệu, không dùng Private Key.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from data.ssi import SsiClient, SsiError, fetch_master  # noqa: E402
from data.ssi_recorder import SsiBarRecorder, ssi_main, subscription_groups  # noqa: E402
from neo_api.config import TZ, get_settings  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", default="VN30", help="Chỉ số lấy rổ mã (mặc định VN30)")
    ap.add_argument("--interval", type=int, default=5, help="Giây mỗi thanh (mặc định 5)")
    ap.add_argument("--db", type=Path, help="Tệp SQLite (mặc định như bộ ghi NEO: NEO_DB_PATH)")
    ap.add_argument("--chi-so-lenh", action="store_true",
                    help="Chỉ ghi sổ lệnh (không đăng ký giá khớp, chỉ số, trần sàn, nước ngoài)")
    ap.add_argument("--symbols", type=Path, default=ROOT / "data" / "symbols_VN30.txt", help="Danh sách mã để hỏi trần sàn")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    client = SsiClient()
    try:
        client.token()                      # đăng nhập ngay để lỗi khóa hiện sớm
    except SsiError as exc:
        sys.exit(f"Đăng nhập SSI thất bại: {exc}")
    settings = get_settings()
    db = args.db or (settings.db_path if Path(settings.db_path).is_absolute() else ROOT / settings.db_path)
    rec = SsiBarRecorder(db, ROOT / "data", args.interval)
    symbols = [w.upper() for line in args.symbols.read_text(encoding="utf-8").splitlines()
               for w in line.split("#")[0].replace(",", " ").split()]
    groups = subscription_groups(symbols, args.index, args.chi_so_lenh)
    what = "sổ lệnh" if args.chi_so_lenh else "sổ lệnh, giá khớp, trần sàn, nước ngoài, chỉ số"
    if not args.chi_so_lenh:
        today = pd.Timestamp.now(tz=TZ).strftime("%Y-%m-%d")
        try:
            print(f"Đã lấy tham chiếu, trần, sàn của {rec.seed_reference(fetch_master(client, today), today, symbols)} mã.")
        except SsiError as exc:
            print(f"Không lấy được tham chiếu, trần, sàn ({exc}). Vẫn ghi tiếp, các ô đó để trống.")
    print(f"Đang ghi SSI ({what}; {args.index}, thanh {args.interval} giây) vào {db}. Ctrl+C để dừng.")
    try:
        asyncio.run(ssi_main(rec, client, groups, threading.Event()))
    except KeyboardInterrupt:
        print("\nĐã dừng.")
    print(f"Tổng cộng {rec.stats['quotes']} tin sổ lệnh, {len(rec.stats['per_symbol'])} mã, nối lại {rec.reconnects} lần.")
    print("Số tin theo kênh:", dict(rec.stats["channels"]))


if __name__ == "__main__":
    main()
