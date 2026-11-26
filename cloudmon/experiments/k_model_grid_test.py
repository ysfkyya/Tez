"""
Her (senaryo, model, k) kombinasyonunun TEST başarımı — yalnızca RAPORLAMA amaçlı.

Ana hat (main.py) her senaryo için tek bir (model, hiperparametre, k) üçlüsünü
CV ile seçer ve yalnızca onu test eder. Bu betik ise "25 özellikte hangi model
en iyi, 50'de hangisi?" sorusunu yanıtlamak için 6 model × 4 k = 24 kombinasyonun
her birini test kümesinde değerlendirir.

Her (model, k) için hiperparametre, ana hattın CV ızgarasından
(results/reports/capacity_cv_grid.csv) o (model, k) için en düşük CV RMSE'yi veren
ayardır; test kümesi hiperparametre seçimine girmez.

ÖNEMLİ: Bu tablodaki test sonuçları model SEÇİMİ için kullanılmamalıdır; seçim
CV ile yapılır. Test sonucuna bakarak model değiştirmek bilgi sızıntısıdır.

Çıktı: results/reports/k_model_test_grid.csv
Çalıştırma: venv/bin/python experiments/k_model_grid_test.py  (main.py sonrası)
"""

import os
import sys
import json
import time
import pandas as pd
from joblib import Parallel, delayed

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import RAW_DIR, RESULTS_DIR, CAPACITY_TARGETS, FORECAST_HORIZONS
from src.preprocessing.feature_engineering import build_feature_matrix, prepare_capacity_dataset
from src.models.capacity_predictor import fit_predict
from src.models.evaluation import point_metrics, mase_scale

REPORTS = os.path.join(RESULTS_DIR, "reports")


def _run(key, model, k, params, cv_rmse, ds, selected):
    names = list(ds["feature_names"])
    X, y = ds["X_train"].astype(float), ds["y_train"].astype(float)
    X_te, y_te = ds["X_test"].astype(float), ds["y_test"].astype(float)
    pred, _, _ = fit_predict(model, json.loads(params), k, X, y, X_te, names)
    met = point_metrics(y_te, pred, mase_scale(ds["y_now_train"], y))
    return {"scenario": key, "model": model, "k": k, "params": params,
            "cv_rmse": round(cv_rmse, 4), **{m: round(v, 4) for m, v in met.items()},
            "cv_secimi": selected}


def main():
    t0 = time.time()
    m = pd.read_csv(os.path.join(RAW_DIR, "metrics.csv"), parse_dates=["timestamp"])
    l = pd.read_csv(os.path.join(RAW_DIR, "log_features.csv"), parse_dates=["timestamp"])
    datasets = prepare_capacity_dataset(build_feature_matrix(m, l))

    grid = pd.read_csv(os.path.join(REPORTS, "capacity_cv_grid.csv"))
    summary = pd.read_csv(os.path.join(REPORTS, "capacity_summary.csv")).set_index("senaryo")

    tasks = []
    for h in FORECAST_HORIZONS:
        for col in CAPACITY_TARGETS:
            key = f"{col}_{h}h"
            ds = datasets[key]
            n_all = len(ds["feature_names"])
            g = grid[grid.scenario == key].copy()
            g["k"] = g["k"].fillna(n_all).astype(int).clip(upper=n_all)
            best = g.loc[g.groupby(["model", "k"]).cv_rmse.idxmin()]
            sel = summary.loc[key]
            for r in best.itertuples():
                selected = (r.model == sel.model and r.k == int(sel.k))
                tasks.append((key, r.model, int(r.k), r.params, r.cv_rmse, ds, selected))

    print(f"{len(tasks)} kombinasyon eğitiliyor...", flush=True)
    rows = Parallel(n_jobs=-1)(delayed(_run)(*t) for t in tasks)
    out = pd.DataFrame(rows).sort_values(["scenario", "k", "model"])
    out.to_csv(os.path.join(REPORTS, "k_model_test_grid.csv"), index=False)

    # Tutarlılık denetimi: CV'nin seçtiği kurulum ana hattın sonucuyla aynı olmalı
    for key, r in out[out.cv_secimi].set_index("scenario").iterrows():
        ref = summary.loc[key, "R2"]
        flag = "OK" if abs(r.R2 - ref) < 1e-3 else "UYUMSUZ"
        print(f"  {key:28s} {r.model:10s} k={r.k:3d} R2={r.R2:.4f} (main: {ref:.4f}) {flag}")
    print(f"Bitti ({time.time() - t0:.0f} s) → results/reports/k_model_test_grid.csv")


if __name__ == "__main__":
    main()
