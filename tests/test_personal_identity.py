"""Presentation defaults preserve workspace, device and voice permissions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from starlette.testclient import TestClient

import personal_identity
import preferences
import relay
from tests.test_access import ScriptedStudio


class PersonalIdentityTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.core=relay.Relay(self.root,ScriptedStudio())
        self.addCleanup(lambda: self.core.close())
        self.token=self.core.login("desktop",self.core.pin)["token"]
        self.pc=self.core.auth("desktop",self.token)

    def mutate(self,op,**fields):
        return self.core.dispatch("personal-identity",{"op":op,**fields},"desktop",self.pc)

    def test_invalid_fields_stale_revision_and_reset(self):
        cards=list(reversed(personal_identity.CARDS))
        for alias,order in (("<b>Admin</b>",cards),("Hidden\u202e",cards),("Alias",["reports"]*7),
                            ("Alias",cards[:-1]),("Alias",cards[:-1]+[{}])):
            with self.assertRaises(ValueError):
                self.mutate("save",version=0,alias=alias,cards=order)
        saved=self.mutate("save",version=0,alias="Aurora",cards=cards)
        self.assertEqual(saved["version"],1)
        with self.assertRaisesRegex(ValueError,"changed"):
            self.mutate("save",version=0,alias="Other",cards=cards)
        self.core.close()
        self.core=relay.Relay(self.root,ScriptedStudio())
        self.pc=self.core.auth("desktop",self.token)
        self.assertEqual(personal_identity.view(self.core,self.pc,True),saved)
        self.assertEqual(self.mutate("reset",version=1)["cards"],list(personal_identity.CARDS))

    def test_work_mode_changes_reply_guidance_only_in_current_project(self):
        defaults=preferences.get(self.core,"owner")
        current=self.core.dispatch("reply_style",{"op":"save","profile":"work","length":"auto","tone":"auto",
                                                 "style":"auto","version":defaults["version"]},"desktop",self.pc)
        self.assertIn("decision or next action",preferences.instruction(current))
        space=self.core.dispatch("spaces",{"op":"create","name":"Separate","version":0},"desktop",self.pc)
        self.assertEqual(preferences.get(self.core,space["project"])["profile"],"default")
        scoped=dict(self.pc,_space=space["project"],_version=space["version"])
        with self.assertRaises(ValueError):
            self.core.dispatch("personal-identity",{"op":"reset","version":0},"desktop",scoped)
        with self.assertRaises(ValueError):
            self.mutate("reset",version=0)

    def test_pairing_shares_only_appearance_after_explicit_grant(self):
        with TestClient(relay.make_app(self.core),base_url=relay.LOCAL,client=("127.0.0.1",5000)) as client:
            pc={"X-Relay":"1","Origin":relay.LOCAL,"Authorization":"Bearer "+self.token}
            origin="https://identity.fixture.ts.net"
            phone={"X-Relay":"1","Origin":origin,"Tailscale-User-Login":"fixture@example.test"}
            code=client.post("/api/pair",headers=pc,json={"origin":origin}).json()["code"]
            login=client.post("/api/login",headers=phone,json={"code":code}).json()
            phone["Authorization"]="Bearer "+login["token"]
            cards=list(reversed(personal_identity.CARDS))
            self.mutate("save",version=0,alias="Aurora",cards=cards)
            self.assertIsNone(client.post("/api/home",headers=phone,json={}).json()["identity"])
            device,=client.post("/api/home",headers=pc,json={}).json()["devices"]
            bad=client.post("/api/personal-identity",headers=phone,json={"op":"share","id":device["id"],
                                                                       "theme":"paper","accent":"ocean"})
            self.assertEqual(bad.status_code,400)
            self.mutate("share",id=device["id"],theme="paper",accent="ocean")
            mobile=client.post("/api/home",headers=phone,json={}).json()
            self.assertEqual(mobile["identity"],{"alias":"Aurora","cards":cards,
                                                "appearance":{"theme":"paper","accent":"ocean"}})
            self.assertFalse(mobile["savedMemory"])
            self.assertIsNone(mobile["replyStyle"])
            layout=client.post("/api/assistant-center",headers=phone,json={}).json()["identity"]
            self.assertEqual(layout,{"alias":"Aurora","cards":cards,"editable":False})
            self.mutate("unshare",id=device["id"])
            self.assertIsNone(client.post("/api/home",headers=phone,json={}).json()["identity"])
            self.mutate("share",id=device["id"],theme="system",accent="forest")
            client.post("/api/revoke",headers=pc,json={"id":device["id"]})
            self.assertEqual(client.post("/api/home",headers=phone,json={}).status_code,401)
            self.assertFalse(self.core.many("SELECT session_id FROM paired_appearance"))
