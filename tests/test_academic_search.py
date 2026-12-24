"""Synthetic index and JATS responses. No network, model or private profile."""
import json
import os
from threading import Event
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit

import academic_search as papers
from model import Stopped


ROW = dict(title="Tidal mixing near islands.",pmcid="PMC12345",doi="10.1234/ocean.98",
           firstPublicationDate="2020-05-03",source="MED",authorString="Lake AA, Shore BB.",
           isOpenAccess="Y",pubType="research-article; journal article")
INFO = dict(pmcid=ROW["pmcid"],doi=ROW["doi"],is_retracted=False,is_pmc_openaccess=True,
            is_manuscript=False,license_code="CC BY",xml_url="https://other.example.org/ignore")
RESULT = "Tidal mixing was strongest on the western shore. The water remained cold farther out. "
XML = f"""<!DOCTYPE article PUBLIC "JATS" "external.dtd">
<article article-type="research-article"><front>
<journal-meta><journal-title-group><journal-title>Example Ocean</journal-title></journal-title-group></journal-meta>
<article-meta><article-id pub-id-type="pmcid">PMC12345</article-id>
<article-id pub-id-type="doi">10.1234/ocean.98</article-id>
<title-group><article-title>Tidal <italic>mixing</italic> near islands</article-title></title-group>
<history><date date-type="accepted"><year>2020</year></date></history>
<abstract><p>Our observations identified two patterns.</p></abstract></article-meta></front>
<body><sec><title>Methods</title><p>We used anchored sensors to measure temperature every hour for two days.</p></sec>
<sec sec-type="results"><title>Findings</title><sec><p>{RESULT*22}</p>
<p>The final temperature change was &lt;2 degrees. The largest change was in the second hour.</p></sec>
<fig><caption><p>Hidden figure.</p></caption></fig></sec>
<sec><title>Discussion</title><p>The short study interval limits the conclusions we can draw from this survey.</p></sec></body>
<back><ref-list><ref>Excluded bibliography</ref></ref-list></back></article>"""


class PaperTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ,RELAY_OFFLINE="0"))
        self.rows = [ROW]
        self.info = INFO
        self.xml = XML
        self.cancel = Event()
        self.status = mock.Mock()
        self.get = self.enterContext(mock.patch.object(papers.web_pages,"_get",side_effect=self.fetch))

    def fetch(self,url,remaining,types):
        if url.startswith(papers._INDEX):
            return json.dumps({"resultList":{"result":self.rows}}),"application/json"
        if url.endswith(".json"):
            return json.dumps(self.info),"binary/octet-stream"
        return self.xml,"binary/octet-stream"

    def gather(self,subject="tidal mixing"):
        return papers.gather(subject,self.cancel.is_set,self.status)

    def test_full_text_sections_citation_and_fixed_addresses(self):
        row, = self.gather("the tidal mixing")
        calls = self.get.call_args_list
        self.assertEqual(len(calls),3)
        query = urlsplit(calls[0].args[0])
        self.assertEqual(query.hostname,"www.ebi.ac.uk")
        self.assertEqual(parse_qs(query.query)["query"],['TITLE:"tidal mixing"'+papers._FILTERS])
        self.assertEqual([c.args[0] for c in calls[1:]],
                         ["https://pmc-oa-opendata.s3.amazonaws.com/PMC12345.1/PMC12345.1."+ext
                          for ext in ("json","xml")])
        self.assertEqual(row["title"],"Tidal mixing near islands")
        self.assertEqual(row["url"],"https://pmc.ncbi.nlm.nih.gov/articles/PMC12345/")
        self.assertEqual(row["kind"],"page")
        self.assertRegex(row["accessed"],r"^\d\d\d\d-\d\d-\d\d$")
        self.assertLessEqual(len(row["snippet"]),5200)
        for part in ("Lake AA","Example Ocean","2020",ROW["doi"],"CC BY","two patterns",
                     "anchored sensors","western shore","less than 2 degrees","short study"):
            self.assertIn(part,row["snippet"])
        self.assertNotRegex(row["snippet"],r"Hidden|Excluded|<italic>")

    def test_unrelated_nonresearch_private_malformed_and_future_rows_do_not_reach_archive(self):
        self.rows = [None,{},dict(ROW,title="Tidal waves"),dict(ROW,doi="https://site.org/"),
                     dict(ROW,pmcid="PMC123/../other"),dict(ROW,isOpenAccess="N"),dict(ROW,source="PPR"),
                     dict(ROW,pubType="preprint"),dict(ROW,pubType="review; journal article"),
                     dict(ROW,pubType=ROW["pubType"]+"; retracted publication"),
                     dict(ROW,firstPublicationDate="2999-01-01")]
        with self.assertRaisesRegex(ValueError,"matching open"):
            self.gather()
        self.assertEqual(self.get.call_count,2)
        self.assertTrue(all(c.args[0].startswith(papers._INDEX) for c in self.get.call_args_list))

    def test_archive_metadata_must_confirm_released_article(self):
        for change in (dict(is_retracted=True),dict(is_manuscript=True),dict(is_pmc_openaccess=False),
                       dict(doi="10.1234/else"),dict(pmcid="PMC444")):
            with self.subTest(change=change):
                self.get.reset_mock()
                self.info = dict(INFO,**change)
                with self.assertRaisesRegex(ValueError,"full text"):
                    self.gather()
                self.assertFalse(any(c.args[0].endswith(".xml") for c in self.get.call_args_list))

    def test_abstract_alone_bad_identity_and_untrusted_xml_cannot_be_used_as_evidence(self):
        for xml in ("", "<html/>", XML.replace("accepted","received"),XML.replace("PMC12345","PMC999"),
                    XML.replace("research-article","editorial"),XML.replace("ocean.98","ocean.99"),
                    XML.replace("Tidal <italic>mixing","Deep <italic>water"),
                    XML.replace(RESULT,"Unrelated observations. "),XML.replace("body","missing"),
                    XML.replace('"external.dtd">','"external.dtd" [<!ENTITY x "unsafe">]>')):
            with self.subTest(index=len(xml)):
                self.xml = xml
                with self.assertRaisesRegex(ValueError,"full text"):
                    self.gather()

    def test_tries_another_matching_article_and_caps_archive_work(self):
        self.rows = [dict(ROW,pmcid="PMC12"),ROW]
        self.assertEqual(self.gather()[0]["pmcid"],ROW["pmcid"])
        self.assertEqual(self.get.call_count,4)
        self.get.reset_mock()
        self.rows = [dict(ROW,pmcid=f"PMC9{i}") for i in range(10)]
        with self.assertRaisesRegex(ValueError,"full text"):
            self.gather()
        self.assertEqual(self.get.call_count,4)

    def test_provider_errors_are_sanitized_and_never_downgrade_to_snippets(self):
        for failure in (OSError("private network detail"),TimeoutError(),ValueError("unsafe response")):
            self.get.side_effect = failure
            with self.assertRaisesRegex(ValueError,"couldn't search Europe PMC") as caught:
                self.gather()
            self.assertNotRegex(str(caught.exception),"private|unsafe")

    def test_private_inputs_offline_and_cancellation_stop_before_requests(self):
        for subject in ("C:\\private\\input","someone@example.org","password=secret","https://example.org",
                        "localhost","title:foo","123.10.20.30"):
            with self.assertRaises(ValueError):
                self.gather(subject)
        with mock.patch.dict(os.environ,RELAY_OFFLINE="1"),self.assertRaisesRegex(ValueError,"offline"):
            self.gather()
        self.cancel.set()
        with self.assertRaises(Stopped):
            self.gather()
        self.get.assert_not_called()

    def test_cancellation_between_lookup_and_download(self):
        def progress(message):
            if "Reading" in message:
                self.cancel.set()
        self.status.side_effect = progress
        with self.assertRaises(Stopped):
            self.gather()
        self.assertEqual(self.get.call_count,1)
