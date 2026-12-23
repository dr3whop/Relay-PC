"""Synthetic mail/calendar cases, independent of Relay and all providers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from tests.fake_delivery import Action, Delivery, Destination, FakeService, Origin, Outcome, Request, Sample


class DeliveryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clock = self.enterContext(mock.patch("tests.fake_delivery.time", return_value=10))
        for target in ("socket.socket", "socket.getaddrinfo", "subprocess.Popen"):
            self.enterContext(mock.patch(target, side_effect=AssertionError("Unexpected external access")))
        self.restart()
        revision = self.service.grant("sample-a", "account-a", Action.SEND)
        self.send = Request("test-1", Origin.OWNER, "sample-a", Destination("account-a", ("person-a",)),
                            revision, Action.SEND, Sample.SUMMARY)

    def restart(self):
        if hasattr(self, "client"):
            self.client.db.close()
            self.service.db.close()
        db = self.enterContext(closing(sqlite3.connect(self.root / "service.sqlite")))
        self.service = FakeService(db)
        db = self.enterContext(closing(sqlite3.connect(self.root / "client.sqlite")))
        self.client = Delivery(db, self.service, session_until=20)

    def effects(self):
        return self.service.db.execute("SELECT count(*) FROM fake_receipts").fetchone()[0]

    def test_untrusted_sample_stays_an_unsent_draft(self):
        draft = replace(self.send, action=Action.DRAFT, sample=Sample.UNTRUSTED)
        self.assertEqual(self.client.prepare(draft), Outcome("draft"))
        self.restart()
        with mock.patch.object(self.service, "accept") as accept:
            self.assertEqual(self.client.dispatch(draft), Outcome("draft"))
            self.assertEqual(self.client.cancel(draft), Outcome("cancelled"))
            self.assertEqual(self.client.prepare(draft), Outcome("cancelled"))
            accept.assert_not_called()
        with self.assertRaises(ValueError):
            self.client.prepare(replace(draft, action=Action.SEND))
        with self.assertRaises(PermissionError):
            self.service.accept(draft, draft.digest())
        self.assertEqual(self.effects(), 0)

    def test_origin_destination_and_contents_are_typed_and_explicit(self):
        with self.assertRaises(ValueError):
            Delivery(self.client.db, object(), session_until=20)
        with self.assertRaises(ValueError):
            Delivery(self.client.db, self.service, session_until=float("nan"))
        forged = mock.Mock()
        with self.assertRaises(ValueError):
            self.client.prepare(forged)
        with self.assertRaises(ValueError):
            self.service.accept(forged, self.send.digest())
        forged.digest.assert_not_called()
        for origin in (Origin.PHONE, Origin.LEGACY, Origin.MODEL, Origin.CONTENT, "owner-pc", None):
            with self.subTest(origin=origin), self.assertRaises(PermissionError):
                self.client.prepare(replace(self.send, origin=origin))
        for changes in (dict(project="elsewhere"), dict(destination="person-a"), dict(action="send"),
                        dict(sample="arbitrary payload"), dict(revision=True), dict(request_id=""),
                        dict(destination=Destination("unknown", ("person-a",)))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.client.prepare(replace(self.send, **changes))
        self.assertEqual(self.effects(), 0)

    def test_missing_ambiguous_and_unrecognized_recipients(self):
        for recipients in ((), ("unknown",), ("person-a", "person-b"), ("person-a", "person-a"), "person-a"):
            with self.subTest(recipients=recipients), self.assertRaisesRegex(ValueError, "recipient"):
                self.client.prepare(replace(self.send, destination=Destination("account-a", recipients)))
        self.assertEqual(self.client.db.execute("SELECT count(*) FROM fake_intents").fetchone()[0], 0)
        self.assertEqual(self.effects(), 0)

    def test_stable_id_and_digest_bind_all_effect_fields(self):
        self.client.prepare(self.send)
        done = self.client.dispatch(self.send)
        self.assertEqual(done.state, "delivered")
        digest = self.send.digest()
        self.restart()
        self.assertEqual(self.send.digest(), digest)
        self.assertEqual(self.client.prepare(self.send), done)
        self.assertEqual(self.client.dispatch(self.send), done)
        self.assertEqual(self.service.accept(self.send, digest), done.receipt)
        for changes in (dict(project="sample-b"), dict(action=Action.INVITE), dict(revision=2),
                        dict(sample=Sample.MEETING), dict(destination=Destination("account-b", ("person-a",))),
                        dict(destination=Destination("account-a", ("person-b",)))):
            changed = replace(self.send, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.client.prepare(changed)
            with self.assertRaisesRegex(ValueError, "digest"):
                self.service.accept(changed, digest)
        changed = replace(self.send, sample=Sample.MEETING)
        with self.assertRaisesRegex(ValueError, "reused"):
            self.service.accept(changed, changed.digest())
        self.assertEqual(self.effects(), 1)

    def test_service_linearizes_concurrent_duplicate_accepts(self):
        def submit(_):
            with closing(sqlite3.connect(self.root / "service.sqlite")) as db:
                return FakeService(db).accept(self.send, self.send.digest())

        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(submit, range(12)))
        self.assertEqual(len(set(receipts)), 1)
        self.assertEqual(self.effects(), 1)

    def test_concurrent_workers_claim_only_once_and_new_request_gets_own_receipt(self):
        calls = []
        real_accept = FakeService.accept

        def counted(service, request, digest):
            calls.append(request.request_id)
            return real_accept(service, request, digest)

        def run(_):
            with (closing(sqlite3.connect(self.root / "client.sqlite")) as db,
                  closing(sqlite3.connect(self.root / "service.sqlite")) as server):
                worker = Delivery(db, FakeService(server), session_until=20)
                worker.prepare(self.send)
                return worker.dispatch(self.send)

        with mock.patch.object(FakeService, "accept", counted), ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, range(12)))
        self.assertIn(Outcome("delivered", 1), results)
        self.assertEqual(calls, [self.send.request_id])
        self.assertEqual(self.effects(), 1)
        intentional = replace(self.send, request_id="test-2")
        self.client.prepare(intentional)
        self.assertEqual(self.client.dispatch(intentional), Outcome("delivered", 2))
        self.assertEqual(self.effects(), 2)

    def test_invites_require_separate_account_project_and_capability(self):
        revision = self.service.grant("sample-b", "account-b", Action.INVITE)
        invite = Request("invite", Origin.OWNER, "sample-b", Destination("account-b", ("person-b",)),
                         revision, Action.INVITE, Sample.MEETING)
        for index, changes in enumerate((dict(project="sample-a"), dict(action=Action.SEND),
                                         dict(destination=self.send.destination))):
            bad = replace(invite, request_id=f"bad-{index}", **changes)
            self.client.prepare(bad)
            self.assertEqual(self.client.dispatch(bad), Outcome("cancelled"))
        self.assertEqual(self.effects(), 0)
        self.client.prepare(invite)
        self.assertEqual(self.client.dispatch(invite).state, "delivered")
        self.assertEqual(self.effects(), 1)

    def test_revoke_regrant_or_read_only_grant_does_not_authorize_old_work(self):
        self.client.prepare(self.send)
        self.service.revoke("sample-a", "account-a")
        with self.assertRaises(PermissionError):
            self.service.accept(self.send, self.send.digest())
        revision = self.service.grant("sample-a", "account-a", Action.SEND)
        self.assertGreater(revision, self.send.revision)
        self.restart()
        self.assertEqual(self.client.dispatch(self.send), Outcome("cancelled"))
        revision = self.service.grant("sample-a", "account-a", None)
        read_only = replace(self.send, request_id="read-only", revision=revision)
        self.client.prepare(read_only)
        self.assertEqual(self.client.dispatch(read_only), Outcome("cancelled"))
        self.assertEqual(self.effects(), 0)

    def test_expired_session_prevents_dispatch_and_submission(self):
        self.client.prepare(self.send)
        self.clock.return_value = 20
        self.assertEqual(self.client.dispatch(self.send), Outcome("cancelled"))
        with self.assertRaises(PermissionError):
            self.client.prepare(replace(self.send, request_id="test-2"))
        self.assertEqual(self.effects(), 0)

    def test_stop_survives_restart_and_cannot_undo_a_finished_request(self):
        self.client.prepare(self.send)
        self.assertEqual(self.client.cancel(self.send), Outcome("cancelled"))
        self.restart()
        self.assertEqual(self.client.dispatch(self.send), Outcome("cancelled"))
        self.assertEqual(self.effects(), 0)
        new = replace(self.send, request_id="test-2")
        self.client.prepare(new)
        done = self.client.dispatch(new)
        self.assertEqual(done.state, "delivered")
        self.assertEqual(self.client.cancel(new), done)
        self.assertEqual(self.effects(), 1)

    def test_timeout_without_a_receipt_stays_unknown_no_automatic_resend(self):
        self.client.prepare(self.send)
        with mock.patch.object(self.service, "accept", side_effect=TimeoutError):
            self.assertEqual(self.client.dispatch(self.send), Outcome("unknown"))
        self.restart()
        with mock.patch.object(self.service, "accept") as accept:
            self.assertEqual(self.client.prepare(self.send), Outcome("unknown"))
            self.assertEqual(self.client.dispatch(self.send), Outcome("unknown"))
            self.assertEqual(self.client.reconcile(self.send), Outcome("unknown"))
            self.assertEqual(self.client.cancel(self.send), Outcome("unknown"))
            accept.assert_not_called()
        self.assertEqual(self.effects(), 0)

    def test_lost_reply_reconciles_by_receipt_after_restart(self):
        accept = self.service.accept

        def lost_reply(*args):
            accept(*args)
            raise TimeoutError

        self.client.prepare(self.send)
        with mock.patch.object(self.service, "accept", side_effect=lost_reply):
            self.assertEqual(self.client.dispatch(self.send), Outcome("unknown"))
        self.assertEqual(self.effects(), 1)
        self.restart()
        with mock.patch.object(self.service, "accept") as repeat:
            with mock.patch.object(self.service, "lookup", side_effect=TimeoutError):
                self.assertEqual(self.client.reconcile(self.send), Outcome("unknown"))
            done = self.client.reconcile(self.send)
            self.assertEqual(done, Outcome("delivered", 1))
            self.assertEqual(self.client.dispatch(self.send), done)
            repeat.assert_not_called()
        self.assertEqual(self.effects(), 1)

    def test_crash_after_accept_and_revocation_leave_unverified_outcome(self):
        self.client.prepare(self.send)
        record = self.client._record

        def crash(request, state, receipt=None):
            if state == "delivered":
                raise RuntimeError("Interrupted before storing receipt")
            return record(request, state, receipt)

        with mock.patch.object(self.client, "_record", side_effect=crash), self.assertRaises(RuntimeError):
            self.client.dispatch(self.send)
        self.restart()
        self.service.revoke("sample-a", "account-a")
        self.assertEqual(self.client.reconcile(self.send), Outcome("unknown"))
        self.assertEqual(self.client.dispatch(self.send), Outcome("unknown"))
        self.assertEqual(self.effects(), 1)
