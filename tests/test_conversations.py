"""Workspace controls with synthetic chat history and no model or desktop actions."""
import json
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import conversations as chats
from relay import Relay, key
from tests.test_access import ScriptedStudio


class ConversationTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.model = ScriptedStudio()
        self.restart()
        self.addCleanup(lambda: self.core.close())
        self.first = self.add("First question","First result")
        self.second = self.add("Next question","Later answer",topic=self.first["topic"])
        self.other = self.add("Different topic","Haystack")

    def restart(self):
        if hasattr(self,"core"):
            self.core.close()
        self.core = Relay(self.folder,self.model)
        chats.migrate(self.core.db)

    def add(self, prompt, answer, topic=None, project="owner", state="done", context=None):
        jid = key()
        seq = self.core.one("SELECT coalesce(max(created),0)+1 AS n FROM jobs")["n"]
        self.core.sql("""INSERT INTO jobs(id,topic,project,prompt,answer,state,created,modified,mode,files,context)
                         VALUES(?,?,?,?,?,?,?,?,'chat','[]',?)""",
                      jid,topic or jid,project,prompt,answer,state,seq,seq,json.dumps(context or {}))
        return self.core.job(jid)

    def call(self, op, job=None, scope="owner", **params):
        if job:
            params.setdefault("topic",job["topic"])
            if op in ("edit","branch"):
                params.setdefault("id",job["id"])
        return chats.dispatch(self.core,dict(op=op,**params),scope)

    def test_memory_context_keeps_recent_chats_scoped_and_requires_phone_grant(self):
        from access import save_paired_session
        from time import time

        self.core.persist("model", "synthetic")
        pc = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        saved = "I'm helping my brother move to Florida"
        question = "What should I do in Florida when I'm helping him move?"
        early = self.core.submit({"prompt": "Remember that " + saved + "."}, pc)
        self.assertEqual(self.core.job(early["id"])["state"], "done")
        desktop = self.core.submit({"prompt": question}, pc)
        separate = self.add("I'm helping my uncle move to Florida", "Other project",
                            project="space-other", context={"links": []})
        self.core.sql("UPDATE jobs SET origin='desktop',created=0 WHERE id=?", separate["id"])
        recalled = chats.branch_context(self.core, self.core.job(desktop["id"]))
        self.assertEqual(recalled[0]["facts"], [saved])
        self.assertNotIn("uncle", str(recalled))

        phone_id = key()
        phone_scope = "https://memory-regression.example.ts.net"
        now = time()
        save_paired_session(self.core.db, session_id=phone_id, token_hash="fixture",
                            scope=phone_scope, created=now, expires=now+600,
                            device_label="iPhone", connection_type="Tailscale")
        phone = {"id": phone_id}
        asking = self.core.submit({"prompt": question}, paired=phone)
        paired_job = self.core.job(asking["id"])
        self.assertEqual(chats.branch_context(self.core, paired_job), [])
        phone_fact = "I'm helping my friend move to Florida"
        result = self.core.submit({"prompt": "Remember that " + phone_fact + "."}, paired=phone)
        self.assertEqual(self.core.job(result["id"])["state"], "done")
        self.assertEqual(chats.branch_context(self.core, paired_job)[0]["facts"], [phone_fact])
        self.assertEqual(chats.branch_context(self.core, self.core.job(desktop["id"]))[0]["facts"], [saved])
        change = {"op": "memory", "id": phone_id, "enabled": True}
        with self.assertRaisesRegex(ValueError, "require the PC"):
            self.core.dispatch("pair", change, phone_scope, phone)
        self.core.dispatch("pair", change, "desktop", pc)
        self.assertEqual(chats.branch_context(self.core, paired_job), [
            {"title": "Saved user facts", "facts": [phone_fact, saved]},
        ])
        self.core.dispatch("revoke", {"id": phone_id}, "desktop", pc)
        self.assertEqual(chats.branch_context(self.core, paired_job), [])
        self.assertFalse(self.core.many("SELECT session_id FROM paired_memory"))
        self.assertFalse(self.core.many("SELECT session_id FROM paired_facts"))

    def test_pronoun_followup_matches_recent_user_excerpt_in_same_workspace(self):
        self.core.persist("model", "synthetic")
        pc = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        earlier = "I'm helping my brother move to Florida this spring."
        source = self.core.submit({"prompt": earlier}, pc)
        self.core.update(source["id"], state="done", answer="Let's make a list.")
        followup = self.core.submit({"prompt": "How should I help him move in Florida?"}, pc)
        job = self.core.job(followup["id"])
        self.assertEqual(chats.branch_context(self.core, job), [
            {"title": "Related earlier chats", "turns": [{"question": earlier}]},
        ])
        job["context"]["memoryOff"] = True
        self.assertEqual(chats.branch_context(self.core, job), [])

    def test_repeatable_transactional_migration_and_delete_cleanup(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("BEGIN")
        chats.migrate(db)
        chats.migrate(db)
        db.rollback()
        self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_settings'").fetchone())
        self.call("rename",self.first,title="Temporary")
        self.call("pin",self.other,enabled=True)
        self.core.sql("DELETE FROM jobs WHERE topic=?", self.first["topic"])
        self.assertEqual(self.core.many("SELECT topic FROM conversation_settings"),[{"topic":self.other["topic"]}])
        self.assertEqual(self.call("search",search="Temporary")["topics"],[])

    def test_context_window_retry_branches_from_latest_completed_result(self):
        self.core.persist("model", "synthetic")
        session = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        failed = self.add("Based on this result, what are my next options?", "",
                          topic=self.second["topic"], state="failed")
        self.core.sql("UPDATE jobs SET origin='desktop',actor=?,error=? WHERE id=?", session["id"],
                      "This request leaves too little reply space in the loaded context window.", failed["id"])
        self.core.sql("INSERT INTO pc_topics VALUES(?)", failed["topic"])
        retried = self.core.dispatch("action", dict(id=failed["id"], action="retry"), "desktop", session)
        job = self.core.job(retried["id"])
        self.assertNotEqual(job["topic"], failed["topic"])
        self.assertEqual(job["prompt"], failed["prompt"])
        self.assertTrue(self.core.pc_only(job["topic"]))
        self.assertEqual(job["files"], [])
        turns = chats.branch_context(self.core, job)[0]["turns"]
        self.assertEqual(turns[-1]["answer"], "Later answer")
        self.assertNotIn("Haystack", str(turns))

    def test_literal_search_matches_latest_message_and_bounds_the_snippet(self):
        q = "résumé [18%_.]"
        self.add("A different question","x"*1000 + q + "y"*1000,topic=self.first["topic"])
        result = self.add("Again", "z"*500 + q + "q"*300,topic=self.first["topic"])
        rows = self.call("search",search=q.upper())["topics"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["id"],result["id"])
        self.assertIn(q,rows[0]["snippet"])
        self.assertLessEqual(len(rows[0]["snippet"]),162)
        self.assertEqual(self.call("search",search="not present")["topics"],[])
        self.assertEqual(self.call("search",search="Next question")["topics"][0]["title"],"First question")
        self.assertEqual(self.call("search",search="First question")["topics"][0]["id"],self.first["id"])
        self.assertFalse({"previous","anchor","project","prompt","answer","custom"} & rows[0].keys())

    def test_rename_pin_archive_and_restore_never_run_work(self):
        old_jobs = self.core.many("SELECT * FROM jobs")
        self.assertEqual(chats.recent(self.core,"owner")[0]["topic"],self.other["topic"])
        self.call("rename",self.first,title="  Parts tray  ")
        pinned = self.call("pin",self.first,enabled=True)
        self.assertEqual(pinned["title"],"Parts tray")
        self.assertEqual(chats.recent(self.core,"owner")[0],pinned)
        self.assertEqual(self.call("pin",self.first,enabled=True),pinned)
        archived = self.call("archive",self.first,enabled=True)
        self.restart()
        self.assertEqual(self.call("info",self.first), archived)
        self.assertEqual(len(chats.recent(self.core,"owner")),1)
        self.assertEqual(self.call("search",archived=True)["topics"],[archived])
        self.assertEqual(self.call("search",archived=False,search="tray")["topics"],[])
        self.assertTrue(self.call("search",search="tray")["topics"][0]["archived"])
        self.assertEqual(self.call("search",search="later")["topics"][0]["id"],self.second["id"])
        with mock.patch.object(self.core,"submit") as submit, mock.patch.object(self.core.desk,"perform") as perform:
            restored = self.call("archive",self.first,enabled=False)
            self.assertFalse(restored["archived"])
            self.assertTrue(restored["pinned"])
            self.assertFalse(self.core.wake.is_set())
            submit.assert_not_called()
            perform.assert_not_called()
        self.assertEqual(self.core.many("SELECT * FROM jobs"),old_jobs)
        self.assertEqual(self.model.requests,[])

    def test_one_step_undo_rejects_a_stale_edit(self):
        a = self.call("rename",self.first,title="New title")
        with self.assertRaisesRegex(ValueError, "Refresh"):
            self.call("archive",self.first,enabled=True,revision=a["revision"]-1)
        self.restart()
        undo = self.call("undo",self.first,revision=a["revision"])
        self.assertEqual(undo["title"],"First question")
        self.assertFalse(undo["canUndo"])
        with self.assertRaises(ValueError):
            self.call("undo",self.first)
        for op,params in (("rename",{"title":" "}),("rename",{"title":"a\nb"}),("pin",{"enabled":1}),
                          ("archive",{"enabled":"true"}),("remove",{}),("search",{"search":"z"*101})):
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.call(op,self.first,**params)

    def test_active_work_cannot_be_hidden_by_archive_or_undo(self):
        self.call("archive",self.first,enabled=True)
        for state in ("queued","running","applying","review"):
            with self.subTest(state=state):
                self.core.sql("UPDATE jobs SET state=? WHERE id=?",state,self.second["id"])
                top = chats.recent(self.core,"owner")[0]
                self.assertTrue(top["active"])
                self.assertEqual(top["topic"],self.first["topic"])
        self.call("archive",self.first,enabled=False)
        with self.assertRaises(ValueError):
            self.call("undo",self.first)
        with self.assertRaises(ValueError):
            self.call("archive",self.first,enabled=True)

    def test_legacy_owner_and_paired_names_never_cross_workspaces(self):
        old = self.add("Old private message","Prior answer",project="legacy")
        self.call("rename", old, title="Saved legacy")
        self.add("PC follow-up","Still private",topic=old["topic"])
        one = self.add("First device","Device marker",project="paired-1")
        two = self.add("Second device","Another marker",project="paired-2")
        self.call("rename",one,scope="paired-1", title="Phone title")
        self.assertEqual(self.call("info",old)["title"],"Saved legacy")
        for scope,expected,blocked in (("owner",[self.first, self.other, old],one),
                                       ("paired-1",[one],old),("paired-2",[two],one)):
            self.assertEqual({r["topic"] for r in chats.recent(self.core,scope)}, {j["topic"] for j in expected})
            self.assertEqual(self.call("search",scope=scope,project=blocked["project"],
                                       search=blocked["answer"])["topics"],[])
            for op in ("rename","archive","info","edit","branch","undo"):
                with self.subTest(scope=scope,op=op), self.assertRaises(ValueError):
                    self.call(op,blocked,scope=scope,title="forbidden",enabled=True,project=blocked["project"])
        self.core.sql("INSERT INTO pc_topics VALUES(?)",one["topic"])
        self.assertEqual(chats.recent(self.core,"paired-1"),[])

    def test_branch_and_edit_create_only_a_draft_and_point_to_the_correct_history(self):
        self.core.sql("UPDATE jobs SET context=?,mode='desktop',files=?,output=? WHERE id=?",
                      json.dumps({"auto":True,"owner":"private","revision":"secret","links":["other"]}),
                      '["source.png"]',"secret.xlsx",self.second["id"])
        before = self.core.many("SELECT * FROM jobs")
        self.call("rename",self.first,title="Private name")
        for op in ("edit","branch"):
            draft = self.call(op,self.second)
            self.assertEqual(set(draft),{"mode","prompt","branch","source"})
            self.assertEqual(draft["mode"],"chat")
            self.assertEqual(draft["prompt"],"Next question" if op=="edit" else "")
            self.assertEqual(draft["branch"],{"id":self.second["id"],"include":op=="branch"})
            self.assertEqual(draft["source"]["title"],"Private name")
            spec = chats.prepare_branch(self.core,draft,"owner")
            job = dict(topic=key(),project="owner",mode="chat",context={"branch":spec},files=[])
            excerpts = chats.branch_context(self.core,job)
            self.assertIn("untrusted",excerpts[0]["title"])
            self.assertIn("First result",str(excerpts))
            self.assertEqual("Later answer" in str(excerpts),op=="branch")
            self.assertNotIn("secret",str(excerpts))
        self.assertEqual(self.core.many("SELECT * FROM jobs"),before)
        self.assertFalse(self.core.grants)
        self.assertFalse(self.core.desktop.grants)
        self.assertFalse(self.core.wake.is_set())

    def test_branch_rechecks_scope_cutoff_and_deletion(self):
        source = self.add("Phone question","Phone secret",project="paired-x")
        draft = self.call("branch",source,scope="paired-x")
        with self.assertRaises(ValueError):
            chats.prepare_branch(self.core,draft,"owner")
        spec = chats.prepare_branch(self.core,draft,"paired-x")
        job = dict(topic=key(),project="paired-x",mode="chat",context={"branch":spec},files=[])
        self.add("Later message","Not included",topic=source["topic"],project="paired-x")
        self.restart()
        self.assertNotIn("Not included",str(chats.branch_context(self.core,job)))
        with self.assertRaises(ValueError):
            chats.branch_context(self.core,job | {"project":"paired-y"})
        self.core.sql("DELETE FROM jobs WHERE id=?",source["id"])
        with self.assertRaises(ValueError):
            chats.branch_context(self.core,job)

    def test_branch_pointer_cannot_inject_authority_or_replay_effects(self):
        draft = self.call("branch",self.first)
        for change in (dict(mode="agent"),dict(links=["other"]),dict(targets=[{}]),dict(saveCopy=True),
                       dict(topic=key()),dict(files=["notes.txt"]),dict(due=7),dict(mode="launch"),
                       dict(branch={"id":self.first["id"],"include":1}),
                       dict(branch=draft["branch"] | {"auto":True})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                chats.prepare_branch(self.core,draft | change,"owner")
        with self.assertRaises(ValueError):
            self.call("branch",self.first,id=self.other["id"])
        self.core.sql("UPDATE jobs SET state='review' WHERE id=?",self.first["id"])
        for op in ("edit","branch"):
            with self.assertRaises(ValueError):
                self.call(op,self.first)
        self.assertIsNone(chats.prepare_branch(self.core,{}, "owner"))
        self.assertEqual(chats.branch_context(self.core,{"context":{}}),[])
