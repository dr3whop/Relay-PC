"""Pinning, cancellation and filesystem tests with tiny synthetic data and no network."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, mock

import comfy_assets as assets
from model import Stopped


class Reply(BytesIO):
    def __init__(self, body=b"", status=200, **headers):
        super().__init__(body)
        self.status = status
        self.getheader = headers.get


class ComfyAssetsTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.data = b"test-only mock payload"
        self.stage = []
        self.http = self.enterContext(mock.patch.object(assets,"HTTPSConnection"))
        self.http.return_value.getresponse.return_value = Reply(self.data)
        self.disk = self.enterContext(mock.patch.object(assets.shutil,"disk_usage",
                                      return_value=SimpleNamespace(free=2**40)))
        self.enterContext(mock.patch.dict(os.environ,{"RELAY_OFFLINE":"0"}))
        self.factory = assets._ASSETS.copy()
        self.files = {k:assets.Asset(m.folder,m.name,len(self.data),sha256(self.data).hexdigest())
                      for k,m in self.factory.items()}
        self.enterContext(mock.patch.dict(assets._ASSETS,self.files))
        self.vae = self.root/"models"/"vae"/self.files["vae"].name

    def ensure(self,roles=("vae",),cancelled=lambda:False):
        return assets.ensure(self.root,roles,self.stage.append,cancelled)

    def redirect(self, location="https://us.aws.cdn.hf.co/one/signed?token=dummy", **headers):
        defaults = {"X-Linked-Etag":'"'+self.files["vae"].digest+'"',
                    "X-Linked-Size":str(len(self.data)),"X-Repo-Commit":assets._REVISION}
        return Reply(status=302,Location=location,**(defaults|headers))

    def test_catalog_is_only_the_expected_fixed_safetensors(self):
        self.assertEqual(set(self.factory),{"t2v_high","t2v_low","i2v_high","i2v_low","vae","text"})
        self.assertEqual(len({item.digest for item in self.factory.values()}),6)
        self.assertRegex(assets._REVISION,"^[a-f0-9]{40}$")
        for item in self.factory.values():
            self.assertIn(item.folder,{"diffusion_models","text_encoders","vae"})
            self.assertRegex(item.name,r"^[A-Za-z0-9_.]+\.safetensors$")
            self.assertRegex(item.digest,r"^[0-9a-f]{64}$")
            self.assertGreater(item.size,200_000_000)

    def test_unknown_roles_and_relative_roots_rejected_before_any_write(self):
        self.assertEqual(self.ensure(()),{})
        for roles in (("../custom",),("vae","https://somewhere"),("text",None),(["vae"],),"t2v"):
            with self.assertRaises(ValueError):
                self.ensure(roles)
        with self.assertRaises(ValueError):
            assets.ensure(Path("."),("vae",),self.stage.append,lambda:False)
        self.assertFalse(list(self.root.iterdir()))
        self.http.assert_not_called()

    def test_nested_install_reused_with_no_network_even_when_disk_is_full(self):
        nested = self.vae.parent/"wan"/self.vae.name
        nested.parent.mkdir(parents=True)
        nested.write_bytes(self.data)
        self.disk.return_value.free = 0
        with mock.patch.dict(os.environ,{"RELAY_OFFLINE":"1"}):
            self.assertEqual(self.ensure(),{"vae":str(Path("wan")/self.vae.name)})
            with self.assertRaisesRegex(ValueError,"offline"):
                self.ensure(("text",))
        self.http.assert_not_called()

    def test_preflight_checks_space_for_all_missing_files_before_first_request(self):
        self.disk.return_value.free = assets._RESERVE + 2*len(self.data)-1
        with self.assertRaisesRegex(ValueError,"GiB"):
            self.ensure(("t2v_high","t2v_low"))
        self.http.assert_not_called()

    def test_publication_uses_pinned_revision_and_verified_redirect(self):
        conn=self.http.return_value
        conn.getresponse.side_effect=[self.redirect(),Reply(self.data)]
        self.assertEqual(self.ensure(("vae","vae")),{"vae":self.vae.name})
        self.assertEqual(self.vae.read_bytes(),self.data)
        self.assertEqual(list(self.vae.parent.iterdir()),[self.vae])
        self.assertEqual([c.args[0] for c in self.http.call_args_list],["huggingface.co","us.aws.cdn.hf.co"])
        first,second=conn.request.call_args_list
        self.assertEqual(first.args,("GET",f"/Comfy-Org/Wan-2.2/resolve/{assets._REVISION}/split_files/vae/{self.vae.name}"))
        self.assertEqual(second.args,("GET","/one/signed?token=dummy"))
        self.assertEqual(conn.close.call_count,2)
        self.assertIn("100%",self.stage[-1])
        self.assertNotIn("dummy",str(self.stage))

    def test_redirect_pins_and_host_are_required_before_following(self):
        for redirect in (self.redirect("http://us.aws.cdn.hf.co/one"),
                         self.redirect("https://us.aws.cdn.hf.co.invalid/one"),
                         self.redirect("https://user@us.aws.cdn.hf.co/one"),
                         self.redirect("https://127.0.0.1/one"),
                         self.redirect(**{"X-Repo-Commit":"main"}),
                         self.redirect(**{"X-Linked-Etag":"bad"}),
                         self.redirect(**{"X-Linked-Size":"0"})):
            self.http.reset_mock()
            self.http.return_value.getresponse.return_value=redirect
            with self.assertRaises(ValueError):
                self.ensure()
            self.assertEqual(self.http.call_count,1)
            self.assertFalse(list(self.vae.parent.iterdir()))

    def test_partial_corrupt_excess_or_error_responses_leave_no_installed_file(self):
        for reply in (Reply(self.data[:-1]),Reply(b"?"*len(self.data)),Reply(self.data+b"!"),
                      Reply(self.data,**{"Content-Length":"1"}),Reply(status=403)):
            self.http.return_value.getresponse.return_value=reply
            with self.assertRaises(ValueError):
                self.ensure()
            self.assertFalse(list(self.vae.parent.iterdir()))

    def test_preexisting_wrong_model_is_not_replaced_or_retrieved(self):
        self.vae.parent.mkdir(parents=True)
        original=b"x"*len(self.data)
        self.vae.write_bytes(original)
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.ensure()
        self.assertEqual(self.vae.read_bytes(),original)
        self.http.assert_not_called()

    def test_cancel_mid_download_discards_only_its_own_temporary_file(self):
        with self.assertRaises(Stopped):
            self.ensure(cancelled=lambda:any("%" in m for m in self.stage))
        self.assertFalse(list(self.vae.parent.iterdir()))

    def test_destination_created_mid_download_wins_publication_race(self):
        def stage(message):
            if "%" in message:
                self.vae.write_bytes(b"another install")
        with self.assertRaisesRegex(ValueError,"already exists"):
            assets.ensure(self.root,("vae",),stage,lambda:False)
        self.assertEqual(self.vae.read_bytes(),b"another install")
        self.assertEqual(list(self.vae.parent.iterdir()),[self.vae])
