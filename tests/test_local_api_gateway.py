import asyncio
import json
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from local_api_gateway import parse_completion, GatewayError
from qwen_runtime import ORA
from relay import Relay, make_app


async def exchange(app, method, path, headers, payload=None):
    messages = []
    received = False

    async def receive():
        nonlocal received
        if received:
            await asyncio.Future()
        received = True
        return {"type":"http.request", "body":json.dumps(payload).encode(), "more_body":False}

    async def send(message):
        messages.append(message)

    sent = {"host":"127.0.0.1:8765", "content-type":"application/json"}|headers
    await app({"type":"http", "asgi":{"version":"3.0","spec_version":"2.4"}, "method":method,
               "scheme":"http", "path":path,"query_string":b"", "client":("127.0.0.1",123),
               "server":("127.0.0.1",8765),
               "headers":[(key.lower().encode(),value.encode()) for key,value in sent.items()]}, receive, send)
    head,*body=messages
    return head['status'],dict(head['headers']),b''.join(message.get('body',b'') for message in body)


def request(**overrides):
    return {'model':ORA, 'messages':[{'role':'user','content':'Find the finished sample report.'}]}|overrides


class LocalAPIGatewayTests(unittest.TestCase):
    def test_text_history_is_ordered_and_bounded(self):
        parsed=parse_completion(request(messages=[{'role':'developer','content':'Be concise.'},
          {'role':'user','content':'Earlier request'}, {'role':'assistant','content':'Earlier answer'},
          {'role':'user','content':[{'type':'text','text':'Next request'}]}]),ORA)
        self.assertEqual((parsed.prompt,parsed.history,parsed.instructions),
                         ('Next request',(('Earlier request','Earlier answer'),),'Be concise.'))
        for values in ({'n':2},{'stream':0},{'model':'unsupported'},{'tools':[]},
                       {'messages':[{'role':'assistant','content':'Invalid first turn'}]},
                       {'messages':[{'role':'user','content':[{'type':'image_url'}]}]}):
            with self.subTest(values=values),self.assertRaises(GatewayError):
                parse_completion(request(**values),ORA)

    def test_authenticated_loopback_routes_and_uses_only_current_user_intent(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        core=Relay(folder.name);self.addCleanup(core.close)
        core.persist('model',ORA)
        token=core.login('desktop',core.pin)['token']
        actor=core.auth('desktop',token)
        shared=core.dispatch('local_api_settings',{'op':'share'},'desktop',actor)
        auth={'Authorization':'Bearer '+shared['key']}
        self.assertEqual(core.dispatch('local_api_settings',{'op':'share'},'desktop',actor),shared)
        job={'id':'a'*24,'state':'done','answer':'Verified library reply.','created':100.0}
        app=make_app(core)

        def send(method,path,headers=None,payload=None):
            return asyncio.run(exchange(app,method,path,headers or {},payload))

        self.assertEqual(send('GET','/v1/models')[0],401)
        self.assertEqual(send('GET','/v1/models',auth|{'Origin':'https://example.test'})[0],403)
        self.assertEqual(json.loads(send('GET','/v1/models',auth)[2])['data'][0]['id'],ORA)
        with (patch('local_api_gateway.orchestrator.plan_turn',return_value=SimpleNamespace(kind='library')) as plan,
              patch('local_api_gateway.orchestrator.submit',return_value={'id':job['id']}) as submit,
              patch.object(core,'job',return_value=job)):
            body=request(messages=[{'role':'user','content':'Earlier request'}, {'role':'assistant','content':'Earlier answer'},
                                  {'role':'user','content':'Look in my library for sample drawings.'}])
            status,_,response=send('POST','/v1/chat/completions',auth,body)
            self.assertEqual(status,200,response)
            self.assertEqual(json.loads(response)['choices'][0]['message']['content'],job['answer'])
            self.assertEqual(plan.call_args.args[2]['prompt'],'Look in my library for sample drawings.')
            self.assertEqual(submit.call_args.args[1].history,(('Earlier request','Earlier answer'),))
            _,headers,stream=send('POST','/v1/chat/completions',auth,request(stream=True))
            self.assertIn(b'text/event-stream',headers[b'content-type'])
            self.assertIn(b'data: [DONE]',stream)
        core.dispatch('local_api_settings',{'op':'stop'},'desktop',actor)
        self.assertEqual(send('GET','/v1/models',auth)[0],401)
