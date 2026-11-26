# Yüksek Lisans Tezi — Yusuf KAYA

**Konu:** Bulut Platformlarında Log ve Metrik Korelasyonuna Dayalı Yapay Zekâ Destekli Proaktif Sağlık ve Kapasite Yönetimi

**Danışman:** Doç. Dr. Hakan GÜNDÜZ — Kocaeli Üniversitesi, Yazılım Mühendisliği

---

## Repo Yapısı

```
cloudmon/          → Tez uygulaması (Bulut İzleme ve Öneri Sistemi)
kou-fbe-latex-tez/ → LaTeX tez dosyaları (KOU FBE formatı)
referanslar/       → Literatür notları
```

## Bulut İzleme ve Öneri Sistemi (`cloudmon/`)

OpenStack tabanlı özel bulutlar için metrik + log tabanlı kapasite tahmini ve öneri hattı.
Kullanılan veri **sentetiktir** (bkz. `cloudmon/data_generation/README.md`).

**Özellikler:**
- 4 aşamalı log analiz hattı (ayrıştırma → agregasyon → anomali → ön-arıza örüntüsü)
- vCPU / bellek / disk için 24 ve 72 saatlik tahmin: 6 model, zaman serisi CV ile model,
  özellik sayısı ve hiperparametre seçimi; naif kıyaslar, MASE ve Diebold–Mariano testi
- Theil–Sen + bootstrap güven aralığıyla eşiğe kalan süre
- SHAP ile açıklanabilirlik; kural tabanlı öneri motoru + isteğe bağlı LLM (Claude, GPT-4o)
- Deneyler: filtre karşılaştırması, ablasyon, rolling-origin, log hattı doğrulaması

**Çalıştırmak için (kök dizinden):**

```bash
make setup         # venv + sabitlenmiş bağımlılıklar
make all-results   # pipeline + deneyler
make dashboard
```

Ayrıntılar: [`cloudmon/README.md`](cloudmon/README.md)

## Tez

`kou-fbe-latex-tez/` dizini, KOU Fen Bilimleri Enstitüsü formatında LaTeX tez şablonunu içerir.

**Gereksinim (TeX Live):**
```bash
sudo apt-get install -y texlive-full biber
```

**Derlemek için:**
```bash
make tez          # kök dizinden
# veya
cd kou-fbe-latex-tez && make
```

`make tez` komutu tüm bölümleri (`giris.tex`, `genelbilgiler.tex`, `malzemeveyontem.tex`, `bulgular.tex`, `sonuclar.tex`) birleştirip `tez.pdf` üretir.
