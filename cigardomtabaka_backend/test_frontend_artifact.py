import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase

from deploy.frontend_artifact import install, pack, verify


class FrontendArtifactTests(SimpleTestCase):
    sha = 'a' * 40
    error_pages = {
        'errors/404-zh.html': 'zh-CN',
        'errors/404-ru.html': 'ru-RU',
        'errors/404-en.html': 'en',
    }
    storefront_public_assets = (
        'startup-loader.js', 'favicon-96.png', 'logo-opening.webp',
        'logo-motion.webp', 'logo-motion-112.webp', 'logo-motion-176.webp',
        'logo-motion-188.webp', 'logo-motion-376.webp', 'logo-motion-564.webp',
        'logo-motion-640.webp', 'logo-opening-motion-v2.svg',
    )

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'build'
        (self.source / '.vite').mkdir(parents=True)
        (self.source / 'assets').mkdir()
        (self.source / 'assets/app.js').write_text('app')
        (self.source / '.vite/manifest.json').write_text(json.dumps({
            'index.html': {'file': 'assets/app.js', 'isEntry': True},
        }))
        for name, locale in self.error_pages.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                f'<!doctype html><html lang="{locale}"><head>'
                '<meta name="robots" content="noindex, nofollow"></head>'
                '<body><main><h1>Not found</h1></main></body></html>',
                encoding='utf-8',
            )
        self.artifact = self.root / 'artifact'
        pack(self.source, self.artifact, self.sha)
        self.destination = self.root / 'live'
        self.destination.mkdir()
        (self.destination / 'old.js').write_text('previous build')

    def assert_old_build(self):
        self.assertEqual((self.destination / 'old.js').read_text(), 'previous build')
        self.assertFalse((self.destination / '.vite').exists())

    def test_installs_hidden_manifest_and_replaces_old_build(self):
        verify(self.artifact, self.sha)
        install(self.artifact, self.sha, self.destination)
        self.assertEqual((self.destination / 'assets/app.js').read_text(), 'app')
        self.assertTrue((self.destination / '.vite/manifest.json').is_file())
        self.assertFalse((self.destination / 'old.js').exists())

    def test_wrong_commit_or_corrupt_archive_preserves_old_build(self):
        with self.assertRaisesRegex(ValueError, 'commit'):
            install(self.artifact, 'b' * 40, self.destination)
        self.assert_old_build()
        (self.artifact / 'frontend.tar.gz').write_bytes(b'corrupted')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            install(self.artifact, self.sha, self.destination)
        self.assert_old_build()

    def test_deferred_spa_keeps_old_entry_and_css_until_web_is_ready(self):
        live = self.destination / '.vite/manifest.json'
        live.parent.mkdir()
        old = {'file': 'assets/app-abcd1234.js', 'css': ['assets/app-abcd1234.css'], 'isEntry': True}
        live.write_text(json.dumps({'index.html': old}))
        (self.destination / 'assets').mkdir()
        for name in [old['file'], *old['css']]:
            (self.destination / name).write_text('old content')
        install(self.artifact, self.sha, self.destination, defer_spa=True)
        self.assertEqual(json.loads(live.read_text())['index.html'], old)
        for name in [old['file'], *old['css']]:
            self.assertEqual((self.destination / name).read_text(), 'old content')
        self.assertEqual(live.with_name('manifest.next.json').read_bytes(),
                         (self.source / '.vite/manifest.json').read_bytes())

    def test_missing_previous_spa_asset_stops_before_replacement(self):
        live = self.destination / '.vite/manifest.json'
        live.parent.mkdir()
        live.write_text(json.dumps({'index.html': {'file': 'assets/missing-12345678.js'}}))
        with self.assertRaisesRegex(ValueError, 'missing-12345678'):
            install(self.artifact, self.sha, self.destination, defer_spa=True)
        self.assertTrue((self.destination / 'old.js').is_file())
        self.assertFalse(live.with_name('manifest.next.json').exists())

    def test_retains_old_hashed_assets_for_cached_storefront_pages(self):
        assets = self.destination / 'assets'
        assets.mkdir()
        (assets / 'storefront-abcd1234.js').write_text('old cached page entry')
        (assets / 'unhashed.js').write_text('do not retain')
        install(self.artifact, self.sha, self.destination)
        self.assertEqual((self.destination / 'assets/storefront-abcd1234.js').read_text(), 'old cached page entry')
        self.assertFalse((self.destination / 'assets/unhashed.js').exists())

    def test_storefront_manifest_requires_renderer(self):
        (self.source / '.vite/manifest.json').write_text(json.dumps({
            'src/storefront/client.tsx': {'file': 'assets/app.js', 'isEntry': True},
        }))
        with self.assertRaisesRegex(ValueError, 'renderer'):
            pack(self.source, self.artifact, self.sha)

    def storefront_members(self):
        return {
            '.vite/manifest.json': json.dumps({
                'src/storefront/client.tsx': {'file': 'assets/app.js', 'isEntry': True},
            }).encode(),
            'assets/app.js': b'app',
            'storefront-render/render.mjs': b'renderer',
            **{name: self.read_asset(name) for name in self.error_pages},
            **{name: b'public resource' for name in self.storefront_public_assets},
        }

    def read_asset(self, name):
        return (self.source / name).read_bytes()

    def test_complete_storefront_artifact_can_be_packaged_verified_and_installed(self):
        members = self.storefront_members()
        for name, contents in members.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        pack(self.source, self.artifact, self.sha)
        verify(self.artifact, self.sha)
        install(self.artifact, self.sha, self.destination)
        for name, contents in members.items():
            self.assertEqual((self.destination / name).read_bytes(), contents)

    def test_required_localized_404_pages_are_in_every_artifact(self):
        verify(self.artifact, self.sha)
        install(self.artifact, self.sha, self.destination)
        for name in self.error_pages:
            with self.subTest(name=name):
                self.assertTrue((self.destination / name).is_file())

    def test_missing_localized_404_page_is_rejected_during_pack_verify_and_install(self):
        for name in self.error_pages:
            with self.subTest(name=name):
                path = self.source / name
                original = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError, 'Missing frontend 404 page'):
                    pack(self.source, self.root / f'incomplete-{name.rsplit("-", 1)[-1]}', self.sha)

                members = {
                    asset.relative_to(self.source).as_posix(): asset.read_bytes()
                    for asset in self.source.rglob('*') if asset.is_file()
                }
                self.rewrite_archive(members)
                with self.assertRaisesRegex(ValueError, 'Missing frontend 404 page'):
                    verify(self.artifact, self.sha)
                with self.assertRaisesRegex(ValueError, 'Missing frontend 404 page'):
                    install(self.artifact, self.sha, self.destination)
                self.assert_old_build()
                path.write_bytes(original)

    def test_empty_or_invalid_localized_404_page_is_rejected_without_replacement(self):
        name = 'errors/404-ru.html'
        path = self.source / name
        original = path.read_bytes()
        for contents, error in (
            (b'  \n', 'Empty frontend 404 page'),
            (b'not an html document', 'Invalid frontend 404 document'),
            (b'<!doctype html><html lang="ru-RU"><head></head><body></body></html>',
             'unsafe SEO metadata'),
            (b'<!doctype html><html lang="ru-RU"><head><meta name="robots" content="noindex">'
             b'<link rel="canonical" href="/ru/"></head><body></body></html>',
             'unsafe SEO metadata'),
        ):
            with self.subTest(error=error):
                path.write_bytes(contents)
                with self.assertRaisesRegex(ValueError, error):
                    pack(self.source, self.root / 'invalid-404-package', self.sha)
                members = {
                    asset.relative_to(self.source).as_posix(): asset.read_bytes()
                    for asset in self.source.rglob('*') if asset.is_file()
                }
                self.rewrite_archive(members)
                with self.assertRaisesRegex(ValueError, error):
                    verify(self.artifact, self.sha)
                with self.assertRaisesRegex(ValueError, error):
                    install(self.artifact, self.sha, self.destination)
                self.assert_old_build()
        path.write_bytes(original)

    def test_missing_storefront_public_resource_is_rejected_before_replacing_live_build(self):
        members = self.storefront_members()
        for name, contents in members.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        for missing in self.storefront_public_assets:
            with self.subTest(missing=missing):
                path = self.source / missing
                path.unlink()
                with self.assertRaisesRegex(ValueError, 'Missing storefront public asset'):
                    pack(self.source, self.root / 'incomplete-package', self.sha)
                self.assertFalse((self.root / 'incomplete-package').exists())
                self.rewrite_archive({name: value for name, value in members.items() if name != missing})
                with self.assertRaisesRegex(ValueError, 'Missing storefront public asset'):
                    verify(self.artifact, self.sha)
                with self.assertRaisesRegex(ValueError, 'Missing storefront public asset'):
                    install(self.artifact, self.sha, self.destination)
                self.assert_old_build()
                path.write_bytes(members[missing])

    def rewrite_archive(self, members):
        archive = self.artifact / 'frontend.tar.gz'
        with tarfile.open(archive, 'w:gz') as bundle:
            for name, content in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                bundle.addfile(info, io.BytesIO(content))
        (self.artifact / 'metadata.json').write_text(json.dumps({
            'commit': self.sha, 'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
        }))

    def test_missing_manifest_or_asset_preserves_old_build(self):
        for members in ({'app.js': b'app'}, {
            '.vite/manifest.json': b'{"index.html":{"file":"missing.js","isEntry":true}}',
        }):
            with self.subTest(members=members):
                self.rewrite_archive(members)
                with self.assertRaises((FileNotFoundError, ValueError)):
                    install(self.artifact, self.sha, self.destination)
                self.assert_old_build()

    def test_path_traversal_is_rejected_before_install(self):
        self.rewrite_archive({'../escape.js': b'escape'})
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            install(self.artifact, self.sha, self.destination)
        self.assert_old_build()
        self.assertFalse((self.destination.parent / 'escape.js').exists())

    def test_failed_replacement_restores_previous_build(self):
        original = Path.rename

        def fail_release(path, target):
            if path.name == 'release':
                raise OSError('simulated rename failure')
            return original(path, target)

        with patch.object(Path, 'rename', fail_release):
            with self.assertRaisesRegex(OSError, 'simulated'):
                install(self.artifact, self.sha, self.destination)
        self.assert_old_build()
