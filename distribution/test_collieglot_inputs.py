import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import collieglot_inputs as subject


class CollieglotInputsTest(unittest.TestCase):
    def test_release_digest_and_signer_are_pinned(self):
        commit, digest = 'a' * 40, 'b' * 64
        url = f'https://github.com/{subject.REPO}/releases/download/{subject.TAG}/{subject.ASSET}'
        release = {'tag_name': subject.TAG, 'draft': False, 'prerelease': False, 'assets': [{
            'id': 5, 'name': subject.ASSET, 'state': 'uploaded', 'size': 3,
            'digest': 'sha256:' + digest, 'browser_download_url': url}]}
        ref = {'ref': 'refs/tags/' + subject.TAG, 'object': {'sha': commit, 'type': 'commit',
               'url': f'https://api.github.com/repos/{subject.REPO}/git/commits/{commit}'}}
        def api(endpoint):
            return ref if '/git/ref/' in endpoint else release
        def download(url, apk, size, sha, **kwargs):
            apk.write_bytes(b'apk')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); pin = root/'pin.json'; pin.write_text(json.dumps({'commit': commit, 'sha256': digest}))
            with patch.object(subject, 'PIN', pin), patch.object(subject.inputs, 'apk_identity', return_value={
                'package': 'org.collieglot.translator', 'version_code': 22, 'version_name': '0.1.1',
                'apk_certificate_sha256': 'wrong'}):
                with self.assertRaisesRegex(ValueError, 'package, version or signer'):
                    subject.stage(root/'app.apk', root/'listing', root, api=api, download=download)
            release['assets'][0]['digest'] = 'sha256:' + 'c'*64
            with patch.object(subject, 'PIN', pin), self.assertRaisesRegex(ValueError, 'reviewed digest'):
                subject.stage(root/'other.apk', root/'listing', root, api=api, download=download)

    def test_listing_comes_from_pinned_commit_and_contains_brand_icon(self):
        commit, digest = 'a' * 40, 'b' * 64
        url = f'https://github.com/{subject.REPO}/releases/download/{subject.TAG}/{subject.ASSET}'
        asset = {'id': 5, 'name': subject.ASSET, 'state': 'uploaded', 'size': 3,
                 'digest': 'sha256:' + digest, 'browser_download_url': url}
        release = {'tag_name': subject.TAG, 'draft': False, 'prerelease': False, 'assets': [asset]}
        ref = {'ref': 'refs/tags/' + subject.TAG, 'object': {'sha': commit, 'type': 'commit'}}
        def api(endpoint):
            return ref if '/git/ref/' in endpoint else release
        class Reader:
            gallery = frozenset()
            directory_image = False
            def __init__(self, _): pass
            def root_tree(self, actual):
                self.asserted_commit = actual
                if actual != subject.LISTING_COMMIT: raise AssertionError('wrong listing commit')
                return 'root'
            def directory(self, root, path):
                if (root, path) != ('root', subject.PREFIX): raise AssertionError('wrong listing path')
                return 'tree'
            def tree(self, tree, *, recursive):
                entries = {'en-US/images/icon.png': {'type': 'blob', 'mode': '100644', 'size': 9},
                        'en-US/images/featureGraphic.png': {'type': 'blob', 'mode': '100644', 'size': 9},
                        **{f'en-US/{name}': {'type': 'blob', 'mode': '100644', 'size': 5}
                           for name in ('title.txt', 'short_description.txt', 'full_description.txt', 'changelogs/22.txt')},
                        'en-US/images/phoneScreenshots/large.png': {'type': 'blob', 'mode': '100644', 'size': 9999999}}
                entries.update({name: {'type': 'blob', 'mode': '100644', 'size': 9}
                                for name in self.gallery})
                if self.directory_image:
                    entries['en-US/images/phoneScreenshots/03_model_setup.png'] = {
                        'type': 'tree', 'mode': '040000', 'size': 0}
                return entries
            def blob(self, entry): return b'hello' if entry['size'] == 5 else b'\x89PNG\r\n\x1a\nX'
        identity = {'package': 'org.collieglot.translator', 'version_code': 22,
                    'version_name': '0.1.1', 'apk_certificate_sha256':
                    '1bbe9d70013539dfa950f6042169b28c832cad61cd0dc547573cbdfe92c4ce25'}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); pin = root / 'pin.json'
            pin.write_text(json.dumps({'commit': commit, 'sha256': digest}))
            with patch.object(subject, 'PIN', pin), patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity):
                result = subject.stage(root/'app.apk', root/'listing', root, api=api,
                    download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            self.assertEqual(result['commit'], commit)
            self.assertEqual(result['listing_commit'], subject.LISTING_COMMIT)
            for name in ('title.txt', 'short_description.txt', 'full_description.txt', 'changelogs/22.txt'):
                self.assertEqual((root/'listing/en-US'/name).read_text(), 'hello')
            self.assertTrue((root/'listing/en-US/images/featureGraphic.png').exists())
            self.assertFalse((root/'listing/en-US/images/phoneScreenshots').exists())
            self.assertEqual((root/'listing/en-US/images/icon.png').read_bytes(), b'\x89PNG\r\n\x1a\nX')
            Reader.gallery = subject.SCREENSHOTS
            with patch.object(subject, 'PIN', pin), patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity):
                subject.stage(root/'gallery.apk', root/'gallery', root, api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            gallery = root/'gallery/en-US/images/phoneScreenshots'
            self.assertEqual({p.name for p in gallery.iterdir()},
                             {'01_translate.png', '02_result.png', '03_model_setup.png'})
            Reader.gallery = frozenset({next(iter(subject.SCREENSHOTS))})
            with patch.object(subject, 'PIN', pin), patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity), \
                    self.assertRaisesRegex(ValueError, 'all three reviewed images'):
                subject.stage(root/'partial.apk', root/'partial', root, api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            Reader.gallery = subject.SCREENSHOTS
            Reader.directory_image = True
            with patch.object(subject, 'PIN', pin), patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity), \
                    self.assertRaises(ValueError):
                subject.stage(root/'directory.apk', root/'directory', root, api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            ref['object']['sha'] = 'c' * 40
            with patch.object(subject, 'PIN', pin), self.assertRaisesRegex(ValueError, 'tag differs'):
                subject.stage(root/'another.apk', root/'another-listing', root, api=api)


if __name__ == '__main__':
    unittest.main()
