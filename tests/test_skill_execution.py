"""Teach Relay reuses the report ledger and fail-closed desktop adapters."""
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase,mock

import desktop_navigation
import orchestrator
import skill_catalog
from tests.test_skill_catalog import SkillFixture


class SkillExecutionTests(SkillFixture,TestCase):
    def test_routed_report_binds_only_explicit_attachment_and_is_idempotent(self):
        fields=self.enable(self.capture())
        tool,=skill_catalog.catalog(self.core,self.owner,"owner")
        files=[self.print_log]
        data={"prompt":"Use our recurring filament-cost procedure with the sheet I added.",
              "autoRoute":True,"mode":"chat","files":files,"requestId":"c"*32}
        route=orchestrator.UtilityRouting(({"tool":tool,"arguments":{}},),1)
        with mock.patch.object(orchestrator,"_utility_steps",return_value=route):
            first=self.core.dispatch("submit",data,"desktop",self.owner)
        second=self.core.dispatch("submit",data,"desktop",self.owner)
        self.assertEqual(first,second)
        self.assertTrue(self.core.process_one())
        row=self.core.job(first["id"])
        self.assertEqual(row["state"],"done",row["error"])
        self.assertIn("equals 3 g",row["answer"])
        self.assertEqual(row["context"]["relaySkill"]["skill"],fields["id"])
        self.assertEqual(len(self.core.many("SELECT * FROM report_goal_steps WHERE goal=? AND state='verified'",row["id"])),3)
        with self.assertRaises(ValueError):
            skill_catalog.routed(self.core,self.owner,"owner",tool,{"file":"elsewhere.xlsx"},data,None)

    def test_suggestion_uses_only_the_verified_adapter_contract(self):
        receipt=self.receipt()
        suggestion={"name":"Print totals","description":"Check planned and used grams in a print log."}
        with mock.patch.object(self.core.studio,"generate",return_value=({"content":json.dumps(suggestion)},"stop")) as model:
            self.assertEqual(self.request("suggest",job=receipt),suggestion)
        self.assertEqual(model.call_args.args[2],[])
        self.assertNotIn(self.print_log,str(model.call_args.args[1]))
        self.assertEqual(self.request("list")["skills"],[])

    def test_disabling_during_execution_blocks_unverified_output(self):
        fields=self.enable(self.capture())
        pending=self.request("run",**fields,inputs={"file":self.print_log},requestId="b"*32)
        import workbook
        original=workbook.inspect_log

        def revoked(*args):
            self.request("state",**fields,enabled=False)
            return original(*args)
        with mock.patch.object(workbook,"inspect_log",side_effect=revoked):
            self.assertTrue(self.core.process_one())
        job=self.core.job(pending["id"])
        self.assertEqual(job["state"],"failed")
        self.assertFalse(job["answer"])

    def test_folder_adapter_leaves_original_and_fixture_copy_in_place(self):
        old=self.core.submit({"mode":"chat","prompt":"Previous folder organization dry run"},self.owner)
        raw=b'{"dry_run":true,"moves":[{"source":"sample.txt"}],"completed_moves":[]}'
        output=self.core.desk.store("old-folder-plan.json",raw)
        self.core.register_artifact(output,"owner",sha256(raw).hexdigest())
        self.core.update(old["id"],state="done",output=output,
                         context=json.dumps({"chatUtility":{"tool":"folder_plan","arguments":{}}}))
        row=self.request("capture",job=old["id"],name="Folder tidy preview",description="Preview categories without moving anything.")
        fields=self.enable(row)
        with TemporaryDirectory() as folder:
            source=Path(folder)/"one.txt"
            source.write_text("Fixture",encoding="utf-8")
            copyfile(source,Path(folder)/"copied.txt")
            job=self.request("run",**fields,inputs={"folder":folder},requestId="a"*32)
            self.assertTrue(self.core.process_one())
            result=self.core.job(job["id"])
            self.assertEqual(result["state"],"done",result["error"])
            self.assertEqual(result["context"]["relaySkillReceipt"]["moves"],2)
            self.assertEqual(sorted(path.name for path in Path(folder).iterdir()),["copied.txt","one.txt"])

    def test_exact_layout_never_replaces_a_missing_window_by_label(self):
        with TemporaryDirectory() as folder:
            filepath=Path(folder)/"preset.json"
            raw=json.dumps([["original","shared-label",[0,0,400,300]]]).encode()
            filepath.write_bytes(raw)
            digest=sha256(raw).hexdigest()
            replacement=SimpleNamespace(identity="replacement",label="shared-label")
            original=SimpleNamespace(identity="original",label="shared-label")
            with mock.patch.object(desktop_navigation,"_preset_path",return_value=filepath), \
                 mock.patch.object(desktop_navigation,"_window_keys",side_effect=lambda item:(item.identity,item.label)), \
                 mock.patch.object(desktop_navigation.windows,"desktop_windows",return_value=[replacement]) as windows, \
                 mock.patch.object(desktop_navigation,"_monitor_work_area",return_value=(0,0,1200,900)), \
                 mock.patch.object(desktop_navigation,"_place_window",return_value=True) as move:
                with self.assertRaisesRegex(ValueError,"exact saved window"):
                    desktop_navigation.apply_workspace_preset("Fixture",expected_digest=digest)
                move.assert_not_called()
                windows.return_value=[original]
                self.assertIn("1 of 1",desktop_navigation.apply_workspace_preset("Fixture",expected_digest=digest))
                self.assertIs(move.call_args.args[0],original)
                filepath.write_bytes(raw+b" ")
                with self.assertRaises(ValueError):
                    desktop_navigation.apply_workspace_preset("Fixture",expected_digest=digest)
                self.assertEqual(move.call_count,1)
