"""
Filtre yöntemi karşılaştırması: |Pearson r| ve Karşılıklı Bilgi (MI).

Ana pipeline Pearson filtresini kullanır. Bu deney, aynı CV prosedürünü
(fold içi seçim, aynı model ızgarası, TimeSeriesSplit, gap = h) MI filtresiyle
tekrarlar ve iki yöntemi ÇAPRAZ DOĞRULAMA RMSE'si üzerinden karşılaştırır.
Test kümesi yöntem seçiminde kullanılmaz; yalnızca raporlanır.

Pearson sonuçları ana pipeline'ın ürettiği
results/reports/capacity_cv_grid.csv dosyasından okunur (yeniden hesaplanmaz).

Çıktılar (results/feature_selection/):
  comparison.csv          — senaryo × yöntem: en iyi CV RMSE, seçilen kurulum, test başarımı
  cv_grid_mutual_info.csv — MI için tüm CV ızgarası
  category_breakdown.csv  — seçilen kümelerde metrik / log / zaman dağılımı
  feature_scores_<yöntem>_<senaryo>.csv — tam eğitim kümesinde filtre skorları

Çalıştırma (main.py'den sonra): venv/bin/python experiments/feature_selection_experiment.py
"""

import os
import sys
import json
import time
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from config import RAW_DIR, RESULTS_DIR, CAPACITY_TARGETS, FORECAST_HORIZONS
from src.preprocessing.feature_engineering import build_feature_matrix, prepare_capacity_dataset
from src.preprocessing.feature_selection import score_features, feature_category
from src.models.capacity_predictor import cv_select_scenario, fit_predict
from src.models.evaluation import point_metrics, mase_scale

OUT_DIR = os.path.join(RESULTS_DIR, "feature_selection")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    pgrid = pd.read_csv(os.path.join(RESULTS_DIR, "reports", "capacity_cv_grid.csv"))
    m = pd.read_csv(os.path.join(RAW_DIR, "metrics.csv"), parse_dates=["timestamp"])
    l = pd.read_csv(os.path.join(RAW_DIR, "log_features.csv"), parse_dates=["timestamp"])
    datasets = prepare_capacity_dataset(build_feature_matrix(m, l))

    rows, cats, mi_grids = [], [], []
    for h in FORECAST_HORIZONS:
        for col in CAPACITY_TARGETS:
            key = f"{col}_{h}h"
            ds = datasets[key]
            names = list(ds["feature_names"])
            X, y = ds["X_train"].astype(float), ds["y_train"].astype(float)
            X_te, y_te = ds["X_test"].astype(float), ds["y_test"].astype(float)
            scale = mase_scale(ds["y_now_train"], y)

            t0 = time.time()
            mgrid, mbest = cv_select_scenario(X, y, names, h, method="mutual_info", scen=key)
            mi_grids.append(mgrid)
            psub = pgrid[pgrid.scenario == key]
            pbest = psub.sort_values("cv_rmse").iloc[0]
            pbest = pbest.copy()
            pbest["k_eff"] = pbest["k"]

            for method, best in [("pearson", pbest), ("mutual_info", mbest)]:
                pred, _, feats = fit_predict(best.model, json.loads(best.params), best.k_eff,
                                             X, y, X_te, names, method)
                met = point_metrics(y_te, pred, scale)
                rows.append({"scenario": key, "method": method, "model": best.model,
                             "k": int(best.k_eff), "params": best.params,
                             "cv_rmse": round(float(best.cv_rmse), 4),
                             **{k: round(v, 4) for k, v in met.items()}})
                c = pd.Series([feature_category(f) for f in feats]).value_counts()
                cats.append({"scenario": key, "method": method, "k": int(best.k_eff),
                             "metrik": int(c.get("metrik", 0)), "log": int(c.get("log", 0)),
                             "zaman": int(c.get("zaman", 0))})
                score_features(X, y, names, method).to_csv(
                    os.path.join(OUT_DIR, f"feature_scores_{method}_{key}.csv"), index=False)
            print(f"[{key}] Pearson CV={pbest.cv_rmse:.3f} ({pbest.model}, k={int(pbest.k_eff)}) | "
                  f"MI CV={mbest.cv_rmse:.3f} ({mbest.model}, k={int(mbest.k_eff)})  "
                  f"({time.time() - t0:.0f}s)", flush=True)

    res = pd.DataFrame(rows)
    res.to_csv(os.path.join(OUT_DIR, "comparison.csv"), index=False)
    pd.DataFrame(cats).to_csv(os.path.join(OUT_DIR, "category_breakdown.csv"), index=False)
    pd.concat(mi_grids).drop(columns="k").rename(columns={"k_eff": "k"}).to_csv(
        os.path.join(OUT_DIR, "cv_grid_mutual_info.csv"), index=False)
    piv = res.pivot(index="scenario", columns="method", values="cv_rmse")
    piv["kazanan (CV)"] = piv.idxmin(axis=1)
    print(piv.to_string())


if __name__ == "__main__":
    main()
