"""
SHAP tabanlı açıklanabilirlik modülü — Kapasite tahmini.

Her senaryo için çapraz doğrulama ile SEÇİLEN modelin SHAP değerleri hesaplanır
(Lundberg ve Lee, 2017):
  • Ağaç modelleri (RF, XGBoost, LightGBM, CatBoost) → TreeSHAP (kesin, hızlı)
  • Doğrusal modeller (LR, Lasso)                   → LinearSHAP; model ölçeklenmiş
    girdilerle eğitildiği için açıklama da ölçeklenmiş girdiler üzerinde yapılır
    (ölçekleme doğrusal olduğundan katkılar özgün özelliklere birebir karşılık gelir).

Arka plan ve açıklanan örneklem sabit tohumla seçilir (tekrarlanabilirlik).

Çıktılar: bar, beeswarm ve bağımlılık grafikleri + sayısal önem tablosu (CSV).
"""

import os
import sys
import warnings
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

warnings.filterwarnings("ignore")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from config import RESULTS_DIR, CAPACITY_TARGETS, FORECAST_HORIZONS, SEED
from src.preprocessing.feature_selection import feature_category

import shap

_TOP_N = 20
_N_EXPLAIN = 500
_N_BACKGROUND = 200


def _explain(model, mname, X_bg, X_ex, linear: bool):
    if linear:
        scaler, est = model.steps[0][1], model.steps[-1][1]
        bg, ex = scaler.transform(X_bg), scaler.transform(X_ex)
        explainer = shap.LinearExplainer(est, shap.maskers.Independent(bg, max_samples=len(bg)))
        return explainer.shap_values(ex)
    explainer = shap.TreeExplainer(model)
    return np.asarray(explainer.shap_values(X_ex))


def explain_capacity(capacity_results: dict, datasets: dict) -> dict:
    from src.models.capacity_predictor import LINEAR_MODELS, selected_model_name

    summary = {}
    for h in FORECAST_HORIZONS:
        for col in CAPACITY_TARGETS:
            key = f"{col}_{h}h"
            val, ds = capacity_results.get(key), datasets.get(key)
            if val is None or ds is None:
                continue
            sel   = selected_model_name(val)
            mres  = val["models"][sel]
            feats = mres["_features"]
            names = list(ds["feature_names"])
            idx   = [names.index(f) for f in feats]
            X_tr  = ds["X_train"][:, idx].astype(float)
            X_te  = ds["X_test"][:, idx].astype(float)

            rng  = np.random.default_rng(SEED)
            ex_i = np.sort(rng.choice(len(X_te), min(_N_EXPLAIN, len(X_te)), replace=False))
            bg_i = np.sort(rng.choice(len(X_tr), min(_N_BACKGROUND, len(X_tr)), replace=False))
            X_ex = X_te[ex_i]

            try:
                sv = _explain(mres["_model"], sel, X_tr[bg_i], X_ex, sel in LINEAR_MODELS)
            except Exception as e:
                raise RuntimeError(f"SHAP hesaplanamadı ({key}, {sel}): {e}") from e

            imp = np.abs(sv).mean(axis=0)
            imp_df = (pd.DataFrame({"feature": feats, "importance": imp,
                                    "category": [feature_category(f) for f in feats]})
                      .sort_values("importance", ascending=False).reset_index(drop=True))
            imp_df["share"] = imp_df["importance"] / imp_df["importance"].sum()
            imp_df.to_csv(os.path.join(RESULTS_DIR, "reports", f"shap_capacity_{col}_{h}h.csv"),
                          index=False)

            title = f"{col} ({h}s) — {sel}"
            _plot_bar(imp_df, f"Kapasite SHAP — {title}", f"shap_capacity_bar_{col}_{h}h.png")
            _plot_beeswarm(sv, feats, X_ex, f"Kapasite SHAP özeti — {title}",
                           f"shap_capacity_beeswarm_{col}_{h}h.png")
            _plot_dependence(sv, feats, imp_df, X_ex, f"shap_capacity_dep_{col}_{h}h.png")

            cat_share = imp_df.groupby("category")["share"].sum().round(4).to_dict()
            summary[key] = {
                "best_model": sel,
                "top_features": imp_df.head(10)[["feature", "importance"]].to_dict("records"),
                "category_share": cat_share,
            }
            print(f"    SHAP → {key} ({sel})  en etkili: {imp_df.iloc[0]['feature']}  "
                  f"pay(metrik/log/zaman)={cat_share}", flush=True)
    return summary


def _save(fname):
    out = os.path.join(RESULTS_DIR, "figures", fname)
    plt.savefig(out, dpi=150, bbox_inches="tight")
    plt.close("all")
    print(f"  → {out}")


def _plot_bar(imp_df, title, fname):
    top = imp_df.head(_TOP_N)
    colors = top["category"].map({"metrik": "steelblue", "log": "darkorange", "zaman": "seagreen"})
    fig, ax = plt.subplots(figsize=(9, 6))
    ax.barh(top["feature"][::-1], top["importance"][::-1], color=colors[::-1])
    ax.set_xlabel("Ortalama |SHAP değeri|")
    ax.set_title(title, fontsize=10)
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=c, label=l) for l, c in
                       [("metrik", "steelblue"), ("log", "darkorange"), ("zaman", "seagreen")]],
              fontsize=8, loc="lower right")
    plt.tight_layout()
    _save(fname)


def _plot_beeswarm(sv, names, X, title, fname):
    top = np.argsort(np.abs(sv).mean(axis=0))[::-1][:_TOP_N]
    expl = shap.Explanation(values=sv[:, top], data=X[:, top], feature_names=[names[i] for i in top])
    plt.figure(figsize=(10, 7))
    shap.plots.beeswarm(expl, show=False, max_display=_TOP_N)
    plt.title(title, fontsize=10)
    plt.tight_layout()
    _save(fname)


def _plot_dependence(sv, names, imp_df, X, fname):
    top2 = imp_df.head(2)["feature"].tolist()
    fig, axes = plt.subplots(1, len(top2), figsize=(6 * len(top2), 5), squeeze=False)
    for ax, feat in zip(axes[0], top2):
        i = names.index(feat)
        ax.scatter(X[:, i], sv[:, i], alpha=0.4, s=10, color="steelblue")
        ax.axhline(0, color="gray", lw=0.5)
        ax.set_xlabel(feat)
        ax.set_ylabel("SHAP değeri")
        ax.set_title(f"Bağımlılık: {feat}")
    plt.tight_layout()
    _save(fname)
