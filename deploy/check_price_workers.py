"""Compare both local Hermes entry points with the SHA verified on the VPS. Read only."""
import argparse
import io
import re
import subprocess
import tarfile
from importlib.metadata import distributions
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MODES = ('hourly', 'nyon')


def worker_root(script, mode):
    # Do not evaluate shell or follow a wrapper whose behaviour we cannot verify.
    lines = [s.strip() for s in script.read_text().splitlines() if s.strip() and not s.startswith('#')]
    if (len(lines) != 3 or lines[0] != 'set -eu'
            or lines[2] != f'exec /bin/bash tools/run_price_pipeline.sh {mode}'):
        raise ValueError(f'{mode} 的启动脚本与约定不符')
    cd = re.fullmatch(r'cd (?:-P )?(/[a-zA-Z0-9/._-]+)', lines[1])
    if not cd:
        raise ValueError(f'{mode} 需要明确的运行目录')
    return Path(cd[1]).resolve(strict=True)


def expected_files(sha):
    if not re.fullmatch('[0-9a-f]{40}', sha):
        raise ValueError('需要 VPS 已部署的完整提交 SHA')
    content = subprocess.check_output(
        ['git', 'archive', sha, 'tools', 'price_tracker', 'cigardomtabaka_backend', 'requirements.txt',
         'cigars', 'accounting', 'privnote', 'storefront', 'internal_notifications', 'deploy'],
        cwd=REPO)
    with tarfile.open(fileobj=io.BytesIO(content)) as archive:
        return {m.name: archive.extractfile(m).read() for m in archive if m.isfile()}


def check_workers(sha, scripts, *, require_pinned=False):
    files = expected_files(sha)
    roots = {}
    errors = []
    for mode in MODES:
        root = worker_root(scripts / f'price-pipeline-{mode}.sh', mode)
        roots[mode] = root
        changed = [name for name, data in files.items()
                   if not (root / name).is_file() or (root / name).read_bytes() != data]
        # Additional modules under scrapers/ are auto-imported.
        changed.extend(str(p.relative_to(root)) for p in (root / 'price_tracker/scrapers').glob('*.py')
                       if str(p.relative_to(root)) not in files)
        if changed:
            errors.append(f'{mode} 与 {sha} 有 {len(changed)} 个文件不同，含 {changed[:4]}')
        marker = root / '.price-release'
        if (require_pinned and not marker.is_file()) or (marker.exists() and marker.read_text() != sha + '\n'):
            errors.append(f'{mode} 发布标记有误')
        if (root / '.git').exists():
            version = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
            if require_pinned:
                errors.append(f'{mode} 仍依赖开发目录')
        else:
            version = root.name
        if version != sha:
            errors.append(f'{mode} 运行版本与指定版本不符')
        packages = {d.name: d.version for d in distributions(path=list(
            (root / '.venv/lib').glob('python*/site-packages')))}
        print(f'{mode}  {root}  sha={version}  playwright={packages.get("playwright", "missing")}')
        if not (root / '.venv/bin/python').is_file() or 'playwright' not in packages:
            errors.append(f'{mode} 缺少 Python 或 Playwright')
    for path in ('cigars_dev.db', 'tools/.scrape_status.json.lock'):
        if not (roots['hourly'] / path).samefile(roots['nyon'] / path):
            errors.append(f'两项任务没有共用 {path}')
    if require_pinned and roots['hourly'] != roots['nyon']:
        errors.append('两项任务未指向同一个发布目录')
    return errors


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sha')
    parser.add_argument('--require-pinned', action='store_true')
    args = parser.parse_args()
    try:
        problems = check_workers(args.sha, Path.home() / '.hermes/scripts', require_pinned=args.require_pinned)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
    if problems:
        raise SystemExit('\n'.join(problems))
    print('版本和采集文件比对通过')
