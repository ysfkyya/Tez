"""events.csv → incidents.csv dönüştürücü.

Log hattı doğrulaması (experiments/log_pipeline_validation.py) ve genel görünüm
grafiği, olay pencerelerini `start, duration_h, buildup_h` sütunlarıyla bekler.
Bakım (maintenance) ve değişiklik (change) kayıtları arıza olmadığı için dışarıda
bırakılır; yalnızca kind ∈ {incident, degradation} alınır.
  duration_h : ceil(duration_min / 60), en az 1
  buildup_h  : start − precursor_start (saat); öncü sinyal yoksa 0

Kullanım: venv/bin/python data_generation/safir/events_to_incidents.py
"""
import os
import numpy as np
import pandas as pd

RAW = os.path.join(os.path.dirname(__file__), "..", "..", "data", "raw")


def main():
    e = pd.read_csv(os.path.join(RAW, "events.csv"), parse_dates=["start", "end", "precursor_start"])
    e = e[e["kind"].isin(["incident", "degradation"])].copy()
    out = pd.DataFrame({
        "start": e["start"].dt.floor("min"),
        "duration_h": np.maximum(1, np.ceil(e["duration_min"] / 60)).astype(int),
        "buildup_h": ((e["start"] - e["precursor_start"]).dt.total_seconds() / 3600).fillna(0).round(1),
        "event_id": e["event_id"], "event_type": e["event_type"],
        "kind": e["kind"], "severity": e["severity"],
    }).sort_values("start")
    out.to_csv(os.path.join(RAW, "incidents.csv"), index=False)
    print(f"incidents.csv: {len(out)} olay ({out.kind.value_counts().to_dict()})")


if __name__ == "__main__":
    main()
