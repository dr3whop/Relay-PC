// Synthetic API receipts, canvas draws and pointer events. No browser or renderer.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {createHash,webcrypto}=require('node:crypto');
const vm=require('node:vm');
const code=['render-receipt.js','image-mask.js'].map(file=>readFileSync(join(__dirname, '..', 'web',file),'utf8')).join('\n');
const id='a'.repeat(24),name='Relay-mask-'+id+'-'+'b'.repeat(24)+'.png';
const pixels='synthetic input';
const digest=createHash('sha256').update(pixels).digest('hex');
const rect={x:96,y:312,width:576,height:16,sourceWidth:768,sourceHeight:384};
const color='#1166cc';
const edit={name,state:'saved',color,rect};
const fresh=()=>({id,source:'Relay-render-'+id+'.png',sourceSha256:digest,sourceWidth:768,sourceHeight:384,
  workflow:'demo.json',workflowVersion:'d'.repeat(64),promptId:'test-prompt',seed:'9223372036854775809',edits:[]});
const receipt=()=>({...fresh(),...edit,verified:true,sha256:'e'.repeat(64),changedPixels:9216});

function fixture(){
  const state={source:fresh(),output:receipt(),raw:new Blob([pixels]),calls:[],bitmaps:[],draws:[],fills:[],refresh:0};
  const dialog={open:false};
  const $=id=>state.nodes[id];
  function element(){
    return {textContent:'',hidden:false,disabled:false,value:'',dataset:{},children:[],
      get valueAsNumber(){return this.value===''?NaN:Number(this.value)},
      setAttribute(k,v){this[k]=v},replaceChildren(){this.children=[];this.value=''},
      appendChild(child){this.children.push(child);if(this.children.length===1)this.value=child.value}};
  }
  function popup(title,body,tag){
    assert.equal(title,'Mask a region');
    assert.equal(tag,'imageMask');
    state.markup=body;
    env.liveDialog=tag;
    dialog.open=true;
    state.nodes={dialog};
    for(const [,id] of body.matchAll(/id="(\w+)"/g))state.nodes[id]=element();
    $('maskTools').hidden=$('maskResult').hidden=$('maskSave').disabled=true;
    const context={drawImage(...args){state.draws.push(args)},clearRect(){},
      fillRect(...args){state.fills.push([this.fillStyle,...args])}};
    Object.assign($('maskPreview'),{getContext(){return context},setPointerCapture(i){this.captured=i},
      getBoundingClientRect(){return {left:10,top:20,width:384,height:192}}});
  }
  function closePop(){dialog.open=false;env.liveDialog='';state.ui.cleanup()}
  const env=state.env={
    $,popup,closePop,AbortController,crypto:webcrypto,
    window:{addEventListener(k,fn){this[k]=fn},removeEventListener(k){delete this[k]}},
    document:{createElement(tag){assert.equal(tag,'option');return element()}},
    ticket:'local',current:'thread',changingProject:false,pageGeneration:2,liveDialog:'',
    data:{pc:true,offline:false,workspace:{project:'owner',version:4},draftScope:'one'},
    async api(route,body,file,signal){
      assert.equal(file,null);
      state.calls.push({route,body:JSON.parse(JSON.stringify(body)),signal});
      if(route==='download')return state.raw;
      assert.equal(route,'image_mask');
      if(body.op==='source')return state.source;
      if(state.error)throw Error(state.error);
      return state.output;
    },
    async createImageBitmap(){
      if(state.pending)await state.pending;
      const image={width:state.width||768,height:384,close(){this.closed=true}};
      state.bitmaps.push(image);
      return image;
    },
    async refresh(){state.refresh++}
  };
  state.ui=vm.runInNewContext(code+'\nsetupImageMask()',env);
  state.open=()=>state.ui.open(id);
  state.input=(field,value)=>{const item=$(field);item.value=String(value);item.oninput()};
  state.select=()=>{
    state.input('maskX',96);state.input('maskY',312);
    state.input('maskWidth',576);state.input('maskHeight',16);state.input('maskColor','#1166CC');
  };
  return Object.assign(state,{$,dialog});
}

test('mask editor downloads the exact subject named by the verified source',async()=>{
  const f=fixture();
  f.source.source='Snowy mountains (2).png';
  await f.open();
  assert.deepEqual(f.calls.map(c=>c.body),[{op:'source',id},{name:'Snowy mountains (2).png'}]);
  assert.equal(f.$('maskTools').hidden,false);
});

test('mask editor verifies the source, previews exact positions and saves only the signed-in request fields',async()=>{
  const f=fixture(),{$}=f;await f.open();
  assert.deepEqual(f.calls.map(c=>c.body),[{op:'source',id},{name:f.source.source}]);
  assert.equal($('maskTools').hidden,false);
  assert.equal($('maskResult').hidden,true);
  assert.equal($('maskPreview').width,768);
  assert.equal($('maskPreview').height,384);
  f.select();
  assert.deepEqual(f.fills.at(-1),[color,96,312,576,16]);
  const previous=f.fills.length;
  $('maskCompare').onclick();
  assert.equal($('maskSave').disabled,true);
  assert.equal(f.fills.length,previous);
  assert.equal($('maskPreview')['aria-label'],'Original image');
  $('maskCompare').onclick();
  await $('maskSave').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'save',id,sourceSha256:digest,rect,color});
  assert.equal($('maskResult').hidden,false);
  assert.equal($('maskDownload').dataset.id,name);
  assert.match($('maskSummary').textContent,/9216 changed pixels/);
  assert.ok($('maskProof').textContent.includes(digest));
  assert.ok($('maskProof').textContent.includes(f.output.sha256));
  assert.ok($('maskProof').textContent.includes(f.output.seed));
  assert.equal(f.refresh,1);
  f.input('maskWidth',90);
  assert.equal($('maskResult').hidden,true);
  await $('maskRecheck').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'recheck',id,name});
  assert.equal($('maskResult').hidden,false);
  assert.equal(f.refresh,1);
  $('maskClose').onclick();
  assert.equal(f.dialog.open,false);
  assert.ok(f.bitmaps[0].closed);
  assert.equal($('maskPreview').width,0);
});

test('mask selection maps reverse pointer drag to original pixels and rolls back a cancelled drag',async()=>{
  const f=fixture(),{$}=f;await f.open();
  const c=$('maskPreview');
  const fire=(type,x,y)=>c['on'+type]({type,pointerId:3,button:0,clientX:x/2+10,clientY:y/2+20});
  fire('pointerdown',672,328);
  assert.equal(c.captured,3);
  fire('pointermove',96,312);
  assert.equal($('maskSave').disabled,true);
  fire('pointerup',96,312);
  f.input('maskSwatch',color);
  assert.equal($('maskColor').value,color);
  fire('pointerdown',200,300);fire('pointermove',900,450);fire('pointercancel',0,0);
  assert.deepEqual(f.fills.at(-1),[color,96,312,576,16]);
  await $('maskSave').onclick();
  assert.deepEqual(f.calls.at(-1).body.rect,rect);
});

test('mask editor refuses non-Personal, mobile and offline contexts before any read',async()=>{
  for(const change of [f=>{f.env.ticket=''},f=>{f.env.data.pc=false},f=>{f.env.data.offline=true},
    f=>{f.env.data.workspace.project='private'},f=>{f.env.changingProject=true}]){
    const f=fixture();change(f);await f.open();
    assert.deepEqual(f.calls,[]);
    assert.equal(f.dialog.open,false);
  }
  const f=fixture();
  await f.ui.open('../user');
  assert.deepEqual(f.calls,[]);
});

test('mask preview blocks changed or oversized downloads and mismatched source bindings',async()=>{
  for(const change of [f=>{f.raw=new Blob(['changed'])},f=>{f.raw={size:8388609}},f=>{f.width=15},
    f=>{f.source.source='../other.png'},f=>{f.source.sourceWidth=4096},f=>{f.source.id='fake'},
    f=>{f.source.edits=[{...edit,name:'../x.png'}]}]){
    const f=fixture();change(f);await f.open();
    assert.equal(f.$('maskTools').hidden,true);
    assert.ok(f.$('maskError').textContent);
    assert.ok(f.bitmaps.every(b=>b.closed));
    assert.ok(f.calls.every(c=>c.body.op!=='save'));
  }
});

test('mask editor rejects invalid, fractional and out-of-bounds numeric selections and unsafe colors',async()=>{
  const f=fixture(),{$}=f;await f.open();
  for(const [field,value] of [['maskX',-1],['maskY',''],['maskWidth',0],['maskHeight',1.5],
    ['maskWidth',768],['maskColor','<b>'],['maskColor','#ffff']]){
    $('maskReset').onclick();
    f.input(field,value);
    assert.equal($('maskSave').disabled,true);
    await $('maskSave').onclick();
  }
  assert.equal(f.calls.length,2);
});

test('only verified matching region receipts enable download, with safe text on failure',async()=>{
  const f=fixture(),{$}=f;await f.open();f.select();
  for(const change of [{verified:false},{state:'publishing'},{rect:{...rect,x:0}},{color:'#112233'},
    {sourceSha256:'a'.repeat(64)},{changedPixels:0},{changedPixels:9217},{sha256:digest},
    {workflowVersion:'b'.repeat(64)},{promptId:'other'},{seed:null},{name:'../output.png'}]){
    f.output={...receipt(),...change};
    await $('maskSave').onclick();
    assert.equal($('maskResult').hidden,true);
    assert.equal($('maskDownload').dataset.id,undefined);
    assert.equal($('maskSave').disabled,false);
  }
  f.error='<img src="broken">';
  await $('maskSave').onclick();
  assert.equal($('maskError').textContent,f.error);
  assert.ok(!f.markup.includes(f.error));
  assert.equal(f.refresh,0);
});

test('pending mask records only recheck after an explicit click and preserve the chosen region on error',async()=>{
  const f=fixture(),{$}=f;
  f.source.edits=[{...edit,state:'publishing'}];
  await f.open();
  assert.equal(f.calls.length,2);
  assert.equal($('maskPrevious').hidden,false);
  assert.match($('maskHistory').children[0].textContent,/Interrupted/);
  f.error='Publication was interrupted.';
  await $('maskRecheck').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'recheck',id,name});
  assert.equal($('maskColor').value,color);
  assert.deepEqual(f.fills.at(-1),[color,96,312,576,16]);
  assert.equal($('maskResult').hidden,true);
  f.error='';
  await $('maskSave').onclick();
  assert.deepEqual(f.calls.at(-1).body,{op:'save',id,sourceSha256:digest,rect,color});
});

test('mask saves block double clicks and discard late results after cleanup, session or project changes',async()=>{
  for(const revoke of [f=>f.ui.cleanup(),f=>f.env.window.pagehide(),f=>{f.env.ticket='new'},
    f=>{f.env.data.workspace.version++},f=>{f.env.current='changed'},f=>{f.env.liveDialog='settings'}]){
    const f=fixture(),{$}=f;await f.open();f.select();
    let finish;
    f.output=new Promise(resolve=>{finish=resolve});
    const pending=$('maskSave').onclick();
    await $('maskSave').onclick();
    assert.equal(f.calls.length,3);
    revoke(f);
    finish(receipt());await pending;
    assert.equal($('maskResult').hidden,true);
    assert.equal(f.calls.at(-1).signal.aborted,true);
    assert.ok(f.bitmaps[0].closed);
    assert.equal(f.refresh,0);
  }
});

test('mask editor closes a late bitmap without drawing on a replacement dialog',async()=>{
  const f=fixture();
  let release,started;
  const decoding=new Promise(resolve=>{started=resolve});
  f.pending=new Promise(resolve=>{release=resolve});
  const decode=f.env.createImageBitmap;
  f.env.createImageBitmap=async()=>{started();return decode()};
  const request=f.open();
  await decoding;
  f.ui.cleanup();
  release();await request;
  assert.ok(f.bitmaps[0].closed);
  assert.deepEqual(f.draws,[]);
});
