"""Người dùng CHỈ có SSI (chưa từng ghi NEO): trang chạy được, phiên SSI làm mốc nền, nguồn được ghi đúng.
Dữ liệu dựng sẵn ở tệp tạm; không gọi mạng, không đụng data/market.db."""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "app"))
from data.schema import QUOTE_COLUMNS  # noqa: E402
from data.ssi import SSI_QUOTE_COLUMNS  # noqa: E402
from data.storage import save_quotes, save_ssi_quotes  # noqa: E402

DAYS = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]


def _bars(day, symbols=("FPT", "VCB")) -> pd.DataFrame:
    """Một thanh mỗi phút từ 10:00 đến 10:59 cho mỗi mã (đủ 30 lần chụp mỗi khung 30 phút)."""
    rows = []
    for m, ts in enumerate(pd.date_range(f"{day} 10:00:00", periods=60, freq="min", tz="Asia/Ho_Chi_Minh")):
        for k, sym in enumerate(symbols):
            bid, qty = 20000.0 + 1000 * k, 1000.0 + 10 * (m % 7)
            rows.append({"ts": ts, "symbol": sym, "n_msgs": 1, "age_ms": 0.0, "src_ts": None,
                         **{f"bid_px{i}": bid - 50 * (i - 1) for i in (1, 2, 3)},
                         **{f"ask_px{i}": bid + 50 * i for i in (1, 2, 3)},
                         **{f"{side}_qty{i}": qty for side in ("bid", "ask") for i in (1, 2, 3)}})
    return pd.DataFrame(rows, columns=SSI_QUOTE_COLUMNS)


def _ssi_db(path, days=DAYS):
    for d in days:
        save_ssi_quotes(_bars(d), path)
    return path


def _analyze(db):
    import shared
    return shared.analyze(shared.SRC_DB, str(db), db.stat().st_mtime, 10, 2.5, 0.4, 0.4, 0.2)


def test_ssi_data_alone_is_a_usable_source(tmp_path, monkeypatch):
    import shared
    monkeypatch.setenv("NEO_DB_PATH", str(tmp_path / "trong.db"))
    assert shared.available_sources() == []
    monkeypatch.setenv("NEO_DB_PATH", str(_ssi_db(tmp_path / "ssi.db", DAYS[:1])))
    assert shared.available_sources() == [shared.SRC_DB]


def test_without_any_neo_session_ssi_days_become_the_baseline(tmp_path):
    later = ["2026-11-10", "2026-11-11", "2026-11-12"]      # ngưỡng LRS cần ít nhất 300 điểm LRS trước đó (120 điểm mỗi phiên)
    out = _analyze(_ssi_db(tmp_path / "ssi.db", DAYS + later))
    by_day = out.groupby(out["ts"].dt.strftime("%Y-%m-%d"))
    assert set(out["src"]) == {"SSI"}
    assert by_day.get_group(DAYS[4])["n_hist"].isna().all()                # mới có 4 phiên trước: chưa đủ
    sixth = by_day.get_group(DAYS[5])
    assert sixth["n_base_sessions"].eq(5).all() and sixth["n_hist"].notna().all() and sixth["lrs"].notna().all()
    assert sixth["lrs_watch"].isna().all()                                 # chưa có điểm LRS nào trước đó
    assert by_day.get_group(later[-1])["lrs_watch"].notna().all()          # đủ điểm từ các phiên SSI trước: có ngưỡng


def test_with_a_neo_session_ssi_days_still_do_not_become_baseline(tmp_path):
    db = _ssi_db(tmp_path / "mix.db", DAYS[1:])
    neo = _bars(DAYS[0]).reindex(columns=QUOTE_COLUMNS)
    save_quotes(neo, db)
    out = _analyze(db)
    ssi = out[out["src"] == "SSI"]
    assert len(ssi) and ssi["n_hist"].isna().all()                         # chỉ 1 phiên NEO làm mốc được: chưa đủ 5
    assert ssi["n_base_sessions"].dropna().le(1).all()


def test_limits_text_counts_sessions_of_the_source_in_use():
    from limits import limits_markdown
    assert "Số phiên nền hiện có: 6 phiên SSI." in limits_markdown(6, 5, 10, 5, "SSI")
    assert "Số phiên nền hiện có: 6 phiên NEO." in limits_markdown(6, 5, 10, 5)


@pytest.mark.parametrize("page", ["radar.py", "stock.py"])
def test_pages_work_and_name_ssi_as_the_source(tmp_path, monkeypatch, page):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("NEO_DB_PATH", str(_ssi_db(tmp_path / "ssi.db")))
    monkeypatch.delenv("NEO_LIVE", raising=False)
    at = AppTest.from_file(str(ROOT / "src" / "app" / "app.py"), default_timeout=120).run()
    at.switch_page(page).run()
    assert not [e.value for e in at.exception]
    everything = " ".join([*(str(m.value) for m in at.markdown), *(str(c.value) for c in at.caption),
                           *(str(e.proto) for e in at.get("html"))])
    assert "Dữ liệu SSI FastConnect" in " ".join(str(e.proto.body) for e in at.sidebar.get("html"))
    if page == "radar.py":
        assert "Nguồn: **SSI**" in everything and "NEO (chính)" not in everything
        assert "là mốc so sánh" in everything and "không được dùng làm mốc" not in everything
    else:
        assert "sổ lệnh SSI lúc 10:59" in everything and "để trống vì bộ ghi" not in everything
