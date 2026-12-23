#!/usr/bin/env bash
# Run in the project root. All stages inherit the same locked file description.
set -eu
case "$1" in
    hourly) seconds=240; scrape=(--exclude lcdh_nyon); push=(-a --after-scrape) ;;
    nyon) seconds=900; scrape=(-s lcdh_nyon); push=(-s lcdh_nyon) ;;
    *) exit 2 ;;
esac
exec 9>>tools/.scrape_status.json.lock
flock -n 9 || { echo 'Price pipeline already running' >&2; exit 1; }
export PRICE_PIPELINE_LOCK=9 DJANGO_DEBUG=True
python=.venv/bin/python
collected=0
sent=0
cleaned=0
timeout -k 3 "$seconds" "$python" -u tools/scrape.py "${scrape[@]}" || collected=$?
# 3 means a manifest was published despite per-source failures. Never push
# after an interpreter/startup error, a timeout, or an unpublished manifest.
if (( collected == 0 || collected == 3 )); then
    timeout -k 3 120 "$python" -u tools/push_prices.py "${push[@]}" || sent=$?
fi
if [[ -f tools/cleanup_after_scrape.py ]]; then
    timeout -k 3 30 "$python" tools/cleanup_after_scrape.py --dry-run || cleaned=$?
fi
if (( collected || sent || cleaned )); then
    echo "Price pipeline $1 failed (scrape=$collected push=$sent cleanup=$cleaned)" >&2
    exit 1
fi
