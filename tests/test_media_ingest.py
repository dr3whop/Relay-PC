import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from media_ingest import extract_fast_pdf_markdown, extract_video_transcript


class VideoTranscriptTests(unittest.TestCase):
    def setUp(self):
        self.downloader = Mock()
        self.youtube_dl = MagicMock()
        self.youtube_dl.return_value.__enter__.return_value = self.downloader
        self.request = Mock(return_value=object())
        self.modules = {
            "yt_dlp": SimpleNamespace(YoutubeDL=self.youtube_dl),
            "yt_dlp.networking": SimpleNamespace(Request=self.request),
            "yt_dlp.networking.exceptions": SimpleNamespace(RequestError=ConnectionError),
        }
        mock_imports = patch.dict(sys.modules, self.modules)
        mock_imports.start()
        self.addCleanup(mock_imports.stop)
        self.url = "https://www.youtube.com/watch?v=example"

    def test_downloads_only_the_preferred_caption_track(self):
        self.downloader.extract_info.return_value = {
            "title": "Relay tutorial",
            "subtitles": {
                "es": [{"ext": "vtt", "data": "ignored"}],
                "en": [{"ext": "vtt", "url": "https://example.com/captions",
                        "http_headers": {"Referer": self.url}}],
            },
            "automatic_captions": {"en": [{"ext": "vtt", "data": "ignored"}]},
        }
        caption = io.BytesIO(
            b"\xef\xbb\xbfWEBVTT\r\n\r\nNOTE annotation\r\nIgnored\r\n\r\n"
            b"cue1\r\n00:01.250 --> 00:02.900 align:start\r\n"
            b"<c>Open</c> &amp;\r\nselect <00:01.300><b>File</b>.\r\n\r\n"
            b"00:02.900 --> 00:04.000\r\nOpen &amp; select File.\r\n\r\n"
            b"01:02:03.004 --> 01:02:05.000\r\nSave.\r\n"
        )
        self.downloader.urlopen.return_value = caption

        self.assertEqual(extract_video_transcript(self.url),
                         "# Relay tutorial\n\n## Transcript\n\n"
                         "- [00:00:01.250] Open \\& select File.\n"
                         "- [01:02:03.004] Save.\n")
        self.downloader.extract_info.assert_called_once_with(self.url, download=False)
        self.assertTrue(self.youtube_dl.call_args.args[0]["skip_download"])
        self.request.assert_called_once_with(
            "https://example.com/captions", headers={"Referer": self.url})
        self.downloader.urlopen.assert_called_once_with(self.request.return_value)
        self.assertTrue(caption.closed)

    def test_falls_back_to_inline_automatic_json3(self):
        self.downloader.extract_info.return_value = {
            "subtitles": {"en": [{"ext": "vtt", "url": "https://example.com/unavailable"}]},
            "automatic_captions": {"en": [
                {"ext": "json3", "data": '{"events":[{"id":1},{"tStartMs":500,'
                                          '"segs":[{"utf8":"Try "},{"utf8":"again."}]}]}'},
            ]},
        }
        self.downloader.urlopen.side_effect = ConnectionError("Caption unavailable")

        self.assertIn("- [00:00:00.500] Try again.", extract_video_transcript(self.url))

    def test_reports_missing_or_unsupported_captions(self):
        self.downloader.extract_info.return_value = {
            "subtitles": {"live_chat": [{"ext": "json3"}], "en": [{"ext": "ttml"}]},
        }
        with self.assertRaisesRegex(ValueError, "No usable"):
            extract_video_transcript(self.url)
        self.downloader.urlopen.assert_not_called()

    def test_rejects_playlists(self):
        self.downloader.extract_info.return_value = {"entries": []}
        with self.assertRaisesRegex(ValueError, "single video"):
            extract_video_transcript(self.url)

    def test_missing_yt_dlp_only_affects_urls(self):
        with patch.dict(sys.modules, {"yt_dlp": None}):
            with self.assertRaisesRegex(RuntimeError, "Install yt-dlp"):
                extract_video_transcript(self.url)
            with tempfile.TemporaryDirectory() as directory:
                video = Path(directory) / "Guide.v2.mp4"
                video.touch()
                subtitle = video.with_name("Guide.v2.en.srt")
                subtitle.write_text(
                    "1\n00:00:02,003 --> 00:00:04,000\nStart here.\n"
                    "\n2\n00:00:05,000 --> 00:00:06,000\nNext step.\n", encoding="utf-8")

                expected = ("## Transcript\n\n- [00:00:02.003] Start here.\n"
                            "- [00:00:05.000] Next step.\n")
                self.assertEqual(extract_video_transcript(video), "# Guide.v2\n\n" + expected)
                self.assertEqual(extract_video_transcript(subtitle), "# Guide.v2.en\n\n" + expected)
        self.youtube_dl.assert_not_called()


class FastPdfTests(unittest.TestCase):
    def test_fitz_extracts_native_pages_in_order_and_closes_document(self):
        first = Mock()
        first.get_text.return_value = "  First page\nSecond line\n"
        second = Mock()
        second.get_text.return_value = " \n"
        document = MagicMock()
        document.needs_pass = False
        document.__iter__.return_value = iter((first, second))
        mock_open = MagicMock()
        mock_open.return_value.__enter__.return_value = document
        path = Path("Guide.pdf")

        with patch.dict(sys.modules, {"pymupdf": None, "fitz": SimpleNamespace(open=mock_open)}):
            self.assertEqual(extract_fast_pdf_markdown(path),
                             "# Guide\n\n## Page 1\n\nFirst page\nSecond line\n\n"
                             "## Page 2\n\n*No extractable text.*\n")
        mock_open.assert_called_once_with(path)
        first.get_text.assert_called_once_with("text", sort=True)
        second.get_text.assert_called_once_with("text", sort=True)
        mock_open.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_uses_pypdf_if_native_backend_is_missing(self):
        reader = Mock(return_value=SimpleNamespace(
            is_encrypted=False,
            pages=[SimpleNamespace(extract_text=lambda: "Fallback page")],
        ))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Guide.pdf"
            path.touch()
            with patch.dict(sys.modules, {
                "pymupdf": None, "fitz": None, "pypdf": SimpleNamespace(PdfReader=reader),
            }):
                self.assertIn("## Page 1\n\nFallback page", extract_fast_pdf_markdown(path))
            self.assertTrue(reader.call_args.args[0].closed)

    def test_reports_when_both_backends_are_missing(self):
        with patch.dict(sys.modules, {"pymupdf": None, "fitz": None, "pypdf": None}):
            with self.assertRaisesRegex(RuntimeError, "Install PyMuPDF or pypdf"):
                extract_fast_pdf_markdown("Guide.pdf")

    def test_native_reader_errors_are_not_hidden_by_fallback(self):
        native_open = Mock(side_effect=OSError("Cannot read PDF"))
        fallback = Mock()
        with patch.dict(sys.modules, {
            "pymupdf": SimpleNamespace(open=native_open),
            "pypdf": SimpleNamespace(PdfReader=fallback),
        }):
            with self.assertRaisesRegex(OSError, "Cannot read PDF"):
                extract_fast_pdf_markdown("Guide.pdf")
        fallback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
