"""Read simulated publisher pages without public network or a model."""
from datetime import date
from io import BytesIO
import socket
import ssl
from threading import BoundedSemaphore, Event
from unittest import TestCase, mock

from model import Stopped
import web_pages as pages


URL = "https://science.example.org/report?year=2026"
HTML = b"""<html><head><title>Space &amp; Science</title></head>
<body><nav>hidden menu</nav><style>hidden style</style>
<script>hidden script</script><template>hidden code</template>
<main><p>The Hubble <em>Space Telescope</em> orbits Earth and studies distant galaxies.</p>
<div hidden>hidden text</div><aside>hidden links</aside>
<p>Learn about <a href='https://other.org'>Hubble's discoveries</a> in deep space.</p>
</main><footer>hidden footer</footer></body></html>"""


def address(ip):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    return family,socket.SOCK_STREAM,socket.IPPROTO_TCP,"",(ip,443)


class PageTests(TestCase):

    def test_meteor_calendar_selects_the_first_dated_peak_at_or_after_cutoff(self):
        def card(name, peak, description):
            return (f'<article class="shower-card"><h2>{name}</h2>'
                    f'<p class="shower-description">{description}</p>'
                    f'<div>on peak night ({peak}).</div></article>')

        html = ("<title>Example meteor calendar</title>"
                + card("Past shower", "Dec 21–22, 2026", "An earlier December result.")
                + card("Spring shower", "Apr 21–22, 2027", "A later result.")
                + card("New Year shower", "Dec 31–Jan 1, 2027", "Timing favors western Europe.")
                + card("Winter shower", "Jan 3–4, 2027", "Visible in the northern hemisphere."))
        url = pages.METEOR_CALENDAR
        self.reply(html.encode())
        row = pages.read([url], "", self.cancel.is_set, meteor_since=date(2026, 12, 26))[url]
        self.assertIn("New Year shower. peak night (Dec 31–Jan 1, 2027)", row["snippet"])
        self.assertIn("Timing favors western Europe.", row["snippet"])
        self.assertNotIn("Past shower", row["snippet"])
        self.reply(html.encode())
        row = pages.read([url], "", self.cancel.is_set, meteor_since=date(2027, 1, 2))[url]
        self.assertIn("Winter shower. peak night (Jan 3–4, 2027)", row["snippet"])
        self.reply(html.encode())
        self.assertEqual(pages.read([url], "", self.cancel.is_set, meteor_since=date(2028, 1, 1)), {})

    def test_render_only_does_not_use_the_static_page(self):
        url = "https://example.org/dynamic"
        text = "The requested table loaded, with Ada Lovelace listed as its first author."
        with (mock.patch.dict(pages.os.environ, RELAY_DISABLE_TOOL_PROVISIONING="0"),
              mock.patch.object(pages, "_download") as static_read,
              mock.patch.object(pages, "fetch_rendered_page", return_value=("Example", text, "Ada Lovelace")) as render):
            result = pages.read([url], "", lambda: False, render_only=True)
            self.assertIn("browser-rendered", result[url]["title"])
            self.assertIn("Ada Lovelace", result[url]["snippet"])
            self.assertEqual(result[url]["renderedAuthor"], "Ada Lovelace")
            render.return_value = None
            self.assertEqual(pages.read([url], "", lambda: False, render_only=True), {})
        static_read.assert_not_called()
    def setUp(self):
        self.cancel = Event()
        self.enterContext(mock.patch.dict(pages.os.environ,RELAY_OFFLINE="0"))
        self.resolve = self.enterContext(mock.patch.object(socket,"getaddrinfo"))
        self.resolve.return_value = [address("93.184.216.34")]
        self.socket = self.enterContext(mock.patch.object(socket,"socket"))
        self.raw = self.socket.return_value
        self.raw.__enter__.return_value = self.raw
        self.context = self.enterContext(mock.patch.object(ssl,"create_default_context"))
        self.wrap = self.context.return_value.wrap_socket
        self.tls = self.wrap.return_value

    def reply(self,data=HTML,mime="text/html; charset=utf-8",status=200,headers=""):
        wire = f"HTTP/1.1 {status} Test\r\nContent-Type: {mime}\r\n{headers}\r\n".encode()+data
        self.tls.makefile.return_value = BytesIO(wire)

    def read(self,topic="Hubble Space Telescope"):
        return pages.read([URL],topic,self.cancel.is_set)

    def test_pins_one_public_peer_authenticates_domain_and_reads_visible_text_only(self):
        self.reply(headers=f"Content-Length: {len(HTML)}\r\n")
        row = self.read()[URL]
        self.assertEqual(row["title"],"Space & Science")
        self.assertIn("Space Telescope orbits Earth",row["snippet"])
        self.assertIn("Hubble's discoveries",row["snippet"])
        self.assertNotRegex(str(row),r"hidden|https|<em>")
        self.resolve.assert_called_once_with("science.example.org",443,type=socket.SOCK_STREAM,
                                            proto=socket.IPPROTO_TCP)
        self.raw.connect.assert_called_once_with(("93.184.216.34",443))
        self.context.assert_called_once_with()
        self.wrap.assert_called_once_with(self.raw,server_hostname="science.example.org")
        self.tls.sendall.assert_called_once()
        request = self.tls.sendall.call_args.args[0].decode()
        self.assertTrue(request.startswith("GET /report?year=2026 HTTP/1.1\r\n"))
        self.assertIn("Host: science.example.org\r\n",request)
        self.assertIn("Accept-Encoding: identity",request)
        self.assertNotRegex(request.lower(),r"cookie|authorization|referer|proxy")
        self.tls.close.assert_called_once()

    def test_direct_text_uses_introduction_search_finds_relevant_later_passages(self):
        data = (("An unrelated introduction. "*120)+"\n\n"
                "A distant star appears in this Hubble Space Telescope image of the nebula.").encode()
        self.reply(data,"text/plain")
        row = self.read("")[URL]
        self.assertEqual(row["title"],"science.example.org")
        self.assertTrue(row["snippet"].startswith("An unrelated introduction."))
        self.assertLessEqual(len(row["snippet"]),1250)
        self.reply(data,"text/plain")
        row = self.read()[URL]
        self.assertIn("image of the nebula",row["snippet"])
        self.assertNotIn("An unrelated introduction",row["snippet"])
        self.assertLessEqual(len(row["snippet"]),1250)
        self.reply()
        self.assertEqual(self.read("steam engine"),{})
        self.reply()
        self.assertEqual(self.read("space shuttle emergency landing"),{})

    def test_keeps_compact_table_rows_and_uses_title_for_context(self):
        self.reply(b"<title>Python downloads</title><p>Official production builds for Windows</p>"
                   b"<table><tr><th>Stable release</th><td>3.12.10</td></tr></table>")
        self.assertIn("Stable release 3.12.10",self.read("latest stable Python release")[URL]["snippet"])

    def test_duplicate_paragraphs_are_not_repeated(self):
        self.reply(b"<title>Python downloads</title>"+b"<p>Download Python releases for Windows and other systems.</p>"*5)
        snippet=self.read("Python releases")[URL]["snippet"]
        self.assertEqual(snippet.count("Download Python releases"),1)

    def test_main_article_prose_beats_linguistic_menus_and_related_headlines(self):
        intro = "The Hubble Space Telescope entered orbit during a space shuttle mission in 1990."
        second = "Hubble's Space Telescope instruments study distant galaxies and stars."
        for tag,role in (("article",""),("main",""),("div",' role="main"')):
            html = f"""<title>Hubble Space Telescope</title>
                <p>Browse our guides to the Hubble Space Telescope in all languages.</p>
                <{tag}{role}>
                  <div role="navigation"><p>Discover Hubble Space Telescope news in every language.</p></div>
                  <h1>Hubble Space Telescope</h1>
                  <ul>{"<li>Hubble Space Telescope language options</li>"*15}</ul>
                  <p>New Hubble Space Telescope Photos</p>
                  <div><p>{intro}</p></div>
                  <p>{second}</p>
                </{tag}>
                <p>Subscribe today for more Hubble Space Telescope news and views.</p>"""
            for topic in ("","Hubble Space Telescope"):
                with self.subTest(tag=tag,topic=topic):
                    self.reply(html.encode())
                    passage = self.read(topic)[URL]["snippet"]
                    self.assertTrue(passage.startswith(intro),passage)
                    self.assertIn(second,passage)
                    self.assertNotRegex(passage,"Browse|Discover|language|Photos|Subscribe")

    def test_role_main_preserves_table_when_no_long_prose(self):
        self.reply(b"<div>Unrelated menu</div><div role='main'>"
                   b"<table><tr><td>Stable Python release</td><td>3.12.10 for Windows and macOS</td></tr>"
                   b"</table></div>")
        row = self.read("stable Python release")[URL]
        self.assertIn("3.12.10",row["snippet"])
        self.assertNotIn("menu",row["snippet"])

    def test_direct_page_prefers_a_visible_labeled_paper_abstract(self):
        html = b"""<title>Acorn motion study</title><div id="content">
            <blockquote aria-hidden="true" class="abstract">Abstract: Hidden material is never evidence.</blockquote>
            <blockquote class="abstract mathjax"><span class="descriptor">Abstract:</span>
            Cameras recorded the motion of acorns as they rolled down three slopes.
            The steepest slope produced the fastest average motion.
            </blockquote></div>
            <p>The Project Lab accepts proposals from local schools.</p>"""
        self.reply(html)
        passage = self.read("")[URL]["snippet"]
        self.assertTrue(passage.startswith("Abstract: Cameras recorded"), passage)
        self.assertIn("fastest average motion", passage)
        self.assertNotRegex(passage, "Project Lab|Hidden")
        self.reply(html)
        self.assertIn("accepts proposals from local schools", self.read("Project Lab proposals")[URL]["snippet"])

    def test_current_release_prefers_the_visible_table_to_historical_prose(self):
        self.reply(b"""<title>Download Acorn</title><main>
            <p>Acorn versions before 2.7.5 are governed by our original support policy.</p>
            <h2>Acorn releases by version number</h2>
            <table><tr><th>Release version</th><th>Release date</th></tr>
            <tr><td>Acorn 4.3.2</td><td>December 8, 2026</td></tr></table>
            </main>""")
        snippet = self.read("today's Acorn stable release")[URL]["snippet"]
        self.assertIn("Acorn 4.3.2", snippet)
        self.assertIn("December 8, 2026", snippet)
        self.assertNotIn("2.7.5", snippet)

    def test_private_credentialed_or_malformed_urls_never_resolve(self):
        for bad in (None,[],"","file:///C:/data","http://example.org/","https://localhost",
                    "https://127.0.0.1/","https://[::1]/","https://local.intranet/",
                    "https://name:pass@host.org","https://sample.org:8080","https://sample.org//host.org",
                    "https://sample.org/%2Fhost.org","https://sample.org/%0D%0A",
                    URL+"&access_token=secret",URL+"&auth%2554oken=abc",URL+"&session=abc",
                    URL+"&X-Amz-Signature=key",URL+"#frag",URL+"&redirect=https://other.org",
                    URL+"&code=abc",URL+"x"*1200):
            with self.subTest(url=bad):
                self.assertFalse(pages.allowed(bad))
                self.assertEqual(pages.read([bad],"",self.cancel.is_set),{})
        with mock.patch.dict(pages.os.environ,RELAY_OFFLINE="1"),self.assertRaisesRegex(ValueError,"offline"):
            self.read()
        self.cancel.set()
        with self.assertRaises(Stopped):
            self.read()
        self.resolve.assert_not_called()

    def test_mixed_private_dns_and_bad_tls_send_nothing(self):
        for ip in ("127.0.0.1","192.168.0.1","169.254.169.254","::1","::ffff:127.0.0.1","ff02::1"):
            self.resolve.return_value = [address("93.184.216.34"),address(ip)]
            self.assertEqual(self.read(),{})
        self.socket.assert_not_called()
        self.resolve.return_value = [address("93.184.216.34")]
        self.wrap.side_effect = ssl.SSLCertVerificationError("transport error")
        self.assertEqual(self.read(),{})
        self.tls.sendall.assert_not_called()

    def test_no_redirects_compression_large_incomplete_or_unsupported_responses(self):
        for options in (dict(status=302,headers="Location: https://another.org/\r\n"),
                        dict(status=403),dict(mime="application/pdf"),dict(mime="image/svg+xml"),
                        dict(headers="Content-Encoding: gzip\r\n"),dict(headers="Content-Length: -1\r\n"),
                        dict(headers=f"Content-Length: {len(HTML)+1}\r\n"),
                        dict(headers="Content-Length: 99999999\r\n"),
                        dict(headers="Transfer-Encoding: chunked\r\nContent-Length: 100\r\n"),
                        dict(data=b"<script>secret</script>"),dict(data=b"\x00"*400)):
            with self.subTest(options=options):
                self.resolve.reset_mock()
                self.reply(**options)
                self.assertEqual(self.read(""),{})
                self.resolve.assert_called_once()
        with mock.patch.object(pages,"_LIMIT",len(HTML)-1):
            self.reply()
            self.assertEqual(self.read(),{})

    def test_reads_in_parallel_limits_work_and_preserves_order_despite_partial_failure(self):
        release = Event()
        urls = [f"https://example.org/article/{i}" for i in range(7)]
        def download(url,topic,remaining):
            if url==urls[0]:
                if not release.wait(1):
                    raise TimeoutError()
            elif url==urls[1]:
                release.set()
                raise OSError()
            return dict(title=url,snippet="plain text")
        with mock.patch.object(pages,"_download",side_effect=download) as fetch:
            rows=pages.read([urls[0],*urls],"",self.cancel.is_set)
        self.assertEqual(list(rows),[urls[i] for i in (0,2,3,4)])
        self.assertEqual(fetch.call_count,5)

    def test_stop_or_timeout_during_dns_does_not_allow_late_connect(self):
        for stop in (True,False):
            release = Event()
            def delayed(*args,**kwargs):
                if stop:
                    self.cancel.set()
                release.wait(2)
                return [address("93.184.216.34")]
            self.resolve.side_effect = delayed
            self.cancel.clear()
            with mock.patch.object(pages,"_SECONDS",.2),mock.patch.object(pages,"_SLOTS",BoundedSemaphore(1)):
                try:
                    if stop:
                        with self.assertRaises(Stopped):
                            self.read()
                    else:
                        self.assertEqual(self.read(),{})
                    if not stop:
                        self.assertEqual(self.read(),{})
                finally:
                    release.set()
                    self.assertTrue(pages._SLOTS.acquire(timeout=1))
            self.socket.assert_not_called()
