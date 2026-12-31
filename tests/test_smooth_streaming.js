const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

const app=readFileSync(join(__dirname,'..','web','app.js'),'utf8');
const streamingSource=app.slice(app.indexOf('function rich('),app.indexOf('function desktopStep('));
const progressSource=app.slice(app.indexOf('async function pollProgress('),app.indexOf('async function pulse('));

function fixture({answer=''}={}){
  const paints=[];
  let element={};
  const job={id:'job',state:'running',answer};
  const context=vm.createContext({
    job,paints,HTMLTemplateElement:class{},Node:{TEXT_NODE:3,ELEMENT_NODE:1},
    $:()=>element, streaming:job=>job?.state==='running',
    view:'chat',current:'topic',topicData:[job],ticket:'ticket',busy:false,
    talkPanel:null,gameTalk:null,liveDialog:null,relayConnection(){},
    currentWork:()=>job,homeTaskChanged:()=>false,
    formatMessage:text=>text
  });
  vm.runInContext(streamingSource+progressSource+`
    paintLiveAnswer=(stream,format)=>paints.push({element:stream.element,answer:stream.answer,final:format===rich});
    syncLiveAnswer(job);
  `,context);
  return {
    context,paints,
    update(answer){job.answer=answer;vm.runInContext('syncLiveAnswer(job)',context)},
    remount(){element={};return element},
    async poll(update,refresh=()=>{}){
      context.api=update;
      context.refresh=refresh;
      await vm.runInContext('pollProgress(job)',context);
    }
  };
}

test('each received reply snapshot is visible immediately, including a complete Unicode character',()=>{
  const f=fixture();
  f.update('😀Hello world!');
  assert.equal(f.paints.at(-1).answer,'😀Hello world!');
  const answer='A longer reply '.repeat(28);
  f.update(answer);
  assert.equal(f.paints.at(-1).answer,answer);
  const count=f.paints.length;
  f.update(answer);
  assert.equal(f.paints.length,count);
});

test('text already present in the first thread snapshot displays immediately',()=>{
  const answer='Text received before the first thread update';
  const f=fixture({answer});
  assert.equal(f.paints.at(-1).answer,answer);
});

test('completion and failed jobs flush the terminal answer before refreshing',async()=>{
  for(const state of ['done','failed','cancelled']){
    const f=fixture();
    f.update('partial reply');
    const answer='partial reply with terminal text';
    await f.poll(async()=>({id:'job',topic:'topic',state,answer}),()=>{
      assert.equal(f.paints.at(-1).answer,answer);
      assert.equal(f.paints.at(-1).final,true);
    });
  }
});

test('a progress error or Stop flushes all received text',async()=>{
  const f=fixture();
  f.update('received before connection dropped');
  await assert.rejects(f.poll(async()=>{throw Error('Disconnected')}),/Disconnected/);
  assert.equal(f.paints.at(-1).answer,'received before connection dropped');
  f.update('received before connection dropped and then recovered');
  vm.runInContext("flushLiveAnswer('job')",f.context);
  assert.equal(f.paints.at(-1).answer,'received before connection dropped and then recovered');
});

test('a remount paints the latest text and a rewritten answer drops the earlier text',()=>{
  const f=fixture();
  f.update('The original response');
  const current=f.remount();
  f.update('The original response is still running');
  assert.equal(f.paints.at(-1).element,current);
  assert.equal(f.paints.at(-1).answer,'The original response is still running');
  f.update('Revised response');
  assert.equal(f.paints.at(-1).answer,'Revised response');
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
