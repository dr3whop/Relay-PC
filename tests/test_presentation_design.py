"""Exercise the research writer and actual saved copies without external requests."""
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from pptx import Presentation

from desk import extract
import document_operations
from model import _cited_publishers
from presentation_design import _ranges, allow, arrange
from public_pictures import Photo
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster


PASSAGE=("Researchers followed three crews through 8–12 months of simulated exploration "
         "to measure changes in mood during prolonged isolation in an enclosed environment.")
SOURCES=[dict(url="https://science.nasa.gov/mars/", title="Research plans", snippet=PASSAGE,
              kind="page", independent=True, accessed="2026-12-23"),
         dict(url="https://www.nsf.gov/crew", title="Team studies", snippet=PASSAGE.replace(
              "8–12 months","several months"), kind="page", independent=True, accessed="2026-12-23")]
PHOTO=Photo(raster(),8,4,"Field site","Research team","https://commons.wikimedia.org/?curid=12",
            "CC BY 4.0","https://creativecommons.org/licenses/by/4.0/")
DECK=("Crew health\n- Stress during isolation\nNotes: Crews reported their moods [2].\n---\n"
      "Simulated missions\n- Crews completed 8–12 month simulations\n- Track their mood\n"
      "Notes: These crews worked in an enclosed space [1].")


class ResearchDesignTests(TestCase):
    def setUp(self):
        self.core=Relay(self.enterContext(TemporaryDirectory()),ScriptedStudio())
        self.addCleanup(self.core.close)
        self.actor=self.core.auth("desktop",self.core.login("desktop",self.core.pin)["token"])
        self.core.persist("model","synthetic")
        self.search=self.enterContext(mock.patch("web_research.gather",return_value=SOURCES))
        self.photos=self.enterContext(mock.patch("public_pictures.acquire",return_value=(PHOTO,)))

    def run_job(self,prompt,*drafts,**fields):
        self.core.studio.steps.extend(drafts)
        ticket=self.core.dispatch("submit",dict(mode="chat",prompt=prompt,autoRoute=True,**fields),
                                  "desktop",self.actor)
        self.assertTrue(self.core.process_one())
        return self.core.job(ticket["id"])

    def test_missing_independent_pages_stop_before_generation(self):
        self.search.return_value=[SOURCES[0],dict(SOURCES[1],url="https://www.nasa.gov/other/"),
                                  dict(SOURCES[1],kind="preview")]
        row=self.run_job("Research Mars and write a paper.")
        self.assertIn("two independent",row["error"])
        self.assertFalse(self.core.studio.requests or self.core.desk.listing())

    def test_listed_references_and_duplicate_publishers_cannot_satisfy_inline_support(self):
        groups={"1":"A","2":"A","3":"B"}
        for line in ["[3] Research center", "Notes: [3]", "Sources and references\n[3] Separate trial",
                     "Check the link https://example.org/[3]", "References\nA further study [3]"]:
            self.assertEqual(_cited_publishers("Study design [1][2].\n"+line,groups),{"A"})
        row=self.run_job("Research Mars and write a paper.",
                         "Teams reported mood changes [1].\n\n## References\n[2] Other study",
                         "Crews studied isolation [1].\nSources for this talk [1] [2]")
        self.assertIn("inline support",row["error"])
        self.assertEqual(len(self.core.studio.requests),2)
        self.assertFalse(self.core.desk.listing())

    def test_correction_then_slide_handoff_embeds_credited_pixels_and_verified_native_chart(self):
        paper=self.run_job("Research Mars and write a paper.","Scientists studied crews [1].",
                           "# Team health\nScientists simulated missions [1]. They tracked mood [2].")
        self.assertEqual(paper["state"],"done",paper["error"])
        self.assertIn("tracked mood [2]",extract(self.core.desk.read(paper["output"]),".docx"))
        self.assertEqual(len(self.core.studio.requests),2)
        self.photos.assert_not_called()
        slide=self.run_job("Make two slides from that research.",DECK,topic=paper["topic"])
        self.assertEqual(slide["state"],"done",slide["error"])
        self.search.assert_called_once()
        self.assertTrue(self.search.call_args.kwargs["independent"])
        self.assertEqual(self.photos.call_args.args[:2],(paper["context"]["webQuery"],SOURCES))
        self.assertNotIn("_publicPictures",slide["context"])
        deck=Presentation(BytesIO(self.core.desk.read(slide["output"])))
        self.assertEqual(len(deck.slides),2)
        cover,plot=deck.slides
        self.assertIn(PHOTO.data,[s.image.blob for s in cover.shapes if s.shape_type==13])
        for value in (PHOTO.credit,PHOTO.url,PHOTO.license,PHOTO.license_url):
            self.assertIn(value,cover.notes_slide.notes_text_frame.text)
        chart=next(s.chart for s in plot.shapes if s.has_chart)
        self.assertEqual(list(chart.series[0].values),[8,12])
        for value in ("Track their mood","8–12 months",SOURCES[0]["url"]):
            self.assertIn(value,plot.notes_slide.notes_text_frame.text)

    def test_prepared_copy_reuses_exact_photo_without_requery_and_rejects_changed_bytes(self):
        with mock.patch("document_operations._publish",side_effect=OSError("save failed")):
            job=self.run_job("Research Mars, then create two slides.",DECK)
        self.assertEqual(job["state"],"failed")
        self.assertTrue(document_operations.has_receipt(self.core,job["id"]))
        def resume():
            return document_operations.execute(self.core,job,None,lambda:None,mock.Mock(),mock.Mock())
        _,name=resume()
        self.assertTrue(self.core.desk.read(name))
        self.core.sql("UPDATE document_pictures SET data=? WHERE job_id=?",b"changed",job["id"])
        with self.assertRaisesRegex(ValueError,"pictures changed"):
            resume()
        self.photos.assert_called_once()
        self.search.assert_called_once()

    def test_scoped_evidence_and_media_opt_out_prevent_extra_lookups(self):
        for prompt in ("Text-only slides", "Use only the existing sources", "No additional lookups",
                       "I don’t want the slides to include any images", "Avoid photos and images"):
            self.assertFalse(allow(prompt,"picture"),prompt)
        self.search.return_value=[{k:v for k,v in SOURCES[0].items() if k!="independent"}]
        job=self.run_job("Research Mars site:nasa.gov, then create two slides.", DECK.replace("[2]","[1]"))
        self.assertEqual(job["state"],"done",job["error"])
        self.photos.assert_not_called()
        with self.assertRaisesRegex(ValueError,"Omit charts"):
            arrange("Claims\nChart: Unsupported | A=3 | B=4","Text only.",[],(),(),mock.Mock())

    def test_arrangement_preserves_takeaway_slide_for_text(self):
        from presentation_design import arrange
        from presentation_export import parse

        draft = ("Cover\n---\nExecutive takeaways\nLayout: takeaways\n- First conclusion\n"
                 "- Second conclusion\n---\nDetails\n- First concept\n- Second concept")
        arranged, pictures = arrange(draft, "", (), (), (), lambda _: None)
        cover, summary, details = map(parse, arranged.split("\n---\n"))
        self.assertTrue(summary.takeaways)
        self.assertFalse(summary.diagram)
        self.assertEqual(details.diagram, "concepts")
        self.assertEqual(len(pictures), 0)

    def test_cited_deck_skips_malformed_charts_and_reopens_with_all_notes_and_links(self):
        from presentation_export import check_draft, from_plan, verify, write_pptx

        for spec in ("Chart: Duration | Crew A=8 [1]",
                     "Trend: Duration | Crew A=8 | Crew B= [1]",
                     "Chart: [1]",
                     "Chart: Duration | Crew A=8 | Crew A=12 [1]"):
            with self.subTest(spec=spec):
                draft = ("Opening\n- Followed three crews\nNotes: Crew studies [2].\n---\n"
                         "Measurements\n- Crews shared their observations\n" + spec +
                         "\nNotes: Observations were made in isolation.\n---\n"
                         "Conclusion\n- Share the findings\nNotes: Use these findings when planning [1].")
                logs = []
                body, pictures = arrange(draft, "Make three slides", SOURCES, (), (), logs.append)
                self.assertIn("Skipped invalid or unsupported chart data on slide 2.", logs)
                self.assertNotIn(spec, body)
                self.assertIn("Observations were made in isolation.", body)
                check_draft(body, 0)
                output = BytesIO()
                write_pptx(output, body, pictures, SOURCES)
                output.seek(0)
                deck = Presentation(output)
                verify(deck, body, pictures, SOURCES)
                self.assertEqual(len(deck.slides), 3)
                self.assertTrue(all(s.has_notes_slide for s in deck.slides))
                self.assertFalse(any(s.has_chart for s in deck.slides[1].shapes))
                links = {r.hyperlink.address for slide in deck.slides
                         for p in slide.notes_slide.notes_text_frame.paragraphs
                         for r in p.runs if r.hyperlink.address}
                self.assertEqual(links, {source["url"] for source in SOURCES})

        raw = json.dumps({"slides": [{"title": "Measurements", "layout": "column",
                                     "points": ["Crew observations"], "exhibit": [],
                                     "notes": "Observations from both studies [1] [2]."}]})
        draft = from_plan(raw, 1, 0, recover_charts=True)
        body, _ = arrange(draft, "Make slides", SOURCES, (), (), lambda _: None)
        self.assertNotIn("Chart:", body)
        self.assertIn("Observations from both studies [1] [2].", body)
        check_draft(body, 0)

    def test_chart_requires_same_range_units_and_source_or_uses_a_concept_diagram(self):
        for wrong in ("8–12 days", "9–12 months", "8–12 month"):
            draft=DECK.replace("8–12 month",wrong).replace("[1]","[2]")
            result,_=arrange(draft,"Make slides",SOURCES,(),(),mock.Mock())
            self.assertNotIn("Chart:",result)
            self.assertIn("Diagram: concepts",result)
        for missing in ("-8–12 months","2018–2020","110-120%","8-12 kg/day","8-12 citations"):
            self.assertFalse(list(_ranges([dict(SOURCES[0],snippet=PASSAGE.replace("8–12 months",missing))])))
        result,_=arrange(DECK+"\nChart: Fiction | A=37 | B=99","Make slides",SOURCES,(),(),mock.Mock())
        self.assertNotIn("Chart: Fiction",result)
