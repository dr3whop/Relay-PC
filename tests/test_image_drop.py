"""Public image drops over simulated DNS, TCP and TLS. No external requests."""
from io import BytesIO
from threading import Event
from unittest import TestCase, mock

import image_drop as drop
from tests.test_vision_images import raster


_URL = "https://pictures.example.org/photo?width=640"
_PNG = raster()


def answer(ip):
    family = drop.socket.AF_INET6 if ":" in ip else drop.socket.AF_INET
    return family,drop.socket.SOCK_STREAM,drop.socket.IPPROTO_TCP,"",(ip,443)


class ImageDropTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(drop.os.environ,RELAY_OFFLINE="0"))
        self.resolve = self.enterContext(mock.patch.object(drop.socket,"getaddrinfo"))
        self.resolve.return_value = [answer("93.184.216.34")]
        self.socket = self.enterContext(mock.patch.object(drop.socket,"socket"))
        self.raw = self.socket.return_value
        self.raw.__enter__.return_value = self.raw
        self.context = self.enterContext(mock.patch.object(drop.ssl,"create_default_context"))
        self.wrap = self.context.return_value.wrap_socket
        self.tls = self.wrap.return_value

    def reply(self,raw=_PNG,mime="image/png",status=200,headers=""):
        wire = f"HTTP/1.1 {status} Test\r\nContent-Type: {mime}\r\n{headers}\r\n".encode()+raw
        self.tls.makefile.return_value = BytesIO(wire)

    def test_pin_one_public_peer_but_keep_domain_sni_host_and_query(self):
        self.reply(headers=f"Content-Length: {len(_PNG)}\r\n")
        name,raw = drop.fetch(_URL)
        self.assertRegex(name,r"^dropped-[0-9a-f]{16}\.png$")
        self.assertEqual(raw,_PNG)
        self.resolve.assert_called_once_with("pictures.example.org",443,type=drop.socket.SOCK_STREAM,
                                             proto=drop.socket.IPPROTO_TCP)
        self.raw.connect.assert_called_once_with(("93.184.216.34",443))
        self.context.assert_called_once_with()
        self.wrap.assert_called_once_with(self.raw,server_hostname="pictures.example.org")
        self.tls.sendall.assert_called_once()
        request = self.tls.sendall.call_args.args[0].decode()
        self.assertTrue(request.startswith("GET /photo?width=640 HTTP/1.1\r\n"))
        self.assertIn("Host: pictures.example.org\r\n",request)
        self.assertIn("Accept-Encoding: identity",request)
        self.assertNotRegex(request.lower(),r"cookie|authorization|referer|proxy")
        self.tls.close.assert_called_once()

    def test_public_ipv6_name_and_format_come_from_verified_data(self):
        self.resolve.return_value = [answer("2001:4860:4860::8888")]
        for fmt,ext in (("JPEG",".jpg"),("WEBP",".webp"),("GIF",".gif"),("BMP",".bmp")):
            raw = raster(fmt)
            self.reply(raw,"image/"+fmt.lower()+"; charset=binary",
                       headers='Content-Disposition: attachment; filename="other.txt"\r\n')
            name,data = drop.fetch("https://pictures.example.org/wrong.png")
            self.assertTrue(name.endswith(ext))
            self.assertEqual(data,raw)
        self.raw.connect.assert_called_with(("2001:4860:4860::8888",443))

    def test_private_or_credentialed_links_and_offline_rejected_before_dns(self):
        for url in (None,[],42,"","file:///C:/picture.png","http://pictures.example.org/photo",
                    "https://127.0.0.1/x","https://[::1]/x","https://localhost/x","https://host.lan/x",
                    "https://user:password@pictures.example.org/x","https://pictures.example.org:444/x",
                    "https://pictures.example.org//other.org/file","https://pictures.example.org/%0D%0Ax",
                    _URL+"&access_token=private",_URL+"&session=private",_URL+"&X-Amz-Signature=hidden",
                    _URL+"&auth%2554oken=private",_URL+"#fragment",_URL+"x"*1300,
                    "https://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fpictures.example.org%2Fx"):
            with self.subTest(url=url),self.assertRaisesRegex(ValueError,"public HTTPS"):
                drop.fetch(url)
        with mock.patch.dict(drop.os.environ,RELAY_OFFLINE="1"),self.assertRaisesRegex(ValueError,"offline"):
            drop.fetch(_URL)
        self.resolve.assert_not_called()
        self.socket.assert_not_called()

    def test_mixed_private_or_non_unicast_dns_never_opens_a_socket(self):
        for address in ("127.0.0.1","10.0.0.1","192.168.1.1","172.16.0.1","100.64.1.1","169.254.169.254",
                        "0.0.0.0","224.0.0.1","::","::1","::ffff:127.0.0.1","fd00::1","fe80::1","ff02::1",
                        "64:ff9b::a00:1","2002:c0a8:0101::","not-an-address"):
            self.resolve.return_value = [answer("93.184.216.34"),answer(address)]
            with self.subTest(ip=address),self.assertRaisesRegex(ValueError,"public HTTPS"):
                drop.fetch(_URL)
        self.socket.assert_not_called()

    def test_never_follows_redirect_or_accepts_html_svg_mislabeled_or_corrupt_bytes(self):
        for args in ((b"","text/html",302,"Location: https://pictures.example.org/file\r\n"),
                     (_PNG,"text/html"),(b"<svg/>","image/svg+xml"),(b"<html>","image/png"),
                     (_PNG,"image/jpeg"),(_PNG[:-1],"image/png"),(b"","image/gif"),
                     (_PNG,"image/png",200,"Content-Encoding: gzip\r\n")):
            with self.subTest(mime=args[1]),self.assertRaises(ValueError):
                self.resolve.reset_mock()
                self.tls.sendall.reset_mock()
                self.reply(*args)
                drop.fetch(_URL)
            self.resolve.assert_called_once()
            self.tls.sendall.assert_called_once()

    def test_oversized_or_truncated_fixed_and_unbounded_responses(self):
        for header in ("Content-Length: 8388609\r\n","Content-Length: 0\r\n",
                       "Content-Length: 8123\r\n","Content-Length: -2\r\n",
                       "Content-Length: 1\r\nTransfer-Encoding: chunked\r\n"):
            with self.subTest(header=header),self.assertRaises(ValueError):
                self.reply(headers=header)
                drop.fetch(_URL)
        with mock.patch.object(drop,"_LIMIT",len(_PNG)-1),self.assertRaisesRegex(ValueError,"8 MB"):
            self.reply()
            drop.fetch(_URL)

    def test_untrusted_certificate_never_sends_http_or_leaks_transport_error(self):
        self.wrap.side_effect = drop.ssl.SSLCertVerificationError("private transport detail")
        with self.assertRaisesRegex(ValueError,"securely") as error:
            drop.fetch(_URL)
        self.assertNotIn("private",str(error.exception))
        self.tls.sendall.assert_not_called()

    def test_late_dns_answer_cannot_connect_after_timeout(self):
        release = Event()
        def delayed(*args,**kwargs):
            release.wait(2)
            return [answer("93.184.216.34")]
        self.resolve.side_effect = delayed
        with mock.patch.object(drop,"_SECONDS",.05),mock.patch.object(drop,"_SLOTS",drop.BoundedSemaphore(1)):
            try:
                with self.assertRaisesRegex(ValueError,"timed out"):
                    drop.fetch(_URL)
                with self.assertRaisesRegex(ValueError,"still downloading"):
                    drop.fetch(_URL)
            finally:
                release.set()
                self.assertTrue(drop._SLOTS.acquire(timeout=1))
        self.socket.assert_not_called()
