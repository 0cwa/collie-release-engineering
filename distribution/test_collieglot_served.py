import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import channel_profile as channels
import collieglot_inputs
import collieglot_served as served


class ServedCollieglotTest(unittest.TestCase):
    def test_signed_entry_must_reference_exact_pinned_release(self):
        digest = hashlib.sha256(b'apk').hexdigest()
        apk = 'org.collieglot.translator_22.apk'
        data = {'repo': {'address': channels.REPOSITORY_URL, 'timestamp': 3}, 'packages': {
            channels.COLLIEGLOT.package: {'metadata': {'preferredSigner': channels.COLLIEGLOT.apk_certificate}, 'versions': {digest: {
                'manifest': {'versionCode': 22, 'versionName': '0.1.1',
                    'signer': {'sha256': [channels.COLLIEGLOT.apk_certificate]}},
                'file': {'name': '/' + apk, 'sha256': digest, 'size': 3}}}}}}
        def check(data, expected=digest, corrupt=False, bad_signature=False):
            raw = json.dumps(data).encode()
            entry = {'timestamp': 3, 'index': {'name': '/index-v2.json', 'size': len(raw),
                     'sha256': 'c' * 64 if corrupt else hashlib.sha256(raw).hexdigest()}}
            def fetch(path, *, max_bytes):
                return (200, b'jar' if path.endswith('entry.jar') else raw)
            def read(path):
                if bad_signature:
                    raise ValueError('bad signature')
                return entry
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); pin = root/'pin.json'
                pin.write_text(json.dumps({'commit': 'a'*40, 'sha256': expected}))
                with patch.object(collieglot_inputs, 'PIN', pin):
                    return served.check(root, fetch=fetch, entry_reader=read, apk_reader=lambda size, digest: None)
        self.assertTrue(check(data))
        with self.assertRaisesRegex(ValueError, 'reviewed APK'):
            check(data, expected='a'*64)
        with self.assertRaisesRegex(ValueError, 'signed entry'):
            check(data, corrupt=True)
        with self.assertRaisesRegex(ValueError, 'signature'):
            check(data, bad_signature=True)
        package = data['packages'][channels.COLLIEGLOT.package]
        package['metadata']['preferredSigner'] = 'c' * 64
        with self.assertRaisesRegex(ValueError, 'preferred signer'):
            check(data)
        package['metadata']['preferredSigner'] = channels.COLLIEGLOT.apk_certificate
        package['releaseChannels'] = ['beta']
        with self.assertRaisesRegex(ValueError, 'release channels'):
            check(data)
        del package['releaseChannels']
        package['versions'][digest]['releaseChannels'] = ['beta']
        with self.assertRaisesRegex(ValueError, 'release channels'):
            check(data)
        del package['versions'][digest]['releaseChannels']
        data['packages'][channels.COLLIEGLOT.package]['versions'] = {}
        with self.assertRaisesRegex(ValueError, 'reviewed APK'):
            check(data)

    def test_live_apk_requires_canonical_origin_size_and_pinned_bytes(self):
        class Response(io.BytesIO):
            status = 200
            def geturl(self): return 'https://repo.collie.im/fdroid/repo/org.collieglot.translator_22.apk'
        digest = hashlib.sha256(b'apk').hexdigest()
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'apk')):
            served.verify_apk(3, digest)
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'bad')):
            with self.assertRaisesRegex(ValueError, 'pinned digest'):
                served.verify_apk(3, digest)
        with patch.object(served.urllib.request, 'urlopen', return_value=Response(b'apks')):
            with self.assertRaisesRegex(ValueError, 'exceeds signed size'):
                served.verify_apk(3, digest)
        class Redirected(Response):
            def geturl(self): return 'https://other.example/org.collieglot.translator_22.apk'
        with patch.object(served.urllib.request, 'urlopen', return_value=Redirected(b'apk')):
            with self.assertRaisesRegex(ValueError, 'canonical HTTPS origin'):
                served.verify_apk(3, digest)
        with patch.object(served.urllib.request, 'urlopen', side_effect=OSError('missing')):
            with self.assertRaisesRegex(OSError, 'missing'):
                served.verify_apk(3, digest)


if __name__ == '__main__':
    unittest.main()
