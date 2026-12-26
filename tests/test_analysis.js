"use strict";
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const {webcrypto}=require('node:crypto');
const source=require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'web/analysis.js'),'utf8');

const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const digest='e'.repeat(64);
const catalog={name:'Example.xlsx',sha256:digest,sheets:[
  {name:'Report',range:'A1:C4',formulas:0,uncached:0},
  {name:'Empty',range:null,formulas:0,uncached:0},
  {name:'Other',range:'D7:G9',formulas:2,uncached:1}
],units:['g','kg','USD'],limits:{ranges:8,rows:2000}};
const selection={sheet:'Report',range:'A1:C4',label:'A',planned:'B',used:'C',totals:false};
const body={name:catalog.name,sha256:digest,selections:[selection],unit:null};
function report(data=body){
  const rows=[['First',160,172],['Tray',240,306],['Third',200,212]].map(([label,p,u],i)=>({
    sheet:data.selections[0].sheet,label,labelCell:'A'+(i+2),plannedCell:'B'+(i+2),usedCell:'C'+(i+2),
    planned:String(p),used:String(u),difference:String(u-p)
  }));
  const totals={planned:'600',used:'690',difference:'90'};
  return {version:1,name:data.name,sha256:data.sha256,unit:data.unit||'g',selections:data.selections,rows,totals,
    ranges:data.selections.map(row=>({sheet:row.sheet,range:row.range,rowCount:3,totals,
      checks:row.totals?{planned:{cell:'E9',method:'SUM',cache:'missing'},used:{cell:'F9',method:'literal'}}:{}})),
    chart:{scope:'rows',points:3,categories:"'Report'!$I$2:$I$4",values:"'Report'!$D$2:$D$4"}};
}
function saved(r=report()){
  const id='a'.repeat(24);
  return {id,output:'Relay analysis '+id+'.xlsx',state:'saved',verified:true,report:r,
    receipt:{version:r.version,name:r.name,sourceSha256:r.sha256,outputSha256:'a'.repeat(64),reportSha256:'b'.repeat(64),
      unit:r.unit,selections:r.selections,totals:r.totals,chart:r.chart,ranges:r.ranges,rowCount:r.rows.length}};
}
function fixture(storage=new Map()){
  const nodes={},calls=[],signals=[],queue=[],checks=[];
  function scan(html){
    for(const [,tag,attrs,id] of html.matchAll(/<([a-z0-9]+)\b([^>]*\bid="([^"]+)"[^>]*)>/gi)){
      const node=nodes[id]={id,hidden:/\bhidden\b/.test(attrs),disabled:/\bdisabled\b/.test(attrs),attrs:{},
        checked:/\bchecked\b/.test(attrs),value:attrs.match(/value="([^"]*)"/)?.[1]||'',textContent:'',content:'',
        setAttribute(key,value){this.attrs[key]=value},focus(){env.focus=id},replaceChildren(){this.content=''},
        get innerHTML(){return this.content},set innerHTML(value){this.content=value;scan(value)}
      };
      if(tag==='select')node.value='';
    }
  }
  const env={view:'analysis',ticket:'secret-session',crypto:webcrypto,AbortController,TextEncoder,esc,
    data:{pc:true,draftScope:'opaque-session-scope',workspace:{project:'owner',version:0},workbookCopies:true,
      files:[{name:catalog.name,ts:1,size:400},{name:'log.csv'},{name:'table.tsv'},{name:'file.pdf'},{name:'file.exe'}]},
    sessionStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},
    $:id=>nodes[id],btn:(name,label,icon,cls,id)=>'<button data-do="'+name+'" data-id="'+esc(id)+'">'+esc(label)+'</button>',
    screen:(...args)=>{env.html=args.join(' ');scan(env.html)},
    onCheck:input=>checks.push(structuredClone(input)),
    api:async(route,request,file,signal)=>{
      assert.equal(route,'analysis');assert.equal(file,null);
      calls.push(structuredClone(request));signals.push(signal);
      const response=queue.shift();
      if(response instanceof Error)throw response;
      if(!response)throw Error('Unexpected call');
      return response;
    }
  };
  const ui=vm.runInNewContext(source+'\nsetupAnalysis({onCheck})',env);
  const submit=id=>nodes[id].onsubmit({preventDefault(){}});
  const click=(action,index=0)=>nodes.analysisPanel.onclick({target:{closest:()=>({dataset:{analysis:action,index:String(index)}})}});
  const choose=async(data=catalog)=>{
    nodes.analysisChoice.value=data.name;
    nodes.analysisChoice.onchange();
    queue.push(data);
    await submit('analysisLoad');
  };
  const run=async(response=report())=>{
    queue.push(response);
    await submit('analysisSetup');
  };
  async function load(){
    ui.mount();
    await choose();await run();
  }
  return {ui,env,nodes,calls,signals,checks,storage,queue,submit,click,choose,run,load};
}

test('the current insights report can be saved and rechecked in the browser',async()=>{
  const {ui,nodes,choose,run,queue,click}=fixture();
  const current=report();
  current.version=2;
  current.ranges[0].insights={columns:[]};
  ui.mount();
  await choose();
  await run(current);
  assert.match(nodes.analysisStatus.textContent,/Checked 3 rows/);
  queue.push(saved(current));
  await click('export');
  assert.match(nodes.analysisButtons.innerHTML,/Verified copy/);
  queue.push(saved(current));
  await click('recheck');
  assert.match(nodes.analysisStatus.textContent,/still match/);
});

test('retrying an existing legacy workbook checks its unchanged source and totals',async()=>{
  const {ui,nodes,choose,run,queue,click}=fixture();
  const current=report();
  current.version=2;
  current.ranges[0].insights={columns:[]};
  ui.mount();
  await choose();
  await run(current);
  queue.push(saved(report()));
  await click('export');
  assert.match(nodes.analysisButtons.innerHTML,/Verified copy/);
  const changed=saved(report());
  changed.report.totals.used='700';
  queue.push(changed);
  await click('recheck');
  assert.match(nodes.analysisError.textContent,/does not match/);
});

test('the controller is available only in Personal with a live PC session and the analysis view',()=>{
  const {ui,env,calls}=fixture();
  for(const denied of [()=>env.data.pc=false,()=>{env.data.pc=true;env.ticket=''},
    ()=>{env.ticket='pc';env.data.workspace.project='space-other'},
    ()=>{env.data.workspace.project='owner';env.view='files'},()=>{env.view='analysis';env.data=null}]){
    denied();ui.mount();assert.equal(ui.checked(),null);
    assert.equal(env.html,undefined);
  }
  assert.deepEqual(calls,[]);
});

test('catalog and analysis require explicit submits, supported files and accessible labeled controls',async()=>{
  const {ui,env,nodes,calls,submit,choose}=fixture();
  ui.mount();
  assert.match(env.html,/role="status"/);
  assert.match(env.html,/role="alert"/);
  assert.match(env.html,/Final Total row|final Total row/);
  assert.match(nodes.analysisChoice.innerHTML,/log\.csv/);
  assert.match(nodes.analysisChoice.innerHTML,/table\.tsv/);
  assert.doesNotMatch(nodes.analysisChoice.innerHTML,/file\.pdf|file\.exe/);
  nodes.analysisChoice.value='file.exe';nodes.analysisChoice.onchange();await submit('analysisLoad');
  assert.deepEqual(calls,[]);
  await choose();
  assert.deepEqual(calls,[{op:'catalog',name:catalog.name}]);
  assert.equal(nodes.analysisSetup.hidden,false);
  assert.match(nodes.analysisRanges.innerHTML,/Report/);
  assert.doesNotMatch(nodes.analysisRanges.innerHTML,/Empty/);
  assert.equal(nodes.analysisrange0.value,'A1:C4');
  assert.equal(nodes.analysisused0.value,'C');
  env.data.files=[];
  ui.sync();
  assert.equal(nodes.analysisEmpty.hidden,false);
  assert.equal(nodes.analysisSetup.hidden,true);
});

test('multiple ranges use real sheet names, selected columns, optional totals and units',async()=>{
  const {ui,nodes,calls,choose,run,click}=fixture();
  ui.mount();await choose();
  nodes.analysisMore.onclick();
  assert.match(nodes.analysisRanges.innerHTML,/Other" selected/);
  assert.match(nodes.analysisRanges.innerHTML,/2 formulas · 1 without cached/);
  assert.equal(nodes.analysislabel1.value,'D');
  nodes.analysisused1.value='g';nodes.analysisused1.oninput();
  nodes.analysistotals1.checked=true;nodes.analysistotals1.onchange();
  nodes.analysisUnit.value='g';nodes.analysisUnit.onchange();
  const next={sheet:'Other',range:'D7:G9',label:'D',planned:'E',used:'G',totals:true};
  const desired={...body,selections:[selection,next],unit:'g'};
  await run(report(desired));
  assert.deepEqual(calls.at(-1),{op:'analyze',...desired});
  assert.match(nodes.analysisResult.innerHTML,/SUM recomputed, cache missing/);
  assert.match(nodes.analysisResult.innerHTML,/literal total matched/);
  await click('remove',1);
  assert.equal(nodes.analysisResult.innerHTML,'');
  assert.equal(ui.checked(),null);
  nodes.analysisrange0.value='y3:aa9';nodes.analysisrange0.oninput();
  assert.equal(nodes.analysislabel0.value,'Y');
  assert.equal(nodes.analysisused0.value,'AA');
  nodes.analysisused0.value='Y';nodes.analysisused0.oninput();
  await nodes.analysisSetup.onsubmit({preventDefault(){}});
  assert.match(nodes.analysisError.textContent,/different column letters/);
  assert.equal(calls.length,2);
});

test('checked row values, source locations and chart are visible, integer hook returns a fresh snapshot',async()=>{
  const {ui,nodes,calls,checks,click,load}=fixture();
  await load();
  assert.deepEqual(calls.at(-1),{op:'analyze',...body});
  assert.match(nodes.analysisResult.innerHTML,/<table><caption>3 rows/);
  assert.match(nodes.analysisResult.innerHTML,/B3/);
  assert.match(nodes.analysisResult.innerHTML,/C3/);
  assert.match(nodes.analysisResult.innerHTML,/Difference by item/);
  assert.match(nodes.analysisResult.innerHTML,/90/);
  assert.match(nodes.analysisButtons.innerHTML,/Save verified copy/);
  const proof=ui.checked();
  assert.deepEqual(structuredClone(proof.differences),[12,66,12]);
  proof.differences[1]=0;proof.selections[0].range='A1:B4';
  await click('check');
  assert.deepEqual(checks,[{...body,unit:'g',differences:[12,66,12],exportId:null}]);
  assert.equal(calls.length,2);
});

test('fractional and negative values render signed bars, without silently rounding for the code hook',async()=>{
  const {ui,nodes,checks,choose,run,click}=fixture();
  ui.mount();await choose();
  const result=report();
  result.rows[0].difference='-2.125';
  await run(result);
  assert.match(nodes.analysisResult.innerHTML,/class="below"/);
  assert.match(nodes.analysisResult.innerHTML,/-2\.125/);
  assert.match(nodes.analysisButtons.innerHTML,/whole-number/);
  assert.equal(ui.checked(),null);
  await click('check');assert.deepEqual(checks,[]);
  const large=report();
  large.chart={...large.chart,scope:'ranges',points:1};
  await run(large);
  assert.match(nodes.analysisResult.innerHTML,/Difference by selected range/);
});

test('copy grant does not block read-only analysis, disabled grants never submit an export',async()=>{
  const {ui,env,nodes,calls,click,load}=fixture();
  env.data.workbookCopies=false;await load();
  assert.match(nodes.analysisButtons.innerHTML,/Workbook copies are off/);
  await click('export');
  assert.equal(calls.length,2);
  env.data.workbookCopies=true;ui.sync();
  assert.match(nodes.analysisButtons.innerHTML,/Save verified copy/);
  assert.equal(calls.length,2);
});

test('lost response, Stop and explicit retry use one bound request and ignore late results',async()=>{
  const {ui,nodes,signals,queue,calls,storage,click,load}=fixture();
  await load();
  let finish;
  queue.push(new Promise(resolve=>{finish=resolve}));
  const pending=click('export');
  const sent=calls.at(-1);
  assert.match(sent.requestId,/^[a-f0-9]{32}$/);
  assert.deepEqual(sent,{op:'export',...body,requestId:sent.requestId});
  assert.equal(nodes.analysisStop.hidden,false);
  assert.equal(nodes.analysisControls.disabled,true);
  await click('export');assert.equal(calls.length,3);
  nodes.analysisStop.onclick();
  assert.equal(signals.at(-1).aborted,true);
  assert.equal(nodes.analysisStop.hidden,true);
  assert.match(nodes.analysisButtons.innerHTML,/Retry same export/);
  assert.match(nodes.analysisStatus.textContent,/may already be in Files/);
  queue.push(Error('Disconnected'));
  await click('export');
  assert.deepEqual(calls.at(-1),sent);
  assert.equal(nodes.analysisError.textContent,'Disconnected');
  queue.push(saved());await click('export');
  assert.deepEqual(calls.at(-1),sent);
  finish({...saved(),verified:false});await pending;
  assert.match(nodes.analysisButtons.innerHTML,/Verified copy/);
  assert.match(nodes.analysisButtons.innerHTML,/Export receipt/);
  assert.equal(ui.checked().exportId,saved().id);
  assert.doesNotMatch(JSON.stringify([...storage]),/secret-session|Example.xlsx|opaque-session-scope|A1:C4/);
});

test('same-tab reload can reuse an uncertain token, while project revision, source, or session changes cannot',async()=>{
  const storage=new Map();
  async function uncertain(version=0,scope='opaque-session-scope',sha256=digest){
    const {ui,env,calls,queue,choose,run,click}=fixture(storage);
    env.data.workspace.version=version;env.data.draftScope=scope;
    ui.mount();await choose({...catalog,sha256});await run(report({...body,sha256}));
    queue.push(Error('Lost connection'));await click('export');
    const key=calls.at(-1).requestId;
    ui.cleanup();
    return key;
  }
  const original=await uncertain();
  assert.equal(await uncertain(),original);
  assert.notEqual(await uncertain(2),original);
  assert.notEqual(await uncertain(0,'new-session'),original);
  assert.notEqual(await uncertain(0,'opaque-session-scope','c'.repeat(64)),original);
});

test('changed receipts and stale original file versions never receive a verified download',async()=>{
  const {ui,env,nodes,queue,calls,click,load}=fixture();
  await load();
  const first=saved();
  queue.push(first);await click('export');
  assert.match(nodes.analysisButtons.innerHTML,/data-do="download"/);
  const stale=saved();stale.receipt.outputSha256='9'.repeat(64);
  queue.push(stale);await click('recheck');
  assert.deepEqual(calls.at(-1),{op:'recheck',id:first.id});
  assert.equal(ui.checked(),null);
  assert.doesNotMatch(nodes.analysisButtons.innerHTML,/data-do="download"/);
  assert.match(nodes.analysisError.textContent,/does not match/);
  queue.push(first);await click('recheck');
  assert.match(nodes.analysisButtons.innerHTML,/data-do="download"/);
  env.data.files.push({name:first.output,size:200,ts:9});ui.sync();
  assert.match(nodes.analysisButtons.innerHTML,/Verified copy/);
  env.data.files[0].ts++;ui.sync();
  assert.equal(nodes.analysisResult.innerHTML,'');
  assert.equal(ui.checked(),null);
  assert.match(nodes.analysisError.textContent,/selected file changed/);
});

test('an explicit fresh request after a failed save does not write or silently reuse the revoked grant',async()=>{
  const {nodes,queue,calls,click,load}=fixture();
  await load();
  queue.push(Error('Workbook copy access changed.'));
  await click('export');
  const first=calls.at(-1).requestId;
  assert.match(nodes.analysisButtons.innerHTML,/Start a separate request/);
  await click('fresh');
  assert.equal(calls.length,3);
  assert.match(nodes.analysisButtons.innerHTML,/Save verified copy/);
  queue.push(saved());await click('export');
  assert.notEqual(calls.at(-1).requestId,first);
  assert.match(nodes.analysisButtons.innerHTML,/Verified copy/);
});

test('foreign responses and injection strings cannot bypass escaped text or source binding',async()=>{
  const {ui,env,nodes,choose,run,queue,click}=fixture();
  const evil='"><img src=x onerror=bad>';
  env.data.files.push({name:evil+'.csv'});
  ui.mount();
  assert.doesNotMatch(nodes.analysisChoice.innerHTML,/<img/);
  await choose();
  await run({...report(),sha256:'0'.repeat(64)});
  assert.match(nodes.analysisError.textContent,/source or selected ranges changed/);
  assert.equal(nodes.analysisResult.innerHTML,'');
  const result=report();
  result.rows[0].label=evil;
  result.ranges[0].sheet=evil;
  await run(result);
  assert.doesNotMatch(nodes.analysisResult.innerHTML,/<img/);
  assert.match(nodes.analysisResult.innerHTML,/&lt;img/);
  queue.push({...saved(result),output:evil});await click('export');
  assert.doesNotMatch(nodes.analysisButtons.innerHTML,/data-do="download"|<img/);
  assert.match(nodes.analysisError.textContent,/receipt/);
});

test('navigation, sign-out and project changes invalidate late analysis results',async()=>{
  for(const change of ['cleanup','ticket','project','version']){
    const {ui,env,nodes,signals,choose,run}=fixture();
    ui.mount();await choose();
    let finish;
    const pending=run(new Promise(resolve=>{finish=resolve}));
    if(change==='cleanup')ui.cleanup();
    if(change==='ticket')env.ticket='different';
    if(change==='project')env.data.workspace.project='space-new';
    if(change==='version')env.data.workspace.version++;
    finish(report());await pending;
    assert.equal(ui.checked(),null);
    assert.equal(nodes.analysisResult.innerHTML,'');
    if(change==='cleanup')assert.equal(signals.at(-1).aborted,true);
  }
});
