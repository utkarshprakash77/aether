"""Causal feature engineering. Two implementations that MUST agree (tested):

* `batch_features(df)`      – vectorised over a partition holding complete customer histories.
* `OnlineFeatureStore`      – per-event state for streaming / API scoring.

Leakage rule: every behavioural feature for event *i* uses only events of the same customer that precede *i*;
labels are never used. Group stats use the regularised z-score (std + 0.35) so tiny histories cannot blow up.
"""
from __future__ import annotations
from collections import deque
import numpy as np, pandas as pd
from ..data.generator import CATEGORIES, CHANNELS

CAT_CODE = {c: i for i, c in enumerate(CATEGORIES)}
CH_CODE = {c: i for i, c in enumerate(CHANNELS)}
CAP_SECS = 30 * 86400
FEATURES = ["log_amount", "amount_z", "amount_to_max", "txn_1h", "txn_24h", "log_sum_24h", "log_secs_since_last", "hour", "is_night", "dow",
            "mcc_code", "channel_code", "card_present", "is_foreign", "new_device", "new_country", "device_rooted", "account_age_days",
            "log_n_prior", "utilization"]
RAW_NEEDED = ["txn_id", "customer_id", "ts", "amount", "merchant_category", "country", "channel", "device_id", "device_rooted",
              "home_country", "account_age_days", "credit_limit"]
STD_EPS = 0.35


def _secs(ts: pd.Series) -> np.ndarray:
    return ts.dt.as_unit("s").astype("int64").to_numpy()


def batch_features(df: pd.DataFrame) -> pd.DataFrame:
    """Returns a frame aligned (by position) with `df`."""
    df = df.reset_index(drop=True)
    n = len(df)
    if n == 0: return pd.DataFrame(columns=FEATURES)
    order = np.argsort(df["customer_id"].to_numpy(), kind="stable")
    ts_all = _secs(df["ts"])
    # stable sort by (customer, ts): first by ts then stable by customer
    o1 = np.argsort(ts_all, kind="stable"); order = o1[np.argsort(df["customer_id"].to_numpy()[o1], kind="stable")]
    d = df.iloc[order].reset_index(drop=True)
    cust = d["customer_id"].to_numpy(); t = _secs(d["ts"]); amt = d["amount"].to_numpy(float)
    idx = np.arange(n)
    first = np.r_[True, cust[1:] != cust[:-1]]
    gstart = np.maximum.accumulate(np.where(first, idx, 0))
    n_prior = idx - gstart
    la = np.log1p(amt)
    pre1 = np.cumsum(la) - la; pre2 = np.cumsum(la * la) - la * la
    S1 = pre1 - pre1[gstart]; S2 = pre2 - pre2[gstart]
    with np.errstate(divide="ignore", invalid="ignore"):
        mean = np.where(n_prior > 0, S1 / np.maximum(n_prior, 1), 0.0)
        var = np.where(n_prior > 0, S2 / np.maximum(n_prior, 1) - mean ** 2, 0.0)
    std = np.sqrt(np.maximum(var, 0))
    z = np.where(n_prior >= 3, (la - mean) / (std + STD_EPS), 0.0)
    cm = pd.Series(amt).groupby(cust).cummax().to_numpy()
    prior_max = np.where(first, np.nan, np.r_[np.nan, cm[:-1]])
    amount_to_max = np.where(n_prior > 0, np.clip(amt / np.where(np.isfinite(prior_max) & (prior_max > 0), prior_max, 1), 0, 50), 1.0)
    cid = np.cumsum(first) - 1                                    # monotonic group id
    key = cid.astype(np.int64) * (1 << 32) + t
    l1 = np.searchsorted(key, key - 3600, side="left"); l24 = np.searchsorted(key, key - 86400, side="left")
    txn_1h = idx - l1; txn_24h = idx - l24
    pa = np.cumsum(amt) - amt
    sum24 = pa[idx] - pa[l24]
    prev_t = np.r_[0, t[:-1]]
    since = np.where(first, CAP_SECS, np.minimum(t - prev_t, CAP_SECS))
    dev_first = (d.groupby(["customer_id", "device_id"], sort=False).cumcount() == 0).to_numpy()
    cty_first = (d.groupby(["customer_id", "country"], sort=False).cumcount() == 0).to_numpy()
    hour = d["ts"].dt.hour.to_numpy(); dow = d["ts"].dt.day_of_week.to_numpy()
    chan = d["channel"].map(CH_CODE).fillna(1).to_numpy()
    out = pd.DataFrame({
        "log_amount": la, "amount_z": z, "amount_to_max": amount_to_max, "txn_1h": txn_1h, "txn_24h": txn_24h,
        "log_sum_24h": np.log1p(sum24), "log_secs_since_last": np.log1p(since), "hour": hour,
        "is_night": ((hour < 5) | (hour >= 23)).astype(int), "dow": dow,
        "mcc_code": d["merchant_category"].map(CAT_CODE).fillna(CAT_CODE["unknown"]).to_numpy(), "channel_code": chan,
        "card_present": np.isin(chan, [CH_CODE["pos"], CH_CODE["atm"]]).astype(int),
        "is_foreign": (d["country"].to_numpy() != d["home_country"].to_numpy()).astype(int),
        "new_device": (dev_first & (n_prior > 0)).astype(int), "new_country": (cty_first & (n_prior > 0)).astype(int),
        "device_rooted": d["device_rooted"].fillna(0).to_numpy().astype(int), "account_age_days": d["account_age_days"].to_numpy(),
        "log_n_prior": np.log1p(n_prior), "utilization": np.clip(amt / d["credit_limit"].to_numpy(float), 0, 5),
    })
    res = pd.DataFrame(index=np.arange(n), columns=FEATURES, dtype=float)
    res.iloc[order] = out[FEATURES].to_numpy()
    return res.astype({c: float for c in FEATURES})


class _State:
    __slots__ = ("n", "s1", "s2", "mx", "recent", "devices", "countries", "last_t")
    def __init__(self):
        self.n = 0; self.s1 = 0.0; self.s2 = 0.0; self.mx = 0.0; self.recent = deque(); self.devices = set(); self.countries = set(); self.last_t = None


class OnlineFeatureStore:
    """Per-customer incremental state. `features()` is read-only; `update()` folds the event in after scoring."""
    def __init__(self): self.s: dict[int, _State] = {}

    def features(self, e: dict, home_country: str, account_age_days: int, credit_limit: float) -> dict:
        st = self.s.get(e["customer_id"]) or _State()
        t = int(pd.Timestamp(e["ts"]).timestamp()); amt = float(e["amount"]); la = np.log1p(amt); n = st.n
        mean = st.s1 / n if n else 0.0; std = float(np.sqrt(max(st.s2 / n - mean ** 2, 0))) if n else 0.0
        z = (la - mean) / (std + STD_EPS) if n >= 3 else 0.0
        c1 = sum(1 for (tt, _) in st.recent if tt >= t - 3600); c24 = sum(1 for (tt, _) in st.recent if tt >= t - 86400)
        s24 = sum(a for (tt, a) in st.recent if tt >= t - 86400)
        since = CAP_SECS if st.last_t is None else min(t - st.last_t, CAP_SECS)
        ts = pd.Timestamp(e["ts"]); hour = ts.hour; chan = CH_CODE.get(e["channel"], 1)
        return {"log_amount": la, "amount_z": z, "amount_to_max": min(amt / st.mx, 50) if n and st.mx > 0 else 1.0, "txn_1h": c1, "txn_24h": c24,
                "log_sum_24h": np.log1p(s24), "log_secs_since_last": np.log1p(since), "hour": hour, "is_night": int(hour < 5 or hour >= 23), "dow": ts.day_of_week,
                "mcc_code": CAT_CODE.get(e["merchant_category"], CAT_CODE["unknown"]), "channel_code": chan, "card_present": int(chan in (CH_CODE["pos"], CH_CODE["atm"])),
                "is_foreign": int(e["country"] != home_country), "new_device": int(n > 0 and e["device_id"] not in st.devices),
                "new_country": int(n > 0 and e["country"] not in st.countries), "device_rooted": int(e.get("device_rooted") or 0),
                "account_age_days": account_age_days, "log_n_prior": np.log1p(n), "utilization": min(amt / credit_limit, 5)}

    def update(self, e: dict) -> None:
        st = self.s.setdefault(e["customer_id"], _State())
        t = int(pd.Timestamp(e["ts"]).timestamp()); amt = float(e["amount"]); la = np.log1p(amt)
        st.n += 1; st.s1 += la; st.s2 += la * la; st.mx = max(st.mx, amt); st.last_t = t
        st.devices.add(e["device_id"]); st.countries.add(e["country"]); st.recent.append((t, amt))
        while st.recent and st.recent[0][0] < t - 86400: st.recent.popleft()

    def warm(self, df: pd.DataFrame) -> int:
        """Replay history (must be time-ordered per customer) to rebuild state."""
        d = df.sort_values(["customer_id", "ts"], kind="stable")
        for e in d[["customer_id", "ts", "amount", "country", "device_id"]].itertuples(index=False):
            self.update({"customer_id": e.customer_id, "ts": e.ts, "amount": e.amount, "country": e.country, "device_id": e.device_id})
        return len(d)
