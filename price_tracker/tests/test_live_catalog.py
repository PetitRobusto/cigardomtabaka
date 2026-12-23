from types import SimpleNamespace

import pytest
from django.utils import timezone

from cigars.models import Cigar
from price_tracker.ingestion import ingest_items
from price_tracker.match_cache import MatchCache
from price_tracker.matcher import match_cigar
from price_tracker.models import PriceSource
from price_tracker.scraper import ScrapedItem
from price_tracker.views import PriceSnapshotViewSet
from tools.push_prices import push_source

pytestmark = pytest.mark.django_db


@pytest.fixture
def source():
    return PriceSource.objects.create(name='VIP', slug='vipcigars')


def item(**raw):
    return ScrapedItem('Cohiba Robustos', box_size=25, price=99, raw_data=raw,
                       in_stock=not raw.get('delisted'), url='https://example.org/cohiba')


def archived(source):
    old = Cigar.objects.create(brand='Cohiba', english_name='ROBUSTOS')
    result = ingest_items(source, [item()], mode='scrape')
    old.deleted_at = timezone.now()
    old.save(update_fields=['deleted_at'])
    return old, result


def test_deleted_cache_hit_rematches_without_delisting_or_changing_history(source):
    old, result = archived(source)
    assert MatchCache.for_source(source).get(item()) is None
    assert match_cigar(item().name) is None
    assert match_cigar(item().name, catalog=[old]) is None
    run = dict(success=True, observed_at=result.observed_at.isoformat(),
               snapshot_ids=list(result.snapshot_ids.values()))
    assert 'Incomplete' in push_source(source.slug, run)['error']
    live = Cigar.objects.create(brand='Cohiba', english_name='Robustos')
    assert ingest_items(source, [item(delisted=True)], mode='push').errors == 1
    result = ingest_items(source, [item()], mode='scrape')
    assert result.created == 1 and result.cache_hits == result.delisted == 0
    latest = source.snapshots.get(cigar=live)
    assert latest.in_stock
    wrong = item(delisted=True, last_seen=run['observed_at'])
    assert ingest_items(source, [wrong], mode='push').errors == 1
    valid = item(delisted=True, last_seen=latest.scraped_at.isoformat(), delisted_at=timezone.now().isoformat())
    source.snapshots.filter(cigar=old).update(scraped_at=latest.scraped_at)
    assert ingest_items(source, [valid], mode='push').errors == 1
    source.snapshots.filter(cigar=old).update(scraped_at=run['observed_at'])
    assert ingest_items(source, [valid], mode='push').created == 1
    assert ingest_items(source, [valid], mode='push').skipped == 1
    assert source.snapshots.get(cigar=old).in_stock
    assert MatchCache.for_source(source).get(item()) is None  # ambiguous URL


def test_deleted_quotes_only_remain_as_history_points(source):
    old, _ = archived(source)
    view = PriceSnapshotViewSet()
    request = SimpleNamespace(query_params={'cigar_id': old.pk})
    assert view.latest(request).data == []
    assert view.list_aggregated(request).data == []
    variant, = view.history(request).data['variants']
    assert variant['stale'] and variant['current_price'] is None and variant['in_stock'] is None
    assert variant['points'][0]['price'] == 99 and variant['points'][0]['in_stock']


@pytest.mark.parametrize('title,brand,model,status', [
    ('Romeo y Julieta No.2 Tubos', 'Romeo y Julieta', 'Romeo No.2', 'Current'),
    ('H. Upmann H.Upmann Coronas Major', 'H. Upmann', 'Coronas Major', 'Discontinued'),
])
def test_exact_alias_requires_live_model(source, title, brand, model, status):
    fields = dict(brand=brand, english_name=model, status=status)
    Cigar.objects.create(**fields, release_name='Legacy', deleted_at=timezone.now())
    offer = item(brand=brand)
    offer.name = title
    assert ingest_items(source, [offer], mode='push').unmatched
    live = Cigar.objects.create(**fields)
    assert ingest_items(source, [offer], mode='push').created == 1
    assert source.snapshots.get().cigar_id == live.pk


def test_aged_jar_is_not_a_regular_box(source):
    Cigar.objects.create(brand='Romeo y Julieta', english_name='Short Churchills')
    offer = item()
    offer.name = 'Romeo y Julieta Short Churchills Sevilla Jar'
    offer.box_size = 19
    assert ingest_items(source, [offer], mode='scrape').skipped == 1
    assert not source.snapshots.exists()


def test_archived_url_cannot_fuzzy_match_a_different_release(source):
    archived(source)
    Cigar.objects.create(brand='Cohiba', english_name='Robustos Supremos')
    assert ingest_items(source, [item()], mode='push').unmatched
    assert source.snapshots.count() == 1


@pytest.mark.parametrize('field', ['release_type', 'release_name'])
def test_archived_url_cannot_move_to_same_name_different_edition(source, field):
    old, _ = archived(source)
    setattr(old, field, 'Humidor A')
    old.save(update_fields=[field])
    Cigar.objects.create(brand='Cohiba', english_name=old.english_name, **{field: 'Humidor B'})
    assert ingest_items(source, [item()], mode='push').unmatched
    assert source.snapshots.count() == 1
