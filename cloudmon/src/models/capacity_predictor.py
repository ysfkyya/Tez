"""
Kapasite tahmin modülü.

Metodoloji (her kaynak × ufuk senaryosu için ayrı uygulanır)
------------------------------------------------------------
1. Bölme      : Zamana göre eğitim / test. Eğitimin son h saati arındırılır
                (purging; bkz. feature_engineering.prepare_capacity_dataset).
2. Özellik    : Filtre tipi seçim — |Pearson r| ile ilk k özellik,
                k ∈ {25, 50, 100, tümü}. Seçim, seçim yanlılığını önlemek için
                her çapraz doğrulama katmanında yalnızca o katmanın eğitim
                kısmından yeniden hesaplanır (Ambroise ve McLachlan, 2002).
3. Modeller   : Doğrusal Regresyon, Lasso, Rastgele Orman, XGBoost, LightGBM,
                CatBoost. Her model için küçük bir hiperparametre ızgarası.
4. Seçim      : Genişleyen pencereli zaman serisi çapraz doğrulaması
                (TimeSeriesSplit, 3 katman, katmanlar arası boşluk = h).
                Senaryo başına en düşük ortalama CV RMSE'ye sahip
                (model, k, hiperparametre) üçlüsü seçilir. TEST KÜMESİ SEÇİMDE
                KULLANILMAZ; yalnızca seçilmiş kurulumların nihai başarımını
                raporlamak için bir kez kullanılır.
5. Kıyaslar   : Naif (ŷ(t+h) = y(t)) ve mevsimsel naif (ŷ(t+h) = y(t+h−168)).
6. Ölçütler   : MAE, RMSE, R², MAPE, MASE; seçilen model ile naif tahmin
                arasında Diebold–Mariano (HLN düzeltmeli) testi.

Çıktılar
--------
results/reports/capacity_results.json  — senaryo başına tüm modellerin CV ve test sonuçları
results/reports/capacity_cv_grid.csv   — tüm (model, k, hiperparametre) CV sonuçları
results/reports/capacity_summary.csv   — tez tablosu: senaryo başına seçilen kurulum
data/processed/models/capacity_<senaryo>.pkl — seçilen modelin eğitilmiş hali
"""

import os
import sys
import json
import time
import glob
import itertools
import warnings

import joblib
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from joblib import Parallel, delayed
from scipy import stats

from sklearn.base            import clone
from sklearn.pipeline        import make_pipeline
from sklearn.preprocessing   import StandardScaler
from sklearn.model_selection import TimeSeriesSplit
from sklearn.linear_model    import LinearRegression, Lasso
from sklearn.ensemble        import RandomForestRegressor
from xgboost                 import XGBRegressor
from lightgbm                import LGBMRegressor
from catboost                import CatBoostRegressor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from config import (CAPACITY_TARGETS, FORECAST_HORIZONS, THRESHOLDS, RESULTS_DIR,
                    DATA_DIR, TRAIN_END_DATE, END_DATE, SEED)
from src.preprocessing.feature_selection import score_features, select_top_k
from src.models.evaluation import point_metrics, mase_scale, rmse, diebold_mariano

warnings.filterwarnings("ignore")

_MODEL_DIR = os.path.join(DATA_DIR, "processed", "models")
os.makedirs(_MODEL_DIR, exist_ok=True)

K_VALUES  = [25, 50, 100, None]      # None → tüm aday özellikler
CV_SPLITS = 3


def _scaled(est):
    return make_pipeline(StandardScaler(), est)


# ad → (kurucu, hiperparametre ızgarası, doğrusal mı?)
MODEL_GRIDS = {
    "Linear Regression": (
        lambda: _scaled(LinearRegression()),
        [{}], True),
    "Lasso": (
        lambda alpha: _scaled(Lasso(alpha=alpha, max_iter=50000, random_state=SEED)),
        [{"alpha": a} for a in [0.001, 0.01, 0.03, 0.1, 0.3, 1.0]], True),
    "Random Forest": (
        lambda **p: RandomForestRegressor(n_estimators=300, max_features=0.33,
                                          n_jobs=1, random_state=SEED, **p),
        [dict(max_depth=d, min_samples_leaf=l) for d, l in itertools.product([8, 16], [5, 20])],
        False),
    "XGBoost": (
        lambda **p: XGBRegressor(n_estimators=400, subsample=0.85, colsample_bytree=0.8,
                                 n_jobs=1, random_state=SEED, verbosity=0, **p),
        [dict(learning_rate=lr, max_depth=d) for lr, d in itertools.product([0.03, 0.1], [3, 6])],
        False),
    "LightGBM": (
        lambda **p: LGBMRegressor(n_estimators=400, subsample=0.85, subsample_freq=1,
                                  colsample_bytree=0.8, min_child_samples=50,
                                  n_jobs=1, random_state=SEED, verbose=-1, **p),
        [dict(learning_rate=lr, num_leaves=nl) for lr, nl in itertools.product([0.03, 0.1], [15, 31])],
        False),
    "CatBoost": (
        lambda **p: CatBoostRegressor(iterations=400, thread_count=1, random_seed=SEED,
                                      verbose=0, allow_writing_files=False, **p),
        [dict(learning_rate=lr, depth=d) for lr, d in itertools.product([0.03, 0.1], [4, 6])],
        False),
}
LINEAR_MODELS = {m for m, (_, _, lin) in MODEL_GRIDS.items() if lin}

_RESOURCE_LABELS = {
    "vcpu_usage_percent":   "vCPU Kullanımı (%)",
    "memory_usage_percent": "Bellek Kullanımı (%)",
    "disk_usage_percent":   "Disk Kullanımı (%)",
}
# Kaynak → kurulu kapasite sütunu (eşik süresi hesabında genişletme tespiti için)
_CAPACITY_TOTAL_COL = {
    "vcpu_usage_percent":   "vcpu_total",
    "memory_usage_percent": "memory_total_gb",
    "disk_usage_percent":   "disk_total_tb",
}


def build_model(mname: str, params: dict):
    ctor = MODEL_GRIDS[mname][0]
    return ctor(**params) if params else ctor()


# ── Çapraz doğrulama ─────────────────────────────────────────────────────────

def _fold_rankings(X, y, names, h, method: str = "pearson"):
    """Her CV katmanı için yalnızca o katmanın eğitim kısmından filtre sıralaması."""
    out = []
    for tr, va in TimeSeriesSplit(n_splits=CV_SPLITS, gap=h).split(X):
        scores = score_features(X[tr], y[tr], names, method)
        order  = [names.index(f) for f in scores["feature"]]
        out.append((tr, va, order))
    return out


def _cv_task(scen, mname, params, k, X, y, folds):
    errs = []
    for tr, va, order in folds:
        idx = order if k is None else order[:k]
        m = build_model(mname, params)
        m.fit(X[np.ix_(tr, idx)], y[tr])
        errs.append(rmse(y[va], m.predict(X[np.ix_(va, idx)])))
    return {"scenario": scen, "model": mname, "params": json.dumps(params),
            "k": k, "cv_rmse": float(np.mean(errs)), "cv_rmse_std": float(np.std(errs)),
            "cv_folds": [round(e, 4) for e in errs]}


def cv_select_scenario(X, y, names, h, method: str = "pearson", models=None,
                       k_values=None, n_jobs: int = -1, scen: str = ""):
    """
    Tek bir senaryo için CV ızgarasını çalıştırır ve seçilen kurulumu döndürür.
    Deney betikleri (ablasyon, filtre karşılaştırması) bu fonksiyonu kullanır;
    böylece ana pipeline ile birebir aynı seçim prosedürü uygulanır.

    Döndürür: (grid DataFrame, seçilen satır)
    """
    models = models or list(MODEL_GRIDS)
    k_values = k_values or K_VALUES
    folds = _fold_rankings(X, y, names, h, method)
    tasks = [(scen, m, p, k, X, y, folds)
             for m in models for p in MODEL_GRIDS[m][1] for k in k_values]
    rows = Parallel(n_jobs=n_jobs)(delayed(_cv_task)(*t) for t in tasks)
    grid = pd.DataFrame(rows)
    grid["k_eff"] = grid["k"].fillna(len(names)).astype(int).clip(upper=len(names))
    return grid, grid.sort_values("cv_rmse").iloc[0]


def fit_predict(mname, params, k, X, y, X_te, names, method: str = "pearson"):
    """Tüm eğitim kümesinde filtre sıralaması + ilk k özellik ile eğitip test tahmini döndürür."""
    rank = score_features(X, y, names, method)
    feats = select_top_k(rank, int(k))
    idx = [names.index(f) for f in feats]
    model = build_model(mname, params).fit(X[:, idx], y)
    return model.predict(X_te[:, idx]), model, feats


# ── Ana eğitim fonksiyonu ────────────────────────────────────────────────────

def train_capacity_models(datasets: dict, n_jobs: int = -1) -> dict:
    """
    datasets : prepare_capacity_dataset() çıktısı
    Döndürür : senaryo anahtarlı sonuç sözlüğü
    """
    for f in glob.glob(os.path.join(_MODEL_DIR, "*.pkl")):
        os.remove(f)

    scen_keys = [f"{c}_{h}h" for h in FORECAST_HORIZONS for c in CAPACITY_TARGETS]
    prep, tasks = {}, []
    for key in scen_keys:
        ds = datasets[key]
        h  = int(key.rsplit("_", 1)[1][:-1])
        X  = ds["X_train"].astype(float)
        y  = ds["y_train"].astype(float)
        names = list(ds["feature_names"])
        folds = _fold_rankings(X, y, names, h)
        prep[key] = (X, y, names, h, folds)
        for mname, (_, grid, _) in MODEL_GRIDS.items():
            for params in grid:
                for k in K_VALUES:
                    tasks.append((key, mname, params, k, X, y, folds))

    n_all = len(prep[scen_keys[0]][2])
    print(f"    CV ızgarası: {len(tasks)} kurulum × {CV_SPLITS} katman "
          f"({len(scen_keys)} senaryo, {len(MODEL_GRIDS)} model, k ∈ {{25, 50, 100, {n_all}}})",
          flush=True)
    t0 = time.time()
    grid_rows = Parallel(n_jobs=n_jobs, verbose=0)(delayed(_cv_task)(*t) for t in tasks)
    print(f"    CV tamamlandı ({time.time() - t0:.0f}s)", flush=True)

    grid = pd.DataFrame(grid_rows)
    grid["k_eff"] = grid["k"].fillna(n_all).astype(int)
    grid.drop(columns="k").rename(columns={"k_eff": "k"}).to_csv(
        os.path.join(RESULTS_DIR, "reports", "capacity_cv_grid.csv"), index=False)

    all_results = {}
    for key in scen_keys:
        X, y, names, h, _ = prep[key]
        ds   = datasets[key]
        col  = key.rsplit("_", 1)[0]
        X_te = ds["X_test"].astype(float)
        y_te = ds["y_test"].astype(float)
        scale = mase_scale(ds["y_now_train"], y)

        full_rank = score_features(X, y, names, "pearson")
        sub = grid[grid.scenario == key]

        res = {
            "resource": col, "horizon_h": h, "feature_names": names,
            "timestamps_test": ds["timestamps_test"], "y_test": y_te,
            "models": {}, "baselines": {},
        }

        for bname, pred in [("Naif", ds["y_now_test"]),
                            ("Mevsimsel Naif", ds["y_snaive_test"])]:
            res["baselines"][bname] = {**_r(point_metrics(y_te, pred, scale)), "y_pred": pred}

        # Her model için CV'de en iyi (k, hiperparametre) → tüm eğitimle yeniden eğit → test
        for mname in MODEL_GRIDS:
            best = sub[sub.model == mname].sort_values("cv_rmse").iloc[0]
            k     = int(best.k_eff)
            feats = select_top_k(full_rank, k)
            idx   = [names.index(f) for f in feats]
            params = json.loads(best.params)
            model = build_model(mname, params)
            t1 = time.time()
            model.fit(X[:, idx], y)
            fit_s = time.time() - t1
            pred = model.predict(X_te[:, idx])
            res["models"][mname] = {
                **_r(point_metrics(y_te, pred, scale)),
                "cv_rmse": round(float(best.cv_rmse), 4),
                "cv_rmse_std": round(float(best.cv_rmse_std), 4),
                "k": k, "params": params, "fit_s": round(fit_s, 2),
                "y_pred": pred, "_model": model, "_features": feats,
            }

        sel = min(res["models"], key=lambda m: res["models"][m]["cv_rmse"])
        res["selected_model"] = sel
        sm = res["models"][sel]
        dm_naive = diebold_mariano(y_te, sm["y_pred"], ds["y_now_test"], h)
        dm_snaive = diebold_mariano(y_te, sm["y_pred"], ds["y_snaive_test"], h)
        res["dm_vs_naive"], res["dm_vs_snaive"] = dm_naive, dm_snaive

        joblib.dump({"model": sm["_model"], "features": sm["_features"], "model_name": sel,
                     "params": sm["params"], "horizon_h": h, "resource": col},
                    os.path.join(_MODEL_DIR, f"capacity_{key}.pkl"))

        print(f"    [{_RESOURCE_LABELS[col]} | {h}s]  seçilen (CV): {sel}  k={sm['k']}  "
              f"CV-RMSE={sm['cv_rmse']:.3f}  →  test R²={sm['R2']:.4f}  RMSE={sm['RMSE']:.3f}  "
              f"MASE={sm['MASE']:.3f}  | Naif R²={res['baselines']['Naif']['R2']:.4f}  "
              f"DM p={dm_naive['p']:.3g}", flush=True)
        all_results[key] = res

    _save_capacity_report(all_results)
    _plot_model_comparison(all_results)
    _plot_forecasts(all_results)
    _plot_residuals(all_results)
    return all_results


def _r(d: dict) -> dict:
    return {k: round(v, 4) for k, v in d.items()}


def selected_model_name(val: dict) -> str:
    """Senaryo için CV ile seçilmiş model (test başarımı seçime katılmaz)."""
    return val.get("selected_model") or min(val["models"], key=lambda m: val["models"][m]["cv_rmse"])


# ── Raporlama ────────────────────────────────────────────────────────────────

def _save_capacity_report(results: dict) -> None:
    report, rows = {}, []
    for key, val in results.items():
        sel = val["selected_model"]
        report[key] = {
            "resource": val["resource"], "horizon_h": val["horizon_h"],
            "selected_model": sel,
            "selection_criterion": "min CV RMSE (TimeSeriesSplit, 3 katman, gap=h)",
            "dm_vs_naive": val["dm_vs_naive"], "dm_vs_snaive": val["dm_vs_snaive"],
            "baselines": {b: {k: v for k, v in m.items() if k != "y_pred"}
                          for b, m in val["baselines"].items()},
            "models": {mn: {k: v for k, v in mv.items() if not k.startswith("_") and k != "y_pred"}
                       for mn, mv in val["models"].items()},
        }
        sm, nv, snv = val["models"][sel], val["baselines"]["Naif"], val["baselines"]["Mevsimsel Naif"]
        rows.append({
            "senaryo": key, "kaynak": val["resource"], "ufuk_h": val["horizon_h"],
            "model": sel, "k": sm["k"], "params": json.dumps(sm["params"]),
            "cv_rmse": sm["cv_rmse"], "MAE": sm["MAE"], "RMSE": sm["RMSE"], "R2": sm["R2"],
            "MAPE": sm["MAPE"], "MASE": sm["MASE"],
            "naif_R2": nv["R2"], "naif_RMSE": nv["RMSE"],
            "mnaif_R2": snv["R2"], "mnaif_RMSE": snv["RMSE"],
            "DM_naif": round(val["dm_vs_naive"]["DM"], 3), "p_naif": val["dm_vs_naive"]["p"],
            "DM_mnaif": round(val["dm_vs_snaive"]["DM"], 3), "p_mnaif": val["dm_vs_snaive"]["p"],
        })
    with open(os.path.join(RESULTS_DIR, "reports", "capacity_results.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    pd.DataFrame(rows).to_csv(os.path.join(RESULTS_DIR, "reports", "capacity_summary.csv"), index=False)
    print(f"  → {os.path.join(RESULTS_DIR, 'reports', 'capacity_results.json')}")
    print(f"  → {os.path.join(RESULTS_DIR, 'reports', 'capacity_summary.csv')}")


def _plot_model_comparison(results: dict) -> None:
    models = list(MODEL_GRIDS) + ["Naif", "Mevsimsel Naif"]
    fig, axes = plt.subplots(1, len(FORECAST_HORIZONS), figsize=(7 * len(FORECAST_HORIZONS), 5.5))
    axes = np.atleast_1d(axes)
    width = 0.8 / len(models)
    cmap = plt.get_cmap("tab10")
    for ax, h in zip(axes, FORECAST_HORIZONS):
        for j, m in enumerate(models):
            vals = []
            for c in CAPACITY_TARGETS:
                v = results[f"{c}_{h}h"]
                vals.append((v["models"].get(m) or v["baselines"].get(m))["RMSE"])
            xs = np.arange(len(CAPACITY_TARGETS)) + (j - len(models) / 2 + 0.5) * width
            hatch = "//" if m in ("Naif", "Mevsimsel Naif") else None
            ax.bar(xs, vals, width, label=m, color=cmap(j), hatch=hatch, edgecolor="white")
            for x, c in zip(xs, CAPACITY_TARGETS):
                if results[f"{c}_{h}h"]["selected_model"] == m:
                    ax.text(x, ax.get_ylim()[1] * 0, "▲", ha="center", va="bottom", fontsize=8)
        ax.set_xticks(range(len(CAPACITY_TARGETS)))
        ax.set_xticklabels([_RESOURCE_LABELS[c] for c in CAPACITY_TARGETS], rotation=15)
        ax.set_ylabel("Test RMSE (%)")
        ax.set_title(f"Kapasite tahmini — {h} saatlik ufuk  (▲: CV ile seçilen)")
    axes[0].legend(fontsize=7, ncol=2)
    plt.tight_layout()
    out = os.path.join(RESULTS_DIR, "figures", "capacity_model_comparison.png")
    plt.savefig(out, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  → {out}")


def _plot_forecasts(results: dict) -> None:
    n_rows = len(CAPACITY_TARGETS)
    fig, axes = plt.subplots(n_rows, len(FORECAST_HORIZONS), figsize=(14, 4 * n_rows), squeeze=False)
    test_period = (f"{pd.Timestamp(TRAIN_END_DATE).strftime('%b %Y')} – "
                   f"{(pd.Timestamp(END_DATE) - pd.Timedelta(hours=1)).strftime('%b %Y')}")
    fig.suptitle(f"Kapasite tahminleri — test dönemi ({test_period}); CV ile seçilen model", fontsize=12)
    for r, col in enumerate(CAPACITY_TARGETS):
        for c, h in enumerate(FORECAST_HORIZONS):
            val = results[f"{col}_{h}h"]
            sel = val["selected_model"]
            # Hedef zamanına göre çiz: t anındaki tahmin t+h içindir
            ts = val["timestamps_test"] + pd.Timedelta(hours=h)
            ax = axes[r][c]
            ax.plot(ts, val["y_test"], label="Gerçek", color="steelblue", lw=0.8)
            ax.plot(ts, val["models"][sel]["y_pred"], label=f"Tahmin ({sel})",
                    color="crimson", lw=0.8, ls="--")
            ax.set_title(f"{_RESOURCE_LABELS[col]} — {h}s ufku  "
                         f"(R²={val['models'][sel]['R2']:.3f}; naif {val['baselines']['Naif']['R2']:.3f})",
                         fontsize=9)
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
            ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
            ax.tick_params(axis="x", rotation=30)
            if col in THRESHOLDS:
                ax.axhline(THRESHOLDS[col], color="red", ls=":", lw=0.8)
            ax.legend(fontsize=7)
    plt.tight_layout()
    out = os.path.join(RESULTS_DIR, "figures", "capacity_forecasts.png")
    plt.savefig(out, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  → {out}")


def _plot_residuals(results: dict) -> None:
    n_rows, n_cols = len(CAPACITY_TARGETS), len(FORECAST_HORIZONS)
    fig, axes = plt.subplots(n_rows, n_cols, figsize=(5 * n_cols, 4 * n_rows), squeeze=False)
    fig.suptitle("Kapasite tahmin hata dağılımı (Gerçek − Tahmin), test kümesi", fontsize=12)
    for r, col in enumerate(CAPACITY_TARGETS):
        for c, h in enumerate(FORECAST_HORIZONS):
            val = results[f"{col}_{h}h"]
            sel = val["selected_model"]
            res = val["y_test"] - val["models"][sel]["y_pred"]
            ax = axes[r][c]
            ax.hist(res, bins=50, color="steelblue", alpha=0.78)
            ax.axvline(0, color="red", lw=1.4, ls="--")
            ax.axvline(res.mean(), color="orange", lw=1.1, ls=":", label=f"Ort={res.mean():.2f}")
            ax.set_title(f"{_RESOURCE_LABELS[col]} — {h}s\n{sel}  σ={res.std():.2f}", fontsize=9)
            ax.legend(fontsize=7)
    plt.tight_layout()
    out = os.path.join(RESULTS_DIR, "figures", "capacity_residuals.png")
    plt.savefig(out, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  → {out}")


# ── Eşiğe kalan süre ─────────────────────────────────────────────────────────

def predict_days_to_threshold(feature_df: pd.DataFrame, capacity_results: dict = None,
                              col: str = "disk_usage_percent", thr: float = None,
                              window_days: int = 30, min_days: int = 14,
                              n_boot: int = 1000, alpha: float = 0.10) -> dict:
    """
    Eşiğe kalan süreyi, son kapasite genişletmesinden sonraki en fazla `window_days`
    günlük günlük ortalamalara uydurulan Theil–Sen eğimiyle kestirir (Sen, 1968).
    Theil–Sen aykırı değerlere dayanıklı, medyan tabanlı bir eğim kestiricisidir.

    Belirsizlik: kalıntılar üzerinde 7 günlük hareketli blok bootstrap
    (Künsch, 1989) ile eğim yeniden kestirilir; eşik süresinin (1−alpha)
    güven aralığı raporlanır.

    Not: 24/72 saatlik ML modelleri yinelemeli olarak aylar sonrasına
    uzatılmaz; bu, hataların birikmesine ve diğer tüm özelliklerin son
    değerlerinde dondurulmasına yol açar. Uzun vadeli eşik süresi bu nedenle
    açık ve denetlenebilir bir trend modeliyle hesaplanır.
    """
    if thr is None:
        thr = THRESHOLDS.get(col, 90.0)
    s = feature_df[col].dropna()
    last_ts = s.index[-1]
    current = float(s.iloc[-1])
    base = {"resource": col, "current_value": round(current, 2), "threshold": thr,
            "as_of": str(last_ts)}

    start = last_ts - pd.Timedelta(days=window_days)
    total_col = _CAPACITY_TOTAL_COL.get(col)
    last_change = None
    if total_col and total_col in feature_df.columns:
        tot = feature_df[total_col].dropna()
        changes = tot.index[tot.diff().fillna(0) != 0]
        if len(changes):
            last_change = changes[-1]
            start = max(start, last_change)
    daily = s[s.index >= start].resample("D").mean().dropna()
    base.update({"window_start": str(daily.index[0].date()) if len(daily) else None,
                 "window_days": int(len(daily)),
                 "last_capacity_change": str(last_change.date()) if last_change is not None else None,
                 "method": f"Theil-Sen ({len(daily)} gün)"})

    if current >= thr:
        return {**base, "days_to_threshold": 0, "months_to_threshold": 0,
                "estimated_date": str(last_ts.date()), "stable": False, "daily_trend": 0.0,
                "ci_days": [0, 0]}
    if len(daily) < min_days:
        return {**base, "days_to_threshold": None, "months_to_threshold": None,
                "estimated_date": None, "stable": None, "daily_trend": None, "ci_days": None,
                "note": f"Son kapasite değişikliğinden bu yana {len(daily)} gün var; "
                        f"güvenilir trend için en az {min_days} gün gerekir."}

    x = np.arange(len(daily), dtype=float)
    yv = daily.values
    slope, intercept, lo_s, hi_s = stats.theilslopes(yv, x, alpha=1 - alpha)
    fitted = intercept + slope * x
    resid = yv - fitted

    rng = np.random.default_rng(SEED)
    block = 7
    n = len(resid)
    boot = []
    for _ in range(n_boot):
        starts = rng.integers(0, max(1, n - block + 1), size=int(np.ceil(n / block)))
        rb = np.concatenate([resid[s0:s0 + block] for s0 in starts])[:n]
        boot.append(stats.theilslopes(fitted + rb, x)[0])
    boot = np.array(boot)

    # Başlangıç düzeyi: son saatlik ölçüm gün içi döngüden etkilendiği için
    # trend doğrusunun pencere sonundaki değeri kullanılır.
    level = float(fitted[-1])
    base["trend_level"] = round(level, 2)

    def _days(sl):
        return max(0.0, (thr - level) / sl) if sl > 1e-9 else np.inf

    days = _days(slope)
    if not np.isfinite(days):
        return {**base, "days_to_threshold": None, "months_to_threshold": None,
                "estimated_date": None, "stable": True, "daily_trend": round(float(slope), 4),
                "ci_days": None}
    bd = np.array([_days(b) for b in boot])
    lo, hi = np.quantile(bd, [alpha / 2, 1 - alpha / 2])
    return {**base,
            "daily_trend": round(float(slope), 4),
            "days_to_threshold": round(float(days), 1),
            "months_to_threshold": round(float(days) / 30.44, 1),
            "estimated_date": str((daily.index[-1] + pd.Timedelta(days=float(days))).date()),
            "ci_days": [round(float(lo), 1), None if not np.isfinite(hi) else round(float(hi), 1)],
            "ci_level": 1 - alpha,
            "stable": False}
