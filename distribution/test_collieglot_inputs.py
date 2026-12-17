from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import channel_profile as channels
import collieglot_inputs as subject


def make_release(version='0.3.0', digest='b' * 64, *, release_id=7, draft=False, prerelease=False, tag=None):
    tag = tag or f'collieglot-v{version}'
    asset = f'Collieglot-v{version}-arm64-v8a.apk'
    url = f'https://github.com/{subject.REPO}/releases/download/{tag}/{asset}'
    return {
        'id': release_id,
        'tag_name': tag,
        'draft': draft,
        'prerelease': prerelease,
        'assets': [{
            'id': 5,
            'name': asset,
            'state': 'uploaded',
            'size': 3,
            'digest': 'sha256:' + digest,
            'browser_download_url': url,
        }],
    }


class CollieglotInputsTest(unittest.TestCase):
    def test_rejects_draft_prerelease_and_non_full_tags(self):
        for bad in (
            make_release(draft=True),
            make_release(prerelease=True),
            make_release(tag='collieglot-v0.3.0-rc1'),
            make_release(tag='v0.3.0'),
            {**make_release(), 'id': 0},
        ):
            with self.subTest(bad=bad['tag_name']), self.assertRaises(ValueError):
                subject.parse_release(bad)

    def test_signer_and_version_must_match_published_release(self):
        commit, digest = 'a' * 40, 'b' * 64
        release = make_release('0.3.0', digest)
        ref = {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': commit, 'type': 'commit'}}
        def api(endpoint):
            return ref if '/git/ref/' in endpoint else release
        def download(url, apk, size, sha, **kwargs):
            apk.write_bytes(b'apk')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(subject.inputs, 'apk_identity', return_value={
                'package': channels.COLLIEGLOT.package, 'version_code': 42, 'version_name': '0.3.0',
                'apk_certificate_sha256': 'wrong'}):
                with self.assertRaisesRegex(ValueError, 'package, version or signer'):
                    subject.stage(root/'app.apk', root/'listing', root, api=api, download=download)
            with patch.object(subject.inputs, 'apk_identity', return_value={
                'package': channels.COLLIEGLOT.package, 'version_code': 42, 'version_name': '0.2.0',
                'apk_certificate_sha256': channels.COLLIEGLOT.apk_certificate}):
                with self.assertRaisesRegex(ValueError, 'package, version or signer'):
                    subject.stage(root/'mismatch.apk', root/'listing', root, api=api, download=download)

    def test_annotated_tag_peels_to_commit_and_detects_toctou_change(self):
        tag_sha, commit, digest = '1' * 40, 'a' * 40, 'b' * 64
        release = make_release('0.3.0', digest)
        ref = {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': tag_sha, 'type': 'tag'}}
        annotated = {'sha': tag_sha, 'object': {'sha': commit, 'type': 'commit'}}
        def api(endpoint):
            if '/git/ref/' in endpoint:
                return ref
            if '/git/tags/' in endpoint:
                return annotated
            return release
        self.assertEqual(subject.tag_ref('collieglot-v0.3.0', api=api), (tag_sha, commit))
        self.assertEqual(subject.tag_commit('collieglot-v0.3.0', api=api), commit)

        # Mismatched annotated tag SHA must be rejected.
        bad_annotated = {'sha': '2' * 40, 'object': {'sha': commit, 'type': 'commit'}}
        with self.assertRaisesRegex(ValueError, 'differs from ref SHA'):
            subject.tag_ref('collieglot-v0.3.0', api=lambda ep: bad_annotated if '/git/tags/' in ep else ref)

        class Reader:
            def __init__(self, _): pass
            def root_tree(self, actual):
                if actual != commit: raise AssertionError('wrong listing commit')
                return 'root'
            def directory(self, root, path): return 'tree'
            def tree(self, tree, *, recursive):
                return {'en-US/images/icon.png': {'type': 'blob', 'mode': '100644', 'size': 9}}
            def blob(self, entry): return b'\x89PNG\r\n\x1a\nX'

        identity = {'package': channels.COLLIEGLOT.package, 'version_code': 42,
                    'version_name': '0.3.0', 'apk_certificate_sha256': channels.COLLIEGLOT.apk_certificate}
        # Re-tagging an annotation to a different tag SHA pointing at the same commit must be detected.
        calls = {'ref': 0}
        def retagged_api(endpoint):
            if '/git/ref/' in endpoint:
                calls['ref'] += 1
                sha = tag_sha if calls['ref'] == 1 else '2' * 40
                return {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': sha, 'type': 'tag'}}
            if '/git/tags/' in endpoint:
                sha = endpoint.rsplit('/', 1)[-1]
                return {'sha': sha, 'object': {'sha': commit, 'type': 'commit'}}
            return release
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity):
                with self.assertRaisesRegex(ValueError, 'changed while staging'):
                    subject.stage(root/'retagged.apk', root/'retagged', root, api=retagged_api,
                                  download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))

        # Release ID or asset ID changing during staging must be detected.
        for field in ('release_id', 'asset_id'):
            calls = {'rel': 0}
            def mutating_rel_api(endpoint, field=field):
                if '/git/ref/' in endpoint:
                    return {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': commit, 'type': 'commit'}}
                calls['rel'] += 1
                rel = make_release('0.3.0', digest, release_id=7 if (calls['rel'] == 1 or field != 'release_id') else 8)
                if calls['rel'] > 1 and field == 'asset_id':
                    rel['assets'][0]['id'] = 99
                return rel
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with patch.object(subject, 'MetadataReader', Reader), \
                        patch.object(subject.inputs, 'apk_identity', return_value=identity):
                    with self.assertRaisesRegex(ValueError, 'changed while staging'):
                        subject.stage(root/'mut.apk', root/'mut', root, api=mutating_rel_api,
                                      download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))

    def test_verify_receipt_rejects_withdrawn_or_mutated_release(self):
        commit, digest = 'a' * 40, 'b' * 64
        release = make_release('0.3.0', digest, release_id=7)
        ref = {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': commit, 'type': 'commit'}}
        receipt = {
            'release_id': 7, 'tag': 'collieglot-v0.3.0', 'version_name': '0.3.0', 'version_code': 42,
            'ref_sha': commit, 'commit': commit, 'bytes': 3, 'sha256': digest, 'asset_id': 5,
        }
        api = lambda ep: ref if '/git/ref/' in ep else release
        self.assertEqual(subject.verify_receipt(receipt, api=api)['release_id'], 7)
        prerelease = make_release('0.3.0', digest, release_id=7, prerelease=True)
        with self.assertRaisesRegex(ValueError, 'full release'):
            subject.verify_receipt(receipt, api=lambda ep: ref if '/git/ref/' in ep else prerelease)
        moved_ref = {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': 'c' * 40, 'type': 'commit'}}
        with self.assertRaisesRegex(ValueError, 'changed after staging'):
            subject.verify_receipt(receipt, api=lambda ep: moved_ref if '/git/ref/' in ep else release)

    def test_listing_comes_from_tagged_commit_and_enforces_brand_assets(self):
        commit, digest = 'a' * 40, 'b' * 64
        release = make_release('0.3.0', digest)
        ref = {'ref': 'refs/tags/collieglot-v0.3.0', 'object': {'sha': commit, 'type': 'commit'}}
        def api(endpoint):
            return ref if '/git/ref/' in endpoint else release
        class Reader:
            gallery = frozenset()
            directory_image = False
            def __init__(self, _): pass
            def root_tree(self, actual):
                self.asserted_commit = actual
                if actual != commit: raise AssertionError('wrong listing commit')
                return 'root'
            def directory(self, root, path):
                if (root, path) != ('root', subject.PREFIX): raise AssertionError('wrong listing path')
                return 'tree'
            def tree(self, tree, *, recursive):
                entries = {'en-US/images/icon.png': {'type': 'blob', 'mode': '100644', 'size': 9},
                        'en-US/images/featureGraphic.png': {'type': 'blob', 'mode': '100644', 'size': 9},
                        **{f'en-US/{name}': {'type': 'blob', 'mode': '100644', 'size': 5}
                           for name in ('title.txt', 'short_description.txt', 'full_description.txt', 'changelogs/42.txt')},
                        'en-US/images/phoneScreenshots/large.png': {'type': 'blob', 'mode': '100644', 'size': 9999999}}
                entries.update({name: {'type': 'blob', 'mode': '100644', 'size': 9}
                                for name in self.gallery})
                if self.directory_image:
                    entries['en-US/images/phoneScreenshots/03_model_setup.png'] = {
                        'type': 'tree', 'mode': '040000', 'size': 0}
                return entries
            def blob(self, entry): return b'hello' if entry['size'] == 5 else b'\x89PNG\r\n\x1a\nX'
        identity = {'package': channels.COLLIEGLOT.package, 'version_code': 42,
                    'version_name': '0.3.0', 'apk_certificate_sha256': channels.COLLIEGLOT.apk_certificate}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity):
                result = subject.stage(root/'app.apk', root/'listing', root, api=api,
                    download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            self.assertEqual(result['tag'], 'collieglot-v0.3.0')
            self.assertEqual(result['version_name'], '0.3.0')
            self.assertEqual(result['version_code'], 42)
            self.assertEqual(result['commit'], commit)
            for name in ('title.txt', 'short_description.txt', 'full_description.txt', 'changelogs/42.txt'):
                self.assertEqual((root/'listing/en-US'/name).read_text(), 'hello')
            self.assertTrue((root/'listing/en-US/images/featureGraphic.png').exists())
            self.assertFalse((root/'listing/en-US/images/phoneScreenshots').exists())
            self.assertEqual((root/'listing/en-US/images/icon.png').read_bytes(), b'\x89PNG\r\n\x1a\nX')
            Reader.gallery = subject.SCREENSHOTS
            with patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity):
                subject.stage(root/'gallery.apk', root/'gallery', root, tag='collieglot-v0.3.0', api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            gallery = root/'gallery/en-US/images/phoneScreenshots'
            self.assertEqual({p.name for p in gallery.iterdir()},
                             {'01_translate.png', '02_result.png', '03_model_setup.png'})
            Reader.gallery = frozenset({next(iter(subject.SCREENSHOTS))})
            with patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity), \
                    self.assertRaisesRegex(ValueError, 'all three reviewed images'):
                subject.stage(root/'partial.apk', root/'partial', root, api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))
            Reader.gallery = subject.SCREENSHOTS
            Reader.directory_image = True
            with patch.object(subject, 'MetadataReader', Reader), \
                    patch.object(subject.inputs, 'apk_identity', return_value=identity), \
                    self.assertRaises(ValueError):
                subject.stage(root/'directory.apk', root/'directory', root, api=api,
                              download=lambda url, apk, size, sha, **kw: apk.write_bytes(b'apk'))


if __name__ == '__main__':
    unittest.main()
