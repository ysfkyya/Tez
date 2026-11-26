# Bulut İzleme ve Öneri Sistemi

> OpenStack tabanlı özel bulutlar için metrik + log verisini birlikte işleyen,
> kapasite kullanımını 24 / 72 saat öncesinden tahmin eden, tahminleri SHAP ile
> açıklayan ve önceliklendirilmiş operasyonel öneriler üreten bir karar destek hattı.
> (Yüksek lisans tezi uygulaması; eski çalışma adı: *CloudMon*.)

> ⚠️ **Veri hakkında:** `data/raw/` altındaki tüm veri **sentetiktir**. Gerçek bir
> kümeden alınmamıştır; Safir Bulut ortamının yapısı ve ölçeği esas alınarak
> `data_generation/safir/generate.py` ile deterministik (SEED = 20250101) üretilmiştir.
> Veri, özellik seçimi ve model sonuçlarının özeti: [`MODELLER_README.md`](MODELLER_README.md).
> Gerçek bir ortamda aynı girdiler Prometheus (metrik) ve OpenSearch (log)
> üzerinden saatlik toplanarak sağlanabilir; hat bu dosya biçimini bekler.

---

## İçindekiler

1. [Problem ve yaklaşım](#1-problem-ve-yaklaşım)
2. [Veri](#2-veri)
3. [Mimari ve pipeline](#3-mimari-ve-pipeline)
4. [Log işleme hattı](#4-log-işleme-hattı)
5. [Özellik mühendisliği](#5-özellik-mühendisliği)
6. [Kapasite tahmini — metodoloji](#6-kapasite-tahmini--metodoloji)
7. [Eşiğe kalan süre](#7-eşiğe-kalan-süre)
8. [SHAP açıklanabilirlik](#8-shap-açıklanabilirlik)
9. [Öneri motoru ve LLM katmanı](#9-öneri-motoru-ve-llm-katmanı)
10. [Deneyler](#10-deneyler)
11. [Sonuçlar ve sınırlılıklar](#11-sonuçlar-ve-sınırlılıklar)
12. [Kurulum ve çalıştırma](#12-kurulum-ve-çalıştırma)
13. [Proje yapısı](#13-proje-yapısı)
14. [Temel kaynaklar](#14-temel-kaynaklar)

---

## 1. Problem ve yaklaşım

Eşik tabanlı alarmlar reaktiftir: kaynak %90'ı geçtiğinde uyarı verir. Kapasite
planlamasında ise asıl soru *"eşiğe ne zaman ulaşılacak?"* ve *"neden?"* sorularıdır.
Bu çalışma şunları birleştirir:

| Bileşen | Yöntem |
|---|---|
| Kısa vadeli kapasite tahmini | 6 regresyon modeli, zaman serisi CV ile model/özellik/hiperparametre seçimi |
| Kıyas | Naif (ŷ = y(t)) ve mevsimsel naif (ŷ = y(t+h−168)), MASE, Diebold–Mariano testi |
| Eşiğe kalan süre | Son kapasite değişiminden bu yana Theil–Sen eğilimi + blok bootstrap güven aralığı |
| Açıklanabilirlik | Seçilen model için TreeSHAP / LinearSHAP; metrik/log/zaman katkı payları |
| Log analizi | 4 aşamalı hat: ayrıştırma → agregasyon → z-skor anomali → ön-arıza örüntüsü |
| Öneri | Kural motoru (kapasite, log anomalisi, cascade, ön-arıza, trend) + isteğe bağlı LLM |

---

## 2. Veri

| Özellik | Değer |
|---|---|
| Kaynak | Sentetik, Safir Bulut yapısı esas alınarak üretildi (`data_generation/safir/`) |
| Ölçek | 65 → 101 proje, 381 → 628 kullanıcı, 1 097 – 2 575 VM, 48 → ~72 compute, Ceph 420 → 720 TB |
| Dönem | 2025-01-01 00:00 – 2026-06-30 23:00 (18 ay) |
| Çözünürlük | Saatlik, 13 104 zaman noktası, eksik değer yok |
| Eğitim | 2025-01-08 – 2026-03-31 (15 ay; ilk 7 gün gecikme özellikleri için atılır, 24 s ufukta 10 728 satır) |
| Test | 2026-04-01 – 2026-06-30 (3 ay, 24 s ufukta 2 160 satır) |

| Dosya | İçerik |
|---|---|
| `metrics.csv` | vCPU / bellek / disk kullanımı (mutlak + %), kurulu kapasite, API istek sayısı ve gecikmesi, hata oranı, ağ trafiği, VM sayısı (15 sütun) |
| `log_features.csv` | Saatlik log sayımları: 6 servis hatası, 9 hata türü, 7 erken uyarı türü, toplamlar (26 sütun) |
| `raw_logs.csv.gz` | ~772 bin WARNING/ERROR/CRITICAL log satırı (oslo.log biçimi); `log_features.csv` bunlardan birebir sayılmıştır |
| `events.csv` | 101 olay kaydı (olay, bozulma, bakım, değişiklik; kök neden ve öncü başlangıcı ile) — **yalnızca doğrulama** |
| `incidents.csv` | `events.csv` içinden incident + degradation olan 71 olay (`data_generation/safir/events_to_incidents.py`) — **yalnızca doğrulama** |

Kalıcı kapasite genişletmeleri eğitim dönemindedir (compute: Haziran 2025 ve Ocak 2026;
Ceph: Eylül 2025 ve Mart 2026). Test döneminde yalnızca geçici host arızası/bakım
kaynaklı kısa kapasite düşüşleri vardır (Nisan ve Mayıs 2026, ~4 gün).

---

## 3. Mimari ve pipeline

```
metrics.csv ─┐
             ├─► [1] Yükleme ─► [2] Log hattı (4 aşama) ─► [3] Özellik matrisi (263 aday)
log_*.csv  ──┘                                                     │
                                                                   ▼
                     [4] Kapasite tahmini: 3 kaynak × 2 ufuk = 6 senaryo
                         her senaryoda 6 model × hiperparametre × k ∈ {25, 50, 100, tümü}
                         → zaman serisi CV RMSE ile seçim → tam eğitimle yeniden eğitim → test
                                                                   │
                     [5] SHAP (seçilen model, 6 senaryo)            │
                                                                   ▼
                     [6] Öneri motoru (+ Theil–Sen eşik tarihi) ─► isteğe bağlı LLM
```

`python main.py` tüm adımları çalıştırır; her çalıştırmada `results/figures` ve
`results/reports` temizlenir, böylece eski çıktı kalmaz.

---

## 4. Log işleme hattı

`src/log_analysis/log_processor.py`

| Aşama | İşlem |
|---|---|
| 1 — Ayrıştırma | Servis bazında sağlık skoru; `log_risk_score = 0.6·hata + 0.4·uyarı` |
| 2 — Agregasyon | 6 / 24 / 72 saatlik kayan ortalama, z-skor, 7 günlük trend |
| 3 — Anomali | z > 2 → anomali (z ≥ 4 yüksek ciddiyet); ≥ 3 tür aynı anda → cascade |
| 4 — Ön-arıza | Olaylar `total_errors` > μ + 2σ ile denetimsiz tespit edilir (12 saatten yakın olanlar birleştirilir); olay öncesi 72 saat, olaydan önceki 7 günlük referansla karşılaştırılır (olay saati hariç) |

Log verisi iki yerde kullanılır: (i) türetilmiş log özellikleri kapasite modellerine
aday girdi olarak verilir; (ii) hattın çıktısı (`log_insights`) öneri motorunu ve LLM
bağlamını besler.

---

## 5. Özellik mühendisliği

`src/preprocessing/feature_engineering.py` — `data/processed/features.csv` (272 sütun).

Hedef sütunları (3) ve mutlak kapasite sütunları (`*_used`, `*_total`, 6) — hedefle
deterministik ilişkili oldukları için — aday kümeden çıkarılır. Kalan **263 aday özellik**:

| Kategori | Sayı | Örnek |
|---|---|---|
| Metrik | 150 | `*_rmean_{3,6,12,24,168}h`, `*_rstd_*`, `*_lag_{1,6,24,48,168}h`, `*_delta_*` |
| Log | 106 | log sayımları, `*_rmean_6h`, `*_rsum_24h`, erken uyarı deltaları, `early_warning_composite` |
| Zaman | 7 | saat, gün, hafta sonu, mesai saati vb. |

Tüm kayan pencere ve gecikmeler yalnızca geçmiş değerleri kullanır.

---

## 6. Kapasite tahmini — metodoloji

`src/models/capacity_predictor.py`, `src/models/evaluation.py`

**Hedef:** `y(t+h)`, h ∈ {24, 72} saat; vCPU / bellek / disk kullanım yüzdesi.

**Sızıntı önlemleri**

- *Arındırma (purging):* hedef zamanı test başlangıcına taşan eğitim satırları atılır
  (`t + h < 2026-04-01`) — López de Prado (2018).
- *Fold içi özellik seçimi:* |Pearson r| sıralaması her CV katmanında yalnızca o katmanın
  eğitim kısmında hesaplanır — seçim yanlılığını önler (Ambroise & McLachlan, 2002).
- *Model seçimi test kümesine bakmadan:* `TimeSeriesSplit(n_splits=3, gap=h)` ile
  ortalama CV RMSE en düşük kurulum seçilir; test kümesi yalnızca raporlama içindir.

**Aday modeller ve ızgara** (552 kurulum × 3 katman, tüm senaryolar)

| Model | Izgara |
|---|---|
| Linear Regression | — (StandardScaler) |
| Lasso | α ∈ {0.001, 0.01, 0.03, 0.1, 0.3, 1} (StandardScaler) |
| Random Forest | 300 ağaç, max_features = 0.33; max_depth ∈ {8, 16} × min_samples_leaf ∈ {5, 20} |
| XGBoost | 400 ağaç; lr ∈ {0.03, 0.1} × max_depth ∈ {3, 6} |
| LightGBM | 400 ağaç; lr ∈ {0.03, 0.1} × num_leaves ∈ {15, 31} |
| CatBoost | 400 iterasyon; lr ∈ {0.03, 0.1} × depth ∈ {4, 6} |

Her model ayrıca k ∈ {25, 50, 100, 263} özellik sayısıyla denenir.

**Değerlendirme:** MAE, RMSE, R², MAPE, MASE (Hyndman & Koehler, 2006; ölçek = eğitim
kümesinde h-adımlı naif hata). Naif ve mevsimsel naif kıyaslara karşı fark,
Harvey–Leybourne–Newbold düzeltmeli Diebold–Mariano testiyle sınanır.

**Neden LSTM/GRU yok?** ~10 700 eğitim örneği ve tablo biçimli, gecikme özellikleriyle
zenginleştirilmiş veride ağaç tabanlı ve doğrusal modeller güçlü kıyaslardır
(Grinsztajn vd., 2022); ayrıca SHAP ile doğrudan açıklanabilirler. Önceki sürümde
denenen MLP, ölçeklenmemiş hedefle kararsız sonuç verdiği için kaldırılmıştır.

---

## 7. Eşiğe kalan süre

`predict_days_to_threshold()` — eşikler: vCPU %90, bellek %88, disk %85 (`config.py`).

1. Pencere: son 30 gün **veya** son kapasite değişiminden bu yana (hangisi kısaysa);
   en az 14 gün gerekir, yoksa tahmin üretilmez.
2. Günlük ortalamalara Theil–Sen eğimi (Sen, 1968) — aykırı değerlere dayanıklı.
3. Mevcut düzey = eğilim doğrusunun son değeri; süre = (eşik − düzey) / eğim.
4. %90 güven aralığı: 7 günlük hareketli blok bootstrap (Künsch, 1989), 1 000 tekrar.

Eğim ≤ 0 ise "artış eğilimi yok" raporlanır. Önceki sürümdeki iteratif ML
projeksiyonu (saatlik model ile günlük adımların karıştırılması) bu yöntemle değiştirilmiştir.

---

## 8. SHAP açıklanabilirlik

`src/explainability/shap_explainer.py`

- Her senaryoda **CV ile seçilen** model açıklanır.
- Ağaç modelleri: `TreeExplainer`. Doğrusal modeller: `LinearExplainer`, ölçeklenmiş
  girdi üzerinde, 200 satırlık arka plan.
- 500 test örneği, sabit tohumla örneklenir.
- Çıktılar: `shap_capacity_<senaryo>.csv` (özellik, ortalama |SHAP|, kategori, pay) ve
  bar / beeswarm / dependence grafikleri. Kategori payları (metrik / log / zaman)
  log özelliklerinin modele katkısını nicel olarak gösterir.

---

## 9. Öneri motoru ve LLM katmanı

`src/recommendations/engine.py`

| Kanal | Tetikleyici |
|---|---|
| Kapasite | Eşiğe kalan gün: vCPU/disk ≤ 30 kritik, ≤ 90 uyarı; bellek ≤ 21 kritik, ≤ 60 uyarı |
| Log anomalisi | z ≥ 4 veya oran ≥ 5 → kritik; aksi halde uyarı |
| Cascade | ≥ 3 log türü eşzamanlı anomali |
| Ön-arıza | Erken uyarı türü, güven ≥ %50 |
| Trend | Hata oranı, gecikme ve seçili log türlerinde son 7 gün / önceki 7 gün artışı |

`src/recommendations/llm_advisor.py`: aynı yapılandırılmış bağlam (mutlak kapasite,
eşik tarihleri, log içgörüleri, SHAP özellikleri, kural önerileri) Claude ve GPT-4o'ya
gönderilir. API anahtarı yoksa bu adım atlanır; LLM çıktısı değerlendirme metriklerine
dahil değildir, yalnızca kural motorunun üzerine bir sunum katmanıdır.

---

## 10. Deneyler

`make experiments` (veya tek tek `venv/bin/python experiments/<betik>.py`). `main.py`
çıktılarına ihtiyaç duyar.

| Betik | Soru | Çıktı |
|---|---|---|
| `feature_selection_experiment.py` | Pearson mı, karşılıklı bilgi (MI) mi? (CV RMSE ile) | `results/feature_selection/` |
| `ablation_experiment.py` | Log özellikleri tahmine katkı sağlıyor mu? (temel vs hibrit, DM testi) | `results/ablation/` |
| `rolling_origin_experiment.py` | Sonuçlar test başlangıcına duyarlı mı? (Nisan/Mayıs/Haziran; Tashman, 2000) | `results/rolling_origin/` |
| `log_pipeline_validation.py` | Olay tespiti ve erken uyarı ne kadar doğru? (`incidents.csv` ile) | `results/log_validation/` |

---

## 11. Sonuçlar ve sınırlılıklar

Güncel sayılar her çalıştırmada `results/reports/capacity_summary.csv` dosyasına
yazılır (CV ile seçilen model, k, test metrikleri, naif kıyaslar, DM p-değerleri).
Tam CV ızgarası: `results/reports/capacity_cv_grid.csv`.

Bilinen sınırlılıklar (tezde ayrıca tartışılır):

- **Sentetik veri:** Başarım değerleri gerçek ortama doğrudan genellenemez.
- **Disk:** Disk doluluğu çok düzgün değiştiği için naif kıyas modelden iyidir.
- **CV–test uyumsuzluğu:** Bellek senaryolarında CV Lasso'yu seçmiş, testte ağaç
  modelleri belirgin biçimde daha iyi çıkmıştır (bkz. `MODELLER_README.md` §6.2).
- **Erken uyarı:** Yüksek isabet oranına karşın olay içermeyen pencerelerde yanlış
  alarm oranı yüksektir (bkz. `results/log_validation/summary.json`).

---

## 12. Kurulum ve çalıştırma

```bash
make setup         # venv + requirements-lock.txt (Python 3.10)
make run           # main.py — tam pipeline
make experiments   # dört deney
make all-results   # run + experiments
make data          # sentetik veriyi yeniden üret (data_generation/safir/)
make dashboard     # Streamlit, port 8501
```

Alternatif: `bash setup.sh` (API anahtarlarını `.env`'e yazar), `bash start.sh` (dashboard).
LLM için `.env` içinde `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` tanımlanabilir; zorunlu değildir.

---

## 13. Proje yapısı

```
cloudmon/
├── config.py                     # tarih aralığı, eşikler, ufuklar, hedefler, SEED
├── main.py                       # 6 adımlı pipeline
├── dashboard.py                  # Streamlit arayüzü
├── data_generation/              # sentetik veri üreticisi + README
├── data/raw/                     # metrics, log_features, raw_logs, incidents (CSV)
├── data/processed/               # features.csv, models/*.pkl (pipeline çıktısı)
├── src/
│   ├── log_analysis/log_processor.py
│   ├── preprocessing/feature_engineering.py, feature_selection.py
│   ├── models/capacity_predictor.py, evaluation.py
│   ├── explainability/shap_explainer.py
│   ├── recommendations/engine.py, llm_advisor.py
│   └── visualization/data_overview.py   # metrics_overview.png, log_analysis.png
├── experiments/                  # §10
└── results/
    ├── figures/                  # veri genel görünüm, tahmin, artık, model karşılaştırma, SHAP, log hattı
    ├── reports/                  # capacity_summary.csv, capacity_cv_grid.csv,
    │                             # capacity_results.json, shap_*.csv, recommendations.*
    └── feature_selection/, ablation/, rolling_origin/, log_validation/
```

---

## 14. Temel kaynaklar

Metodolojik tercihlerin dayandığı başlıca çalışmalar (tam kaynakça tez metnindedir):

- Ambroise, C., McLachlan, G. J. (2002). Selection bias in gene extraction on the basis of microarray gene-expression data. *PNAS*, 99(10).
- Diebold, F. X., Mariano, R. S. (1995). Comparing predictive accuracy. *J. Business & Economic Statistics*, 13(3).
- Harvey, D., Leybourne, S., Newbold, P. (1997). Testing the equality of prediction mean squared errors. *Int. J. Forecasting*, 13(2).
- Hyndman, R. J., Koehler, A. B. (2006). Another look at measures of forecast accuracy. *Int. J. Forecasting*, 22(4).
- Tashman, L. J. (2000). Out-of-sample tests of forecasting accuracy: an analysis and review. *Int. J. Forecasting*, 16(4).
- Bergmeir, C., Benítez, J. M. (2012). On the use of cross-validation for time series predictor evaluation. *Information Sciences*, 191.
- López de Prado, M. (2018). *Advances in Financial Machine Learning*. Wiley.
- Sen, P. K. (1968). Estimates of the regression coefficient based on Kendall's tau. *JASA*, 63(324).
- Künsch, H. R. (1989). The jackknife and the bootstrap for general stationary observations. *Annals of Statistics*, 17(3).
- Tibshirani, R. (1996). Regression shrinkage and selection via the lasso. *JRSS-B*, 58(1).
- Grinsztajn, L., Oyallon, E., Varoquaux, G. (2022). Why do tree-based models still outperform deep learning on tabular data? *NeurIPS Datasets & Benchmarks*.
- Lundberg, S. M., Lee, S.-I. (2017). A unified approach to interpreting model predictions. *NeurIPS*.
- Lundberg, S. M. vd. (2020). From local explanations to global understanding with explainable AI for trees. *Nature Machine Intelligence*, 2.
- He, S. vd. (2021). A survey on automated log analysis for reliability engineering. *ACM Computing Surveys*, 54(6).
- Dang, Y., Lin, Q., Huang, P. (2019). AIOps: real-world challenges and research innovations. *ICSE-Companion*.
