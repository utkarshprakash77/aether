"""Optional PySpark batch job (same rules as app/pipeline/validate.py) for datasets larger than one node's memory.
NOT executed in the authoring environment unless pyspark + Java are present — see docs/BENCHMARKS.md for what was and wasn't run.
    spark-submit scripts/spark_batch_job.py --input data/synth --output data/spark_out
Produces: clean transactions with causal window features (Parquet, partitioned by customer bucket) + a quality report."""
import argparse
from pyspark.sql import SparkSession, Window, functions as F

CATS = ["grocery", "restaurants", "fuel", "retail", "travel", "electronics", "utilities", "healthcare", "entertainment", "jewelry", "gambling", "crypto", "atm_cash", "money_transfer", "unknown"]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--input", required=True); ap.add_argument("--output", required=True); a = ap.parse_args()
    sp = SparkSession.builder.appName("aether-batch").getOrCreate()
    raw = sp.read.parquet(f"{a.input}/transactions-part-*.parquet"); cust = sp.read.parquet(f"{a.input}/customers.parquet")
    n_in = raw.count()
    valid = (raw.filter(F.col("txn_id").isNotNull() & F.col("customer_id").isNotNull() & F.col("ts").isNotNull() & (F.col("amount") > 0) & (F.col("amount") <= 1_000_000)
                        & F.col("channel").isin("pos", "online", "atm", "mobile"))
                .join(cust.select("customer_id", "home_country", "account_age_days", "credit_limit"), "customer_id", "inner")
                .withColumn("merchant_category", F.when(F.col("merchant_category").isin(CATS), F.col("merchant_category")).otherwise("unknown"))
                .withColumn("country", F.coalesce("country", "home_country")).dropDuplicates(["txn_id"]))
    w = Window.partitionBy("customer_id").orderBy(F.col("ts").cast("long"))
    w1h = w.rangeBetween(-3600, -1); w24 = w.rangeBetween(-86400, -1); wp = w.rowsBetween(Window.unboundedPreceding, -1)   # strictly PRIOR events -> no leakage
    la = F.log1p("amount")
    out = (valid.withColumn("txn_1h", F.count("txn_id").over(w1h)).withColumn("txn_24h", F.count("txn_id").over(w24)).withColumn("sum_24h", F.coalesce(F.sum("amount").over(w24), F.lit(0.0)))
           .withColumn("n_prior", F.count("txn_id").over(wp)).withColumn("mean_la", F.avg(la).over(wp)).withColumn("std_la", F.stddev_pop(la).over(wp))
           .withColumn("amount_z", F.when(F.col("n_prior") >= 3, (la - F.col("mean_la")) / (F.coalesce("std_la", F.lit(0.0)) + 0.35)).otherwise(0.0))
           .withColumn("is_foreign", (F.col("country") != F.col("home_country")).cast("int")).withColumn("bucket", F.col("customer_id") % 64))
    out.write.mode("overwrite").partitionBy("bucket").parquet(f"{a.output}/features")
    n_ok = out.count(); print({"rows_in": n_in, "rows_valid_unique": n_ok, "rejected_or_duplicate": n_in - n_ok})
    sp.stop()


if __name__ == "__main__": main()
