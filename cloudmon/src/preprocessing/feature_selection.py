"""
Filtre tipi (filter-type) özellik seçimi.

Filtre yöntemleri, özellikleri herhangi bir tahmin modelinden bağımsız olarak
her özelliğin hedef değişkenle olan istatistiksel ilişkisine göre puanlar ve
en yüksek puanlı k özelliği seçer. Model eğitimi seçim sürecine dahil
olmadığından (wrapper/embedded yöntemlerin aksine) hesaplama maliyeti düşüktür
ve seçilen alt küme tüm modeller için ortak kullanılabilir.

Uygulanan adımlar:
  0. Ön filtre  : Sabit (varyansı sıfır) özellikler elenir.
  1. Puanlama   : Her özellik için hedefle ilişki skoru hesaplanır.
       • "pearson"     — |Pearson korelasyon katsayısı|  (doğrusal ilişki)
       • "mutual_info" — Karşılıklı bilgi (doğrusal olmayan ilişki, k-NN kestirimi)
  2. Sıralama   : Skora göre azalan sırada ilk k özellik seçilir.

ÖNEMLİ: Tüm skorlar YALNIZCA eğitim kümesi üzerinden hesaplanır; test
kümesi seçim sürecine hiçbir şekilde girmez (bilgi sızıntısı önlenir).
"""

import numpy as np
import pandas as pd
from sklearn.feature_selection import mutual_info_regression

FILTER_METHODS = ("pearson", "mutual_info")


def _constant_mask(X: np.ndarray, tol: float = 1e-12) -> np.ndarray:
    """True = sabit olmayan (tutulacak) sütun."""
    return np.nanstd(X, axis=0) > tol


def _pearson_scores(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    Xc = X - X.mean(axis=0)
    yc = y - y.mean()
    num = Xc.T @ yc
    den = np.sqrt((Xc ** 2).sum(axis=0) * (yc ** 2).sum()) + 1e-12
    return np.abs(num / den)


def _mutual_info_scores(X: np.ndarray, y: np.ndarray, seed: int = 42,
                        max_samples: int = 5000) -> np.ndarray:
    # k-NN tabanlı MI kestirimi O(n log n); hız için eğitim kümesinden
    # eşit aralıklı (zaman sırasını koruyan) bir alt örneklem kullanılır.
    if len(y) > max_samples:
        idx = np.linspace(0, len(y) - 1, max_samples).astype(int)
        X, y = X[idx], y[idx]
    return mutual_info_regression(X, y, n_neighbors=3, random_state=seed)


def score_features(X_train: np.ndarray, y_train: np.ndarray,
                   feature_names: list, method: str = "pearson") -> pd.DataFrame:
    """
    Eğitim kümesi üzerinden filtre skorlarını hesaplar.

    Döndürür: feature, score, rank sütunlarına sahip DataFrame
              (sabit özellikler dahil edilmez).
    """
    if method not in FILTER_METHODS:
        raise ValueError(f"Bilinmeyen filtre yöntemi: {method}")

    keep = _constant_mask(X_train)
    Xk = X_train[:, keep]
    names = [n for n, k in zip(feature_names, keep) if k]

    if method == "pearson":
        scores = _pearson_scores(Xk, y_train)
    else:
        scores = _mutual_info_scores(Xk, y_train)

    df = pd.DataFrame({"feature": names, "score": scores})
    df = df.sort_values("score", ascending=False, kind="mergesort").reset_index(drop=True)
    df["rank"] = np.arange(1, len(df) + 1)
    return df


def select_top_k(scores_df: pd.DataFrame, k: int) -> list:
    """Skor tablosundan ilk k özelliğin adını döndürür."""
    return scores_df["feature"].head(k).tolist()


def feature_category(name: str) -> str:
    """Özellik adını kaynak kategorisine eşler (tez raporlaması için)."""
    # Ham metrik sütunları ve bunlardan türetilenler (ör. vm_count_rmean_24h).
    # Önek eşleşmesi tam ad + "_" ile yapılır; böylece memory_pressure_count
    # gibi log sütunları "memory_" önekiyle metrik sayılmaz.
    metric_bases = (
        "vcpu_used", "vcpu_total", "vcpu_usage_percent",
        "memory_used_gb", "memory_total_gb", "memory_usage_percent",
        "disk_used_tb", "disk_total_tb", "disk_usage_percent",
        "api_requests_per_hour", "api_latency_ms", "error_rate_percent",
        "network_in_mbps", "network_out_mbps", "vm_count",
    )
    time_cols = {"hour_of_day", "day_of_week", "day_of_month", "week_of_year",
                 "month", "is_weekend", "is_business_hour"}
    if name in time_cols:
        return "zaman"
    if any(name == b or name.startswith(b + "_") for b in metric_bases):
        return "metrik"
    return "log"
