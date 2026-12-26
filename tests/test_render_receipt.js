// Synthetic server receipts only. No browser, network, files or rendering.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','render-receipt.js'),'utf8');
const id='a'.repeat(24),promptId='0123-local_job',output='Relay-render-'+id+'.png';
const esc=value=>String(value).replaceAll('&','&amp;').replaceAll('"','&quot;')
  .replaceAll('<','&lt;').replaceAll('>','&gt;');

function fixture(){
  const previews=[],actions=[],data={pc:true,offline:false};
  const render=vm.runInNewContext(source+'\nrenderReceipt',{
    data,esc,
    imagePreview(name){previews.push(name);return '<span data-preview="'+esc(name)+'"></span>'},
    btn(action,label,icon,cls,target){
      actions.push({action,target});
      return '<button data-do="'+esc(action)+'" data-id="'+esc(target)+'">'+esc(label)+'</button>';
    }
  });
  const job={id,mode:'comfy',state:'running',output:null,
    get prompt(){throw Error('Unexpected prompt access')},
    get plan(){throw Error('Unexpected plan access')},
    comfyReceipt:{state:'pending',promptId,workflow:'Study & design.json',workflowVersion:'f'.repeat(64),
      seed:null,output:null,canRecheck:false}};
  return {render,job,receipt:job.comfyReceipt,previews,actions,data};
}
function saved(f){
  f.job.state='done';f.job.output=output;
  Object.assign(f.receipt,{state:'saved',output,seed:'18446744073709551615'});
}

test('automatic receipts match the actual artifact format and offer a local video preview',()=>{
  for(const workflow of ['auto-image','auto-video','auto-animate']){
    const f=fixture();saved(f);
    f.receipt.workflow=workflow;
    const video=workflow!=='auto-image';
    if(video)f.receipt.output=f.job.output='Relay-render-'+id+'.mp4';
    const html=f.render(f.job);
    assert.match(html,video?/Video file verified/:/Image file verified/);
    if(video)assert.match(html,/checked the MP4 file.*review the visuals/);
    assert.deepEqual(f.actions.map(b=>b.action),video?['playRender','download']:['download']);
    assert.deepEqual(f.previews,video?[]:[output]);
    f.receipt.workflow=video?'auto-image':'auto-animate';
    assert.match(f.render(f.job),/could not confirm/);
  }
});

test('approval, submission and confirmed queue IDs never imply an image was saved',()=>{
  const {render,job,receipt,previews,actions}=fixture();
  job.state='queued';receipt.state='approved';receipt.promptId=null;
  assert.match(render(job),/Approved · waiting to submit/);
  job.state='running';receipt.state='submitting';
  assert.match(render(job),/Waiting for ComfyUI to confirm submission/);
  receipt.state='pending';receipt.promptId=promptId;
  const pending=render(job);
  assert.match(pending,/Accepted · waiting for the image/);
  assert.ok(pending.includes(promptId));assert.ok(pending.includes('Study &amp; design.json'));
  assert.match(pending,/ComfyUI may keep rendering/);
  assert.doesNotMatch(pending,/Image file verified|Download image|<button/);
  receipt.state='publishing';
  assert.match(render(job),/Verifying the image in Relay Files/);
  assert.match(render(job),/Stop cannot undo a completed save/);
  assert.deepEqual(previews,[]);assert.deepEqual(actions,[]);
});

test('a missing submission acknowledgement never offers a retry or generates another queue action',()=>{
  for(const state of ['failed','cancelled']){
    const {render,job,receipt,actions,previews}=fixture();
    job.state=state;
    Object.assign(receipt,{state:'unresolved',promptId:null,canRecheck:true});
    const html=render(job);
    assert.match(html,/No prompt ID was confirmed/);
    assert.match(html,/Check the ComfyUI queue/);
    assert.match(html,/will not resubmit/);
    assert.doesNotMatch(html,/data-do|data-preview/);
    receipt.state='submitting';
    assert.match(render(job),/Submission unconfirmed/);
    assert.deepEqual(actions,[]);assert.deepEqual(previews,[]);
  }
});

test('rechecks target only the original authorized Relay job after a stopped check',()=>{
  for(const state of ['pending','unresolved','publishing','saved']){
    const {render,job,receipt,previews,actions}=fixture();
    job.mode='agent';job.state='cancelled';
    Object.assign(receipt,{state,canRecheck:true});
    if(state==='saved')job.output=receipt.output=output;
    const html=render(job);
    assert.deepEqual(actions,[{action:'retry',target:id}]);
    assert.deepEqual(previews,[]);
    assert.match(html,/never queues a second render/);
    assert.doesNotMatch(html,/Image file verified|data-preview|Download image/);
    assert.match(html,state==='saved'||state==='publishing'?/existing file/:/ComfyUI may still be rendering/);
    job.state='running';render(job);assert.equal(actions.length,1);
  }
});

test('only a matching completed output gets a preview and a download with the exact 64-bit seed',()=>{
  for(const ext of ['png','jpg','jpeg','webp','gif','bmp']){
    const f=fixture();saved(f);
    const name='Relay-render-'+id+'.'+ext;
    f.job.output=f.receipt.output=name;
    const html=f.render(f.job);
    assert.match(html,/Image file verified/);
    assert.ok(html.includes('18446744073709551615'));
    assert.ok(html.includes('Revision ffffffffffff'));
    assert.deepEqual(f.previews,[name]);
    assert.deepEqual(f.actions,[{action:'download',target:name}]);
  }
});

test('subject names get exact previews and downloads only when both records agree',()=>{
  for(const name of ['Snowy mountains.png','Café in Paris (2).jpg','星空 (10).webp']){
    const f=fixture();saved(f);
    f.job.output=f.receipt.output=name;
    assert.match(f.render(f.job),/Image file verified/);
    assert.deepEqual(f.previews,[name]);
    assert.deepEqual(f.actions,[{action:'download',target:name}]);
  }
});

test('mismatched, missing, pending and unsafe outputs cannot produce an image card',()=>{
  for(const mutate of [
    f=>f.job.output=null,f=>f.receipt.output='different.png',f=>f.receipt.promptId=null,
    f=>f.job.output=f.receipt.output='Relay-render-'+'b'.repeat(24)+'.png',
    f=>f.job.output=f.receipt.output='../'+output,f=>f.job.output=f.receipt.output=output+'.svg',
    f=>f.job.output=f.receipt.output='..\\Images\\Dogs.png',f=>f.job.output=f.receipt.output='C:dogs.png',
    f=>f.job.output=f.receipt.output='NUL.png',f=>f.job.output=f.receipt.output='Dogs (0).png',
    f=>f.receipt.workflowVersion='untrusted',f=>f.receipt.workflow='<img src="//outside">.json',
    f=>f.receipt.seed='18446744073709551616',f=>f.receipt.seed=12,
    f=>f.receipt.state='publishing',f=>f.job.state='running',f=>f.job.branched=true
  ]){
    const f=fixture();saved(f);mutate(f);
    const html=f.render(f.job);
    assert.doesNotMatch(html,/Image file verified|data-preview|<img|<button/);
    assert.equal(f.actions.length,0);assert.equal(f.previews.length,0);
  }
});

test('no controls for unavailable sessions, disabled rechecks or terminal provider failures',()=>{
  for(const mutate of [
    f=>f.receipt.canRecheck=false,f=>f.receipt.canRecheck='true',f=>f.receipt.state='failed',
    f=>f.receipt.state='cancelled',f=>f.receipt.promptId='bad" data-do="approve',
    f=>f.data.pc=false,f=>f.data.offline=true,f=>f.job.branched=true,f=>f.job.mode='chat',
    f=>f.job.id='bad" data-do="retry',f=>f.job.comfyReceipt=null
  ]){
    const f=fixture();f.job.state='failed';f.receipt.state='unresolved';f.receipt.canRecheck=true;
    mutate(f);const html=f.render(f.job);
    assert.doesNotMatch(html,/data-do|data-preview/);
    assert.deepEqual(f.actions,[]);assert.deepEqual(f.previews,[]);
  }
});
