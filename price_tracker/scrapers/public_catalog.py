"""Public, partial catalogs. Never use absent rows as delisting evidence."""
import asyncio
import re
import time

import requests
from bs4 import BeautifulSoup

from price_tracker.scraper import BaseScraper


def package_size(label):
    if label == 'Single Cigar':
        return 1
    match = re.fullmatch(
        r'(?:(\d+) x )?(?:box|slide-lid box|packs?|tin|bundle|jar|case) of ([1-9]\d*)(?: AT)?',
        label, re.I,
    )
    if match:
        return int(match[1] or 1) * int(match[2])


def amount(value):
    if re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,4})?', value):
        number = float(value.replace(',', ''))
        if 0 < number < 10_000_000:
            return number


class PublicCatalog(BaseScraper):
    def __init__(self, source):
        super().__init__(source)
        self.catalog_complete = False
        self.rows_seen = 0

    async def scrape_catalog(self):
        return await asyncio.to_thread(self._collect)

    def _collect(self):
        seen = {}
        with requests.Session() as client:
            client.headers['User-Agent'] = 'CigarDomTabaka price check/1.0'
            for page in range(1, 31):
                if page > 1:
                    time.sleep(1)
                params = {self.page_key: page} if page > 1 else {}
                response = client.get(self.catalog_url, params=params, timeout=20, allow_redirects=False)
                if response.status_code != 200:
                    raise RuntimeError(f'{self.source_slug} page {page} HTTP {response.status_code}')
                doc = BeautifulSoup(response.content, 'html.parser')
                rows, more = self.parse_page(doc, page)
                for item in rows:
                    if item.url in seen and item != seen[item.url]:
                        raise ValueError(f'{self.source_slug} conflicting duplicate')
                    seen[item.url] = item
                if not more:
                    return list(seen.values())
        raise RuntimeError('Catalog exceeds page limit')
