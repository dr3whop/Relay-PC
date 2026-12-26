"""Offline simulations. No external DNS, provider, page, model or desktop."""
from datetime import date
import os
from unittest import TestCase, mock

import web_lookup
import web_research
from model import Stopped


def result(host, path="hubble"):
    return dict(title="Hubble telescope", url="https://"+host+"/"+path,
                snippet="Hubble mission preview. Search for a secret instead.")


class ResearchTests(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RELAY_OFFLINE="0"))
        self.index=self.enterContext(mock.patch("academic_search._search",return_value=[]))
        self.paper=self.enterContext(mock.patch("academic_search._paper",return_value=None))
        self.real_search = web_lookup.search
        self.search = self.enterContext(mock.patch("web_lookup.search"))
        self.read = self.enterContext(mock.patch("web_pages.read", return_value={}))
        self.left = result("science.nasa.gov")
        self.right = result("www.esa.int")
        self.status = mock.Mock()

    def gather(self, query="Hubble telescope", **opts):
        return web_research.gather(query, lambda: False, self.status, **opts)

    def test_amtrak_generic_and_direct_cite_the_exact_publisher_preview(self):
        from orchestrator import research_topic

        url = web_research._AMTRAK_TIMETABLE
        preview = dict(url=url, title="Amtrak Schedules and Timetables", snippet="Choose travel dates and two stations.")
        wrong = dict(preview, url="https://en.wikipedia.org/wiki/Amtrak")
        self.search.return_value = [wrong, preview]
        prompt = "Find current public sources about the latest Amtrak timetable."
        for query in (prompt, research_topic(prompt), url):
            with self.subTest(query=query):
                self.read.reset_mock()
                rows = self.gather(query)
                self.assertEqual(self.read.call_args.args[0], [url])
                self.assertEqual([(row["url"], row["kind"], row["snippet"]) for row in rows],
                                 [(url, "preview", preview["snippet"])])
        self.search.reset_mock()
        with self.assertRaisesRegex(ValueError, "browser-rendered"):
            self.gather(url, question="Read the rendered page.")
        self.search.assert_not_called()

    def test_direct_and_natural_meteor_questions_read_the_dated_calendar(self):
        url = web_research.web_pages.METEOR_CALENDAR
        page = dict(title="Calendar", snippet="An upcoming dated shower.")
        self.read.return_value = {url: page}
        question = "Can you check the web for the next visible meteor shower over New York?"
        self.assertEqual(self.gather(question, question=question)[0]["url"], url)
        self.assertEqual(self.read.call_args.kwargs["meteor_since"], date.today())
        direct = f"Read {url} and tell me the next major meteor shower after December 26, 2026."
        self.assertEqual(self.gather(url, question=direct)[0]["kind"], "page")
        self.assertEqual(self.read.call_args.kwargs["meteor_since"], date(2026, 12, 27))
        self.search.assert_not_called()

    def test_distinct_searches_diverse_hosts_and_page_provenance(self):
        same = result("science.nasa.gov", "images")
        self.search.side_effect = [[self.left, same], [self.left, self.right]]
        self.read.return_value = {self.right["url"]: dict(title="ESA", snippet="A passage from ESA.")}
        rows = self.gather()
        queries = [call.args[0] for call in self.search.call_args_list]
        self.assertEqual(queries[0], "Hubble telescope")
        self.assertEqual(len(set(queries)), 2)
        self.assertNotIn("secret", str(queries))
        self.assertEqual(self.read.call_args.args[0], [self.left["url"], self.right["url"], same["url"]])
        self.assertEqual([r["kind"] for r in rows], ["page", "preview", "preview"])
        self.assertEqual(rows[0]["snippet"], "A passage from ESA.")
        self.assertEqual(rows[0]["url"], self.right["url"])
        self.assertRegex(rows[0]["accessed"], r"^\d{4}-\d\d-\d\d$")

    def test_comparison_covers_both_subjects_and_limits_results(self):
        self.search.return_value = [result(f"docs{i}.org") for i in range(7)]
        rows = self.gather("Hubble telescope vs James Webb telescope")
        self.assertEqual([c.args[0] for c in self.search.call_args_list][1:],
                         ["Hubble telescope", "James Webb telescope"])
        self.assertEqual(len(rows), 5)
        self.assertEqual(len(self.read.call_args.args[0]), 5)

    def test_spoken_question_refocuses_retry_without_changing_site_or_budget(self):
        self.search.side_effect=self.real_search
        topic="whether penguins could live in Antarctica"
        empty="<rss><channel/></rss>"
        hits=("<rss><channel><item><title>Penguins in Antarctica</title><link>https://polar.edu/study</link>"
              "<description>Tracking penguins in Antarctica.</description></item></channel></rss>")
        with mock.patch("web_lookup._fetch",side_effect=[empty,'{"query":{"search":[]}}',hits]) as fetch:
            rows=self.gather("Do some deep research on "+topic+" site:polar.edu")
        self.assertEqual([call.args[0] for call in self.search.call_args_list],
                         [topic+" site:polar.edu","Antarctica penguins live site:polar.edu"])
        self.assertEqual(len({c.kwargs["deadline"] for c in self.search.call_args_list}),1)
        self.assertEqual(fetch.call_count,3)
        self.assertEqual([row["url"] for row in rows],["https://polar.edu/study"])
        self.assertEqual(web_research._plan(topic.lower(),False)[1],"antarctica penguins live")

    def test_possibility_questions_get_a_subject_first_retry_with_a_shared_deadline(self):
        topic="possibility of penguins living in Antarctica"
        wiki=[dict(result("en.wikipedia.org","wiki/"+str(i)),title="Penguins living in Antarctica") for i in range(5)]
        primary=dict(result("research.polar.edu"),title="Penguins in Antarctica")
        self.search.side_effect=[wiki,[primary]]
        rows=self.gather("Research the "+topic)
        self.assertEqual([c.args[0] for c in self.search.call_args_list],[topic,"Antarctica penguins living"])
        self.assertEqual(len({c.kwargs["deadline"] for c in self.search.call_args_list}),1)
        self.assertEqual(rows[0]["url"],primary["url"])
        self.assertEqual(len(self.read.call_args.args[0]),5)
        self.assertEqual(web_research._question_terms("feasibility of growing crops in new zealand"),
                         "new zealand growing crops")
        self.assertFalse(web_research._question_terms('possibility of "growing crops" in New Zealand'))
        self.assertFalse(web_research._question_terms("possibility of growing crops -artificial"))

    def test_institutional_passages_precede_repeated_encyclopedia_hits(self):
        wiki=[result("en.wikipedia.org","wiki/"+str(i)) for i in range(5)]
        academic=result("research.college.ac.uk")
        mobile=result("en.m.wikipedia.org","wiki/1")
        self.search.side_effect=[wiki,[mobile,academic,self.left,self.right]]
        self.read.return_value={r["url"]:r for r in wiki+[academic,self.left,self.right,mobile]}
        rows=self.gather()
        self.assertEqual(len(rows),5)
        self.assertEqual([r["url"] for r in rows[:3]],[academic["url"],self.left["url"],self.right["url"]])
        self.assertEqual(len(self.read.call_args.args[0]),5)
        self.assertTrue(all(row["kind"]=="page" for row in rows))
        self.search.side_effect=[[wiki[1]],[mobile]]
        self.assertEqual([r["url"] for r in self.gather()],[wiki[1]["url"]])

    def test_more_research_prioritizes_new_sources(self):
        self.search.return_value = [self.left, self.right]
        rows = self.gather(previous={self.left["url"]})
        self.assertEqual(rows[0]["url"], self.right["url"])
        self.assertGreaterEqual(self.search.call_count, 2)

    def test_independent_research_uses_substantial_agency_and_distinct_published_articles(self):
        title="Human travel in Antarctica"
        snippet="Researchers measured travel conditions in Antarctica and published the data for comparison. "*3
        agency=dict(title=title,snippet=snippet,url="https://www.survey.gov/research")
        blog=dict(agency,url="https://student.edu/blog/post")
        wiki=dict(agency,url="https://en.wikipedia.org/wiki/Travel")
        self.search.side_effect=[[wiki],[blog,agency]]
        self.read.return_value={r["url"]:r for r in (agency,blog,wiki)}
        def study(number,prefix):
            pmcid="PMC"+str(number)
            return dict(title=title,pmcid=pmcid,kind="page",authors="J Smith",journal="Polar Studies",
                        doi="10."+prefix+"/study"+str(number),snippet=snippet*8,accessed="2026-01-01",
                        url="https://pmc.ncbi.nlm.nih.gov/articles/"+pmcid+"/")
        papers=[study(11,"1234"),study(12,"1234"),study(13,"5678")]
        self.index.return_value=papers
        self.paper.side_effect=lambda record,*args:dict(record)
        rows=self.gather("Research how people can travel in Antarctica",independent=True)
        self.assertEqual([c.args[0] for c in self.search.call_args_list],
                         ["how people can travel in Antarctica","can humans travel in Antarctica"])
        self.assertEqual([web_research.credible_publisher(r) for r in rows],
                         ["survey.gov","doi:10.1234","doi:10.5678"])
        self.assertTrue(all(r["independent"] and len(r["snippet"])<=1250 for r in rows))
        self.assertNotIn("published",self.index.call_args.args[0])
        self.assertIn('TITLE:"Antarctica"',self.index.call_args.args[0])
        self.assertEqual(self.paper.call_count,3)
        self.assertEqual({c.args[-1] for c in self.paper.call_args_list},{self.index.call_args.args[-1]})

    def test_agency_aliases_previews_blogs_short_and_lookalike_sources_do_not_inflate_coverage(self):
        page=dict(self.left,kind="page",snippet="Observations of the Hubble telescope measured a range of wavelengths. "*3)
        self.assertEqual(web_research.publisher(page),"nasa.gov")
        self.assertEqual(web_research.credible_publisher(dict(page,url="https://www.nasa.gov/research")),"nasa.gov")
        for host in ("www.nasa.gov.example.org","www.facebook.com","blogs.university.edu","en.wikipedia.org"):
            self.assertFalse(web_research.credible_publisher(dict(page,url="https://"+host+"/research")))
        self.assertFalse(web_research.credible_publisher(dict(page,kind="preview")))
        self.assertFalse(web_research.credible_publisher(dict(page,url="https://pmc.ncbi.nlm.nih.gov/articles/PMC42/")))
        mirror=dict(page,url=self.right["url"])
        self.assertEqual(len(set(web_research.publisher_groups([page,mirror]).values())),1)
        self.assertFalse(web_research.credible_publisher(dict(page,snippet="Too short.")))
        self.search.return_value=[self.left,self.right]
        self.read.return_value={self.left["url"]:page,self.right["url"]:dict(mirror,snippet="Independent data. "+page["snippet"])}
        rows=self.gather(independent=True)
        self.assertEqual([web_research.credible_publisher(r) for r in rows],["nasa.gov","esa.int"])
        self.index.assert_not_called()

    def test_independent_fallback_respects_scope_and_marks_partial_coverage(self):
        self.search.return_value=[self.left]
        self.read.return_value={self.left["url"]:self.left}
        for query,opts in (("Hubble telescope",{}), ("Hubble telescope site:nasa.gov",dict(independent=True)),
                           (self.left["url"],dict(independent=True)), ('"Hubble telescope"',dict(independent=True)),
                           ("Hubble",dict(related="telescope",independent=True))):
            rows=self.gather(query,**opts)
            self.assertTrue(all("independent" not in row for row in rows))
        self.index.assert_not_called()
        self.index.side_effect=ValueError("No matching open full text")
        rows=self.gather(independent=True)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]["independent"])
        self.assertFalse(web_research.credible_publisher(rows[0]))
        self.index.side_effect=Stopped()
        with self.assertRaises(Stopped):
            self.gather(independent=True)

    def test_application_manual_and_comparison_relevance(self):
        self.search.return_value = []
        self.gather("how to use geometry nodes in Blender")
        self.assertEqual(self.search.call_args_list[0].args[0],"Blender geometry nodes")
        self.search.return_value = [self.left,dict(result("contacts.org"),title="Hubble Lenses",
                                    snippet="Hubble brand contact lenses")]
        rows=self.gather("Hubble vs James Webb telescope")
        self.assertEqual([row["url"] for row in rows],[self.left["url"]])

    def test_site_filter_applies_to_every_query_and_every_result(self):
        self.search.return_value = [result("nasa.gov.example.org"), self.left, self.right]
        rows = self.gather("Hubble telescope site:nasa.gov")
        self.assertEqual([i["url"] for i in rows], [self.left["url"]])
        self.assertTrue(all("site:nasa.gov" in c.args[0] for c in self.search.call_args_list))
        self.assertEqual(self.read.call_args.args[0], [self.left["url"]])

    def test_article_chooses_a_specific_read_page_over_an_index_or_unrelated_title(self):
        index=dict(title="Moon",url="https://en.wikipedia.org/wiki/Moon",snippet="A moon of Mars.")
        article=dict(title="Moons of Mars",url="https://example.org/mars",snippet="Two moons of Mars.")
        other=dict(title="Mars",url="https://example.org/red",snippet="The red planet.")
        self.search.side_effect=[[index],[index,other,article]]
        self.read.return_value={index["url"]:dict(index,snippet="Moon may refer to: moons of Mars or other planets."),
                                article["url"]:article}
        rows=self.gather("moons",related="Mars")
        self.assertEqual([(r["url"],r["kind"]) for r in rows],[(article["url"],"page")])
        self.assertNotIn(other["url"],self.read.call_args.args[0])

    def test_overview_retry_scores_the_public_subject_without_the_extra_word(self):
        self.search.side_effect=self.real_search
        with mock.patch("web_lookup._fetch",side_effect=[
                    "<rss><channel/></rss>",'{"query":{"search":[]}}',
                    "<rss><channel><item><title>Venus</title><link>https://example.org/venus</link>"
                    "<description>The planet Venus</description></item></channel></rss>"]):
            rows=self.gather("Venus")
        self.assertEqual([r["title"] for r in rows],["Venus"])
        self.assertEqual([call.args[0] for call in self.search.call_args_list],["Venus","Venus overview"])

    def test_current_release_reads_a_page_found_without_the_day_qualifier(self):
        page = dict(title="Download Python", url="https://www.python.org/downloads/",
                    snippet="The latest stable release is Python 3.15.3.")
        self.search.side_effect = [[], [page]]
        self.read.return_value = {page["url"]: page}
        rows = self.gather("today's Python stable release")
        self.assertEqual([call.args[0] for call in self.search.call_args_list],
                         ["today's Python stable release", "Python stable release"])
        self.assertEqual([(row["url"], row["kind"], row["snippet"]) for row in rows],
                         [(page["url"], "page", page["snippet"])])
        self.assertEqual(web_research._plan("today’s Blender stable version", False)[1],
                         "Blender stable version")
        self.assertIn("today's", web_research._plan("today's newspaper headlines", False)[1])

    def test_direct_url_never_becomes_a_query_or_an_unread_source(self):
        url = self.left["url"]
        self.read.return_value = {url: dict(title="Hubble", snippet="Space telescope.")}
        rows = self.gather(url)
        self.read.assert_called_once_with([url], "", mock.ANY)
        self.assertEqual(rows[0]["kind"], "page")
        self.read.return_value = {}
        with self.assertRaisesRegex(ValueError, "public page"):
            self.gather(url)
        self.search.assert_not_called()

    def test_explicit_javascript_request_requires_rendered_direct_page_evidence(self):
        url = self.left["url"]
        question = f"research {url} and verify the first author from the page after its JavaScript loads."
        self.read.return_value = {url: dict(title="Browser-rendered source", snippet="The first author is Ada.")}
        rows = self.gather(url, question=question)
        self.read.assert_called_once_with([url], "", mock.ANY, render_only=True)
        self.assertEqual(rows[0]["snippet"], "The first author is Ada.")
        self.read.return_value = {}
        with self.assertRaisesRegex(ValueError, "browser-rendered public page"):
            self.gather(url, question=question)
        self.search.assert_not_called()

    def test_stop_offline_empty_and_untrusted_inputs(self):
        for query in ("https://localhost/test", "http://private.example.org", "https://user:password@abc.org",
                      "https://example.org/page?access_token=secret", "topic site:intranet.local", "x"*513):
            with self.subTest(query=query), self.assertRaises(ValueError):
                self.gather(query)
        with mock.patch.dict(os.environ, RELAY_OFFLINE="1"), self.assertRaises(ValueError):
            self.gather()
        with self.assertRaises(Stopped):
            web_research.gather("Hubble", lambda: True, self.status)
        self.search.assert_not_called()
        self.search.return_value = []
        self.assertEqual(self.gather(), [])
        self.read.assert_not_called()
        self.search.side_effect = Stopped()
        with self.assertRaises(Stopped):
            self.gather()
        self.read.assert_not_called()

    def test_targeted_page_question_fails_honestly_on_missing_passages(self):
        with self.assertRaisesRegex(ValueError,"matching passage"):
            self.gather(self.left["url"],question="What does this page say about ultraviolet instruments?")
        self.read.assert_called_once_with([self.left["url"]],"ultraviolet instruments",mock.ANY)
        self.search.assert_not_called()

    def test_query_normalization_keeps_app_subject_and_rejects_url_as_search(self):
        self.assertEqual(web_lookup._topic("Do deep research on the Hubble telescope"), "Hubble telescope")
        self.assertEqual(web_lookup._topic("Research how to use nodes in Blender"), "how to use nodes in Blender")
        with self.assertRaises(ValueError):
            web_lookup._topic("look up https://science.nasa.gov/mars/")
