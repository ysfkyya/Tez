"""
Log işleme hattının olay tespiti ve erken uyarı başarımının doğrulanması.

Sentetik veri, üretilen arıza olaylarının gerçek zamanlarını (incidents.csv)
içerdiği için denetimsiz olay tespitinin doğruluğu nicel olarak ölçülebilir.
incidents.csv modele/pipeline'a girdi DEĞİLDİR; yalnızca burada değerlendirme
için kullanılır.

Ölçütler
--------
  • Olay tespiti : kesinlik (precision), duyarlılık (recall), F1.
                   Eşleşme: tespit başlangıcı, gerçek olayın [başlangıç − tol,
                   bitiş + tol] aralığına düşerse doğru pozitif.
  • Erken uyarı  : Her gerçek olay için erken uyarı bileşik sinyalinin
                   (7 uyarı türünün toplamı), olaydan önceki 72 saatte kendi
                   önceki 7 günlük referansının μ + 2σ eşiğini ilk aştığı an;
                   olay başlangıcına kalan süre (öncü süre) raporlanır.
                   Aynı ölçüt, olay içermeyen rastgele 72 saatlik pencerelerde
                   de hesaplanarak yanlış alarm oranı kestirilir.

Çıktılar (results/log_validation/): incident_matching.csv, early_warning.csv, summary.json

Çalıştırma: venv/bin/python experiments/log_pipeline_validation.py
"""

import os
import sys
import json
import numpy as np
import pandas as pd

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from config import RAW_DIR, RESULTS_DIR, SEED
from src.log_analysis.log_processor import detect_incidents, _WARNING_TYPES

OUT_DIR = os.path.join(RESULTS_DIR, "log_validation")
TOL_H = 6
BUILDUP_H = 72
REF_H = 168


def _first_alarm(ew: pd.Series, t0: pd.Timestamp):
    """t0 öncesi 72 saatte, önceki 7 günün μ+2σ eşiğini ilk aşan saat."""
    ref = ew.loc[t0 - pd.Timedelta(hours=BUILDUP_H + REF_H): t0 - pd.Timedelta(hours=BUILDUP_H + 1)]
    win = ew.loc[t0 - pd.Timedelta(hours=BUILDUP_H): t0 - pd.Timedelta(hours=1)]
    if len(ref) < REF_H // 2 or len(win) == 0:
        return None
    # Günlük döngüye karşı 6 saatlik hareketli ortalama üzerinde karşılaştır
    thr = ref.rolling(6, min_periods=1).mean().mean() + 2 * ref.rolling(6, min_periods=1).mean().std()
    sm = ew.rolling(6, min_periods=1).mean().loc[win.index]
    hit = sm.index[sm > thr]
    return hit[0] if len(hit) else None


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    log_df = pd.read_csv(os.path.join(RAW_DIR, "log_features.csv"), parse_dates=["timestamp"])
    inc = pd.read_csv(os.path.join(RAW_DIR, "incidents.csv"), parse_dates=["start"])
    inc["end"] = inc["start"] + pd.to_timedelta(inc["duration_h"], unit="h")

    detected = detect_incidents(log_df)
    det = pd.DataFrame(detected, columns=["det_start", "det_end"])

    # ── Olay tespiti eşleştirmesi ───────────────────────────────────────────
    tol = pd.Timedelta(hours=TOL_H)
    det["matched_incident"] = None
    inc["detected"], inc["det_delay_h"] = False, np.nan
    for i, r in inc.iterrows():
        m = det[(det.det_start >= r.start - tol) & (det.det_start <= r.end + tol)]
        if len(m):
            inc.loc[i, "detected"] = True
            inc.loc[i, "det_delay_h"] = (m.det_start.iloc[0] - r.start).total_seconds() / 3600
            det.loc[m.index, "matched_incident"] = str(r.start)
    tp_det = det.matched_incident.notna().sum()
    precision = tp_det / len(det) if len(det) else float("nan")
    recall = inc.detected.mean()
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    # ── Erken uyarı öncü süresi ─────────────────────────────────────────────
    ts = pd.DatetimeIndex(log_df.timestamp)
    ew = log_df.set_index(ts)[[c for c in _WARNING_TYPES if c in log_df.columns]].sum(axis=1)
    rows = []
    for _, r in inc.iterrows():
        a = _first_alarm(ew, r.start)
        rows.append({"incident_start": r.start, "true_buildup_h": r.buildup_h,
                     "alarm": a is not None,
                     "lead_time_h": (r.start - a).total_seconds() / 3600 if a is not None else np.nan})
    ewdf = pd.DataFrame(rows)

    # Yanlış alarm: olaylardan (±(72+168) saat) uzak rastgele pencereler
    rng = np.random.default_rng(SEED)
    guard = pd.Timedelta(hours=BUILDUP_H + REF_H)
    cand = ts[(ts > ts[0] + guard) & (ts < ts[-1])]
    far = np.ones(len(cand), bool)
    for _, r in inc.iterrows():
        far &= ~((cand > r.start - guard) & (cand < r.end + guard))
    pool = cand[far]
    sample = pool[rng.choice(len(pool), size=min(300, len(pool)), replace=False)]
    fa = np.mean([_first_alarm(ew, t) is not None for t in sample])

    summary = {
        "n_true_incidents": int(len(inc)), "n_detected_events": int(len(det)),
        "tolerance_h": TOL_H,
        "detection_precision": round(float(precision), 3),
        "detection_recall": round(float(recall), 3),
        "detection_f1": round(float(f1), 3),
        "median_detection_delay_h": float(inc.det_delay_h.median()),
        "early_warning_hit_rate": round(float(ewdf.alarm.mean()), 3),
        "early_warning_median_lead_h": float(ewdf.lead_time_h.median()),
        "early_warning_false_alarm_rate": round(float(fa), 3),
        "n_negative_windows": int(len(sample)),
    }
    inc.to_csv(os.path.join(OUT_DIR, "incident_matching.csv"), index=False)
    det.to_csv(os.path.join(OUT_DIR, "detected_events.csv"), index=False)
    ewdf.to_csv(os.path.join(OUT_DIR, "early_warning.csv"), index=False)
    with open(os.path.join(OUT_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(inc[["start", "duration_h", "buildup_h", "detected", "det_delay_h"]].to_string(index=False))
    print(ewdf.to_string(index=False))


if __name__ == "__main__":
    main()
