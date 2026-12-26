// Synthetic UI state only. No browser, user storage, timers or real requests.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','conversations.js'),'utf8');

function deferred(){
  let resolve,reject;
  const promise=new Promise((yes,no)=>{resolve=yes;reject=no});
  return {promise,resolve,reject};
}

function fixture(){
  const nodes={},timers=new Set(),calls=[],sent=[],notices=[],opened=[];
  let html='', focus='',refreshes=0,ui;
  const esc=value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
  const btn=(action,text,icon,cls,id='')=>'<button data-do="'+action+'" data-id="'+esc(id)+'">'+esc(text)+'</button>';
  function create(id){
    return nodes[id]={id,isConnected:true,value:'',innerHTML:'',checked:false,
      addEventListener(name,fn){this[name]=fn},
      focus(){focus=id},scrollIntoView(){this.scrolled=true},
      querySelector(selector){
        const action=selector.match(/data-do="([^"]+)"/)?.[1];
        if(!action)return null;
        const body=this.innerHTML||html;
        const matched=body.match(new RegExp('data-do="'+action+'" data-id="([^"]*)"'));
        return matched?{click:()=>ui.execute(action,matched[1]),focus:()=>focus=action}:null;
      }};
  }
  const get=id=>nodes[id]||create(id);
  const live={
    current:'topic',view:'chat',ticket:'signed-in',data:{draftScope:'sample-scope'},liveDialog:'',
    topicData:[{id:'A',state:'done'},{id:'B',state:'failed'},{id:'C',state:'review'}],
    busy:false,isUploading:false,voice:{active:false},
    $:get,esc,btn,mini:(a,i,t,id)=>btn(a,t,i,'icon',id),when:ts=>'Time '+ts,
    setTimeout(fn){timers.add(fn);return fn},clearTimeout(fn){timers.delete(fn)},
    popup(title,body,dialog){
      for(const el of Object.values(nodes))if(el.id.startsWith('conversation'))el.isConnected=false;
      html=body;live.liveDialog=dialog;get('dialog').open=true;
      for(const m of body.matchAll(/\bid="(conversation\w+)"[^>]*>/g)){
        const el=create(m[1]);
        el.value=m[0].match(/\bvalue="([^"]*)"/)?.[1]||'';
        el.checked=m[0].includes('checked');
      }
    },
    closePop(){live.liveDialog='';get('dialog').open=false;get('dialog').close?.()},
    notify:m=>notices.push(m),
    async navigate(view,topic){live.view=view;live.current=topic;opened.push(topic)},
    async refresh(force){assert.equal(force,true);refreshes++},
    async api(route,request){
      assert.equal(route,'conversations');
      calls.push(structuredClone(request));
      return live.respond(request);
    },
    respond(){return {topics:[]}}
  };
  const messages=[create('first'),create('second')];
  get('page').querySelectorAll=()=>messages;
  const setup=vm.runInNewContext(source+'\nsetupConversations',live);
  ui=setup({startDraft:async draft=>sent.push(structuredClone(draft))});
  return {ui,live,get,sent,notices,calls,opened,messages,html:()=>html,focus:()=>focus,
          refreshes:()=>refreshes,fire:()=>{const fn=timers.values().next().value;timers.delete(fn);return fn()}};
}

const row={topic:'source',title:'Science',ts:17,revision:2,pinned:false,active:false,archived:false};

test('chat search escapes result text, scopes the archive and jumps only to the matching turn',async()=>{
  const {ui,live,get,focus,calls,opened,messages}=fixture();
  live.respond=()=>({topics:[{...row,title:'<title>',snippet:'<img src=x>',pinned:true,archived:true,id:'B'}]});
  await ui.open('Science',true);
  assert.equal(focus(),'conversationQuery');
  assert.deepEqual(calls,[{op:'search',search:'Science',archived:true}]);
  const list=get('conversationMatches').innerHTML;
  assert.doesNotMatch(list,/<img|<title>/);
  assert.match(list,/&lt;img src=x&gt;/);
  assert.match(list,/Pinned · Archived/);
  get('conversationQuery').keydown({key:'ArrowDown',preventDefault(){}});
  assert.equal(focus(),'conversationOpen');
  await ui.execute('conversationOpen','wrong');
  assert.deepEqual(opened,[]);
  await ui.execute('conversationOpen',row.topic);
  assert.deepEqual(opened,[row.topic]);
  assert.equal(messages[1].scrolled,true);
  assert.equal(focus(),'second');
});

test('stale search, closed dialogs and previous sessions cannot render results',async()=>{
  const {ui,live,get,fire,calls}=fixture();
  await ui.execute('conversationSearch');
  const input=get('conversationQuery'), list=get('conversationMatches');
  const slow=deferred();
  live.respond=()=>slow.promise;
  input.value='old';input.input();
  const previous=fire();
  input.value='first';input.input();
  input.value='latest';input.input();
  live.respond=()=>({topics:[row]});
  await fire();
  slow.resolve({topics:[{...row,title:'Old result'}]});
  await previous;
  assert.match(list.innerHTML,/Science/);
  assert.doesNotMatch(list.innerHTML,/Old result/);
  assert.deepEqual(calls.map(c=>c.search),['','old','latest']);
  const next=deferred();
  live.respond=()=>next.promise;
  input.value='pending';input.input();
  const request=fire();
  live.ticket='another';
  next.resolve({topics:[row]});
  await request;
  assert.equal(list.innerHTML,'');
  await ui.open();
  const before=calls.length;
  get('conversationQuery').input();live.closePop();
  await fire();
  assert.equal(calls.length,before);
});

test('manage chat carries the revision and restores search without submitting or navigating',async()=>{
  const {ui,live,html,get,calls,sent,opened,refreshes}=fixture();
  let current={...row};
  live.respond=req=>{
    if(req.op==='search')return {topics:[current]};
    if(req.op==='info')return current;
    assert.equal(req.revision,current.revision);
    current={...current,revision:current.revision+1,canUndo:req.op!=='undo'};
    if(req.op==='rename')current.title=req.title;
    if(req.op==='pin')current.pinned=req.enabled;
    if(req.op==='archive')current.archived=req.enabled;
    return current;
  };
  await ui.open('science',true);
  await ui.execute('conversationManage',row.topic);
  get('conversationName').value='  <New>  ';
  await ui.execute('conversationRename');
  assert.match(html(),/value="&lt;New&gt;"/);
  assert.equal(current.title,'<New>');
  get('conversationName').value='pending name';
  await ui.execute('conversationPin');
  assert.match(html(),/Unpin/);
  assert.equal(get('conversationName').value,'pending name');
  await ui.execute('conversationArchive');
  assert.match(html(),/Restore/);
  await ui.execute('conversationArchive');
  assert.equal(current.archived,false);
  await ui.execute('conversationUndo');
  await ui.execute('conversationBack');
  assert.deepEqual(calls.at(-1),{op:'search',search:'science',archived:true});
  assert.deepEqual(calls.map(c=>c.op),['search','info','rename','pin','archive','archive','undo','search']);
  assert.equal(refreshes(),5);
  assert.deepEqual(sent,[]);
  assert.deepEqual(opened,[]);
});

test('active conversations cannot be hidden and delayed rename cannot reopen a closed dialog',async()=>{
  const {ui,live,html,get,calls,notices}=fixture();
  live.respond=()=>({...row,active:true});
  await ui.manage(row.topic);
  assert.doesNotMatch(html(),/data-do="conversationArchive"/);
  await ui.execute('conversationArchive');
  get('conversationName').value=' ';
  await ui.execute('conversationRename');
  assert.match(notices[0],/name/);
  assert.equal(calls.length,1);
  get('conversationName').value='Valid';
  const pending=deferred();
  live.respond=()=>pending.promise;
  const saving=ui.execute('conversationRename');
  await ui.execute('conversationPin');
  assert.equal(calls.length,2);
  live.closePop();pending.resolve({...row,title:'Valid'});
  await saving;
  assert.equal(live.liveDialog,'');
});

test('edit and branch return only a new Chat draft and the chosen reference',async()=>{
  const {ui,live,sent,calls}=fixture();
  assert.equal(ui.actions(live.topicData[2]),'');
  assert.match(ui.actions(live.topicData[0]),/conversationBranch/);
  assert.doesNotMatch(ui.actions(live.topicData[1]),/conversationBranch/);
  live.respond=({id,topic,op})=>({mode:'chat',source:{topic,title:'Topic',grant:'hidden'},
    prompt:op==='edit'?'Original':'',branch:{id,include:op==='branch',auto:true},files:['secret'],approve:true});
  await ui.execute('conversationBranch','B');
  await ui.execute('conversationEdit','C');
  assert.equal(calls.length,0);
  await ui.execute('conversationEdit','B');
  await ui.execute('conversationBranch','A');
  assert.deepEqual(sent,[{mode:'chat',source:{topic:'topic',title:'Topic'},prompt:'Original',branch:{id:'B',include:false}},
                         {mode:'chat',source:{topic:'topic',title:'Topic'},prompt:'',branch:{id:'A',include:true}}]);
  assert.deepEqual(calls.map(c=>c.op),['edit','branch']);
  assert.equal(await ui.execute('send'),false);
});

test('changes while branching cannot replace an unsent prompt or hand a draft to another session',async()=>{
  for(const change of [
    x=>x.live.ticket='different',x=>x.live.current='other',x=>x.live.voice.active=true,
    x=>x.get('prompt').value='new text',x=>x.live.data.draftScope='new profile'
  ]){
    const x=fixture(), pending=deferred();
    x.live.respond=()=>pending.promise;
    const requested=x.ui.execute('conversationBranch','A');
    await x.ui.execute('conversationBranch','A');
    assert.equal(x.calls.length,1);
    change(x);
    pending.resolve({mode:'chat',source:{topic:'topic'},branch:{id:'A',include:true},prompt:''});
    await requested;
    assert.deepEqual(x.sent,[]);
  }
});
