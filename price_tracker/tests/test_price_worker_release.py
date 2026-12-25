from unittest.mock import Mock

import pytest

from deploy import sync_price_workers as worker


SHA = 'a' * 40
NEXT = 'b' * 40
RECEIPT = (SHA, 52, 2)


def runs():
    common = dict(head_sha=SHA, head_branch='main', head_repository={'full_name': worker.REPO},
                  conclusion='success', status='completed')
    return [dict(common, id=50, path='.github/workflows/ci.yml', event='push'),
            dict(common, id=52, run_attempt=2, path='.github/workflows/deploy.yml', event='workflow_run')]


@pytest.mark.parametrize('idx,change', [
    (0, dict(head_sha=NEXT)), (0, dict(event='pull_request')), (0, dict(conclusion='failure')),
    (1, dict(status='in_progress')), (1, dict(conclusion='skipped')), (1, dict(id=53)),
    (1, dict(run_attempt=1)), (1, dict(head_repository={'full_name': 'someone/fork'})),
    (1, dict(head_branch='other')), (1, dict(path='.github/workflows/other.yml')),
])
def test_release_needs_exact_ci_and_deploy_attempt(idx, change):
    data = runs()
    worker.verify_runs(RECEIPT, data)
    data[idx].update(change)
    with pytest.raises(RuntimeError):
        worker.verify_runs(RECEIPT, data)


def test_deploy_receipt_must_match_head():
    assert worker.parse_receipt(f'{SHA}\n{SHA} 52 2') == RECEIPT
    for invalid in (f'{NEXT}\n{SHA} 52 2', 'invalid invalid 52 2', SHA):
        with pytest.raises(ValueError):
            worker.parse_receipt(invalid)


def fake_stage(path, sha):
    (path / '.price-release').write_text(sha + '\n')


@pytest.mark.parametrize('failure', ['CI', 'preflight', 'race', 'ancestry', None])
def test_only_activate_after_verification(tmp_path, monkeypatch, failure):
    remote = Mock(return_value=RECEIPT)
    verify = Mock()
    monkeypatch.setattr(worker, 'production', remote)
    monkeypatch.setattr(worker, 'verify_release', verify)
    monkeypatch.setattr(worker, 'stage', fake_stage)
    monkeypatch.setattr(worker, 'output', Mock())
    with pytest.raises(RuntimeError, match='explicit'):
        worker.sync(tmp_path)
    with pytest.raises(RuntimeError, match='Unexpected'):
        worker.sync(tmp_path, NEXT)
    worker.sync(tmp_path, SHA)
    worker.sync(tmp_path)
    verify.assert_called_once_with(RECEIPT)
    current = tmp_path / 'current'
    assert current.resolve() == tmp_path / SHA
    remote.return_value = (NEXT, 70, 1)
    if failure == 'CI':
        verify.side_effect = RuntimeError('CI')
    if failure == 'preflight':
        monkeypatch.setattr(worker, 'stage', Mock(side_effect=RuntimeError('preflight')))
    if failure == 'race':
        remote.side_effect = [remote.return_value, RECEIPT]
    if failure == 'ancestry':
        worker.output.side_effect = RuntimeError('ancestry')
    if failure:
        with pytest.raises(RuntimeError):
            worker.sync(tmp_path)
        assert current.resolve() == tmp_path / SHA
        assert not (tmp_path / NEXT).exists()
    else:
        worker.sync(tmp_path)
        assert current.resolve() == tmp_path / NEXT
    assert (tmp_path / SHA / '.price-release').read_text() == SHA + '\n'


def test_release_credentials_preserve_owner_checks(tmp_path, monkeypatch):
    from tools import scrape

    cfg = tmp_path / '.runtime-tools'
    cfg.mkdir()
    (tmp_path / '.price-release').write_text(SHA + '\n')
    monkeypatch.setattr(scrape, '__file__', str(tmp_path / 'tools/scrape.py'))
    with pytest.raises(FileNotFoundError):
        scrape._load_scraper_credentials()
    private = cfg / '.price_tracker.env'
    private.write_text('COH_USERNAME=fixture')
    private.chmod(0o644)
    with pytest.raises(PermissionError):
        scrape._load_scraper_credentials()
    private.chmod(0o600)
    monkeypatch.delenv('COH_USERNAME', raising=False)
    monkeypatch.setenv('COH_USERNAME', 'override')
    scrape._load_scraper_credentials()
    assert scrape.os.environ['COH_USERNAME'] == 'override'


def test_failed_link_swap_does_not_block_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, 'production', lambda: RECEIPT)
    monkeypatch.setattr(worker, 'verify_release', Mock())
    monkeypatch.setattr(worker, 'stage', fake_stage)
    with monkeypatch.context() as patch:
        patch.setattr(worker.Path, 'replace', Mock(side_effect=OSError('failed swap')))
        with pytest.raises(OSError):
            worker.sync(tmp_path, SHA)
    assert not (tmp_path / SHA).exists()
    worker.sync(tmp_path, SHA)
    assert (tmp_path / 'current').resolve() == tmp_path / SHA
