"""Promote a successfully deployed main commit on the local price collection host."""
import argparse
import fcntl
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

PROJECT = Path.home() / 'moscow_cigar'
ROOT = Path.home() / '.local/share/cdt-price'
REPO = 'PetitRobusto/cigardomtabaka'
VPS = 'jason@103.110.65.50'
FILES = ('manage.py', 'requirements.txt', 'deploy', 'tools', 'price_tracker', 'cigars', 'accounting',
         'storefront', 'privnote', 'cigardomtabaka_backend', 'internal_notifications', 'templates', 'static')


def output(*args):
    return subprocess.check_output(args, cwd=PROJECT, text=True, timeout=45).strip()


def production():
    result = output('ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=yes',
                    VPS, 'cd /opt/cigardomtabaka && git diff --quiet HEAD && git rev-parse HEAD && cat .git/price-worker-release')
    return parse_receipt(result)


def parse_receipt(result):
    head, sha, run_id, attempt = result.split()
    if head != sha or not re.fullmatch('[0-9a-f]{40}', sha) or not run_id.isdecimal() or not attempt.isdecimal():
        raise ValueError('Invalid or incomplete production release')
    return sha, int(run_id), int(attempt)


def verify_runs(receipt, runs):
    sha, run_id, attempt = receipt
    for path, event in (('ci.yml', 'push'), ('deploy.yml', 'workflow_run')):
        matches = [r for r in runs if r.get('path') == f'.github/workflows/{path}' and r.get('event') == event
                   and r.get('head_sha') == sha and r.get('head_branch') == 'main'
                   and (r.get('head_repository') or {}).get('full_name') == REPO]
        if event == 'workflow_run':
            matches = [r for r in matches if r['id'] == run_id and r.get('run_attempt') == attempt]
        latest = max(matches, key=lambda r: r['id'], default={})
        if latest.get('status') != 'completed' or latest.get('conclusion') != 'success':
            raise RuntimeError(f'{path} not confirmed for {sha}')


def verify_release(receipt):
    sha = receipt[0]
    url = f'https://api.github.com/repos/{REPO}/actions/runs?head_sha={sha}&per_page=50'
    with urllib.request.urlopen(url, timeout=15) as response:
        verify_runs(receipt, json.load(response)['workflow_runs'])
    # Do not change the checked-out branch, index, FETCH_HEAD, or any local refs.
    remote = f'git@github.com:{REPO}.git'
    output('git', 'fetch', '--no-write-fetch-head', '--no-tags', '--refmap=', remote, 'refs/heads/main')
    if output('git', 'ls-remote', '--exit-code', remote, 'refs/heads/main').split()[0] != sha:
        raise RuntimeError('main moved during deployment')


def preflight(path):
    env = dict(os.environ, DJANGO_DEBUG='True', PYTHONDONTWRITEBYTECODE='1',
               DJANGO_SETTINGS_MODULE='cigardomtabaka_backend.settings', TELEGRAM_BOT_TOKEN='',
               TELEGRAM_NOTIFICATIONS_ENABLED='false', TELEGRAM_COMMANDS_ENABLED='false')
    subprocess.run(['bash', '-n', 'tools/run_price_pipeline.sh'], cwd=path, check=True, timeout=5)
    subprocess.run(['.venv/bin/python', 'deploy/price_worker_preflight.py'],
                   cwd=path, env=env, check=True, timeout=30)


def stage(path, sha):
    data = subprocess.check_output(['git', 'archive', sha, *FILES], cwd=PROJECT, timeout=30)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(path, filter='data')
    for rel in ('.venv', '.env', 'cigars_dev.db', 'tools/.scrape_status.json.lock'):
        (path / rel).symlink_to((PROJECT / rel).resolve(strict=True))
    # Resolve the private file on each run, including after credential rotation.
    (path / '.runtime-tools').symlink_to(PROJECT / 'tools')
    (path / '.price-release').write_text(sha + '\n')
    preflight(path)


def sync(root, expected=None):
    current = root / 'current'
    receipt = production()
    sha = receipt[0]
    if expected and sha != expected:
        raise RuntimeError('Unexpected VPS revision')
    if current.exists():
        active = current.resolve(strict=True)
        if active.parent != root or (active / '.price-release').read_text() != active.name + '\n':
            raise RuntimeError('Unknown current release')
        if active.name == sha:
            print(f'Price workers already running {sha}')
            return
    elif not expected:
        raise RuntimeError('First installation requires an explicit revision')
    verify_release(receipt)
    if current.exists():
        output('git', 'merge-base', '--is-ancestor', active.name, sha)
    dest = root / sha
    if dest.exists() or dest.is_symlink():
        raise RuntimeError('Existing inactive release requires manual review')
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        temp = Path(scratch)
        candidate = temp / sha
        candidate.mkdir()
        stage(candidate, sha)
        if production() != receipt:
            raise RuntimeError('VPS changed while staging')
        link = temp / 'current'
        link.symlink_to(dest)
        candidate.rename(dest)
        try:
            link.replace(current)
        except OSError:
            # Restore our private staging directory for cleanup and a clean retry.
            dest.rename(candidate)
            raise
    print(f'Price workers activated {sha}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected', help='Required SHA for the first installation')
    args = parser.parse_args()
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / '.sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sync(ROOT, args.expected)
