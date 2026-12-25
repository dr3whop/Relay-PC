"""Temporary Relay database, real Desktop grants and a simulated local tab."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from html.parser import HTMLParser
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import desktop_navigation
import form_control as form
import pdf_copy
from model import Stopped
from relay import Relay
from window_control import Target


COMMAND = "Fill local print form: Part=Parts tray; Planned_g=240; Used_g=306"
WINDOW = Target(111, 222, 333, "firefox.exe", "Print draft")
OTHER = replace(WINDOW, handle=112)
PAGE = "a" * 32


class PasteTests(TestCase):
    def setUp(self):
        self.write = self.enterContext(mock.patch.object(pdf_copy, "write_clipboard_text"))
        self.read = self.enterContext(mock.patch.object(pdf_copy, "read_clipboard_text"))
        self.text = " Heading\n" + "\t- résumé 📋\n" * 1000
        self.read.return_value = self.text
        self.field = form.PasteField(123, "📋old\r\nend", 2, 5)
        self.observe = mock.Mock(return_value=self.field)
        self.send = mock.Mock()
        self.guard = mock.Mock()

    def execute(self):
        form.paste_field(self.text, observe=self.observe, paste=self.send,
                         guard=self.guard, commit=lambda dispatch: dispatch())

    def test_pastes_long_formatted_text_once_and_verifies_selection_replacement(self):
        expected = "📋" + self.text.replace("\n", "\r\n") + "\r\nend"
        self.observe.side_effect = [self.field, self.field, replace(self.field, value=expected)]
        self.execute()
        self.write.assert_called_once_with(self.text)
        self.send.assert_called_once_with(self.field.control)

    def test_changed_clipboard_or_selection_prevents_dispatch(self):
        self.read.return_value = "a newer clipboard entry"
        with self.assertRaisesRegex(ValueError, "clipboard changed"):
            self.execute()
        self.read.return_value = self.text
        self.observe.side_effect = [self.field, replace(self.field, start=3)]
        with self.assertRaisesRegex(ValueError, "field or selection changed"):
            self.execute()
        self.send.assert_not_called()

    def test_partial_paste_fails_readback_without_retrying(self):
        self.observe.side_effect = [self.field, self.field, replace(self.field, value=self.text[:-10])]
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            self.execute()
        self.send.assert_called_once()

    def test_clipboard_changed_at_dispatch_stops_paste(self):
        version = mock.Mock(side_effect=[1, 1, 2])
        with self.assertRaisesRegex(ValueError, "clipboard changed"):
            form.paste_field(self.text, observe=self.observe, paste=self.send,
                             guard=self.guard, commit=lambda dispatch: dispatch(), clipboard_version=version)
        self.send.assert_not_called()

    def test_pastes_existing_text_without_rewriting_clipboard(self):
        after = replace(self.field, value="📋" + self.text + "\r\nend")
        self.observe.side_effect = [self.field, self.field, after]
        form.paste_field(None, observe=self.observe, paste=self.send,
                         guard=self.guard, commit=lambda dispatch: dispatch())
        self.write.assert_not_called()
        self.send.assert_called_once_with(self.field.control)

    def test_empty_clipboard_stops_before_field_access(self):
        self.read.return_value = ""
        with self.assertRaisesRegex(ValueError, "clipboard has no text"):
            form.paste_field(None, observe=self.observe, paste=self.send,
                             guard=self.guard, commit=lambda dispatch: dispatch())
        self.observe.assert_not_called()
        self.send.assert_not_called()

    def test_quick_paste_routes_original_multiline_payload_without_model(self):
        task = mock.Mock(approved=False)
        arguments = [mock.Mock() for _ in range(6)]
        with mock.patch.object(desktop_navigation, "_quick_paste", return_value="verified") as quick_paste:
            result = desktop_navigation.run_desktop(
                task, mock.Mock(), {"prompt": "Paste text:\r\n" + self.text}, *arguments)
        self.assertEqual(result, "verified")
        quick_paste.assert_called_once_with(task, self.text, arguments[0], arguments[3], arguments[4])


class Tab(HTMLParser):
    """Test the actual inert sample markup. No browser, SendInput or operating system calls."""
    def __init__(self, owner):
        super().__init__()
        self.controls, self.writes = [], []
        self.feed(form.MARKUP)
        self.close()
        self.view = form.View(owner, WINDOW, PAGE, tuple(self.controls), local=True,
                              visible=True, focused=True, can_submit=False, submitted=False)
        self.before, self.after = mock.Mock(), mock.Mock()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in ("section", "label", "input") or any(k.startswith("on") for k in attrs):
            raise AssertionError("Sample markup must have no submission or scripting path.")
        if tag == "input":
            if attrs.keys() != {"id", "type", "autocomplete", "maxlength"} or attrs["type"] != "text":
                raise AssertionError("Unexpected input capability.")
            self.controls.append(form.Control(attrs["id"], "", attrs["type"], visible=True, editable=True))

    def observe(self):
        return self.view

    def edit(self, name, value):
        self.view = replace(self.view, controls=tuple(replace(c, value=value) if c.name == name else c
                                                      for c in self.view.controls))

    def set_if_unchanged(self, view, change):
        self.before()
        if self.view != view:
            raise ValueError("Lost the original tab.")
        if not any(c.name == change.name and c.value == "" for c in view.controls):
            raise AssertionError("A field was overwritten or misdirected.")
        self.writes.append(change)
        self.edit(change.name, change.value)
        self.after()


class FormTests(TestCase):
    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.core = Relay(self.folder, studio=mock.Mock())
        self.addCleanup(lambda: self.core.close())
        form.migrate(self.core.db)
        self.session = self.core.auth("desktop", self.core.login("desktop", self.core.pin)["token"])
        self.actor = self.session["id"]
        ticket = self.core.submit(dict(mode="desktop", prompt=COMMAND, desktopScope="entire",
                                       desktopAuto=True), self.session)
        self.jid, self.topic = ticket["id"], ticket["topic"]
        self.job = self.core.job(self.jid)
        self.core.running = self.jid
        self.core.update(self.jid, state="running")
        self.tab = Tab(self.actor)
        self.stage = mock.Mock()
        self.task = self.core.desktop.tasks[self.jid]
        form.bind(self.core, self.job, WINDOW, PAGE)

    def guard(self):
        if self.core.running != self.jid:
            raise Stopped()

    def commit(self, apply):
        with self.core.lock:
            self.guard()
            return apply()

    def execute(self):
        return form.run(self.core, self.job, WINDOW, PAGE, self.tab,
                        guard=self.guard, commit=self.commit, stage=self.stage)

    def receipt(self):
        return self.core.one("SELECT * FROM print_form_operations WHERE job_id=?", self.jid)

    def test_exact_owner_command_only(self):
        self.assertEqual(form.parse(COMMAND), ("Parts tray", "240", "306"))
        self.assertEqual(form.parse("Fill local print form: Part=Guide-5; Planned_g=0; Used_g=5000"),
                         ("Guide-5", "0", "5000"))
        self.assertIsNone(form.parse("Switch to Firefox"))
        for prompt in (COMMAND + "; submit", COMMAND + "\nEnter", COMMAND.replace("240", "240.2"),
                       COMMAND.replace("306", "1" * 7), COMMAND.replace("Parts tray", "<script>"),
                       COMMAND.replace("Part=", "Password="), "Fill local print form now"):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                form.parse(prompt)

    def test_actual_grant_and_simulated_window_switch_verify_all_fields_without_submit(self):
        self.tab.view = replace(self.tab.view, target=OTHER)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.tab.writes, [])

        def activate(target, guard, commit):
            guard()
            self.tab.view = replace(self.tab.view, target=target)
            return target

        with (mock.patch.object(desktop_navigation.apps, "catalog", return_value=[]),
              mock.patch.object(desktop_navigation.windows, "activate", side_effect=activate) as switch):
            nav = desktop_navigation.Navigator(self.task, self.stage, mock.Mock(), self.guard, self.commit)
            nav.select(WINDOW)
            self.assertIn("Verified all three", self.execute())
            switch.assert_called_once()
        self.assertEqual([c.value for c in self.tab.view.controls], ["Parts tray", "240", "306"])
        self.assertFalse(self.tab.view.submitted)
        self.assertEqual(self.receipt()["state"], "verified")
        self.assertNotIn("Parts tray", str(self.receipt()))
        self.assertNotIn(self.task.choice.token, str(self.receipt()))
        self.assertNotIn(PAGE, str(self.receipt()))
        self.execute()
        self.assertEqual(len(self.tab.writes), 3)
        self.tab.edit("Part", "Manual change")
        with self.assertRaisesRegex(ValueError, "overwrite"):
            self.execute()
        self.assertEqual(len(self.tab.writes), 3)

    def test_missing_ambiguous_hidden_password_or_nonlocal_controls_stop_before_input(self):
        original = self.tab.view
        controls = original.controls
        changes = [dict(controls=controls[:-1]), dict(controls=controls + controls[:1]),
                   dict(controls=controls[:2] + controls[:1]), dict(visible=False),
                   dict(focused=False), dict(local=False), dict(can_submit=True), dict(submitted=True),
                   dict(actor="phone"), dict(page_id="b" * 32), dict(target=OTHER),
                   dict(target=replace(WINDOW, pid=555)), dict(target=replace(WINDOW, generation=77)),
                   dict(target=replace(WINDOW, title="Other page"))]
        for update in (dict(kind="password"), dict(editable=False), dict(visible=False), dict(value="99")):
            changes.append(dict(controls=controls[:2] + (replace(controls[-1], **update),)))
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.tab.view = replace(original, **change)
                self.execute()
        self.assertEqual(self.tab.writes, [])
        self.assertEqual(self.receipt()["state"], "prepared")

    def test_switch_after_read_does_not_touch_the_new_window_or_silently_retry(self):
        self.tab.before.side_effect = lambda: setattr(self.tab, "view", replace(self.tab.view, target=OTHER))
        with self.assertRaisesRegex(ValueError, "Lost"):
            self.execute()
        self.tab.view = replace(self.tab.view, target=WINDOW)
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            self.execute()
        self.assertFalse(self.tab.writes)

    def test_after_first_write_lost_ack_is_reconciled_and_never_duplicated(self):
        self.tab.after.side_effect = TimeoutError("Lost response")
        with self.assertRaises(TimeoutError):
            self.execute()
        self.assertEqual(self.receipt()["state"], "pending")
        self.tab.after.side_effect = None
        self.execute()
        self.assertEqual([c.name for c in self.tab.writes], list(form.FIELDS))
        self.assertEqual(self.receipt()["checked"], 3)

    def test_user_clearing_later_prefill_halts_instead_of_retyping_it(self):
        self.tab.edit("Used_g", "306")
        self.tab.after.side_effect = lambda: self.tab.edit("Used_g", "")
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            self.execute()
        self.assertEqual([c.name for c in self.tab.writes], ["Part"])

    def test_independent_readback_not_driver_claim_is_required(self):
        self.tab.set_if_unchanged = mock.Mock(return_value="Done")
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            self.execute()
        self.tab.set_if_unchanged.assert_called_once()
        self.assertEqual(self.receipt()["state"], "pending")

    def test_stop_before_input_revokes_authority(self):
        self.stage.side_effect = lambda _: self.core.cancel_task(self.jid)
        with self.assertRaises(Stopped):
            self.execute()
        self.assertFalse(self.tab.writes)
        self.assertEqual(self.receipt()["state"], "prepared")
        self.assertIsNone(self.core.desktop.status(self.actor, self.topic))

    def test_stop_after_first_field_keeps_partial_draft_and_ends_authority(self):
        self.tab.after.side_effect = lambda: self.core.cancel_task(self.jid)
        with self.assertRaises(Stopped):
            self.execute()
        self.assertEqual([c.name for c in self.tab.writes], ["Part"])
        self.assertFalse(self.tab.view.submitted)
        self.assertEqual(self.core.job(self.jid)["state"], "cancelled")
        self.assertEqual(self.receipt()["state"], "pending")

    def test_fresh_authorized_request_after_stop_skips_the_already_filled_field(self):
        self.tab.after.side_effect = lambda: self.core.cancel_task(self.jid)
        with self.assertRaises(Stopped):
            self.execute()
        old = self.jid
        self.tab.after.side_effect = None
        token = self.core.desktop.offer(self.actor, [WINDOW])["windows"][0]["id"]
        ticket = self.core.submit(dict(mode="desktop", prompt=COMMAND, desktopScope="window",
                                       topic=self.topic, window=token, desktopAuto=True), self.session)
        self.jid = ticket["id"]
        self.assertNotEqual(self.jid, old)
        self.job = self.core.job(self.jid)
        self.core.running = self.jid
        self.core.update(self.jid, state="running")
        with self.assertRaisesRegex(ValueError, "permission"):
            form.bind(self.core, self.job, OTHER, PAGE)
        form.bind(self.core, self.job, WINDOW, PAGE)
        self.execute()
        self.assertEqual(self.core.job(old)["state"], "cancelled")
        self.assertEqual(self.receipt()["state"], "verified")
        self.assertEqual([c.name for c in self.tab.writes], list(form.FIELDS))

    def test_disabled_shared_or_replacement_grant_never_inherits_a_pending_claim(self):
        self.task.automatic = False
        with self.assertRaisesRegex(ValueError, "permission"):
            self.execute()
        self.task.automatic = True
        self.core.desktop.restore(self.actor, self.topic)
        with self.assertRaisesRegex(ValueError, "permission"):
            self.execute()
        self.task.choice = self.core.desktop.grants[self.actor, self.topic]
        with self.assertRaisesRegex(ValueError, "changed"):
            self.execute()
        self.assertEqual(self.tab.writes, [])

    def test_scope_source_and_document_cannot_be_substituted(self):
        for target, page in [(OTHER, PAGE), (WINDOW, "c" * 32), (WINDOW, "")]:
            with self.subTest(target=target, page=page), self.assertRaises(ValueError):
                form.bind(self.core, self.job, target, page)
        self.core.update(self.jid, prompt=COMMAND.replace("240", "50"))
        with self.assertRaises(ValueError):
            self.execute()
        self.job = self.core.job(self.jid)
        with self.assertRaises(ValueError):
            self.execute()
        self.core.update(self.jid, prompt=COMMAND)
        self.job = self.core.job(self.jid)
        for field, bad in (("project", "legacy"), ("origin", "paired"), ("actor", "other"),
                           ("files", '["page.html"]'), ("mode", "chat")):
            self.core.update(self.jid, **{field: bad})
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.execute()
            self.core.update(self.jid, **{field: "[]" if field == "files" else self.job[field]})
        self.core.desktop.revoke(self.actor, self.topic)
        with self.assertRaises(ValueError):
            self.execute()
        self.assertFalse(self.tab.writes)

    def test_signout_or_project_switch_after_first_change_blocks_the_next_field(self):
        def change_space():
            self.core.sql("INSERT INTO project_selections VALUES(?, 'owner', 2)", self.actor)
        self.tab.after.side_effect = change_space
        with self.assertRaises(ValueError):
            self.execute()
        self.core.sql("DELETE FROM project_selections")
        self.core.sql("DELETE FROM sessions")
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual([c.name for c in self.tab.writes], ["Part"])

    def test_conflicting_poll_and_repeat_do_not_issue_a_second_field_claim(self):
        def poll(_):
            try:
                return form.advance(self.core, self.job, WINDOW, PAGE, self.tab.observe(), guard=self.guard)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = list(executor.map(poll, range(3)))
        self.assertEqual(results.count(form.Change("Part", "Parts tray")), 1)
        self.assertEqual(results.count(None), 2)

    def test_restart_keeps_receipt_without_recovering_input_authority(self):
        self.tab.after.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.execute()
        before = self.receipt()
        self.core.close()
        self.core = Relay(self.folder, studio=mock.Mock())
        form.migrate(self.core.db)
        self.assertEqual(self.receipt(), before)
        self.assertEqual(self.core.job(self.jid)["state"], "failed")
        self.assertFalse(self.core.desktop.tasks)
        with self.assertRaises(ValueError):
            form.bind(self.core, self.job, WINDOW, PAGE)
        self.core.sql("DELETE FROM jobs WHERE id=?", self.jid)
        self.assertFalse(self.receipt())
