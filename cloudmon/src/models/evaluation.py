"""
Tahmin değerlendirme ölçütleri ve istatistiksel karşılaştırma testleri.

  • MAE, RMSE, R², MAPE   : klasik nokta tahmin ölçütleri
  • MASE                  : Ölçekten bağımsız hata (Hyndman ve Koehler, 2006).
                            Ölçek = eğitim kümesinde h adımlı naif tahminin MAE'si;
                            MASE < 1 → model, eğitimdeki naif tahminden daha iyi.
  • Diebold–Mariano testi : İki tahminin beklenen kaybının eşit olup olmadığını
                            sınar (Diebold ve Mariano, 1995). Küçük örneklem ve
                            h adımlı tahmin için Harvey, Leybourne ve Newbold (1997)
                            düzeltmesi uygulanır; h adımlı tahmin hataları en fazla
                            h−1 gecikmeye kadar ilişkili kabul edilir.
"""

import numpy as np
from scipy import stats
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score


def rmse(y, p) -> float:
    return float(np.sqrt(mean_squared_error(y, p)))


def mape(y, p, eps: float = 1e-6) -> float:
    y, p = np.asarray(y, float), np.asarray(p, float)
    return float(100.0 * np.mean(np.abs((y - p) / (np.abs(y) + eps))))


def mase_scale(y_now_train, y_future_train) -> float:
    """Eğitim kümesinde h adımlı naif tahminin (ŷ(t+h)=y(t)) ortalama mutlak hatası."""
    return float(np.mean(np.abs(np.asarray(y_future_train) - np.asarray(y_now_train))))


def point_metrics(y, p, scale: float = None) -> dict:
    out = {
        "MAE":  float(mean_absolute_error(y, p)),
        "RMSE": rmse(y, p),
        "R2":   float(r2_score(y, p)),
        "MAPE": mape(y, p),
    }
    if scale:
        out["MASE"] = out["MAE"] / scale
    return out


def diebold_mariano(y, p1, p2, h: int, power: int = 2) -> dict:
    """
    H0: E[L(e1)] = E[L(e2)].  d_t = |e1|^power − |e2|^power.
    DM < 0 → birinci tahmin daha düşük kayıplı.

    Döndürür: {"DM": istatistik, "p": iki yönlü p değeri}
    """
    y = np.asarray(y, float)
    p1, p2 = np.asarray(p1, float), np.asarray(p2, float)
    # Sayısal olarak özdeş tahminler (ör. Lasso ek sütunların tümünü sıfırladığında
    # yakınsama gürültüsü ~1e-5): DM ölçekten bağımsız olduğundan bu gürültüyü
    # "anlamlı" gösterebilir. Bu durumda iki tahmin aynı model sayılır.
    tol = 1e-4 * max(float(np.std(y)), 1e-12)
    if np.max(np.abs(p1 - p2)) <= tol:
        return {"DM": 0.0, "p": 1.0, "identical": True}
    e1, e2 = y - p1, y - p2
    d = np.abs(e1) ** power - np.abs(e2) ** power
    n = len(d)
    d_mean = d.mean()
    dc = d - d_mean
    # Uzun dönem varyans: h−1 gecikmeye kadar öz-kovaryanslar (dikdörtgen çekirdek)
    gamma = [np.dot(dc[k:], dc[:n - k]) / n for k in range(h)]
    lr_var = gamma[0] + 2.0 * sum(gamma[1:])
    if lr_var <= 0:   # dikdörtgen çekirdek negatif verebilir → Bartlett ağırlıkları
        lr_var = gamma[0] + 2.0 * sum((1 - k / h) * g for k, g in enumerate(gamma[1:], 1))
    if lr_var <= 0:
        return {"DM": float("nan"), "p": float("nan")}
    dm = d_mean / np.sqrt(lr_var / n)
    # HLN küçük örneklem düzeltmesi
    corr = np.sqrt((n + 1 - 2 * h + h * (h - 1) / n) / n)
    dm_hln = dm * corr
    p = 2.0 * stats.t.sf(np.abs(dm_hln), df=n - 1)
    return {"DM": float(dm_hln), "p": float(p)}
