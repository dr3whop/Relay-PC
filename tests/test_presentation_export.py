"""Round-trip actual PowerPoint structures and the shared Chat/Talk writer."""
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from pptx import Presentation

from desk import make_file, extract
from document_operations import _verify
from presentation_media import from_bytes
from relay import Relay
from tests.test_access import ScriptedStudio
from tests.test_vision_images import raster


class PowerPointTests(TestCase):
    def test_overflow_is_rejected_by_preflight_and_writer(self):
        from presentation_export import check_draft

        for draft in ("W" * 170, "Heading\n" + "界" * 800,
                      "Cover\n" + "M" * 450 + "\n---\nDetail\nOne point",
                      "Heading\nPicture: 1 | Test\n" + "W" * 400 + "\n- One more point"):
            pictures = [from_bytes(raster(size=(60,40)), ".png", 1)] if "Picture:" in draft else []
            for export in (lambda: check_draft(draft, len(pictures)),
                           lambda: make_file("Test.pptx", draft, pictures=pictures)):
                with self.subTest(start=draft[:22], export=export), self.assertRaisesRegex(ValueError, "too crowded"):
                    export()

    def test_supplied_links_in_the_right_notes_are_distinct_from_verified_sources(self):
        from presentation_export import verify, write_pptx

        verified = {"title": "Verified example source", "url": "https://example.com/research"}
        supplied = ("https://example.com/preparation", "https://example.com/pilot")
        body = ("# Preparation\nDay 10 checklist [1]\nNotes: Finish the checklist at day 10. "
                + supplied[0] + "\n---\n# Pilot\nDays 11 through 20\nNotes: Record the outcome on day 20. "
                + supplied[1])
        output = BytesIO()
        write_pptx(output, body, sources=[verified], literal_links=supplied)
        deck = Presentation(BytesIO(output.getvalue()))
        verify(deck, body, sources=[verified], literal_links=supplied)
        self.assertEqual(len(deck.slides), 2)
        for n, link in enumerate(supplied):
            slide = deck.slides[n]
            notes = slide.notes_slide.notes_text_frame
            self.assertIn("Supplied links (not opened)", notes.text)
            self.assertIn(link, notes.text)
            self.assertIn(link, [run.hyperlink.address for p in notes.paragraphs for run in p.runs])
        with self.assertRaisesRegex(ValueError, "unsafe"):
            write_pptx(BytesIO(), body, literal_links=("file:///private/fixture",))

    def test_takeaways_preserve_count_notes_and_title_spacing(self):
        from presentation_export import check_draft, from_plan

        rows = [dict(title="Study", layout="text", points=["Data review"], exhibit=[], notes=""),
                dict(title="Executive takeaways", layout="takeaways",
                     points=["One finding [1]", "One next step"], exhibit=[], notes="Explain the finding.")]
        draft = from_plan(json.dumps({"slides": rows}), 2, 0)
        check_draft(draft, 0)
        raw = make_file("Test.pptx", draft)
        _verify(raw, "pptx", draft)
        deck = Presentation(BytesIO(raw))
        self.assertEqual(len(deck.slides), 2)
        slide = deck.slides[1]
        body = slide.shapes[-1]
        self.assertEqual(body.name, "Executive takeaways")
        self.assertEqual(body.text, "One finding [1]\nOne next step")
        self.assertGreater(body.top, slide.shapes.title.top + slide.shapes.title.height)
        self.assertGreater(body.text_frame.margin_top, 0)
        self.assertIn("Explain the finding.", slide.notes_slide.notes_text_frame.text)
        with self.assertRaisesRegex(ValueError, "no exhibit"):
            check_draft(draft + "\nChart: Measure | A=1 | B=2", 0)

    def test_deck_without_numbered_citations_keeps_a_clickable_source_index(self):
        sources = [{"title":"Verified study", "url":"https://example.org/study"},
                   {"title":"Verified report", "url":"https://example.org/report"}]
        draft = "Opening slide\n- Summary\n---\nLast slide\n- Takeaway [99]"
        raw = make_file("Research.pptx",draft,sources=sources)
        _verify(raw,"pptx",draft,sources=sources)
        slide = Presentation(BytesIO(raw)).slides[-1]
        footer = next(shape for shape in slide.shapes if shape.name=="Sources")
        runs = [run for paragraph in footer.text_frame.paragraphs for run in paragraph.runs
                if run.hyperlink.address]
        self.assertEqual([(r.text,r.hyperlink.address) for r in runs],
                         [("[1]",sources[0]["url"]),("[2]",sources[1]["url"])])
        self.assertNotIn("[99]",footer.text)

        cited = draft.replace("Summary", "Summary [1]")
        raw = make_file("Research.pptx",cited,sources=sources)
        _verify(raw,"pptx",cited,sources=sources)
        deck = Presentation(BytesIO(raw))
        footers = [next(shape for shape in slide.shapes if shape.name=="Sources") for slide in deck.slides]
        self.assertEqual([[r.hyperlink.address for p in box.text_frame.paragraphs for r in p.runs
                           if r.hyperlink.address] for box in footers],[[s["url"]] for s in sources])

    def test_concept_diagram_keeps_editable_peers_notes_and_sources(self):
        from pptx.enum.shapes import MSO_SHAPE_TYPE
        from presentation_export import check_draft,parse
        points=["Reliable water supply","Shelter from radiation","Air circulation",
                "AAAA BBBBB AAAA BBBBB AAAA BBBBB AAAA BBBBB AAAA"]
        links=[dict(title="Habitat design",url="https://example.org/habitat")]
        for count in (2,3,4):
            with self.subTest(count=count):
                section="Habitat requirements\n"+"\n".join("- "+p for p in points[:count])
                section+="\nDiagram: concepts\nNotes: Discuss each requirement [1].\nSources · [1] Habitat design"
                draft="Life on Mars\nThe research question\n---\n"+section+"\n---\nSummary\n- Light\n- Water"
                self.assertEqual(parse(section).diagram,"concepts")
                check_draft(draft,0)
                raw=make_file("Habitat.pptx",draft,sources=links)
                _verify(raw,"pptx",draft,sources=links)
                deck=Presentation(BytesIO(raw))
                cover,slide,summary=deck.slides
                self.assertEqual(cover.shapes[2].name,"Subtitle")
                self.assertEqual(summary.shapes[2].name,"Body")
                self.assertEqual(slide.shapes.title.text,"Habitat requirements")
                labels=[s for s in slide.shapes if s.has_text_frame]
                peers=[s for s in labels if s.name.startswith("Concept ")]
                self.assertEqual([s.text for s in peers],points[:count])
                self.assertEqual(len({(s.top,s.width,s.height) for s in peers}),1)
                branches=[s for s in slide.shapes if s.shape_type==MSO_SHAPE_TYPE.LINE]
                self.assertEqual(len(branches),count+2)
                self.assertFalse(any(s.has_chart or s.has_table for s in slide.shapes))
                for i,a in enumerate(labels):
                    self.assertTrue(0<=a.left and a.left+a.width<=deck.slide_width)
                    self.assertTrue(0<=a.top and a.top+a.height<=deck.slide_height)
                    for b in labels[i+1:]:
                        self.assertTrue(a.left+a.width<=b.left or b.left+b.width<=a.left or
                                        a.top+a.height<=b.top or b.top+b.height<=a.top,(a.name,b.name))
                self.assertNotIn("Diagram: concepts",extract(raw,".pptx"))
                self.assertIn("Discuss each requirement",slide.notes_slide.notes_text_frame.text)
                self.assertIn(links[0]["url"],slide.notes_slide.notes_text_frame.text)

    def test_concept_diagram_rejects_invalid_or_changed_structure(self):
        from presentation_export import check_draft,parse,verify
        marker="\nDiagram: concepts"
        text="Plants\n- Light\n- Water"
        for invalid in ("Plants\n- Light","Plants\n- Light\n- "+"a"*49,
                        text+"\n- Soil\n- Air\n- Warmth", text+marker,
                        text+"\nTable: A | B\nRow: C | D",text+"\nChart: Sun | A=1 | B=2",
                        text+"\nPicture: 1 | Sunlight"):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                check_draft(invalid+marker,1)
        self.assertFalse(parse(text+"\nNotes: Explain this."+marker).diagram)
        draft=text+marker
        raw=make_file("Plants.pptx",draft)
        for changed in (draft.replace("Light","Heat"),text):
            with self.assertRaisesRegex(ValueError,"verification"):
                _verify(raw,"pptx",changed)
        deck=Presentation(BytesIO(raw))
        line=deck.slides[0].shapes[-1]
        line.end_y-=1000
        with self.assertRaisesRegex(ValueError,"verification"):
            verify(deck,draft)

    def test_checked_values_build_editable_exhibits_and_preserve_subsets(self):
        from presentation_export import supplied_series,series_guide,from_plan,check_draft
        rows=supplied_series("For 4 slides, compare Oak 12, Ash 18, Pine 7 and Elm 3.")
        self.assertEqual(len(rows),4)
        self.assertIn("Sum if additive: 40",series_guide(rows))
        self.assertIn("Highest: Ash",series_guide(rows))
        def plan(layout,*data):
            return dict(title="Trees",layout=layout,points=[],exhibit=data,notes="Counts by species.")
        raw=json.dumps(dict(slides=[plan("data_column","Trees | Oak=12 | Ash=18"),
                                    plan("data_table","Name | Trees"),
                                    plan("custom_line","Subset | Pine=7 | Elm=3")]))
        body=from_plan(raw,3,0,rows)
        self.assertIn("Chart: Trees | Oak=12 | Ash=18 | Pine=7 | Elm=3",body)
        self.assertIn("Row: Elm | 3",body)
        self.assertIn("Trend: Subset | Pine=7 | Elm=3",body)
        check_draft(body,0,rows)
        _verify(make_file("Trees.pptx",body),"pptx",body)
        for incorrect in ["Total is 39.", "Oak leads with 12.", "Ash has the fewest trees.",
                          "Chart: Trees | Oak=10 | Ash=18", "Table: Label | Count\nRow: Elm | 99"]:
            with self.subTest(incorrect=incorrect),self.assertRaises(ValueError):
                check_draft("Findings\n"+incorrect,0,rows)
        for ambiguous in ("Oak 12, Ash 18", "Oak 12, Oak 14, Ash 8", "X 1, Y 2, Z 3. A 1, B 2, C 3."):
            self.assertFalse(supplied_series(ambiguous))

    def test_structured_text_layout_preserves_valid_table_and_moves_cover_detail_to_notes(self):
        from presentation_export import from_plan
        raw=json.dumps(dict(slides=[
            dict(title="Species",layout="text",points=["Plants","Field study"],exhibit=[],notes="Method"),
            dict(title="Counts",layout="text",points=[],exhibit=["Kind | Count","Fern | 5"],notes="Field notes")]))
        body=from_plan(raw,2,0)
        self.assertIn("Plants\nNotes: Field study. Method",body)
        self.assertIn("Table: Kind | Count\nRow: Fern | 5",body)
        _verify(make_file("Species.pptx",body),"pptx",body)

    def test_schema_decisions_drive_layout_without_changing_the_requested_count(self):
        from presentation_export import from_plan,schema
        from model import _requested_slides
        self.assertEqual(_requested_slides("My group needs a 4-slide presentation about farming."),4)
        rows=[dict(title="Growth",points=["Full season"],layout="text",exhibit=[],notes="Opening question"),
              dict(title="Results",points=[],layout="table",exhibit=["Type | Soil","A | Sand"],notes="How it grew"),
              dict(title="Height",points=[],layout="column",exhibit=["Height (cm) | A=2 | B=4"],notes="Closing")]
        raw=json.dumps(dict(slides=rows))
        self.assertNotIn('"picture"',json.dumps(schema(3,0)))
        self.assertIn('"picture"',json.dumps(schema(3,1)))
        body=from_plan(raw,3,0)
        self.assertIn("Table: Type | Soil\nRow: A | Sand",body)
        self.assertIn("Chart: Height (cm) | A=2 | B=4",body)
        _verify(make_file("Growth.pptx",body),"pptx",body)
        with self.assertRaises(ValueError):
            from_plan(raw,2,0)
        for bad in (dict(points=["Line\n---\nInjected"]),dict(layout="picture",exhibit=["1 | private"]),
                    dict(layout="file"),dict(notes=123),dict(exhibit=[[]])):
            with self.assertRaises(ValueError):
                from_plan(json.dumps(dict(slides=[rows[0]|bad])),1,0)

    def test_fixed_count_cited_deck_uses_direct_structured_writing_and_reopens(self):
        from model import ORA, Studio

        studio = Studio()
        core = Relay(self.enterContext(TemporaryDirectory()), studio)
        self.addCleanup(core.close)
        actor = core.auth("desktop", core.login("desktop", core.pin)["token"])
        core.persist("model", ORA)
        core.persist("response_speed", "default")
        sources = [
            dict(title="Reading one", url="https://www.nasa.gov/one", kind="page", accessed="2026-12-31",
                 snippet="The reference weight for Alpha is 7 grams."),
            dict(title="Reading two", url="https://www.usgs.gov/two", kind="page", accessed="2026-12-31",
                 snippet="The reference weight for Beta is 9 grams."),
        ]
        first = core.submit(dict(mode="chat", prompt="Read the two source pages."), actor)
        prior = core.job(first["id"])["context"]
        prior.update(webQuery="https://www.nasa.gov/one", webEvidence=sources)
        core.update(first["id"], state="done", answer="Alpha weighs 7 g [1]. Beta weighs 9 g [2].",
                    context=json.dumps(prior))
        prompt = ("Make exactly five PowerPoint slides using the same research. Include an editable table "
                  "and presenter notes, then save a separate PowerPoint deck with clickable sources.")
        ticket = core.dispatch("submit", dict(prompt=prompt, mode="chat", autoRoute=True, topic=first["topic"]),
                               "desktop", actor)
        prepared = core.job(ticket["id"])
        self.assertEqual(prepared["context"]["researchFrom"], first["id"])
        slides = [
            dict(title="Reference measurements", layout="text", points=["Two measured weights"], exhibit=[],
                 notes="Compare the recorded weights in the two readings [1][2]."),
            dict(title="Alpha", layout="text", points=["7 grams"], exhibit=[], notes="The first reading records Alpha [1]."),
            dict(title="Beta", layout="text", points=["9 grams"], exhibit=[], notes="The second reading records Beta [2]."),
            dict(title="Compare the weights", layout="table", points=[], exhibit=["Sample | Weight", "Alpha | 7 g", "Beta | 9 g"],
                 notes="The table compares the weights independently recorded in the two readings [1][2]."),
            dict(title="Takeaway", layout="text", points=["Beta is heavier"], exhibit=[],
                 notes="The measurements use the same units and differ by two grams [1][2]."),
        ]

        def generate(model, messages, tools, progress, cancelled, *, response_format, **kwargs):
            self.assertTrue(studio.fast)
            self.assertFalse(tools)
            schema = response_format["json_schema"]["schema"]["properties"]["slides"]
            self.assertEqual((schema["minItems"], schema["maxItems"]), (5, 5))
            self.assertIn("including any cover", messages[0]["content"])
            return {"content": json.dumps({"slides": slides})}, "stop"

        with (mock.patch.object(studio, "generate", side_effect=generate) as write,
              mock.patch("web_research.complete_deck_sources", return_value=sources)):
            self.assertTrue(core.process_one())
        write.assert_called_once()
        row = core.job(ticket["id"])
        self.assertEqual(row["state"], "done", row["error"])
        deck = Presentation(BytesIO(core.desk.read(row["output"])))
        self.assertEqual(len(deck.slides), 5)
        self.assertTrue(all(slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip()
                            for slide in deck.slides))
        tables = [shape.table for slide in deck.slides for shape in slide.shapes if shape.has_table]
        self.assertEqual(len(tables), 1)
        self.assertEqual(tables[0].cell(2, 1).text, "9 g")
        links = {run.hyperlink.address for slide in deck.slides for shape in slide.shapes
                 if shape.name == "Sources" for para in shape.text_frame.paragraphs for run in para.runs
                 if run.hyperlink.address}
        self.assertEqual(links, {source["url"] for source in sources})

    def test_rejected_structured_output_retries_without_tools_or_partial_file(self):
        from model import Studio
        studio=Studio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        jid=core.submit(dict(prompt="Make a presentation about friction",mode="pptx",requestId="b"*32,
                             files=[],saveCopy=True),actor)["id"]
        replies=[({"content":'{"slides":['},"length"),({"content":"Friction\nTwo surfaces\nNotes: Start."},"stop")]
        with mock.patch.object(studio,"generate",side_effect=replies) as generate:
            self.assertTrue(core.process_one())
        self.assertEqual(core.job(jid)["output"],"Friction.pptx",core.job(jid)["error"])
        self.assertEqual(len(core.desk.listing()),1)
        self.assertIn("response_format",generate.call_args_list[0].kwargs)
        self.assertNotIn("response_format",generate.call_args_list[1].kwargs)
        self.assertTrue(all(not call.args[2] for call in generate.call_args_list))

    def test_question_deck_fallback_avoids_unrequested_tables(self):
        from model import Studio
        studio=Studio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        prompt="Turn my previous question into a short slide deck for review only."
        for request,question,table in (
                (prompt,"Why are flamingos pink?",False),
                (prompt,"How do flamingos and pelicans compare?",True),
                (prompt+" Include a table.","Why are flamingos pink?",True)):
            with self.subTest(request=request,question=question):
                jid=core.submit(dict(prompt=request,mode="pptx",files=[],saveCopy=False),actor,
                                question=question)["id"]
                prompts=[]
                def reply(model,messages,tools,*args,**kwargs):
                    prompts.append((messages[0]["content"],messages[-1]["content"],tools))
                    if "response_format" in kwargs:
                        return {"content":'{"slides":['},"length"
                    body=("Birds\nTable: Species | Diet\nRow: Flamingo | Algae" if table else
                          "Flamingos\n- Pink feathers\nNotes: Pigments come from food.\n---\nDiet\n- Algae")
                    return {"content":body},"stop"
                with mock.patch.object(studio,"generate",side_effect=reply):
                    self.assertTrue(core.process_one())
                job=core.job(jid)
                self.assertEqual(job["state"],"review",job["error"])
                self.assertEqual(len(prompts),2)
                self.assertEqual("Use a table for" in prompts[0][0],table)
                self.assertEqual("Table: Criterion" in prompts[1][0],table)
                for system,user,tools in prompts:
                    self.assertIn(question,user)
                    self.assertFalse(tools)
                    if not table:
                        self.assertNotIn("Choose exhibits",user)
                self.assertIn("Notes:",prompts[1][0])
                self.assertIn("---",prompts[1][0])
                self.assertFalse(core.desk.listing())

    def test_layout_correction_can_recover_once_from_incomplete_json(self):
        from model import Studio
        studio=Studio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        jid=core.submit(dict(prompt="Make slides on friction",mode="pptx",requestId="3"*32,
                             files=[],saveCopy=True),actor)["id"]
        invalid=dict(title="Friction",points=[],layout="column",exhibit=["Force | A=7"],notes="Details")
        replies=[({"content":json.dumps(dict(slides=[invalid]))},"stop"),
                 ({"content":'{"slides":['},"length"),
                 ({"content":"Friction\nTwo surfaces\nNotes: Start."},"stop")]
        with mock.patch.object(studio,"generate",side_effect=replies) as generate:
            self.assertTrue(core.process_one())
        self.assertEqual(core.job(jid)["output"],"Friction.pptx",core.job(jid)["error"])
        self.assertEqual(len(core.desk.listing()),1)
        self.assertEqual(["response_format" in call.kwargs for call in generate.call_args_list],[True,True,False])

    def test_markdown_comparison_is_an_editable_table(self):
        draft="Trial\nCriterion | Option\n--- | ---\nSoil | Clay\nNotes: Compare."
        raw=make_file("Test.pptx",draft)
        _verify(raw,"pptx",draft)
        self.assertEqual(Presentation(BytesIO(raw)).slides[0].shapes[-1].table.cell(1,1).text,"Clay")

    def test_office_chart_retry_precedes_review_and_uses_the_measures_name(self):
        studio=ScriptedStudio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        studio.steps.extend(["# relay-chart: column\nNorth,East,South\n17,19,4",
                             "# relay-chart: column\nBed,Plants\nNorth,17\nEast,19\nSouth,4"])
        jid=core.submit(dict(prompt="Graph the plants per bed.",mode="xlsx"),actor)["id"]
        self.assertTrue(core.process_one())
        result=core.job(jid)
        self.assertEqual(result["state"],"review",result["error"])
        self.assertEqual(result["plan"]["name"],"Plants by Bed.xlsx")
        self.assertFalse(core.desk.listing())
        self.assertEqual(len(studio.requests),2)

    def test_failed_desktop_context_is_scoped_and_does_not_replay_clicks(self):
        studio=ScriptedStudio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        seed=core.submit(dict(prompt="Load example.org in Firefox",mode="chat"),actor)
        core.update(seed["id"],mode="desktop",state="failed",events='["Step 1 sent · click","private text"]',
                    error="Stopped before repeating an input. Check the window.")
        for i in range(2):
            studio.steps.append("A previous input was repeated.")
            opts={"topic":seed["topic"]} if not i else {}
            core.submit(dict(prompt="Why did it stop?",mode="chat",**opts),actor)
            self.assertTrue(core.process_one())
            messages,tools=studio.requests[-1]
            self.assertFalse(tools)
            self.assertNotIn("private text",str(messages))
            self.assertEqual("sent one click" in str(messages),not i)
            self.assertEqual("example.org" in str(messages),not i)
        self.assertFalse(core.desktop.tasks)

    def test_native_objects_notes_images_and_evidence_round_trip(self):
        first = from_bytes(raster(size=(60,40)), ".png", 1)
        links = [dict(title="Local records",url="https://example.org/data")]
        draft = """# How the garden grew
A school experiment
Picture: 1 | Two rows of seedlings
Notes: Ask which pot got more sunlight.
---
# Two growing conditions
- Same soil
- Different pots [1]
Notes: Compare the amounts of water.
---
# The experiment
Table: Pot | Material
Row: A | Ceramic
Row: B | Plastic
Notes: Explain why the soil matters.
---
# Final height
Chart: Height (cm) | A=13 | B=10.5
Notes: Point out the difference. [1]
---
# Height over time
Trend: Height (cm) | May=4 | June=13
Notes: A separate measure.
"""
        raw = make_file("Growth.pptx",draft,pictures=[first],sources=links)
        _verify(raw,"pptx",draft,[first],links)
        deck = Presentation(BytesIO(raw))
        self.assertEqual(len(deck.slides),5)
        cover, points, comparison, bars, line = deck.slides
        self.assertEqual(cover.shapes.title.text,"How the garden grew")
        self.assertEqual(cover.shapes[2].image.blob,first.data)
        self.assertEqual(cover.shapes[2]._element.nvPicPr.cNvPr.get("descr"),"Two rows of seedlings")
        self.assertNotIn("Ask which","".join(s.text for s in cover.shapes if s.has_text_frame))
        self.assertIn("Ask which",cover.notes_slide.notes_text_frame.text)
        self.assertEqual(len(next(shape for shape in points.shapes if shape.name=="Body")._element.xpath(".//a:buChar")),2)
        footer = next(shape for shape in points.shapes if shape.name=="Sources")
        self.assertEqual([r.hyperlink.address for p in footer.text_frame.paragraphs for r in p.runs
                          if r.hyperlink.address], [links[0]["url"]])
        self.assertIn(links[0]["url"],points.notes_slide.notes_text_frame.text)
        self.assertNotIn("Sources",comparison.notes_slide.notes_text_frame.text)
        self.assertEqual(comparison.shapes[-1].table.cell(2,1).text,"Plastic")
        self.assertEqual(next(shape.chart for shape in bars.shapes if shape.has_chart).series[0].values,(13.0,10.5))
        self.assertEqual(next(shape.chart for shape in line.shapes if shape.has_chart).series[0].values,(4.0,13.0))
        for text in ("Plastic","10.5","June","Point out the difference"):
            self.assertIn(text,extract(raw,".pptx"))
        for before,after in (("May=4","May=3"),("Plastic","Metal"),("Ask which","Ask whether"),
                             ("seedlings","plants")):
            with self.subTest(before=before), self.assertRaisesRegex(ValueError,"verification"):
                _verify(raw,"pptx",draft.replace(before,after),[first],links)

    def test_exhibits_cannot_load_model_paths_or_active_workbook_cells(self):
        for item in ("Picture: 1 | Windows", "Picture: https://example.org/ | Remote",
                     "Chart: Price | =CMD(1)=2 | B=1", "Trend: =1 | May=2 | June=4",
                     "Chart: Cost | https://example.org/=5 | B=7",
                     "Chart: Volume | Red=1 | Blue=NaN", "Table: A | B\nRow: 1 | 2 | 3"):
            with self.subTest(item=item), self.assertRaises(ValueError):
                make_file("Slides.pptx","Findings\n"+item)

    def test_exhibit_overflow_stays_in_notes(self):
        draft="Test\n- Main point\n- Detail\nTable: X | Y\nRow: 1 | 2\nNotes: More"
        raw=make_file("Test.pptx",draft)
        _verify(raw,"pptx",draft)
        self.assertIn("Detail\nMore",Presentation(BytesIO(raw)).slides[0].notes_slide.notes_text_frame.text)

    def test_recover_from_repeated_paper_before_creating_any_receipt(self):
        studio=ScriptedStudio()
        core=Relay(self.enterContext(TemporaryDirectory()),studio)
        self.addCleanup(core.close)
        actor=core.auth("desktop",core.login("desktop",core.pin)["token"])
        core.persist("model","synthetic")
        studio.steps.extend(["Paper\n"+"Dense prose "*100,
                             "New material\nTwo methods\nNotes: Compare them.\n---\nCost\n- Fuel\n- Staff"])
        jid=core.submit(dict(prompt="Make slides about costs",mode="pptx",requestId="9"*32,
                             files=[],saveCopy=True),actor)["id"]
        self.assertTrue(core.process_one())
        result=core.job(jid)
        self.assertEqual(result["state"],"done",result["error"])
        self.assertEqual(result["output"],"New material.pptx")
        self.assertEqual(len(studio.requests),2)
        self.assertEqual(len(core.desk.listing()),1)
        self.assertNotIn("Dense prose",extract(core.desk.read(result["output"]),".pptx"))
