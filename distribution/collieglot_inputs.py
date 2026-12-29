"""Stage a published Collieglot full release and its listing from its tagged commit."""
import re

import channel_profile as channels
import companion_release as companion
import release_inputs as inputs
from release_inputs import MetadataReader

REPO = '0cwa/Collieglot'
TAG = re.compile(r'collieglot-v([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9]+)?)')
PREFIX = 'fastlane/metadata/android'

SPEC = companion.CompanionSpec(
    label='Collieglot',
    slug='collieglot',
    repo=REPO,
    tag_re=TAG,
    profile=channels.COLLIEGLOT,
    prefix=PREFIX,
)


def asset_name(tag):
    return companion.asset_name(SPEC, tag)


def parse_release(value, *, expected_tag=None):
    return companion.parse_release(SPEC, value, expected_tag=expected_tag)


def latest_release(*, api=inputs.github_read):
    return companion.latest_release(SPEC, api=api)


def tag_ref(tag, *, api=inputs.github_read):
    return companion.tag_ref(SPEC, tag, api=api)


def tag_commit(tag, *, api=inputs.github_read):
    return tag_ref(tag, api=api)[1]


def export_listing(commit, listing, *, metadata_api=inputs.github_metadata_read):
    return companion.export_listing(
        SPEC, commit, listing, metadata_api=metadata_api, metadata_reader=MetadataReader
    )


def verify_receipt(receipt, *, api=inputs.github_read):
    return companion.verify_receipt(SPEC, receipt, api=api)


def stage(apk, listing, tools, *, tag=None, api=inputs.github_read, download=inputs.download,
          metadata_api=inputs.github_metadata_read):
    return companion.stage(
        SPEC, apk, listing, tools, tag=tag, api=api, download=download,
        metadata_api=metadata_api, metadata_reader=MetadataReader,
    )


def main():
    companion.inputs_main(
        SPEC, stage_fn=stage, verify_receipt_fn=verify_receipt, description=__doc__
    )


if __name__ == '__main__':
    main()
