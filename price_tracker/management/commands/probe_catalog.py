"""Read public catalog evidence without ingestion, push or source configuration."""
import asyncio
import json
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from price_tracker.scrapers import get_scraper


class Command(BaseCommand):
    help = '只读试采公开报价，不写入快照或推送'

    def add_arguments(self, parser):
        parser.add_argument('source', choices=['online_cigars', 'egm', 'lcdh_nyon'])
        parser.add_argument('--catalog', type=Path, help='尼翁分类页导出的 JSON，仅离线核对')

    def handle(self, source, **options):
        path = options['catalog']
        if source == 'lcdh_nyon':
            if not path:
                raise CommandError('尼翁试采需要 --catalog 指定 JSON')
            self.preview_nyon(path)
            return
        if path:
            raise CommandError('--catalog 仅用于 lcdh_nyon')
        scraper = get_scraper(source)(None)
        items = asyncio.run(scraper.scrape_catalog())
        if not items:
            raise CommandError('没有可验证的报价')
        self.stdout.write(f'{source} 读取 {scraper.rows_seen} 行，解析 {len(items)} 条，'
                          f'其中可加入购物车 {sum(i.in_stock for i in items)} 条')
        for item in items:
            self.stdout.write(f'{item.name}\t{item.box_size}\t{item.currency} {item.price}\t'
                              f'{item.in_stock}\t{item.url}')

    def preview_nyon(self, path):
        from price_tracker.models import PriceSource
        from price_tracker.nyon_catalog import preview_export

        source = PriceSource.objects.filter(slug='lcdh_nyon').first()
        if not source:
            raise CommandError('未配置 lcdh_nyon 来源')
        try:
            rows = json.loads(Path(path).read_text(encoding='utf-8'))
            if isinstance(rows, dict):
                rows = rows.get('rows')
            offers, excluded = preview_export(source, rows)
        except (OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc
        matched = [i for i, c, _ in offers if c]
        counts = Counter(reason for _, _, reason in offers)
        self.stdout.write(f'lcdh_nyon 只读核对 {len(rows)} 条，解析 {len(offers)} 条，'
                          f'通过 {len(matched)} 条，其中有货 {sum(i.in_stock for i in matched)} 条，'
                          f'待复核 {len(offers) - len(matched)} 条，排除 {dict(excluded)}，分类 {dict(counts)}')
        for item, cigar, label in offers:
            target = f'{cigar.pk} {cigar.brand} {cigar.english_name}' if cigar else ''
            edition = ' / '.join(filter(None, [cigar.status, cigar.release_type, cigar.release_name])) if cigar else ''
            self.stdout.write(f"{item.raw_data['title_original']}\t{item.box_size}\tCHF {item.price}\t"
                              f"{item.original_price or ''}\t{item.in_stock}\t{label}\t"
                              f"{target}\t{edition}\t{item.url}")
