import pandas as pd
from app.vendor import engine as V
from app.db import query


def test_vendor_scale_and_totals(env):
    s = V.summary(); assert s["vendors"] >= 200 and s["total"] > 0
    assert abs(sum(r["spend"] for r in V.category_spend()) - s["total"]) < 1
    top = V.top_vendors(10); assert len(top) == 10 and top[0]["spend"] >= top[-1]["spend"]


def test_concentration_bounds(env):
    c = V.concentration(); assert 0 < c["hhi"] < 1 and c["top1_share"] <= c["top5_share"] <= c["top10_share"] <= 1


def test_duplicate_detection_recall(env):
    gt = pd.read_parquet(env["dir"] / "invoices.parquet"); d = V.duplicates()
    # ground truth flags the *injected copy*; the copy shares number (exact) or amount+vendor (near) with its original
    found_exact = {i for r in d["exact"] for i in r["invoice_ids"]}; found_prob = {i for r in d["probable"] for i in r["invoice_ids"]}
    assert len(gt[gt.gt_dup == 1]) > 0 and len(d["exact"]) >= .9 * len(gt[gt.gt_dup == 1]) 
    assert len(d["probable"]) >= .8 * len(gt[gt.gt_dup == 2])
    assert d["total_exposure"] > 0


def test_spike_detection_finds_injected_spikes(env):
    gt = pd.read_parquet(env["dir"] / "invoices.parquet"); flagged = {x["invoice_id"] for x in V.invoice_outliers(min_amount=1000)}
    spikes = gt[(gt.gt_spike == 1) & (gt.amount > 40_000)]; hit = sum(i in flagged for i in spikes.invoice_id)
    precision = len(flagged & set(gt[gt.gt_spike == 1].invoice_id)) / max(len(flagged), 1)
    assert len(spikes) and hit / len(spikes) > .5, (hit, len(spikes)); assert precision > .3, precision


def test_inefficiencies_and_performance(env):
    i = V.inefficiencies(); assert 0 < i["maverick_spend"]["share_of_spend"] < 1
    p = V.performance(); assert len(p) >= 200 and 0 <= p[0]["score"] <= 100


def test_period_comparison(env):
    q = V.period_comparison("quarter"); assert q[0]["prev"] is None and q[-1]["change_pct"] is not None
