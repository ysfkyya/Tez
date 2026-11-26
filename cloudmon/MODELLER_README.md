# Veri, Özellik Seçimi ve Modeller — Sonuç Özeti

Bu belge kapasite tahmin hattının **güncel veri setiyle** (Safir Bulut yapısı esas
alınarak üretilmiş sentetik veri, 2026-11-25 koşusu) elde ettiği sonuçları özetler.
Önceki (v2) veri ve sonuçlar bu belgede yer almaz.

Tüm sayılar şu dosyalardan alınmıştır:
`results/reports/capacity_summary.csv`, `capacity_cv_grid.csv`, `capacity_results.json`,
`results/feature_selection/`, `results/ablation/`, `results/rolling_origin/`.

---

## 1. Veri

> **Veri sentetiktir.** Gerçek bir ortamdan ölçülmemiştir. Bir kamu kurumunun özel
> OpenStack bölgesinin (Safir Bulut) yapısı ve ölçeği esas alınarak, tek bir gizli
> durumdan tutarlı biçimde üretilmiştir.

### 1.1 Kapsam

| Özellik | Değer |
|---|---|
| Dönem | 2025-01-01 00:00 – 2026-06-30 23:00 → **18 ay** |
| Çözünürlük | Saatlik, **13 104 satır**, eksik değer yok |
| Kiracı (proje) | Başlangıçta (2025-01-01) **65** aktif proje, sonda (2026-06-30) **101** aktif proje. Dönem boyunca toplam 105 proje tanımlı: 40 tanesi sonradan açıldı, 4 tanesi kapatıldı. Türler: prod / stg / dev / CI / data / ML / platform / sandbox |
| Aktif kullanıcı | Başlangıçta **370**, sonda **628** aktif kullanıcı (toplam 679 kullanıcı kaydı; ayrılanlar dahil) |
| VM sayısı | 1 097 – 2 575 (ortalama ≈ 1 700) |
| Compute düğümü | 48 → ~72 (3 donanım nesli: 64 / 96 / 128 thread) |
| Kontrol / ağ | 3 controller (+ Ekim 2025'te 2 API düğümü), 3 network düğümü |
| Depolama | Ceph RBD, 420 → 560 → 720 TB |
| API trafiği | saatte 68 bin – 296 bin istek |

Proje ve kullanıcı sayıları, üretici kodun (`data_generation/safir/generate.py`) ilgili
tarihte aktif saydığı değerlerden yeniden hesaplanmıştır. Ölçek dönem boyunca büyüdüğü
için tek bir sayı yerine başlangıç ve bitiş değerleri verilir:

| Tarih | Aktif proje | Aktif kullanıcı |
|---|---|---|
| 2025-01-01 (başlangıç) | 65 | 370 |
| 2025-07-01 | 76 | 453 |
| 2026-01-01 | 94 | 575 |
| 2026-06-30 (bitiş) | 101 | 628 |

Tezde bu durum "65 projeden 101 projeye büyüyen" şeklinde yazılmalıdır.

### 1.2 Dosyalar (`data/raw/`)

| Dosya | İçerik | Modelde kullanımı |
|---|---|---|
| `metrics.csv` | 15 metrik: vCPU / bellek / disk (kullanılan, toplam, %), API istek ve gecikme, hata oranı, ağ giriş/çıkış, VM sayısı | Girdi + hedef |
| `log_features.csv` | 26 saatlik log sayacı (servis hataları, hata türleri, 7 erken uyarı türü, toplamlar). Ham loglardan birebir sayılmıştır | Girdi |
| `raw_logs.csv.gz` | ~772 bin WARNING/ERROR/CRITICAL log satırı (oslo.log biçimi) | Log hattı |
| `events.csv` | 101 olay kaydı (olay, bozulma, bakım, değişiklik). Kök neden ve öncü başlangıcı içerir | Yalnızca doğrulama |
| `incidents.csv` | `events.csv` içinden incident + degradation olan **71 olay** | Yalnızca doğrulama |

Veride üç kapasite genişlemesi var: Haziran 2025 ve Ocak 2026'da compute, Eylül 2025 ve
Mart 2026'da Ceph. **Test döneminde kalıcı bir genişleme yoktur.** Nisan ve Mayıs
2026'daki kısa düşüşler host arızası ya da bakım kaynaklıdır (−96 vCPU, 4 gün sonra
geri gelir).

### 1.3 Eğitim / test ayrımı

Zaman sırasına göre tek bir kesim kullanıldı (`config.py: TRAIN_END_DATE = 2026-04-01`):

| Küme | Dönem | Süre | Satır (24 s ufuk) | Satır (72 s ufuk) |
|---|---|---|---|---|
| **Eğitim** | 2025-01-08 – 2026-03-30 | **15 ay** | 10 728 | 10 680 |
| **Test** | 2026-04-01 – 2026-06-29 | **3 ay** | 2 160 | 2 112 |

- İlk 7 gün atılır, çünkü 168 saatlik gecikme ve kayan pencere özellikleri bu
  günlerde henüz hesaplanamaz.
- **Arındırma (purging):** Hedef zamanı (t + h) teste düşen eğitim satırları
  çıkarılır. Bu yüzden 72 saatlik ufukta eğitim kümesi 3 gün erken biter.
- Test kümesi model, özellik ya da hiperparametre seçimine **hiç girmez**. Yalnızca
  raporlama için kullanılır.

---

## 2. Tahmin problemi

Her saat t için kaynağın **h saat sonraki kullanım yüzdesi** y(t + h) tahmin edilir.

- 3 kaynak (vCPU, bellek, disk) × 2 ufuk (24 s, 72 s) = **6 senaryo**
- Her senaryo ayrı bir regresyon problemidir.

---

## 3. Özellikler: 263 aday

Metrik ve log tablolarından üretilen aday özelliklerin hepsi **yalnızca geçmiş
değerleri** kullanır (`src/preprocessing/feature_engineering.py`).

| Kategori | Sayı | Nasıl üretildi |
|---|---|---|
| Metrik | **150** | Kayan ortalama (3, 6, 12, 24, 168 s), kayan std (3–24 s), gecikme (1, 6, 24, 48, 168 s), değişim (1, 6, 24 s), anlık değerler |
| Log | **106** | Log sayaçları, 6 s ortalama, 24 s / 72 s toplam, hata gecikmeleri, erken uyarı değişimleri, bileşik erken uyarı skoru |
| Zaman | **7** | Saat, haftanın günü, ayın günü, yılın haftası, ay, hafta sonu, mesai saati |
| **Toplam** | **263** | |

Hedefle birebir aynı bilgiyi taşıyan ham sütunlar (`*_used`, `*_total`) adaylardan
çıkarıldı. Örneğin `vcpu_used / vcpu_total`, doğrudan `vcpu_usage_percent` değerini verir.

---

## 4. Özellik seçimi

### 4.1 Yöntem: filtre (Pearson korelasyonu)

`src/preprocessing/feature_selection.py`

1. Sabit (varyansı sıfır) özellikler atılır.
2. Her özellik için hedefle **mutlak Pearson korelasyonu** |r| hesaplanır.
3. Özellikler |r| değerine göre büyükten küçüğe sıralanır ve **ilk k özellik** alınır.

### 4.2 k neye göre belirlendi?

k elle seçilmedi. Model ve hiperparametrelerle **birlikte**, zaman serisi çapraz
doğrulamayla (CV) seçildi:

- Aday değerler: **k ∈ {25, 50, 100, 263 (hepsi)}**
- CV: `TimeSeriesSplit(n_splits=3, gap=h)`, yalnızca eğitim kümesi üzerinde.
- Sıralama **her CV katında yeniden**, sadece o katın eğitim kısmıyla yapılır. Böylece
  doğrulama verisi özellik seçimine sızmaz (seçim yanlılığı önlenir).
- Her senaryoda 23 model/hiperparametre kurulumu × 4 k değeri = **92 kurulum** denendi
  ve her biri 3 katla değerlendirildi. 6 senaryoda toplam 552 kurulum vardır.
- **Seçim ölçütü:** Ortalama CV RMSE değeri en düşük olan (model, hiperparametre, k)
  üçlüsü.

### 4.3 Hangi k, hangi senaryoda kazandı?

Aşağıdaki tabloda her k değeri için tüm modeller arasındaki **en iyi CV RMSE**
gösterilir (düşük = iyi, yüzde puan cinsinden). **Kalın** değer o senaryoda seçilen k'dır.

| Senaryo | k = 25 | k = 50 | k = 100 | k = 263 | Seçilen k |
|---|---|---|---|---|---|
| vCPU 24 s | 10,34 | 9,93 | 7,83 | **7,72** | 263 |
| vCPU 72 s | 11,06 | 10,97 | 10,78 | **8,84** | 263 |
| Bellek 24 s | **3,77** | 4,89 | 4,89 | 4,89 | **25** |
| Bellek 72 s | 6,26 | 6,25 | 6,25 | **6,22** | 263 |
| Disk 24 s | 1,79 | 1,75 | 1,80 | **1,57** | 263 |
| Disk 72 s | 3,08 | **3,06** | 3,16 | 3,14 | **50** |

Yorum:

- **vCPU:** Özellik sayısı arttıkça hata belirgin biçimde düşüyor. Ağaç tabanlı
  modeller (LightGBM) 263 özelliğin tamamından yararlanıyor; filtreleme bu senaryoda
  zarar veriyor.
- **Bellek 24 s:** Sadece 25 özellik açık ara en iyisi (3,77'ye karşı 4,89). Burada
  filtre gerçekten işe yarıyor.
- **Bellek 72 s ve Disk 72 s:** k değerleri arasındaki farklar çok küçük (≈ 0,01–0,1).
  Pratikte k bu senaryolarda belirleyici değil.
- **Disk 24 s:** En iyi sonuç 263 özellikle geliyor, ama farklar küçük.

Seçilen küçük alt kümelerin içeriği:

| Senaryo | k | Metrik | Log | Zaman | İçerik |
|---|---|---|---|---|---|
| Bellek 24 s | 25 | 21 | 4 | 0 | Belleğin kendi gecikme ve ortalamaları, vCPU ortalamaları, 4 adet `scheduler_degradation` log özelliği |
| Disk 72 s | 50 | 45 | 5 | 0 | Diskin kendi geçmişi, VM sayısı, vCPU ve bellek ortalamaları, `disk_io_degradation`, `quota_pressure`, uyarı toplamı |

Not: Lasso, katsayısını sıfıra indirdiği özellikleri fiilen kullanmaz. Bu yüzden
"k = 263" seçilen Lasso modelleri gerçekte daha az özellik kullanır.

### 4.4 Pearson ve karşılıklı bilgi (MI) karşılaştırması

`experiments/feature_selection_experiment.py`: Aynı prosedür bir de MI sıralamasıyla
koşuldu. Test R² sonuçları:

| Senaryo | Pearson (k) | MI (k) |
|---|---|---|
| vCPU 24 s | 0,650 (263) | 0,652 (263) |
| vCPU 72 s | 0,600 (263) | 0,600 (263) |
| Bellek 24 s | 0,603 (25) | 0,654 (100) |
| Bellek 72 s | 0,241 (263) | 0,216 (25) |
| Disk 24 s | 0,973 (263) | 0,973 (263) |
| Disk 72 s | 0,934 (50) | 0,956 (50) |

İki yöntem arasında tutarlı bir üstünlük yok. Fark çoğu senaryoda ihmal edilebilir
düzeyde. Pearson daha basit ve hızlı olduğu için ana hatta Pearson kullanıldı.

---

## 5. Modeller

`src/models/capacity_predictor.py`

| Model | Tür | Hiperparametre ızgarası |
|---|---|---|
| Linear Regression | Doğrusal | — (standartlaştırma ile) |
| Lasso | Doğrusal, L1 düzenlileştirme | α ∈ {0,001; 0,01; 0,03; 0,1; 0,3; 1} |
| Random Forest | Ağaç topluluğu (bagging) | 300 ağaç; derinlik {8, 16} × min_samples_leaf {5, 20} |
| XGBoost | Gradyan artırma | 400 ağaç; lr {0,03; 0,1} × derinlik {3, 6} |
| LightGBM | Gradyan artırma | 400 ağaç; lr {0,03; 0,1} × num_leaves {15, 31} |
| CatBoost | Gradyan artırma | 400 iterasyon; lr {0,03; 0,1} × derinlik {4, 6} |

Her model, yukarıdaki k değerlerinin her biriyle denendi.

---

## 6. Sonuçlar

### 6.1 Seçilen modeller (CV ile) — test kümesi

| Senaryo | Model | k | R² | RMSE | MAE | MASE | Naif R² | DM p (naife karşı) | Sonuç |
|---|---|---|---|---|---|---|---|---|---|
| vCPU 24 s | LightGBM | 263 | **0,650** | 6,30 | 4,37 | 0,76 | 0,200 | 7·10⁻⁷ | ✅ Model naiften anlamlı biçimde iyi |
| vCPU 72 s | LightGBM | 263 | **0,600** | 6,74 | 5,18 | 0,55 | −0,441 | 6·10⁻¹⁰ | ✅ Model naiften anlamlı biçimde iyi |
| Bellek 24 s | Lasso | 25 | 0,603 | 1,89 | 1,40 | 1,15 | 0,566 | 0,32 | ➖ Fark anlamlı değil |
| Bellek 72 s | Lasso | 263 | 0,241 | 2,61 | 1,96 | 0,89 | 0,208 | 0,60 | ➖ Fark anlamlı değil |
| Disk 24 s | Lasso | 263 | 0,973 | 0,27 | 0,20 | 0,63 | **0,986** | 8·10⁻⁴ | ❌ Naif daha iyi |
| Disk 72 s | Lasso | 50 | 0,934 | 0,41 | 0,33 | 0,52 | **0,968** | 6·10⁻⁴ | ❌ Naif daha iyi |

**Naif tahmin:** "h saat sonraki değer, şu anki değerle aynı olur." Model kullanmayan
en basit kıyas yöntemidir. **Mevsimsel naif** ise bir hafta önceki aynı saatin değerini
tahmin olarak kullanır; bu kıyasın sonuçları `capacity_summary.csv` dosyasındadır.
**DM p:** Diebold–Mariano testinin (Harvey düzeltmeli) p değeridir. p < 0,05 olduğunda
iki tahmin arasındaki fark anlamlıdır.

**MASE neden 1'in altında olduğu halde naif daha iyi?** MASE, eğitim dönemindeki naif
hataya göre ölçeklenir. Disk, test döneminde eğitim dönemine göre çok daha düzgün
seyrettiği için naif tahmin testte olağandışı iyi sonuç veriyor. Sonuç olarak model
eğitim dönemi naifinden iyi, test dönemi naifinden kötü.

### 6.2 Altı modelin test R² değerleri (her biri kendi en iyi CV ayarıyla)

| Model | vCPU 24 s | vCPU 72 s | Bellek 24 s | Bellek 72 s | Disk 24 s | Disk 72 s |
|---|---|---|---|---|---|---|
| Linear Regression | 0,373 | 0,206 | 0,656 | 0,466 | 0,975 | 0,911 |
| Lasso | 0,425 | 0,259 | *0,603* | *0,241* | *0,973* | *0,934* |
| Random Forest | 0,677 | 0,550 | 0,686 | 0,466 | 0,942 | 0,903 |
| XGBoost | 0,665 | 0,582 | 0,717 | **0,781** | **0,981** | 0,927 |
| LightGBM | *0,650* | *0,600* | 0,631 | 0,588 | 0,559 | 0,934 |
| CatBoost | **0,684** | **0,610** | **0,750** | 0,771 | 0,956 | 0,836 |

*İtalik* değerler CV'nin seçtiği modeli, **kalın** değerler testte en iyi sonucu
veren modeli gösterir.

**Önemli bulgu (tezde tartışılmalı):** Bellek senaryolarında CV, Lasso modelini seçti.
Oysa testte CatBoost ve XGBoost çok daha iyi sonuç verdi; Bellek 72 s'de fark 0,24'e
karşı 0,78. Yani **CV sıralaması test sıralamasıyla bu senaryolarda uyuşmuyor.**
Bu durumda modeli test sonucuna bakarak değiştirmek bilgi sızıntısı olur. Bu yüzden
seçim kuralı değiştirilmedi. Bulgu, sınırlılık olarak raporlanmalıdır. Olası
nedenler şunlardır:

- İlk CV katının eğitim penceresi kısadır (yaklaşık 3,5 ay).
- Kapasite genişlemeleri katlar arasında rejim değişikliği yaratır.

Diğer gözlemler:

- Ağaç tabanlı modeller (CatBoost, XGBoost, LightGBM, RF) vCPU'da doğrusal
  modellerden açıkça iyi. Doğrusal modellerin R² değeri 0,2–0,4, ağaç modellerinin
  0,55–0,68.
- Disk'te neredeyse tüm modeller çok yüksek R² veriyor (> 0,9), çünkü disk doluluğu
  yavaş ve düzgün değişiyor. Bu senaryoda zor olan naif tahmini geçmek.
- Düzenlileştirmesiz Linear Regression, özellik sayısı arttıkça CV'de patlıyor. vCPU
  24 s'de CV RMSE k = 25 iken 17,7, k = 263 iken 275 oluyor. Lasso ve ağaç modelleri bu
  durumdan etkilenmiyor. Bu sonuç, çok sayıda ilişkili özellik olduğunda düzenlileştirme
  ya da özellik seçimi gerektiğini gösteriyor.

### 6.3 Log özellikleri işe yarıyor mu? (ablasyon)

`experiments/ablation_experiment.py`: Her senaryo iki aday özellik uzayıyla
karşılaştırıldı. **Temel** uzayda metrik ve zaman özellikleri var (157 özellik).
**Hibrit** uzaya bunlara ek olarak log özellikleri de giriyor (263 özellik).

| Senaryo | Temel R² | Hibrit R² | DM p | Yorum |
|---|---|---|---|---|
| vCPU 24 s | 0,635 | 0,650 | 0,28 | Fark anlamlı değil |
| vCPU 72 s | 0,543 | 0,600 | 0,07 | Hibrit iyi, sınırda |
| Bellek 24 s | 0,507 | 0,603 | 0,09 | Hibrit iyi, sınırda |
| Bellek 72 s | 0,216 | 0,241 | < 10⁻¹⁸ | ✅ Hibrit anlamlı biçimde iyi |
| Disk 24 s | 0,984 | 0,973 | 0,008 | ❌ Loglar zarar veriyor |
| Disk 72 s | 0,956 | 0,934 | 0,036 | ❌ Loglar zarar veriyor |

Sonuç: Log özellikleri **vCPU ve bellekte yardımcı oluyor** (bellek 72 s'de
anlamlı, diğerlerinde sınırda). **Diskte ise zarar veriyor.** Disk zaten kendi
geçmişinden çok iyi tahmin edildiği için log özellikleri burada gürültü ekliyor.

### 6.4 Sonuçlar test başlangıcına duyarlı mı? (rolling-origin)

`experiments/rolling_origin_experiment.py`: Model üç farklı test başlangıcıyla
yeniden değerlendirildi (Nisan, Mayıs ve Haziran 2026 başı). Her başlangıçtan sonraki
1 ay test dönemi olarak kullanıldı.

| Senaryo | Ortalama R² | Std | Naifi geçtiği ay sayısı |
|---|---|---|---|
| vCPU 24 s | 0,54 | 0,14 | 3 / 3 |
| vCPU 72 s | 0,48 | 0,10 | 3 / 3 |
| Bellek 24 s | 0,43 | 0,12 | 3 / 3 (fark anlamlı değil) |
| Bellek 72 s | −0,09 | 0,17 | 2 / 3 |
| Disk 24 s | 0,75 | 0,08 | 0 / 3 |
| Disk 72 s | 0,52 | 0,22 | 1 / 3 |

vCPU sonuçları kararlı ve her ay naiften iyi. Bellek 72 s ise aylık pencerelerde
zayıf kalıyor.

### 6.5 Her k değerinde hangi model en iyi? (6 model × 4 k, test R²)

`experiments/k_model_grid_test.py` → `results/reports/k_model_test_grid.csv`

Bu bölümde her (model, k) çifti, CV'de o çift için en iyi çıkan hiperparametreyle tüm
eğitim kümesinde yeniden eğitildi ve test kümesinde ölçüldü. Senaryo başına 24,
toplamda 144 eğitim yapıldı. CV'nin seçtiği kurulumların sonuçları ana hatla birebir
aynı çıktı; bu, betiğin doğru çalıştığını gösteriyor.

**Bu tablo yalnızca raporlama içindir.** Model seçimi CV ile yapılır. Teste bakarak
modeli değiştirmek bilgi sızıntısı olur.

Tablolarda **kalın** değer, o k sütunundaki en iyi test R² değeridir. `*` işareti ise
CV'nin seçtiği kurulumu gösterir. CV RMSE değerleri `capacity_cv_grid.csv` dosyasındadır.

**vCPU 24 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,373 | 0,386 | 0,492 | 0,504 |
| Lasso | 0,319 | 0,324 | 0,425 | 0,442 |
| Random Forest | 0,448 | **0,491** | 0,677 | 0,679 |
| XGBoost | 0,446 | 0,436 | 0,665 | 0,659 |
| LightGBM | 0,446 | 0,457 | 0,664 | 0,650 * |
| CatBoost | **0,450** | 0,447 | **0,684** | **0,686** |

**vCPU 72 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,186 | 0,206 | 0,283 | 0,298 |
| Lasso | 0,140 | 0,259 | 0,283 | 0,283 |
| Random Forest | 0,216 | 0,319 | 0,335 | 0,550 |
| XGBoost | 0,212 | 0,355 | 0,376 | 0,582 |
| LightGBM | 0,198 | 0,337 | 0,287 | 0,600 * |
| CatBoost | **0,282** | **0,359** | **0,405** | **0,610** |

**Bellek 24 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,618 | 0,592 | 0,656 | 0,706 |
| Lasso | 0,603 * | 0,507 | 0,507 | 0,507 |
| Random Forest | **0,702** | 0,686 | 0,697 | 0,755 |
| XGBoost | 0,624 | 0,678 | 0,717 | 0,814 |
| LightGBM | 0,659 | 0,631 | 0,686 | 0,803 |
| CatBoost | 0,680 | **0,716** | **0,750** | **0,843** |

**Bellek 72 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,466 | 0,459 | 0,477 | 0,395 |
| Lasso | 0,216 | 0,216 | 0,216 | 0,241 * |
| Random Forest | 0,565 | 0,531 | 0,475 | 0,466 |
| XGBoost | 0,561 | 0,598 | 0,657 | **0,781** |
| LightGBM | 0,458 | 0,498 | 0,568 | 0,588 |
| CatBoost | **0,610** | **0,663** | **0,672** | 0,771 |

**Disk 24 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,975 | 0,940 | 0,922 | 0,899 |
| Lasso | **0,986** | 0,963 | 0,972 | 0,973 * |
| Random Forest | 0,942 | 0,942 | 0,941 | 0,948 |
| XGBoost | 0,981 | **0,973** | **0,983** | **0,982** |
| LightGBM | 0,482 | 0,559 | 0,772 | 0,912 |
| CatBoost | 0,934 | 0,914 | 0,905 | 0,956 |

**Disk 72 s**

| Model | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| Linear Regression | 0,911 | 0,695 | 0,601 | 0,487 |
| Lasso | **0,961** | 0,934 * | **0,933** | 0,940 |
| Random Forest | 0,903 | 0,913 | 0,913 | 0,927 |
| XGBoost | 0,943 | 0,894 | 0,914 | 0,927 |
| LightGBM | 0,757 | **0,934** | 0,916 | **0,942** |
| CatBoost | 0,923 | 0,873 | 0,836 | 0,819 |

**Özet: her k değerinde testte en iyi model**

| Senaryo | k=25 | k=50 | k=100 | k=263 |
|---|---|---|---|---|
| vCPU 24 s | CatBoost 0,450 | RF 0,491 | CatBoost 0,684 | CatBoost 0,686 |
| vCPU 72 s | CatBoost 0,282 | CatBoost 0,359 | CatBoost 0,405 | CatBoost 0,610 |
| Bellek 24 s | RF 0,702 | CatBoost 0,716 | CatBoost 0,750 | CatBoost 0,843 |
| Bellek 72 s | CatBoost 0,610 | CatBoost 0,663 | CatBoost 0,672 | XGBoost 0,781 |
| Disk 24 s | Lasso 0,986 | XGBoost 0,973 | XGBoost 0,983 | XGBoost 0,982 |
| Disk 72 s | Lasso 0,961 | Lasso/LightGBM 0,934 | Lasso 0,933 | LightGBM 0,942 |

Yorum:

- **vCPU ve bellek:** CatBoost neredeyse her k değerinde en iyi model. Ağaç modelleri
  özellik sayısı arttıkça belirgin biçimde iyileşiyor. vCPU 72 s'de CatBoost'un R²
  değeri k = 25'te 0,28, k = 263'te 0,61. Bu senaryolarda filtreleme (küçük k) ağaç
  modellerine zarar veriyor.
- **Disk:** Az özellikle (k = 25) çalışan Lasso en iyi sonucu veriyor; özellik
  eklendikçe doğrusal modeller kötüleşiyor. Disk, kendi geçmişinden tahmin edilebilen
  basit bir seri olduğu için küçük ve doğrusal bir model yetiyor.
- **Lasso'nun k'ya duyarsızlığı:** Bellekte Lasso k = 50, 100 ve 263 için aynı sonucu
  veriyor (0,507 ve 0,216). Bunun nedeni Lasso'nun fazladan eklenen özelliklerin
  katsayılarını zaten sıfırlamasıdır.
- **CV–test uyumsuzluğu (bkz. §6.2):** Bellek senaryolarında CV, Lasso için çok daha
  düşük hata hesapladı. Bellek 24 s'de CV RMSE değeri Lasso için 3,8, ağaç modelleri
  için yaklaşık 7. Testte ise sıralama tersine döndü. Bu fark tezde ayrıca incelenmeli.

---

## 7. Kısa özet

- **Veri:** 18 ay, saatlik, sentetik. 65 → 101 aktif proje, 370 → 628 aktif kullanıcı,
  1 097 – 2 575 VM. Eğitim 15 ay, test 3 ay.
- **Özellikler:** 263 aday (150 metrik + 106 log + 7 zaman).
- **Özellik seçimi:** |Pearson r| sıralamasıyla filtre uygulandı. k ∈ {25, 50, 100, 263}
  değeri model ve hiperparametrelerle birlikte zaman serisi CV ile seçildi. 6
  senaryonun 4'ünde tüm özellikler, bellek 24 s'de 25, disk 72 s'de 50 özellik seçildi.
- **En iyi sonuçlar:** vCPU'da LightGBM ve CatBoost naifi açıkça geçiyor (R² ≈ 0,6–0,68).
  Diskte naif tahmin geçilemiyor. Bellekte CV'nin seçtiği Lasso zayıf kaldı; ağaç
  modelleri testte daha iyi sonuç verdi.
- **Loglar:** vCPU ve bellekte katkı sağlıyor, diskte sağlamıyor.
- **k × model (§6.5):** vCPU ve bellekte CatBoost hemen her k'da en iyi ve özellik arttıkça
  iyileşiyor; diskte k = 25 ile Lasso en iyi.

## 8. Yeniden üretmek

```bash
make all-results          # main.py + 5 deney (~2,5 saat)
venv/bin/python experiments/k_model_grid_test.py   # yalnızca §6.5 tablosu (~6 dk)
# veya arka planda, kaldığı yerden devam ederek:
bash run_detached.sh      # ilerleme: results/run_logs/runner.log
```
