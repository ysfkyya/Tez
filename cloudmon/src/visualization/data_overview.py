"""
Veri genel görünüm grafikleri (pano ve tez için).

  • metrics_overview.png : 6 metrik zaman serisi (günlük ortalama + saatlik bant),
                           kritik eşikler, kayıtlı olay pencereleri, kapasite
                           genişletmeleri ve eğitim/test sınırı.
  • log_analysis.png     : servis bazında günlük hata sayısı (yığılmış alan) ve
                           tüm dönem boyunca hata/uyarı tipi dağılımı.
"""

import os
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from config import RESULTS_DIR, THRESHOLDS, TRAIN_END_DATE

FIG_DIR = os.path.join(RESULTS_DIR, "figures")

_PANELS = [
    ("vcpu_usage_percent",   "vCPU kullanımı (%)"),
    ("memory_usage_percent", "Bellek kullanımı (%)"),
    ("disk_usage_percent",   "Disk kullanımı (%)"),
    ("api_latency_ms",       "API gecikmesi (ms)"),
    ("error_rate_percent",   "Hata oranı (%)"),
    ("vm_count",             "VM sayısı"),
]

_SERVICES = {
    "nova_api_errors": "nova-api", "nova_compute_errors": "nova-compute",
    "nova_scheduler_errors": "nova-scheduler", "keystone_errors": "keystone",
    "neutron_errors": "neutron", "cinder_errors": "cinder",
}

_ERROR_TYPES = {
    "timeout_count": "Zaman aşımı", "db_connection_count": "DB bağlantı",
    "resource_exhausted_count": "Kaynak tükenmesi", "quota_exceeded_count": "Kota aşımı",
    "auth_failure_count": "Kimlik doğrulama", "network_error_count": "Ağ hatası",
    "scheduler_error_count": "Zamanlayıcı hatası", "io_error_count": "G/Ç hatası",
    "critical_count": "Kritik",
}
_WARNING_TYPES = {
    "slow_response_count": "Yavaş yanıt", "memory_pressure_count": "Bellek baskısı",
    "connection_pool_warn_count": "Bağlantı havuzu", "scheduler_degradation_count": "Zamanlayıcı bozulması",
    "quota_pressure_count": "Kota baskısı", "disk_io_degradation_count": "Disk G/Ç bozulması",
    "cascade_indicator_count": "Zincirleme belirti",
}


def _expansions(m: pd.DataFrame) -> list:
    """Toplam kapasite sütunlarındaki artışların zaman damgaları."""
    out = []
    for col, label in [("vcpu_total", "vCPU"), ("memory_total_gb", "Bellek"), ("disk_total_tb", "Disk")]:
        if col in m:
            ch = m.loc[m[col].diff() > 0, "timestamp"]
            out += [(t, label) for t in ch]
    return out


def plot_metrics_overview(metrics: pd.DataFrame, incidents: pd.DataFrame | None = None,
                          path: str | None = None) -> str:
    path = path or os.path.join(FIG_DIR, "metrics_overview.png")
    m = metrics.sort_values("timestamp").set_index("timestamp")
    daily = m.resample("D")
    mean, lo, hi = daily.mean(numeric_only=True), daily.min(numeric_only=True), daily.max(numeric_only=True)
    split = pd.Timestamp(TRAIN_END_DATE)
    exps = _expansions(metrics.sort_values("timestamp"))

    fig, axes = plt.subplots(len(_PANELS), 1, figsize=(13, 15), sharex=True)
    for ax, (col, title) in zip(axes, _PANELS):
        ax.fill_between(mean.index, lo[col], hi[col], color="#4C72B0", alpha=0.18, lw=0,
                        label="Günlük min–maks")
        ax.plot(mean.index, mean[col], color="#4C72B0", lw=1.1, label="Günlük ortalama")
        if col in THRESHOLDS:
            ax.axhline(THRESHOLDS[col], color="#C44E52", ls="--", lw=1, label="Kritik eşik")
        if incidents is not None:
            for _, r in incidents.iterrows():
                s = pd.Timestamp(r["start"])
                ax.axvspan(s, s + pd.Timedelta(hours=int(r["duration_h"])), color="#C44E52", alpha=0.25, lw=0)
        for t, _ in exps:
            ax.axvline(t, color="#55A868", ls=":", lw=1.2)
        ax.axvline(split, color="black", lw=1)
        ax.set_ylabel(title, fontsize=9)
        ax.grid(alpha=0.3)

    axes[0].text(split, axes[0].get_ylim()[1], "  test →", va="top", fontsize=8)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    handles = [Line2D([], [], color="#4C72B0", lw=1.1, label="Günlük ortalama"),
               Patch(color="#4C72B0", alpha=0.18, label="Günlük min–maks"),
               Line2D([], [], color="#C44E52", ls="--", label="Kritik eşik"),
               Patch(color="#C44E52", alpha=0.25, label="Kayıtlı olay penceresi"),
               Line2D([], [], color="#55A868", ls=":", label="Kapasite genişletmesi"),
               Line2D([], [], color="black", label="Eğitim / test sınırı")]
    fig.legend(handles=handles, loc="upper center", ncol=6, fontsize=8, frameon=False,
               bbox_to_anchor=(0.5, 0.995))
    axes[-1].xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    fig.tight_layout(rect=(0, 0, 1, 0.98))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def plot_log_analysis(log_df: pd.DataFrame, path: str | None = None) -> str:
    path = path or os.path.join(FIG_DIR, "log_analysis.png")
    lg = log_df.sort_values("timestamp").set_index("timestamp")
    svc = lg[list(_SERVICES)].resample("D").sum().rename(columns=_SERVICES)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 9), gridspec_kw={"height_ratios": [1.3, 1]})
    ax1.stackplot(svc.index, svc.T.values, labels=svc.columns, alpha=0.85)
    ax1.axvline(pd.Timestamp(TRAIN_END_DATE), color="black", lw=1)
    ax1.set_ylabel("Günlük hata sayısı")
    ax1.set_title("Servis bazında günlük hata logları")
    ax1.legend(loc="upper left", ncol=6, fontsize=8, frameon=False)
    ax1.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax1.grid(alpha=0.3)

    err = lg[list(_ERROR_TYPES)].sum().rename(_ERROR_TYPES)
    warn = lg[list(_WARNING_TYPES)].sum().rename(_WARNING_TYPES)
    tot = pd.concat([err, warn]).sort_values()
    colors = ["#C44E52" if k in err.index else "#DD8452" for k in tot.index]
    ax2.barh(tot.index, tot.values, color=colors)
    ax2.set_xscale("log")
    ax2.set_xlabel("Toplam kayıt sayısı (log ölçek)")
    span = f"{lg.index.min():%Y-%m} – {lg.index.max():%Y-%m}"
    ax2.set_title(f"Hata (kırmızı) ve erken uyarı (turuncu) log tipleri, {span}")
    ax2.grid(alpha=0.3, axis="x")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path
