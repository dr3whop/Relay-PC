"""Only completed excerpts from chosen chats should reach the local model."""
from tempfile import TemporaryDirectory
from unittest import TestCase
from relay import Relay, key
from tests.test_access import ScriptedStudio


class LinkTests(TestCase):
    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.model=ScriptedStudio()
        self.r=Relay(folder,self.model)
        self.addCleanup(self.r.close)
        self.r.persist("model","test")
        self.session=self.r.auth("desktop",self.r.login("desktop",self.r.pin)["token"])

    def pc(self,name,**params):
        return self.r.dispatch(name,params,"desktop",self.session)

    def turn(self,prompt,answer,**kwargs):
        task=self.pc("submit",prompt=prompt,**kwargs)
        self.model.steps=[answer]
        self.assertTrue(self.r.process_one())
        self.assertEqual(self.r.job(task["id"])["state"],"done")
        return task["topic"]

    def test_link_search_history_and_unlink(self):
        src=self.turn("Colors","Sky blue")
        self.turn("Flowers","Daffodils")
        rows=self.pc("link_candidates",search="SKY")["topics"]
        self.assertEqual([r["topic"] for r in rows],[src])
        chat=self.turn("Design","Done",links=[src])
        prompt=self.model.requests[-1][0][-1]["content"]
        self.assertIn("Sky blue",prompt)
        self.assertNotIn("Daffodils",prompt)
        self.assertEqual(self.pc("thread",topic=chat)["links"],[dict(topic=src,title="Colors")])
        self.turn("Followup","Ok",topic=chat,links=[])
        self.assertNotIn("Sky blue",str(self.model.requests[-1]))
        self.assertEqual(self.pc("thread",topic=chat)["links"],[])
        self.pc("remove_topic",topic=src)
        self.assertEqual(self.pc("thread",topic=chat)["messages"][0]["links"],[])

    def test_limit_excludes_self_duplicates_missing_and_future_turns(self):
        source=self.turn("One","answer")
        for ids in ([source],[source,source],[key()],[key() for _ in range(4)]):
            with self.assertRaises(ValueError):
                self.pc("submit",prompt="test",topic=source,links=ids)
        for i in range(6):
            self.turn("question",f"code-{i}",topic=source)
        self.turn("New prompt","ok",links=[source])
        prompt=self.model.requests[-1][0][-1]["content"]
        self.assertIn("code-5",prompt)
        self.assertNotIn("code-1",prompt)

    def test_linked_grants_do_not_transfer(self):
        draft=key()
        self.pc("access",draft=draft,op="auto",enabled=True)
        source=self.turn("Private","First",draft=draft)
        dest=self.turn("Second","ok",links=[source])
        self.assertFalse(self.pc("thread",topic=dest)["access"]["auto"])
        self.assertEqual(self.r.home(False)["topics"],[])
        with self.assertRaises(ValueError):
            self.r.dispatch("submit",dict(prompt="phone",links=[source]),"phone",{"id":"test"})
