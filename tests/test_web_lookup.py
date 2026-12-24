"""Synthetic public search responses. No socket or external search needed."""
from html import escape
from io import BytesIO
import json
from threading import Event
from unittest import TestCase, mock
from urllib.parse import parse_qs, quote, urlsplit

import web_lookup as web
from model import Stopped


def feed(*items):
    return "<rss><channel>"+"".join(
        f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
        f"<description>{escape(snippet)}</description>"
        "<pubDate>Tue, 06 Jan 2026 14:09:00 GMT</pubDate></item>"
        for title,link,snippet in items)+"</channel></rss>"


def response(text,status=200,**headers):
    data = BytesIO(text.encode("utf-8"))
    headers.setdefault("Content-Type","application/rss+xml; charset=utf-8")
    return mock.Mock(status=status,getheader=headers.get,read1=data.read1)


class PublicSearchTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(web.os.environ,RELAY_OFFLINE="0"))
        self.connect = self.enterContext(mock.patch.object(web,"HTTPSConnection"))
        self.conn = self.connect.return_value
        self.cancelled = Event()
        self.topic = "space telescope"
        self.item = ("A space telescope","https://science.nasa.gov/mission/webb/","A telescope in space")
        self.wiki = json.dumps({"query":{"search":[{"title":"Space telescope",
                          "snippet":"A <span class='searchmatch'>space</span> telescope."}]}})

    def search(self,query=None):
        return web.search(query or self.topic,self.cancelled.is_set)

    def test_fixed_https_origin_normalized_prompt_and_no_result_fetch(self):
        self.conn.getresponse.return_value = response(feed(self.item))
        hits = self.search("Hey Relay, could you search the web for space telescope & star maps?")
        self.assertEqual(hits,[dict(zip(("title","url","snippet"),self.item))])
        self.connect.assert_called_once_with("www.bing.com",timeout=mock.ANY)
        self.conn.request.assert_called_once()
        method,path = self.conn.request.call_args.args
        self.assertEqual(method,"GET")
        self.assertEqual(urlsplit(path).path,"/search")
        self.assertEqual(parse_qs(urlsplit(path).query)["q"],["space telescope & star maps"])
        headers = self.conn.request.call_args.kwargs["headers"]
        self.assertFalse({"authorization","cookie","referer"} & {k.lower() for k in headers})
        self.conn.close.assert_called_once()

    def test_news_extracts_a_single_publisher_address_without_calling_the_tracker(self):
        redirect = "http://www.bing.com/news/apiclick.aspx?ref=abc&url="+quote(self.item[1],safe="")
        self.conn.getresponse.return_value = response(feed((self.item[0],redirect,self.item[2])))
        hits = self.search("Find me the latest space telescope news")
        self.assertTrue(self.conn.request.call_args.args[1].startswith("/news/search?"))
        self.assertEqual(hits[0]["url"],self.item[1])
        self.assertTrue(hits[0]["snippet"].startswith("2026-01-06"))
        self.connect.assert_called_once()

    def test_redirect_or_invalid_feed_uses_wikipedia_without_following_location(self):
        for bad in (response("",307,Location="https://outside.example/secret"),
                    response(feed(self.item),403), response(":bad xml"),
                    response(feed(self.item),**{"Content-Type":"text/html"}),
                    response(feed(self.item),**{"Content-Length":str(2*web._LIMIT)}),
                    response("x"*(web._LIMIT+1)),
                    response('<!DOCTYPE rss [<!ENTITY leak SYSTEM "file:///secret">]>'+feed(self.item))):
            self.connect.reset_mock()
            self.conn.getresponse.side_effect=[bad,response(self.wiki,**{"Content-Type":"application/json"})]
            hits = self.search()
            self.assertEqual([c.args[0] for c in self.connect.call_args_list],["www.bing.com","en.wikipedia.org"])
            self.assertEqual(hits,[dict(title="Space telescope",url="https://en.wikipedia.org/wiki/Space_telescope",
                                        snippet="A space telescope.")])
            self.assertEqual(self.conn.close.call_count,2)

    def test_private_queries_and_offline_mode_rejected_before_network(self):
        for query in (None,[],42,"  ","Google","Research ", "x"*513,"a\nb",
                      r"search for C:\Users\Owner\project",r"\\host\share\project",
                      "look up /home/user/file","open '%2fUsers%2fname'","https://name:pass@docs.example.org",
                      "http://localhost:8765/app","https://test.internal","https://host.ts.net",
                      "https://[::1]/","search 192.168.0.1","API key: abc","access_token=x",
                      "ghp_"+"f"*30,"member@example.org","Bearer tokenvalue","password is not-public"):
            with self.subTest(query=query),self.assertRaises(ValueError):
                web.search(query,self.cancelled.is_set)
        with mock.patch.dict(web.os.environ,RELAY_OFFLINE="1"),self.assertRaises(ValueError):
            self.search()
        self.connect.assert_not_called()

    def test_private_malformed_and_redirect_urls_are_removed_from_evidence(self):
        bad = ["file:///etc/hosts","javascript:alert(1)","http://example.com","https://user@host.org",
               "https://intranet.local/a","https://host.private","https://x.ts.net/","https://server/",
               "https://127.0.0.1/", "https://127.1/","https://[::1]/","https://localhost/",
               "https://127-0-0-1.nip.io/","https://host.org:1234","https://host.org/%0d%0a",
               "https://example.com/%3Cscript%3E","https://bing.com/ck/a?x=1","https://outside.com?next=abc",
               "https://example.org/?url=https%3A%2F%2Frandom.org",
               "http://www.bing.com/news/apiclick.aspx?url=http%3A%2F%2F127.0.0.1",
               "https://example.org/?token=private","https://example.org/"+("x"*1400)]
        self.conn.getresponse.return_value = response(feed(*[(self.item[0],url,self.item[2]) for url in bad],self.item))
        self.assertEqual([r["url"] for r in self.search()],[self.item[1]])

    def test_text_only_snippets_deduplicate_rank_and_bound_evidence(self):
        rows = [("Space","https://www.example.org/"+str(i),"A space telescope article.") for i in range(9)]
        rows += [("Unrelated","https://other.org","Article")]
        rows += [("<b>Space telescope</b>",self.item[1]+"#more",
                  "<style>private</style><script>alert(1)</script>Telescope "+"a"*400),self.item]
        self.conn.getresponse.return_value = response(feed(*rows))
        hits = self.search()
        self.assertEqual(len(hits),5)
        self.assertEqual(hits[0]["url"],self.item[1])
        self.assertEqual(len({item["url"] for item in hits}),5)
        self.assertEqual(hits[0]["title"],"Space telescope")
        self.assertTrue(hits[0]["snippet"].startswith("Telescope "))
        self.assertLessEqual(len(hits[0]["snippet"]),275)
        self.assertNotIn("alert",str(hits))

    def test_outages_and_unrelated_results_fail_without_fabricating_an_answer(self):
        self.conn.getresponse.side_effect = [TimeoutError(),response('{"query":{"search":[]}}',**{"Content-Type":"application/json"})]
        self.assertEqual(self.search(),[])

    def test_discard_results_matching_only_the_first_word_and_retry(self):
        unrelated = ("Space","https://example.org/space","Space industry news")
        self.conn.getresponse.side_effect=[response(feed(unrelated)),response(self.wiki,**{"Content-Type":"application/json"})]
        self.assertEqual(self.search("Look up the space telescope")[0]["title"],"Space telescope")
        self.assertEqual(web._topic("Look up the official Python tutorial online"),"Python official tutorial")
        self.conn.getresponse.side_effect = [response(feed(("Other","https://test.org","Other"))),OSError()]
        self.assertEqual(self.search(),[])

    def test_stop_during_delayed_connection_never_transmits_query(self):
        self.cancelled.set()
        with self.assertRaises(Stopped):
            self.search()
        self.connect.assert_not_called()
        self.cancelled.clear()
        release,closed = Event(),Event()
        def stall():
            self.cancelled.set()
            release.wait(2)
        self.conn.connect.side_effect=stall
        self.conn.close.side_effect=closed.set
        try:
            with self.assertRaises(Stopped):
                self.search()
        finally:
            release.set()
        self.assertTrue(closed.wait(1))
        self.conn.request.assert_not_called()
