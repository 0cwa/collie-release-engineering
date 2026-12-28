"""Shared staging and live-index verification helpers for companion full releases."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import shutil
import urllib.request
from urllib.parse import urlparse

import binary_repo
import channel_profile as channels
import release_inputs as inputs


@dataclass(frozen=True)
class CompanionSpec:
    label: str
    slug: str
    repo: str
    tag_re: re.Pattern[str]
    profile: channels.ChannelProfile
    prefix: str = 'fastlane/metadata/android'


def asset_name(spec: CompanionSpec, tag):
    match = spec.tag_re.fullmatch(str(tag))
    if not match:
        raise ValueError(f'{spec.label} full release tag required')
    version = match.group(1)
    return version, spec.profile.apk_asset.format(version=version)


def parse_release(spec: CompanionSpec, value, *, expected_tag=None):
    if (not isinstance(value, dict) or type(value.get('id')) is not int or value['id'] <= 0
            or value.get('draft') is not False or value.get('prerelease') is not False):
        raise ValueError(f'{spec.label} release is not published as a full release')
    tag = value.get('tag_name')
    if not isinstance(tag, str) or not spec.tag_re.fullmatch(tag):
        raise ValueError(f'{spec.label} release tag is not a full release tag')
    if expected_tag is not None and tag != expected_tag:
        raise ValueError(f'{spec.label} release tag differs from requested release')
    version, name = asset_name(spec, tag)
    url = f'https://github.com/{spec.repo}/releases/download/{tag}/{name}'
    asset = inputs.release_asset(value.get('assets'), name, url, inputs.MAX_BYTES)
    return {'release_id': value['id'], 'tag': tag, 'version': version, 'asset_name': name, **asset}


def latest_release(spec: CompanionSpec, *, api=inputs.github_read):
    return parse_release(spec, api(f'repos/{spec.repo}/releases/latest'))


def fetch_release(spec: CompanionSpec, *, tag=None, api=inputs.github_read):
    if tag is None:
        return latest_release(spec, api=api)
    if not isinstance(tag, str) or not spec.tag_re.fullmatch(tag):
        raise ValueError(f'{spec.label} full release tag required')
    return parse_release(spec, api(f'repos/{spec.repo}/releases/tags/{tag}'), expected_tag=tag)


def tag_ref(spec: CompanionSpec, tag, *, api=inputs.github_read):
    if not isinstance(tag, str) or not spec.tag_re.fullmatch(tag):
        raise ValueError(f'{spec.label} full release tag required')
    ref = api(f'repos/{spec.repo}/git/ref/tags/{tag}')
    if not isinstance(ref, dict) or ref.get('ref') != 'refs/tags/' + tag:
        raise ValueError(f'{spec.label} tag ref differs from release tag')
    obj = ref.get('object')
    ref_sha = None
    for _ in range(4):
        if not isinstance(obj, dict):
            raise ValueError(f'{spec.label} tag object is malformed')
        sha = obj.get('sha')
        kind = obj.get('type')
        if not isinstance(sha, str) or not inputs.SHA.fullmatch(sha):
            raise ValueError(f'{spec.label} tag SHA is invalid')
        if ref_sha is None:
            ref_sha = sha
        if kind == 'commit':
            return ref_sha, sha
        if kind != 'tag':
            raise ValueError(f'{spec.label} tag does not point to a commit')
        annotated = api(f'repos/{spec.repo}/git/tags/{sha}')
        if not isinstance(annotated, dict) or annotated.get('sha') != sha:
            raise ValueError(f'{spec.label} annotated tag object differs from ref SHA')
        obj = annotated.get('object')
    raise ValueError(f'{spec.label} tag indirection exceeds limit')


def export_listing(spec: CompanionSpec, commit, listing, *, metadata_api=inputs.github_metadata_read,
                   metadata_reader=inputs.MetadataReader):
    def read(endpoint, limit):
        return metadata_api(endpoint.replace('repos/' + inputs.APP_REPOSITORY + '/', 'repos/' + spec.repo + '/', 1), limit)
    reader = metadata_reader(read)
    tree = reader.directory(reader.root_tree(commit), spec.prefix)
    files = inputs.listing_files(reader.tree(tree, recursive=True), reader.blob)
    listing.mkdir(parents=True, exist_ok=False)
    for path, _, data in files:
        target = listing.joinpath(*path.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def verify_receipt(spec: CompanionSpec, receipt, *, api=inputs.github_read):
    tag = receipt.get('tag')
    if not isinstance(tag, str) or not spec.tag_re.fullmatch(tag):
        raise ValueError(f'{spec.label} receipt tag is invalid')
    release = parse_release(spec, api(f'repos/{spec.repo}/releases/tags/{tag}'), expected_tag=tag)
    ref_sha, commit = tag_ref(spec, tag, api=api)
    if (release['release_id'] != receipt.get('release_id')
            or release['asset_id'] != receipt.get('asset_id')
            or release['bytes'] != receipt.get('bytes')
            or release['sha256'] != receipt.get('sha256')
            or release['version'] != receipt.get('version_name')
            or ref_sha != receipt.get('ref_sha')
            or commit != receipt.get('commit')):
        raise ValueError(f'{spec.label} release changed after staging')
    return release


def stage(spec: CompanionSpec, apk, listing, tools, *, tag=None, api=inputs.github_read,
          download=inputs.download, metadata_api=inputs.github_metadata_read,
          metadata_reader=inputs.MetadataReader):
    release = fetch_release(spec, tag=tag, api=api)
    selected_tag = release['tag']
    ref_sha, commit = tag_ref(spec, selected_tag, api=api)
    download(release['url'], apk, release['bytes'], release['sha256'], hosts=inputs.ASSET_HOSTS)
    identity = inputs.apk_identity(apk, tools)
    if (identity['package'] != spec.profile.package
            or identity['version_name'] != release['version']
            or type(identity['version_code']) is not int or identity['version_code'] <= 0
            or identity['apk_certificate_sha256'] != spec.profile.apk_certificate):
        raise ValueError(f'{spec.label} package, version or signer differs from published release')

    export_listing(spec, commit, listing, metadata_api=metadata_api, metadata_reader=metadata_reader)
    if fetch_release(spec, tag=selected_tag, api=api) != release or tag_ref(spec, selected_tag, api=api) != (ref_sha, commit):
        raise ValueError(f'{spec.label} release changed while staging')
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


def inputs_main(spec: CompanionSpec, *, stage_fn, verify_receipt_fn, description: str):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--verify-receipt', type=Path,
                        help=f'recheck a staged {spec.label} receipt against GitHub before deployment')
    parser.add_argument('--tag', help=f'exact {spec.label} full release tag (defaults to latest full release)')
    parser.add_argument('--apk', type=Path)
    parser.add_argument('--fastlane', type=Path)
    parser.add_argument('--build-tools', type=Path)
    args = parser.parse_args()
    if args.verify_receipt is not None:
        receipt = json.loads(args.verify_receipt.read_text())
        verify_receipt_fn(receipt)
        print(json.dumps({'verified': True, 'tag': receipt['tag'], 'sha256': receipt['sha256']}, sort_keys=True))
        return
    if not all((args.apk, args.fastlane, args.build_tools)):
        parser.error('--apk, --fastlane and --build-tools are required unless --verify-receipt is given')
    print(json.dumps(stage_fn(args.apk, args.fastlane, args.build_tools, tag=args.tag), sort_keys=True))


def verify_entry(path):
    from fdroidserver import common, index
    common.config = {'jarsigner': shutil.which('jarsigner')}
    entry, _, _ = index.get_index_from_jar(str(path), channels.REPOSITORY_CERTIFICATE)
    return entry


def verify_apk(spec: CompanionSpec, filename, size, digest, *, opener=None):
    url = f'https://repo.collie.im/fdroid/repo/{filename}'
    request = urllib.request.Request(url, headers={'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache'})
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=60) as response:
        final = urlparse(response.geturl())
        if final.scheme != 'https' or final.netloc != 'repo.collie.im' or response.status != 200:
            raise ValueError(f'live {spec.label} APK readback left the canonical HTTPS origin')
        actual = hashlib.sha256()
        count = 0
        while block := response.read(min(1024 * 1024, size - count + 1)):
            count += len(block)
            if count > size:
                raise ValueError(f'live {spec.label} APK exceeds signed size')
            actual.update(block)
    if count != size or actual.hexdigest() != digest:
        raise ValueError(f'live {spec.label} APK differs from the signed size or release digest')


def check_served(spec: CompanionSpec, work, *, tag=None, api=inputs.github_read, fetch=None,
                 entry_reader=verify_entry, apk_reader=None):
    import feed

    read_origin = fetch if fetch is not None else feed._read_origin
    release = fetch_release(spec, tag=tag, api=api)
    status, jar = read_origin('fdroid/repo/entry.jar', max_bytes=inputs.MAX_METADATA_RESPONSE_BYTES)
    if status != 200:
        raise ValueError('signed repository entry is unavailable')
    path = Path(work) / f'{spec.slug}-entry.jar'
    with path.open('xb') as output:
        output.write(jar)
    entry = entry_reader(path)
    ref = entry['index']
    if ref.get('name') != '/index-v2.json' or type(ref.get('size')) is not int or not 0 < ref['size'] <= feed.SITE_INVENTORY_LIMIT:
        raise ValueError('signed index reference differs')
    status, raw = read_origin('fdroid/repo/index-v2.json', max_bytes=feed.SITE_INVENTORY_LIMIT)
    if status != 200 or len(raw) != ref['size'] or hashlib.sha256(raw).hexdigest() != ref.get('sha256'):
        raise ValueError('live index differs from signed entry')
    data = json.loads(raw, object_pairs_hook=inputs.unique_properties)
    if (data['repo']['address'].rstrip('/') != channels.REPOSITORY_URL.rstrip('/') or
            data['repo']['timestamp'] != entry['timestamp']):
        raise ValueError('live index repository address or timestamp differs')
    package = data['packages'][spec.profile.package]
    if package['metadata'].get('preferredSigner', '').lower() != spec.profile.apk_certificate:
        raise ValueError(f'live {spec.label} preferred signer differs from the pinned signer')
    if package.get('releaseChannels') not in (None, []) or any(
            version.get('releaseChannels') not in (None, []) for version in package['versions'].values()):
        raise ValueError(f'live {spec.label} release channels must be absent or empty')
    releases = binary_repo.release_tuples(data, spec.profile)
    if len(releases) != 1:
        raise ValueError(f'live signed {spec.label} index entry differs from the published release')
    code, version, digest, filename, signer = next(iter(releases))
    expected_filename = f'{spec.profile.package}_{code}.apk'
    if (type(code) is not int or code <= 0 or version != release['version'] or digest != release['sha256'] or
            filename != expected_filename or signer != spec.profile.apk_certificate):
        raise ValueError(f'live signed {spec.label} index entry differs from the published release')
    size = next(iter(package['versions'].values()))['file']['size']
    if type(size) is not int or size != release['bytes'] or not 0 < size <= inputs.MAX_BYTES:
        raise ValueError(f'live {spec.label} APK size is invalid')
    if apk_reader is None:
        verify_apk(spec, filename, size, release['sha256'])
    else:
        apk_reader(filename, size, release['sha256'])
    return True


def served_main(spec: CompanionSpec, *, check_fn, description: str):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--tag', help=f'exact {spec.label} full release tag (defaults to latest full release)')
    parser.add_argument('--work', type=Path, required=True)
    args = parser.parse_args()
    check_fn(args.work, tag=args.tag)
