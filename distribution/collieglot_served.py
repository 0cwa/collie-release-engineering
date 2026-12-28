"""Check whether the signed live F-Droid index serves the latest Collieglot full release."""
import urllib.request

import collieglot_inputs
import companion_release as companion
import feed
import release_inputs


def verify_entry(path):
    return companion.verify_entry(path)


def verify_apk(filename, size, digest):
    return companion.verify_apk(collieglot_inputs.SPEC, filename, size, digest, opener=urllib.request.urlopen)


def check(work, *, tag=None, api=release_inputs.github_read, fetch=feed._read_origin,
          entry_reader=verify_entry, apk_reader=verify_apk):
    return companion.check_served(
        collieglot_inputs.SPEC, work, tag=tag, api=api, fetch=fetch,
        entry_reader=entry_reader, apk_reader=apk_reader,
    )


def main():
    companion.served_main(collieglot_inputs.SPEC, check_fn=check, description=__doc__)


if __name__ == '__main__':
    main()
