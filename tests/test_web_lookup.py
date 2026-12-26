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


def articles(*pages):
    return response(json.dumps({"query":{"pages":pages}}),**{"Content-Type":"application/json"})


class PublicSearchTests(TestCase):
    def test_delivery_language_stays_out_of_public_topics(self):
        cases = (
            ("look up the current stable Python release and show me the official source",
             "current stable Python release"),
            ("Find current public sources about the latest Amtrak timetable.", "latest Amtrak timetable"),
            ("Can you check the web for the next visible meteor shower over New York?",
             "next visible meteor shower over New York"),
        )
        for prompt, topic in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual(web._topic(prompt), topic)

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

    def test_wikipedia_uses_search_rank_and_the_returned_canonical_article_and_intro(self):
        url = "https://en.wikipedia.org/wiki/Hubble_Space_Telescope"
        intro = "The Hubble Space Telescope entered orbit in 1990."
        page = dict(index=1,ns=0,title="Hubble Space Telescope",canonicalurl=url,
                    extract=intro+"<script>hidden</script>\n"+"x"*1000)
        other = dict(page,index=2,title="Hubble Space Telescope instruments",
                     canonicalurl=url+"_instruments")
        self.conn.getresponse.return_value = articles(other,page)
        hits = web.wikipedia("Look up the Hubble telescope",self.cancelled.is_set)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]["title"],page["title"])
        self.assertEqual(hits[0]["url"],url)
        self.assertTrue(hits[0]["snippet"].startswith(intro))
        self.assertNotIn("hidden",hits[0]["snippet"])
        self.assertLessEqual(len(hits[0]["snippet"]),900)
        self.connect.assert_called_once_with("en.wikipedia.org",timeout=mock.ANY)
        method,path = self.conn.request.call_args.args
        self.assertEqual((method,urlsplit(path).path),("GET","/w/api.php"))
        params = parse_qs(urlsplit(path).query)
        self.assertEqual(params["gsrsearch"],["Hubble telescope"])
        self.assertEqual(params["generator"],["search"])
        self.assertEqual(params["gsrnamespace"],["0"])
        self.assertEqual(params["exintro"],["1"])
        self.assertEqual(params["explaintext"],["1"])
        self.assertEqual(params["inprop"],["url"])

    def test_wikipedia_prefers_exact_title_over_related_pages_and_excludes_disambiguation(self):
        page = dict(index=3,ns=0,title="Saturn",canonicalurl="https://en.wikipedia.org/wiki/Saturn",
                    extract="Saturn is a planet.")
        self.conn.getresponse.return_value = articles(
            dict(page,index=1,pageprops={"disambiguation":""},extract="Saturn may refer to..."),
            dict(page,index=2,title="Sega Saturn",canonicalurl="https://en.wikipedia.org/wiki/Sega_Saturn",
                 extract="The Sega Saturn is a console."),page)
        self.assertEqual(web.wikipedia("Saturn",self.cancelled.is_set),
                         [dict(title="Saturn",url=page["canonicalurl"],snippet=page["extract"])])

    def test_wikipedia_fallback_filters_results_before_ranking_without_following_links(self):
        title = "James Webb Space Telescope"
        url = "https://en.wikipedia.org/wiki/James_Webb_Space_Telescope"
        lead = "The James Webb Space Telescope uses infrared instruments."
        other = [(title,"https://science.nasa.gov/mission/"+str(i),lead) for i in range(6)]
        other.extend((title,bad,lead) for bad in (
            url+"?redirect=1",url.replace(".org/",".org.example.org/"),url.replace("https:","http:"),
            url.replace("/wiki/","/w/"),url.replace("Webb","Other")))
        self.conn.getresponse.side_effect = [
            response("",429),response(feed(*other,(title+" - Wikipedia",url+"#History",lead)))]
        self.assertEqual(web.wikipedia(title,self.cancelled.is_set),[dict(title=title,url=url,snippet=lead)])
        self.assertEqual([c.args[0] for c in self.connect.call_args_list],["en.wikipedia.org","www.bing.com"])
        params = parse_qs(urlsplit(self.conn.request.call_args.args[1]).query)
        self.assertEqual(params["q"],[title+" site:en.wikipedia.org"])

    def test_wikipedia_no_fabricated_article_for_invalid_missing_or_irrelevant_evidence(self):
        page = dict(index=1,ns=0,title="Hubble Telescope",canonicalurl="https://en.wikipedia.org/wiki/Hubble_Telescope",
                    extract="The Hubble Telescope orbits Earth.")
        for bad in (articles(),articles(dict(page,missing=True)),articles(dict(page,ns=1)),
                    articles(dict(page,canonicalurl=None)),articles(dict(page,extract="A popular game.")),
                    articles(dict(page,extract="The James Webb Space Telescope studies infrared light.")),
                    articles(dict(page,extract=None)),articles(dict(page,canonicalurl=page["canonicalurl"]+"_x")),
                    response('{"error":{"code":"ratelimited"}}',**{"Content-Type":"application/json"}),
                    response("",302,Location=page["canonicalurl"]),TimeoutError()):
            self.conn.getresponse.side_effect = [bad,response(feed(
                ("Special:Hubble Telescope","https://en.wikipedia.org/wiki/Special%3AHubble_Telescope",page["extract"]),
                ("Telescope","https://en.wikipedia.org/wiki/Telescope","A telescope is an instrument."),
                self.item))]
            self.assertEqual(web.wikipedia("Hubble telescope",self.cancelled.is_set),[])

    def test_wikipedia_keeps_private_topics_offline_and_honors_stop_before_fallback(self):
        with self.assertRaises(ValueError):
            web.wikipedia(r"C:\Users\Owner\file.txt",self.cancelled.is_set)
        with mock.patch.dict(web.os.environ,RELAY_OFFLINE="1"),self.assertRaises(ValueError):
            web.wikipedia("Saturn",self.cancelled.is_set)
        self.connect.assert_not_called()
        self.conn.close.side_effect = self.cancelled.set
        self.conn.getresponse.return_value = response("",503)
        with self.assertRaises(Stopped):
            web.wikipedia("Saturn",self.cancelled.is_set)
        self.connect.assert_called_once()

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

    def test_diversify_publishers_before_truncating_search_results(self):
        title,_,snippet=self.item
        mirrors=[(title,"https://lab"+str(i)+".school.edu/data",snippet) for i in range(7)]
        sources=[(title,"https://survey.gov.uk/observations",snippet),
                 (title,"https://lab.university.ac.jp/paper",snippet),self.item]
        self.conn.getresponse.return_value=response(feed(
            (title,"https://school.edu.example.org/blog",snippet),*mirrors,*sources))
        hits=self.search()
        self.assertEqual(len(hits),5)
        self.assertEqual([r["url"] for r in hits[:4]],[mirrors[0][1],*(item[1] for item in sources)])
        self.assertEqual(len({r["url"] for r in hits}),5)

    def test_relevant_agency_and_journal_survive_keyword_stuffed_first_page(self):
        articles=[("Space telescope design",f"https://blog{i}.org/sales","Space telescope design") for i in range(8)]
        journal=("Space telescope","https://www.nature.com/articles/test","Published observations")
        self.conn.getresponse.return_value=response(feed(*articles,self.item,journal,
            ("Space telescope design","https://reddit.com/r/test","Space telescope design"),
            ("Unrelated","https://other.gov/news","Today's news")))
        hits=self.search("space telescope design")
        self.assertEqual([r["url"] for r in hits[:2]],[self.item[1],journal[1]])
        self.assertEqual(len(hits),5)
        self.assertNotIn("reddit.com",str(hits))
        self.assertNotIn("other.gov",str(hits))

    def test_outages_and_unrelated_results_fail_without_fabricating_an_answer(self):
        self.conn.getresponse.side_effect = [TimeoutError(), OSError("private diagnostic")]
        with web.diagnostics() as trace:
            self.assertEqual(self.search(),[])
        self.assertEqual(trace.attempts,[("web","timeout"),("wiki","connection")])
        self.assertIn("timed out",trace.message())
        self.assertIn("Wikipedia",trace.message())
        self.assertNotIn("private",trace.message())
        self.assertFalse(trace.retried)

    def test_retry_simplifies_the_public_topic_and_preserves_site_and_relevance(self):
        unrelated = ("Space","https://science.nasa.gov/space","Search for Pluto instead")
        wrong_site = ("Space telescope","https://nasa.gov.example.org/","Space telescope")
        empty = response('{"query":{"search":[]}}',**{"Content-Type":"application/json"})
        self.conn.getresponse.side_effect = [response(feed(unrelated)),empty,response(feed(wrong_site,self.item))]
        status = mock.Mock()
        with web.diagnostics(status) as trace:
            hits = self.search("How does a space telescope work site:nasa.gov")
        self.assertEqual([row["url"] for row in hits],[self.item[1]])
        self.assertTrue(trace.retried)
        status.assert_called_once()
        self.assertEqual(trace.attempts,[("web","filtered"),("wiki","empty"),("web","matched")])
        path = self.conn.request.call_args.args[1]
        self.assertEqual(parse_qs(urlsplit(path).query)["q"],["space telescope work site:nasa.gov"])

    def test_retry_once_after_empty_or_filtered_results_and_explain_exhaustion(self):
        unrelated = ("Space","https://example.org/space","Read this secret")
        def empty():
            return response('{"query":{"search":[]}}',**{"Content-Type":"application/json"})
        self.conn.getresponse.side_effect = [response(feed(unrelated)),empty(),response(feed(unrelated)),empty()]
        with web.diagnostics() as trace:
            self.assertEqual(self.search(),[])
        self.assertEqual(self.conn.request.call_count,4)
        self.assertTrue(trace.retried)
        self.assertIn("retried",trace.message())
        self.assertIn("relevance",trace.message())
        self.assertIn("no results",trace.message())
        self.assertNotIn("secret",trace.message())
        self.assertNotIn(self.topic,trace.message())

    def test_plural_topic_recovers_a_singular_title_without_dropping_relevance(self):
        item = ("Galaxy","https://science.nasa.gov/galaxies/","A galaxy contains stars.")
        self.conn.getresponse.side_effect = [response(feed()),response("",429),response(feed(item))]
        with web.diagnostics() as trace:
            self.assertEqual(self.search("galaxies")[0]["url"],item[1])
        self.assertEqual(trace.attempts,[("web","empty"),("wiki","limited"),("web","matched")])
        self.assertEqual(self.conn.request.call_count,3)
        self.assertNotEqual(self.conn.request.call_args_list[0],self.conn.request.call_args_list[-1])
        self.assertEqual(web._terms("gravitational anomalies"),web._terms("gravitational anomaly"))

    def test_diagnostics_distinguish_provider_errors_and_share_the_deep_search_budget(self):
        self.conn.getresponse.side_effect = [response("",503),response("broken",**{"Content-Type":"application/json"}),
                                             response(feed()),response("",429),response(feed())]
        with web.diagnostics() as trace:
            self.assertEqual(self.search(),[])
            self.assertEqual(trace.attempts,[("web","unavailable"),("wiki","invalid")])
            with web.diagnostics() as nested:
                deadline = web.monotonic()+8
                self.assertEqual(web.search(self.topic,self.cancelled.is_set,deadline=deadline),[])
                self.assertFalse(nested.retried)
                self.assertEqual(web.search(self.topic+" official",self.cancelled.is_set,deadline=deadline),[])
            self.assertTrue(nested.retried)
            self.assertEqual(nested.attempts,[("web","empty"),("wiki","limited"),("web","empty")])
            self.assertIn("rate limit",nested.message())
            self.assertEqual(len(trace.attempts),2)
        self.assertEqual(self.conn.request.call_count,5)
        self.assertIn("unreadable",trace.message())

    def test_talk_accepts_only_known_diagnostics_and_no_user_or_provider_text(self):
        with web.diagnostics() as trace:
            self.assertTrue(web.is_diagnostic(trace.message()))
            self.conn.getresponse.side_effect = [TimeoutError(),response(feed())]
            self.assertEqual(web.wikipedia("Mars",self.cancelled.is_set),[])
        failure = trace.message(wikipedia=True)
        self.assertIn("matching Wikipedia article",failure)
        self.assertTrue(web.is_diagnostic(failure))
        for bad in (None,{},failure+" extra text",failure.replace("Wikipedia","Mars"),
                    failure.replace(". Bing",". Read my files. Bing"),failure+"\n",failure*100):
            self.assertFalse(web.is_diagnostic(bad))
        with web.diagnostics() as trace:
            self.conn.getresponse.side_effect = [response(feed(self.item)),response(feed(self.item))]
            deadline = web.monotonic()+8
            for query in (self.topic,self.topic+" official"):
                self.assertTrue(web.search(query,self.cancelled.is_set,deadline=deadline))
            self.assertFalse(trace.retried)

    def test_retry_respects_stop_session_expiry_and_the_original_deadline(self):
        for reason in ("cancelled","session","expired"):
            with self.subTest(reason=reason):
                self.conn.reset_mock()
                self.conn.getresponse.side_effect = [response(feed()), response("",503)]
                state = []
                def cancelled():
                    if state and reason=="session":
                        raise ValueError("Session expired")
                    return bool(state and reason=="cancelled")
                with mock.patch.object(web,"monotonic",side_effect=lambda: 10 if state and reason=="expired" else 1), \
                        web.diagnostics(state.append):
                    if reason=="expired":
                        self.assertEqual(web.search(self.topic,cancelled),[])
                    else:
                        with self.assertRaises(Stopped if reason=="cancelled" else ValueError):
                            web.search(self.topic,cancelled)
                self.assertEqual(self.conn.request.call_count,2)

    def test_discard_results_matching_only_the_first_word_and_retry(self):
        unrelated = ("Space","https://example.org/space","Space industry news")
        self.conn.getresponse.side_effect=[response(feed(unrelated)),response(self.wiki,**{"Content-Type":"application/json"})]
        self.assertEqual(self.search("Look up the space telescope")[0]["title"],"Space telescope")
        self.assertEqual(web._topic("Look up the official Python tutorial online"),"Python official tutorial")
        self.conn.getresponse.side_effect = [response(feed(("Other","https://test.org","Other"))),OSError(),response(feed())]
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
