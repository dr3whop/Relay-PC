"""Loopback OpenAI-compatible text requests using the existing Personal queue."""
import asyncio
from dataclasses import dataclass
import json
import re
import secrets
from threading import Event
from time import monotonic, time

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, StreamingResponse

import orchestrator
import project_spaces
import projects
from qwen_runtime import ORA

LIMIT = 96000
TIMEOUT = 150
_ACTIVE = frozenset({'queued', 'running', 'applying'})
_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]')


class GatewayError(ValueError):
    def __init__(self, status, message, code='invalid_request'):
        super().__init__(message)
        self.status, self.code = status, code


@dataclass(frozen=True)
class CompletionInput:
    prompt: str
    history: tuple
    instructions: str
    stream: bool


class GatewayActor(dict):
    def __init__(self, session, inputs, *, satellite=False):
        super().__init__(session)
        self.history = inputs.history
        self.instructions = inputs.instructions
        self.satellite = satellite


def _content(value):
    if isinstance(value,list) and 1 <= len(value) <= 16:
        if any(not isinstance(part,dict) or part.keys() != {'type','text'} or part['type'] != 'text'
               or not isinstance(part['text'],str) for part in value):
            raise GatewayError(400,'Only text content parts are supported.')
        value = '\n'.join(part['text'] for part in value)
    if not isinstance(value,str) or not value.strip() or len(value)>12000 or _INVALID.search(value):
        raise GatewayError(400,'Provide nonempty message text up to 12,000 characters.')
    return value


def parse_completion(data, model):
    if not isinstance(data,dict) or data.keys()-{'model','messages','stream','n'}:
        raise GatewayError(400,'This gateway accepts model, messages, stream and n.')
    if data.get('model') != model:
        raise GatewayError(404,'Choose the model listed by this Relay instance.','model_not_found')
    stream, count = data.get('stream',False), data.get('n',1)
    if type(stream) is not bool or type(count) is not int or count != 1:
        raise GatewayError(400,'Use a boolean stream option and one completion.')
    incoming=data.get('messages')
    if not isinstance(incoming,list) or not 1<=len(incoming)<=20:
        raise GatewayError(400,'Provide between one and 20 messages.')
    instructions, turns, size = [], [], 0
    for message in incoming:
        if not isinstance(message,dict) or message.keys() != {'role','content'}:
            raise GatewayError(400,'Each message needs a role and text content.')
        role, content = message['role'], _content(message['content'])
        size += len(content)
        if role in ('system','developer') and not turns:
            instructions.append(content)
        elif role == ('user' if len(turns)%2==0 else 'assistant'):
            turns.append(content)
        else:
            raise GatewayError(400,'Start with optional instructions, then alternate user and assistant messages.')
    if len(turns)%2!=1 or size>30000 or sum(map(len,instructions))>4000:
        raise GatewayError(400,'End with a user message and keep the conversation under 30,000 characters and instructions under 4,000.')
    return CompletionInput(turns[-1],tuple(zip(turns[0:-1:2],turns[1:-1:2])), '\n'.join(instructions),stream)


def _error(error):
    kind='authentication_error' if error.status==401 else 'api_error' if error.status>=500 else 'invalid_request_error'
    headers={'WWW-Authenticate':'Bearer'} if error.status==401 else None
    return JSONResponse({'error':{'message':str(error),'type':kind,'param':None,'code':error.code}},error.status,headers=headers)


def _identity(core, header):
    session=core.local_api_key.authenticate(header)
    if not session or not core.desktop_session(session.get('id')):
        raise GatewayError(401,'Use the local access key from Relay Connections.','invalid_api_key')
    try:
        project_spaces.require_current(core,session,projects.OWNER,session.get('_version',0))
    except ValueError:
        raise GatewayError(403,'Open Personal in the PC session that shared this key.','workspace_changed') from None
    if core.offline or core.stopping.is_set():
        raise GatewayError(503,'The regular Relay PC service is unavailable.','service_unavailable')
    return session


def _completion(job, model):
    answer=job.get('answer') or ''
    return {'id':'chatcmpl-'+job['id'],'object':'chat.completion','created':int(job['created']),
            'model':model,'choices':[{'index':0,'message':{'role':'assistant','content':answer},
                                    'finish_reason':'stop','logprobs':None}]}


async def _events(body):
    base={key:body[key] for key in ('id','created','model')}|{'object':'chat.completion.chunk'}
    chunks=[({'role':'assistant','content':''},None), ({'content':body['choices'][0]['message']['content']},None), ({},'stop')]
    for delta,finish in chunks:
        payload=base|{'choices':[{'index':0,'delta':delta,'finish_reason':finish,'logprobs':None}]}
        yield 'data: '+json.dumps(payload,ensure_ascii=True)+'\n\n'
    yield 'data: [DONE]\n\n'


async def _run_completion(core, request, header, session, inputs, *, satellite_identity=None):
    stopped=Event()
    deadline=monotonic()+TIMEOUT
    actor=GatewayActor(session,inputs,satellite=satellite_identity is not None)
    identity=satellite_identity or (lambda: _identity(core,header))
    created={}

    def submit():
        payload={'mode':'chat','autoRoute':True,'prompt':inputs.prompt,'requestId':secrets.token_hex(16)}
        decision=None if satellite_identity else orchestrator.plan_turn(core,actor,payload,cancelled=stopped.is_set)
        with core.lock:
            if stopped.is_set() or identity() is not session:
                raise GatewayError(401,'The local access key changed.','invalid_api_key')
            if satellite_identity:
                payload.pop('autoRoute')
                result=core.submit(payload,actor,setting=True)
            else:
                result=orchestrator.submit(core,actor,payload,decision=decision)
            if result.get('id'):
                created['id']=result['id']
            return result

    worker=asyncio.create_task(run_in_threadpool(submit))
    settled=False
    try:
        while True:
            if monotonic()>=deadline:
                raise GatewayError(504,'Relay did not finish the request in time.','timeout')
            if await request.is_disconnected():
                raise GatewayError(400,'The local client disconnected.','client_disconnected')
            if identity() is not session:
                raise GatewayError(401,'The local access key changed.','invalid_api_key')
            if worker.done():
                result=worker.result()
                if not result.get('id'):
                    raise GatewayError(409,'Continue this task from the signed-in Relay app.','review_required')
                job=core.job(result['id'])
                if job['state'] not in _ACTIVE:
                    settled=True
                    if job['state']=='review':
                        raise GatewayError(409,'This request needs review in Personal on the PC.','review_required')
                    if job['state']!='done':
                        raise GatewayError(500,'Relay could not complete the request. Check the task in Chat.','relay_failed')
                    return job
            await asyncio.sleep(.16)
    finally:
        stopped.set()
        if not settled:
            with core.lock:
                jid=created.get('id')
                if jid and core.job(jid)['state'] in ('queued','running'):
                    core.cancel_task(jid)
        if not worker.done():
            worker.cancel()
        elif not worker.cancelled():
            worker.exception()


async def respond(core, request, local_request, bounded, *, satellite_identity=None):
    """Expose only the PC's configured text model and its ordinary task safeguards."""
    try:
        header=request.headers.get('authorization','')
        if local_request(request):
            satellite_identity=None
            session=_identity(core,header)
        elif satellite_identity is not None:
            session=satellite_identity()
        else:
            raise GatewayError(403,'Use this API on the Relay PC.','local_only')
        model=getattr(core.studio,'primary_model',ORA) if core.pref('model') else None
        if request.url.path=='/v1/models' and request.method=='GET':
            listed=[{'id':model,'object':'model','created':0,'owned_by':'relay-local'}] if model else []
            return JSONResponse({'object':'list','data':listed})
        if request.url.path!='/v1/chat/completions' or request.method!='POST':
            raise GatewayError(405,'Use GET for models or POST for chat completions.','method_not_allowed')
        if not model:
            raise GatewayError(503,'Choose the local Chat model in Relay Settings.','model_unavailable')
        if request.headers.get('content-type','').split(';',1)[0].lower()!='application/json':
            raise GatewayError(415,'Send an application/json body.','unsupported_media_type')
        raw=await bounded(request,LIMIT)
        try:
            data=json.loads(raw)
        except (ValueError,RecursionError):
            raise GatewayError(400,'The request body is not valid JSON.') from None
        inputs=parse_completion(data,model)
        job=await _run_completion(core,request,header,session,inputs,satellite_identity=satellite_identity)
        body=_completion(job,model)
        return (StreamingResponse(_events(body),media_type='text/event-stream') if inputs.stream
                else JSONResponse(body))
    except GatewayError as error:
        return _error(error)
    except ValueError:
        return _error(GatewayError(400,'Relay rejected the request. Check the message and Personal workspace.'))
