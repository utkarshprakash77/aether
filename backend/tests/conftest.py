"""Session fixture builds a small, fully isolated environment: temp SQLite DB + synthetic data + trained model + batch pipeline run."""
import os, tempfile, pathlib, pytest
_tmp = pathlib.Path(tempfile.mkdtemp(prefix="aether-test-"))
os.environ.update({"AETHER_DATABASE_URL": f"sqlite:///{_tmp}/t.db", "AETHER_DATA_DIR": str(_tmp), "AETHER_ENV": "dev", "AETHER_SEED_PASSWORD": "Test-Passw0rd!",
                   "AETHER_CHECKPOINT_DB": str(_tmp / "ckpt.db")})

@pytest.fixture(scope="session")
def env():
    from app.data.generator import write_transactions, gen_vendors, gen_invoices
    from app.ml.train import train
    from app.pipeline.batch import run_batch
    from app.db import init_db
    from app.config import get_settings
    init_db(); s = get_settings(); d = s.synth_dir
    write_transactions(d, 60_000, 1200, 4, days=120, seed=5)
    v = gen_vendors(); v.to_parquet(d / "vendors.parquet"); gen_invoices(v).to_parquet(d / "invoices.parquet")
    meta = train(d, s.model_dir, n_estimators=150)
    run = run_batch(d)
    return {"meta": meta, "run": run, "dir": d, "tmp": _tmp}
