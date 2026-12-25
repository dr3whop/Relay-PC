const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

const app=readFileSync(join(__dirname,'..','web','app.js'),'utf8');
const streamingSource=app.slice(app.indexOf('function rich('),app.indexOf('function desktopStep('));
const progressSource=app.slice(app.indexOf('async function pollProgress('),app.indexOf('async function pulse('));

function fixture({answer='',pendingTurn=null}={}){
  const frames=new Map(),paints=[];
  let time=0,id=0,element={};
  const job={id:'job',state:'running',answer};
  const context=vm.createContext({
    job,paints,pendingTurn,HTMLTemplateElement:class{},Node:{TEXT_NODE:3,ELEMENT_NODE:1},
    $:()=>element, streaming:job=>job?.state==='running',
    view:'chat',current:'topic',topicData:[job],ticket:'ticket',busy:false,
    talkPanel:null,gameTalk:null,liveDialog:null,relayConnection(){},
    requestAnimationFrame(callback){frames.set(++id,callback);return id},
    cancelAnimationFrame(id){frames.delete(id)},
    formatMessage:text=>text
  });
  vm.runInContext(streamingSource+progressSource+`
    paintLiveAnswer=(stream,format)=>paints.push({element:stream.element,answer:stream.answer,final:format===rich});
    syncLiveAnswer(job);
  `,context);
  return {
    context,frames,paints,
    update(answer){job.answer=answer;vm.runInContext('syncLiveAnswer(job)',context)},
    frame(){
      const callbacks=[...frames.values()];
      frames.clear();
      time+=1000/60;
      callbacks.forEach(callback=>callback(time));
      return paints.at(-1).answer;
    },
    remount(){element={};return element},
    async poll(update,refresh=()=>{}){
      context.api=update;
      context.refresh=refresh;
      await vm.runInContext('pollProgress(job)',context);
    }
  };
}

test('reply snapshots reveal text across frames and catch up faster with a larger backlog',()=>{
  const regular=fixture(),burst=fixture();
  regular.update('😀Hello world!');
  assert.equal(regular.paints.at(-1).answer,'');
  assert.equal(regular.frame(),'😀');
  assert.ok(regular.frame().length<'😀Hello world!'.length);

  const answer='A longer reply '.repeat(28);
  burst.update(answer.slice(0,120));
  burst.update(answer);
  assert.equal(burst.frames.size,1);
  const first=burst.frame();
  assert.ok(first.length>regular.paints.at(-1).answer.length);
  assert.ok(first.length<answer.length);
  for(let i=0;i<120&&burst.frames.size;i++)burst.frame();
  assert.equal(burst.paints.at(-1).answer,answer);
  assert.equal(burst.frames.size,0);
});

test('the first snapshot of a new reply is paced, while reopening shows existing text',()=>{
  const answer='Text received before the first thread update';
  const fresh=fixture({answer,pendingTurn:{id:'job'}});
  assert.equal(fresh.paints.at(-1).answer,'');
  assert.ok(fresh.frame().length<answer.length);
  const reopened=fixture({answer});
  assert.equal(reopened.paints.at(-1).answer,answer);
  assert.equal(reopened.frames.size,0);
});

test('completion and failed jobs flush the terminal answer before refreshing',async()=>{
  for(const state of ['done','failed','cancelled']){
    const f=fixture();
    f.update('partial reply');
    f.frame();
    const answer='partial reply with terminal text';
    await f.poll(async()=>({id:'job',topic:'topic',state,answer}),()=>{
      assert.equal(f.paints.at(-1).answer,answer);
      assert.equal(f.paints.at(-1).final,true);
      assert.equal(f.frames.size,0);
    });
  }
});

test('a progress error or Stop flushes all received text and clears the pending frame',async()=>{
  const f=fixture();
  f.update('received before connection dropped');
  await assert.rejects(f.poll(async()=>{throw Error('Disconnected')}),/Disconnected/);
  assert.equal(f.paints.at(-1).answer,'received before connection dropped');
  assert.equal(f.frames.size,0);
  f.update('received before connection dropped and then recovered');
  vm.runInContext("flushLiveAnswer('job')",f.context);
  assert.equal(f.paints.at(-1).answer,'received before connection dropped and then recovered');
  assert.equal(f.frames.size,0);
});

test('remounting preserves the reveal position and a rewritten answer drops old text',()=>{
  const f=fixture();
  f.update('The original response');
  const visible=f.frame();
  const current=f.remount();
  f.update('The original response is still running');
  assert.equal(f.paints.at(-1).element,current);
  assert.equal(f.paints.at(-1).answer,visible);
  f.update('Revised response');
  assert.equal(f.paints.at(-1).answer,'');
  assert.ok('Revised response'.startsWith(f.frame()));
  f.remount();
  f.frame();
  assert.equal(f.frames.size,0);
});

test('open Markdown fences keep a valid preview and unchanged nodes keep their identity',()=>{
  const f=fixture();
  assert.equal(vm.runInContext('streamingAnswer("Intro\\n\\n```js\\nconst n = 1;\\n``")',f.context),
    'Intro\n\n```js\nconst n = 1;\n```');
  const text={
    nodeType:3,data:'Grow',length:4,
    isEqualNode:()=>false,
    appendData(suffix){this.data+=suffix}
  };
  const nextBlock={nodeType:1,nodeName:'PRE'};
  const block={nextSibling:text,isEqualNode:next=>next===nextBlock};
  f.context.parent={firstChild:block};
  f.context.preview={childNodes:[nextBlock,{nodeType:3,data:'Growing'}]};
  vm.runInContext('patchAnswerNodes(parent,preview)',f.context);
  assert.equal(f.context.parent.firstChild,block);
  assert.equal(block.nextSibling,text);
  assert.equal(text.data,'Growing');
});
