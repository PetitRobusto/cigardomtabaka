"""Smoke-test a staged worker without collecting offers or writing to SQLite."""
import os
import sys
from importlib.metadata import version
from pathlib import Path

from packaging.requirements import Requirement


def check():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    for line in (root / 'requirements.txt').read_text().splitlines():
        if line.strip() and not line.startswith('#'):
            req = Requirement(line)
            if (not req.marker or req.marker.evaluate()) and version(req.name) not in req.specifier:
                raise RuntimeError(f'Incompatible dependency: {req.name}')

    from django.conf import settings
    if not settings.DEBUG or not (root / 'cigars_dev.db').samefile(settings.DATABASES['default']['NAME']):
        raise RuntimeError('Unexpected worker database')
    settings.DATABASES['default'].update(NAME=(root / 'cigars_dev.db').resolve().as_uri() + '?mode=ro',
                                         OPTIONS={'uri': True})
    from tools import scrape, push_prices
    from price_tracker.scrapers import list_scrapers
    from price_tracker.models import PriceSource, PriceSnapshot, ExchangeRate
    from cigars.models import Cigar
    from playwright.sync_api import sync_playwright
    from invisible_playwright import InvisiblePlaywright
    from curl_cffi import requests

    scrape._load_scraper_credentials()
    if not push_prices.API_KEY or not all(os.getenv(k) for k in (
            'COH_USERNAME', 'COH_PASSWORD', 'LCDH_DL_EMAIL', 'LCDH_DL_PW')):
        raise RuntimeError('Missing worker configuration')
    if not {'hyhpuro', 'lcdh_nyon'}.issubset(list_scrapers()):
        raise RuntimeError('Missing price sources')
    for model in (PriceSource, PriceSnapshot, Cigar, ExchangeRate):
        list(model.objects.values()[:1])
    print('Worker dependency, configuration and read-only model checks passed')


if __name__ == '__main__':
    check()
