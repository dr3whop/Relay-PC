"""Synthetic in-memory project selection and memory tests, with no running app."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import time
from unittest import TestCase

import project_spaces as spaces


class Core:
    def __init__(self):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE sessions(id TEXT PRIMARY KEY,scope TEXT,expires INTEGER);
            CREATE TABLE notes(id TEXT PRIMARY KEY,value TEXT,project TEXT NOT NULL);
            CREATE TABLE jobs(id TEXT PRIMARY KEY,project TEXT,origin TEXT,mode TEXT,state TEXT,context TEXT);
            INSERT INTO notes VALUES('l','Legacy marker','legacy'),('p','Personal marker','owner'),
                ('m','Phone marker','paired-mobile');
            CREATE TABLE workbook_grant(project TEXT PRIMARY KEY,enabled INTEGER,revision INTEGER);
            INSERT INTO workbook_grant VALUES('owner',1,2);
        """)
        for actor, scope in (("one", "desktop"), ("two", "desktop"), ("mobile", "paired")):
            self.sql("INSERT INTO sessions VALUES(?,?,?)", actor, scope, time.time() + 600)

    def sql(self, query, *args):
        with self.lock:
            return self.db.execute(query, args)

    def one(self, query, *args):
        with self.lock:
            return dict(self.sql(query, *args).fetchone() or {})

    def many(self, query, *args):
        with self.lock:
            return [dict(row) for row in self.sql(query, *args)]

    def desktop_session(self, actor):
        return self.one("SELECT id FROM sessions WHERE id=? AND scope='desktop' AND expires>?",
                        actor, time.time())


class ProjectSpacesTests(TestCase):
    def setUp(self):
        self.core = Core()
        self.addCleanup(self.core.db.close)
        spaces.migrate(self.core.db)
        self.pc, self.other, self.phone = {"id": "one"}, {"id": "two"}, {"id": "mobile"}

    def call(self, op="get", session=None, **data):
        return spaces.dispatch(self.core, self.pc if session is None else session, dict(op=op, **data))

    def note(self, state, op="memory", session=None, **data):
        return spaces.change_note(self.core, session or self.pc, state["project"], state["version"], op, data)

    def test_migration_idempotent_respects_callers_transaction_and_original_data(self):
        self.assertEqual(self.call(), dict(project="owner", version=0, memory=True, memoryRevision=0,
                                           spaces=[dict(id="owner", name="Personal")]))
        self.assertEqual(spaces.notes(self.core, "owner"), [
            dict(id="p", value="Personal marker", revision=1), dict(id="l", value="Legacy marker", revision=1)])
        self.call("create", version=0, name="Study")
        saved = self.call("memory", version=1, enabled=False, memoryRevision=0)
        self.core.sql("BEGIN IMMEDIATE")
        spaces.migrate(self.core.db)
        self.assertTrue(self.core.db.in_transaction)
        self.core.db.commit()
        self.assertEqual(self.call(), saved)
        self.assertEqual(self.core.one("SELECT count(*) n FROM notes")["n"], 3)
        self.assertEqual(self.core.many("SELECT * FROM workbook_grant"), [
            dict(project="owner", enabled=1, revision=2)])

    def test_catalog_shared_but_selection_private_and_session_bound(self):
        maker = self.call("create", version=0, name="  Maker  lab ")
        self.assertRegex(maker["project"], r"^space-[a-f0-9]{24}$")
        self.assertEqual(maker["spaces"][1], dict(id=maker["project"], name="Maker lab"))
        self.assertEqual(maker["version"], 1)
        self.assertEqual(spaces.current(self.core, True, self.pc), maker["project"])
        self.assertEqual(self.call(session=self.other)["spaces"], maker["spaces"])
        self.assertEqual(spaces.current(self.core, True, self.other), "owner")
        other = self.call("select", session=self.other, version=0, project=maker["project"])
        self.assertEqual(other, maker)
        self.assertEqual(self.call("select", version=1, project=maker["project"]), maker)
        self.core.sql("DELETE FROM sessions WHERE id='one'")
        self.assertFalse(self.core.one("SELECT 1 FROM project_selections WHERE actor='one'"))
        self.assertEqual(self.call(session=self.other), maker)
        with self.assertRaises(ValueError):
            self.call()

    def test_phone_never_gets_pc_catalog_notes_or_settings_and_expiry_blocks_every_write(self):
        owner = self.call()
        self.assertEqual(spaces.current(self.core, False, self.phone), "paired-mobile")
        self.assertEqual(spaces.context_notes(self.core, "paired-mobile"),
                         [dict(id="m", value="Phone marker", revision=1)])
        self.core.sql("UPDATE sessions SET expires=0 WHERE id='one'")
        for actor in (self.pc, self.phone, {"id": "absent"}, {"id": "mobile", "scope": "desktop"}, {}):
            with self.assertRaises(ValueError):
                spaces.current(self.core, True, actor)
            with self.assertRaises(ValueError):
                spaces.view(self.core, actor)
            with self.assertRaises(ValueError):
                self.call("create", session=actor, name="Extra", version=0)
            with self.assertRaises(ValueError):
                spaces.change_note(self.core, actor, owner["project"], 0, "memory", {"value": "x"})
        self.assertEqual(self.call(session=self.other), owner)

    def test_ids_labels_and_fields_cannot_choose_a_privilege_or_alias(self):
        maker = self.call("create", name="MaKeR", version=0)
        for name in ("maker", "Ｍａｋｅｒ", " Personal ", "Legacy", "Temporary chat", "paired-x",
                     "space-name", "", "a" * 41, "a\nb", "x\u202ey", "../p", r"C:\folder", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.call("create", name=name, version=1)
        for target in ("legacy", "paired-mobile", "space-" + "0" * 24, "Personal", None, False, {}):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.call("select", project=target, version=1)
        for data in (dict(op="create", name="Study", version=1, auto=True),
                     dict(op="select", project="owner", version=True),
                     dict(op="select", project="owner", version=1, actor="two"),
                     dict(op="get", project="owner"), dict(op="delete", version=1)):
            with self.assertRaises(ValueError):
                self.call(**data)
        self.assertEqual(self.call(), maker)

    def test_invalid_stored_selection_does_not_open_personal(self):
        self.call("create", name="Study", version=0)
        self.core.sql("PRAGMA foreign_keys=OFF")
        self.core.sql("UPDATE project_selections SET project='paired-mobile'")
        with self.assertRaises(ValueError):
            self.call()
        with self.assertRaises(ValueError):
            spaces.current(self.core, True, self.pc)
        with self.assertRaises(ValueError):
            self.call("create", version=1, name="Other")

    def test_stale_tab_after_switching_back_cannot_read_or_mutate(self):
        old = self.call()
        first = self.call("create", version=0, name="Study")
        now = self.call("select", version=1, project="owner")
        self.assertEqual(now["version"], 2)
        self.assertEqual(spaces.require_current(self.core, self.pc, "owner", 2), "owner")
        for stale in (old, first, dict(project=first["project"], version=2)):
            with self.assertRaises(ValueError):
                spaces.require_current(self.core, self.pc, stale["project"], stale["version"])
            with self.assertRaises(ValueError):
                self.note(stale, value="Wrong tab")
        with self.assertRaises(ValueError):
            self.call("create", version=0, name="Old tab")
        self.assertEqual(self.call(), now)

    def test_concurrent_switches_choose_only_one_and_abort_rolls_back_creation(self):
        def attempt(name):
            try:
                return self.call("create", name=name, version=0)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, ("Maker", "Study")))
        self.assertEqual(results.count(None), 1)
        saved = self.call()
        self.assertEqual(len(saved["spaces"]), 2)
        self.core.sql("""CREATE TRIGGER stop_switch BEFORE UPDATE ON project_selections
                         BEGIN SELECT RAISE(ABORT,'synthetic interruption'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.call("create", name="Aborted", version=1)
        self.assertEqual(self.call(), saved)

    def test_project_markers_edit_delete_and_revision_guards(self):
        maker = self.call("create", name="Maker", version=0)
        self.note(maker, value="  Maker marker  ")
        original, = spaces.notes(self.core, maker["project"])
        self.assertEqual(original["value"], "Maker marker")
        study = self.call("create", name="Study", version=1)
        self.assertEqual(spaces.notes(self.core, study["project"]), [])
        self.note(study, value="Study marker")
        for key in ("l", "p", "m", original["id"]):
            with self.assertRaises(ValueError):
                self.note(study, "remove_note", id=key, revision=1)
            with self.assertRaises(ValueError):
                self.note(study, "edit_note", id=key, value="Override", revision=1)
        maker = self.call("select", version=2, project=maker["project"])
        self.note(maker, "edit_note", id=original["id"], value="Updated", revision=1)
        self.assertEqual(spaces.notes(self.core, maker["project"]),
                         [dict(original, value="Updated", revision=2)])
        for revision in (1, True, "2", None):
            with self.assertRaises(ValueError):
                self.note(maker, "remove_note", id=original["id"], revision=revision)
        self.note(maker, "remove_note", id=original["id"], revision=2)
        self.assertEqual(spaces.notes(self.core, maker["project"]), [])
        self.assertEqual([n["value"] for n in spaces.context_notes(self.core, study["project"])], ["Study marker"])
        personal = self.call("select", version=3, project="owner")
        self.note(personal, "remove_note", id="l", revision=1)
        self.assertEqual([n["id"] for n in spaces.notes(self.core, "owner")], ["p"])

    def test_memory_off_stops_injection_retains_review_and_follows_project_across_sessions(self):
        off = self.call("memory", version=0, enabled=False, memoryRevision=0)
        self.assertEqual((off["memory"], off["memoryRevision"], off["version"]), (False, 1, 0))
        self.assertEqual(self.call(session=self.other), off)
        self.assertEqual(spaces.context_notes(self.core, "owner"), [])
        self.assertEqual(spaces.context_notes(self.core, "legacy"), [])
        self.assertEqual(len(spaces.notes(self.core, "owner")), 2)
        self.assertTrue(spaces.memory_enabled(self.core, "paired-mobile"))
        for enabled, revision in ((True, 0), (True, True), (1, 1), ("false", 1)):
            with self.assertRaises(ValueError):
                self.call("memory", session=self.other, enabled=enabled, version=0, memoryRevision=revision)
        study = self.call("create", name="Study", version=0)
        self.assertTrue(study["memory"])
        self.note(study, value="Study marker")
        self.call("memory", version=1, enabled=False, memoryRevision=0)
        self.call("memory", session=self.other, version=0, enabled=True, memoryRevision=1)
        self.assertEqual(len(spaces.context_notes(self.core, "owner")), 2)
        self.assertEqual(len(spaces.context_notes(self.core, "legacy")), 1)
        self.assertEqual(spaces.context_notes(self.core, study["project"]), [])
        self.assertEqual(len(spaces.notes(self.core, study["project"])), 1)

    def test_note_limits_are_independent_and_edits_count_only_the_replacement(self):
        maker = self.call("create", name="Maker", version=0)
        for _ in range(7):
            self.note(maker, value="a" * 350)
        self.note(maker, value="b" * 150)
        note = spaces.notes(self.core, maker["project"])[0]
        with self.assertRaises(ValueError):
            self.note(maker, value="c")
        with self.assertRaises(ValueError):
            self.note(maker, "edit_note", id=note["id"], revision=1, value="c" * 151)
        self.note(maker, "edit_note", id=note["id"], revision=1, value="c" * 150)
        second = self.call("create", name="Study", version=1)
        self.note(second, value="d" * 350)
        for fields in (dict(value="x" * 351), dict(value="\0"), dict(value=[]), dict(value=" "),
                       dict(value="x", project="owner"), dict(value="x", revision=3)):
            with self.assertRaises(ValueError):
                self.note(second, **fields)
        self.assertEqual(len(spaces.notes(self.core, second["project"])), 1)
