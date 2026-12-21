"""Explicitly scrape and push the same verified observations."""
import argparse
import fcntl
import sys
import requests
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import push_prices, scrape


def scrape_and_push(source_slug, *, post=None):
    result = scrape.scrape_source(source_slug)
    if 'error' in result:
        return result
    scrape._write_scrape_status({source_slug: result})
    return push_prices.push_all(source_slug, post=post)[source_slug]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Scrape and push price observations')
    parser.add_argument('--source', '-s')
    args = parser.parse_args()
    with open(scrape.STATUS_FILE + '.lock', 'a') as lock, requests.Session() as session:
        fcntl.flock(lock, fcntl.LOCK_EX)
        scrape._begin_run()
        if not push_prices.API_KEY:
            sys.exit('PRICE_PUSH_API_KEY missing')
        if args.source:
            free = scrape._check_disk()
            if free is not None and free < scrape.MIN_FREE_GB:
                sys.exit('Insufficient disk space')
            result = scrape_and_push(args.source, post=session.post)
            print(result)
            sys.exit(1 if 'error' in result else 0)
        _, errors = scrape.scrape_all()
        results = push_prices.push_all(post=session.post)
        sys.exit(1 if errors or any('error' in r for r in results.values()) else 0)
