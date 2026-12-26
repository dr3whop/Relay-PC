from contextlib import nullcontext
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import orchestrator


class CanvasRewriteTests(unittest.TestCase):
    def setUp(self):
        self.request = {"source":"a"*24, "selection":"cobalt", "instruction":"Use azure", "language":"python"}
        self.core = SimpleNamespace(lock=nullcontext(), job=lambda _: {
            "state":"done", "project":"owner", "answer":"The unselected portion must stay private.", "output":"",
        })
        self.session = {"id":"test", "_version":2}
        patcher = patch("orchestrator.project_spaces.require_current")
        self.current = patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_selected_material_reaches_model(self):
        project,version,messages = orchestrator.canvas_rewrite(self.core,self.session,self.request)
        self.assertEqual((project,version),("owner",2))
        self.current.assert_called_once_with(self.core,self.session,"owner",2)
        self.assertEqual(json.loads(messages[1]["content"]),{
            "selection":"cobalt", "instruction":"Use azure", "language":"python",
        })
        self.assertNotIn("unselected portion", str(messages))

    def test_unfinished_or_other_project_response_is_rejected(self):
        for update in ({"state":"running"},{"project":"different"}):
            with self.subTest(update=update):
                core=self.core
                job=core.job(None)|update
                with patch.object(core,"job",return_value=job):
                    with self.assertRaisesRegex(ValueError,"completed response"):
                        orchestrator.canvas_rewrite(core,self.session,self.request)

    def test_payload_is_bounded_and_exact(self):
        for update in ({"selection":"x"*6001},{"instruction":""},{"language":"<b>"},{"original":"secret"}):
            with self.subTest(update=update),self.assertRaises(ValueError):
                orchestrator.canvas_rewrite(self.core,self.session,self.request|update)
