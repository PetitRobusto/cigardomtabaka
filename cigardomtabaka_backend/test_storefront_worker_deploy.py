"""Exercise the workflow's storefront gates and service order with a fake service manager."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from textwrap import dedent
import unittest


class StorefrontWorkerDeployTests(unittest.TestCase):
    def test_address_schema_precedes_models_and_spa_activation_requires_live_web(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/deploy.yml').read_text()
        positions = [workflow.index(step) for step in [
            'check_database_integrity.py" cigars.db', 'manage.py migrate cigars 0050',
            '0051_unified_accessories.py', 'manage.py migrate cigars 0051',
            'git reset --hard "$DEPLOY_SHA"', 'static/frontend --defer-spa',
            'manage.py collectstatic', 'systemctl restart gunicorn', 'DEPLOY_STAGE=activate-spa',
        ]]
        self.assertEqual(positions, sorted(positions))
        activation = dedent(workflow[workflow.index('            DEPLOY_STAGE=activate-spa'):
                                     workflow.index('            # Verify the public responses')])
        with TemporaryDirectory() as directory:
            manifest = Path(directory) / 'static/frontend/.vite/manifest.json'
            manifest.parent.mkdir(parents=True)
            pending = manifest.with_name('manifest.next.json')
            manifest.write_text('old')
            pending.write_text('new')
            # A missing Unix socket exits with 7, then a warming worker may
            # return a non-200 response before the API is ready.
            for probe, status, attempts, expected in [
                ('return 7', 1, 15, 'old'),
                ('echo 503', 1, 15, 'old'),
                ('case "$n" in 1) return 7 ;; 2) echo 503 ;; *) echo 200 ;; esac', 0, 3, 'new'),
            ]:
                calls = Path(directory) / 'calls'
                calls.write_text('')
                mock = 'sleep() { :; }\ncurl() { echo probe >> calls; n=$(wc -l < calls); ' + probe + '; }\n'
                result = subprocess.run(['bash', '-e', '-c', mock + activation],
                                        cwd=directory, capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(len(calls.read_text().splitlines()), attempts)
                self.assertEqual(manifest.read_text(), expected)
                self.assertEqual(pending.exists(), status != 0)

    def test_public_acceptance_runs_after_reload_and_failure_fails_deploy(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/deploy.yml').read_text()
        marker = '            # Verify the public responses'
        verification = dedent(workflow[workflow.index(marker):workflow.index('            echo "=== deploy done ==="')])
        self.assertLess(workflow.index('manage.py check_storefront_sitemap'), workflow.index('systemctl restart gunicorn'))
        self.assertLess(workflow.index('systemctl reload nginx'), workflow.index(marker))
        self.assertIn('--representative-pages --timeout 10 --retries 2 --retry-delay 2', verification)
        with TemporaryDirectory() as directory:
            calls = Path(directory) / 'calls'
            mock = 'sudo() { printf "%s\\n" "$*" >> "$CALLS"; return "$AUDIT_STATUS"; }\n'
            mock += 'git() { test "$*" = "rev-parse HEAD" && echo "$ACTUAL_SHA"; }\n'
            receipt = Path(directory) / '.git/price-worker-release'
            receipt.parent.mkdir()
            sha = 'a' * 40
            for enabled, status, head, expected in [('true', '0', sha, 0), ('true', '7', sha, 7),
                                                     ('false', '7', sha, 0), ('true', '0', 'b' * 40, 1)]:
                with self.subTest(enabled=enabled, status=status, head=head):
                    calls.write_text('')
                    receipt.write_text('previous\n')
                    result = subprocess.run(['bash', '-e', '-c', mock + verification], capture_output=True, text=True,
                                            cwd=directory,
                                            env={**os.environ, 'CALLS': str(calls), 'STOREFRONT_DEPLOY': enabled,
                                                 'DEPLOY_SHA': sha, 'ACTUAL_SHA': head, 'DEPLOY_RUN_ID': '42',
                                                 'DEPLOY_ATTEMPT': '2', 'AUDIT_STATUS': status})
                    self.assertEqual(result.returncode, expected, result.stderr)
                    self.assertEqual(receipt.read_text(), 'previous\n' if expected else f'{sha} 42 2\n')
                    commands = calls.read_text().splitlines()
                    self.assertEqual(len(commands), 1 if enabled == 'true' else 0)
                    if commands:
                        self.assertIn('deploy/verify_storefront_http.py https://cigardomtabaka.com', commands[0])

    def test_missing_image_sources_prevent_frontend_switch(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/deploy.yml').read_text()
        preparation = dedent(workflow[workflow.index('            echo "=== generate responsive home images'):
                                     workflow.index('            echo "=== collectstatic ==="')])
        with TemporaryDirectory() as directory:
            calls = Path(directory) / 'calls'
            shell = '''
            sudo() { printf 'images\\n' >> "$CALLS"; return "$IMAGE_STATUS"; }
            python() { printf 'install\\n' >> "$CALLS"; }
            '''
            for image_status, expected in [('7', ['images']), ('0', ['images', 'install'])]:
                with self.subTest(image_status=image_status):
                    calls.write_text('')
                    result = subprocess.run(['bash', '-e', '-c', dedent(shell) + preparation],
                                            env={**os.environ, 'CALLS': str(calls), 'IMAGE_STATUS': image_status},
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, int(image_status))
                    self.assertEqual(calls.read_text().splitlines(), expected)

    def run_workflow(self, **overrides):
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/deploy.yml'
        proposed = workflow.read_text()
        pause = proposed[proposed.index('            DEPLOY_STAGE=pause-storefront-worker'):
                         proposed.index('            DEPLOY_STAGE=install-code-and-migrations')]
        finish = proposed[proposed.index('            # A successful render command'):
                          proposed.index('            echo "=== reload nginx ==="')]
        self.assertLess(proposed.index('DEPLOY_STAGE=pause-storefront-worker'),
                        proposed.index('git reset --hard "$DEPLOY_SHA"'))
        mock = '''
        STOREFRONT_DEPLOY=false
        check_count=0
        sudo() {
          case "$*" in
            "systemctl is-enabled --quiet storefront-worker.service") return "$ENABLED_STATUS" ;;
            "systemctl is-active --quiet storefront-worker.service") return "$ACTIVE_STATUS" ;;
            "systemctl stop storefront-worker.service") printf 'stop\\n' >> "$CALLS"; return "$STOP_STATUS" ;;
            *"manage.py render_storefront") printf 'render\\n' >> "$CALLS"; return "$RENDER_STATUS" ;;
            *"manage.py check_storefront_cache")
              printf 'check\\n' >> "$CALLS"
              check_count=$((check_count + 1))
              test "$check_count" -gt "$CHECK_FAILURES" ;;
            *"manage.py check_storefront_sitemap") printf 'sitemap\\n' >> "$CALLS"; return "$SITEMAP_STATUS" ;;
            "systemctl restart gunicorn") printf 'web\\n' >> "$CALLS"; return "$WEB_STATUS" ;;
            "systemctl restart storefront-worker.service") printf 'worker\\n' >> "$CALLS"; return "$WORKER_STATUS" ;;
            *) return 99 ;;
          esac
        }
        '''
        with TemporaryDirectory() as directory:
            calls = Path(directory) / 'calls'
            controls = dict(ENABLED_STATUS='0', ACTIVE_STATUS='0', STOP_STATUS='0', RENDER_STATUS='0',
                            CHECK_FAILURES='0', SITEMAP_STATUS='0', WEB_STATUS='0', WORKER_STATUS='0')
            controls.update({key: str(value) for key, value in overrides.items()})
            env = {**os.environ, **controls, 'CALLS': str(calls)}
            result = subprocess.run(['bash', '-e', '-c', dedent(mock) + dedent(pause) + dedent(finish)],
                                    env=env, capture_output=True, text=True)
            return result.returncode, calls.read_text().splitlines() if calls.exists() else []

    def test_enabled_or_active_worker_is_paused_verified_and_restored(self):
        for enabled, active in [(0, 0), (0, 1), (1, 0)]:
            with self.subTest(enabled=enabled, active=active):
                self.assertEqual(self.run_workflow(ENABLED_STATUS=enabled, ACTIVE_STATUS=active),
                                 (0, ['stop', 'render', 'check', 'sitemap', 'web', 'worker']))

    def test_disabled_inactive_worker_is_not_enabled_or_started(self):
        self.assertEqual(self.run_workflow(ENABLED_STATUS=1, ACTIVE_STATUS=1), (0, ['web']))

    def test_failures_do_not_blindly_restore_worker_or_continue_switching(self):
        for controls, expected in [
            ({'STOP_STATUS': 7}, (7, ['stop'])),
            ({'RENDER_STATUS': 7}, (7, ['stop', 'render'])),
            ({'SITEMAP_STATUS': 7}, (7, ['stop', 'render', 'check', 'sitemap'])),
            ({'WEB_STATUS': 7}, (7, ['stop', 'render', 'check', 'sitemap', 'web'])),
            ({'WORKER_STATUS': 7}, (7, ['stop', 'render', 'check', 'sitemap', 'web', 'worker'])),
        ]:
            with self.subTest(controls=controls):
                self.assertEqual(self.run_workflow(**controls), expected)

    def test_stale_generations_retry_whole_render_and_never_bypass_gate(self):
        attempts = ['render', 'check'] * 3
        self.assertEqual(self.run_workflow(CHECK_FAILURES=2),
                         (0, ['stop', *attempts, 'sitemap', 'web', 'worker']))
        self.assertEqual(self.run_workflow(CHECK_FAILURES=99), (1, ['stop', *attempts]))


if __name__ == '__main__':
    unittest.main()
