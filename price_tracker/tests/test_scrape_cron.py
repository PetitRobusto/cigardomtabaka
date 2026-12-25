"""Tests for the cron scrape helper."""

from tools.scrape import _is_stale_nyon_target


def test_stale_nyon_target_matches_nyon_pages():
    target = {
        'type': 'page',
        'title': 'La Casa Del Habano Nyon',
        'url': 'https://la-casa-del-habano-nyon.com/en/',
    }

    assert _is_stale_nyon_target(target) is True


def test_stale_nyon_target_matches_429_pages():
    target = {
        'type': 'page',
        'title': '429 Too Many Requests',
        'url': 'https://la-casa-del-habano-nyon.com/en/product-category/cigares-cubains/h-upmann/?currency=CHF',
    }

    assert _is_stale_nyon_target(target) is True


def test_stale_nyon_target_ignores_non_nyon_pages():
    target = {
        'type': 'page',
        'title': 'COH China',
        'url': 'https://www.cohcigars.com/',
    }

    assert _is_stale_nyon_target(target) is False


def test_stale_nyon_target_ignores_about_blank():
    target = {
        'type': 'page',
        'title': 'about:blank',
        'url': 'about:blank',
    }

    assert _is_stale_nyon_target(target) is False


def test_scrape_all_cleans_nyon_tabs_before_scraping(tmp_path, monkeypatch):
    import tools.scrape as scrape

    calls = []
    monkeypatch.setattr(scrape, 'STATUS_FILE', str(tmp_path / 'status.json'))

    class SourceQuery:
        def exclude(self, **kwargs):
            return self

        def __iter__(self):
            return iter([type('Source', (), {'slug': 'lcdh_nyon'})()])

    monkeypatch.setattr(scrape.PriceSource.objects, 'filter', lambda **kwargs: SourceQuery())
    monkeypatch.setattr(scrape, '_check_disk', lambda: 8)
    monkeypatch.setattr(scrape, '_cleanup_stale_nyon_tabs', lambda: calls.append('cleanup') or 2)
    monkeypatch.setattr(scrape, 'scrape_source', lambda slug: calls.append(f'scrape:{slug}') or {'created': 0, 'matched': 1, 'skipped': 1})

    results, errors = scrape.scrape_all()

    assert calls == ['cleanup', 'scrape:lcdh_nyon']
    assert results['lcdh_nyon']['matched'] == 1
    assert errors == 0


def test_scrape_all_excludes_requested_source(tmp_path, monkeypatch):
    import tools.scrape as scrape

    calls = []
    monkeypatch.setattr(scrape, 'STATUS_FILE', str(tmp_path / 'status.json'))

    class SourceQuery:
        def exclude(self, **kwargs):
            return self

        def __iter__(self):
            return iter([
                type('Source', (), {'slug': 'lcdh_nyon'})(),
                type('Source', (), {'slug': 'cigarone'})(),
            ])

    monkeypatch.setattr(scrape.PriceSource.objects, 'filter', lambda **kwargs: SourceQuery())
    monkeypatch.setattr(scrape, '_check_disk', lambda: 8)
    monkeypatch.setattr(scrape, '_cleanup_stale_nyon_tabs', lambda: calls.append('cleanup'))
    monkeypatch.setattr(scrape, 'scrape_source', lambda slug: calls.append(f'scrape:{slug}') or {'created': 0, 'matched': 1, 'skipped': 1})

    results, errors = scrape.scrape_all(exclude_sources={'lcdh_nyon'})

    assert calls == ['scrape:cigarone']
    assert 'lcdh_nyon' not in results
    assert results['cigarone']['matched'] == 1
    assert errors == 0


def test_write_scrape_status_records_single_source(tmp_path, monkeypatch):
    import json
    import tools.scrape as scrape

    status_file = tmp_path / 'status.json'
    monkeypatch.setattr(scrape, 'STATUS_FILE', str(status_file))

    scrape._write_scrape_status({
        'lcdh_nyon': {'created': 0, 'matched': 322, 'skipped': 336,
                      'observed_at': '2026-12-21T10:00:00Z', 'snapshot_ids': list(range(1, 323))},
        'legacy': {'created': 1, 'matched': 1},
    })

    status = json.loads(status_file.read_text())
    assert status['legacy']['success'] is False
    assert status['lcdh_nyon']['success'] is True
    assert status['lcdh_nyon']['matched'] == 322
    assert status['lcdh_nyon']['skipped'] == 336


def test_blocked_nyon_is_not_immediately_retried(monkeypatch):
    from tools import scrape

    def blocked(slug):
        return {'error': 'Nyon blocked (status=403)'}

    monkeypatch.setattr(scrape, 'run_scrape_sync', blocked)
    monkeypatch.setattr(scrape.time, 'sleep', lambda delay: raise_retry())
    assert '403' in scrape.scrape_source('lcdh_nyon')['error']


def raise_retry():
    raise AssertionError('blocked Nyon should wait for next scheduled run')


def test_pipeline_lock_and_exit_status(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    (tmp_path / 'tools').mkdir()
    (tmp_path / '.venv/bin').mkdir(parents=True)
    (tmp_path / '.venv/bin/python').symlink_to(sys.executable)
    script = """
import sys, os, fcntl
from tools.price_lock import run_lock
with run_lock('tools/.scrape_status.json'):
    with open('tools/.scrape_status.json.lock', 'a') as other:
        try:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            raise AssertionError('unlocked stage')
    print(' '.join(sys.argv))
sys.exit(int(os.environ.get(sys.argv[0], '0')))
"""
    for stage in ('scrape', 'push_prices', 'cleanup_after_scrape'):
        (tmp_path / 'tools' / (stage + '.py')).write_text(script)

    def run(mode, collect=0, push=0, clean=0, path=None):
        env = dict(os.environ, PYTHONPATH=str(root))
        env.update({'tools/scrape.py': str(collect), 'tools/push_prices.py': str(push),
                    'tools/cleanup_after_scrape.py': str(clean)})
        return subprocess.run(['bash', root / 'tools/run_price_pipeline.sh', mode, *([path] if path else [])],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=8)

    result = run('hourly')
    assert result.returncode == 0, result.stderr
    assert '[price-worker] mode=hourly sha=' in result.stderr
    assert result.stdout.splitlines()[:2] == ['tools/scrape.py --exclude lcdh_nyon',
                                             'tools/push_prices.py -a --after-scrape']
    (tmp_path / 'tools/collect_nyon.py').write_text(
        "import sys; print(' '.join(sys.argv)); assert '--tracker' in sys.argv")
    scheduled = run('nyon')
    assert scheduled.returncode == 0, scheduled.stderr
    assert 'tools/collect_nyon.py --tracker --output' in scheduled.stdout
    assert 'tools/scrape.py -s lcdh_nyon --nyon-catalog' in scheduled.stdout
    assert 'tools/push_prices.py -s lcdh_nyon' in scheduled.stdout
    (tmp_path / 'tools/collect_nyon.py').write_text("import sys; sys.exit(1)")
    blocked = run('nyon')
    assert blocked.returncode != 0 and 'push_prices.py' not in blocked.stdout
    assert 'tools/scrape.py' not in blocked.stdout
    assert run('nyon-catalog').returncode != 0
    catalog = run('nyon-catalog', path='catalog.json')
    assert catalog.returncode == 0
    assert catalog.stdout.splitlines()[:2] == ['tools/scrape.py -s lcdh_nyon --nyon-catalog catalog.json',
                                               'tools/push_prices.py -s lcdh_nyon']
    partial = run('hourly', collect=3)
    assert partial.returncode == 1 and 'push_prices.py' in partial.stdout
    failed = run('hourly', collect=1)
    assert failed.returncode == 1 and 'push_prices.py' not in failed.stdout
    assert 'cleanup_after_scrape.py' in failed.stdout
    for code in (124, 137):
        timed_out = run('hourly', collect=code)
        assert timed_out.returncode == 1 and 'push_prices.py' in timed_out.stdout
    assert run('hourly', push=1).returncode == 1
    assert run('hourly', clean=1).returncode == 1


def test_pinned_worker_runs_through_symlink_and_rejects_wrong_marker(tmp_path):
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / 'tools/run_price_pipeline.sh'
    sha = 'a' * 40
    release = tmp_path / sha
    release.mkdir()
    current = tmp_path / 'current'
    current.symlink_to(release)
    marker = release / '.price-release'
    for expected in (sha, 'b' * 40):
        marker.write_text(expected + '\n')
        result = subprocess.run(['bash', '-c', 'cd "$1" && bash "$2" invalid', '_', current, script],
                                text=True, capture_output=True, check=False)
        assert result.returncode == 2
        assert (f'sha={sha}' in result.stderr) == (expected == sha)


def test_price_worker_check_compares_real_files(tmp_path, monkeypatch):
    from deploy import check_price_workers as check

    sha = 'a' * 40
    release = tmp_path / sha
    (release / 'tools').mkdir(parents=True)
    (release / 'cigars_dev.db').touch()
    (release / 'tools/.scrape_status.json.lock').touch()
    (release / '.venv/bin').mkdir(parents=True)
    (release / '.venv/bin/python').touch()
    (release / '.price-release').write_text(sha + '\n')
    (tmp_path / 'current').symlink_to(release)
    for mode in check.MODES:
        (tmp_path / f'price-pipeline-{mode}.sh').write_text(
            f'#!/usr/bin/env bash\nset -eu\ncd -P {tmp_path}/current\nexec /bin/bash tools/run_price_pipeline.sh {mode}\n')
    monkeypatch.setattr(check, 'expected_files', lambda sha: {'tools/collect_nyon.py': b'expected'})
    monkeypatch.setattr(check, 'distributions', lambda path: [type('Package', (), dict(name='playwright', version='1'))])
    (release / 'tools/collect_nyon.py').write_bytes(b'expected')
    assert not check.check_workers(sha, tmp_path, require_pinned=True)
    (release / 'tools/collect_nyon.py').write_bytes(b'old')
    assert len(check.check_workers(sha, tmp_path, require_pinned=True)) == 2
    (release / 'tools/collect_nyon.py').write_bytes(b'expected')
    (release / '.price-release').unlink()
    assert len(check.check_workers(sha, tmp_path, require_pinned=True)) == 2


def test_completed_source_survives_peer_timeout_and_prior_run_is_rejected(tmp_path, monkeypatch):
    import concurrent.futures
    from types import SimpleNamespace

    import pytest
    from tools import push_prices, scrape

    class Query:
        def exclude(self, **kwargs):
            return self

        def __iter__(self):
            return iter([SimpleNamespace(slug=s) for s in ('first', 'second')])

    for module in (scrape, push_prices):
        monkeypatch.setattr(module, 'STATUS_FILE', str(tmp_path / 'status.json'))
    monkeypatch.setattr(scrape.PriceSource.objects, 'filter', lambda **kwargs: Query())
    monkeypatch.setattr(scrape, '_check_disk', lambda: 8)
    monkeypatch.setattr(scrape, 'scrape_source', lambda slug: dict(snapshot_ids=[12], observed_at='now'))
    monkeypatch.setenv('PRICE_PIPELINE_RUN_ID', 'this-run')
    monkeypatch.setenv('PRICE_WORKER_SHA', 'a' * 40)

    def terminate_after_one(futures):
        yield next(iter(futures))
        raise TimeoutError

    monkeypatch.setattr(concurrent.futures, 'as_completed', terminate_after_one)
    with pytest.raises(TimeoutError):
        scrape.scrape_all()
    status = push_prices.load_status()
    assert status['first']['success'] and status['first']['snapshot_ids'] == [12]
    assert not status['second']['success']
    assert status['first']['worker_sha'] == 'a' * 40
    monkeypatch.setenv('PRICE_PIPELINE_RUN_ID', 'next-run')
    with pytest.raises(ValueError, match='does not belong'):
        push_prices.load_status()
