"""Sandboxed subsystem smoke test.

Run with python desktop_smoke.py --e2e or python -m unittest tests/test_smoke_e2e.py.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import escape
import json
import os
from pathlib import Path
import sqlite3
from subprocess import CompletedProcess
import sys
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import comfy_runtime
import connections
from desk import Desk
from gpu_queue import GPUQueue
import library_index
import live_desktop
import model_choices
import operations
import space_files


class SmokeTests(unittest.TestCase):
    def test_screen_to_library_with_optional_tools(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.check_capabilities(root)
            context = self.read_screen()
            markdown = self.copy_and_convert(root, context["controls"][0]["label"])
            self.search_library(root, markdown)

    def check_capabilities(self, root):
        installed = {"pyperclip", "markitdown", "chromadb"}
        core = SimpleNamespace(offline=True, studio=object())
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": str(root)}),
            patch.object(connections, "find_spec", side_effect=lambda name: name in installed or None),
            patch.object(model_choices, "studio_installed", return_value=False),
            patch.object(model_choices, "studio_readiness", return_value=(False, False)),
            patch.object(comfy_runtime, "root", return_value=root / "comfy"),
        ):
            report = connections.get_capability_status_report(core)

        for tool in installed:
            self.assertTrue(report["tools"][tool]["installed"], tool)
        self.assertFalse(report["tools"]["playwright"]["installed"])
        self.assertEqual(report["services"]["lm_studio"]["status"], "unavailable")

    def read_screen(self):
        queue = GPUQueue()
        self.addCleanup(queue.close)
        waiting = Event()
        studio = object()
        image = (
            "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCA"
            "AAAC0lEQVR42mP8/x8AAwMCAO+j1ioAAAAASUVORK5CYII="
        )
        control = {"kind": "button", "label": "Export café report", "bounds": [120, 220, 260, 280]}
        response = {"controls": [control], "errors": ["Missing report"]}

        def foreground():
            with queue.reserve("smoke-screen", "vision", stage=lambda _: waiting.set(), timeout=3) as lease:
                self.assertEqual(queue.status()["kind"], "vision")
                return live_desktop.extract_screen_context(studio, "smoke-vision", image, lease.cancelled, "Smoke board")

        with (
            patch.object(live_desktop.desktop_plan, "generate", return_value=json.dumps(response)) as generate,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            with queue.reserve("smoke-idle", "idle", idle=True) as idle:
                job = pool.submit(foreground)
                self.assertTrue(waiting.wait(2), "Vision did not enter the GPU queue")
                self.assertTrue(queue.status()["yielding"])
                self.assertTrue(idle.cancelled())
                self.assertFalse(job.done())
            context = job.result(timeout=3)

        self.assertFalse(queue.status()["busy"])
        self.assertEqual(queue.status()["waiting"], 0)
        generate.assert_called_once()
        model, messages = generate.call_args.args[1:3]
        self.assertEqual(model, "smoke-vision")
        self.assertIn({"type": "image_url", "image_url": {"url": image}}, messages[-1]["content"])
        self.assertEqual(context, {"window_title": "Smoke board", **response})
        return context

    def copy_and_convert(self, root, label):
        python = root / "tool-python"
        clipboard = b""
        markdown = f"# {label}"
        html = f"<h1>{escape(label)}</h1>".encode("utf-8")

        def run_child(command, *, input, cwd, **options):
            nonlocal clipboard
            self.assertEqual(command[0], str(python))
            self.assertEqual(cwd, root)
            match command[5:]:
                case ["write"]:
                    clipboard = input
                    output = b""
                case ["read", limit]:
                    output = clipboard.decode("utf-8")[:int(limit)].encode("utf-8")
                case [".html", limit]:
                    self.assertEqual(input, html)
                    output = markdown[:int(limit)].encode("utf-8")
                case _:
                    self.fail(f"Unexpected tool request {command[5:]}")
            return CompletedProcess(command, 0, stdout=output, stderr=b"")

        with (
            patch.object(operations.subprocess, "run", side_effect=run_child) as run,
            patch.object(operations, "ensure_local_tool", return_value=python) as ensure,
        ):
            operations.write_clipboard(python, label)
            copied = operations.read_clipboard(python)
            self.assertEqual(copied, label)
            text, used_markdown = operations.read_document(f"<h1>{escape(copied)}</h1>".encode("utf-8"), ".html")
            self.assertTrue(used_markdown)
            self.assertEqual(text, markdown)
            ensure.assert_called_once_with("markitdown")
            self.assertEqual(run.call_count, 3)
        return text

    def search_library(self, root, markdown):
        project, name = "smoke-project", "screen-summary.txt"
        document = root / name
        document.write_text(markdown, encoding="utf-8")
        chromadb = ModuleType("chromadb")
        config = ModuleType("chromadb.config")
        chromadb.PersistentClient = Mock()
        config.Settings = Mock()
        collection = chromadb.PersistentClient.return_value.get_or_create_collection.return_value
        collection.get.return_value = {"ids": []}

        def upsert(*, ids, documents, metadatas):
            self.assertIn(markdown, documents[0])
            collection.query.return_value = {"ids": [ids], "distances": [[0.1]]}

        collection.upsert.side_effect = upsert
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
            db.row_factory = sqlite3.Row

            def sql(query, *args):
                return db.execute(query, args)

            core = SimpleNamespace(
                lock=RLock(), desk=Desk(root), db=db, sql=sql,
                one=lambda *args: sql(*args).fetchone(),
                many=lambda *args: sql(*args).fetchall(),
            )
            library_index.migrate(db)
            with (
                patch.object(library_index.project_spaces, "require_current"),
                patch.object(space_files, "is_named", return_value=True),
                patch.object(space_files, "read", side_effect=lambda _core, _project, filename: (root / filename).read_bytes()),
                patch.dict(sys.modules, {"chromadb": chromadb, "chromadb.config": config}),
            ):
                source = library_index.index(core, "smoke-session", project, 1, name)
                semantic = library_index.search(core, "smoke-session", project, 1, "download")
                collection.query.assert_called_once()
                config.Settings.assert_called_once_with(anonymized_telemetry=False)
                self.assertEqual(Path(chromadb.PersistentClient.call_args.kwargs["path"]).parent, root)

                collection.query.side_effect = RuntimeError("Simulated vector search failure")
                keyword = library_index.search(core, "smoke-session", project, 1, "café")
                self.assertEqual(collection.query.call_count, 2)

            for result in (semantic, keyword):
                self.assertEqual(len(result["hits"]), 1)
                hit, = result["hits"]
                self.assertEqual((hit["id"], hit["name"], hit["quote"]), (source["id"], name, markdown))


if __name__ == "__main__":
    unittest.main()
