import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import channel_profile as channels
import speechdog_inputs
import speechdog_served as served


def make_release(version='1.0.0', digest='b' * 64, size=3):
    tag = f'v{version}'
    asset = f'speechdog-{version}.apk'
    return {
        'id': 9,
        'tag_name': tag,
        'draft': False,
        'prerelease': False,
        'assets': [{
            'id': 11,
            'name': asset,
            'state': 'uploaded',
            'size': size,
            'digest': 'sha256:' + digest,
            'browser_download_url': f'https://github.com/{speechdog_inputs.REPO}/releases/download/{tag}/{asset}',
        }],
    }


class ServedSpeechDogTest(unittest.TestCase):
    def test_signed_entry_must_match_latest_published_full_release(self):
        digest = hashlib.sha256(b'apk').hexdigest()
        apk = 'im.collie.speechdog_24.apk'
        data = {'repo': {'address': channels.REPOSITORY_URL, 'timestamp': 3}, 'packages': {
            channels.SPEECHDOG.package: {'metadata': {'preferredSigner': channels.SPEECHDOG.apk_certificate}, 'versions': {digest: {
                'manifest': {'versionCode': 24, 'versionName': '1.0.0',
                    'signer': {'sha256': [channels.SPEECHDOG.apk_certificate]}},
                'file': {'name': '/' + apk, 'sha256': digest, 'size': 3}}}}}}

        def check(data, *, latest_version='1.0.0', expected_digest=digest, corrupt=False, bad_signature=False):
            raw = json.dumps(data).encode()
            entry = {'timestamp': 3, 'index': {'name': '/index-v2.json', 'size': len(raw),
                     'sha256': 'c' * 64 if corrupt else hashlib.sha256(raw).hexdigest()}}
            release = make_release(latest_version, expected_digest, size=3)
            def fetch(path, *, max_bytes):
                return (200, b'jar' if path.endswith('entry.jar') else raw)
            def read(path):
                if bad_signature:
                    raise ValueError('bad signature')
                return entry
            with tempfile.TemporaryDirectory() as tmp:
                return served.check(
                    Path(tmp), api=lambda endpoint: release, fetch=fetch, entry_reader=read,
                    apk_reader=lambda filename, size, actual_digest: None)

        self.assertTrue(check(data))
        with self.assertRaisesRegex(ValueError, 'published release'):
            check(data, latest_version='1.1.0')
        with self.assertRaisesRegex(ValueError, 'published release'):
            check(data, expected_digest='a' * 64)
        with self.assertRaisesRegex(ValueError, 'signed entry'):
            check(data, corrupt=True)
        with self.assertRaisesRegex(ValueError, 'signature'):
            check(data, bad_signature=True)
        package = data['packages'][channels.SPEECHDOG.package]
        package['metadata']['preferredSigner'] = 'c' * 64
        with self.assertRaisesRegex(ValueError, 'preferred signer'):
            check(data)
        package['metadata']['preferredSigner'] = channels.SPEECHDOG.apk_certificate
        package['releaseChannels'] = ['beta']
        with self.assertRaisesRegex(ValueError, 'release channels'):
            check(data)
        del package['releaseChannels']
        package['versions'][digest]['releaseChannels'] = ['beta']
        with self.assertRaisesRegex(ValueError, 'release channels'):
            check(data)
        del package['versions'][digest]['releaseChannels']
        data['packages'][channels.SPEECHDOG.package]['versions'] = {}
        with self.assertRaisesRegex(ValueError, 'published release'):
            check(data)

    def test_live_apk_requires_canonical_origin_size_and_release_bytes(self):
        apk = 'im.collie.speechdog_24.apk'
        class Response(io.BytesIO):
            status = 200
            def geturl(self): return f'https://repo.collie.im/fdroid/repo/{apk}'
        digest = hashlib.sha256(b'apk').hexdigest()
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'apk')):
            served.verify_apk(apk, 3, digest)
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'bad')):
            with self.assertRaisesRegex(ValueError, 'release digest'):
                served.verify_apk(apk, 3, digest)
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'apks')):
            with self.assertRaisesRegex(ValueError, 'exceeds signed size'):
                served.verify_apk(apk, 3, digest)
        class Redirected(Response):
            def geturl(self): return f'https://other.example/{apk}'
        with patch.object(served.urllib.request, 'urlopen', return_value=Redirected(b'apk')):
            with self.assertRaisesRegex(ValueError, 'canonical HTTPS origin'):
                served.verify_apk(apk, 3, digest)
        with patch.object(served.urllib.request, 'urlopen', side_effect=OSError('missing')):
            with self.assertRaisesRegex(OSError, 'missing'):
                served.verify_apk(apk, 3, digest)


if __name__ == '__main__':
    unittest.main()
