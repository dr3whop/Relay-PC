"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const source=require("node:fs").readFileSync(require("node:path").join(__dirname, '..', "web/library.js"),"utf8");

const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const row={
  id:'04'.repeat(12),name:'Guide.pdf',count:4,current:true,sha256:'ab'.repeat(32),indexedAt:1736592742,
  coverage:{unit:'pages',scope:'PDF text layer',visited:42,total:42,withText:4,truncated:false,
    complete:false,reasons:['OCR was not run.'],noText:['Page 2'],skipped:[],formulas:0,escaped:0,
    limits:{passages:4096,chars:480000}}
};
const hit={id:row.id,name:row.name,sha256:row.sha256,passage:4,locator:{label:'Page 41'},quote:'A verified passage'};
function fixture(cache,timers={setTimeout,clearTimeout}){
  const calls=[],nodes={},replies=[],signals=[];
  const document={body:{}};
  document.activeElement=document.body;
  function addNodes(html){
    for(const [,id] of html.matchAll(/\bid="([^"]+)"/g)){
      nodes[id]={
        id,value:'',disabled:false,textContent:'',innerHTML:'',attrs:{},
        contains(n){return !!n&&nodes[n.id]===n},
        setAttribute(k,v){this.attrs[k]=v},
        focus(){document.activeElement=this},
        replaceChildren(){this.cleared=true},
        remove(){if(nodes[this.id]===this)delete nodes[this.id]},
        replaceWith(node){nodes[this.id]=node}
      };
    }
  }
  const env={
    cache,...timers,
    ticket:'private-ticket',view:'library',liveDialog:'',AbortController,document,esc,
    data:{pc:true,workspace:{project:'owner',version:0,spaces:[{id:'owner',name:'Personal'}]},
      files:[{name:'Guide.pdf'},{name:'data.csv'},{name:'image.png'},{name:'tool.exe'}]},
    $:id=>nodes[id],I:key=>'<svg>'+key+'</svg>',btn:(act,text)=>'<button data-do="'+act+'">'+esc(text)+'</button>',
    screen:(...args)=>{env.screenHTML=args.join(' ');addNodes(env.screenHTML)},
    popup:(title,html,tag)=>{env.dialog={title,html};env.liveDialog=tag;addNodes(html)},
    closePop:()=>{env.dialog=null;env.liveDialog=''},
    api:async(route,body,file,signal)=>{
      assert.equal(route,'library');
      assert.equal(file,null);
      calls.push(structuredClone(body));signals.push(signal);
      const reply=replies.shift();
      if(reply instanceof Error)throw reply;
      if(!reply)throw Error('Unexpected request');
      return reply;
    }
  };
  const ui=vm.runInNewContext(source+'\nsetupLibrary(cache)',env);
  const mount=(sources=[row])=>{replies.push({sources});return ui.mount()};
  const click=(library,item=0)=>nodes.libraryPanel.onclick({target:{closest:()=>({dataset:{library,item:String(item)}})}});
  const submit=id=>nodes[id].onsubmit({preventDefault(){}});
  const search=(q,response={hits:[hit],truncated:false})=>{
    nodes.libraryQuery.value=q;
    nodes.libraryQuery.oninput();
    replies.push(response);
    return submit('librarySearch');
  };
  return {env,ui,calls,nodes,replies,signals,mount,click,submit,search};
}

test('OCR estimates are labeled separately and never described as verified text',async()=>{
  const {env,mount,nodes,click,calls,search,replies}=fixture();
  await mount();
  assert.match(nodes.librarySources.innerHTML,/Read page with OCR in Guide.pdf/);
  nodes.ocrChoice0={value:'2'};
  replies.push({...row,count:5,coverage:{...row.coverage,ocrPages:[2]}});
  await click('ocr');
  assert.deepEqual(calls.at(-1),{op:'ocr',id:row.id,page:2});
  assert.match(nodes.librarySources.innerHTML,/OCR estimates on pages 2/);
  assert.doesNotMatch(nodes.librarySources.innerHTML,/Read page with OCR in/);
  const estimate={...hit,passage:5,locator:{label:'Page 2 · OCR estimate',page:2,ocr:true}};
  await search('materials',{hits:[estimate],truncated:false});
  replies.push(estimate);
  await click('reopen');
  assert.match(env.dialog.html,/Check spelling and numbers/);
  assert.doesNotMatch(env.dialog.html,/Checked against/);
});

test('an OCR error still allows searching the existing text layer',async()=>{
  const {mount,nodes,click,replies}=fixture();
  await mount();
  nodes.ocrChoice0={value:'2'};
  replies.push(new Error('Missing language pack'));
  await click('ocr');
  assert.match(nodes.libraryError.textContent,/language pack/);
  assert.equal(nodes.libraryFind.disabled,false);
  assert.equal(nodes.libraryStop.hidden,true);
});

test('private PC state and authenticated view are required before listing',async()=>{
  const {env,ui,calls}=fixture();
  env.data.pc=false;
  await ui.mount();
  env.data.pc=true;env.ticket='';
  await ui.mount();
  env.ticket='pc';env.view='files';
  await ui.mount();
  env.view='library';env.data.workspace=null;
  await ui.mount();
  assert.equal(env.screenHTML,undefined);
  assert.deepEqual(calls,[]);
});

test('empty project lists only compatible file choices, with no implicit indexing or search',async()=>{
  const {env,mount,calls,nodes,submit}=fixture();
  await mount([]);
  assert.match(env.screenHTML,/data-do="files"/);
  assert.match(env.screenHTML,/Guide\.pdf/);
  assert.match(env.screenHTML,/data\.csv/);
  assert.doesNotMatch(env.screenHTML,/image\.png|tool\.exe|private-ticket/);
  assert.match(env.screenHTML,/role="search"/);
  assert.match(env.screenHTML,/role="status"/);
  assert.match(env.screenHTML,/role="alert"/);
  assert.equal(nodes.libraryFind.disabled,true);
  assert.match(nodes.librarySources.innerHTML,/No indexed sources/);
  nodes.libraryChoice.value='tool.exe';
  nodes.libraryChoice.onchange();
  await submit('libraryIndex');
  assert.equal(nodes.libraryAdd.disabled,true);
  assert.deepEqual(calls,[{op:'list'}]);
});

test('one file at a time, dated coverage and reindex replace old versions without duplicate submission',async()=>{
  const {mount,calls,nodes,submit,replies,click}=fixture();
  await mount([]);
  nodes.libraryChoice.value=row.name;nodes.libraryChoice.onchange();
  assert.equal(nodes.libraryAdd.disabled,false);
  let finish;
  replies.push(new Promise(resolve=>{finish=resolve}));
  const first=submit('libraryIndex');
  assert.equal(nodes.libraryControls.disabled,true);
  await submit('libraryIndex');
  finish(row);
  await first;
  assert.equal(nodes.libraryControls.disabled,false);
  assert.equal(nodes.libraryControls.attrs['aria-busy'],'false');
  assert.equal(nodes.libraryAdd.textContent,'Reindex file');
  assert.match(nodes.librarySources.innerHTML,/Indexed .*2025/);
  assert.match(nodes.librarySources.innerHTML,/4 of 42 pages with text/);
  assert.match(nodes.librarySources.innerHTML,/OCR was not run/);
  assert.match(nodes.librarySources.innerHTML,/No text found on Page 2/);
  assert.match(nodes.librarySources.innerHTML,/Coverage details/);
  replies.push({...row,id:'ff'.repeat(12),count:0,coverage:{...row.coverage,truncated:true,withText:0}});
  await click('reindex');
  assert.equal(nodes.libraryCount.textContent,'1 source');
  assert.equal(nodes.libraryFind.disabled,true);
  assert.match(nodes.librarySources.innerHTML,/Truncated/);
  assert.deepEqual(calls,[{op:'list'},{op:'index',name:row.name},{op:'index',name:row.name}]);
});

test('search runs on explicit submit and opens only the matching freshly verified full citation',async()=>{
  const {mount,calls,nodes,replies,env,click,search}=fixture();
  const long={...hit,quote:'a'.repeat(300)+'\nLast line of full passage'};
  await mount();
  nodes.libraryQuery.value='materials';
  nodes.libraryQuery.oninput();
  assert.deepEqual(calls,[{op:'list'}]);
  await search('  materials  ',{hits:[long],truncated:true});
  assert.match(nodes.libraryMatches.innerHTML,/Page 41/);
  assert.match(nodes.libraryMatches.innerHTML,/More matches/);
  assert.doesNotMatch(nodes.libraryMatches.innerHTML,/Last line/);
  replies.push(long);
  await click('reopen');
  assert.equal(env.liveDialog,'libraryCitation');
  assert.match(env.dialog.html,/Page 41/);
  assert.match(env.dialog.html,/Last line of full passage/);
  assert.deepEqual(calls,[{op:'list'},{op:'search',q:'materials'},{op:'reopen',id:row.id,passage:4}]);
});

test('empty searches, zero hits, unavailable files and failed checks clear earlier passages',async()=>{
  const {mount,calls,replies,nodes,click,search,submit}=fixture();
  await mount();
  await search('fact');
  nodes.libraryQuery.value=' ';
  await submit('librarySearch');
  assert.equal(nodes.libraryMatches.innerHTML,'');
  assert.equal(calls.length,2);
  await search('missing',{hits:[],truncated:false});
  assert.match(nodes.libraryMatches.innerHTML,/No matching passages/);
  assert.doesNotMatch(nodes.libraryMatches.innerHTML,/verified passage/);
  replies.push({sources:[{...row,current:false,coverage:null}]});
  await click('refresh');
  assert.match(nodes.librarySources.innerHTML,/File changed or unavailable/);
  assert.doesNotMatch(nodes.librarySources.innerHTML,/Coverage details/);
  assert.equal(nodes.libraryQuery.disabled,true);
  replies.push(Error('Local index unavailable'));
  await click('refresh');
  assert.equal(nodes.libraryError.textContent,'Local index unavailable');
  assert.match(nodes.librarySources.textContent,/Sources unavailable/);
});

test('stale or mismatched source, locator, passage number or quotation is never opened',async()=>{
  for(const change of [{sha256:'different'},{passage:3},{locator:{label:'Page 12'}},{quote:'Substitute'}]){
    const {mount,replies,nodes,env,click,search}=fixture();
    await mount();await search('fact');
    replies.push({...hit,...change});
    await click('reopen');
    assert.equal(env.dialog,undefined);
    assert.equal(nodes.libraryMatches.innerHTML,'');
    assert.match(nodes.libraryError.textContent,/passage changed/);
    assert.match(nodes.librarySources.innerHTML,/File changed/);
  }
  const {mount,nodes,search}=fixture();
  await mount();await search('fact',{hits:[{...hit,id:'different'}]});
  assert.equal(nodes.libraryMatches.innerHTML,'');
  assert.match(nodes.libraryError.textContent,/source list changed/);
});

test('all file, query, project, coverage and passage data stay escaped and errors are text only',async()=>{
  const {mount,env,replies,nodes,click,search}=fixture();
  const value='"><img src=x onerror=alert(1)>&';
  const malicious={...row,name:value+'.pdf',coverage:{...row.coverage,reasons:[value],scope:value,unit:value,noText:[value]}};
  const passage={...hit,name:malicious.name,quote:value,locator:{label:value}};
  env.data.workspace.spaces[0].name=value;
  env.data.files=[{name:malicious.name}];
  await mount([malicious]);
  await search(value,{hits:[passage]});
  replies.push(passage);await click('reopen');
  for(const html of [env.screenHTML,nodes.librarySources.innerHTML,nodes.libraryMatches.innerHTML,env.dialog.html]){
    assert.doesNotMatch(html,/<img/);
    assert.match(html,/&lt;img/);
  }
  env.closePop();await click('forget');
  assert.doesNotMatch(env.dialog.html,/<img/);
  env.closePop();
  await search('test',Error(value));
  assert.equal(nodes.libraryError.textContent,value);
  assert.equal(nodes.libraryError.innerHTML,'');
});

test('forget requires explicit confirmation, retains the original and invalidates old results',async()=>{
  const {mount,calls,env,replies,nodes,click,search}=fixture();
  await mount();await search('fact');
  await click('forget');
  assert.match(env.dialog.html,/original stays in Files/);
  const stale=nodes.libraryConfirm;
  env.closePop();
  await click('forget');await stale.onclick();
  assert.equal(calls.length,2);
  replies.push({removed:true});
  await nodes.libraryConfirm.onclick();
  assert.deepEqual(calls.at(-1),{op:'forget',id:row.id});
  assert.equal(nodes.libraryMatches.innerHTML,'');
  assert.equal(nodes.libraryCount.textContent,'0 sources');
  assert.equal(env.data.files[0].name,row.name);
  assert.equal(env.liveDialog,'');
});

test('cleanup aborts outstanding requests and stale tabs or switched projects cannot publish results',async()=>{
  for(const change of ['cleanup','project','ticket']){
    const {ui,mount,env,replies,signals,nodes,click,search}=fixture();
    await mount();await search('fact');
    let finish;
    replies.push(new Promise(resolve=>{finish=resolve}));
    const pending=click('reopen');
    if(change==='cleanup'){
      ui.cleanup();
      assert.equal(signals.at(-1).aborted,true);
      assert.equal(nodes.libraryPanel.cleared,true);
    }else if(change==='project')env.data.workspace.version++;
    else env.ticket='other';
    finish(hit);
    await pending;
    assert.equal(env.dialog,undefined);
  }
});

test('sync refreshes changed inventories only and dismisses an old quote on removal',async()=>{
  const {ui,env,mount,nodes,calls,replies,click,search}=fixture();
  await mount();await search('fact');
  replies.push(hit);await click('reopen');
  await ui.sync();
  assert.equal(calls.length,3);
  env.data.files=[];
  replies.push({sources:[]});
  await ui.sync();
  assert.equal(env.liveDialog,'');
  assert.deepEqual(calls.at(-1),{op:'list'});
  assert.match(env.screenHTML,/No compatible files/);
  assert.equal(nodes.libraryMatches.innerHTML,'');
});

test('inventory refresh preserves the mounted Vault only in the same session and project',async()=>{
  const {ui,env,mount,nodes,replies}=fixture();
  await mount();
  const original=nodes.knowledgeVaultPanel;
  original.innerHTML='Pending scoped answer';
  env.data.files.push({name:'new-source.txt'});
  replies.push({sources:[row]});
  await ui.sync();
  assert.equal(nodes.knowledgeVaultPanel,original);
  assert.equal(nodes.knowledgeVaultPanel.innerHTML,'Pending scoped answer');

  env.data.workspace.version++;
  replies.push({sources:[]});
  await ui.sync();
  assert.notEqual(nodes.knowledgeVaultPanel,original);
  assert.equal(nodes.knowledgeVaultPanel.innerHTML,'');
});

test('a warm Library renders immediately and stays available if its background refresh fails',async()=>{
  const {mount,nodes,replies,ui,env}=fixture(new Map());
  await mount();
  let resolve;
  replies.push(new Promise(done=>{resolve=done}));
  const pending=ui.mount();
  assert.match(nodes.librarySources.innerHTML,/Guide.pdf/);
  assert.equal(nodes.libraryControls.disabled,false);
  resolve({sources:[{...row,name:'Updated.pdf'}]});
  await pending;
  assert.match(nodes.librarySources.innerHTML,/Updated.pdf/);
  replies.push(new Error('Offline'));
  await ui.mount();
  assert.match(nodes.librarySources.innerHTML,/Updated.pdf/);
  assert.match(nodes.libraryStatus.textContent,/Showing saved sources/);
  env.cache.clear();
  const fresh=mount();
  assert.doesNotMatch(nodes.librarySources.innerHTML,/Updated.pdf/);
  await fresh;
});


test('a timed-out Library search releases controls for a fresh read',async()=>{
  const timers=new Set();
  const f=fixture(undefined,{
    setTimeout(fn,ms){assert.equal(ms,12000);timers.add(fn);return fn},
    clearTimeout(fn){timers.delete(fn)}
  });
  await f.mount();
  let reject;
  const held=new Promise((_,fail)=>{reject=fail});
  const search=f.search('fixture',held);
  const signal=f.signals.at(-1);
  signal.addEventListener('abort',()=>reject(Error('Aborted')),{once:true});
  assert.equal(f.nodes.libraryControls.disabled,true);
  [...timers][0]();
  await search;
  assert.equal(signal.aborted,true);
  assert.equal(f.nodes.libraryControls.disabled,false);
  assert.match(f.nodes.libraryError.textContent,/timed out/);
  await f.search('fresh');
  assert.match(f.nodes.libraryMatches.innerHTML,/Results for <bdi>fresh/);
  assert.equal(timers.size,0);
});
