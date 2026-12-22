import numpy as np, pandas as pd, pytest
from app.data.generator import gen_customers, gen_transactions_partition
from app.ml.features import batch_features, OnlineFeatureStore, FEATURES


@pytest.fixture(scope="module")
def frame():
    cust = gen_customers(300, 3)
    df = gen_transactions_partition(cust, 20_000, pd.Timestamp("2026-01-01"), 60, 5, 0)
    df = df.merge(cust[["customer_id", "home_country", "account_age_days", "credit_limit"]], on="customer_id")
    return df


def test_batch_online_parity(frame):
    sub = frame[frame.customer_id.isin(frame.customer_id.unique()[:25])].sort_values(["customer_id", "ts"], kind="stable").reset_index(drop=True)
    b = batch_features(sub)
    store = OnlineFeatureStore(); rows = []
    for e in sub.to_dict("records"):
        rows.append(store.features(e, e["home_country"], e["account_age_days"], e["credit_limit"])); store.update(e)
    o = pd.DataFrame(rows)[FEATURES]
    np.testing.assert_allclose(b[FEATURES].to_numpy(float), o.to_numpy(float), rtol=1e-6, atol=1e-6)


def test_no_future_leakage(frame):
    """Features of earlier rows must not change when later events are appended/removed."""
    c = frame.customer_id.iloc[0]
    sub = frame[frame.customer_id == c].sort_values("ts", kind="stable").reset_index(drop=True)
    k = len(sub) // 2
    full = batch_features(sub); head = batch_features(sub.iloc[:k])
    np.testing.assert_allclose(full.iloc[:k].to_numpy(float), head.to_numpy(float), rtol=1e-9)


def test_labels_not_used(frame):
    sub = frame.head(2000).copy(); a = batch_features(sub)
    sub["label"] = 1 - sub["label"]; b = batch_features(sub)
    pd.testing.assert_frame_equal(a, b)


def test_input_order_invariant(frame):
    sub = frame.head(3000).copy(); a = batch_features(sub)
    shuf = sub.sample(frac=1, random_state=1); b = batch_features(shuf)
    b.index = shuf.index  # position->original
    pd.testing.assert_frame_equal(a, b.sort_index().reset_index(drop=True), check_exact=False, rtol=1e-9)
