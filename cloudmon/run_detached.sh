#!/usr/bin/env bash
# Pipeline + deneyleri oturumdan bağımsız, kaldığı yerden devam ederek çalıştırır.
# Her adım bitince results/run_logs/<adım>.done işareti yazılır; betik yeniden
# başlatılırsa tamamlanmış adımlar atlanır.
# Kullanım: setsid nohup bash run_detached.sh [bekle_pid] >/dev/null 2>&1 &
set -u
cd "$(dirname "$0")"
LOG=results/run_logs
mkdir -p "$LOG"
say() { echo "[$(date '+%F %T')] $*" >> "$LOG/runner.log"; }

WAIT_PID="${1:-}"
if [ -n "$WAIT_PID" ] && kill -0 "$WAIT_PID" 2>/dev/null; then
    say "Çalışan main.py (PID $WAIT_PID) bekleniyor"
    while kill -0 "$WAIT_PID" 2>/dev/null; do sleep 15; done
    # main.py başarıyla bittiyse son satırlarda çıktı dizinleri yazılır
    if [ -f "$WAIT_PID_LOG" ] && grep -q "Modeller   →" "$WAIT_PID_LOG" \
       && [ -f results/reports/capacity_summary.csv ]; then
        cp "$WAIT_PID_LOG" "$LOG/main.log"; touch "$LOG/main.done"
        say "main.py tamamlandı (mevcut çalıştırma)"
    else
        say "main.py tamamlanmadan sonlandı — yeniden çalıştırılacak"
    fi
fi

run_step() {  # $1 = ad, $2.. = komut
    local name=$1; shift
    if [ -f "$LOG/$name.done" ]; then say "$name zaten tamam, atlanıyor"; return 0; fi
    say "$name başladı"
    if "$@" > "$LOG/$name.log" 2>&1; then
        touch "$LOG/$name.done"; say "$name TAMAM"
    else
        say "$name HATA (bkz. $LOG/$name.log)"; return 1
    fi
}

run_step main venv/bin/python main.py || exit 1
for e in feature_selection_experiment ablation_experiment rolling_origin_experiment log_pipeline_validation k_model_grid_test; do
    run_step "$e" venv/bin/python "experiments/$e.py"
done
say "HEPSİ BİTTİ"
