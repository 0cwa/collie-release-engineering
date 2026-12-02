"""Stage the reviewed Collieglot release and its listing from pinned Git objects."""
import argparse
import json
from pathlib import Path

import release_inputs as inputs
from release_inputs import MetadataReader

REPO = '0cwa/Collieglot'
TAG = 'collieglot-v0.2.0'
ASSET = 'Collieglot-v0.2.0-arm64-v8a.apk'
PREFIX = 'fastlane/metadata/android'
PIN = Path(__file__).with_name('collieglot-release.json')
LISTING_COMMIT = 'bec388343238b5d73f7e2965661bf2015b5e19fd'
SCREENSHOTS = frozenset('en-US/images/phoneScreenshots/' + name for name in (
    '01_translate.png', '02_result.png', '03_model_setup.png'))


def stage(apk, listing, tools, *, api=inputs.github_read, download=inputs.download,
          metadata_api=inputs.github_metadata_read):
    pin = json.loads(PIN.read_text())
    if set(pin) != {'commit', 'sha256'} or not inputs.SHA.fullmatch(pin['commit']) or not inputs.DIGEST.fullmatch(pin['sha256']):
        raise ValueError('reviewed Collieglot commit and APK digest required')
    def release():
        value = api(f'repos/{REPO}/releases/tags/{TAG}')
        if (value.get('tag_name') != TAG or value.get('draft') is not False or
                value.get('prerelease') is not False):
            raise ValueError('Collieglot release is not published as a full release')
        url = f'https://github.com/{REPO}/releases/download/{TAG}/{ASSET}'
        asset = inputs.release_asset(value.get('assets'), ASSET, url, inputs.MAX_BYTES)
        if asset['sha256'] != pin['sha256']:
            raise ValueError('Collieglot published APK differs from reviewed digest')
        ref = api(f'repos/{REPO}/git/ref/tags/{TAG}')
        obj = ref.get('object')
        if (ref.get('ref') != 'refs/tags/' + TAG or not isinstance(obj, dict) or
                obj.get('type') != 'commit' or obj.get('sha') != pin['commit']):
            raise ValueError('Collieglot lightweight tag differs from reviewed source commit')
        return asset
    asset = release()
    download(asset['url'], apk, asset['bytes'], pin['sha256'], hosts=inputs.ASSET_HOSTS)
    identity = inputs.apk_identity(apk, tools)
    if (identity['package'], identity['version_code'], identity['version_name'], identity['apk_certificate_sha256']) != (
        'org.collieglot.translator', 32, '0.2.0', '1bbe9d70013539dfa950f6042169b28c832cad61cd0dc547573cbdfe92c4ce25'):
        raise ValueError('Collieglot package, version or signer differs from reviewed release')
    def read(endpoint, limit):
        return metadata_api(endpoint.replace('repos/' + inputs.APP_REPOSITORY + '/', 'repos/' + REPO + '/', 1), limit)
    reader = MetadataReader(read)
    tree = reader.directory(reader.root_tree(LISTING_COMMIT), PREFIX)
    plan = []
    entries = reader.tree(tree, recursive=True)
    screenshots = SCREENSHOTS.intersection(entries)
    if screenshots and screenshots != SCREENSHOTS:
        raise ValueError('Collieglot screenshot gallery must contain all three reviewed images')
    for path, entry in sorted(entries.items()):
        # Never publish inherited or otherwise unreviewed screenshots.
        if '/images/phoneScreenshots/' in path and path not in SCREENSHOTS:
            continue
        kind = inputs.listing_kind(path, entry)
        if path in SCREENSHOTS and kind != 'png':
            raise ValueError('reviewed Collieglot screenshots must be PNG files')
        if kind is not None:
            plan.append((path, kind, entry))
    if screenshots and {path for path, kind, _ in plan
                        if path in SCREENSHOTS and kind == 'png'} != SCREENSHOTS:
        raise ValueError('export plan must contain all three reviewed images')
    if not any(path == 'en-US/images/icon.png' for path, _, _ in plan):
        raise ValueError('Collieglot listing requires the branded PNG icon')
    if len(plan) > inputs.MAX_METADATA_FILES or sum(e['size'] for _, _, e in plan) > inputs.MAX_METADATA_BYTES:
        raise ValueError('Collieglot listing exceeds metadata budget')
    listing.mkdir(parents=True, exist_ok=False)
    for path, kind, entry in plan:
        data = reader.blob(entry)
        if kind == 'png' and not data.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('Collieglot listing image is not PNG')
        if kind == 'text' and any(ord(c) < 32 and c not in '\n\r\t' for c in data.decode('utf-8')):
            raise ValueError('Collieglot listing contains control characters')
        target = listing.joinpath(*path.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if release() != asset:
        raise ValueError('Collieglot release changed while staging')
    return {'commit': pin['commit'], 'listing_commit': LISTING_COMMIT, 'sha256': pin['sha256'], 'asset_id': asset['asset_id']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apk', type=Path, required=True)
    parser.add_argument('--fastlane', type=Path, required=True)
    parser.add_argument('--build-tools', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(stage(args.apk, args.fastlane, args.build_tools), sort_keys=True))


if __name__ == '__main__':
    main()
