# Sentetik veri üreticisi

`data/raw/` altındaki veri **sentetiktir**; gerçek bir ortamdan ölçülmemiştir. Safir Bulut
ortamının yapısı ve ölçeği esas alınarak `safir/generate.py` ile üretilmiştir
(yalnızca standart kütüphane, deterministik, `SEED = 20250101`). Ana uygulama (`main.py`)
üreticiyi çağırmaz; yalnızca ürettiği dosyaları okur.

```bash
make data
# eşdeğeri:
venv/bin/python data_generation/safir/generate.py data/raw      # metrics, log_features, raw_logs.csv.gz, events
venv/bin/python data_generation/safir/events_to_incidents.py    # events.csv → incidents.csv (71 olay)
```

Kapsam, ölçek ve dosya açıklamaları: [`../MODELLER_README.md`](../MODELLER_README.md) §1.
