'use strict';

const test=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {runInNewContext}=require('node:vm');

const read=name=>readFileSync(join(__dirname,'..','web',name),'utf8');
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const app=read('app.js');

function slice(start,end){
  return app.slice(app.indexOf(start),app.indexOf(end,app.indexOf(start)));
}

const firstRevision='a'.repeat(64),secondRevision='b'.repeat(64);
function gallery({named=false,kind='images'}={}){
  const name=kind==='audio'?'Fixture.wav':'Fixture.png',project=named?'space-'+'a'.repeat(24):'owner';
  const row={name,size:1024,ts:10,...(named?{id:'a'.repeat(24)}:{mediaVersion:'original'})};
  const replacement={...row,size:4096,ts:12,mediaVersion:'replacement'};
  const calls=[],downloads=[],notices=[];
  let served=row,wait=null,blob={tag:'original'},waitForBytes=null,ui,revision=firstRevision,rejectStale=false;
  const env={
    ticket:'signed-in',liveDialog:'',
    data:{pc:true,draftScope:'scope',workspace:{project,version:0},files:[row]},
    esc:String,I:()=>'',btn:(op,label)=>'<button data-do="'+op+'">'+label+'</button>',
    imagePreview:()=>'',showPreviews(){},$:()=>null,Blob,
    popup(title,html,tag){
      if(env.liveDialog==='mediaGallery')ui.closeGallery();
      env.liveDialog=tag;env.html=html;
    },
    notify:message=>notices.push(message),
    async api(route,body){
      calls.push([route,body&&structuredClone(body)]);
      if(route==='media_gallery'){
        if(wait)await wait;
        return {project:{id:project,version:0,name:'Displayed project'},items:[{...served,kind,...(!named&&revision?{downloadRevision:revision}:{})}]};
      }
      assert.equal(route,'download');
      if(waitForBytes)await waitForBytes;
      if(rejectStale&&body.galleryRevision!==revision)throw Error('This file changed');
      return blob;
    },
    document:{createElement:tag=>({tag,click(){downloads.at(-1).name=this.download},setAttribute(){},remove(){}}),
      body:{append(){}}},
    URL:{createObjectURL(value){downloads.push({blob:value});return 'blob:fixture'}},
    downloadURLs:new Map(),setTimeout(){}
  };
  ui=runInNewContext(slice('const galleryKinds=','function filePage(')+
    slice('async function download(name','document.addEventListener(\'click\',handleActionClick);')+
    '\n({openGallery,galleryAction,closeGallery})',env);
  return {env,row,replacement,calls,downloads,notices,open:ui.openGallery,
    download:()=>ui.galleryAction('galleryDownload','0',{}),
    preview:()=>ui.galleryAction('galleryPreview','0',{parentNode:{replaceChildren(player){env.player=player}}}),
    changeRevision(value=secondRevision){revision=value},
    rejectStale(){rejectStale=true},
    replace({updateHome=true}={}){served=replacement;revision=secondRevision;blob={tag:'replacement'};if(updateHome)env.data.files=[replacement]},
    delayGallery(value){wait=value},
    delayBytes(value){waitForBytes=value}};
}

test('a gallery selection is refused when its same-name file is replaced before download',async()=>{
  for(const updateHome of [false,true]){
    const f=gallery();
    await f.open();
    assert.match(f.env.html,/1 KB/);
    f.replace({updateHome});
    await f.download();
    assert.equal(f.downloads.length,0);
    assert.ok(!f.calls.some(([route])=>route==='download'));
    assert.match(f.notices.at(-1),/Reopen the gallery/);
    f.env.data.files=[f.replacement];
    await f.open();
    assert.match(f.env.html,/4 KB/);
    await f.download();
    assert.deepEqual(f.downloads,[{name:f.row.name,blob:{tag:'replacement'}}]);
  }
});

test('a named Gallery download sends the selected ID and a late old-scope list cannot start one',async()=>{
  const f=gallery({named:true});
  await f.open();
  await f.download();
  assert.deepEqual(f.calls.at(-1),['download',{name:f.row.name,id:f.row.id}]);
  let finish;
  f.delayGallery(new Promise(resolve=>{finish=resolve}));
  const pending=f.download();
  f.env.ticket='different-session';
  f.env.data.workspace={project:'space-'+'b'.repeat(24),version:1};
  f.env.data.draftScope='second-scope';
  f.env.data.files=[{...f.row,id:'b'.repeat(24)}];
  finish();
  await pending;
  assert.equal(f.calls.filter(([route])=>route==='download').length,1);
  assert.equal(f.downloads.length,1);
});

test('a replacement reported while download bytes are pending does not start a browser save',async()=>{
  const f=gallery();
  await f.open();
  let finish;
  f.delayBytes(new Promise(resolve=>{finish=resolve}));
  const pending=f.download();
  await settle();
  assert.ok(f.calls.some(([route])=>route==='download'));
  f.replace();
  finish();
  await pending;
  assert.equal(f.downloads.length,0);
  assert.match(f.notices.at(-1),/Reopen the gallery/);
});

test('Personal Gallery sends the actual selected revision on audio preview and download',async()=>{
  const f=gallery({kind:'audio'});
  await f.open();
  await f.preview();
  assert.equal(f.env.player.tag,'audio');
  assert.equal(f.env.player.src,'blob:fixture');
  await f.download();
  const requests=f.calls.filter(([route])=>route==='download');
  assert.equal(requests.length,2);
  for(const [,body] of requests){
    assert.equal(body.name,f.row.name);
    assert.equal(body.galleryRevision,firstRevision);
  }
});

test('Personal Gallery refuses absent or changed revisions even with identical list metadata',async()=>{
  for(const revision of [null,secondRevision]){
    const f=gallery();
    if(revision===null)f.changeRevision(null);
    await f.open();
    if(revision!==null)f.changeRevision(revision);
    await f.download();
    assert.equal(f.downloads.length,0);
    assert.ok(!f.calls.some(([route])=>route==='download'));
    assert.match(f.notices.at(-1),/Reopen the gallery/);
  }
});

test('after a stale byte response neither preview nor download is installed or replayed',async()=>{
  for(const action of ['download','preview']){
    const f=gallery({kind:'audio'});
    f.rejectStale();
    await f.open();
    let finish;
    f.delayBytes(new Promise(resolve=>{finish=resolve}));
    const pending=f[action]();
    await settle();
    assert.equal(f.calls.at(-1)[1].galleryRevision,firstRevision);
    f.changeRevision();
    finish();
    await assert.rejects(pending,/file changed/);
    assert.equal(f.downloads.length,0);
    assert.equal(f.env.player,undefined);
    await f[action]();
    assert.equal(f.calls.filter(([route])=>route==='download').length,1);
    await f.open();
    await f[action]();
    assert.equal(f.calls.at(-1)[1].galleryRevision,secondRevision);
  }
});

test('Personal Gallery thumbnail uses its revision and ignores a response after the dialog changes',async()=>{
  const thumb=slice('async function preview(node)','function showPreviews()');
  for(const keepDialog of [true,false]){
    const snapshot={},requests=[],rendered=[];
    let finish;
    const pending=new Promise(resolve=>{finish=resolve});
    const node={dataset:{preview:'Fixture.png',galleryRevision:firstRevision},isConnected:true,
      replaceChildren(image){rendered.push(image.src)}};
    const env={ticket:'signed-in',data:{files:[{name:'Fixture.png',ts:1}]},
      galleryCache:snapshot,liveDialog:'mediaGallery',
      previews:new Map([['Fixture.png',{stamp:1,result:Promise.resolve('data:image/png;base64,b2xk')}]]),
      api(route,body){requests.push([route,structuredClone(body)]);return pending},
      document:{createElement:()=>({
        addEventListener(event,callback){assert.equal(event,'load');this.load=callback},
        set src(value){this.value=value;this.load()},get src(){return this.value}
      })}
    };
    const preview=runInNewContext(thumb+'\npreview',env);
    const render=preview(node);
    if(!keepDialog)env.galleryCache={};
    finish({src:'data:image/png;base64,bmV3'});
    await render;
    assert.deepEqual(requests,[['thumbnail',{name:'Fixture.png',galleryRevision:firstRevision}]]);
    assert.deepEqual(rendered,keepDialog?['data:image/png;base64,bmV3']:[]);
  }
});

test('phone Vault ignores a delayed citation after collapse, reopen, or account change',async()=>{
  for(const change of ['collapse','reopen','account','unchanged']){
    const handlers={},detail={open:true,addEventListener(key,fn){handlers[key]=fn}};
    const body={innerHTML:'',replaceChildren(){this.innerHTML=''},
      addEventListener(key,fn){handlers[key]=fn}};
    const status={textContent:''};
    const nodes={details:detail,'[data-vault-status]':status,'[data-vault-body]':body};
    const requests=[],popups=[];
    let resolve;
    const passage=new Promise(done=>{resolve=done});
    const env={ticket:'phone-one',data:{pc:false},liveDialog:'',esc:String,
      root:{isConnected:true,querySelector:key=>nodes[key]},
      async api(route,request){
        requests.push(structuredClone(request));
        if(request.op==='shared')return {projects:[{id:'project-one',name:'Example',
          facts:[{id:'fact-one',subject:'Example',status:'confirmed',kind:'fact',
                  value:'Fixture',source:'source-one'}]}]};
        assert.equal(request.op,'shared-passage');
        return passage;
      },
      popup(title,html,tag){popups.push({title,html,tag})},
      closePop(){},setTimeout(){return 1},clearTimeout(){}};
    runInNewContext(read('knowledge-vault.js')+'\nmountKnowledgeVault(root,true)',env);
    handlers.toggle();
    await settle();
    handlers.click({target:{closest:()=>({dataset:{vault:'passage',item:'0:0'}})}});
    assert.deepEqual(requests.at(-1),{op:'shared-passage',project:'project-one',id:'fact-one'});
    if(['collapse','reopen'].includes(change)){
      detail.open=false;handlers.toggle();
    }
    if(change==='reopen'){
      detail.open=true;handlers.toggle();
    }
    if(change==='account')env.ticket='phone-two';
    resolve({name:'Fixture.pdf',locator:{label:'Page 1'},quote:'Synthetic verified passage'});
    await settle();
    assert.equal(popups.length,Number(change==='unchanged'),change);
  }
});
