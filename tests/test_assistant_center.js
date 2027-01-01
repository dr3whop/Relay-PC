'use strict';
const assert=require('node:assert/strict');
const test=require('node:test');
const {renderAssistantCenter,setupAssistantCenter}=require('../web/assistant-center');

function dom(){
  const doc={activeElement:null,createElement:tag=>({
    tag,ownerDocument:doc,dataset:{},nodes:[],textContent:'',
    setAttribute(){},
    append(...nodes){this.nodes.push(...nodes)},
    replaceChildren(...nodes){this.nodes=nodes},
    contains(node){return this.nodes.includes(node)},
    focus(){doc.activeElement=this}
  })};
  const root=doc.createElement('div');
  const texts=(n=root)=>[n.textContent,...n.nodes.flatMap(texts)];
  return {root,texts};
}

test('Today renders provider labels as text and distinguishes unavailable data',()=>{
  const {root,texts}=dom();
  renderAssistantCenter(root,{events:[{label:'<img src=x onerror=alert(1)>'}]},'');
  assert.ok(texts().includes('<img src=x onerror=alert(1)>'));
  assert.ok(texts().includes('Schedules unavailable here.'));
  assert.ok(texts().includes('Status unavailable'));
  renderAssistantCenter(root,{availability:{events:false}},'');
  assert.ok(texts().includes('Event status unavailable here.'));
  assert.ok(!texts().includes('No active notices.'));
});

test('Today links verified report progress and distinguishes interrupted publication',()=>{
  const {root,texts}=dom();
  renderAssistantCenter(root,{goals:[{id:'report',state:'review',total:3,verified:2}]},'');
  assert.ok(texts().includes('2 of 3 steps verified · Check interrupted publication'));
  assert.ok(texts().includes('Start print-log report'));
  const reportCard=root.nodes[2].nodes.at(-1);
  const link=reportCard.nodes[1].nodes[0].nodes[0];
  assert.equal(link.dataset.do,'goalThread');
  assert.equal(link.dataset.id,'report');
});

test('Today respects a verified layout and leaves scope controls unavailable to paired browsers',()=>{
  const {root,texts}=dom();
  renderAssistantCenter(root,{identity:{alias:'Aurora',cards:['reports','active']},goals:[]},'');
  assert.ok(texts().includes('Aurora'));
  assert.equal(root.nodes[2].nodes[0].nodes[0].textContent,'Verified reports');
  assert.ok(!texts().includes('Personalize'));
});

test('Today clears old project data on navigation and labels a failed refresh',async()=>{
  const {root,texts}=dom();
  let now=10_000,reply={active:[{title:'First workspace',state:'running'}]},fail=false;
  const center=setupAssistantCenter({target:()=>root,now:()=>now,health:()=>'',api:async()=>{
    if(fail)throw new Error('fixture');return reply;
  }});
  await center.mount();
  assert.ok(texts().includes('First workspace · Running'));
  now+=9000;fail=true;
  await center.sync();
  assert.ok(texts().includes('Showing the last dashboard snapshot.'));
  await center.sync();
  assert.ok(texts().includes('Showing the last dashboard snapshot.'));
  center.stop();
  await center.mount();
  assert.ok(!texts().includes('First workspace · Running'));
  assert.ok(texts().includes('Dashboard is temporarily unavailable.'));
});


test('Today times out without blocking the next authenticated read',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const {root,texts}=dom();
  let calls=0,signal;
  const center=setupAssistantCenter({target:()=>root,health:()=>'',api:async(route,body,file,current)=>{
    assert.equal(route,'assistant-center');
    signal=current;
    if(++calls===1)return new Promise((resolve,reject)=>{
      current.addEventListener('abort',()=>reject(Error('Aborted')),{once:true});
    });
    return {active:[{title:'Fresh project',state:'running'}]};
  }});
  const pending=center.mount();
  const stalled=signal;
  t.mock.timers.tick(12000);
  await pending;
  assert.equal(stalled.aborted,true);
  assert.ok(texts().includes('Dashboard is temporarily unavailable. The refresh timed out.'));
  await center.sync(true);
  assert.ok(texts().includes('Fresh project · Running'));
  center.stop();
});

test('a late Today snapshot cannot replace a newly mounted dashboard',async()=>{
  const {root,texts}=dom();
  let finish,calls=0;
  const old=new Promise(resolve=>{finish=resolve});
  const center=setupAssistantCenter({target:()=>root,health:()=>'',api:async()=>(
    ++calls===1?old:{active:[{title:'Current scope',state:'running'}]}
  )});
  const first=center.mount();
  await center.mount();
  finish({active:[{title:'Previous scope',state:'running'}]});
  await first;
  assert.ok(texts().includes('Current scope · Running'));
  assert.ok(!texts().some(text=>text.includes('Previous scope')));
  center.stop();
});
