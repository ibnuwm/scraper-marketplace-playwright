#!/bin/bash
# -----------------------------------------------------------------------------
# Zombie/Cleanup script - run via cron every 5 minutes to prevent leaks.
#
# Install:
#   chmod +x deploy/cleanup_cron.sh
#   sudo crontab -e
#   Tambahkan line: */5 * * * * /opt/scraper-service/deploy/cleanup_cron.sh
# -----------------------------------------------------------------------------
set -e

LOG_FILE="/var/log/scraper-cleanup.log"
SERVICE_NAME="scraper"
MAX_CHROMIUM_AGE_SEC=600   # Kill chromium processes older than 10 min (zombie detection)
MAX_MEMORY_PCT=90          # Restart service if RAM > 90%

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Running cleanup..." >> "$LOG_FILE"

# 1. Kill orphan Chromium processes that are not children of our uvicorn service
#    (these are leaked zombies from crashes)
ZOMBIES=$(pgrep -f "chrome\|chromium\|chromium-browser\|headless_shell" 2>/dev/null || true)
if [ -n "$ZOMBIES" ]; then
    for pid in $ZOMBIES; do
        # Check age of process
        if [ -d "/proc/$pid" ]; then
            age=$(( $(date +%s) - $(stat -c %Y /proc/$pid 2>/dev/null || echo 0) ))
            # Check if parent is init (1) or systemd (orphaned)
            ppid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
            if [ "$ppid" = "1" ] || [ "$age" -gt "$MAX_CHROMIUM_AGE_SEC" ]; then
                echo "  Killing zombie chromium pid=$pid age=${age}s ppid=$ppid" >> "$LOG_FILE"
                kill -9 "$pid" 2>/dev/null || true
            fi
        fi
    done
fi

# 2. Delete old log screenshots (>7 days)
find /opt/scraper-service/logs -name "captcha_*.png" -mtime +7 -delete 2>/dev/null || true
# Rotate/trim log file if >100MB
if [ -f /opt/scraper-service/logs/scraper.log ]; then
    size=$(stat -c%s /opt/scraper-service/logs/scraper.log 2>/dev/null || echo 0)
    if [ "$size" -gt 104857600 ]; then
        mv /opt/scraper-service/logs/scraper.log /opt/scraper-service/logs/scraper.log.1
        echo "  Rotated scraper.log (was ${size} bytes)" >> "$LOG_FILE"
    fi
fi

# 3. Memory watchdog - restart if system memory is critically high
MEM_TOTAL=$(free | awk '/^Mem:/ {print $2}')
MEM_AVAIL=$(free | awk '/^Mem:/ {print $7}')
MEM_USED_PCT=$(( (MEM_TOTAL - MEM_AVAIL) * 100 / MEM_TOTAL ))
if [ "$MEM_USED_PCT" -gt "$MAX_MEMORY_PCT" ]; then
    echo "  WARNING: Memory ${MEM_USED_PCT}% > ${MAX_MEMORY_PCT}%, restarting $SERVICE_NAME" >> "$LOG_FILE"
    systemctl restart "$SERVICE_NAME" || true
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Cleanup done (mem=${MEM_USED_PCT}%)" >> "$LOG_FILE"
