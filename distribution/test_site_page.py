import json,tempfile,unittest
from pathlib import Path
from PIL import Image
from unittest.mock import patch
import binary_repo
import site_page as s
class SitePageTest(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
    def render(self,state):return s.render(self.root/state,'https://repo.collie.im/fdroid/repo/','a'*64,binary_repo.APK_CERTIFICATE,'https://github.com/0cwa/collieim-android/releases/download/v8.35.1-1-rc1/collie.apk',state=state)
    def test_deeplink_and_manual_universal_fallbacks_bind_fingerprint(self):
        urls=s.links('https://repo.collie.im/fdroid/repo/','a'*64)
        self.assertEqual(urls['deep'],'fdroidrepos://repo.collie.im/fdroid/repo/?fingerprint='+'A'*64)
        self.assertEqual(urls['universal'],'https://fdroid.link/#'+urls['https'])
        for url in ('http://repo.collie.im/fdroid/repo/','https://secret@repo.collie.im/fdroid/repo/','https://repo.collie.im/?other=1'):
            with self.assertRaises(ValueError):s.links(url,'a'*64)
    def test_preview_qr_is_opaque_black_white_with_quiet_zone(self):
        self.render('preview');png=Image.open(self.root/'preview/add-repository.png');self.assertEqual(png.mode,'RGB');self.assertEqual(png.getpixel((0,0)),(255,255,255));self.assertEqual(set(png.get_flattened_data()),{(0,0,0),(255,255,255)})
        for x in range(png.width):self.assertEqual(png.getpixel((x,20)),(255,255,255))
        html=(self.root/'preview/index.html').read_text();self.assertIn('Local preview',html);self.assertIn('fdroidrepos:',html)
    def test_qr_encodes_pinned_https_address_while_add_button_keeps_deep_link(self):
        import qrcode
        encoded=[];original=qrcode.QRCode.add_data
        def capture(qr,data,*args,**kwargs):
            encoded.append(data)
            return original(qr,data,*args,**kwargs)
        with patch.object(qrcode.QRCode,'add_data',capture):self.render('preview')
        urls=s.links('https://repo.collie.im/fdroid/repo/','a'*64)
        self.assertEqual(encoded,[urls['https']])
        text=(self.root/'preview/index.html').read_text()
        self.assertIn('<a class="button" href="'+urls['deep']+'">Add repository</a>',text)
    def test_inactive_and_native_never_offer_add_link_or_qr(self):
        for state in ('inactive','native'):
            self.render(state);html=(self.root/state/'index.html').read_text();self.assertFalse(s.has_add_link(html));self.assertFalse((self.root/state/'add-repository.png').exists());self.assertNotIn('signed index',html)
        self.assertIn('Download APK',(self.root/'inactive/index.html').read_text())
    def test_pinned_font_and_icon_assets_have_licenses_and_no_remote_font_load(self):
        css=(s.ROOT/'assets/site.css').read_text();self.assertNotIn('https://',css);self.assertIn('font-weight:350',css);self.assertIn('font-weight:300',css)
        for font in ('manrope','sora'):self.assertIn('SIL OPEN FONT LICENSE',(s.ROOT/'assets'/f'{font}-OFL.txt').read_text())
        self.assertIn('color-scheme:only light',css);self.assertIn('forced-color-adjust:none',css)

    def test_add_link_detection_covers_browser_case_and_whitespace(self):
        self.assertTrue(s.has_add_link('<a href="  FDROIDREPOS://repo.collie.im/fdroid/repo/">Add</a>'))
        self.assertFalse(s.has_add_link('<a href="https://github.com/0cwa/collieim-android">Source</a>'))

    def test_relative_repository_links_resolve_against_approved_origin(self):
        for href in ('/fdroid/repo/?fingerprint='+'A'*64,'//repo.collie.im/fdroid/repo/?fingerprint='+'A'*64):
            with self.subTest(href=href):self.assertTrue(s.has_add_link('<a href="'+href+'">Add</a>'))
        self.assertFalse(s.has_add_link('<a href="/fdroid/repository-guide">Docs</a>'))
        self.assertFalse(s.has_add_link('<a href="//example.org/fdroid/repo/">Other</a>'))
    def test_reused_inactive_native_output_rejects_stale_qr_without_deletion(self):
        self.render('preview');out=self.root/'preview';png=(out/'add-repository.png').read_bytes();html=(out/'index.html').read_bytes()
        for state in ('inactive','native'):
            with self.assertRaisesRegex(ValueError,'existing QR'):s.render(out,'https://repo.collie.im/fdroid/repo/','a'*64,'b'*64,'https://github.com/0cwa/collieim-android/releases/download/v1/collie.apk',state=state)
            self.assertEqual((out/'add-repository.png').read_bytes(),png);self.assertEqual((out/'index.html').read_bytes(),html)
    def test_displayed_manual_address_includes_full_pinned_fingerprint(self):
        self.render('preview');text=(self.root/'preview/index.html').read_text();pinned=s.links('https://repo.collie.im/fdroid/repo/','a'*64)['https']
        self.assertIn('>'+pinned+'</a>',text)

    def test_active_page_shows_repository_url_and_deep_link_with_icon_only_copy(self):
        self.render('preview');text=(self.root/'preview/index.html').read_text();urls=s.links('https://repo.collie.im/fdroid/repo/','a'*64)
        self.assertIn('<code id="repo-url"><a href="'+urls['https']+'">'+urls['https']+'</a></code>',text)
        self.assertIn('<code id="repo-deep"><a href="'+urls['deep']+'">'+urls['deep']+'</a></code>',text)
        self.assertIn('data-copy-source="repo-url"',text);self.assertIn('aria-label="Copy repository address with fingerprint"',text)
        self.assertEqual(text.count('class="copy-icon"'),2);self.assertNotIn('class="copy-verification"',text)
        css=(s.ROOT/'assets/site.css').read_text();self.assertIn('.copy-icon{',css);self.assertIn('.copy-icon:focus-visible{',css);self.assertIn('background:none',css)

    def test_verification_shows_canonical_package_and_signer_with_accessible_copy_fallback(self):
        self.render('preview');text=(self.root/'preview/index.html').read_text();signer=':'.join(binary_repo.APK_CERTIFICATE.upper()[i:i+2] for i in range(0,64,2))
        self.assertIn('<section class="verification" id="verification"',text)
        self.assertIn('<a href="#verification">Verification</a>',text)
        self.assertIn('<h2 id="verification-title">Verification</h2>',text)
        self.assertIn('>im.collie.app</code>',text);self.assertIn('>'+signer+'</code>',text)
        self.assertIn('aria-label="Copy package and APK signing SHA256"',text)
        self.assertIn('aria-describedby="verification-copy-status"',text)
        self.assertIn('role="status" aria-live="polite"',text)
        self.assertIn('aria-label="Verification details selected for manual copying"',text)
        script=(s.ROOT/'assets/site.js').read_text();self.assertIn('navigator.clipboard.writeText',script);self.assertIn('fallback.select()',script);self.assertIn(r"const copyText = packageValue + '\n' + signerValue;",script)
        self.assertTrue((self.root/'preview/assets/site.js').is_file())

    def test_unified_page_displays_one_repo_and_distinct_package_signers(self):
        import channel_profile as channels
        output = self.root / 'unified'
        s.render(output, channels.REPOSITORY_URL, channels.REPOSITORY_CERTIFICATE,
                 channels.STABLE.apk_certificate,
                 'https://github.com/0cwa/collieim-android/releases/download/v1/collie.apk',
                 state='active', include_trailblazer=True)
        text = (output / 'index.html').read_text()
        self.assertEqual(text.count('src="add-repository.png"'), 1)
        self.assertIn('>Add repository</a>', text)
        self.assertIn(channels.REPOSITORY_URL + '?fingerprint=' + channels.REPOSITORY_CERTIFICATE.upper(), text)
        self.assertNotIn('/fdroid/beta/repo', text)
        for profile, label in ((channels.STABLE, 'Collie (Stable)'), (channels.BETA, 'Collie TrailBlazer (Beta)')):
            signer = ':'.join(profile.apk_certificate.upper()[i:i+2] for i in range(0, 64, 2))
            self.assertIn(f'{label} APK signing SHA-256</dt>', text)
            self.assertIn(f'>{profile.package}</code>', text)
            self.assertIn(f'>{signer}</code>', text)

    def test_companion_verification_is_reachable_and_does_not_claim_feed_versions(self):
        import channel_profile as channels
        for state in ('native', 'inactive', 'preview', 'active'):
            with self.subTest(state=state):
                self.render(state)
                text = (self.root/state/'index.html').read_text()
                self.assertIn('<a href="#verification">Verification</a>', text)
                section = text.split('<section class="verification" id="verification"', 1)[1].split('</section>', 1)[0]
                for profile, url in ((channels.SPEECHDOG, 'https://github.com/0cwa/SpeechDog/releases'),
                                     (channels.COLLIEGLOT, 'https://github.com/0cwa/Collieglot/releases')):
                    signer = ':'.join(profile.apk_certificate.upper()[i:i+2] for i in range(0, 64, 2))
                    self.assertIn(f'{profile.app_title} package</dt><dd><code>{profile.package}</code>', section)
                    self.assertIn(f'{profile.app_title} APK signing SHA-256</dt><dd><code>{signer}</code>', section)
                    self.assertIn(f'href="{url}"', section)
                self.assertIn('may differ from GitHub releases or be unavailable', section)
                self.assertIn('copy button copies Collie’s package and signer', section)

    def test_verification_defaults_to_canonical_signer_when_input_omits_it(self):
        s.render(self.root/'inactive','https://repo.collie.im/fdroid/repo/','a'*64,None,'https://github.com/0cwa/collieim-android/releases/download/v1/collie.apk',state='inactive')
        text=(self.root/'inactive/index.html').read_text();signer=':'.join(binary_repo.APK_CERTIFICATE.upper()[i:i+2] for i in range(0,64,2))
        self.assertIn('>im.collie.app</code>',text);self.assertIn('>'+signer+'</code>',text)

    def test_noncanonical_backslash_control_and_base_forms_fail_closed(self):
        for href in (r'/fdroid\repo/?fingerprint=A',r'https://repo.collie.im\fdroid\repo/?fingerprint=A','/fdroid/\nrepo/?fingerprint=A'):
            with self.subTest(href=href),self.assertRaisesRegex(ValueError,'noncanonical'):s.has_add_link('<a href="'+href+'">Add</a>')
        with self.assertRaisesRegex(ValueError,'approved base'):s.has_add_link('<base href="https://example.org/"><a href="/fdroid/repo/">Add</a>')
