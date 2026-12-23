#!/bin/bash
# ============================================
# PlugMem 写入健康 watchdog
# 由 launchd 每 30 分钟触发
# 检测：进程存活 + 数据目录最近写入时间
# 超过 6 小时无写入 → 写告警日志（供健康巡检上报）
# 2026-12-23：状态额外落盘 ~/.coremem/logs/plugmem-watchdog.json，
#             由 memory_health.py::probe_watchdog 读取接入看板
#             （此前只写 /tmp 日志，没人读）。
# ============================================
LOG="$HOME/.coremem/logs/plugmem-watchdog.log"
STATE="$HOME/.coremem/logs/plugmem-watchdog.json"
DATA="$HOME/.coremem/data"
THRESHOLD_SECONDS=21600  # 6h
mkdir -p "$(dirname "$LOG")"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG"; }

# emit_state <status> <age_seconds|""> <detail>
# 状态值：ok / stale / no_process / no_data / no_recent_files / error
emit_state() {
    local age="${2:-}"
    [ -z "$age" ] && age="null"
    printf '{"ts": "%s", "status": "%s", "age_seconds": %s, "detail": "%s"}\n' \
        "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$1" "$age" "$3" > "$STATE.tmp" \
        && mv "$STATE.tmp" "$STATE"
}

# 1. 进程检查
# 兼容两种入口：venv/bin/uvicorn ...（cmdline 里 plugmem 在前或在后）与
# python3 -m uvicorn plugmem.api.app:app（P1-7 加固后，plugmem 在 uvicorn 之后）。
if ! pgrep -f "uvicorn.*plugmem|plugmem.*uvicorn" > /dev/null 2>&1; then
    log "❌ PlugMem 进程未运行"
    emit_state no_process "" "PlugMem 进程未运行（uvicorn/plugmem 不在进程表）"
    exit 1
fi

# 2. 数据写入检查
# -L：$DATA 可能是符号链接（历史上 ~/.plugmem/ops/plugmem -> service -> data），
#     不跟随的话 find 只看到链接本身 → 误报「无近期文件」。
if [ -d "$DATA" ]; then
    # 最近写入时间（unix 秒）
    LAST=$(find -L "$DATA" -type f \( -name "*.json" -o -name "*.jsonl" -o -name "*.bin" -o -name "*.pickle" \) \
        -not -path "*/chroma/*" -newermt "-30 days" -exec stat -f "%m" {} \; 2>/dev/null | sort -rn | head -1)
    if [ -z "$LAST" ]; then
        log "⚠️ 数据目录无近期文件（30 天内无 json/jsonl/bin/pickle）"
        emit_state no_recent_files "" "数据目录 30 天内无近期文件：$DATA"
        exit 1
    fi
    NOW=$(date +%s)
    AGE=$(( NOW - LAST ))
    if [ "$AGE" -gt "$THRESHOLD_SECONDS" ]; then
        HOURS=$(( AGE / 3600 ))
        log "🔴 PlugMem 停写告警：最近写入 ${HOURS}h 前（超过阈值 6h）"
        emit_state stale "$AGE" "PlugMem 停写告警：最近写入 ${HOURS}h 前（超过阈值 6h）"
    else
        MIN=$(( AGE / 60 ))
        log "✅ PlugMem 正常（${MIN} 分钟前有写入）"
        emit_state ok "$AGE" "PlugMem 正常（${MIN} 分钟前有写入）"
    fi
else
    log "❌ 数据目录不存在: $DATA"
    emit_state no_data "" "数据目录不存在: $DATA"
    exit 1
fi

# 3. 日志轮转（500 行）
tail -500 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
