"""Batch performance and correctness, with isolated HTTP acknowledgements."""
import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
import requests
from django.utils import timezone

from cigars.models import Cigar
from price_tracker.ingestion import ingest_items
from price_tracker.models import PriceSnapshot, PriceSource
from price_tracker.offers import exact_target, match_offer
from price_tracker.pricing import event_time, is_stale
from price_tracker.scraper import BaseScraper, ScrapedItem
from tools import push_prices

pytestmark = pytest.mark.django_db


@pytest.fixture
def source():
    return PriceSource.objects.create(name='Test', slug='fixture')


@pytest.fixture
def cigar():
    return Cigar.objects.create(brand='Cohiba', english_name='Robustos')


def offer(i, price=100, **raw):
    return ScrapedItem('Cohiba Robustos', url=f'https://example.org/{i}',
                       box_size=25, price=price, raw_data=raw)


@pytest.mark.parametrize('mode', ['push', 'scrape'])
def test_bulk_reads_writes_and_event_times(source, cigar, mode, django_assert_max_num_queries):
    at = timezone.now() - timedelta(minutes=5)

    def ingest(price, minute):
        return ingest_items(source, [offer(i, price) for i in range(40)], mode=mode,
                            observed_at=at + timedelta(minutes=minute), run_delisting=False)

    with django_assert_max_num_queries(13):
        first = ingest(100, 0)
    with django_assert_max_num_queries(9):
        second = ingest(100, 1)
    assert len(first.snapshot_ids) == first.created == second.skipped == second.cache_hits == 40
    assert first.snapshot_ids == second.snapshot_ids
    assert all(event_time(s) == at and s.scraped_at == at + timedelta(minutes=1)
               for s in source.snapshots.all())
    with django_assert_max_num_queries(13):
        third = ingest(101, 2)
    assert third.created == 40 and source.snapshots.count() == 80
    assert source.snapshots.filter(price=101, scraped_at=at + timedelta(minutes=2)).count() == 40


def test_refresh_before_conflicting_unnamed_package(source, cigar):
    at = timezone.now() - timedelta(minutes=5)
    for minute, package, price in [(0, 'SLB', 100), (1, 'Jar', 120)]:
        ingest_items(source, [offer(1, price, box_info=package)], mode='push',
                     observed_at=at + timedelta(minutes=minute))
    result = ingest_items(source, [offer(1, box_info='SLB'), offer(1, 120)], mode='push')
    assert result.errors == 1 and result.skipped == 1
    assert source.snapshots.count() == 2
    assert ingest_items(source, [offer(2, box_info=123)], mode='push').errors == 1


def test_canonical_url_preloads_match(source, cigar, monkeypatch):
    source.slug = 'lcdh_dl'
    item = offer(1)
    item.url = 'https://example.org/shop/14-cigars'
    ingest_items(source, [item], mode='push')
    item.url = 'https://example.org/en_US/shop/14-cigars?ref=123'
    monkeypatch.setattr(BaseScraper, 'match_cigar', lambda *_: pytest.fail('lost URL mapping'))
    retry = ingest_items(source, [item], mode='push')
    assert retry.cache_hits == retry.skipped == 1


def test_anomaly_groups_do_not_share_samples_or_clear_other_sizes(source, cigar):
    from price_tracker.anomaly import detect_and_mark_groups
    for size in [10, 25, None]:
        for price in [10, 10, 10, 10, 200] if size == 10 else [10, None]:
            source.snapshots.create(cigar=cigar, price_cny=price, box_size=size, is_anomalous=size != 10)
    groups = {(cigar.pk, 10), (cigar.pk, None)}
    assert detect_and_mark_groups(groups) == 1
    assert detect_and_mark_groups(groups) == 0
    marked = source.snapshots.filter(is_anomalous=True)
    assert marked.get(box_size=10).price_cny == 200
    assert not marked.filter(box_size=None).exists()
    assert marked.filter(box_size=25).count() == 2


@pytest.mark.parametrize('slug,title,brand,model,hint', [
    ('coh_china', 'Partagas Linea Maestra Rito', 'Partagás', 'Rito', 'Partagas'),
    ('cigarone', 'Partagás Linea Maestra - Maestro', 'Partagás', 'Maestro', 'Partagás'),
    ('lcdh_dl', 'Partagas Linea Maestra Origen', 'Partagás', 'Origen', 'Partagas'),
    ('vipcigars', 'Ramón Allones Ramon Allones Specially Selected SLB', 'Ramón Allones',
     'Allones Specially Selected', 'Ramón Allones'),
    ('hyhpuro', 'ROMEO Y JULIETA SHORT CHURCHILLS 10s', 'Romeo y Julieta', 'Short Churchills', 'ROMEO'),
    ('hyhpuro', 'MONTECRISTOS WIDE EDMUNDO 10s', 'Montecristo', 'Wide Edmundo', 'MONTECRISTOS'),
    ('hyhpuro', 'JOSE L.PIEDRA PETIT CAZADORES 5s', 'José L. Piedra', 'Petit Cazadores', 'JOSE'),
    ('hyhpuro', 'PUNCH PETIT CORONATIONS 25s', 'Punch', 'Petit Coronations', 'PUNCH'),
    ('hyhpuro', 'ROMEO Y JULIETA CEDROS DE LUXE NO. 2 25s', 'Romeo y Julieta', 'Cedros de Luxe No.2', 'ROMEO'),
])
def test_exact_variant_beats_bad_history_and_preserves_old_rows(source, slug, title, brand, model, hint):
    source.slug = slug
    source.save()
    old = Cigar.objects.create(brand=brand, english_name='Wrong')
    expected = Cigar.objects.create(brand=brand, english_name=model)
    item = offer(1, brand=hint)
    item.name = title
    wrong = source.snapshots.create(cigar=old, price=100, box_size=25, url=item.url,
                                    raw_data={'_match_name': title})
    source.last_scraped = wrong.scraped_at
    result = ingest_items(source, [item], mode='scrape')
    assert not result.errors and result.created == 1 and result.delisted == 0
    wrong.refresh_from_db()
    assert is_stale(wrong, timezone.now()) and wrong.cigar_id == old.pk and wrong.in_stock
    assert not is_stale(source.snapshots.get(cigar=expected), timezone.now())
    item.raw_data['brand'] = 'Cohiba'
    assert match_offer(source, item, Mock(), Mock()) is None
    assert exact_target(slug, title + ' Reserva 2019') is None


def test_timeout_resumes_only_confirmed_exact_payload(source, cigar, monkeypatch, tmp_path):
    path = tmp_path / 'status.json'
    monkeypatch.setattr(push_prices, 'STATUS_FILE', str(path))
    monkeypatch.setattr(push_prices, 'API_KEY', 'test')
    at = timezone.now()
    source.last_scraped = at
    source.save()
    PriceSnapshot.objects.bulk_create([
        PriceSnapshot(source=source, cigar=cigar, box_size=25, url=offer(i).url, price=100)
        for i in range(501)])
    source.snapshots.update(scraped_at=at)
    ids = list(source.snapshots.order_by('pk').values_list('pk', flat=True))
    from tools import scrape, scrape_and_push
    monkeypatch.setattr(scrape, 'STATUS_FILE', str(path))
    monkeypatch.setattr(scrape, 'scrape_source', lambda slug: dict(snapshot_ids=ids, observed_at=at.isoformat()))
    sizes = []

    def receive(url, *, json, **kwargs):
        n = len(json['items'])
        sizes.append(n)
        if len(sizes) == 2:
            raise requests.Timeout('lost response')
        response = Mock(status_code=200)
        response.json.return_value = dict(ok=True, received=n, matched=0 if len(sizes) == 3 else n,
                                          created=n, skipped=0, errors=0, source=source.slug)
        return response

    def send():
        return push_prices.push_all(post=receive)[source.slug]

    assert 'error' in scrape_and_push.scrape_and_push(source.slug, post=receive)
    assert len(json.loads(path.read_text())[source.slug]['acknowledged']) == 1
    assert 'error' in send()
    assert send()['matched'] == 501
    assert send()['skipped'] == 501
    assert sizes == [500, 1, 1, 1]
    source.snapshots.filter(pk=ids[0]).update(price=120)
    assert send()['created'] == 500
    assert sizes == [500, 1, 1, 1, 500]
    source.last_scraped = timezone.now()
    source.save()
    assert 'error' in send() and len(sizes) == 5


def test_numbered_tubos_survives_cleanup_and_old_manifests(source):
    from price_tracker.scrapers.hyhpuro import _clean_name
    title = 'BOLIVAR TUBOS No.2  25s 玻利瓦尔 2号铝管 25支/盒'
    source.slug = 'hyhpuro'
    target = Cigar.objects.create(brand='Bolívar', english_name='Bolívar Tubos No.2')
    assert _clean_name(title) == 'BOLIVAR TUBOS No.2 25s'
    item = offer(1, brand='BOLIVAR', title=title)
    item.name = 'BOLIVAR No.2 25s'
    result = ingest_items(source, [item], mode='push')
    assert result.created == 1 and source.snapshots.get().cigar_id == target.id


def test_legacy_tubos_does_not_generate_false_price_events(source, cigar):
    from price_tracker.views import PriceSnapshotViewSet

    source.slug = 'hyhpuro'
    source.save()
    raw = {'_match_name': 'BOLIVAR No.2 25s', 'title': 'BOLIVAR TUBOS No.2  25s 玻利瓦尔'}
    previous = source.snapshots.create(cigar=cigar, price=100, in_stock=False)
    source.snapshots.filter(pk=previous.pk).update(scraped_at=timezone.now() - timedelta(minutes=30))
    wrong = source.snapshots.create(cigar=cigar, price=200, in_stock=True, raw_data=raw)
    assert is_stale(wrong, timezone.now())
    assert PriceSnapshotViewSet().changes(None).data == {'price_changes': [], 'restocks': []}


def test_whitespace_package_does_not_match_missing_info(source, cigar):
    ingest_items(source, [offer(1)], mode='push')
    second = ingest_items(source, [offer(1, box_info=' ')], mode='push')
    assert second.created == 1 and source.snapshots.count() == 2
