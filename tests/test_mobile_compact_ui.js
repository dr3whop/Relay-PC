const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {runInNewContext}=require('node:vm');

const app=readFileSync(join(__dirname,'..','web','app.js'),'utf8');
const controls=app.slice(app.indexOf('let mobileRunActions='),app.indexOf('function runningResponse('));

test('mobile dock keeps the current task controls in sync across progress and navigation',()=>{
  let bar;
  const steer={}, status={};
  const dock={appendChild(node){bar=node}};
  const sync=runInNewContext(controls+'\nsyncMobileRunActions',{
    $:id=>({dock,mobileSteerJob:steer,mobileRunStage:status})[id],
    document:{createElement:()=>({remove(){bar=null}})},
    esc:value=>value,I:()=>'',
    stage:job=>job.stage||job.state,
    streaming:job=>['running','queued'].includes(job?.state),
    canSteer:job=>job.state==='running'&&job.can_steer,
    btn:(action,label,icon,classes,id)=>`<button data-do="${action}" data-id="${id}">${label}</button>`
  });
  sync({id:'first',state:'queued'});
  const queued=bar, markup=bar.innerHTML;
  assert.match(markup,/data-do="cancel" data-id="first">Stop/);
  assert.equal(steer.hidden,true);
  assert.equal(status.textContent,'queued');

  sync({id:'first',state:'running',can_steer:true,stage:'Creating preview'});
  assert.equal(bar,queued);
  assert.equal(bar.innerHTML,markup);
  assert.equal(steer.hidden,false);
  assert.equal(status.textContent,'Creating preview');

  sync({id:'first',state:'running',can_steer:false});
  assert.equal(steer.hidden,true);

  sync({id:'second',state:'running',can_steer:true});
  assert.match(bar.innerHTML,/data-do="steer" data-id="second">Steer/);
  assert.match(bar.innerHTML,/data-do="cancel" data-id="second">Stop/);
  sync({id:'second',state:'running'},'pending');
  assert.match(bar.innerHTML,/Sending Stop/);
  assert.doesNotMatch(bar.innerHTML,/data-do="cancel"/);
  sync({id:'second',state:'running'},'accepted');
  assert.match(bar.innerHTML,/data-do="checkTaskStatus" data-id="second">Check status/);
  assert.doesNotMatch(bar.innerHTML,/data-do="cancel"/);
  sync({id:'second',state:'cancelled'});
  assert.equal(bar,null);

  sync({id:'third',state:'running'});
  sync();
  assert.equal(bar,null);
});
