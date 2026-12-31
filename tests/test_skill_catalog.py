"""Receipt capture, scope, revision history and device grants."""
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase

from openpyxl import Workbook
from starlette.testclient import TestClient

import relay
import skill_catalog
from tests.test_access import ScriptedStudio

CSV=b"Part,Planned_g,Used_g\nTray,20,24\nHandle,40,39\n"


class SkillFixture:
    def setUp(self):
        self.folder=self.enterContext(TemporaryDirectory())
        self.core=relay.Relay(self.folder,ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model","fixture")
        token=self.core.login("desktop",self.core.pin)["token"]
        self.headers={"Origin":relay.LOCAL,"X-Relay":"1","Authorization":"Bearer "+token}
        self.owner=self.core.auth("desktop",token)
        self.client=self.enterContext(TestClient(relay.make_app(self.core),base_url=relay.LOCAL,client=("127.0.0.1",5000)))
        self.print_log=self.core.desk.store("test-print.csv",CSV,upload=True)
        self.core.register_artifact(self.print_log,"owner",sha256(CSV).hexdigest())

    def request(self,op,headers=None,status=200,**fields):
        result=self.client.post("/api/skill-catalog",headers=headers or self.headers,json={"op":op,**fields})
        self.assertEqual(result.status_code,status,result.text)
        return result.json()

    def receipt(self):
        result=self.client.post("/api/goal-report",headers=self.headers,
                                json={"name":self.print_log,"requestId":"1"*32}).json()
        self.assertTrue(self.core.process_one())
        self.assertEqual(self.core.job(result["id"])["state"],"done")
        return result["id"]

    def capture(self,name="Weekly print cost"):
        return self.request("capture",job=self.receipt(),name=name,
                            description="Read a print log and verify the difference between planned and used grams.")

    def enable(self,row):
        fields={"id":row["id"],"revision":row["current"]}
        result=self.request("validate",**fields)
        self.assertTrue(result["verified"])
        self.request("state",**fields,enabled=True)
        return fields

    def phone(self,login="paired"):
        origin="https://relay-skills.example.ts.net"
        offer=self.client.post("/api/pair",headers=self.headers,json={"origin":origin}).json()
        headers={"Origin":origin,"X-Relay":"1","Tailscale-User-Login":login+"@example.test"}
        response=self.client.post("/api/login",headers=headers,json={"code":offer["code"]})
        self.assertTrue(response.is_success,response.text)
        return headers|{"Authorization":"Bearer "+response.json()["token"]}


class SkillCatalogTests(SkillFixture,TestCase):
    def test_verified_print_receipt_is_a_draft_without_duplicating_private_material(self):
        job=self.receipt()
        for name in ("Bearer confidential", "API key: raw","\n"):
            self.request("capture",job=job,name=name,description="A receipt derived skill",status=400)
        row=self.request("capture",job=job,name="Weekly print verification",description="Check recorded filament usage")
        self.assertEqual((row["recipe"],row["state"],row["source"]),("print","draft",job))
        self.assertNotIn(self.print_log,str(row))
        self.request("capture",job=job,name="WEEKLY PRINT VERIFICATION",description="A duplicate",status=400)
        self.request("state",id=row["id"],revision=1,enabled=True,status=400)
        fields=self.enable(row)
        revision=self.request("edit",**fields,name="Weekly filament check",description="Verify the latest print log.")
        self.assertEqual((revision["current"],revision["state"]),(2,"draft"))
        self.request("run",**fields,inputs={"file":self.print_log},requestId="4"*32,status=400)
        history=self.request("history",id=row["id"],revision=2)
        self.assertEqual([item["revision"] for item in history["versions"]],[2,1])
        restored=self.request("restore",id=row["id"],revision=2,previous=1)
        self.assertEqual((restored["current"],restored["name"],restored["state"]),(3,row["name"],"draft"))

    def test_checked_workbook_receipt_requires_the_original_verified_copy(self):
        created = self.client.post("/api/spaces",headers=self.headers,
                                   json={"op":"create","version":0,"name":"Maker"}).json()
        self.headers |= {"X-Relay-Project":created["project"],"X-Relay-Version":str(created["version"])}
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Print log"
        worksheet.append(["Part", "Planned grams", "Actual grams"])
        worksheet.append(["Tray", 10, 13])
        worksheet.append(["Material rate USD/g", .02, None])
        with BytesIO() as stream:
            workbook.save(stream)
            source = stream.getvalue()
        upload = self.client.post("/api/upload?name=maker.xlsx",headers=self.headers,content=source)
        name = upload.json()["name"]
        report = self.client.post("/api/goal-report",headers=self.headers,
                                  json={"name":name,"requestId":"a"*32,"saveCopy":True})
        self.assertTrue(report.is_success,report.text)
        job = report.json()["id"]
        self.assertTrue(self.core.process_one())
        saved = self.core.job(job)
        self.assertEqual(saved["state"],"done",saved["error"])
        args = {"job":job,"description":"Verify a project workbook"}
        row = self.request("capture",**args,name="Checked project log")
        self.assertEqual((row["recipe"],row["state"]),("print","draft"))
        self.core.sql("UPDATE jobs SET answer=? WHERE id=?","Changed answer",job)
        self.request("capture",**args,name="Changed reply",status=400)
        self.core.sql("UPDATE jobs SET answer=? WHERE id=?",saved["answer"],job)
        self.core.sql("UPDATE report_goal_exports SET sha256=? WHERE goal=?","0"*64,job)
        self.request("capture",**args,name="Changed copy receipt",status=400)

    def test_uncorroborated_task_cannot_become_a_skill(self):
        job=self.receipt()
        self.core.sql("UPDATE report_goal_steps SET receipt=? WHERE goal=? AND ordinal=3","0"*64,job)
        self.request("capture",job=job,name="Unverified",description="Verify numbers",status=400)

    def test_paired_grant_executes_its_own_file_and_revoke_blocks_queued_work(self):
        row=self.capture()
        fields=self.enable(row)
        phone=self.phone()
        other=self.phone("other")
        first,second=self.request("list")["devices"]
        self.assertEqual(self.request("list",phone)["skills"],[])
        self.request("share",**fields,device=first["id"],enabled=True)
        self.request("share",other,status=400,**fields,device=second["id"],enabled=True)
        self.assertEqual(self.request("list",other)["skills"],[])
        permitted,=self.request("list",phone)["skills"]
        self.assertNotIn("source",permitted)
        self.request("run",phone,status=400,**fields,inputs={"file":self.print_log},requestId="2"*32)
        photo=self.client.post("/api/upload?name=phone-print.csv",headers=phone|{
            "Content-Type":"application/octet-stream"},content=CSV).json()["name"]
        job=self.request("run",phone,**fields,inputs={"file":photo},requestId="3"*32)
        self.assertEqual(self.request("run",phone,**fields,inputs={"file":photo},requestId="3"*32),job)
        self.request("share",**fields,device=first["id"],enabled=False)
        self.core.process_one()
        self.assertEqual(self.core.job(job["id"])["state"],"failed")
        self.request("run",phone,status=400,**fields,inputs={"file":photo},requestId="5"*32)

    def test_switch_hides_skills_and_disabling_clears_selector_metadata(self):
        fields=self.enable(self.capture())
        self.assertEqual(len(skill_catalog.catalog(self.core,self.owner,"owner")),1)
        self.request("state",**fields,enabled=False)
        self.assertEqual(skill_catalog.catalog(self.core,self.owner,"owner"),{})
        result=self.client.post("/api/spaces",headers=self.headers,
                                json={"op":"create","version":0,"name":"Study"}).json()
        self.headers|={"X-Relay-Project":result["project"],"X-Relay-Version":str(result["version"])}
        self.assertEqual(self.request("list")["skills"],[])
        self.request("history",status=400,**fields)
