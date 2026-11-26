# OpenStack – 18 aylık sentetik telemetri (metrikler + loglar)

Bu klasör, büyük bir özel OpenStack bölgesinin 18 aylık işleyişini simüle eden **tutarlı** bir veri setidir.
Dönem 2025-01-01 00:00 – 2026-06-30 23:00 aralığını kapsar ve saatlik 13.104 satırdan oluşur. Zaman dilimi Europe/Istanbul'dur (UTC+3).

| Dosya | İçerik |
|---|---|
| `metrics.csv` | Saatlik altyapı metrikleri. Kolonlar orijinal `data/raw/metrics.csv` ile birebir aynı. |
| `log_features.csv` | Saatlik log sayımları. Kolonlar orijinal `log_features.csv` ile aynı. **Ham loglardan birebir sayılarak** üretildi. |
| `raw_logs.csv.gz` | ~770 bin gerçek formatlı WARNING/ERROR/CRITICAL log satırı (oslo.log formatı). |
| `events.csv` | Ground truth: olaylar, bakımlar ve değişiklikler. Precursor (öncü) başlangıcı, kök neden ve etki bilgisi içerir. |
| `generator/` | Üretici kod. Yalnızca standart kütüphane kullanır ve deterministiktir (`SEED`). `python3 generator/generate.py <çıktı_dizini>` |

## Simüle edilen ortam

- **Kontrol düzlemi:** 3 controller (`ctl-01..03`: API'ler, RabbitMQ, Galera, memcached). Ekim 2025'te 2 API node eklendi (`api-04/05`).
- **Ağ:** 3 network node (`net-01..03`) üzerinde neutron L3/DHCP ve L3-HA.
- **Compute:** 48'den ~72'ye çıkan node sayısı, 3 donanım nesli:
  - gen-a: 64 thread / 512 GB
  - gen-b: 96 thread / 768 GB
  - gen-c: 128 thread / 1 TB
- **Ayarlar:** `cpu_allocation_ratio=4.0`, `ram_allocation_ratio=1.0`.
- **Depolama:** Ceph RBD, 420 → 560 → 720 TB kullanılabilir kapasite.
- **Kiracılar:** 65 → 101 proje (prod / stg / dev / CI / data / ML / platform / sandbox) ve 370 → 628 aktif kullanıcı (üretici koddan yeniden hesaplandı). Her projenin kendi kotası, flavor'ı, otomasyon trafiği ve büyüme hızı var.
- **Takvim etkileri:**
  - Mesai profili ve öğle arası.
  - Hafta sonu.
  - Resmi tatil ve bayramlar (Ramazan ve Kurban Bayramı arifeleri dahil).
  - Temmuz–Ağustos tatil etkisi.
  - Ay sonu ve çeyrek sonu batch işleri.
  - Gece 01–05 yedekleme penceresi.
  - Tüketici trafiği kampanyaları: 11.11, Efsane Cuma (28.11.2025), bayram alışverişi.

## Tutarlılık nasıl sağlandı

Veri iki geçişte, tek bir gizli durumdan üretilir:

1. **Kiracı talebi → VM yaşam döngüsü → kota → scheduler/kapasite.**
   - VM oluşturma denemeleri kotaya takılabilir (`quota_exceeded`). Bu durumda birkaç iş günü içinde kota artırılır.
   - Denemeler kapasiteye de takılabilir (`NoValidHost` → `resource_exhausted`).
   - Kapasite genişletmeleri, 72 saatlik tepe RAM tahsisi %84,5'i geçince sipariş edilir. Sipariş 5–12 hafta sonra (bazen tedarik gecikmesiyle) gelir.
   - Ceph %75 dolunca genişletilir. API node'ları, tepe kullanım %86'yı geçince eklenir.
2. **Olaylar ve loglar.**
   - Olaylar, birinci geçişteki duruma bağlı olasılıklarla örneklenir. Örneğin Galera havuz tükenmesinin olasılığı DB yüküyle, RabbitMQ sorunlarının olasılığı API yüküyle, Ceph slow-ops olasılığı doluluk oranıyla artar.
   - Metrikler ve her bir log satırı aynı saatlik durumdan üretilir.

Bazı tutarlılık örnekleri:

- **Bellek:** `memory_usage_percent` yükselince en dolu host'lar `memory_pressure` uyarıları verir. Tahsis ~%92'yi geçince önce `scheduler_degradation` ("Filtering removed all hosts…"), sonra NoValidHost hataları başlar. Genişletme gelince hepsi düşer.
- **Host arızası:** Arızalanan host o saatlerde `vcpu_total`/`memory_total_gb` değerlerinden düşer, `vm_count` geçici olarak azalır. Loglarda aynı host adıyla "Seems service nova-compute on host … is down" görülür.
- **Kota ve log tutarlılığı:** Kota mesajlarındaki kullanım ve limit değerleri (`53/62` gibi) o projenin o günkü gerçek durumudur. "Filter results" içindeki host sayısı, o saatte aktif olan compute sayısıdır.
- **Ceph genişlemesi:** Ardından 2–4 gün rebalance yaşanır; `disk_io_degradation` artar, gecikme hafifçe yükselir.
- **DB havuz ayarı:** Ayardan önceki ve sonraki loglarda `QueuePool limit of size 10 overflow 20` → `size 30 overflow 60` olarak değişir.
- **Process PID'leri:** Yükseltme, bakım ve servis çökmesi sonrasında değişir.
- **Öncü sinyaller (precursor):** Yalnızca fiziksel olarak anlamlı olduğu durumlarda ve olayların bir kısmında vardır:
  - Galera: havuz uyarıları ve yavaş istekler yükselir.
  - Ceph: OSD flapping → disk I/O uyarıları.
  - RabbitMQ: yeniden bağlanmalar (reconnect) artar.
  - libvirt: "outlasted interval" uyarıları.
  - Donanım: host üzerinde libvirt I/O hataları.

  TLS sertifika süresinin dolması ve L3 failover gibi olayların gerçekte de logda öncüsü olmaz, burada da yoktur.

### Doğrulama (kod ile kontrol edildi)

- `log_features.csv` içindeki tüm sayaçlar, `raw_logs.csv.gz` yeniden sayılarak karşılaştırıldı: **0 uyumsuzluk**.
- İç toplamlar tutarlı:
  - `total_errors` = servis hataları toplamı = hata tiplerinin toplamı.
  - `total_warning_count` = uyarı tiplerinin toplamı.
  - `error_log_ratio` = `total_errors` / `total_log_count`.
- Doldurulmamış şablon alanı yok, satırlar zaman sırasında, satır formatı ile kolonlar tutarlı.
- `vcpu_used / vcpu_total = vcpu_usage_percent` (diğer kaynaklar için de aynı ilişki geçerli).

## Kolon anlamları

**metrics.csv** (saatlik ortalama; sayaçlar için saatlik toplam)

| Kolon | Anlam |
|---|---|
| `vcpu_total` | Etkin ve ayakta olan hypervisor'ların fiziksel thread toplamı (bakım/arıza/genişleme ile değişir) |
| `vcpu_used` | Fiilen meşgul thread eşdeğeri (gerçek CPU kullanımı; overcommit'li tahsis değil) |
| `memory_total_gb` / `memory_used_gb` | Hypervisor fiziksel RAM'i / misafir RSS'i + host overhead |
| `disk_total_tb` / `disk_used_tb` | Ceph kullanılabilir kapasite / kullanılan (volume + image + snapshot) |
| `api_requests_per_hour` | Tüm OpenStack API'lerine gelen istekler (otomasyon, k8s controller'ları, exporter'lar, insanlar, CI). Olay sırasında retry'larla artar. |
| `api_latency_ms` | Ortalama API yanıt süresi |
| `error_rate_percent` | 5xx/timeout oranı (%). NoValidHost bir 5xx değildir, bu yüzden kapasite olaylarında bu oran yükselmez. |
| `network_in/out_mbps` | North-south trafik (L3 gateway'ler üzerinden) |
| `vm_count` | ACTIVE durumdaki instance sayısı (kalıcı + geçici CI VM'leri) |

**log_features.csv:** Kolonlar ve anlamları orijinal veri setiyle aynı. Ayrıntılar:

- `*_errors` ve hata tipi sayaçları ERROR+CRITICAL satırlarını sayar. `critical_count`, bunların içindeki CRITICAL satırlardır.
- Servis grupları:
  - `nova_scheduler`: nova-scheduler + nova-conductor + placement
  - `neutron`: server ve tüm agent'lar
  - `cinder`: api, scheduler, volume, backup
- `total_log_count` = modellenen INFO hacmi + uyarılar + hatalar. INFO hacmi API isteği, host ve VM işlemleri sayısından modellendi; INFO satırları ham loga yazılmadı.

**raw_logs.csv.gz** kolonları:

| Kolon | İçerik |
|---|---|
| `timestamp`, `host`, `program`, `service_group`, `level`, `logger` | Satırın üst bilgileri |
| `category` | 15 tip etiketinden biri |
| `event_id` | Satırı üreten olay; arka plan gürültüsünde boş. Kör değerlendirme için silinebilir. |
| `raw_line` | Satırın birebir log dosyası hali |

Örnek satır:

```
2025-03-11 11:10:53.186 15117 ERROR neutron.pecan_wsgi.hooks.translation [None req-74a4… a854fe… 5a8b71… - - default default] POST failed.: neutron_lib.exceptions.IpAddressGenerationFailure: No more IP addresses available on network 5c87358e-….
```

**events.csv:**

| Kolon | İçerik |
|---|---|
| `kind` | `incident` / `degradation` / `maintenance` / `change` |
| `severity` | SEV1–4, MAINT veya CHANGE. Olayın **kendi** hata katkısından hesaplanır. Host arızası, VM kesintisi nedeniyle SEV3 sayılır. |
| `precursor_start` | Öncü sinyallerin başladığı zaman (varsa) |
| `peak_error_rate_pct`, `peak_api_latency_ms` | Olay penceresinde gerçekleşen metrik tepe değerleri |
| `CAP-*` satırları | Kapasite tükenmesi olayları. Önceden planlanmadılar; NoValidHost yoğunluğundan sonradan tespit edildiler. |

Toplam: 1 SEV1, 9 SEV2, 23 SEV3, 38 SEV4, 18 bakım ve 12 değişiklik kaydı.

## Öne çıkan zaman çizelgesi

| Tarih | Olay |
|---|---|
| 2025-04-04 | RAM tahsisi %84,6 → 16 gen-b node siparişi (tedarik gecikmesi) |
| 2025-05-20 – 06-10 | Kapasite sıkışması: iş saatlerinde NoValidHost |
| 2025-06-10 | +16 gen-b node |
| 2025-09-24 | Ceph +140 TB → 3 gün rebalance |
| 2025-10-11 22:30 | Yükseltme 2024.1 Caracal → 2025.1 Epoxy (bakım penceresi) |
| 2025-10-13 | Yükseltme sonrası RPC version-pin regresyonu (SEV4) |
| 2025-10-14 | API scale-out (api-04/05) |
| 2025-11-28 | Efsane Cuma: north-south trafik ~2 kat |
| 2026-01 | Yılbaşı büyümesi → ciddi kapasite krizi (SEV2, ~5.000 başarısız build) |
| 2026-01-27 | +16 gen-c node |
| 2026-01-02, 2026-02-05 | Galera havuz tükenmesi |
| 2026-02-09 | DB havuz ayarı |
| 2026-02-17 08:41 | Keystone internal TLS sertifikasının süresi doldu (SEV1, ~85 dk, %44 hata) |
| 2026-02-18 | 8 eski gen-a node devreden çıkarıldı |
| 2026-03-11 | Ceph +160 TB |
| 2026-04-17 | Galera SST desync (havuz ayarından sonra farklı kök nedenli tek olay, SEV3) |
| 2026-06-25 | Yeni 20 gen-c sipariş (veri dönemi bitince gelecek: tahmin modelleri için açık uç) |

Bunların dışında dönem boyunca dağılmış başka olaylar da var:

- 5 RabbitMQ kesintisi
- 6 Ceph slow-ops
- 3 memcached/Keystone sorunu
- 7 OVS agent arızası
- 3 L3 failover
- 11 libvirt donması
- 7 donanım arızası
- 6 süresi dolmuş application credential (401 fırtınası)
- 4 API flood
- 3 subnet IP tükenmesi
- Her ayın 2. cumartesisinde bakım penceresi

## Bilinen sınırlamalar / bilinçli tercihler

- **Mesaj gerçekçiliği:** Mesajların çoğu upstream nova/neutron/cinder/keystone/oslo mesajlarına dayanıyor; örneğin "No valid host was found…", "QueuePool limit of size…", "AMQP server on … is unreachable", "Failed to bind port…", "OVS is dead…". Bazı uyarılar ise gerçekte INFO seviyesinde ya da harici monitör kaynaklı olur ve burada "uyumlu ama birebir upstream değil" olarak eklendi; örneğin `nova.quota` yüzde uyarıları, Ceph health mesajları ve "Slow request". Ayrıca auth hataları, şema gereği ERROR seviyesinde yazıldı.
- **Traceback'ler:** Çok satırlı traceback'ler tek satıra indirgendi.
- **Kategoriler:** 15 kategori, orijinal şemadaki tiplerle eşleşecek şekilde tanımlandı. Her WARNING/ERROR satırı tam olarak bir kategoriye girer; bu sayede toplamlar tutarlı kalır.
- **Ölçek:** API istek sayıları gerçekçi ölçekte (saatte 70k–300k). Bu değerler orijinal verideki 1k–10k aralığından farklı, dolayısıyla orijinal veriye göre ayarlanmış eşikleriniz varsa yeniden kalibre etmeniz gerekebilir.
