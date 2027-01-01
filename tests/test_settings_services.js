'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');

const source=readFileSync(join(__dirname,'..','web','app.js'),'utf8').replaceAll('\r\n','\n');
const code=source.slice(source.indexOf('function packRows('),source.indexOf('function settings('));
const esc=source.split('\n').find(line=>line.startsWith('const esc='));
assert.ok(code.includes('async function checkPackServices()'));
const rows=[
  {label:'Media processing',detail:'Ready'},
  {label:'External ComfyUI workflow endpoint (port 9001)',detail:'Compatible local API responded. Models and jobs were not tested.'},
  {label:'Relay stock ComfyUI worker (port 8197)',detail:'Connection refused. Relay can try to start the worker when a render is queued.'},
  {label:'ACE Music worker (port 23765)',detail:'The response did not confirm compatibility.'}
];
const unavailable=service=>({
  name:'ComfyUI',port:9001,ready:false,status:service,hint:'Start ComfyUI and check its Models folder.'
});
const ace={name:'ACE Music',port:23765,ready:true,status:'responded',hint:'Start the configured ACE Music worker.'};
function settingsHarness(probe,readiness=rows,firstLaunch=false){
  const calls=[],target={isConnected:true,innerHTML:'',textContent:''};
  const nodes={featureServices:target,featurePackRows:{isConnected:true}};
  const packs=[{id:'media',name:'Media Studio',size:'Synthetic size',hint:'Synthetic hint',enabled:true,readiness}];
  let html='';
  const api=vm.runInNewContext(esc+'\n'+code+'\n({packRows,featurePacks,checkPackServices})',{
    $:id=>nodes[id],
    btn:(key,label)=>'<button data-do="'+key+'">'+label+'</button>',
    popup(title,markup){html=markup},
    fetch(){throw new Error('Actual network forbidden')},
    async api(route,body){
      calls.push([route,structuredClone(body)]);
      assert.equal(route,'feature_packs');
      if(body.op==='status')return {packs,firstLaunch};
      assert.equal(body.op,'probe');
      return await probe();
    }
  });
  return {api,calls,target,html:()=>html};
}

test('Media Studio card displays independent external, stock and ACE statuses',async()=>{
  const panel=settingsHarness(()=>assert.fail('unexpected manual probe'));
  await panel.api.featurePacks();
  for(const {label,detail} of rows)assert.ok(panel.html().includes('<strong>'+label+'</strong> · '+detail));
  assert.equal((panel.html().match(/Relay can try to start the worker/g)||[]).length,1);
  assert.deepEqual(panel.calls,[['feature_packs',{op:'status'}]]);
  assert.match(panel.html(),/id="featureServices" aria-live="polite"/);
});

test('unchecked Media Studio service rows remain separate',async()=>{
  const panel=settingsHarness(()=>assert.fail('unexpected manual probe'),
    rows.slice(1).map(row=>({...row,detail:'Not checked'})));
  await panel.api.featurePacks();
  assert.equal((panel.html().match(/Not checked/g)||[]).length,3);
  assert.doesNotMatch(panel.html(),/missing|can try to start/);
});

test('manual probe presents external timeout and verified ACE identity independently',async()=>{
  const panel=settingsHarness(()=>({services:[unavailable('timeout'),ace]}));
  await panel.api.checkPackServices();
  assert.deepEqual(panel.calls,[['feature_packs',{op:'probe'}]]);
  assert.match(panel.target.innerHTML,/External ComfyUI workflow endpoint \(port 9001\)<\/strong> · The endpoint did not respond in time\./);
  assert.match(panel.target.innerHTML,/ACE Music worker \(port 23765\)<\/strong> · Compatible local API responded\. Models and jobs were not tested\./);
  assert.doesNotMatch(panel.target.innerHTML,/Start ComfyUI|stock ComfyUI|missing|<button/);
});

test('setup probe reports invalid config, incompatibility and uncertain responses without launching',async()=>{
  const panel=settingsHarness(()=>({services:[
    {...unavailable('invalid_port'),port:null},
    {...ace,ready:false,status:'unexpected'},
    {name:'Ollama',port:11434,ready:false,status:'unconfirmed'},
    {name:'LM Studio',port:1234,ready:false,status:'refused'}
  ]}),rows,true);
  await panel.api.featurePacks();
  assert.deepEqual(panel.calls,[['feature_packs',{op:'status'}],['feature_packs',{op:'probe'}]]);
  assert.match(panel.target.innerHTML,/External ComfyUI workflow endpoint<\/strong> · Invalid port setting\./);
  assert.match(panel.target.innerHTML,/ACE Music worker \(port 23765\)<\/strong> · The response did not confirm compatibility\./);
  assert.match(panel.target.innerHTML,/Ollama \(port 11434\)<\/strong> · The endpoint could not be verified\./);
  assert.match(panel.target.innerHTML,/LM Studio \(port 1234\)<\/strong> · Connection refused\./);
  assert.doesNotMatch(panel.target.innerHTML,/port null|Start|missing|<button/);
});

test('probe API error is visible as text, and detached dialog ignores late result',async()=>{
  const failed=settingsHarness(()=>{throw new Error('Probe failed <fixture>')});
  await failed.api.checkPackServices();
  assert.equal(failed.target.textContent,'Probe failed <fixture>');
  assert.equal(failed.target.innerHTML,'');
  let finish;
  const panel=settingsHarness(()=>new Promise(resolve=>{finish=resolve}));
  const pending=panel.api.checkPackServices();
  panel.target.isConnected=false;
  finish({services:[ace]});
  await pending;
  assert.equal(panel.target.innerHTML,'');
});

test('legacy and unknown service hints render as escaped text',async()=>{
  const panel=settingsHarness(()=>({services:[{
    name:'<fixture>',port:'<port>',ready:false,status:'__proto__',hint:'<hint>'
  }]}));
  await panel.api.checkPackServices();
  assert.match(panel.target.innerHTML,/&lt;fixture&gt;<\/strong> · The endpoint could not be verified\. &lt;hint&gt;/);
  assert.doesNotMatch(panel.target.innerHTML,/<fixture>|<port>|<hint>/);
});
