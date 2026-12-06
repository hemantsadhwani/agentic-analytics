"""The real AdventureWorks sample: skipped when the file is not there (it is git-ignored)."""

from __future__ import annotations

from pathlib import Path

import pytest

from forecasting import checks, config
from forecasting.backtest import cutoffs, month_text
from forecasting.panel import load_panel, series_catalog

DB = Path(__file__).resolve().parent.parent / "samples" / "adventureworks.sqlite"
pytestmark = pytest.mark.skipif(not DB.is_file(), reason="samples/adventureworks.sqlite is not present")


def test_real_panel_shape_checks_and_origins():
    panel, last = load_panel(DB)
    assert last == "2013-11"
    assert panel["period"].min() == "2011-01" and panel["period"].nunique() == 35
    assert panel["series_id"].nunique() == 40
    assert all(r.ok for r in checks.run_checks(panel, DB, config.FIRST_MONTH, last))
    cuts = [month_text(c) for c in cutoffs(panel)]
    assert len(cuts) == 9 and cuts[0] == "2012-12" and cuts[-1] == "2013-08"
    bottom = series_catalog(panel).query("level == 'category_territory'")
    assert bottom["status"].value_counts().to_dict() == {"ok": 34, "too_short": 6}
