"use strict";
const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const code=require('node:fs').readFileSync(require('node:path').join(__dirname, '..', 'web/recurrences.js'),'utf8');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const timezone='Synthetic Eastern (Windows)';
const chat={id:'a'.repeat(24),revision:1,kind:'chat',prompt:'Suggest a walk.',model:'local',source:'',
  at:'09:00',cadence:'daily',weekday:null,missed:'skip',state:'active',reason:'',timezone,
  next:1799848800,nextLocal:'2027-01-13 09:00 UTC-05:00',last:null,
  condition:{type:'always'},notify_only_on_change:false};
const queued={...chat,last:{day:'2027-01-12',state:'queued',id:'b'.repeat(24)}};
const paused={...queued,state:'paused',revision:2,next:null,nextLocal:'',last:{...queued.last,state:'cancelled'}};
const result=(...rows)=>({timezone,graceSeconds:60,schedules:rows.map(row=>{
  const last=row.last&&{timestamp:1799762400,summary:'Scheduled task status updated.',outcome:'claimed',...row.last};
  return {...row,last,history:row.history||(last?[last]:[])};
})});
function deferred(){
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {promise,resolve};
}
function fixture(cache){
  const nodes={},calls=[],responses=[],signals=[],timers=new Map();
  const defaults={recKind:'chat',recTime:'',recCadence:'daily',recDay:'0',recMissed:'skip',
    recPrompt:'',recSource:'',recCondition:'always',recTarget:''};
  let timeout=0,nonce=0;
  const document={hidden:false};
  function fields(values={}){
    for(const [id,value] of Object.entries(values))nodes[id].value=value;
  }
  function elements(html){
    for(const [tag,id] of html.matchAll(/<[^>]*\bid="([^"]+)"[^>]*>/g)){
      nodes[id]={
        id,attrs:{},value:defaults[id]||'',textContent:'',innerHTML:'',
        hidden:/\shidden\b/.test(tag),disabled:/\sdisabled\b/.test(tag),checked:/\schecked\b/.test(tag),
        setAttribute(k,v){this.attrs[k]=v},
        replaceChildren(){this.cleared=true},
        focus(){document.activeElement=this},
        reset(){fields(defaults)}
      };
    }
  }
  const env={
    cache,
    document,ticket:'private-ticket',view:'recurrences',liveDialog:'',AbortController,esc,
    crypto:{getRandomValues:bytes=>bytes.fill(++nonce)},
    setTimeout:(fn,delay)=>{timers.set(++timeout,{fn,delay});return timeout},
    clearTimeout:id=>timers.delete(id),
    data:{pc:true,offline:false,workspace:{project:'owner',version:0},draftScope:'only-here',model:'local',
      workbookCopies:true,files:[{name:'guide.pdf'},{name:'log.csv',ts:1,size:20},{name:'sample.XLSX'}]},
    $:id=>nodes[id],I:name=>'<svg>'+name+'</svg>',
    btn:(op,label,icon,cls,id='')=>'<button data-do="'+op+'" data-id="'+esc(id)+'">'+esc(label)+'</button>',
    screen:(...args)=>{env.html=args.join(' ');elements(env.html)},
    popup:(title,html,tag)=>{env.dialog={title,html};env.liveDialog=tag;elements(html)},
    closePop:()=>{env.liveDialog='';env.dialog=null},
    api:async(route,body,file,signal)=>{
      assert.equal(route,'recurrences');
      assert.equal(file,null);
      calls.push(structuredClone(body));signals.push(signal);
      const reply=responses.shift();
      if(reply instanceof Error)throw reply;
      if(!reply)throw Error('Unexpected request');
      return reply;
    }
  };
  const ui=vm.runInNewContext(code+'\nsetupRecurrences(cache)',env);
  const mount=(response=result())=>{responses.push(response);return ui.mount()};
  const manage=(op,row=chat)=>nodes.recList.onclick({target:{closest:()=>({
    dataset:{recurrence:op,id:row.id,revision:String(row.revision)}
  })}});
  const submit=(values={})=>{
    fields(values);
    nodes.recForm.onchange();
    return nodes.recForm.onsubmit({preventDefault(){}});
  };
  const refresh=()=>nodes.recRefresh.onclick();
  const wake=()=>{
    const [id,timer]=timers.entries().next().value;
    timers.delete(id);
    return timer.fn();
  };
  return {calls,responses,signals,timers,env,nodes,ui,mount,manage,submit,refresh,wake,fields};
}

test('Only Personal in a signed-in PC session can request schedules',async()=>{
  const {env,calls,ui}=fixture();
  env.ticket='';
  await ui.mount();
  env.ticket='new';env.data.pc=false;
  await ui.mount();
  env.data.pc=true;env.data.workspace.project='named';
  await ui.mount();
  env.view='files';env.data.workspace.project='owner';
  await ui.mount();
  assert.deepEqual(calls,[]);
  assert.equal(env.html,undefined);
});

test('An empty screen explains Windows time, sign-out and safe task limits',async()=>{
  const {env,mount,calls,nodes,timers}=fixture();
  await mount();
  assert.deepEqual(calls,[{op:'list'}]);
  assert.match(env.html,/Signing out removes these schedules/);
  assert.match(env.html,/role="status"/);
  assert.match(env.html,/role="alert"/);
  assert.match(env.html,/text-only chat/);
  assert.match(env.html,/first occurrence/);
  assert.doesNotMatch(env.html,/private-ticket|only-here/);
  assert.equal(nodes.recZone.textContent,timezone);
  assert.equal(nodes.recForm.hidden,false);
  assert.match(nodes.recList.innerHTML,/No schedules yet/);
  assert.match(nodes.recSource.innerHTML,/log\.csv.*sample\.XLSX/);
  assert.doesNotMatch(nodes.recSource.innerHTML,/guide\.pdf/);
  assert.equal(nodes.recSource.disabled,true);
  assert.equal(nodes.recDay.disabled,true);
  assert.equal(timers.size,0);
});

test('Weekly Chat submits one bounded request and retries a lost response with the same ID',async()=>{
  const {mount,calls,nodes,responses,submit}=fixture();
  await mount();
  const values={recPrompt:'  Suggest a walk. ',recTime:'09:00',recDay:'6',recCadence:'weekly',
    recMissed:'latest',recSource:'log.csv'};
  const late=deferred();
  responses.push(late.promise);
  const saved=submit(values);
  await submit();
  assert.equal(calls.length,2);
  assert.deepEqual(calls[1],{op:'create',kind:'chat',at:'09:00',cadence:'weekly',weekday:6,
    missed:'latest',prompt:chat.prompt,requestId:'01'.repeat(16)});
  assert.equal(nodes.recFields.disabled,true);
  assert.match(nodes.recMissedHelp.textContent,/most recent/);
  late.resolve({});
  await saved;
  assert.match(nodes.recError.textContent,/Refresh/);
  assert.equal(nodes.recPrompt.value,values.recPrompt);
  responses.push(result({...chat,cadence:'weekly',weekday:6,missed:'latest'}));
  await submit();
  assert.deepEqual(calls[1],calls[2]);
  assert.equal(nodes.recForm.hidden,true);
  assert.equal(nodes.recPrompt.value,'');
  assert.match(nodes.recList.innerHTML,/Every Sunday at 09:00/);
  assert.match(nodes.recList.innerHTML,/2027-01-13 09:00 UTC-05:00/);
  assert.equal(nodes.recStatus.textContent,'Schedule saved.');
});

test('Malformed controls and missing model or copy grant cannot trigger a request',async()=>{
  const {env,ui,mount,calls,nodes,submit}=fixture();
  await mount();
  await submit({recTime:'24:01',recPrompt:'x'});
  await submit({recTime:'09:00',recKind:'agent'});
  await submit({recKind:'chat',recCadence:'weekly',recDay:'7'});
  await submit({recCadence:'daily',recPrompt:' '});
  await submit({recPrompt:'a'.repeat(4001)});
  env.data.model='';
  ui.sync();
  assert.match(nodes.recWarning.textContent,/Chat model/);
  await submit({recPrompt:'x'});
  env.data.workbookCopies=false;
  await submit({recKind:'workbook',recSource:'log.csv'});
  assert.equal(nodes.recSubmit.disabled,true);
  assert.match(nodes.recWarning.textContent,/Enable verified/);
  env.data.workbookCopies=true;
  await submit({recSource:'guide.pdf'});
  assert.deepEqual(calls,[{op:'list'}]);
});

test('Changed print log is deselected and the copy body carries no Chat or app fields',async()=>{
  const {mount,nodes,ui,env,fields,submit,calls,responses}=fixture();
  await mount();
  fields({recKind:'workbook',recTime:'09:00',recSource:'log.csv',recPrompt:'Do not include this.'});
  env.data.files[1].ts=9;
  ui.sync();
  assert.equal(nodes.recSource.value,'');
  assert.equal(nodes.recPrompt.disabled,true);
  await submit();
  assert.equal(calls.length,1);
  responses.push(result({...chat,kind:'workbook',prompt:'',model:'',source:'log.csv'}));
  await submit({recSource:'log.csv'});
  assert.deepEqual(calls[1],{op:'create',kind:'workbook',source:'log.csv',at:'09:00',cadence:'daily',
    missed:'skip',requestId:'01'.repeat(16)});
  assert.match(nodes.recList.innerHTML,/Save a separate copy/);
  assert.doesNotMatch(nodes.recList.innerHTML,/Do not include/);
});

test('Untrusted prompt, model, filenames and errors remain text, including in confirmation',async()=>{
  const {mount,env,nodes,manage,responses,refresh}=fixture();
  const raw='<img src=x onerror=alert(1)>';
  env.data.files.push({name:raw+'.csv'});
  await mount(result({...chat,prompt:raw,model:raw,reason:raw}));
  assert.doesNotMatch(nodes.recList.innerHTML,/<img/);
  assert.match(nodes.recSource.innerHTML,/&lt;img/);
  manage('cancel');
  assert.doesNotMatch(env.dialog.html,/<img/);
  assert.match(env.dialog.html,/&lt;img/);
  env.closePop();
  responses.push(new Error(raw));
  await refresh();
  assert.match(nodes.recError.textContent,/<img/);
  assert.equal(nodes.recError.innerHTML,'');
  assert.equal(nodes.recRefresh.disabled,false);
});

test('A pending run needs confirmed pause, then revision-bound resume and cancel',async()=>{
  const {env,mount,nodes,manage,responses,calls}=fixture();
  await mount(result(queued));
  assert.match(nodes.recList.innerHTML,/data-do="chat" data-id="b{24}"/);
  manage('pause',queued);
  assert.equal(calls.length,1);
  assert.match(env.dialog.title,/stop this run/);
  responses.push(result(paused));
  await nodes.recConfirm.onclick();
  assert.deepEqual(calls[1],{op:'pause',id:chat.id,revision:1});
  assert.match(nodes.recList.innerHTML,/Paused/);
  assert.doesNotMatch(nodes.recList.innerHTML,/Next run/);
  manage('resume',chat);
  assert.equal(calls.length,2);
  const resumed={...chat,revision:3};
  responses.push(result(resumed));
  await manage('resume',paused);
  assert.deepEqual(calls[2],{op:'resume',id:chat.id,revision:2});
  manage('cancel',resumed);
  const old=nodes.recConfirm;
  env.closePop();
  await old.onclick();
  assert.equal(calls.length,3);
  manage('cancel',resumed);
  responses.push(result());
  await nodes.recConfirm.onclick();
  assert.deepEqual(calls[3],{op:'cancel',id:chat.id,revision:3});
  assert.match(nodes.recList.innerHTML,/No schedules/);
});

test('Unconfirmed controls and duplicate rows never replace the last trusted result',async()=>{
  const {mount,nodes,manage,responses,refresh}=fixture();
  await mount(result(chat));
  responses.push(result(chat));
  await manage('pause');
  assert.match(nodes.recError.textContent,/not confirmed/);
  assert.match(nodes.recList.innerHTML,/Active/);
  responses.push(result(chat,chat));
  await refresh();
  assert.match(nodes.recError.textContent,/verify/);
  assert.equal(nodes.recCount.textContent,'1');
  responses.push(result({...chat,id:'"><script>'}));
  await refresh();
  assert.doesNotMatch(nodes.recList.innerHTML,/<script>/);
});

test('Lost time zone blocks creation and resume while leaving cancellation available',async()=>{
  const {mount,env,nodes,calls,manage}=fixture();
  await mount({...result(paused),timezone:'Unavailable'});
  assert.equal(nodes.recNew.disabled,true);
  assert.match(nodes.recZone.textContent,/unavailable/);
  await manage('resume',paused);
  assert.equal(calls.length,1);
  manage('cancel',paused);
  assert.equal(env.liveDialog,'recurrenceStop');
});

test('Status polling preserves an unfinished request and yields to an explicit action',async()=>{
  const {mount,nodes,wake,responses,signals,manage,timers,ui}=fixture();
  await mount(result(queued));
  nodes.recNew.onclick();
  nodes.recPrompt.value='Unsaved idea';
  responses.push(new Error('Temporarily unavailable'));
  await wake();
  assert.match(nodes.recError.textContent,/Temporarily unavailable/);
  const done={...chat,last:{...queued.last,state:'done'}};
  responses.push(result(done));
  await wake();
  assert.equal(nodes.recError.textContent,'');
  assert.match(nodes.recList.innerHTML,/Completed/);
  assert.equal(nodes.recPrompt.value,'Unsaved idea');
  const slow=deferred();
  responses.push(slow.promise);
  const pending=wake();
  responses.push(result(paused));
  await manage('pause',done);
  assert.equal(signals.at(-2).aborted,true);
  slow.resolve(result(done));
  await pending;
  assert.match(nodes.recList.innerHTML,/Paused/);
  assert.equal(nodes.recPrompt.value,'Unsaved idea');
  ui.cleanup();
  assert.equal(timers.size,0);
});

test('Navigation, sign-out and stale project or profile requests cannot repaint a new screen',async()=>{
  for(const change of [e=>{e.view='new'},e=>{e.ticket=''},e=>{e.data.workspace.project='named'},
    e=>{e.data.workspace.version++},e=>{e.data.offline=true},e=>{e.data.draftScope='other'}]){
    const {env,mount,nodes,ui,signals,responses,timers}=fixture();
    const late=deferred();
    const pending=mount(late.promise),old=nodes.recList,root=nodes.recurrencePanel;
    change(env);
    responses.push(result());
    await ui.sync();
    late.resolve(result(chat));
    await pending;
    assert.equal(signals[0].aborted,true);
    assert.equal(root.cleared,true);
    assert.doesNotMatch(old.innerHTML,/Suggest a walk/);
    assert.doesNotMatch(nodes.recList.innerHTML,/Suggest a walk/);
    assert.equal(timers.size,0);
  }
});

test('Failure to load offers an explicit retry and calendar states never invent a job link',async()=>{
  const {mount,nodes,responses,refresh}=fixture();
  await mount(new Error('Sign in again.'));
  assert.equal(nodes.recNew.disabled,true);
  assert.match(nodes.recError.textContent,/Sign in again/);
  responses.push(result(...['missed','busy','deleted'].map((state,i)=>({
    ...chat,id:String(i).repeat(24),last:{day:'2027-01-12',state,id:null}
  }))));
  await refresh();
  assert.match(nodes.recList.innerHTML,/Skipped outside/);
  assert.match(nodes.recList.innerHTML,/Skipped while busy/);
  assert.match(nodes.recList.innerHTML,/Chat removed/);
  assert.doesNotMatch(nodes.recList.innerHTML,/Open last run/);
  assert.equal(nodes.recError.textContent,'');
});

test('Conditional check submits a quiet watch and announces only changes while polling',async()=>{
  const {mount,nodes,responses,calls,submit,wake}=fixture();
  await mount();
  const condition={type:'url_changed',target:'https://example.org/status'};
  const watch={...chat,kind:'check',prompt:'',model:'',condition,notify_only_on_change:true};
  responses.push(result(watch));
  await submit({recKind:'check',recTime:'09:00',recCondition:'url_changed',recTarget:condition.target});
  assert.deepEqual(calls[1],{op:'create',kind:'check',at:'09:00',cadence:'daily',missed:'skip',
    condition,notify_only_on_change:true,requestId:'01'.repeat(16)});
  const unchanged={day:'2027-01-13',state:'unchanged',outcome:'unchanged',id:null,
    timestamp:1799848800,summary:'The watched target stayed the same.'};
  responses.push(result({...watch,last:unchanged}));
  await wake();
  assert.equal(nodes.recStatus.textContent,'Schedule saved.');
  assert.match(nodes.recList.innerHTML,/No change.*watched target stayed the same/);
  const changed={...unchanged,day:'2027-01-14',state:'changed',outcome:'changed',
    timestamp:1799935200,summary:'The watched target changed.'};
  responses.push(result({...watch,last:changed,history:[changed,unchanged]}));
  await wake();
  assert.equal(nodes.recStatus.textContent,'The watched target changed.');
  assert.match(nodes.recList.innerHTML,/Recent runs.*No change/);
  assert.doesNotMatch(nodes.recList.innerHTML,/Open last run/);
});

test('a warm Schedules view shows its existing rows during a quiet refresh',async()=>{
  const {mount,ui,nodes,responses}=fixture(new Map());
  await mount(result(chat));
  const waiting=deferred();
  responses.push(waiting.promise);
  const refresh=ui.mount();
  assert.match(nodes.recList.innerHTML,/Suggest a walk/);
  assert.equal(nodes.recNew.disabled,false);
  waiting.resolve(result({...chat,prompt:'Updated schedule'}));
  await refresh;
  assert.match(nodes.recList.innerHTML,/Updated schedule/);
});
