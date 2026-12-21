"""Read public catalog evidence without ingestion, push or source configuration."""
import asyncio

from django.core.management.base import BaseCommand, CommandError

from price_tracker.scrapers import get_scraper


class Command(BaseCommand):
    help = '只读试采公开报价，不写入快照或推送'

    def add_arguments(self, parser):
        parser.add_argument('source', choices=['online_cigars', 'egm'])

    def handle(self, source, **options):
        scraper = get_scraper(source)(None)
        items = asyncio.run(scraper.scrape_catalog())
        if not items:
            raise CommandError('没有可验证的报价')
        self.stdout.write(f'{source} 读取 {scraper.rows_seen} 行，解析 {len(items)} 条，'
                          f'其中可加入购物车 {sum(i.in_stock for i in items)} 条')
        for item in items:
            self.stdout.write(f'{item.name}\t{item.box_size}\t{item.currency} {item.price}\t'
                              f'{item.in_stock}\t{item.url}')
