"""Check whether the signed live F-Droid index serves the latest Collieglot full release."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request
from urllib.parse import urlparse

import binary_repo
import channel_profile as channels
import collieglot_inputs
import feed
import release_inputs


def verify_entry(path):
    from fdroidserver import common, index
    common.config = {'jarsigner': shutil.which('jarsigner')}
    entry, _, _ = index.get_index_from_jar(str(path), channels.REPOSITORY_CERTIFICATE)
    return entry


def verify_apk(filename, size, digest):
    url = f'https://repo.collie.im/fdroid/repo/{filename}'
    request = urllib.request.Request(url, headers={'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache'})
    with urllib.request.urlopen(request, timeout=60) as response:
        final = urlparse(response.geturl())
        if final.scheme != 'https' or final.netloc != 'repo.collie.im' or response.status != 200:
            raise ValueError('live Collieglot APK readback left the canonical HTTPS origin')
        actual = hashlib.sha256()
        count = 0
        while block := response.read(min(1024 * 1024, size - count + 1)):
            count += len(block)
            if count > size:
                raise ValueError('live Collieglot APK exceeds signed size')
            actual.update(block)
    if count != size or actual.hexdigest() != digest:
        raise ValueError('live Collieglot APK differs from the signed size or release digest')


def check(work, *, tag=None, api=release_inputs.github_read, fetch=feed._read_origin,
          entry_reader=verify_entry, apk_reader=verify_apk):
    if tag is None:
        release = collieglot_inputs.latest_release(api=api)
    else:
        if not isinstance(tag, str) or not collieglot_inputs.TAG.fullmatch(tag):
            raise ValueError('Collieglot full release tag required')
        release = collieglot_inputs.parse_release(
            api(f'repos/{collieglot_inputs.REPO}/releases/tags/{tag}'), expected_tag=tag)
    status, jar = fetch('fdroid/repo/entry.jar', max_bytes=release_inputs.MAX_METADATA_RESPONSE_BYTES)
    if status != 200:
        raise ValueError('signed repository entry is unavailable')
    path = Path(work) / 'collieglot-entry.jar'
    with path.open('xb') as output:
        output.write(jar)
    entry = entry_reader(path)
    ref = entry['index']
    if ref.get('name') != '/index-v2.json' or type(ref.get('size')) is not int or not 0 < ref['size'] <= feed.SITE_INVENTORY_LIMIT:
        raise ValueError('signed index reference differs')
    status, raw = fetch('fdroid/repo/index-v2.json', max_bytes=feed.SITE_INVENTORY_LIMIT)
    if status != 200 or len(raw) != ref['size'] or hashlib.sha256(raw).hexdigest() != ref.get('sha256'):
        raise ValueError('live index differs from signed entry')
    data = json.loads(raw, object_pairs_hook=release_inputs.unique_properties)
    if (data['repo']['address'].rstrip('/') != channels.REPOSITORY_URL.rstrip('/') or
            data['repo']['timestamp'] != entry['timestamp']):
        raise ValueError('live index repository address or timestamp differs')
    package = data['packages'][channels.COLLIEGLOT.package]
    if package['metadata'].get('preferredSigner', '').lower() != channels.COLLIEGLOT.apk_certificate:
        raise ValueError('live Collieglot preferred signer differs from the pinned signer')
    if package.get('releaseChannels') not in (None, []) or any(
            version.get('releaseChannels') not in (None, []) for version in package['versions'].values()):
        raise ValueError('live Collieglot release channels must be absent or empty')
    releases = binary_repo.release_tuples(data, channels.COLLIEGLOT)
    if len(releases) != 1:
        raise ValueError('live signed Collieglot index entry differs from the published release')
    code, version, digest, filename, signer = next(iter(releases))
    expected_filename = f'{channels.COLLIEGLOT.package}_{code}.apk'
    if (type(code) is not int or code <= 0 or version != release['version'] or digest != release['sha256'] or
            filename != expected_filename or signer != channels.COLLIEGLOT.apk_certificate):
        raise ValueError('live signed Collieglot index entry differs from the published release')
    size = next(iter(package['versions'].values()))['file']['size']
    if type(size) is not int or size != release['bytes'] or not 0 < size <= release_inputs.MAX_BYTES:
        raise ValueError('live Collieglot APK size is invalid')
    apk_reader(filename, size, release['sha256'])
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', help='exact Collieglot full release tag (defaults to latest full release)')
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    check(args.work, tag=args.tag)


if __name__ == '__main__':
    main()
