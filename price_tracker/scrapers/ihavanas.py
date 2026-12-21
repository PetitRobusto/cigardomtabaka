"""No verified public product feed is available for iHavanas."""
from price_tracker.scraper import BaseScraper
from price_tracker.scrapers import register_scraper


@register_scraper('ihavanas')
class IhavanasScraper(BaseScraper):
    async def scrape_catalog(self):
        self.catalog_complete = False
        raise RuntimeError('iHavanas 公开页核验返回 403，暂无已验证的采集入口')
