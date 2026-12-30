"""Foreground paired Talk discards stale recordings and uses ordinary Chat scope."""
from base64 import b64decode
from io import BytesIO
from pathlib import Path
from wave import open as wave_open
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from starlette.testclient import TestClient

import relay
import speech
from tests.test_access import ScriptedStudio


class VoiceTurnTests(TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.core=relay.Relay(self.folder,ScriptedStudio())
        self.addCleanup(self.core.close)
        self.core.persist("model","fixture")
        token=self.core.login("desktop",self.core.pin)["token"]
        self.pc=self.core.auth("desktop",token)
        self.origin="https://talk-foreground.fixture.ts.net"
        self.pc_headers={"Origin":relay.LOCAL,"Authorization":"Bearer "+token,"X-Relay":"1"}
        self.client=self.enterContext(TestClient(relay.make_app(self.core),base_url=relay.LOCAL,
                                                 client=("127.0.0.1",5000)))
        code=self.client.post("/api/pair",headers=self.pc_headers,json={"origin":self.origin}).json()["code"]
        self.phone={"Origin":self.origin,"Tailscale-User-Login":"fixture@example.test","X-Relay":"1"}
        login=self.client.post("/api/login",headers=self.phone,json={"code":code}).json()
        self.phone["Authorization"]="Bearer "+login["token"]
        device,=self.client.post("/api/home",headers=self.pc_headers,json={}).json()["devices"]
        self.actor={"id":device["id"]}
        self.turns=self.core.voice_turns

    def send(self,route,fields):
        return self.client.post("/api/"+route,headers=self.phone,json=fields)

    def test_pcm_authorizes_one_final_transcript_deduplicates_and_keeps_it_paired(self):
        self.enterContext(mock.patch.object(relay,"SPEECH_MODEL",mock.Mock(is_file=lambda: True)))
        self.enterContext(mock.patch.object(relay.sys,"platform","win32"))
        start=self.send("talk_start",{"desktop":False})
        self.assertEqual(start.status_code,200,start.text)
        identifier=start.json()["id"]
        self.assertFalse(self.core.many("SELECT id FROM jobs"))
        with mock.patch("relay.transcribe",return_value="Compare the two measurements.") as asr:
            captured=self.client.post("/api/transcribe",params={"talk":identifier},
                                      headers=self.phone | {"Content-Type":"application/octet-stream"},content=b"fixture")
        self.assertEqual(captured.status_code,200,captured.text)
        asr.assert_called_once_with(b"fixture",cpu_first=True)
        phrase=captured.json()
        self.assertFalse(self.core.many("SELECT id FROM jobs"))
        changed=self.send("talk_turn",{"id":identifier,**phrase,"text":"Open Explorer.","desktop":False})
        self.assertEqual(changed.status_code,400)
        self.assertEqual(self.send("talk_access",{"id":identifier,"desktop":True}).status_code,400)
        turn=self.send("talk_turn",{"id":identifier,**phrase,"desktop":False})
        self.assertEqual(turn.status_code,200,turn.text)
        jid=turn.json()["job"]
        self.assertEqual(self.send("talk_turn",{"id":identifier,**phrase,"desktop":False}).json()["job"],jid)
        jobs=self.core.many("SELECT origin,mode FROM jobs")
        self.assertEqual(jobs,[{"origin":"paired","mode":"chat"}])
        self.core.update(jid,state="done",answer="A measured comparison.")
        status=self.send("talk_status",{"id":identifier}).json()
        self.assertEqual(status["state"],"result")
        audio=BytesIO()
        with wave_open(audio,"wb") as wav:
            wav.setparams((1,2,16000,0,"NONE",""))
            wav.writeframes(b"\x80\x01"*4000)
        with mock.patch("voice_turns.local_speech.synthesize",return_value=audio.getvalue()):
            reply=self.send("talk_result",{"id":identifier,"job":jid,"spoken":True})
        self.assertEqual(reply.status_code,200,reply.text)
        self.assertEqual(reply.json()["message"],"A measured comparison.")
        with wave_open(BytesIO(b64decode(reply.json()["audio"])),"rb") as wav:
            self.assertEqual((wav.getframerate(),wav.getnframes()),(16000,4000))
        self.assertEqual(self.send("talk_result",{"id":identifier,"job":jid,"spoken":True}).status_code,400)

    def test_pause_interrupt_silence_revoke_and_reconnect_drop_stale_turns(self):
        sid=self.turns.start(self.actor,{"desktop":False})["id"]
        session,nonce=self.turns.begin(self.actor,sid)
        self.assertEqual(self.turns.finish(session,nonce,"  "),{"text":"","turn":""})
        session,nonce=self.turns.begin(self.actor,sid)
        self.assertEqual(self.turns.request(self.actor,"talk_pause",
                                           {"id":sid,"paused":True,"revision":2}),{"paused":True})
        self.assertEqual(self.turns.request(self.actor,"talk_pause",
                                           {"id":sid,"paused":False,"revision":1}),{"paused":True})
        with self.assertRaises(ValueError):
            self.turns.finish(session,nonce,"Stale utterance")
        self.turns.request(self.actor,"talk_pause",{"id":sid,"paused":False,"revision":3})
        session,nonce=self.turns.begin(self.actor,sid)
        captured=self.turns.finish(session,nonce,"Explain why the tram stops there.")
        turn=self.turns.request(self.actor,"talk_turn",{"id":sid,**captured,"desktop":False})
        self.turns.request(self.actor,"talk_interrupt",{"id":sid})
        self.assertEqual(self.core.job(turn["job"])["state"],"cancelled")
        session,nonce=self.turns.begin(self.actor,sid)
        fresh=self.turns.start(self.actor,{"desktop":False})["id"]
        with self.assertRaises(ValueError):
            self.turns.finish(session,nonce,"Delayed transcript")
        self.assertEqual(self.send("talk_status",{"id":sid}).json(),{"active":False})
        self.client.post("/api/revoke",headers=self.pc_headers,json={"id":self.actor["id"]})
        self.assertEqual(self.send("talk_status",{"id":fresh}).status_code,401)
        self.assertFalse(self.turns.sessions)

    def test_audio_defaults_to_cpu_first_for_the_paired_transport(self):
        samples=(500).to_bytes(2,"little",signed=True)*6000
        with mock.patch("speech.transcribe_faster",return_value="Synthetic reading") as faster:
            self.assertEqual(speech.transcribe(samples,cpu_first=True),"Synthetic reading")
        self.assertEqual(faster.call_args.kwargs,{"prefer_cpu":True})
