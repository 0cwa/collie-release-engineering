"""Stage a published Collieglot full release and its listing from its tagged commit."""
import argparse
import json
from pathlib import Path
import re

import channel_profile as channels
import release_inputs as inputs
from release_inputs import MetadataReader

REPO = '0cwa/Collieglot'
TAG = re.compile(r'collieglot-v([0-9]+\.[0-9]+\.[0-9]+)')
PREFIX = 'fastlane/metadata/android'
SCREENSHOTS = frozenset('en-US/images/phoneScreenshots/' + name for name in (
    '01_translate.png', '02_result.png', '03_model_setup.png'))


def asset_name(tag):
    match = TAG.fullmatch(str(tag))
    if not match:
        raise ValueError('Collieglot full release tag required')
    version = match.group(1)
    return version, channels.COLLIEGLOT.apk_asset.format(version=version)


def parse_release(value, *, expected_tag=None):
    if (not isinstance(value, dict) or type(value.get('id')) is not int or value['id'] <= 0
            or value.get('draft') is not False or value.get('prerelease') is not False):
        raise ValueError('Collieglot release is not published as a full release')
    tag = value.get('tag_name')
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('Collieglot release tag is not a full release tag')
    if expected_tag is not None and tag != expected_tag:
        raise ValueError('Collieglot release tag differs from requested release')
    version, name = asset_name(tag)
    url = f'https://github.com/{REPO}/releases/download/{tag}/{name}'
    asset = inputs.release_asset(value.get('assets'), name, url, inputs.MAX_BYTES)
    return {'release_id': value['id'], 'tag': tag, 'version': version, 'asset_name': name, **asset}


def latest_release(*, api=inputs.github_read):
    return parse_release(api(f'repos/{REPO}/releases/latest'))


def tag_ref(tag, *, api=inputs.github_read):
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('Collieglot full release tag required')
    ref = api(f'repos/{REPO}/git/ref/tags/{tag}')
    if not isinstance(ref, dict) or ref.get('ref') != 'refs/tags/' + tag:
        raise ValueError('Collieglot tag ref differs from release tag')
    obj = ref.get('object')
    ref_sha = None
    for _ in range(4):
        if not isinstance(obj, dict):
            raise ValueError('Collieglot tag object is malformed')
        sha = obj.get('sha')
        if not isinstance(sha, str) or not inputs.SHA.fullmatch(sha):
            raise ValueError('Collieglot tag SHA is invalid')
        if ref_sha is None:
            ref_sha = sha
        if obj.get('type') == 'commit':
            return ref_sha, sha
        if obj.get('type') != 'tag':
            raise ValueError('Collieglot tag does not point to a commit')
        annotated = api(f'repos/{REPO}/git/tags/{sha}')
        if not isinstance(annotated, dict) or annotated.get('sha') != sha:
            raise ValueError('Collieglot annotated tag object differs from ref SHA')
        obj = annotated.get('object')
    raise ValueError('Collieglot tag indirection exceeds limit')


def tag_commit(tag, *, api=inputs.github_read):
    return tag_ref(tag, api=api)[1]


def export_listing(commit, listing, *, metadata_api=inputs.github_metadata_read):
    def read(endpoint, limit):
        return metadata_api(endpoint.replace('repos/' + inputs.APP_REPOSITORY + '/', 'repos/' + REPO + '/', 1), limit)
    reader = MetadataReader(read)
    tree = reader.directory(reader.root_tree(commit), PREFIX)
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


def verify_receipt(receipt, *, api=inputs.github_read):
    tag = receipt.get('tag')
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError('Collieglot receipt tag is invalid')
    release = parse_release(api(f'repos/{REPO}/releases/tags/{tag}'), expected_tag=tag)
    ref_sha, commit = tag_ref(tag, api=api)
    if (release['release_id'] != receipt.get('release_id')
            or release['asset_id'] != receipt.get('asset_id')
            or release['bytes'] != receipt.get('bytes')
            or release['sha256'] != receipt.get('sha256')
            or release['version'] != receipt.get('version_name')
            or ref_sha != receipt.get('ref_sha')
            or commit != receipt.get('commit')):
        raise ValueError('Collieglot release changed after staging')
    return release


def stage(apk, listing, tools, *, tag=None, api=inputs.github_read, download=inputs.download,
          metadata_api=inputs.github_metadata_read):
    def fetch_release(selected_tag):
        if selected_tag is None:
            return latest_release(api=api)
        if not isinstance(selected_tag, str) or not TAG.fullmatch(selected_tag):
            raise ValueError('Collieglot full release tag required')
        return parse_release(api(f'repos/{REPO}/releases/tags/{selected_tag}'), expected_tag=selected_tag)

    release = fetch_release(tag)
    selected_tag = release['tag']
    ref_sha, commit = tag_ref(selected_tag, api=api)
    download(release['url'], apk, release['bytes'], release['sha256'], hosts=inputs.ASSET_HOSTS)
    identity = inputs.apk_identity(apk, tools)
    if (identity['package'] != channels.COLLIEGLOT.package
            or identity['version_name'] != release['version']
            or type(identity['version_code']) is not int or identity['version_code'] <= 0
            or identity['apk_certificate_sha256'] != channels.COLLIEGLOT.apk_certificate):
        raise ValueError('Collieglot package, version or signer differs from published release')

    export_listing(commit, listing, metadata_api=metadata_api)
    if fetch_release(selected_tag) != release or tag_ref(selected_tag, api=api) != (ref_sha, commit):
        raise ValueError('Collieglot release changed while staging')
    return {
        'release_id': release['release_id'],
        'tag': selected_tag,
        'version_name': release['version'],
        'version_code': identity['version_code'],
        'ref_sha': ref_sha,
        'commit': commit,
        'bytes': release['bytes'],
        'sha256': release['sha256'],
        'asset_id': release['asset_id'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-receipt', type=Path,
                        help='recheck a staged Collieglot receipt against GitHub before deployment')
    parser.add_argument('--tag', help='exact Collieglot full release tag (defaults to latest full release)')
    parser.add_argument('--apk', type=Path)
    parser.add_argument('--fastlane', type=Path)
    parser.add_argument('--build-tools', type=Path)
    args = parser.parse_args()
    if args.verify_receipt is not None:
        receipt = json.loads(args.verify_receipt.read_text())
        verify_receipt(receipt)
        print(json.dumps({'verified': True, 'tag': receipt['tag'], 'sha256': receipt['sha256']}, sort_keys=True))
        return
    if not all((args.apk, args.fastlane, args.build_tools)):
        parser.error('--apk, --fastlane and --build-tools are required unless --verify-receipt is given')
    print(json.dumps(stage(args.apk, args.fastlane, args.build_tools, tag=args.tag), sort_keys=True))


if __name__ == '__main__':
    main()
