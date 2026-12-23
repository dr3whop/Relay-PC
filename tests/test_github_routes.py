"""Host scope and optional web assets. No provider, credentials, browser or subprocess."""
import os
import asyncio
from unittest import TestCase,mock
from tests import test_project_boundaries as boundaries
import relay


class OptionalProviderRoutes(TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ,RELAY_ENABLE_GITHUB="0",RELAY_OFFLINE="0"))
        self.enterContext(mock.patch("subprocess.Popen",side_effect=AssertionError("No child expected")))
        self.c = boundaries.ProjectBoundaryTests()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()

    def get(self, path, pc=True):
        origin = relay.LOCAL if pc else boundaries.ORIGIN
        headers = [(b"host",origin.split("//")[1].encode())]
        if not pc:
            headers.append((b"tailscale-user-login",boundaries.USER.encode()))
        messages=[]
        async def receive():
            await asyncio.Future()
        async def send(message):
            messages.append(message)
        scope=dict(type="http",http_version="1.1",method="GET",scheme=origin.split(":")[0],
                   path=path,query_string=b"",headers=headers)
        self.c.runner.run(self.c.app(scope,receive,send))
        self.assertEqual(dict(messages[0]["headers"])[b"cache-control"],b"no-store")
        return messages[0]["status"],messages[1]["body"]

    def test_default_and_offline_build_have_no_provider_assets_or_route(self):
        c=self.c
        for offline in (False,True):
            c.r.offline=offline
            self.assertFalse(c.api("pc","home")["github"])
            c.api("pc","github",op="status",expected=400)
            self.assertNotIn(b"github-issues.js",self.get("/")[1])
            self.assertEqual(self.get("/github-issues.js")[0],404)
        self.assertIsNone(c.r.github)

    def test_configured_local_status_requires_active_personal_and_no_provider_request(self):
        c=self.c
        import github_service
        self.enterContext(mock.patch.dict(os.environ,RELAY_ENABLE_GITHUB="1",RELAY_GITHUB_APP_ID="123",
                                          RELAY_GITHUB_CLIENT_ID="Iv1.example0000"))
        c.r.github=github_service.GitHubService(c.r)
        self.assertIn(b"github-issues.js",self.get("/")[1])
        self.assertIn(b"setupGitHubIssues",self.get("/github-issues.js")[1])
        self.assertNotIn(b"github-issues.js",self.get("/",False)[1])
        self.assertNotEqual(self.get("/github-issues.js",False)[0],200)
        self.assertFalse(c.api("first","home")["github"])
        c.api("first","github",op="status",expected=400)
        self.assertTrue(c.api("pc","home")["github"])
        self.assertEqual(c.api("pc","github",op="status"),dict(state="disconnected",appId=123))
        with mock.patch.object(c.r.github,"revoke") as revoke:
            c.api("pc","spaces",op="create",name="Second",version=0)
            revoke.assert_called_once_with(c.actors["pc"])
        self.assertFalse(c.api("pc","home")["github"])
        c.api("pc","github",op="status",expected=400)
        with mock.patch.object(c.r.github,"revoke") as revoke:
            c.api("pc","logout")
            revoke.assert_called_once_with(c.actors["pc"])
