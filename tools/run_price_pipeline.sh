#!/usr/bin/env bash
# Run in the project root. All stages inherit the same locked file description.
set -eu
python=.venv/bin/python
if [[ -f .price-release ]]; then
    cd -P .
    read -r PRICE_WORKER_SHA < .price-release
    [[ "$PRICE_WORKER_SHA" =~ ^[0-9a-f]{40}$ && "${PWD##*/}" == "$PRICE_WORKER_SHA" ]] || exit 2
else
    PRICE_WORKER_SHA=$(git rev-parse HEAD 2>/dev/null || echo unversioned)
    if [[ "$PRICE_WORKER_SHA" != unversioned ]] && ! git diff --quiet HEAD -- price_tracker tools; then
        PRICE_WORKER_SHA+=-dirty
    fi
fi
export PRICE_WORKER_SHA
echo "[price-worker] mode=$1 sha=$PRICE_WORKER_SHA" >&2
if [[ "$1" == nyon ]]; then
    # The scheduler allows 900 s. Only the short import and push share the hourly lock.
    umask 077
    work=$(mktemp -d)
    trap 'rm -f -- "$work/catalog.json"; rmdir -- "$work"' EXIT
    timeout -k 3 680 "$python" -u tools/collect_nyon.py --tracker --output "$work/catalog.json"
    set -- nyon-catalog "$work/catalog.json"
fi
case "$1" in
    hourly) seconds=240; scrape=(--exclude lcdh_nyon); push=(-a --after-scrape) ;;
    nyon-catalog) seconds=50; scrape=(-s lcdh_nyon --nyon-catalog "${2:?missing Nyon catalog}"); push=(-s lcdh_nyon) ;;
    *) exit 2 ;;
esac
exec 9>>tools/.scrape_status.json.lock
flock -n 9 || { echo 'Price pipeline already running' >&2; exit 1; }
export PRICE_PIPELINE_LOCK=9 DJANGO_DEBUG=True
read -r PRICE_PIPELINE_RUN_ID < /proc/sys/kernel/random/uuid
export PRICE_PIPELINE_RUN_ID
collected=0
sent=0
cleaned=0
timeout -k 3 "$seconds" "$python" -u tools/scrape.py "${scrape[@]}" || collected=$?
# A timeout may leave a partial manifest. The sender demands this exact run ID
# and only uploads sources already confirmed before collection stopped.
if (( collected == 0 || collected == 3 || collected == 124 || collected == 137 )); then
    timeout -k 3 120 "$python" -u tools/push_prices.py "${push[@]}" || sent=$?
fi
if [[ -f tools/cleanup_after_scrape.py ]]; then
    timeout -k 3 30 "$python" tools/cleanup_after_scrape.py --dry-run || cleaned=$?
fi
if (( collected || sent || cleaned )); then
    echo "Price pipeline $1 failed (scrape=$collected push=$sent cleanup=$cleaned)" >&2
    exit 1
fi
