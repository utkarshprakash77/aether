"""Schema validation, row-level quality rules, imputation and de-duplication (vectorised)."""
from __future__ import annotations
import numpy as np, pandas as pd
from ..data.generator import CATEGORIES, CHANNELS, COUNTRIES

REQUIRED = {"txn_id": "object", "customer_id": "int", "ts": "datetime", "amount": "float", "merchant_id": "object", "merchant_category": "object",
            "country": "object", "channel": "object", "device_id": "int", "device_rooted": "int", "account_number": "object", "card_last4": "object"}
ALLOWED_COUNTRIES = set(COUNTRIES) | {"FR", "JP", "CA", "ZA", "MX", "CN", "NL", "CH"}
MAX_AMOUNT = 1_000_000.0


class SchemaError(Exception): ...


def check_schema(df: pd.DataFrame) -> list[str]:
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing: raise SchemaError(f"missing required columns: {missing}")
    return sorted(set(df.columns) - set(REQUIRED) - {"label", "fraud_type"})  # drift = extra, non-ignored columns


def validate_and_clean(raw: pd.DataFrame, customers: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Returns (clean_df, report). Rejected rows are returned in report['rejected'] (reason, row sample)."""
    extra = check_schema(raw)
    df = raw.copy(); n_in = len(df)
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce"); df["customer_id"] = pd.to_numeric(df["customer_id"], errors="coerce")
    df["ts"] = pd.to_datetime(df["ts"], errors="coerce")
    reason = pd.Series("", index=df.index)
    def mark(mask, why): 
        nonlocal reason; reason = reason.mask(mask & (reason == ""), why)
    mark(df["txn_id"].isna() | df["customer_id"].isna(), "missing_key")
    mark(df["ts"].isna(), "bad_timestamp")
    mark(~np.isfinite(df["amount"]), "null_amount")
    mark((df["amount"] <= 0) | (df["amount"] > MAX_AMOUNT), "amount_out_of_range")
    mark(df["country"].notna() & ~df["country"].isin(ALLOWED_COUNTRIES), "invalid_country")
    mark(~df["channel"].isin(CHANNELS), "invalid_channel")
    mark(~df["customer_id"].isin(customers["customer_id"]) & df["customer_id"].notna(), "unknown_customer")
    bad = reason != ""
    rejected = df[bad].assign(_reason=reason[bad])
    good = df[~bad].copy()
    # dedupe on primary key (keep first occurrence)
    dups = int(good.duplicated("txn_id", keep="first").sum()); good = good.drop_duplicates("txn_id", keep="first")
    # missing-value handling
    miss_cat = int(good["merchant_category"].isna().sum()); good["merchant_category"] = good["merchant_category"].where(good["merchant_category"].isin(CATEGORIES), "unknown")
    miss_cty = good["country"].isna()
    home = good["customer_id"].map(customers.set_index("customer_id")["home_country"])
    good.loc[miss_cty, "country"] = home[miss_cty]
    good["device_rooted"] = good["device_rooted"].fillna(0).astype(int); good["customer_id"] = good["customer_id"].astype("int64")
    good["merchant_id"] = good["merchant_id"].fillna("M0")
    report = {"rows_in": n_in, "rows_valid": len(good), "rows_rejected": int(bad.sum()), "rows_duplicates": dups,
              "imputed_category": miss_cat, "imputed_country": int(miss_cty.sum()), "schema_drift_columns": extra,
              "reject_reasons": rejected["_reason"].value_counts().to_dict(),
              "rejected": rejected.head(20).assign(ts=lambda x: x["ts"].astype(str)).drop(columns=["_reason"], errors="ignore").to_dict("records"),
              "reject_rate": float(bad.mean()) if n_in else 0.0,
              "null_rates": {c: float(df[c].isna().mean()) for c in ("merchant_category", "country", "amount")}}
    report["rejected_samples"] = [{"reason": rr, "payload": str(rec)} for rr, rec in zip(rejected["_reason"].head(20), report["rejected"])]
    return good.reset_index(drop=True), report
