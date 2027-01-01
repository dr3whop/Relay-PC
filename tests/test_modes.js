// Run with node --test test_modes.js. No browser, network, or user storage is used.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const app = ['drafts.js','project-spaces.js','temporary-chat.js','connections.js','app.js'].map(file=>readFileSync(join(__dirname, '..', 'web', file), 'utf8')).join('\n');
const voiceModes = readFileSync(join(__dirname, '..', 'web', 'voice-modes.js'), 'utf8');
const dictation = readFileSync(join(__dirname, '..', 'web', 'dictation.js'), 'utf8');
const profiles = readFileSync(join(__dirname, '..', 'web', 'assistant-profiles.js'), 'utf8');
const oraModel = 'qwen4-35b-a3b-ora';
const settle = () => new Promise(resolve => setImmediate(resolve));

const index=readFileSync(join(__dirname,'..','web','index.html'),'utf8');

for(const pc of [true,false]){
  const client=pc?'desktop':'paired';
  test('Workspace transfer controls name their files and acknowledge actual download starts on '+client,async()=>{
    const name='Report & notes.txt',other='Second.txt';
    const {el,click,server,calls}=await browser(new Map(),[],false,pc,{home:{files:[
      {name,size:1024,ts:1},{name:other,size:2048,ts:2}
    ]}});
    await click('files');
    const html=el('page').innerHTML;
    assert.match(html,/aria-label="Download Report &amp; notes.txt"/);
    assert.match(html,/aria-label="Download Second.txt"/);
    assert.match(html,/aria-label="Attach Report &amp; notes.txt to chat"/);
    assert.match(index,/id="workspaceDownloadStatus" role="status" aria-atomic="true"/);
    let allow;
    server.downloadPending=new Promise(resolve=>{allow=resolve});
    const request=click('download',name);
    await settle();
    assert.match(el('workspaceDownloadStatus').textContent,/Preparing/);
    assert.equal(server.urls.length,0);
    allow();
    await request;
    assert.equal(el('workspaceDownloadStatus').textContent,'Download requested: '+name+'.');
    assert.deepEqual(calls.find(call=>call.path==='/api/download').body,{name});
    server.downloadError='File is no longer available.';
    await click('download',other);
    assert.match(el('workspaceDownloadStatus').textContent,/Could not start.*Second\.txt.*File is no longer available/);
    assert.equal(server.urls.length,1);
  });

  test('Workspace batch upload exposes progress and accurately reports partial saves on '+client,async()=>{
    const {el,click,uploads,server}=await browser(new Map(),[],false,pc);
    await click('files');
    assert.match(index,/id="workspaceUploadStatus" role="status" aria-atomic="true"/);
    let release;
    const pending=new Promise(resolve=>{release=resolve});
    const a={name:'saved.txt',type:'text/plain',size:2,pending};
    const b={name:'refused.txt',type:'text/plain',size:2,error:'The file could not be saved.'};
    const button=el('workspace-upload-trigger');
    const replacement=el('workspace-upload-replacement');
    let currentButton=button;
    el('page').querySelector=()=>currentButton;
    server.document.activeElement=button;
    server.onHome=()=>{
      button.isConnected=false;
      currentButton=replacement;
      server.document.activeElement=server.document.body;
    };
    el('pick').files=[a,b];
    const work=el('pick').onchange();
    await settle();
    assert.equal(el('workspaceUploadStatus').textContent,'Uploading 1 of 2…');
    assert.equal(uploads.length,1);
    release();
    await work;
    assert.equal(uploads.length,2);
    assert.match(el('workspaceUploadStatus').textContent,/1 of 2 files saved.*The file could not be saved/);
    assert.equal(server.focus,'workspace-upload-replacement');
    await click('new');
    assert.equal(el('workspaceUploadStatus').textContent,'');
  });
}

test('Attachment picker is a named toggle and keeps its button when selecting or clearing a file',async()=>{
  const name='Notes & figures.txt';
  const {el,click,server}=await browser(new Map(),[],false,false,{home:{files:[{name,size:20,ts:1}]}});
  await click('new');
  await click('attach');
  const dialog=el('dialogbody'),html=dialog.innerHTML;
  assert.match(html,/aria-label="Attach Notes &amp; figures.txt to chat" aria-pressed="false"/);
  const button=el('attachment-toggle');
  server.document.activeElement=button;
  button.dataset={do:'use',id:name};
  await click('use',name,button);
  assert.equal(button['aria-pressed'],'true');
  assert.equal(dialog.innerHTML,html);
  assert.equal(server.document.activeElement,button);
  await click('use',name,button);
  assert.equal(button['aria-pressed'],'false');
  assert.equal(dialog.innerHTML,html);
});

test('The attachment dialog reports progress and partial success without clearing the failed batch',async()=>{
  const {el,click}=await browser(new Map(),[],false,false);
  await click('new');
  await click('attach');
  assert.match(el('dialogbody').innerHTML,/id="attachProgress" class="small" role="status" aria-atomic="true"/);
  let allow;
  const pending=new Promise(resolve=>{allow=resolve});
  el('pick').files=[
    {name:'attached.txt',type:'text/plain',size:1,pending},
    {name:'rejected.txt',type:'text/plain',size:1,error:'Unsupported attachment.'}
  ];
  const work=el('pick').onchange();
  await settle();
  assert.equal(el('attachProgress').textContent,'Uploading 1 of 2…');
  allow();
  await work;
  assert.equal(el('dialog').open,true);
  assert.match(el('msg').textContent,/1 of 2 files attached.*Unsupported attachment/);
  assert.match(el('chips').innerHTML,/attached\.txt/);
  assert.doesNotMatch(el('chips').innerHTML,/rejected\.txt/);
});

test('PC header shows live telemetry, opens diagnostics, and clears unavailable readings',async()=>{
  const {el,click,server,poll,calls}=await browser(new Map(),[],false,true,
    {telemetry:true,models:{models:[oraModel],loaded_models:[oraModel]},home:{...projectHome('owner'),sourceImprovements:true}});
  assert.equal(el('telemetry').hidden,false);
  assert.equal(el('telemetryVram').textContent,'VRAM 6.2 / 16 GB');
  assert.equal(el('telemetryModel').textContent,oraModel);
  assert.equal(el('telemetryWorker').textContent,'Improving');
  assert.match(el('telemetry')['aria-label'],/PC status.*Loaded in LM Studio: qwen4-35b-a3b-ora.*worker active/);
  assert.deepEqual(calls.filter(({path})=>['/api/gpu','/api/improvements'].includes(path)),[
    {path:'/api/gpu',body:{op:'status'}},{path:'/api/improvements',body:{op:'status'}}
  ]);
  await click('diagnose');
  assert.match(el('dialogbody').innerHTML,/PC status.*Memory/s);
  await click('close');
  assert.ok(calls.some(({path,body})=>path==='/api/models'&&body.residency===true));
  server.models={models:[oraModel],loaded_models:[]};
  server.clock+=9000;
  await poll().run();await settle();
  assert.equal(el('telemetryModel').textContent,'No model loaded');
  server.models={models:[oraModel],loaded_models:null};
  server.clock+=9000;
  await poll().run();await settle();
  assert.match(el('telemetry')['aria-label'],/LM Studio status unavailable/);
  server.telemetryOffline=true;
  server.modelError='LM Studio is offline';
  server.clock+=9000;
  await poll().run();await settle();
  assert.equal(el('telemetryVram').textContent,'VRAM —');
  assert.equal(el('telemetryModel').textContent,'LM Studio offline');
  assert.equal(el('telemetryWorker').hidden,true);
  const paired=await browser(new Map(),[],false,false,{telemetry:true});
  assert.equal(paired.el('telemetry').hidden,true);
  assert.ok(paired.calls.every(({path})=>!['/api/gpu','/api/improvements'].includes(path)));
});

test('Ctrl+K searches primary actions and / still searches composer quick tools',async()=>{
  const {el,events,server}=await browser();
  const settings={textContent:'Settings'},workspace={textContent:'Workspace'};
  el('commandResults').querySelectorAll=()=>[settings,workspace];
  let keys=0;
  events.windowkeydown({key:'k',ctrlKey:true,preventDefault(){keys++}});
  assert.equal(keys,1);
  assert.equal(el('dialog').open,true);
  assert.equal(server.focus,'commandSearch');
  el('commandSearch').value='Work';
  el('commandSearch').oninput();
  assert.equal(settings.hidden,true);
  assert.equal(workspace.hidden,false);
});

test('Slash searches visible quick tools and Escape returns focus to the drawer',async()=>{
  const {el,server,events}=await browser(new Map(),[],false,true,{home:{...projectHome('owner'),autoRoute:true}});
  const pdf={textContent:'PDF to Markdown'}, health={textContent:'System Watchdog'};
  el('quickTools').querySelectorAll=()=>[pdf,health];
  el('toolDrawer').querySelector=()=>el('toolSummary');
  let keys=0;
  events.windowkeydown({key:'/',preventDefault(){keys++}});
  assert.equal(keys,1);
  assert.equal(el('toolDrawer').open,true);
  assert.equal(server.focus,'quickSearch');
  el('quickSearch').value='dog';
  el('quickSearch').oninput();
  assert.equal(pdf.hidden,true);
  assert.equal(health.hidden,false);
  assert.equal(el('quickEmpty').hidden,true);
  events.windowkeydown({key:'Escape',preventDefault(){keys++}});
  assert.equal(keys,2);
  assert.equal(el('toolDrawer').open,false);
  assert.equal(server.focus,'toolSummary');
});

test('A local file dropped outside the composer uses the existing attachment pipeline',async()=>{
  const {el,uploads,events}=await browser();
  const file={name:'fixture.txt',type:'text/plain',size:20};
  let accepted=false;
  await events.drop({target:null,dataTransfer:{types:['Files'],items:[{kind:'file',getAsFile:()=>file}]},
    preventDefault(){accepted=true}});
  assert.equal(accepted,true);
  assert.equal(uploads[0].file,file);
  assert.match(el('chips').innerHTML,/fixture\.txt/);
});

test('Only an eligible text reply can regenerate, with its exact prompt in a new chat',async()=>{
  const {el,click,server,sent}=await browser();
  server.job={id:'sample',canReview:true,model:'test',prompt:'Read this plain question',answer:'Sample reply'};
  await click('chat','one');
  assert.match(el('page').innerHTML,/data-do="regenerate"/);
  await click('regenerate','sample');
  assert.deepEqual(sent.map(body=>[body.mode,body.prompt,body.topic,body.autoRoute]),
                   [['chat','Read this plain question','',undefined]]);
  server.job={...server.job,output:'sample.xlsx'};
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/data-do="regenerate"/);
  assert.match(el('page').innerHTML,/Excel workbook.*Download Excel workbook/s);
});

test('Jump to latest only appears when the chat is scrolled away from the end',async()=>{
  const {el,click,server}=await browser();
  await click('chat','one');
  Object.assign(el('page'),{scrollTop:200,scrollHeight:1800,clientHeight:800});
  el('dock').offsetHeight=105;
  el('page').onscroll();
  assert.equal(el('jumpLatest').hidden,false);
  assert.equal(el('jumpLatest').style['--jump-bottom'],'117px');
  const jump=el('jumpLatest'),end=el('chatEndFocus');
  end.hidden=true;
  server.document.activeElement=el('prompt');
  jump.onclick({currentTarget:jump});
  assert.equal(el('page').scrollTop,1800);
  assert.equal(el('jumpLatest').hidden,true);
  assert.equal(end.hidden,true);
  assert.notEqual(server.focus,'chatEndFocus');

  el('page').scrollTop=200;
  el('page').onscroll();
  server.document.activeElement=jump;
  jump.onclick({currentTarget:jump});
  assert.equal(el('page').scrollTop,1800);
  assert.equal(jump.hidden,true);
  assert.equal(end.hidden,false);
  assert.equal(server.focus,'chatEndFocus');
  end.onblur({currentTarget:end});
  assert.equal(end.hidden,true);
});

test('Settings tabs switch by click or keyboard and preserve inactive controls',async()=>{
  const {el,click,server}=await browser();
  await click('settings');
  const html=el('dialogbody').innerHTML;
  for(const id of ['models','voice','system','privacy']){
    assert.match(html,new RegExp('role="tab" id="settingsTab-'+id+'" aria-controls="settingsPanel-'+id+'"'));
    assert.match(html,new RegExp('id="settingsPanel-'+id+'" role="tabpanel" aria-labelledby="settingsTab-'+id+'"'));
  }
  const tab=id=>el('settingsTab-'+id),panel=id=>el('settingsPanel-'+id);
  tab('voice').onclick();
  assert.equal(panel('models').hidden,true);
  assert.equal(panel('voice').hidden,false);
  assert.equal(tab('voice')['aria-selected'],'true');
  assert.equal(tab('voice').tabIndex,0);
  assert.equal(server.focus,'settingsTab-voice');
  let prevented=false;
  tab('voice').onkeydown({key:'End',preventDefault(){prevented=true}});
  assert.equal(prevented,true);
  assert.equal(panel('voice').hidden,true);
  assert.equal(panel('privacy').hidden,false);
  assert.equal(tab('voice').tabIndex,-1);
  assert.equal(el('dialogbody').innerHTML,html);
});

// Run Relay's real recorder controls and PCM conversion against a synthetic two-sample stream.
function fakeAudio(server) {
  class MediaRecorder {
    start(){ this.state='recording' }
    stop(){
      this.state='inactive';
      this.ondataavailable({data:new Blob(['sample'])});
      queueMicrotask(()=>this.onstop());
    }
  }
  class OfflineAudioContext {
    async decodeAudioData(){
      return {length:2,numberOfChannels:1,getChannelData:()=>[0.5,-0.5]};
    }
  }
  // Run the real worklet in its own global with synthetic microphone frames.
  class AudioContext {
    sampleRate=48000;
    audioWorklet={addModule:async url=>{
      assert.equal(url,'/dictation.js');
      server.audioSeconds=0;
      vm.runInNewContext(dictation,{sampleRate:this.sampleRate,get currentTime(){return server.audioSeconds},
        AudioWorkletProcessor:class {port={}},
        registerProcessor:(name,Processor)=>this.Processor=Processor});
    }};
    createMediaStreamSource(){
      return {connect:()=>{server.connected=true},disconnect:()=>{server.connected=false}};
    }
    async resume(){server.closed=false}
    async close(){server.closed=true}
  }
  class AudioWorkletNode {
    constructor({Processor,sampleRate},name,options){
      assert.equal(name,'relay-game-voice');
      assert.equal(options.numberOfOutputs,0);
      const processor=new Processor(options);
      this.port={postMessage:data=>processor.port.onmessage({data}),close(){}};
      processor.port.postMessage=data=>this.port.onmessage({data});
      server.sound=(level,seconds)=>{
        const channel=new Float32Array(128).fill(level);
        for(let i=0;server.connected&&i<seconds*sampleRate;i+=channel.length){
          processor.process([[channel]]);
          server.audioSeconds+=channel.length/sampleRate;
        }
      };
      server.say=async text=>{
        server.transcript=text;
        server.sound(0.2,0.24);
        server.sound(0,options.processorOptions.standalone?5.1:0.5);
        await settle();
      };
    }
  }
  const navigator={mediaDevices:{async getUserMedia(){
    if(server.denyMic)throw Object.assign(Error('Blocked'),{name:'NotAllowedError'});
    if(server.permission)await server.permission;
    const track={stopped:false,stop(){this.stopped=true},addEventListener(event,fn){this[event]=fn}};
    server.track=track;
    return {getTracks:()=>[track]};
  }}};
  const onHide=[];
  server.pagehide=()=>onHide.forEach(fn=>fn());
  return {navigator,MediaRecorder,OfflineAudioContext,Blob,Event,performance,
    window:server.window={MediaRecorder,OfflineAudioContext,AudioContext,AudioWorkletNode,
      innerWidth:900,innerHeight:780,documentPictureInPicture:server.pip,
      addEventListener(name,fn){if(name==='pagehide')onHide.push(fn);if(name==='keydown')server.key=fn;if(name==='resize')server.fit=fn},
      removeEventListener(name,fn){if(name==='resize'&&server.fit===fn)server.fit=null}},setInterval(){},clearInterval(){}};
}

async function browser(storage = new Map(), workflows = ['scene.json'], withDictation = false, pc = true, launch={}) {
  const elements = {}, events = {}, sent = [], pending = [];
  const uploads = [], targets = [], thumbs = [], voice = { cancel(){}, active:false };
  const timers = new Map(), calls = [], server = {traffic:[],reloads:0,urls:[],revoked:[],pip:launch.pip,clock:Date.now()};
  function el(id) {
    return elements[id] ??= {
      id, isConnected:true, selectionStart:0, selectionEnd:0, maxLength:id==='steerText'?2000:12000,
      style:id==='jumpLatest'?{setProperty(name,value){this[name]=value}}:{},open:false,remove(){this.isConnected=false},
      dataset:{},closest(selector){return selector==='.voice-picker'?el('voicePicker'):null},
      setPointerCapture(value){this.pointer=value},
      matches(selector){return selector===':focus-within'&&this.focusWithin},
      lastElementChild:{offsetTop:60},
      getBoundingClientRect(){return {left:parseInt(this.style.left??'420'),top:parseInt(this.style.top??'76'),width:372,height:440}},
      before(node){node.beforeId=this.id},
      setSelectionRange(start,end,direction){Object.assign(this,{selectionStart:start,selectionEnd:end,selectionDirection:direction})},
      setRangeText(text, start, end){this.value=this.value.slice(0,start)+text+this.value.slice(end)},
      dispatchEvent(event){this.lastEvent=event.type},
      value: '', textContent: '', innerHTML: '', classList: { add(){}, toggle(){}, remove(){} },
      appendChild(){}, replaceWith(){}, focus(){server.focus=id}, insertAdjacentHTML(where,html){ this.innerHTML+=html }, replaceChildren(){ this.innerHTML = '' },
      contains(node){return !!node},
      querySelectorAll(selector){
        if(id!=='spaceForm')return [];
        return ['spaceSelect','spaceNew','spaceCreate'].filter(action=>
          selector.includes(action)&&el('dialogbody').innerHTML.includes('data-do="'+action+'"'))
          .map(action=>el('space-control-'+action));
      },
      setAttribute(key,value){this[key]=value},
      addEventListener(name, fn){ this['on'+name] = fn },
      showModal(){ this.open = true },
      close(){ this.open = false; pending.push(this.onclose) }
    };
  }
  const home = { pc, items: [], topics: [], files: [], notes: [], model: 'test',...launch.home,
    workflows: workflows.map(name => ({ name })) };
  async function fetch(path, options) {
    let body;
    server.traffic.push({path,headers:{...options.headers},signal:options.signal,keepalive:options.keepalive});
    if(typeof options.body==='string')calls.push({path,body:JSON.parse(options.body)});
    if (path === '/api/home' && launch.expired && options.headers.Authorization==='Bearer fake')
      return {ok:false,status:401,json:async()=>({error:'Please unlock Relay.'})};
    if (path === '/api/home' && server.homeError)return {ok:false,json:async()=>({error:server.homeError})};
    if (path === '/api/login') body = {token:'new-login'};
    else if (path === '/api/home') {server.onHome?.();body = home;}
    else if(path==='/api/connections'){
      body=JSON.parse(options.body).op==='list'?
        {snapshots:[],folders:[{id:'git',full:false,write:true,path:'C:\\Example'}]}:
        {id:'git',target:'Example',branch:'main',commit:'a'.repeat(40),refs:[],last_access:100};
    }
    else if(path==='/api/repository')body={id:'job',topic:'one'};
    else if (path === '/api/logout') body={};
    else if (path === '/api/spaces') body=home.workspace=server.nextWorkspace;
    else if (path === '/api/temporary_chat') {
      const {project,version}=JSON.parse(options.body);
      body={project,version,answer:await server.temporaryReply,model:'test',elapsedMs:200};
    }
    else if (path === '/api/remove_file') {
      const {name,id}=JSON.parse(options.body);
      home.files=home.files.filter(f=>f.name!==name||f.id!==id);
      body={};
    }
    else if (path === '/api/delete_media') {
      const {name,version}=JSON.parse(options.body);
      await server.mediaPending;
      if(server.mediaError)return {ok:false,json:async()=>({error:server.mediaError})};
      if(!home.files.some(f=>f.name===name&&f.mediaVersion===version))
        return {ok:false,json:async()=>({error:'File changed or missing.'})};
      home.files=home.files.filter(f=>f.name!==name);
      body={};
    }
    else if (path === '/api/download') {
      if(server.downloadPending)await server.downloadPending;
      if(server.downloadError)return {ok:false,json:async()=>({error:server.downloadError})};
      return {ok:true,blob:async()=>({})};
    }
    else if (path === '/api/desktop_windows') body={windows:await server.windows||[],liveEntire:server.liveEntire};
    else if (path === '/api/learning') body=await server.practice;
    else if (path === '/api/desktop_access') {
      server.desktopAccess=JSON.parse(options.body).op==='remember'?{...entirePermit,remembered:true}:null;
      body={};
    }
    else if (path === '/api/transcribe') {
      calls.push({path,pcm:Array.from(new Int16Array(options.body)),signal:options.signal});
      body={text:await server.transcript};
    }
    else if(path==='/api/live_game'){
      const {command}=JSON.parse(options.body);
      body={message:'Handled '+command,paused:command==='pause'};
    }
    else if(path==='/api/talk_start')body=await server.session||{id:'voice'};
    else if(path==='/api/talk_status')body=await server.status||{active:true,state:'listening'};
    else if(path==='/api/talk_end')body={};
    else if(path==='/api/talk_turn')body=await server.answer||{message:'This is a reply.'};
    else if(path==='/api/voice_settings'){
      if(server.voiceError)return {ok:false,json:async()=>({error:server.voiceError})};
      await server.savingVoice;
      body=home.voiceSettings={...home.voiceSettings,...JSON.parse(options.body)};
    }
    else if(path==='/api/talk_result')body=await server.result||{message:'Finished the desktop task.'};
    else if(path==='/api/talk_access')body=await server.access||{desktop:JSON.parse(options.body).desktop};
    else if(path==='/api/desktop_talk')body=await server.reply||{message:'Checking the active window.'};
    else if(path==='/api/desktop_resume'){
      delete server.progress.desktopPaused;
      body={};
    }
    else if (path === '/api/format_dictation') {
      server.formatRequest=options;
      if(server.formatError)return {ok:false,json:async()=>({error:server.formatError})};
      body={text:await server.formatted};
    }
    else if (path === '/api/models' && server.modelError) return {ok:false,json:async()=>({error:server.modelError})};
    else if (path === '/api/models') body = server.models||launch.models||{ models: ['test'], vision_models:['local-vision'] };
    else if (launch.telemetry&&path==='/api/pc_status') body={Memory:'Available'};
    else if (launch.telemetry&&path==='/api/gpu'){
      if(server.telemetryOffline)throw TypeError('fetch failed');
      body={metrics:{'NVIDIA graphics':'Name, free VRAM, total VRAM, GPU load\nGPU, 10035 MiB, 16384 MiB, 38 %'}};
    }
    else if (launch.telemetry&&path==='/api/improvements'){
      if(server.telemetryOffline)throw TypeError('fetch failed');
      body={state:'generating',automatic:true};
    }
    else if (path === '/api/display_name') {
      body={displayName:home.displayName=JSON.parse(options.body).value.trim()};
    }
    else if (path === '/api/restore_model') {
      const {role}=JSON.parse(options.body);
      home[role]=server.models.previous[role];
      delete server.models.previous[role];
      body={restored:home[role]};
    }
    else if (path === '/api/configure') {
      Object.assign(home, JSON.parse(options.body));
      body = {};
    } else if (path === '/api/progress') {
      if(server.progressError)return {ok:false,status:503,json:async()=>({error:server.progressError})};
      body=await server.progress;
    }
    else if (path === '/api/action') {
      const action=JSON.parse(options.body).action;
      if(server.repositoryAction||server.taskAction){
        const result=await (server.repositoryAction||server.taskAction)(action);
        if(result?.error)return {ok:false,status:400,json:async()=>result};
        return {ok:true,json:async()=>result||{}};
      }
      if(action==='cancel'&&server.desktopAccess){
        server.desktopAccess=null;
        server.job.state='cancelled';
      }
      body={};
    }
    else if (path === '/api/steer') body = {};
    else if (path === '/api/drop_image') {
      if(server.imageError)return {ok:false,json:async()=>({error:server.imageError})};
      body=await server.webImage||{name:'dropped.webp'};
    }
    else if (path.startsWith('/api/upload?name=')) {
      const name = decodeURIComponent(path.split('=')[1]);
      uploads.push({ name, file:options.body, signal:options.signal });
      if (options.body.pending) await options.body.pending;
      if (options.body.error) return { ok:false, json:async()=>({error:options.body.error}) };
      body = { name };
    } else if (path === '/api/thumbnail') {
      thumbs.push(JSON.parse(options.body).name);
      body = { src:'data:image/png;base64,AA==' };
    }
    else if (path === '/api/submit') {
      sent.push(JSON.parse(options.body));
      if(server.submitError)return {ok:false,json:async()=>({error:server.submitError})};
      body = await server.submissions?.shift()||{ topic: 'one',id:server.job?.id };
    } else if (path === '/api/thread') {
      if(server.threadError)return {ok:false,status:400,json:async()=>({error:server.threadError})};
      body = { desktopAccess:server.desktopAccess, messages: server.messages||[{ mode:'chat', state:'done', events:[], files:sent.at(-1)?.files||[], created:1000, prompt:'test', ...server.job }] };
    } else throw Error(path);
    return { ok: true, json: async () => structuredClone(body) };
  }
  storage.set('relay.device', 'fake');
  const scripts=[...(withDictation?[voiceModes,dictation]:[]),...(home.assistantProfile?[profiles]:[]),app];
  const audio=withDictation?fakeAudio(server):{setupDictation:()=>voice};
  vm.runInNewContext(scripts.join('\n'), {
    document: server.document={
      getElementById: el, addEventListener(name, fn){ events[name] = fn },
      querySelector(selector){return launch.telemetry&&selector==='#telemetry'?el('telemetry'):null},
      createElement: tag => tag==='section'?el('talkWidget'):tag==='template'?{
        content:{querySelector(selector){
          assert.equal(selector,'img');
          return {getAttribute(key){assert.equal(key,'src');return server.imageSrc}};
        }}
      }:{addEventListener(){},click(){},remove(){}},
      body:{append(node){node.isConnected=true}},
      documentElement:{className:'',dataset:{}},
      querySelectorAll(selector) {
        if(selector!=='[data-preview]')return [];
        return Array.from(el('chips').innerHTML.matchAll(/data-preview="([^"]+)"/g),
          ([,preview])=>({isConnected:true,dataset:{preview}}));
      }
    },
    localStorage: { getItem: k => storage.get(k) ?? null, setItem: (k,v) => storage.set(k,v), removeItem: k => storage.delete(k),
      get length(){return storage.size},key:i=>[...storage.keys()][i]??null },
    ...(launch.sessionStore?{sessionStorage:{
      getItem:key=>launch.sessionStore.get(key),
      setItem:(key,value)=>launch.sessionStore.set(key,value),
      removeItem:key=>launch.sessionStore.delete(key),
    }}:{}),
    location: { href:'http://127.0.0.1:8765/',hash:launch.hash||'', hostname:'127.0.0.1',reload(){server.reloads++} }, history:{replaceState(){}}, matchMedia:query=>query==='(max-width:900px)'?(server.viewport={matches:true,addEventListener(k,fn){this.changed=fn}}):{matches:true},
    window:{addEventListener(name,fn){events['window'+name]=fn}},
    addEventListener(name,fn){events['window'+name]=fn},
    URL:class extends URL{
      static createObjectURL(){const url='blob:'+server.urls.length;server.urls.push(url);return url}
      static revokeObjectURL(url){server.revoked.push(url)}
    },
    fetch, URLSearchParams, AbortController, Event, Blob, atob, crypto:require('node:crypto').webcrypto,
    ...(launch.telemetry?{Date:class extends Date{static now(){return server.clock}}}:{}),
    confirm(message){(server.confirmations??=[]).push(message);return !!server.confirm?.()},
    setTimeout(fn, ms){ timers.set(fn,ms);return fn }, clearTimeout(fn){timers.delete(fn)},
    glyphs: { Check: '<check/>' },
    ...audio,
    navigator:{...audio.navigator,clipboard:launch.clipboard},
    ...(launch.preview?{setupVoicePreview:()=>launch.preview}:{}),
    ...(launch.learning?{setupLearning:launch.learning}:{}),
    setupLinks: () => ({ reset(){}, restore(){}, ids:()=>[], chips:()=>'', badges:()=>'' }),
    setupAccess: () => ({ reset(){ targets.length=0 }, restore(){}, request:()=>({targets,...launch.picker}), chips:()=>'',
      hasGrant:!!launch.hasGrant,auto:!!launch.auto })
  });
  await new Promise(resolve => setImmediate(resolve)); // Finish the initial unlock and home request.
  async function click(action, id = '', button={dataset:{do:action,id},isConnected:true,closest:()=>null}) {
    await events.click({ target: { closest: () => button } });
    while (pending.length) pending.shift()(); // The dialog close event fires after the click.
  }
  async function check(mode) {
    await click('modes');
    const html = el('dialogbody').innerHTML;
    assert.ok(html.includes('data-id="'+mode+'" aria-pressed="true"'));
    assert.equal(html.split('<check/>').length, 2);
    await click('close');
  }
  async function paste(clipboardData) {
    let prevented=false;
    await events.paste({clipboardData,preventDefault(){prevented=true}});
    return prevented;
  }
  function poll(){
    const entry=[...timers].find(([fn])=>fn.name==='pulse');
    assert.ok(entry,'expected scheduled progress check');
    return { delay:entry[1], run(){timers.delete(entry[0]);return entry[0]()} };
  }
  return { el, click, check, sent, home, uploads, thumbs, voice, targets, paste, server, calls, poll, events, timers };
}

const repoReview=()=>({
  mode:'code',id:'repo-job',state:'review',answer:'Passed tests',
  plan:{kind:'repository',operation:'Edit',path:'invoice.py',test:'test_invoice.py',
        diff:'+return total',content:'return total'}
});
const repositoryActionCalls=calls=>calls.filter(c=>c.path==='/api/action').map(c=>c.body.action);

test('Repository decisions are mutually exclusive across a rerender',async()=>{
  for(const [first,second,result] of [
    ['repositoryApprove','repositoryDecline','done'],
    ['repositoryDecline','repositoryApprove','cancelled'],
  ]){
    const {el,click,server,calls}=await browser(new Map(),[],false,true,
      {home:{...projectHome('owner'),repositoryCoding:true}});
    server.job=repoReview();
    await click('chat','one');
    let complete;
    const held=new Promise(resolve=>{complete=resolve});
    server.repositoryAction=async()=>{
      await held;
      server.job={mode:'code',id:'repo-job',state:result};
    };
    const pending=click(first,'repo-job');
    try{
      assert.match(el('page').innerHTML,/<fieldset[^>]* disabled>/);
      await click('chat','other');
      await click('chat','one');
      assert.match(el('page').innerHTML,/<fieldset[^>]* disabled>/);
      await click(second,'repo-job');
      assert.deepEqual(repositoryActionCalls(calls),[first==='repositoryApprove'?'approve':'decline']);
    }finally{complete();await pending}
  }
});

test('Rejected repository save refetches the job and clears stale review actions',async()=>{
  const {el,click,server,calls}=await browser(new Map(),[],false,true,
    {home:{...projectHome('owner'),repositoryCoding:true}});
  server.job=repoReview();
  await click('chat','one');
  server.repositoryAction=()=>{
    server.job={mode:'code',id:'repo-job',state:'failed',error:'Check the working file and Backups.'};
    return {error:'Unable to confirm save.'};
  };
  const start=calls.length;
  await click('repositoryApprove','repo-job');
  assert.deepEqual(calls.slice(start).map(c=>c.path),['/api/action','/api/thread']);
  assert.doesNotMatch(el('page').innerHTML,/data-do="repositoryApprove"|data-do="repositoryDecline"|data-do="retry"/);
  assert.match(el('page').innerHTML,/Check the working file and Backups/);
  assert.match(el('repositoryJobStatus').textContent,/Code task failed.*Backups/);
});

test('Uncertain repository writes cannot be resubmitted in the same tab',async()=>{
  const sessionStore=new Map(), launch={sessionStore,home:{...projectHome('owner'),repositoryCoding:true}};
  const first=await browser(new Map(),[],false,true,launch);
  first.server.job=repoReview();
  await first.click('chat','one');
  first.server.repositoryAction=()=>{
    first.server.threadError='Readback unavailable.';
    throw TypeError('Response lost.');
  };
  await first.click('repositoryApprove','repo-job');
  assert.match(first.el('page').innerHTML,/Check task status/);
  assert.doesNotMatch(first.el('page').innerHTML,/data-do="repositoryApprove"|data-do="repositoryDecline"/);
  await first.click('repositoryApprove','repo-job');
  await first.click('repositoryDecline','repo-job');
  assert.deepEqual(repositoryActionCalls(first.calls),['approve']);

  const reloaded=await browser(new Map(),[],false,true,launch);
  reloaded.server.job=repoReview();
  await reloaded.click('chat','one');
  await reloaded.click('repositoryReviewStatus','repo-job');
  assert.match(reloaded.el('page').innerHTML,/Check task status/);
  assert.deepEqual(repositoryActionCalls(reloaded.calls),[]);
  reloaded.server.job={mode:'code',id:'repo-job',state:'cancelled'};
  await reloaded.click('repositoryReviewStatus','repo-job');
  assert.doesNotMatch(reloaded.el('page').innerHTML,/Check task status|data-do="repositoryApprove"/);
  assert.equal(reloaded.el('repositoryJobStatus').textContent,'Code task stopped.');
  assert.equal(sessionStore.size,0);
});

test('Repository terminal transitions use the persistent status without repeating on refresh',async()=>{
  const {el,click,server,home,poll}=await browser(new Map(),[],false,true,
    {home:{...projectHome('owner'),repositoryCoding:true}});
  const html=readFileSync(join(__dirname,'..','web','index.html'),'utf8');
  assert.match(html,/id="repositoryJobStatus"[^>]*role="status"[^>]*aria-atomic="true"/);
  const status=el('repositoryJobStatus'), announcements=[];
  let spoken='';
  Object.defineProperty(status,'textContent',{
    get:()=>spoken,set:value=>{spoken=value;announcements.push(value)},
  });
  server.job={mode:'code',id:'repo-job',state:'running'};
  await click('chat','one');
  server.job={mode:'code',id:'repo-job',state:'failed',error:'Test suite failed.'};
  server.progress={id:'repo-job',topic:'one',state:'failed'};
  await poll().run();
  assert.deepEqual(announcements,['Code task failed. Test suite failed.']);
  home.items=[{id:'repo-job',topic:'one',state:'failed',mode:'code',modified:2}];
  await poll().run();
  assert.deepEqual(announcements,['Code task failed. Test suite failed.']);
});


const failedTask=()=>({id:'failed-task',topic:'one',mode:'chat',state:'failed',
  due:0,modified:1,prompt:'Retry synthetic task',error:'Synthetic task failure'});
const runningTask=()=>({id:'running-task',topic:'one',mode:'chat',state:'running',
  due:0,modified:1,prompt:'Stop synthetic task',events:[]});
const taskPosts=(calls,action)=>calls.filter(c=>c.path==='/api/action'&&c.body.action===action);

test('a rerender cannot submit the same Retry while its request is pending',async()=>{
  const {el,click,calls,server}=await browser();
  server.job=failedTask();
  await click('chat','one');
  let release;
  server.taskAction=()=>new Promise(resolve=>{release=resolve});
  const retry=click('retry','failed-task');
  try{
    await click('tasks');
    await click('chat','one');
    assert.match(el('page').innerHTML,/Requesting retry/);
    assert.doesNotMatch(el('page').innerHTML,/data-do="retry"/);
    await click('retry','failed-task');
    assert.equal(taskPosts(calls,'retry').length,1);
  }finally{release({topic:'retry-chat'});await retry}
  assert.equal(taskPosts(calls,'retry').length,1);
});

test('an uncertain Retry refetches without replaying across a same-tab reload',async()=>{
  const launch={sessionStore:new Map(),home:{...projectHome('owner')}};
  const first=await browser(new Map(),[],false,true,launch);
  first.server.job=failedTask();
  await first.click('chat','one');
  first.server.taskAction=()=>{
    first.home.items=[{id:'possible-retry',topic:'retry-chat',state:'queued',mode:'chat',due:0}];
    throw TypeError('Lost acknowledgement');
  };
  const start=first.calls.length;
  await first.click('retry','failed-task');
  assert.deepEqual(first.calls.slice(start).map(c=>c.path),['/api/action','/api/home','/api/thread']);
  assert.match(first.el('page').innerHTML,/Retry unconfirmed/);
  assert.doesNotMatch(first.el('page').innerHTML,/data-do="retry"/);
  const next=await browser(new Map(),[],false,true,launch);
  next.server.job=failedTask();
  await next.click('chat','one');
  await next.click('checkTaskStatus','failed-task');
  await next.click('retry','failed-task');
  assert.match(next.el('page').innerHTML,/Retry unconfirmed/);
  assert.equal(taskPosts(next.calls,'retry').length,0);
  assert.equal(taskPosts(first.calls,'retry').length,1);
});

test('a late Retry receipt preserves drafts in the same chat and after navigation',async()=>{
  for(const navigate of [false,true]){
    const {el,click,calls,server}=await browser(new Map(),[],false,true,{home:{...projectHome('owner')}});
    server.job=failedTask();
    await click('chat','one');
    let release;
    server.taskAction=()=>new Promise(resolve=>{release=resolve});
    const retry=click('retry','failed-task');
    try{
      if(navigate)await click('new');
      el('prompt').value='An unrelated draft';
      el('prompt').oninput();
    }finally{release({topic:'retry-chat'});await retry}
    assert.equal(el('prompt').value,'An unrelated draft');
    assert.ok(!calls.some(c=>c.path==='/api/thread'&&c.body.topic==='retry-chat'));
  }
});

test('an acknowledged Stop stays unavailable when readback fails',async()=>{
  const {el,click,calls,server,home,poll}=await browser();
  server.job=runningTask();
  home.items=[server.job];
  await click('chat','one');
  server.taskAction=()=>{
    server.job={...server.job,state:'cancelled',modified:2};
    home.items=[server.job];
    server.homeError='Readback unavailable';
    return {};
  };
  await click('cancel','running-task');
  assert.match(el('page').innerHTML,/Stop accepted\. Checking task status/);
  assert.doesNotMatch(el('page').innerHTML,/data-do="cancel"/);
  assert.doesNotMatch(el('talkWidget').innerHTML,/data-do="cancel"/);
  await click('cancel','running-task');
  assert.equal(taskPosts(calls,'cancel').length,1);
  delete server.homeError;
  server.progress=server.job;
  await poll().run();
  assert.match(el('page').innerHTML,/<span class="state cancelled">Stopped<\/span>/);
  assert.equal(el('compose').hidden,false);
});

test('an authoritative Home transition reconciles Chat without the Progress endpoint',async()=>{
  const {el,click,calls,server,home,poll}=await browser(new Map(),[],false,true,
    {telemetry:true,home:{...projectHome('owner')}});
  server.job=runningTask();
  home.items=[server.job];
  await click('chat','one');
  server.job={...server.job,state:'done',answer:'The task finished.',modified:2};
  home.items=[server.job];
  server.progressError='Progress unavailable';
  server.threadError='Thread temporarily unavailable';
  server.clock+=7000;
  const start=calls.length;
  await poll().run();
  assert.ok(calls.slice(start).some(c=>c.path==='/api/home'));
  assert.ok(calls.slice(start).some(c=>c.path==='/api/thread'));
  assert.ok(!calls.slice(start).some(c=>c.path==='/api/progress'));
  assert.match(el('page').innerHTML,/Task status changed\. Refreshing details/);
  assert.doesNotMatch(el('page').innerHTML,/data-do="cancel"/);
  delete server.threadError;
  await poll().run();
  assert.match(el('page').innerHTML,/The task finished/);
  assert.equal(el('compose').hidden,false);
});

test('the open Activity count refreshes in place with navigation',async()=>{
  const task=runningTask();
  const {el,click,home,poll}=await browser(new Map(),[],false,true,
    {home:{...projectHome('owner'),items:[task]}});
  await click('workspaceStatus');
  assert.match(el('dialogbody').innerHTML,/<p id="activityTaskCount" role="status">1 active task\.<\/p>/);
  const dialog=el('dialogbody').innerHTML;
  home.items=[{...task,state:'done',modified:2}];
  await poll().run();
  assert.equal(el('activityTaskCount').textContent,'No active tasks.');
  assert.equal(el('workspaceStatus').textContent,'Activity');
  assert.equal(el('dialogbody').innerHTML,dialog);
  home.items=[{...task,modified:3}];
  await poll().run();
  assert.equal(el('activityTaskCount').textContent,'1 active task.');
  assert.equal(el('workspaceStatus').textContent,'Activity · 1');
});

const projectId='space-'+'a'.repeat(24);
test('Code with Relay opens the dedicated connection tool, queues once and preserves the unsent composer',async()=>{
  const {el,click,calls,server,sent}=await browser(new Map(),[],false,true,
    {picker:{draft:'abc'},home:{...projectHome('owner'),autoRoute:true,repositoryCoding:true}});
  el('prompt').value='Unsent notes';
  await click('modes');
  assert.match(el('dialogbody').innerHTML,/Code with Relay/);
  assert.doesNotMatch(el('dialogbody').innerHTML,/data-do="choose" data-id="code"/);
  assert.match(el('page').innerHTML,/<button[^>]*class="idea" data-do="connections" data-id="code">.*Code &amp; Self-Improve/);
  await click('connections','code');
  const tool=el('connectionPanel');
  const run=(connection,index='')=>tool.onclick({target:{closest:()=>({dataset:{connection,index}})}});
  await run('git','0');
  el('repoGoal').value='Diagnose totals';
  el('repoPath').value='totals.py';
  server.job={mode:'code',id:'job',state:'running',can_steer:true};
  await run('code');
  assert.equal(calls.filter(c=>c.path==='/api/repository').length,1);
  assert.equal(sent.length,0);
  assert.equal(el('prompt').value,'Unsent notes');
  assert.match(el('page').innerHTML,/data-do="cancel"/);
  assert.match(el('page').innerHTML,/data-do="steer" data-id="job" hidden/);
});

test('Repository review escapes source and diff, offers one save and never enables generic retry',async()=>{
  const {el,click,server,calls}=await browser(new Map(),[],false,true,{home:{...projectHome('owner'),repositoryCoding:true}});
  server.job={mode:'code',id:'job',state:'review',answer:'Passed two tests',plan:{
    kind:'repository',operation:'Edit',path:'<file>.py',test:'<test>.py',
    diff:'+<button data-do="allowChat">danger</button>',content:'</pre><script>bad</script>'}};
  await click('chat','one');
  const html=()=>el('page').innerHTML;
  assert.match(html(),/Code with Relay/);
  assert.match(html(),/\+&lt;button/);
  assert.match(html(),/&lt;script&gt;/);
  assert.match(html(),/&lt;file&gt;\.py/);
  assert.match(html(),/data-do="repositoryApprove"/);
  assert.match(html(),/data-do="repositoryDecline"/);
  assert.doesNotMatch(html(),/<file>|<script>|<test>|data-do="allowChat"/);
  server.job={mode:'code',id:'job',state:'done',codeDiff:'-<tag>\n+highlight'};
  await click('repositoryApprove','job');
  assert.deepEqual(calls.find(c=>c.path==='/api/action').body,{id:'job',action:'approve',allowChat:false});
  assert.match(html(),/<details><summary>Saved changes<\/summary>/);
  assert.match(html(),/-&lt;tag&gt;/);
  assert.doesNotMatch(html(),/<tag>/);
  server.job={mode:'code',id:'job',state:'review'};
  await click('chat','one');
  assert.doesNotMatch(html(),/data-do="repositoryApprove"|Copy preview/);
  for(const state of ['failed','cancelled']){
    server.job={mode:'code',id:'job',state};
    await click('chat','one');
    assert.doesNotMatch(html(),/data-do="retry"/);
  }
});

function projectHome(project=projectId,version=1){
  return {draftSession:'s'.repeat(64),draftScope:(project==='owner'?'p':'a').repeat(64),
    workspace:{project,version,memory:true,memoryRevision:0,spaces:[
      {id:'owner',name:'Personal'},{id:projectId,name:'Workshop'}]},
    files:[{name:'shared.txt',id:'f'.repeat(24),ts:30,size:44}]};
}

test('Memory badge shows only valid PC review counts and preserves task counts and drafts',async()=>{
  const {home,el,calls,poll}=await browser(new Map(),[],false,true,
    {home:{...projectHome(),items:[{state:'running'}],improvementCount:1}});
  const nav=()=>el('nav').innerHTML;
  assert.match(nav(),/aria-label="Memory, 1 improvement waiting for review"/);
  assert.match(nav(),/Memory<span class="count">1<\/span>/);
  assert.match(nav(),/Tasks<span class="count">1<\/span>/);
  el('prompt').value='Unsent question';
  const start=calls.length;
  home.improvementCount=11;
  await poll().run();
  assert.match(nav(),/aria-label="Memory, 11 improvements waiting for review"/);
  assert.match(nav(),/Memory<span class="count">11<\/span>/);
  assert.equal(el('prompt').value,'Unsent question');
  assert.deepEqual(calls.slice(start).map(c=>c.path),['/api/home']);
  for(const invalid of [0,-1,1.5,12,true,'2','<img>',null,undefined]){
    home.improvementCount=invalid;
    await poll().run();
    assert.doesNotMatch(nav(),/Memory<span|waiting for review|<img>/);
    assert.match(nav(),/Tasks<span class="count">1<\/span>/);
  }
  const paired=await browser(new Map(),[],false,false,{home:{improvementCount:3}});
  assert.doesNotMatch(paired.el('nav').innerHTML,/Memory<span|waiting for review/);
});

test('Memory badge updates ignore late polls and refresh open reviews without remounting',async()=>{
  let watch,mounts=0,syncs=0;
  const {home,el,click,poll}=await browser(new Map(),[],false,true,{
    home:{...projectHome('owner'),improvementCount:0},
    learning:callback=>{
      watch=callback;
      return {mount(){mounts++},cleanup(){},sync(){syncs++}};
    }
  });
  await click('memory');
  assert.equal(mounts,1);
  home.improvementCount=2;
  await poll().run();
  await poll().run();
  assert.equal(syncs,1);
  assert.equal(mounts,1);
  assert.match(el('nav').innerHTML,/Memory<span class="count">2/);
  const old=watch(),polling=poll().run();
  watch()(0);
  old(3);
  await polling;
  assert.doesNotMatch(el('nav').innerHTML,/Memory<span/);
  assert.equal(syncs,1);
  const stale=watch();
  home.improvementCount=1;
  await poll().run();
  stale(5);
  assert.match(el('nav').innerHTML,/Memory<span class="count">1/);
  assert.equal(mounts,1);
});

test('named projects limit the composer to Chat and scope JSON, binary upload and download requests',async()=>{
  const storage=new Map([['relay.mode','desktop']]);
  const {el,click,paste,server,sent}=await browser(storage,[],false,true,
    {home:{...projectHome(),workbookCopies:true,documentCopies:true,folder:'private-folder'}});
  assert.match(el('nav').innerHTML,/Workshop/);
  assert.match(el('nav').innerHTML,/Temporary chat/);
  assert.doesNotMatch(el('foot').innerHTML,/Pair phone/);
  assert.doesNotMatch(el('page').innerHTML,/Create a document|Run a PC task|ComfyUI/);
  for(const field of ['clock','mode','chatAccess','pcAccess'])assert.equal(el(field).hidden,true);
  await click('settings');
  const settings=el('dialogbody').innerHTML;
  for(const field of ['modelList','appearancePanel','replyPanel'])assert.ok(settings.includes(field));
  assert.doesNotMatch(settings,/data-do="connections"|Pair phone|copies|private-folder/i);
  await click('close');
  await click('attach');
  assert.doesNotMatch(el('dialogbody').innerHTML,/Browse PC files|removeFile/);
  await click('close');
  for(const action of ['pc','create','launch','choose','desktopPicker','schedule','phone','pair','crop','accessPicker'])
    await click(action,'desktop');
  assert.equal(el('dialog').open,false);
  await click('download','shared.txt');
  await paste({files:[{name:'example.png',size:21}]});
  el('prompt').value='Examine this';
  await click('send');
  assert.equal(sent.length,1);
  assert.equal(sent[0].mode,'chat');
  assert.equal(storage.get('relay.mode'),'desktop');
  for(const key of ['due','draft','targets','option','desktopScope'])assert.ok(!(key in sent[0]));
  assert.deepEqual(sent[0].files,['example.png']);
  assert.equal(server.traffic[0].headers['X-Relay-Project'],undefined);
  for(const {headers} of server.traffic.slice(1)){
    assert.equal(headers['X-Relay-Project'],projectId);
    assert.equal(headers['X-Relay-Version'],'1');
  }
  for(const route of ['download','upload?name=example.png','thumbnail','submit','thread'])
    assert.ok(server.traffic.some(c=>c.path==='/api/'+route),route);
});

test('project file removal requires explicit confirmation of the original ID and label',async()=>{
  const {el,click,calls,home}=await browser(new Map(),[],false,true,{home:projectHome()});
  const {id,name}=home.files[0];
  const removals=()=>calls.filter(c=>c.path==='/api/remove_file');
  await click('files');
  assert.match(el('page').innerHTML,/data-do="removeFile"/);
  await click('confirmRemoveFile',id);
  assert.equal(removals().length,0);
  await click('removeFile',id);
  assert.match(el('dialogbody').innerHTML,/shared.txt/);
  await click('close');
  await click('confirmRemoveFile',id);
  assert.equal(removals().length,0);
  await click('removeFile',id);
  await click('confirmRemoveFile',id);
  assert.deepEqual(removals(),[{path:'/api/remove_file',body:{name,id}}]);
  assert.doesNotMatch(el('page').innerHTML,/shared.txt/);
  const owner=await browser(new Map(),[],false,true,{home:projectHome('owner',0)});
  await owner.click('files');
  assert.doesNotMatch(owner.el('page').innerHTML,/data-do="removeFile"/);
});

const mediaRow=(name,mediaVersion='v1')=>({name,mediaVersion,size:4096,ts:500});
test('Only the Personal PC Files page offers deletion for all supported file types',async()=>{
  const images=['Photo & sky.PNG','image.jpg','PICTURE.JPEG','sky.webp','loop.gif','photo.bmp','render.MP4'];
  const documents=['notes.txt','draft.md','stats.csv','data.json','output.log','values.tsv','report.PDF','book.xlsx','plan.docx','slides.pptx'];
  const other=['part.3mf','mesh.stl','job.gcode','shape.scad','backup.zip','diagram.svg','song.mp3'];
  const eligibleFiles=[...images,...documents,...other].map(name=>mediaRow(name));
  const rejected=[mediaRow('no-version.png',''),mediaRow('no-version.docx',''),
    mediaRow('C:\\outside.jpg'),mediaRow('../other.pptx'),mediaRow('unsupported.webm','')];
  const files=[...eligibleFiles,...rejected];
  for(const [pc,home,eligible] of [[true,{files},true],[true,{files,offline:true},true],
    [false,{files},false],[true,{...projectHome(),files},false]]){
    const {el,click,calls}=await browser(new Map(),[],false,pc,{home});
    await click('attach');
    assert.doesNotMatch(el('dialogbody').innerHTML,/deleteMedia/);
    await click('close');
    await click('files');
    assert.equal((el('page').innerHTML.match(/data-do="deleteMedia"/g)||[]).length,eligible?eligibleFiles.length:0);
    for(const {name} of eligible?rejected:files){
      await click('deleteMedia',name);
      await click('confirmDeleteMedia',name);
    }
    assert.ok(!calls.some(c=>c.path==='/api/delete_media'));
  }
});

test('Word and PowerPoint files stay until their own permanent deletion is confirmed',async()=>{
  const docs=[mediaRow('Notes & costs.docx','word'),mediaRow('Slides.pptx','deck')];
  const {el,click,calls,home,server}=await browser(new Map(),[],false,true,{home:{files:docs}});
  const removals=()=>calls.filter(c=>c.path==='/api/delete_media').map(c=>c.body);
  await click('files');
  assert.doesNotMatch(el('page').innerHTML,/Manage other files|delete images and videos/);
  for(const [index,{name,mediaVersion}] of docs.entries()){
    const escaped=name.replace('&','&amp;');
    assert.ok(el('page').innerHTML.includes('aria-label="Delete '+escaped+' from Relay Files"'));
    await click('deleteMedia',name);
    assert.ok(el('dialogbody').innerHTML.includes('<bdi>'+escaped+'</bdi>'));
    assert.match(el('dialogbody').innerHTML,/Cancel.*Delete permanently/s);
    await click('close');
    await click('confirmDeleteMedia',name);
    assert.equal(removals().length,index);
    assert.deepEqual(home.files,docs.slice(index));
    await click('deleteMedia',name);
    await click('confirmDeleteMedia',name);
    assert.deepEqual(removals()[index],{name,version:mediaVersion});
    assert.deepEqual(home.files,docs.slice(index+1));
    assert.ok(!el('page').innerHTML.includes(escaped));
  }
  server.job={mode:'docx',state:'failed',removedMedia:true,documentCopy:true};
  await click('chat','one');
  assert.match(el('page').innerHTML,/File removed from Relay Files/);
  assert.doesNotMatch(el('page').innerHTML,/data-do="retry"|data-do="download"/);
});

test('Personal Workspace uses the displayed revision and refuses an unverified row',async()=>{
  const name='Example.docx',revision='a'.repeat(64);
  const {el,click,calls,server}=await browser(new Map(),[],false,true,{home:{
    ...projectHome('owner'),files:[{name,size:1024,ts:1,workspaceRevision:revision}]
  }});
  await click('files');
  assert.ok(el('page').innerHTML.includes('data-workspace-revision="'+revision+'"'));
  const select=workspaceRevision=>click('download',name,{
    dataset:{do:'download',id:name},isConnected:true,
    closest:selector=>selector==='[data-workspace-revision]'?{dataset:{workspaceRevision}}:null
  });
  const downloads=()=>calls.filter(call=>call.path==='/api/download').map(call=>call.body);
  await select('');
  assert.match(el('workspaceDownloadStatus').textContent,/Could not verify/);
  assert.deepEqual(downloads(),[]);
  await select(revision);
  assert.deepEqual(downloads(),[{name,workspaceRevision:revision}]);
  assert.equal(server.urls.length,1);
});

test('Permanent deletion requires confirmation of the exact name and displayed version, revoking only matching downloads',async()=>{
  const name='Photo & sky.PNG',other='movie.mp4';
  const {el,click,server,calls,home}=await browser(new Map(),[],false,true,{home:{files:[mediaRow(name),mediaRow(other)]}});
  const removals=()=>calls.filter(c=>c.path==='/api/delete_media').map(c=>c.body);
  await click('files');
  await click('download',name);
  await click('download',other);
  await click('confirmDeleteMedia',name);
  await click('deleteMedia',name);
  assert.match(el('dialogbody').innerHTML,/Permanently delete <bdi>Photo &amp; sky\.PNG<\/bdi>/);
  await click('confirmDeleteMedia',other);
  await click('close');
  await click('confirmDeleteMedia',name);
  assert.deepEqual(removals(),[]);
  await click('deleteMedia',name);
  let finish;
  server.mediaPending=new Promise(done=>{finish=done});
  const pending=click('confirmDeleteMedia',name);
  await click('confirmDeleteMedia',name);
  finish();
  await pending;
  assert.deepEqual(removals(),[{name,version:'v1'}]);
  assert.deepEqual(home.files.map(f=>f.name),[other]);
  assert.deepEqual(server.revoked,[server.urls[0]]);
  assert.doesNotMatch(el('page').innerHTML,/Photo &amp; sky/);
  assert.equal(el('dialog').open,false);
  await click('deleteMedia',other);
  await click('confirmDeleteMedia',other);
  assert.deepEqual(server.revoked,server.urls);
  assert.match(el('page').innerHTML,/No files yet/);
});

test('A changed, busy or missing file refreshes safely without a second delete request',async()=>{
  const name='render.mp4';
  for(const state of ['changed','busy','missing']){
    const {el,click,calls,home,server,poll}=await browser(new Map(),[],false,true,{home:{files:[mediaRow(name)]}});
    await click('files');
    await click('deleteMedia',name);
    if(state==='changed'){home.files[0].mediaVersion='v2';await poll().run()}
    if(state==='busy')server.mediaError='The file is in use.';
    if(state==='missing')home.files=[];
    await click('confirmDeleteMedia',name);
    await click('confirmDeleteMedia',name);
    assert.match(el('snack').textContent,/changed|in use|missing/);
    assert.equal(calls.filter(c=>c.path==='/api/delete_media').length,state==='changed'?0:1);
    assert.equal(el('page').innerHTML.includes(name),state!=='missing');
  }
});

test('Deleting a Talk frame clears its selection, link and download, and leaves older chat images alone',async()=>{
  const name='animation.png',older='old.png';
  const {el,click,server,calls}=await browser(new Map(),[],true,true,
    {home:{...autoHome,...standaloneHome,files:[mediaRow(older),mediaRow(name)]}});
  server.job={output:name};
  await click('chat','one');
  await click('reattach',name);
  await click('talk');
  assert.equal(calls.find(c=>c.path==='/api/talk_start').body.frame,name);
  const button={dataset:{id:name},remove(){this.removed=true}};
  el('talkTurns').querySelectorAll=()=>[button];
  await click('files');
  await click('deleteMedia',name);
  await click('confirmDeleteMedia',name);
  assert.ok(button.removed);
  assert.doesNotMatch(el('talkFrame').innerHTML,/animation\.png/);
  assert.match(el('talkVideoLabel').textContent,/removed/);
  await server.say('Can you hear me?');
  assert.equal(calls.find(c=>c.path==='/api/talk_turn').body.frame,'');
  await click('endTalk');
  const job={topic:'one',mode:'comfy',state:'done',created:500,events:[],files:[],prompt:'Create a landscape'};
  server.messages=[{...job,output:older},{...job,output:'',removedFrame:true,removedMedia:true}];
  await click('chat','one');
  await click('comfy');
  await click('renderType','auto-animate');
  assert.match(el('page').innerHTML,/File removed from Relay Files/);
  assert.match(el('chips').innerHTML,/previous image was removed/);
  assert.doesNotMatch(el('chips').innerHTML,/Latest in this chat · old/);
  assert.doesNotMatch(el('page').innerHTML,/animation\.png/);
});

test('explicit project switch reloads with authentication intact, aborts uploads and revokes old downloads',async()=>{
  const store=new Map();
  const {click,el,server,calls,uploads,paste,sent}=await browser(store,[],false,true,{home:projectHome('owner',0)});
  await click('download','shared.txt');
  let finish;
  const waiting=paste({files:[{name:'late.png',size:32,pending:new Promise(resolve=>{finish=resolve})}]});
  await settle();
  await click('spacePicker');
  el('spaceChoice').value=projectId;
  server.nextWorkspace=projectHome().workspace;
  await click('spaceSelect');
  assert.deepEqual(calls.find(c=>c.path==='/api/spaces').body,{op:'select',project:projectId,version:0});
  assert.equal(server.reloads,1);
  assert.equal(store.get('relay.device'),'fake');
  assert.equal(uploads[0].signal.aborted,true);
  assert.deepEqual(server.revoked,server.urls);
  assert.equal(el('shell').hidden,true);
  finish();
  await waiting;
  await click('send');
  assert.equal(sent.length,0);
  assert.doesNotMatch(el('chips').innerHTML,/late.png/);
});

test('another tab changing the selection expires Temporary chat and ignores the late answer',async()=>{
  const store=new Map();
  const {click,el,server,home,poll}=await browser(store,[],false,true,{home:projectHome()});
  await click('temporary');
  let finish;
  server.temporaryReply=new Promise(resolve=>{finish=resolve});
  el('temporaryMessage').value='Ephemeral question';
  const pending=el('temporarySend').onclick();
  const request=server.traffic.find(c=>c.path==='/api/temporary_chat');
  assert.ok(request);
  home.workspace.version+=2;
  await poll().run();
  assert.equal(server.reloads,1);
  assert.equal(request.signal.aborted,true);
  assert.equal(el('temporaryMessage').value,'');
  finish('Ephemeral answer');
  await pending;
  assert.equal(el('temporaryLog').innerHTML,'');
  assert.doesNotMatch(JSON.stringify([...store]),/Ephemeral/);
});

test('drafts follow the selected project and signing out clears only this session across project reloads',async()=>{
  const store=new Map(),owner=projectHome('owner',0),named=projectHome();
  const launch=home=>browser(store,[],false,true,{home});
  const seed=async(home,text)=>{
    const app=await launch(home);
    app.el('prompt').value=text;
    app.el('prompt').oninput();
    return app;
  };
  await seed({...owner,draftSession:'z'.repeat(64),draftScope:'b'.repeat(64)},'Unrelated note');
  const first=await seed(owner,'Personal draft');
  await first.click('spacePicker');
  first.el('spaceChoice').value=projectId;
  first.server.nextWorkspace=named.workspace;
  await first.click('spaceSelect');
  const second=await seed(named,'Workshop draft');
  await second.click('drafts');
  assert.match(second.el('dialogbody').innerHTML,/Workshop draft/);
  assert.doesNotMatch(second.el('dialogbody').innerHTML,/Personal draft/);
  const back=await launch(projectHome('owner',2));
  await back.click('drafts');
  assert.match(back.el('dialogbody').innerHTML,/Personal draft/);
  assert.doesNotMatch(back.el('dialogbody').innerHTML,/Workshop draft/);
  await back.click('logout');
  assert.equal(store.has('relay.device'),false);
  assert.doesNotMatch(JSON.stringify([...store]),/Personal draft|Workshop draft/);
  assert.match(JSON.stringify([...store]),/Unrelated note/);
});

test('PC draft survives offline model settings, reload and a lost acknowledgement',async()=>{
  const store=new Map();
  const launch={home:{offline:true,draftScope:'pc-session-12345678',model:'test',agent_model:'',vision_model:'',
    displayName:'Maker',workbookCopies:true,files:[{name:'parts.xlsx',size:1024,ts:11}]}};
  const start=()=>browser(store,[],false,true,launch);
  const first=await start();
  await first.click('choose','agent');
  await first.click('use','parts.xlsx');
  await first.click('close');
  const p=first.el('prompt');
  p.value='Calculate differences and save a new workbook.';
  p.setSelectionRange(10,21,'forward');p.oninput();
  await first.click('settings');await settle();
  first.el('choice').value='test';
  first.el('responseSpeed').value='default';
  await first.click('saveSettings');
  assert.equal(first.home.fast,false);
  assert.equal(first.sent.length,0);
  launch.home=first.home;
  async function resume(){
    const page=await start();
    assert.match(page.el('nav').innerHTML,/Drafts/);
    assert.equal(page.el('prompt').value,'');
    await page.click('drafts');
    const [,id]=page.el('dialogbody').innerHTML.match(/data-do="resumeDraft" data-id="(\w+)"/);
    await page.click('resumeDraft',id);
    assert.equal(page.el('prompt').value,p.value);
    assert.equal(page.el('prompt').selectionStart,10);
    assert.equal(page.el('prompt').selectionEnd,21);
    assert.match(page.el('chips').innerHTML,/parts.xlsx/);
    assert.match(page.el('mode').innerHTML,/Agent/);
    assert.equal(page.sent.length,0);
    return page;
  }
  const second=await resume();
  assert.equal(second.home.fast,false);
  assert.equal(second.home.displayName,'Maker');
  assert.equal(second.home.model,'test');
  assert.equal(second.el('prompt').value,p.value);
  second.server.submitError='Response lost';
  await second.click('send');
  launch.home=second.home;
  const retry=await resume();
  await retry.click('send');
  assert.match(retry.sent[0].requestId,/^[a-f0-9]{32}$/);
  assert.deepEqual(retry.sent,second.sent);
  await retry.click('drafts');
  assert.match(retry.el('dialogbody').innerHTML,/No saved drafts/);
});

test('resume excludes a replaced source, escapes text and respects other sessions',async()=>{
  const store=new Map(),home={draftScope:'session-123456789',files:[{name:'old.png',ts:1,size:21}]};
  const first=await browser(store,[],false,true,{home});
  await first.click('use','old.png');
  first.el('prompt').value='<img src=x>';first.el('prompt').oninput();
  const other=await browser(store,[],false,true,{home:{...home,draftScope:'different-12345678'}});
  await other.click('drafts');assert.match(other.el('dialogbody').innerHTML,/No saved drafts/);
  home.files[0].ts=2;
  const page=await browser(store,[],false,true,{home});
  await page.click('drafts');
  const html=page.el('dialogbody').innerHTML;
  assert.match(html,/&lt;img/);
  const [,id]=html.match(/data-do="resumeDraft" data-id="(\w+)"/);
  await page.click('resumeDraft',id);
  assert.doesNotMatch(page.el('chips').innerHTML,/old.png/);
  assert.match(page.el('snack').textContent,/missing/);
  assert.equal(page.sent.length,0);
  await page.click('drafts');await page.click('discardDraft',id);
  assert.match(page.el('dialogbody').innerHTML,/No saved drafts/);
});

test('Word and Slides offer separate explicit verified copies and keep Send draft only', async()=>{
  for(const mode of ['docx','pptx']){
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:{documentCopies:true,offline:true}});
    await click('choose',mode);
    assert.match(el('chips').innerHTML,/Create and save a copy/);
    el('prompt').value='Draft a note';
    await click('send');
    assert.equal(sent[0].saveCopy,false);
    await click('new');
    el('prompt').value='Save a separate note';
    server.submitError='No reply';
    await click('saveDocument');
    server.submitError='';
    await click('saveDocument');
    assert.equal(sent[1].saveCopy,true);
    assert.equal(sent[1].mode,mode);
    assert.match(sent[1].requestId,/^[a-f0-9]{32}$/);
    assert.deepEqual(sent[2],sent[1]);
  }
});

test('an accepted copy is consumed even if the following home refresh fails',async()=>{
  const {el,click,sent,server}=await browser(new Map(),[],false,true,
    {home:{documentCopies:true,draftScope:'test-session-12345'}});
  await click('choose','docx');
  el('prompt').value='Save one note';el('prompt').oninput();
  server.homeError='Disconnected';
  await click('saveDocument');
  assert.match(el('snack').textContent,/Request accepted/);
  assert.equal(el('prompt').value,'');
  await click('saveDocument');
  assert.equal(sent.length,1);
  await click('drafts');assert.match(el('dialogbody').innerHTML,/No saved drafts/);
});

test('intermittent draft storage preserves one request ID on either side of a lost reply',async()=>{
  for(const startDenied of [false,true]){
    let denied=startDenied;
    const storage=new Map();
    storage.set=function(key,value){
      if(denied&&key.startsWith('relay.drafts.'))throw Error('No space');
      return Map.prototype.set.call(this,key,value);
    };
    const {el,click,sent,server}=await browser(storage,[],false,true,
      {home:{documentCopies:true,draftScope:'test-session-12345'}});
    await click('choose','pptx');
    el('prompt').value='Prepare a deck';
    server.submitError='No response';
    await click('saveDocument');
    denied=!denied;
    await click('saveDocument');
    assert.equal(sent.length,2);
    assert.deepEqual(sent[0],sent[1]);
  }
});

test('verified copy controls exclude paired clients and PC targets', async()=>{
  for(const pc of [true,false]){
    const {el,click,sent,targets}=await browser(new Map(),[],false,pc,{home:{documentCopies:true}});
    if(pc)targets.push({path:'sample.txt'});
    await click('choose','docx');
    assert.doesNotMatch(el('chips').innerHTML,/Create and save a copy/);
    el('prompt').value='Prepare a draft';
    await click('saveDocument');
    assert.equal(sent.length,0);
  }
});

test('skip reply style applies to one prompt without changing the stored preset',async()=>{
  const replyStyle={profile:'study',tone:'auto',length:'brief',style:'auto'};
  const {el,click,sent,home}=await browser(new Map(),[],false,true,{home:{replyStyle}});
  assert.match(el('chips').innerHTML,/Skip reply style once/);
  await click('ignoreStyle');
  el('prompt').value='First';await click('send');
  assert.equal(sent[0].ignoreStyle,true);
  await click('new');
  el('prompt').value='Second';await click('send');
  assert.ok(!sent[1].ignoreStyle);
  assert.deepEqual(home.replyStyle,replyStyle);
});

test('read-only log comparison stays separate from save permission and works without a model',async()=>{
  const {el,click,sent}=await browser(new Map(),[],false,true,{home:{model:'',workbookCopies:false}});
  await click('use','parts.xlsx');
  assert.match(el('chips').innerHTML,/Compare print log percentages/);
  assert.doesNotMatch(el('chips').innerHTML,/Calculate print log differences/);
  el('prompt').value='Keep this';
  await click('compareLog');
  assert.equal(el('prompt').value,'Keep this');
  el('prompt').value='';
  await click('compareLog');
  assert.match(el('prompt').value,/Compare its share/);
  assert.equal(sent.length,0);
  await click('send');
  assert.equal(sent.length,1);
  assert.ok(!sent[0].saveCopy);
});

test('verified workbook suggestion preserves drafts and a retry keeps the same request ID',async()=>{
  const {el,click,server,sent}=await browser(new Map(),[],false,true,{home:{workbookCopies:true}});
  await click('use','parts.xlsx');
  assert.match(el('chips').innerHTML,/Calculate print log differences/);
  el('prompt').value='Unsent draft';
  await click('printLog');
  assert.equal(el('prompt').value,'Unsent draft');
  el('prompt').value='';
  await click('printLog');
  assert.match(el('prompt').value,/save a new workbook, and open it/);
  assert.equal(sent.length,0);
  server.submitError='No response';
  await click('send');
  server.submitError='';
  await click('send');
  assert.equal(sent.length,2);
  assert.match(sent[0].requestId,/^[0-9a-f]{32}$/);
  assert.equal(sent[0].requestId,sent[1].requestId);
});

test('offline workbook suggestion never requests an external viewer',async()=>{
  const {el,click}=await browser(new Map(),[],false,true,{home:{workbookCopies:true,offline:true}});
  assert.doesNotMatch(el('page').innerHTML,/Use ComfyUI/);
  assert.doesNotMatch(el('foot').innerHTML,/Pair phone/);
  await click('use','print-log.csv');
  await click('printLog');
  assert.match(el('prompt').value,/save a new workbook\.$/);
  await click('modes');
  assert.doesNotMatch(el('dialogbody').innerHTML,/data-id="(comfy|desktop)"/);
});

test('PC greeting escapes the name and preserves an unsent prompt when changed',async()=>{
  const {el,click}=await browser(new Map(),[],false,true,{home:{displayName:'<name>'}});
  assert.match(el('page').innerHTML,/&lt;name&gt;/);
  el('prompt').value='keep this draft';
  await click('settings');
  el('displayName').value='Sam';
  await click('saveGreeting');
  assert.match(el('greeting').textContent,/, Sam\.$/);
  assert.equal(el('prompt').value,'keep this draft');
});

for (const mode of ['chat', 'agent', 'docx', 'xlsx', 'pptx', 'comfy']) {
  test(mode + ' stays checked across sends, chats, PC actions and reloads', async () => {
    const storage = new Map([['relay.mode', mode === 'chat' ? 'agent' : 'chat']]);
    const { el, click, check, sent } = await browser(storage);
    await click('modes');
    await click('choose', mode);
    if (mode === 'comfy') {
      el('flow').value = 'scene.json';
      await click('flow');
    }
    await click('use', 'notes.txt');
    el('timed').value = new Date(Date.now()+3600000).toISOString();
    await click('setTime');
    el('prompt').value = 'first';
    await click('send');
    assert.deepEqual(sent[0].files, ['notes.txt']);
    assert.ok(sent[0].due > 0);
    assert.equal(el('prompt').value, '');
    await check(mode);
    el('prompt').value = 'second';
    await click('send');
    assert.deepEqual(sent[1].files, []);
    assert.equal(sent[1].due, 0);
    for (const job of sent) {
      assert.equal(job.mode, mode);
      assert.equal(job.option, mode === 'comfy' ? 'scene.json' : '');
    }
    await click('new');
    await check(mode);
    await click('chat', 'one');
    await check(mode);
    await click('launch', 'Calculator');
    assert.equal(sent[2].mode, 'launch');
    await check(mode);
    const reloaded = await browser(storage);
    await reloaded.check(mode);
    if (mode === 'comfy') assert.match(reloaded.el('chips').innerHTML, /scene\.json/);
  });
}

test('missing workflows keep ComfyUI selected and block submission until a valid choice', async () => {
  const storage = new Map([['relay.mode','comfy'], ['relay.workflow','gone.json']]);
  const { el, click, check, sent, home } = await browser(storage, []);
  await check('comfy');
  await click('tasks');
  await click('pc');
  await click('taskmode','comfy');
  assert.match(el('dialogbody').innerHTML, /No workflows found/);
  await click('close');
  el('prompt').value = 'draw a scene';
  await click('send');
  assert.equal(sent.length, 0);
  assert.equal(el('prompt').value, 'draw a scene');
  home.workflows.push({ name: 'new.json' });
  await click('refreshComfy');
  el('flow').value = 'new.json';
  await click('flow');
  await click('send');
  assert.equal(sent[0].option, 'new.json');
  home.workflows.length = 0;
  await click('comfy');
  await click('refreshComfy');
  assert.match(el('chips').innerHTML, /Choose workflow/);
});

const autoHome={autoRoute:true,autoComfy:true,desktopEpoch:'first',files:[
  {name:'frame & sky.png',size:42,ts:100},{name:'still.JPEG',size:50,ts:200},
  {name:'first.webp',size:20,ts:90},{name:'report.txt',size:25,ts:95}]};

test('Create music submits a local instrumental without a chat model and previews the authenticated WAV',async()=>{
  const {click,el,server,sent,calls}=await browser(new Map(),[],false,true,
    {home:{aceMusic:true,model:'',autoRoute:true},picker:{draft:'unused'}});
  assert.match(el('page').innerHTML,/data-do="music"[^]+Create music/);
  await click('music');
  assert.equal(el('setup').innerHTML,'');
  assert.equal(el('linkChats').disabled,true);
  assert.equal(el('clock').disabled,true);
  assert.match(el('chips').innerHTML,/href="https:\/\/acemusic.ai"[^>]*>ACE Music</);
  assert.match(el('chips').innerHTML,/local library/);
  const id='a'.repeat(24),output='Relay-music-'+id+'.wav';
  server.job={id,mode:'music',state:'done',output};
  el('prompt').value='A quiet instrumental';
  await click('send');
  const {requestId,...body}=sent[0];
  assert.match(requestId,/^[a-f0-9]{32}$/);
  assert.deepEqual(body,{mode:'music',topic:'',prompt:'A quiet instrumental',musicLyrics:'',musicSeconds:30});
  assert.match(el('page').innerHTML,/data-do="playMusic"[^]+Download WAV/);
  await click('playMusic','Relay-music-'+'b'.repeat(24)+'.wav');
  assert.ok(!calls.some(c=>c.path==='/api/download'));
  await click('playMusic',output);
  assert.deepEqual(calls.find(c=>c.path==='/api/download').body,{name:output});
  assert.match(el('dialogbody').innerHTML,/<audio [^>]*controls/);
  assert.match(el('dialogbody').innerHTML,/>ACE Music</);
  assert.equal(el('renderAudio').src,server.urls[0]);
  await click('close');
  assert.deepEqual(server.revoked,server.urls);
  server.job.removedMedia=true;
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/data-do="playMusic"|Download WAV/);
  server.job={id,mode:'music',state:'failed'};
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/Retry music/);
  server.job.canRetryMusic=true;
  await click('chat','one');
  assert.match(el('page').innerHTML,/Retry music/);
  await click('retry',id);
  assert.deepEqual(calls.find(c=>c.path==='/api/action').body,{action:'retry',allowChat:false,id});
});

test('Inline diagram renders the HTML exporter’s escaped edges and safe handwritten labels',()=>{
  const escape=app.match(/^const esc=v=>.*$/m)[0];
  const parse=app.slice(app.indexOf('function diagramSvg('),app.indexOf('function artifactCard('));
  const diagram=vm.runInNewContext(escape+'\n'+parse+'\ndiagramSvg',{svgNamespace:'http://www.w3.org/2000/svg'});
  const html=text=>'<pre><code id="source">'+text+'</code></pre>';
  const generated=diagram(html([
    '---','title: "Fixture"','---','flowchart LR','node1["Form"]','node2["Database"]','node1 --&gt;|"Save"| node2'
  ].join('\n')));
  assert.match(generated,/marker-end="url\(#tip\)"/);
  assert.match(generated,/>Save<\/text>/);
  assert.match(generated,/>Database<\/text>/);
  const handwritten=diagram(html('graph TD\n A["&lt;script&gt;"] --&gt;|Read| B{Safe} --&gt; C[Done]'));
  assert.match(handwritten,/&lt;script&gt;/);
  assert.doesNotMatch(handwritten,/<script>/);
  assert.match(handwritten,/>Done<\/text>/);
  assert.throws(()=>diagram(html('flowchart LR\n click A "https://example.org/"')),/Unsupported diagram/);
});

test('Mastered WAV preview authenticates only a completed result in the current conversation',async()=>{
  const {click,el,server,calls}=await browser(new Map(),[],false,true,{home:{autoRoute:true}});
  const output='Relay-mastered (2).wav';
  server.job={id:'a'.repeat(24),mode:'chat',state:'done',output};
  await click('chat','one');
  assert.match(el('page').innerHTML,/data-do="playAudio"[^]+Download WAV/);
  await click('playAudio','not-in-this-chat.wav');
  assert.ok(!calls.some(c=>c.path==='/api/download'));
  await click('playAudio',output);
  assert.deepEqual(calls.find(c=>c.path==='/api/download').body,{name:output});
  assert.match(el('dialogbody').innerHTML,/<audio [^>]*aria-label="Mastered audio"/);
  assert.doesNotMatch(el('dialogbody').innerHTML,/ACE Music/);
  assert.equal(el('renderAudio').src,server.urls[0]);
  await click('close');
  assert.deepEqual(server.revoked,server.urls);
  server.job.removedMedia=true;
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/data-do="playAudio"/);
});

test('Music lyrics stay out of drafts and changed lyrics or duration get a new request ID',async()=>{
  const storage=new Map(),home={...autoHome,aceMusic:true,draftScope:'local-music-abc123'};
  const {el,click,sent,server}=await browser(storage,[],false,true,{home});
  await click('choose','music');
  const type=(id,value)=>{el(id).value=value;el(id).oninput()};
  const lyrics='[Verse]\nText with <markup> & punctuation';
  el('prompt').value='Acoustic pop';
  type('musicLyrics',lyrics);
  type('musicSeconds','600');
  server.submitError='Reply lost';
  await click('send');await click('send');
  assert.deepEqual(sent[0],sent[1]);
  assert.equal(sent[0].musicSeconds,600);
  assert.equal(sent[0].musicLyrics,lyrics);
  assert.doesNotMatch([...storage.values()].join(' '),/markup/);
  assert.doesNotMatch(el('chips').innerHTML,/markup/);
  assert.equal(el('musicLyrics').value,lyrics);
  type('musicLyrics','');
  await click('send');
  assert.notEqual(sent[1].requestId,sent[2].requestId);
  type('musicSeconds','5');
  server.submitError='';
  await click('send');
  assert.notEqual(sent[2].requestId,sent[3].requestId);
  assert.equal(el('musicLyrics').value,'');
  assert.equal(el('musicSeconds').value,'30');
  await click('choose','agent');
  el('prompt').value='Other work';
  await click('send');
  assert.equal(sent[4].musicSeconds,undefined);
  assert.equal(sent[4].musicLyrics,undefined);
});

test('Music is Personal PC only and rejects missing setup, attachments, invalid lengths and oversized inputs',async()=>{
  for(const [pc,home] of [[false,{}],[true,{offline:true}],[true,{workspace:{project:projectId,version:1}}]]){
    const {el,click}=await browser(new Map(),[],false,pc,{home:{...home,aceMusic:true}});
    assert.doesNotMatch(el('page').innerHTML,/data-do="music"/);
    await click('choose','music');
    assert.doesNotMatch(el('chips').innerHTML,/musicLyrics/);
  }
  const {el,click,sent,home,poll,uploads,paste}=await browser(new Map(),[],false,true,{home:{...autoHome}});
  await click('use','still.JPEG');await click('close');
  await click('music');
  assert.doesNotMatch(el('chips').innerHTML,/musicLyrics/);
  await click('detach','0');await click('music');
  el('prompt').value='Piano';
  assert.match(el('chips').innerHTML,/Setup guide/);
  assert.equal(el('send').disabled,true);
  await click('send');
  await paste({files:[{name:'shot.png',size:20}]});
  assert.equal(uploads.length,0);
  home.aceMusic=true;
  await poll().run();
  assert.equal(el('send').disabled,false);
  for(const value of ['','4','601','5.5']){
    el('musicSeconds').value=value;el('musicSeconds').oninput();
    await click('send');
    assert.match(el('snack').textContent,/5 to 600/);
  }
  el('musicSeconds').value='30';el('musicSeconds').oninput();
  el('prompt').value='a'.repeat(2001);
  await click('send');
  assert.match(el('snack').textContent,/2,000/);
  el('prompt').value='Piano';
  el('musicLyrics').value='b'.repeat(6001);el('musicLyrics').oninput();
  await click('send');
  assert.match(el('snack').textContent,/6,000/);
  assert.equal(sent.length,0);
});

test('Long music exports stay downloadable without offering an oversized movie attachment',async()=>{
  const name='Relay-music-'+'f'.repeat(24)+'.wav';
  const {el,click}=await browser(new Map(),[],false,true,
    {home:{...autoHome,files:[{...mediaRow(name),size:8388609}]}});
  await click('files');
  assert.match(el('page').innerHTML,/Download only[^]*data-do="download"/);
  assert.doesNotMatch(el('page').innerHTML,/data-do="use"/);
  await click('new');await click('comfy');await click('renderType','auto-movie');
  assert.ok(!el('chips').innerHTML.includes(name));
});

test('ACE cinematic scores are opt-in, keep the selected narrator and never replace an attached WAV silently',async()=>{
  const {el,click,server,sent,home,poll}=await browser(new Map(),[],false,true,
    {home:{...autoHome,aceMusic:true,movieNarrator:'af_heart',files:[{name:'my.wav',size:400}]}});
  await click('comfy');await click('renderType','auto-movie');
  const pick=(id,value)=>{el(id).value=value;el(id).onchange()};
  assert.match(el('chips').innerHTML,/value="narrated" selected/);
  pick('renderSoundtrack','ace-narrated');pick('renderMovieVoice','am_adam');
  assert.match(el('chips').innerHTML,/generated score under the narration/);
  el('prompt').value='The ferry comes home.';
  server.submitError='Reply lost';
  await click('send');
  assert.equal(sent[0].movieScore,'ace-narrated');
  assert.equal(sent[0].movieVoice,'am_adam');
  home.aceMusic=false;
  await poll().run();
  assert.equal(el('send').disabled,true);
  assert.match(el('chips').innerHTML,/Setup guide/);
  await click('send');
  assert.equal(sent.length,1);
  home.aceMusic=true;
  await poll().run();await click('send');
  assert.deepEqual(sent[1],sent[0]);
  pick('renderSoundtrack','my.wav');
  await click('send');
  assert.deepEqual(sent[2].files,['my.wav']);
  assert.equal(sent[2].movieScore,undefined);
  pick('renderSoundtrack','ace');
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
  server.submitError='';
  const id='c'.repeat(24),output='Relay-render-'+id+'.mp4';
  server.job={id,mode:'comfy',option:'auto-movie',state:'done',output,movieAce:true};
  await click('send');
  assert.equal(sent[3].movieScore,'ace');
  assert.deepEqual(sent[3].files,[]);
  assert.equal(sent[3].movieVoice,undefined);
  assert.notEqual(sent[3].requestId,sent[0].requestId);
  await click('playRender',output);
  assert.match(el('dialogbody').innerHTML,/>ACE Music</);
});

test('Personal image edits explain public lookup with an attachment and show a local copy with credit',async()=>{
  for(const [mode,home] of [['chat',autoHome],['agent',autoHome],['chat',{...autoHome,autoRoute:false}]]){
    const {el,click,sent,server,calls}=await browser(new Map(),[],false,true,{home});
    await click('choose',mode);
    await click('use','still.JPEG');
    await click('close');
    assert.match(el('below').textContent,/Wikimedia Commons.*local only/);
    const source={title:'Planet & clouds',url:'https://commons.wikimedia.org/wiki/File:Planet.jpg'};
    server.job={id:'edit',mode,imageEdit:true,output:'frame & sky.png',answer:'Photo credit [1]',sources:[source]};
    el('prompt').value='Replace the planet with Earth.';
    await click('send');
    assert.deepEqual(sent[0].files,['still.JPEG']);
    assert.equal(server.confirmations,undefined);
    const html=el('page').innerHTML;
    assert.match(html,/Edited image preview[\s\S]+data-preview="frame &amp; sky.png"/);
    assert.equal(html.match(/data-do="download" data-id="frame &amp; sky.png"/g).length,1);
    assert.match(html,/Download edited image/);
    assert.ok(html.includes(source.url));
    assert.match(html,/Photo credit \[1\]/);
    assert.doesNotMatch(html,/data-do="(?:retry|imageMask|approve)"|<img[^>]+src="https:/);
    await click('download','frame & sky.png');
    assert.deepEqual(calls.find(c=>c.path==='/api/download').body,{name:'frame & sky.png'});
  }
});

test('Only a stopped latest image edit with its inputs still present offers an in-place retry',async()=>{
  const {el,click,calls,server,sent}=await browser(new Map(),[],false,true,{home:autoHome});
  const job={id:'edit',mode:'chat',files:['still.JPEG'],events:[],created:1000,prompt:'Change the sky',imageEdit:true};
  for(const state of ['failed','cancelled']){
    server.job={...job,state};
    await click('chat','one');
    assert.match(el('page').innerHTML,/data-do="retry" data-id="edit".*Retry image edit/);
    assert.doesNotMatch(el('page').innerHTML,/Retry in new chat|Edited image preview/);
  }
  await click('retry','edit');
  assert.deepEqual(calls.find(c=>c.path==='/api/action').body,{action:'retry',allowChat:false,id:'edit'});
  assert.equal(sent.length,0);
  server.messages=[server.job,{...job,id:'next',state:'failed',files:[],removedMedia:true}];
  await click('chat','other');
  assert.doesNotMatch(el('page').innerHTML,/data-do="retry"|Edited image preview/);
});

test('ComfyUI renders directly from a prompt with no workflows or selected language model',async()=>{
  for(const option of ['auto-image','auto-video','auto-animate']){
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:{...autoHome,model:''}});
    await click('comfy');
    assert.ok(!el('dialog').open);
    assert.match(el('chips').innerHTML,/data-id="auto-image"\s+aria-pressed="true"/);
    assert.match(el('chips').innerHTML,/Text to video[\s\S]+Image to video[\s\S]+Custom workflow/);
    assert.match(el('below').textContent,/starts ComfyUI.*downloads missing models.*Hugging Face.*65 GB.*pinned version/);
    assert.equal(el('clock').disabled,true);
    assert.equal(el('linkChats').disabled,true);
    assert.equal(el('setup').innerHTML,'');
    if(option!=='auto-image')await click('renderType',option);
    if(option==='auto-animate')assert.match(el('chips').innerHTML,/Generate from my prompt/);
    const image=option==='auto-image',output=image?'cloud.png':'cloud.mp4';
    server.job={id:'job',topic:'one',mode:'comfy',state:'done',output};
    el('prompt').value='A cloud drifts over a mountain.';
    await click('send');
    assert.equal(sent.length,1);
    assert.equal(sent[0].mode,'comfy');
    assert.equal(sent[0].option,option);
    assert.equal(sent[0].prompt,'A cloud drifts over a mountain.');
    assert.equal(sent[0].autoRoute,undefined);
    assert.deepEqual(sent[0].files,[]);
    assert.ok(el('page').innerHTML.includes('data-do="download" data-id="'+output+'"'));
    assert.ok(el('page').innerHTML.includes('Download '+(image?'image':'video')+' · '+output));
    assert.doesNotMatch(el('chips').innerHTML,/aria-pressed="true"\s+disabled/);
  }
});

test('Image to video offers only still images in Relay Files and preserves Stop while rendering',async()=>{
  const {el,click,sent,server,uploads}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('choose','comfy');
  await click('renderType','auto-animate');
  assert.match(el('chips').innerHTML,/frame &amp; sky.png.*still.JPEG.*first.webp/);
  assert.doesNotMatch(el('chips').innerHTML,/report.txt/);
  const pick=name=>{el('renderFrame').value=name;el('renderFrame').onchange()};
  pick('still.JPEG');
  assert.match(el('prompt').placeholder,/this image move/);
  pick('');
  assert.match(el('prompt').placeholder,/first frame/);
  pick('frame & sky.png');
  pick('report.txt');
  el('prompt').value='Make the clouds move';
  server.job={id:'job',topic:'one',mode:'comfy',state:'running',modified:1};
  await click('send');
  assert.deepEqual(sent[0].files,['frame & sky.png']);
  assert.equal(sent[0].option,'auto-animate');
  assert.equal(uploads.length,0);
  assert.match(el('page').innerHTML,/data-do="cancel" data-id="job"/);
});

test('Automatic videos accept a length or let the prompt decide, without changing image requests',async()=>{
  for(const [kind,value,expected] of [['auto-video','1',1],['auto-video','5',5],['auto-animate','10',10],['auto-video','',undefined],['auto-image','5',undefined]]){
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:autoHome});
    await click('comfy');
    await click('renderType','auto-video');
    assert.match(el('chips').innerHTML,/Video length[^]*Use prompt or 5 seconds[^]*1-second preview[^]*5 seconds[^]*10 seconds/);
    el('renderSeconds').value=value;
    el('renderSeconds').onchange();
    await click('renderType',kind);
    if(kind==='auto-image')assert.doesNotMatch(el('chips').innerHTML,/renderSeconds/);
    server.job={mode:'comfy',videoSeconds:expected};
    el('prompt').value='A cloud moves across the sky';
    await click('send');
    assert.equal(sent[0].videoSeconds,expected);
    if(expected===1)assert.match(el('page').innerHTML,/ComfyUI · 1-second preview/);
    else if(expected)assert.ok(el('page').innerHTML.includes('ComfyUI · '+expected+' seconds'));
    assert.equal(sent[0].generateFrame,undefined);
  }
});

test('Cinematic clip retries the same lost request but changes IDs with the shot mapping or score',async()=>{
  for(const draftScope of ['', 'cinema-scope-12345678']){
    const home={...autoHome,draftScope,movieScores:['drama']};
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home,picker:{draft:'unused'}});
    await click('comfy');
    await click('renderType','auto-movie');
    el('prompt').value='A storm rolls in over an empty lighthouse.';el('prompt').oninput();
    const pick=(id,name)=>{el(id).value=name;el(id).onchange()};
    pick('movieShot0','first.webp');
    server.submitError='Response lost';
    await click('send');await click('send');
    assert.match(sent[0].requestId,/^[a-f0-9]{32}$/);
    assert.equal(sent[0].draft,undefined);
    assert.deepEqual(sent[1],sent[0]);
    pick('movieShot3','first.webp');
    await click('send');
    assert.deepEqual(sent[2].files,sent[0].files);
    assert.notDeepEqual(sent[2].shotFrames,sent[0].shotFrames);
    assert.notEqual(sent[2].requestId,sent[0].requestId);
    pick('renderSoundtrack','drama');
    await click('send');
    assert.notEqual(sent[3].requestId,sent[2].requestId);
    assert.equal(sent[3].movieScore,'drama');
    server.submitError='';
    await click('send');
    assert.deepEqual(sent[4],sent[3]);
    assert.match(el('chips').innerHTML,/value="" selected>Automatic score/);
  }
});

test('Cinematic quality is explicit and changes the retry ID without disturbing shot references or audio',async()=>{
  for(const draftScope of ['', 'cinema-scope-12345678']){
    const home={...autoHome,draftScope,movieScores:['drama']};
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home});
    await click('comfy');
    assert.doesNotMatch(el('chips').innerHTML,/renderMovieQuality/);
    await click('renderType','auto-movie');
    const pick=(id,value)=>{el(id).value=value;el(id).onchange()};
    const quality=value=>pick('renderMovieQuality',value);
    assert.match(el('chips').innerHTML,/Video quality[^]*value="" selected>Wan 2\.2 Standard · 480p · 16 fps/);
    assert.match(el('chips').innerHTML,/Wan 2\.2 Cinematic · 720p · 16 fps[^]*LTX-2\.3 Cinematic · 1280 × 704 · 24 fps/);
    assert.match(el('chips').innerHTML,/480p.*upscales.*720p export/);
    el('prompt').value='A ship leaves port at sunrise.';el('prompt').oninput();
    el('movieShots').open=true;el('movieShots').ontoggle();
    pick('movieShot1','first.webp');
    pick('renderSoundtrack','narrated');
    quality('unsupported');
    server.submitError='Response lost';
    await click('send');
    assert.equal(sent[0].movieQuality,'standard');
    quality('wan');
    assert.match(el('chips').innerHTML,/Native 720p.*GPU time.*4 steps with compatible adapters.*20/);
    assert.match(el('chips').innerHTML,/<details id="movieShots"[^>]*open/);
    await click('send');
    assert.equal(sent[1].movieQuality,'wan');
    quality('wan-full');
    assert.match(el('chips').innerHTML,/value="wan-full" selected>Wan 2\.2 Full · 720p · 16 fps · Very slow/);
    assert.match(el('chips').innerHTML,/Native 720p with 20 steps per shot and no adapters/);
    await click('send');
    assert.equal(sent[2].movieQuality,'wan-full');
    quality('ltx');
    assert.match(el('chips').innerHTML,/value="ltx" selected[^]*missing starting images[^]*Automatic starting image/);
    assert.match(el('below').textContent,/Install the LTX-2\.3/);
    assert.match(el('below').textContent,/missing starting images.*may download up to 36 GB of Wan models from Hugging Face/);
    await click('send');
    assert.equal(sent[3].movieQuality,'ltx');
    assert.equal(new Set(sent.map(row=>row.requestId)).size,4);
    for(const body of sent){
      assert.equal(body.movieScore,'narrated');
      assert.deepEqual(body.shotFrames,['','first.webp','','','']);
      assert.deepEqual(body.files,['first.webp']);
    }
    server.submitError='';
    server.job={mode:'comfy',option:'auto-movie',movieQuality:'ltx'};
    await click('send');
    assert.deepEqual(sent[4],sent[3]);
    assert.match(el('page').innerHTML,/Cinematic clip \(30s\) · LTX-2\.3 Cinematic/);
    assert.match(el('chips').innerHTML,/value="" selected>Wan 2\.2 Standard/);
    assert.doesNotMatch(el('chips').innerHTML,/value="narrated" selected/);
  }
});

test('Fresh cinematic clips select installed LTX and explain the trailer length without a duration control',async()=>{
  for(const movieDefaultQuality of ['ltx','','unknown',undefined]){
    const home={...autoHome,movieDefaultQuality,movieNarrator:'am_michael'};
    const {el,click,sent}=await browser(new Map(),[],false,true,{home});
    await click('comfy');await click('renderType','auto-movie');
    const html=el('chips').innerHTML;
    if(movieDefaultQuality==='ltx'){
      assert.match(html,/value="ltx" selected>LTX-2\.3 Cinematic/);
      assert.match(html,/5 seconds per shot.*30 seconds including a 5-second title.*1 minute.*90 seconds.*external editor.*55 or 80 seconds/);
      assert.doesNotMatch(el('below').textContent,/Install the LTX/);
      assert.match(el('below').textContent,/missing starting images.*Wan models/);
    }else{
      assert.match(html,/value="" selected>Wan 2\.2 Standard/);
      assert.doesNotMatch(html,/55 or 80 seconds/);
    }
    assert.doesNotMatch(html,/renderSeconds|Video length/);
    el('prompt').value='A sailor returns home at dawn.';
    await click('send');
    assert.equal(sent[0].movieQuality,movieDefaultQuality==='ltx'?'ltx':'standard');
    assert.equal(sent[0].movieVoice,'am_michael');
    assert.equal(sent[0].videoSeconds,undefined);
  }
});

test('Wan Standard overrides installed LTX through rerenders and retries until a fresh clip',async()=>{
  const {el,click,sent,server,home,poll}=await browser(new Map(),[],false,true,
    {home:{...autoHome,movieDefaultQuality:'ltx',movieScores:['drama']}});
  await click('comfy');await click('renderType','auto-movie');
  const pick=(id,value)=>{el(id).value=value;el(id).onchange()};
  server.submitError='Reply lost';
  el('prompt').value='The last ferry heads into a storm.';
  await click('send');
  assert.equal(sent[0].movieQuality,'ltx');
  pick('renderMovieQuality','');
  pick('renderSoundtrack','drama');
  pick('movieShot0','first.webp');
  home.movieScores=['drama','adventure'];
  await poll().run();
  assert.match(el('chips').innerHTML,/value="" selected>Wan 2\.2 Standard/);
  await click('send');
  assert.equal(sent[1].movieQuality,'standard');
  assert.equal(sent[1].movieScore,'drama');
  assert.deepEqual(sent[1].files,['first.webp']);
  assert.notEqual(sent[0].requestId,sent[1].requestId);
  home.movieDefaultQuality='';
  await poll().run();
  await click('send');
  assert.deepEqual(sent[2],sent[1]);
  home.movieDefaultQuality='ltx';
  await poll().run();
  server.submitError='';
  await click('send');
  assert.deepEqual(sent[3],sent[1]);
  assert.match(el('chips').innerHTML,/value="ltx" selected>LTX-2\.3 Cinematic/);
  pick('renderMovieQuality','wan-full');
  home.movieDefaultQuality='';
  await poll().run();
  assert.match(el('chips').innerHTML,/value="wan-full" selected/);
  await click('renderType','auto-video');await click('renderType','auto-movie');
  assert.match(el('chips').innerHTML,/value="" selected>Wan 2\.2 Standard/);
});

test('Cinematic clip offers installed scores, explicit silence, local narration or a single WAV',async()=>{
  const track='Bells & wind.WAV';
  const home={...autoHome,files:[...autoHome.files,{name:track,size:200,ts:100}],
    movieScores:['suspense','drama','drama','<invalid>']};
  for(const [choices,score,files] of [
    [[],undefined,[]],[['drama'],'drama',[]],[['suspense'],'suspense',[]],
    [['adventure'],undefined,[]],[['drama','silent'],'silent',[]],
    [['drama',track],undefined,[track]],[[track,'drama'],'drama',[]],
    [['suspense',''],undefined,[]],[['narrated',track],undefined,[track]],[[track,'narrated'],'narrated',[]]]){
    const {el,click,sent}=await browser(new Map(),[],false,true,{home});
    assert.match(el('below').textContent,/Auto uses a matching local score/);
    await click('comfy');
    await click('renderType','auto-movie');
    const soundtrack=el('chips').innerHTML.split('<details')[0];
    assert.match(soundtrack,/value="" selected>Automatic score[^]*Suspense[^]*Drama[^]*Silent[^]*Bells &amp; wind/);
    assert.doesNotMatch(soundtrack,/invalid|Adventure/);
    assert.equal(soundtrack.match(/value="drama"/g).length,1);
    for(const choice of choices){
      el('renderSoundtrack').value=choice;el('renderSoundtrack').onchange();
    }
    el('movieShot1').value='still.JPEG';el('movieShot1').onchange();
    el('prompt').value='A courier waits for a ferry.';
    await click('send');
    assert.equal(sent[0].movieScore,score);
    assert.equal(sent[0].movieVoice,score==='narrated'?'qwen':undefined);
    assert.deepEqual(sent[0].files,['still.JPEG',...files]);
    assert.deepEqual(sent[0].shotFrames,['','still.JPEG','','','']);
  }
});

test('Local narration accepts stories and fixed storyboards with or without installed music',async()=>{
  for(const scores of [[],['suspense']]){
    const home={...autoHome,movieScores:scores};
    const {el,click,sent}=await browser(new Map(),[],false,true,{home});
    await click('comfy');
    await click('renderType','auto-movie');
    assert.match(el('chips').innerHTML,/value="narrated" >Local narration \+ music/);
    assert.doesNotMatch(el('chips').innerHTML,/value="sound"|Codex|online Sound/);
    el('renderSoundtrack').value='narrated';el('renderSoundtrack').onchange();
    assert.match(el('chips').innerHTML,/value="narrated" selected[^]*Nothing is uploaded for audio/);
    assert.match(el('chips').innerHTML,scores.length?/PC voice with an installed instrumental/:/PC voice alone/);
    assert.match(el('below').textContent,/narrates the premise/);
    el('prompt').value=scores.length?'A sailor at sea in a storm.':
      'Title: A storm\nPremise: A lighthouse keeper spots a ship at sea.\n'+
      ['A vessel enters a stormy harbor.','A lighthouse keeper looks through a window.',
       'The ship turns sharply toward the rocks.','The keeper runs up a winding staircase.',
       'A beacon flashes through the fog.'].map((shot,i)=>'Shot '+(i+1)+': '+shot).join('\n');
    await click('send');
    assert.equal(sent.length,1);
    assert.equal(sent[0].movieScore,'narrated');
    assert.equal(sent[0].movieVoice,'qwen');
    assert.deepEqual(sent[0].files,[]);
  }
});

test('A fresh cinematic clip defaults to a recognized installed narrator and standard quality only',async()=>{
  for(const movieNarrator of ['qwen','am_michael','am_adam','af_heart','','unknown',undefined]){
    const home={...autoHome,movieNarrator,movieScores:movieNarrator==='am_adam'?[]:['drama']};
    const {el,click,sent}=await browser(new Map(),[],false,true,{home});
    const installed=!!movieNarrator&&movieNarrator!=='unknown';
    assert.equal(el('below').textContent.includes('Auto narrates cinematic clips'),installed);
    await click('comfy');await click('renderType','auto-movie');
    const html=el('chips').innerHTML;
    if(installed){
      assert.match(html,/value="narrated" selected/);
      assert.ok(html.includes('value="'+movieNarrator+'" selected'));
    }else{
      assert.match(html,/value="" selected>Automatic score/);
      assert.doesNotMatch(html,/renderMovieVoice/);
    }
    el('prompt').value='A lighthouse keeper spots a fishing boat.';
    await click('send');
    assert.equal(sent[0].movieQuality,'standard');
    assert.equal(sent[0].movieScore,installed?'narrated':undefined);
    assert.equal(sent[0].movieVoice,installed?movieNarrator:undefined);
  }
});

test('Rerendering an existing cinematic draft never overrides manual audio choices',async()=>{
  const track='Storm.wav';
  for(const [scores,choice] of [[['drama'],''],[[],''],[['drama'],'silent'],[['drama'],'drama'],[['drama'],track]]){
    const home={...autoHome,movieNarrator:'am_michael',movieScores:scores,files:[...autoHome.files,{name:track}]};
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home});
    await click('comfy');await click('renderType','auto-movie');
    const pick=(id,value)=>{el(id).value=value;el(id).onchange()};
    assert.match(el('chips').innerHTML,/value="am_michael" selected/);
    pick('renderSoundtrack',choice);
    pick('renderMovieQuality','wan');
    pick('movieShot1','first.webp');
    assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
    el('prompt').value='A solitary gull flies above the waves.';
    server.submitError='Reply lost';
    await click('send');
    assert.equal(sent[0].movieScore,choice&&choice!==track?choice:undefined);
    assert.equal(sent[0].movieVoice,undefined);
    assert.equal(sent[0].files.includes(track),choice===track);
    server.submitError='';
    await click('send');
    assert.deepEqual(sent[1],sent[0]);
    assert.match(el('chips').innerHTML,/value="narrated" selected[^]*value="am_michael" selected/);
  }
});

test('An attached WAV wins on entry and an installed voice change waits for a fresh clip',async()=>{
  const track='Seabirds.wav';
  const {el,click,sent,home,poll}=await browser(new Map(),[],false,true,
    {home:{...autoHome,movieNarrator:'qwen',files:[...autoHome.files,{name:track}]}});
  await click('use',track);await click('close');
  await click('comfy');await click('renderType','auto-movie');
  assert.match(el('chips').innerHTML,/value="Seabirds.wav" selected/);
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
  await click('detach','0');
  home.movieNarrator='af_heart';home.movieScores=['drama'];
  await poll().run();
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
  el('prompt').value='A ferry leaving a quiet harbor.';
  await click('send');
  assert.equal(sent[0].movieVoice,undefined);
  assert.match(el('chips').innerHTML,/value="narrated" selected[^]*value="af_heart" selected/);
  el('renderMovieVoice').value='am_adam';el('renderMovieVoice').onchange();
  home.movieNarrator='am_michael';home.movieScores=['suspense'];
  await poll().run();
  assert.match(el('chips').innerHTML,/value="am_adam" selected/);
});

test('A narrated clip offers four local voices and keys retries to the selected narrator',async()=>{
  const home={...autoHome,movieScores:['drama'],draftScope:'movie-voice-scope-1234'};
  const {el,click,sent,server}=await browser(new Map(),[],false,true,{home});
  await click('comfy');await click('renderType','auto-movie');
  const choose=(id,value)=>{el(id).value=value;el(id).onchange()};
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
  choose('renderSoundtrack','narrated');
  const options=el('chips').innerHTML;
  assert.match(options,/Narrator[^]*id="renderMovieVoice"[^]*value="qwen" selected>Qwen3-TTS · Dramatic trailer \(TTS-Audio-Suite\)/);
  for(const [id,label] of [['af_heart','Heart'],['am_michael','Michael'],['am_adam','Adam']]){
    assert.ok(options.includes('value="'+id+'" >Geeky Kokoro · '+label));
  }
  el('prompt').value='A ship appears through the fog.';el('prompt').oninput();
  server.submitError='Lost reply';
  for(const id of ['qwen','af_heart','am_michael','am_adam']){
    choose('renderMovieVoice',id);
    await click('send');await click('send');
    assert.equal(sent.at(-1).movieVoice,id);
    assert.equal(sent.at(-1).movieScore,'narrated');
    assert.deepEqual(sent.at(-1),sent.at(-2));
  }
  assert.equal(new Set(sent.map(body=>body.requestId)).size,4);
  choose('renderMovieVoice','invalid');
  choose('renderMovieQuality','wan');
  assert.match(el('chips').innerHTML,/value="am_adam" selected/);
  choose('renderSoundtrack','drama');
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieVoice/);
  choose('renderMovieVoice','am_michael');
  await click('send');
  assert.equal(sent.at(-1).movieScore,'drama');
  assert.equal(Object.hasOwn(sent.at(-1),'movieVoice'),false);
  choose('renderSoundtrack','narrated');
  assert.match(el('chips').innerHTML,/value="qwen" selected/);
});

test('Leaving Cinematic clip drops advanced settings and ignores stale audio and quality controls',async()=>{
  const {el,click,sent}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');await click('renderType','auto-movie');
  const audio=el('renderSoundtrack'),quality=el('renderMovieQuality');
  audio.value='narrated';audio.onchange();
  const narrator=el('renderMovieVoice');
  narrator.value='af_heart';narrator.onchange();
  quality.value='ltx';quality.onchange();
  await click('renderType','auto-video');
  assert.doesNotMatch(el('chips').innerHTML,/renderMovieQuality|renderSoundtrack|renderMovieVoice/);
  audio.onchange();quality.onchange();narrator.onchange();
  await click('renderType','auto-movie');
  assert.doesNotMatch(el('chips').innerHTML,/value="(?:narrated|ltx)" selected/);
  audio.value='sound';audio.onchange();
  quality.value='unavailable';quality.onchange();
  el('prompt').value='A sailor at sea in a storm.';
  await click('send');
  assert.equal(sent[0].movieScore,undefined);
  assert.equal(sent[0].movieQuality,'standard');
  assert.equal(sent[0].movieVoice,undefined);
});

test('Cinematic clip takes a long story and one optional WAV, with playback and download bound to this job',async()=>{
  const track='Rain & thunder.WAV',id='a'.repeat(24),output='Relay-render-'+id+'.mp4';
  const home={...autoHome,files:[...autoHome.files,{name:track,size:182,ts:100}]};
  const {el,click,sent,server,calls}=await browser(new Map(),[],false,true,{home});
  await click('comfy');
  await click('renderType','auto-video');
  el('renderSeconds').value='10';el('renderSeconds').onchange();
  await click('renderType','auto-movie');
  const choices=el('chips').innerHTML;
  assert.match(choices,/Cinematic clip \(30s\)/);
  assert.match(choices,/Soundtrack[^]*Silent[^]*Rain &amp; thunder\.WAV/);
  assert.doesNotMatch(choices,/Automatic score/);
  assert.doesNotMatch(choices,/renderSeconds|renderFrame|report\.txt/);
  assert.doesNotMatch(choices.split('<details')[0],/still\.JPEG/);
  assert.match(el('below').textContent,/screenplay.*WAV/);
  const select=value=>{el('renderSoundtrack').value=value;el('renderSoundtrack').onchange()};
  select('report.txt');select('missing.wav');
  assert.doesNotMatch(el('chips').innerHTML,/data-do="detach"/);
  select(track);select('');
  assert.doesNotMatch(el('chips').innerHTML,/data-do="detach"/);
  select(track);
  const story='The lights flicker above an empty station. '.repeat(120);
  el('prompt').value=story;
  server.job={id,mode:'comfy',option:'auto-movie',state:'done',output,answer:'Premise for a new thriller'};
  await click('send');
  assert.equal(sent.length,1);
  assert.equal(sent[0].option,'auto-movie');
  assert.equal(sent[0].prompt,story.trim());
  assert.deepEqual(sent[0].files,[track]);
  assert.equal(sent[0].movieScore,undefined);
  assert.equal(sent[0].shotFrames,undefined);
  assert.equal(sent[0].videoSeconds,undefined);
  assert.equal(sent[0].generateFrame,undefined);
  const html=el('page').innerHTML;
  assert.match(html,/Cinematic clip \(30s\)[^]*Premise for a new thriller/);
  assert.ok(html.includes('data-do="playRender" data-id="'+output+'"'));
  assert.ok(html.includes('data-do="download" data-id="'+output+'"'));
  await click('playRender',output);
  assert.equal(calls.find(c=>c.path==='/api/download').body.name,output);
  assert.match(el('dialogbody').innerHTML,/<video .*controls playsinline/);
  assert.doesNotMatch(el('dialogbody').innerHTML,/\b(?:muted|loop)\b/);
  await click('close');
  assert.deepEqual(server.revoked,server.urls);
  server.job.output='Relay-render-'+'b'.repeat(24)+'.mp4';
  await click('chat','another');
  assert.doesNotMatch(el('page').innerHTML,/data-do="playRender"|Download video/);
});

test('Cinematic clip defaults to no soundtrack and rejects unsupported attachments',async()=>{
  const {el,click,sent}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');
  await click('renderType','auto-movie');
  el('prompt').value='A lonely lighthouse keeper sees a ship.';
  await click('use','report.txt');
  await click('close');
  await click('send');
  assert.equal(sent.length,0);
  assert.match(el('snack').textContent,/one WAV/);
  await click('detach','0');
  await click('send');
  assert.deepEqual(sent[0].files,[]);
  assert.equal(sent[0].shotFrames,undefined);
  assert.equal(sent[0].movieScore,undefined);
});

test('Cinematic shot references preserve gaps, file changes, reuses and an optional soundtrack',async()=>{
  const home={...autoHome,files:[...autoHome.files,{name:'rain.wav'},{name:'wind.wav'}]};
  const {el,click,sent}=await browser(new Map(),[],false,true,{home});
  await click('comfy');
  await click('renderType','auto-movie');
  const choices=el('chips').innerHTML;
  assert.match(choices,/<details id="movieShots"[^>]*>[^]*Shot references \(0\/6\)/);
  assert.doesNotMatch(choices,/<details id="movieShots"[^>]*open/);
  assert.equal(choices.match(/id="movieShot[0-5]"/g).length,6);
  assert.match(choices,/Title: [^]*Premise: [^]*Shot 1: [^]*Shot 5: /);
  assert.match(choices,/Shot 6 \(optional\)[^]*Shot 6: [^]*2\.5 seconds each[^]*30 seconds/);
  assert.doesNotMatch(choices,/reuseMovie/);
  const shots=choices.split('<details')[1];
  assert.match(shots,/frame &amp; sky\.png/);
  assert.doesNotMatch(shots,/rain\.wav|wind\.wav|report\.txt/);
  const select=(id,value)=>{el(id).value=value;el(id).onchange()};
  el('movieShots').open=true;el('movieShots').ontoggle();
  select('renderSoundtrack','rain.wav');
  select('movieShot0','wind.wav');select('movieShot0','missing.png');
  select('movieShot1','still.JPEG');select('movieShot3','still.JPEG');
  select('movieShot2','first.webp');select('movieShot2','');
  select('movieShot4','first.webp');select('movieShot4','frame & sky.png');
  select('renderSoundtrack','wind.wav');
  assert.match(el('chips').innerHTML,/<details id="movieShots"[^>]*open[^]*Shot references \(3\/6\)/);
  assert.equal(el('chips').innerHTML.match(/data-do="detach"/g).length,3);
  el('prompt').value='A courier waits at the ferry dock.';
  await click('send');
  assert.deepEqual(sent[0].files,['still.JPEG','frame & sky.png','wind.wav']);
  assert.deepEqual(sent[0].shotFrames,['','still.JPEG','','still.JPEG','frame & sky.png']);
  assert.match(el('chips').innerHTML,/Shot references \(0\/6\)/);
  assert.doesNotMatch(el('chips').innerHTML,/<details id="movieShots"[^>]*open/);
});

test('Cinematic upload accepts five shots plus one WAV and keeps the other four-file limits',async()=>{
  const {el,click,sent,uploads}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');
  await click('renderType','auto-movie');
  const picker=el('pick'),names=['a.png','b.jpg','c.webp','d.png','e.png'];
  picker.files=['wind.wav',...names].map(name=>({name,size:200}));
  await picker.onchange();
  assert.equal(uploads.length,6);
  assert.match(el('chips').innerHTML,/Shot references \(5\/6\)/);
  picker.files=[{name:'extra.png',size:10},{name:'another.png',size:10}];
  await picker.onchange();
  assert.equal(uploads.length,6);
  assert.match(el('snack').textContent,/six PNG/);
  el('prompt').value='A city awakens before dawn.';
  await click('choose','chat');
  await click('send');
  assert.equal(sent.length,0);
  assert.match(el('snack').textContent,/four files/);
  await click('comfy');
  await click('renderType','auto-movie');
  await click('send');
  assert.deepEqual(sent[0].files,['wind.wav',...names]);
  assert.deepEqual(sent[0].shotFrames,names);
});

test('An explicit sixth storyboard shot accepts its own reference and a WAV alongside the first five',async()=>{
  const {el,click,sent,uploads}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');
  await click('renderType','auto-movie');
  const frames=['a.png','b.jpg','c.webp','d.png','e.png','f.jpeg'];
  el('pick').files=[...frames,'wind.wav'].map(name=>({name,size:200}));
  await el('pick').onchange();
  assert.equal(uploads.length,7);
  assert.match(el('chips').innerHTML,/Shot references \(6\/6\)/);
  el('prompt').value='Title: Midnight\nPremise: A messenger tracks down a missing ferry.\n'+
    frames.slice(0,5).map((name,i)=>'Shot '+(i+1)+': A red light blinks on pier number '+(i+1)+'.').join('\n');
  await click('send');
  assert.match(el('snack').textContent,/Shot 6:/);
  assert.equal(sent.length,0);
  el('prompt').value+='\nShot 6: Headlights appear along the edge of the pier.';
  await click('send');
  assert.deepEqual(sent[0].files,[...frames,'wind.wav']);
  assert.deepEqual(sent[0].shotFrames,frames);
  assert.equal(sent[0].videoSeconds,undefined);
});

test('Copy storyboard uses the private text returned for a finished movie and omits unavailable controls',async()=>{
  const copied=[],clipboard={writeText:async text=>copied.push(text)};
  const {el,click,server}=await browser(new Map(),[],false,true,{home:autoHome,clipboard});
  const id='a'.repeat(24),output='Relay-render-'+id+'.mp4';
  const storyboard='Title: Night Lights\nPremise: A lost signal.\nShot 1: A silhouette crosses a private archway.\n';
  server.job={id,topic:'one',mode:'comfy',option:'auto-movie',state:'done',output,storyboard,answer:'The cut is ready.'};
  await click('chat','one');
  assert.match(el('page').innerHTML,/Play clip[^]*data-do="copyStoryboard"[^]*Copy storyboard[^]*Download video/);
  assert.doesNotMatch(el('page').innerHTML,/private archway/);
  await click('copyStoryboard',id);
  assert.deepEqual(copied,[storyboard]);
  assert.match(el('snack').textContent,/Storyboard copied/);
  for(const changed of [{storyboard:undefined},{storyboard:'   '},{output:''},{state:'failed'},{branched:true}]){
    server.job={...server.job,storyboard,output,state:'done',...changed};
    await click('chat','one');
    assert.doesNotMatch(el('page').innerHTML,/copyStoryboard|Copy storyboard/);
    await click('copyStoryboard',id);
    assert.equal(copied.length,1);
  }
});

test('Movie reuse is scoped to the latest saved movie in this chat and included in retry identity',async()=>{
  const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:autoHome});
  const movie=(letter,topic='one')=>{
    const id=letter.repeat(24);
    return {id,topic,mode:'comfy',option:'auto-movie',output:'Relay-render-'+id+'.mp4',
      state:'done',events:[],files:[],created:1000,prompt:'A bird lands on a pier.'};
  };
  const latest=movie('b');
  server.messages=[movie('a'),latest,{...movie('c'),state:'failed'},movie('d','other'),
    {...movie('e'),output:''},{...movie('f'),option:'auto-video'}];
  await click('chat','one');
  await click('comfy');await click('renderType','auto-movie');
  assert.match(el('chips').innerHTML,/id="reuseMovie"[^>]*>[^]*Reuse matching shots from the previous movie in this chat/);
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"[^>]*checked/);
  el('prompt').value='Change the ending.';
  server.submitError='Reply lost';
  await click('send');
  assert.equal(sent[0].reuseMovie,undefined);
  el('reuseMovie').checked=true;el('reuseMovie').onchange();
  await click('send');
  assert.equal(sent[1].reuseMovie,latest.id);
  assert.notEqual(sent[0].requestId,sent[1].requestId);
  server.submitError='';
  await click('send');
  assert.deepEqual(sent[2],sent[1]);
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"[^>]*checked/);
  el('reuseMovie').checked=true;el('reuseMovie').onchange();
  await click('chat','second');
  await click('comfy');await click('renderType','auto-movie');
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"/);
  el('prompt').value='A brand new movie.';
  await click('send');
  assert.equal(sent[3].reuseMovie,undefined);
});

test('Reuse requires the same quality as the last finished movie and resets on a model change',async()=>{
  const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:autoHome});
  const movie=(id,movieQuality)=>({id,topic:'one',mode:'comfy',option:'auto-movie',movieQuality,
    output:'Relay-render-'+id+'.mp4',state:'done',events:[],files:[],created:1000,prompt:'A ship at sea.'});
  const latest=movie('b'.repeat(24),'ltx');
  server.messages=[movie('a'.repeat(24)),latest];
  await click('chat','one');await click('comfy');await click('renderType','auto-movie');
  const quality=value=>{el('renderMovieQuality').value=value;el('renderMovieQuality').onchange()};
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"/);
  quality('ltx');
  assert.match(el('chips').innerHTML,/id="reuseMovie"/);
  el('reuseMovie').checked=true;el('reuseMovie').onchange();
  el('prompt').value='Change the final shot.';
  server.submitError='Reply lost';
  await click('send');
  assert.equal(sent[0].reuseMovie,latest.id);
  quality('wan');
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"/);
  el('reuseMovie').onchange();
  await click('send');
  assert.equal(sent[1].movieQuality,'wan');
  assert.equal(sent[1].reuseMovie,undefined);
  quality('ltx');
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"[^>]*checked/);
  await click('send');
  assert.equal(sent[2].reuseMovie,undefined);
});

test('Installed LTX reuses only LTX shots until Standard is explicitly selected for a Standard cut',async()=>{
  for(const movieQuality of ['ltx','standard',undefined]){
    const {el,click,server,sent}=await browser(new Map(),[],false,true,{home:{...autoHome,movieDefaultQuality:'ltx'}});
    const id='d'.repeat(24);
    server.messages=[{id,topic:'one',mode:'comfy',option:'auto-movie',movieQuality,
      output:'Relay-render-'+id+'.mp4',state:'done',events:[],files:[],created:1000,prompt:'A ship at sea.'}];
    await click('chat','one');await click('comfy');await click('renderType','auto-movie');
    if(movieQuality!=='ltx'){
      assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"/);
      el('renderMovieQuality').value='';el('renderMovieQuality').onchange();
    }
    assert.match(el('chips').innerHTML,/id="reuseMovie"/);
    el('reuseMovie').checked=true;el('reuseMovie').onchange();
    el('prompt').value='Change the final shot.';
    await click('send');
    assert.equal(sent[0].movieQuality,movieQuality||'standard');
    assert.equal(sent[0].reuseMovie,id);
  }
});

test('Wan Full and Wan Cinematic cannot reuse each other’s renders at the same resolution',async()=>{
  const {el,click,server}=await browser(new Map(),[],false,true,{home:autoHome});
  const id='c'.repeat(24);
  server.messages=[{id,topic:'one',mode:'comfy',option:'auto-movie',movieQuality:'wan-full',
    output:'Relay-render-'+id+'.mp4',state:'done',events:[],files:[],created:1000,prompt:'A ship at sea.'}];
  await click('chat','one');await click('comfy');await click('renderType','auto-movie');
  const quality=value=>{el('renderMovieQuality').value=value;el('renderMovieQuality').onchange()};
  quality('wan-full');
  assert.match(el('chips').innerHTML,/id="reuseMovie"/);
  quality('wan');
  assert.doesNotMatch(el('chips').innerHTML,/id="reuseMovie"/);
});

test('Detaching a reused movie image clears its shots, and switching modes never sends old references',async()=>{
  const {el,click,sent}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');
  await click('renderType','auto-movie');
  for(const [i,value] of [[0,'still.JPEG'],[2,'still.JPEG'],[4,'first.webp']]){
    const picker=el('movieShot'+i);
    picker.value=value;picker.onchange();
  }
  await click('detach','0');
  assert.match(el('chips').innerHTML,/Shot references \(1\/6\)/);
  assert.equal(el('chips').innerHTML.match(/value="first\.webp" selected/g).length,1);
  assert.doesNotMatch(el('chips').innerHTML,/value="still\.JPEG" selected/);
  await click('renderType','auto-animate');
  el('prompt').value='Clouds move.';
  await click('send');
  assert.deepEqual(sent[0].files,['first.webp']);
  assert.equal(sent[0].option,'auto-animate');
  assert.equal(sent[0].shotFrames,undefined);
});

test('Stopped movies resume the same job, and removed files prevent resume',async()=>{
  const {el,click,calls,server,sent}=await browser(new Map(),[],false,true,{home:autoHome});
  const id='c'.repeat(24);
  for(const state of ['cancelled','failed']){
    server.job={id,state,mode:'comfy',option:'auto-movie'};
    await click('chat',state);
    assert.match(el('page').innerHTML,/data-do="retry"[^>]+>[^]*Resume movie/);
    assert.doesNotMatch(el('page').innerHTML,/Retry in new chat|Play clip/);
  }
  await click('retry',id);
  assert.deepEqual(calls.find(c=>c.path==='/api/action').body,{action:'retry',allowChat:false,id});
  assert.equal(sent.length,0);
  server.job.removedMedia=true;
  await click('chat','removed');
  assert.doesNotMatch(el('page').innerHTML,/Resume movie|data-do="retry"/);
});

test('Image to video identifies the latest eligible frame in this chat and allows an explicit fresh frame',async()=>{
  const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:autoHome});
  const turn={mode:'chat',topic:'one',state:'done',files:['still.JPEG'],events:[],created:1000,prompt:'Analyze'};
  server.messages=[turn,{...turn,output:'frame & sky.png'},{...turn,frameEligible:false},{...turn,topic:'two'}];
  await click('chat','one');
  await click('comfy');
  await click('renderType','auto-animate');
  assert.match(el('chips').innerHTML,/selected>Latest in this chat · frame &amp; sky.png/);
  assert.match(el('prompt').placeholder,/this image move/);
  el('renderFrame').value='';el('renderFrame').onchange();
  el('prompt').value='An entirely new scene';
  await click('send');
  assert.deepEqual(sent[0].files,[]);
  assert.equal(sent[0].generateFrame,true);
  assert.match(el('chips').innerHTML,/selected>Latest in this chat/);
  el('prompt').value='Pan left';
  await click('send');
  assert.equal(sent[1].generateFrame,undefined);
  assert.equal(sent[1].topic,'one');
  await click('new');
  assert.doesNotMatch(el('chips').innerHTML,/Latest in this chat/);
  for(const files of [['gone.png'],['first.webp','still.JPEG']]){
    server.messages=[turn,{...turn,files,state:'failed'}];
    await click('chat','one');
    el('prompt').value='Animate this';
    await click('send');
    assert.equal(sent.length,2);
    assert.match(el('snack').textContent,/unavailable|Choose one/);
  }
});

test('A fresh screenshot remains selected before Relay Files refreshes, and oversized prompts keep the draft',async()=>{
  const {el,click,sent,paste,uploads}=await browser(new Map(),[],false,true,{home:autoHome});
  await click('comfy');
  await click('renderType','auto-animate');
  const file={type:'image/png',name:'',size:123};
  assert.ok(await paste({files:[file]}));
  assert.match(el('chips').innerHTML,/<option value="Screenshot-\d+\.png" selected>/);
  el('prompt').value='X'.repeat(4001);
  await click('send');
  assert.equal(sent.length,0);
  assert.equal(el('prompt').value.length,4001);
  assert.match(el('snack').textContent,/4,000/);
  el('prompt').value='Pan to the right';
  await click('send');
  assert.deepEqual(sent[0].files,[uploads[0].name]);
});

test('Automatic rendering rejects unrelated attachments and keeps trusted custom workflows available',async()=>{
  const {el,click,sent}=await browser(new Map(),['scene.json'],false,true,{home:autoHome});
  await click('choose','comfy');
  await click('use','report.txt');
  await click('close');
  el('prompt').value='Draw the night sky';
  await click('send');
  await click('renderType','auto-animate');
  await click('send');
  assert.equal(sent.length,0);
  assert.equal(el('prompt').value,'Draw the night sky');
  await click('detach','0');
  await click('customWorkflow');
  assert.match(el('dialogbody').innerHTML,/scene.json/);
  el('flow').value='scene.json';
  await click('flow');
  assert.equal(el('clock').disabled,false);
  assert.equal(el('linkChats').disabled,false);
  assert.match(el('below').textContent,/Review the prompt/);
  await click('send');
  assert.equal(sent[0].option,'scene.json');
});

test('Personal starts in Auto and remembers an explicit tool only inside the selected chat',async()=>{
  const storage=new Map([['relay.mode','agent']]);
  const launch={home:{...projectHome('owner'),...autoHome}};
  const {el,click,sent}=await browser(storage,[],false,true,launch);
  assert.match(el('mode').innerHTML,/Auto/);
  await click('modes');
  assert.match(el('dialogbody').innerHTML,/Automatic routing.*[\s\S]*Choose a tool for this chat/);
  await click('choose','agent');
  el('prompt').value='Count these items';
  await click('send');
  assert.equal(sent[0].mode,'agent');
  assert.match(el('mode').innerHTML,/Agent/);
  await click('new');
  assert.match(el('mode').innerHTML,/Auto/);
  await click('chat','one');
  assert.match(el('mode').innerHTML,/Agent/);
  const reloaded=await browser(storage,[],false,true,launch);
  assert.match(reloaded.el('mode').innerHTML,/Auto/);
  await reloaded.click('chat','one');
  assert.match(reloaded.el('mode').innerHTML,/Agent/);
  await reloaded.click('choose','chat');
  assert.match(reloaded.el('mode').innerHTML,/Auto/);
  assert.equal(storage.has('relay.override.one'),false);
});

test('Chat auto-routing supports existing Relay Files and draft receipts without choosing a tool',async()=>{
  const {el,click,sent}=await browser(new Map(),[],false,true,{home:{...projectHome('owner'),...autoHome}});
  assert.equal(el('prompt').placeholder,'Ask Relay...');
  assert.match(el('below').textContent,/Bing or Wikipedia.*Relay Files.*drafts.*ComfyUI.*GB/);
  assert.match(el('below').textContent,/Auto can send public queries to Bing or Wikipedia and read public HTTPS pages.*Europe PMC.*PubMed Central.*Deep research on/);
  await click('use','still.JPEG');
  await click('close');
  el('prompt').value='Animate this image';
  await click('send');
  assert.equal(sent[0].autoRoute,true);
  assert.equal(sent[0].mode,'chat');
  assert.deepEqual(sent[0].files,['still.JPEG']);
  assert.ok(sent[0].requestId);
  await click('choose','agent');
  el('prompt').value='Open Firefox';
  await click('send');
  assert.equal(sent[1].autoRoute,undefined);
});

test('A Personal Chat profile accompanies ordinary requests without suppressing routing',async()=>{
  const token={kind:'writer',revision:3,memoryRevision:0};
  const home={...projectHome('owner'),...autoHome,assistantProfile:{...token,count:1}};
  for(const prompt of ['Which words are adjectives?', 'Open Firefox', 'Create an Excel spreadsheet']){
    const {el,click,sent}=await browser(new Map(),[],false,true,{home,picker:{draft:'unused'}});
    assert.match(el('chips').innerHTML,/Writer · 1 reference/);
    el('prompt').value=prompt;
    await click('send');
    assert.equal(sent.length,1);
    assert.equal(sent[0].autoRoute,true);
    assert.deepEqual(sent[0].assistantProfile,token);
    assert.equal(sent[0].draft,undefined);
    assert.equal(sent[0].mode,'chat');
    assert.match(sent[0].requestId,/^[0-9a-f]{32}$/);
  }
});

test('A PC file grant keeps automatic tools and stable Office request IDs while explicit targets stay in Chat',async()=>{
  const launch={home:autoHome,hasGrant:true,auto:true,picker:{draft:'existingGrant'}};
  for(const type of ['Word document','Excel spreadsheet','PowerPoint slides']){
    const {el,click,sent,server}=await browser(new Map(),[],false,true,launch);
    assert.match(el('below').textContent,/Files save automatically.*Bing or Wikipedia.*Relay Files/);
    el('prompt').value='Create a '+type;
    server.submitError='No response';
    await click('send');
    server.submitError='';
    await click('send');
    assert.equal(sent.length,2);
    assert.equal(sent[0].autoRoute,true);
    assert.equal(sent[0].draft,'existingGrant');
    assert.match(sent[0].requestId,/^[0-9a-f]{32}$/);
    assert.equal(sent[1].requestId,sent[0].requestId);
    assert.equal(server.confirmations,undefined);
  }
  const {el,click,sent,targets}=await browser(new Map(),[],false,true,launch);
  const target={root:'folder',path:'report.txt'};
  targets.push(target);
  await click('choose','chat');
  assert.match(el('below').textContent,/selected PC files/);
  assert.doesNotMatch(el('prompt').placeholder,/search the web/);
  el('prompt').value='Create a Word document';
  await click('send');
  assert.equal(sent[0].autoRoute,undefined);
  assert.deepEqual(sent[0].targets,[target]);
});

test('Older, named, paired and offline sessions never opt in to automatic tools',async()=>{
  for(const [pc,home] of [[true,{}],[true,{...autoHome,...projectHome()}],[false,autoHome],[true,{...autoHome,offline:true}]]){
    const {el,click,sent}=await browser(new Map(),[],false,pc,{home});
    assert.doesNotMatch(el('page').innerHTML,/Create an image or video/);
    assert.doesNotMatch(el('prompt').placeholder,/search the web/);
    if(!pc||home.offline||home.workspace)assert.doesNotMatch(el('below').textContent,/Wikimedia Commons/);
    el('prompt').value='Make a video';
    await click('send');
    assert.equal(sent[0].autoRoute,undefined);
  }
});

test('Chat requests one-time desktop access only when the server requires it and preserves cancelled drafts',async()=>{
  for(const choice of ['allow','cancel','granted']){
    const {el,click,sent,server}=await browser(new Map(),[],false,true,{home:{...projectHome('owner'),...autoHome}});
    if(choice!=='granted')server.submissions=[{needsDesktop:true}];
    server.confirm=()=>choice==='allow';
    server.job={id:'job',mode:'desktop',state:'done'};
    el('prompt').value='Open Firefox';
    await click('send');
    assert.equal(sent[0].autoRoute,true);
    assert.equal(sent[0].allowDesktopOnce,undefined);
    assert.equal(server.confirmations?.length||0,choice==='granted'?0:1);
    if(choice!=='granted')assert.match(server.confirmations[0],/entire desktop for this request.*click and type.*Escape/);
    assert.equal(sent.length,choice==='allow'?2:1);
    if(choice==='allow')assert.deepEqual(sent[1],{...sent[0],allowDesktopOnce:true,allowDesktopEpoch:'first'});
    assert.equal(el('prompt').value,choice==='cancel'?'Open Firefox':'');
    assert.equal(el('send').disabled,false);
  }
});

test('A late desktop request cannot elevate a changed prompt, page or desktop session',async()=>{
  for(const change of ['prompt','page','epoch','during-confirm']){
    const {el,click,sent,server,home}=await browser(new Map(),[],false,true,{home:autoHome});
    let resolve;
    server.submissions=[new Promise(r=>resolve=r)];
    server.confirm=()=>{if(change==='during-confirm')el('prompt').value='Edited';return true};
    el('prompt').value='Open Firefox';
    const pending=click('send');
    await settle();
    if(change==='prompt')el('prompt').value='Edited';
    if(change==='page')await click('tasks');
    if(change==='epoch'){home.desktopEpoch='another';await click('refreshComfy')}
    resolve({needsDesktop:true});
    await pending;
    assert.equal(sent.length,1,change);
    assert.equal(server.confirmations?.length||0,change==='during-confirm'?1:0,change);
    if(change==='prompt'||change==='during-confirm')assert.equal(el('prompt').value,'Edited');
  }
});

test('launch cannot become a saved mode', async () => {
  const page = await browser(new Map([['relay.mode','launch']]));
  await page.check('chat');
});

test('Desktop offers a refreshable PC window picker and remembers only the mode', async () => {
  const storage=new Map();
  const {el,click,check,server,sent,home}=await browser(storage);
  home.model='';
  await click('pc');
  assert.match(el('dialogbody').innerHTML,/data-id="desktop"/);
  await click('taskmode','desktop');
  assert.match(el('desktopWindows').innerHTML,/No windows/);
  server.windows=[{id:'opaque-0',name:'Editor <one>'},{id:'opaque-1',name:'Sheet'}];
  await click('desktopPicker');
  assert.match(el('desktopWindows').innerHTML,/Editor &lt;one&gt;/);
  assert.doesNotMatch(el('desktopWindows').innerHTML,/opaque-/);
  const pick=window=>el('desktopWindows').onclick({target:{closest:()=>({dataset:{window}})}});
  pick('0');
  assert.match(el('chips').innerHTML,/Editor &lt;one&gt;/);
  await click('desktopPicker');
  assert.match(el('chips').innerHTML,/Choose desktop access/);
  pick('0');
  await check('desktop');
  el('prompt').value='Read the heading.';
  await click('send');
  assert.deepEqual(sent[0],{prompt:'Read the heading.',mode:'desktop',window:'opaque-0',topic:''});
  assert.match(el('chips').innerHTML,/Editor &lt;one&gt;/);
  await click('desktopPicker');
  pick('1');
  el('prompt').value='What is selected?';
  await click('send');
  assert.deepEqual(sent[1],{prompt:'What is selected?',mode:'desktop',window:'opaque-1',topic:'one'});
  await click('new');
  assert.match(el('chips').innerHTML,/Choose desktop access/);
  el('prompt').value='Keep this draft.';
  await click('send');
  assert.equal(sent.length,2);
  assert.equal(el('prompt').value,'Keep this draft.');
  assert.equal(storage.get('relay.mode'),'desktop');
  assert.doesNotMatch(JSON.stringify([...storage]),/opaque-|Sheet|Editor/);
  const restored=await browser(storage);
  await restored.check('desktop');
  assert.match(restored.el('chips').innerHTML,/Choose desktop access/);
});

test('a paired phone cannot restore, choose or list Desktop windows', async () => {
  const {click,check,calls,el,server}=await browser(new Map([['relay.mode','desktop']]),[],false,false);
  await check('chat');
  assert.doesNotMatch(el('page').innerHTML,/Use ComfyUI/);
  for(const name of ['modes','pc']){
    await click(name);
    assert.doesNotMatch(el('dialogbody').innerHTML,/data-id="(desktop|comfy)"/);
  }
  await click('choose','desktop');
  await click('desktopPicker');
  await check('chat');
  assert.ok(!calls.some(c=>c.path==='/api/desktop_windows'));
  server.desktopAccess={id:'abc',name:'Private',auto:true,scope:'entire'};
  await click('chat','one');
  assert.doesNotMatch(el('chips').innerHTML,/Private|desktopToggle|desktopRevoke|Entire desktop/);
  await click('desktopRevoke');
  assert.ok(!calls.some(c=>c.path==='/api/desktop_access'));
});

const desktopPermit={id:'editor-1',name:'Editor <one>',auto:true};
const entirePermit={id:'all-2',name:'Entire desktop',auto:true,scope:'entire'};

test('Desktop recovery methods can be checked and cleared without granting or revoking access',async()=>{
  const {click,el,server,home,sent,calls}=await browser(new Map([['relay.mode','desktop']]), [], false, true, {home:{desktopMethods:true}});
  home.items=[{topic:'one',modified:1,state:'done'}];
  server.job={mode:'desktop',state:'done'};
  server.desktopAccess=entirePermit;
  await click('chat','one');
  await click('desktopPicker');
  assert.match(el('dialogbody').innerHTML,/What worked in this chat/);
  assert.equal(calls.filter(c=>c.path==='/api/learning').length,0);
  server.practice={enabled:true,methods:{plan:'concise',browser:'graphics',editor:'invented'}};
  await el('desktopMethods').onclick();
  assert.match(el('methodSummary').textContent,/shorter plan/);
  assert.match(el('methodSummary').textContent,/Windows Graphics Capture/);
  assert.doesNotMatch(el('methodSummary').textContent,/invented/);
  assert.equal(el('clearDesktopMethods').hidden,false);
  server.practice={enabled:true,methods:{}};
  await el('clearDesktopMethods').onclick();
  assert.equal(el('clearDesktopMethods').hidden,true);
  assert.match(el('methodSummary').textContent,/Access is unchanged/);
  assert.deepEqual(calls.filter(c=>c.path==='/api/learning').map(c=>c.body),
    [{op:'desktop_status',topic:'one'},{op:'desktop_clear',topic:'one'}]);
  assert.equal(calls.filter(c=>c.path==='/api/desktop_access').length,0);
  assert.equal(sent.length,0);
});

test('Delayed desktop lessons stay out of another dialog',async()=>{
  const {click,el,server,home}=await browser(new Map([['relay.mode','desktop']]), [], false, true, {home:{desktopMethods:true}});
  home.items=[{topic:'one',modified:1,state:'done'}];
  server.job={mode:'desktop',state:'done'};
  server.desktopAccess=entirePermit;
  await click('chat','one');
  await click('desktopPicker');
  let finish;
  server.practice=new Promise(resolve=>{finish=resolve});
  const pending=el('desktopMethods').onclick();
  await click('close');
  finish({enabled:true,methods:{plan:'concise'}});
  await pending;
  assert.doesNotMatch(el('methodSummary').textContent,/shorter plan/);
});
const chooseWindow=(el,index=0)=>el('desktopWindows').onclick({target:{closest:()=>({dataset:{window:String(index)}})}});

test('launcher reuses a valid PC sign-in and only signs in again after a 401',async()=>{
  for(const expired of [false,true]){
    const storage=new Map();
    const {calls}=await browser(storage,[],false,true,{hash:'#join=1234567890',expired});
    assert.equal(storage.get('relay.device'),expired?'new-login':'fake');
    assert.equal(calls.filter(c=>c.path==='/api/login').length,expired?1:0);
    assert.equal(calls.filter(c=>c.path==='/api/home').length,expired?2:1);
  }
});

test('a fresh chat saves permission only on the first explicit send',async()=>{
  const storage=new Map();
  const {click,el,server,sent,calls}=await browser(storage);
  await click('choose','desktop');
  assert.match(el('dialogbody').innerHTML,/Allow and remember full access/);
  await el('desktopRemember').onclick();
  assert.match(el('below').textContent,/will be saved/);
  assert.equal(calls.filter(c=>c.path==='/api/desktop_access').length,0);
  server.desktopAccess={...entirePermit,remembered:true};
  server.job={mode:'desktop',state:'done'};
  el('prompt').value='Open Calculator';
  await click('send');
  assert.equal(sent[0].desktopRemember,true);
  assert.match(el('below').textContent,/saved for this chat/);
  el('prompt').value='Switch to Calculator';
  await click('send');
  assert.equal(sent[1].desktopAuto,'continue');
  assert.ok(!('desktopRemember' in sent[1]));
  assert.doesNotMatch(JSON.stringify([...storage]),/all-2|desktopRemember|desktopScope|desktopAccess|desktopAuto/);
});

test('an existing Desktop chat can save access without replay and refresh its token after restart',async()=>{
  const {click,el,server,home,sent,calls,poll}=await browser(new Map([['relay.mode','desktop']]));
  home.items=[{topic:'one',modified:1,state:'done'}];
  server.job={mode:'desktop',state:'done'};
  await click('chat','one');
  await click('desktopPicker');
  await el('desktopRemember').onclick();
  assert.equal(sent.length,0);
  assert.deepEqual(calls.find(c=>c.path==='/api/desktop_access').body,
    {op:'remember',topic:'one',desktopScope:'entire',desktopAuto:true});
  assert.match(el('below').textContent,/saved for this chat/);
  home.desktopEpoch='another-boot';
  server.desktopAccess={...entirePermit,id:'new-id',remembered:true};
  await poll().run();
  el('prompt').value='Open Notepad';
  await click('send');
  assert.deepEqual(sent[0],{mode:'desktop',prompt:'Open Notepad',topic:'one',window:'new-id',desktopAuto:'continue',desktopScope:'entire'});
  await click('desktopToggle');
  assert.equal(server.desktopAccess,null);
  assert.doesNotMatch(el('below').textContent,/saved for this chat/);
});

test('Entire desktop can launch from an empty window list and continues only in the authorized chat',async()=>{
  const storage=new Map();
  const {click,el,server,sent,calls}=await browser(storage);
  await click('choose','desktop');
  assert.match(el('dialogbody').innerHTML,/Allow entire desktop for this chat/);
  assert.match(el('dialogbody').innerHTML,/read open windows, launch and switch apps/);
  assert.match(el('desktopWindows').innerHTML,/No windows/);
  await el('desktopEntire').onclick();
  assert.match(el('chips').innerHTML,/Entire desktop/);
  assert.match(el('chips').innerHTML,/Full access · Turn off/);
  assert.match(el('below').textContent,/Ctrl\+Shift\+F8/);
  assert.equal(sent.length,0);
  server.desktopAccess=entirePermit;
  server.job={mode:'desktop',state:'done'};
  el('prompt').value='Open Calculator.';
  await click('send');
  assert.deepEqual(sent[0],{mode:'desktop',prompt:'Open Calculator.',topic:'',desktopAuto:true,desktopScope:'entire'});
  el('prompt').value='Switch to Notepad.';
  await click('send');
  assert.deepEqual(sent[1],{mode:'desktop',prompt:'Switch to Notepad.',topic:'one',window:'all-2',desktopAuto:'continue',desktopScope:'entire'});
  assert.equal(calls.filter(c=>c.path==='/api/desktop_windows').length,1);
  assert.doesNotMatch(JSON.stringify([...storage]),/all-2|entire|desktopScope|desktopAccess|desktopAuto/);
  await click('new');
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop|Full access/);
  const fresh=await browser(storage);
  fresh.server.desktopAccess=entirePermit;
  await fresh.click('chat','one');
  assert.match(fresh.el('chips').innerHTML,/Entire desktop/);
  await fresh.click('choose','chat');
  assert.match(fresh.el('chips').innerHTML,/Entire desktop · Turn off/);
  await fresh.click('desktopRevoke');
  await fresh.click('choose','desktop');
  assert.doesNotMatch(fresh.el('chips').innerHTML,/Full access|Entire desktop/);
  fresh.el('prompt').value='Another request.';
  await fresh.click('send');
  assert.equal(fresh.sent.length,0);
  assert.match(fresh.el('dialogbody').innerHTML,/Allow entire desktop/);
});

test('A pending full desktop selection is cancelled on turn-off, mode change or failed request',async()=>{
  const {click,el,server,sent}=await browser();
  await click('choose','desktop');
  await el('desktopEntire').onclick();
  await click('desktopToggle');
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop/);
  await click('desktopPicker');
  await el('desktopEntire').onclick();
  await click('choose','chat');
  await click('choose','desktop');
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop/);
  await el('desktopEntire').onclick();
  server.submitError='Unable to grant desktop control.';
  el('prompt').value='Launch an app.';
  await click('send');
  assert.equal(sent.length,1);
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop/);
  await click('send');
  assert.equal(sent.length,1);
});

test('Changing from the entire desktop to one window revokes the full grant before a manual send',async()=>{
  const {click,el,server,sent,calls}=await browser(new Map([['relay.mode','desktop']]));
  server.desktopAccess=entirePermit;
  server.windows=[desktopPermit];
  await click('chat','one');
  await click('desktopPicker');
  await chooseWindow(el);
  assert.deepEqual(calls.filter(c=>c.path==='/api/desktop_access').map(c=>c.body),[{topic:'one',op:'revoke'}]);
  assert.match(el('chips').innerHTML,/Editor/);
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop|Full access/);
  el('prompt').value='Read the heading.';
  await click('send');
  assert.deepEqual(sent[0],{prompt:'Read the heading.',mode:'desktop',topic:'one',window:desktopPermit.id});
});

test('A window grant stays scoped until entire desktop is explicitly selected',async()=>{
  const {click,el,server,sent,calls}=await browser(new Map([['relay.mode','desktop']]));
  server.desktopAccess=desktopPermit;
  await click('chat','one');
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop|Full access/);
  await click('desktopPicker');
  await el('desktopEntire').onclick();
  assert.equal(calls.filter(c=>c.path==='/api/desktop_access').length,1);
  server.desktopAccess=entirePermit;
  server.job={id:'job1',state:'running',mode:'desktop'};
  el('prompt').value='Open two apps.';
  await click('send');
  assert.deepEqual(sent[0],{mode:'desktop',prompt:'Open two apps.',topic:'one',desktopScope:'entire',desktopAuto:true});
  assert.match(el('page').innerHTML,/Entire desktop/);
  assert.match(el('page').innerHTML,/Ctrl\+Shift\+F8/);
  await click('cancel','job1');
  assert.doesNotMatch(el('chips').innerHTML,/Entire desktop|Full access/);
  assert.match(el('chips').innerHTML,/Choose desktop access/);
});

test('Desktop grants require opt-in, continue with server authority and stay in the chosen chat',async()=>{
  const storage=new Map();
  const {click,el,server,sent}=await browser(storage);
  server.windows=[{id:desktopPermit.id,name:desktopPermit.name}];
  await click('choose','desktop');
  await chooseWindow(el);
  assert.match(el('chips').innerHTML,/Allow this window for this chat/);
  assert.match(el('below').textContent,/change files or submit forms/);
  await click('desktopToggle');
  assert.match(el('chips').innerHTML,/Window access · Turn off/);
  assert.match(el('below').textContent,/Ctrl\+Shift\+F8/);
  server.desktopAccess=desktopPermit;
  server.job={mode:'desktop',state:'done'};
  el('prompt').value='Perform the steps.';
  await click('send');
  assert.deepEqual(sent[0],{mode:'desktop',prompt:'Perform the steps.',window:desktopPermit.id,topic:'',desktopAuto:true});
  el('prompt').value='One more task.';
  await click('send');
  assert.deepEqual(sent[1],{mode:'desktop',prompt:'One more task.',window:desktopPermit.id,topic:'one',desktopAuto:'continue'});
  await click('new');
  assert.doesNotMatch(el('chips').innerHTML,/Editor|desktopToggle|desktopRevoke/);
  assert.doesNotMatch(JSON.stringify([...storage]),/editor-1|Editor|desktopAccess|desktopAuto/);
  const fresh=await browser(storage);
  assert.doesNotMatch(fresh.el('chips').innerHTML,/Window access|Full access|Editor/);
  fresh.server.desktopAccess=desktopPermit;
  await fresh.click('chat','one');
  assert.match(fresh.el('chips').innerHTML,/Editor &lt;one&gt;/);
  assert.match(fresh.el('chips').innerHTML,/Window access · Turn off/);
  await fresh.click('choose','chat');
  assert.match(fresh.el('chips').innerHTML,/Window access · Turn off/);
  await fresh.click('desktopRevoke');
  assert.deepEqual(fresh.calls.filter(c=>c.path==='/api/desktop_access').map(c=>c.body),[{topic:'one',op:'revoke'}]);
  assert.doesNotMatch(fresh.el('chips').innerHTML,/desktopRevoke|Window access|Full access/);
  await fresh.click('choose','desktop');
  fresh.el('prompt').value='Review this step.';
  await fresh.click('send');
  assert.deepEqual(fresh.sent[0],{mode:'desktop',prompt:'Review this step.',window:desktopPermit.id,topic:'one'});
});

test('Choosing another window turns off previous window access and keeps the new selection manual',async()=>{
  const {click,el,server,sent,calls}=await browser(new Map([['relay.mode','desktop']]));
  server.desktopAccess=desktopPermit;
  await click('chat','one');
  server.windows=[{id:'other',name:'Browser'}];
  await click('desktopPicker');
  assert.match(el('dialogbody').innerHTML,/turns off/);
  await chooseWindow(el);
  assert.equal(calls.filter(c=>c.path==='/api/desktop_access').length,1);
  assert.match(el('chips').innerHTML,/Browser/);
  assert.doesNotMatch(el('chips').innerHTML,/Window access|Full access/);
  server.desktopAccess=desktopPermit; // An older selection restored from another tab.
  await click('chat','one');
  assert.match(el('chips').innerHTML,/Browser/);
  el('prompt').value='Inspect this.';
  await click('send');
  assert.deepEqual(sent[0],{mode:'desktop',prompt:'Inspect this.',window:'other',topic:'one'});
});

test('A rejected Desktop grant is not reissued after send fails',async()=>{
  const {click,el,server,sent}=await browser();
  server.windows=[desktopPermit];
  await click('choose','desktop');
  await chooseWindow(el);
  await click('desktopToggle');
  server.submitError='Desktop permission expired.';
  el('prompt').value='Test';
  await click('send');
  assert.equal(sent[0].desktopAuto,true);
  assert.match(el('snack').textContent,/expired/);
  assert.match(el('chips').innerHTML,/Allow this window for this chat/);
  server.submitError='';
  await click('send');
  assert.equal('desktopAuto' in sent[1],false);
});

test('Desktop running with window access advertises the stop key and Stop clears the grant',async()=>{
  const {click,el,server,calls}=await browser(new Map([['relay.mode','desktop']]));
  server.desktopAccess=desktopPermit;
  server.job={mode:'desktop',id:'job1',state:'running'};
  await click('chat','one');
  assert.match(el('page').innerHTML,/Ctrl\+Shift\+F8/);
  assert.match(el('page').innerHTML,/Editor &lt;one&gt;/);
  assert.match(el('page').innerHTML,/data-do="cancel"/);
  await click('cancel','job1');
  assert.equal(calls.filter(c=>c.path==='/api/action').at(-1).body.action,'cancel');
  assert.doesNotMatch(el('page').innerHTML,/Ctrl\+Shift\+F8/);
  assert.match(el('chips').innerHTML,/Allow this window for this chat/);
});

test('Desktop blocks conflicting attachments and schedules without clearing the draft', async () => {
  const {el,click,check,targets,paste,uploads}=await browser();
  el('prompt').value='Draft';
  targets.push({root:'pc',path:'a.png'});
  await click('choose','desktop');
  await check('chat');
  assert.equal(targets.length,1);
  targets.length=0;
  await click('use','notes.txt');
  await click('choose','desktop');
  assert.match(el('chips').innerHTML,/notes.txt/);
  await click('detach','0');
  el('timed').value=new Date(Date.now()+3600000).toISOString();
  await click('setTime');
  await click('choose','desktop');
  assert.match(el('chips').innerHTML,/unschedule/);
  await click('unschedule');
  await click('choose','desktop');
  await check('desktop');
  assert.equal(await paste({files:[{name:'photo.png',type:'image/png',size:1024}]}),true);
  assert.equal(uploads.length,0);
  await click('schedule');
  assert.match(el('snack').textContent,/Chat or Agent/);
  assert.equal(el('prompt').value,'Draft');
});

function desktopJob(point=[330,600]){
  return {id:'job1',state:'review',mode:'desktop',plan:{
    kind:'desktop',name:'Window <test>',step:1,explanation:'Select the field.',action:point?'click':'type',
    content:point?'Click':'Type <test>',preview:'data:image/jpeg;base64,AAAA',point,reviewId:'once'
  }};
}
test('Desktop review can explicitly grant the entire desktop and preserves the corrected click',async()=>{
  const {el,click,server,calls}=await browser();
  server.job=desktopJob();
  await click('chat','one');
  const allow=el('desktopAllowEntire'),image=el('desktopImage');
  assert.match(el('page').innerHTML,/Allow entire desktop for this chat/);
  assert.equal(allow.disabled,true);
  Object.assign(image,{complete:true,naturalWidth:1600,getBoundingClientRect:()=>({left:0,top:0,width:800,height:400})});
  image.onload();
  el('desktopPreview').onclick({clientX:500,clientY:100});
  server.job={mode:'desktop',state:'running',id:'job1'};
  server.desktopAccess=entirePermit;
  const request=allow.onclick();
  await el('desktopAllow').onclick();
  await request;
  assert.deepEqual(calls.filter(c=>c.path==='/api/action').map(c=>c.body),[
    {action:'approve',id:'job1',point:[625,250],reviewId:'once',desktopAuto:true,desktopScope:'entire'}
  ]);
  assert.match(el('page').innerHTML,/Entire desktop/);
});
test('Desktop review can apply corrected coordinates and enable single-window access in one request',async()=>{
  const {el,click,server,calls}=await browser();
  server.job=desktopJob();
  await click('chat','one');
  assert.match(el('page').innerHTML,/Allow this window for this chat/);
  const allow=el('desktopAllow'),apply=el('desktopApply'),image=el('desktopImage');
  assert.equal(allow.disabled,true);
  Object.assign(image,{complete:true,naturalWidth:1600,getBoundingClientRect:()=>({left:35,top:60,width:800,height:400})});
  image.onload();
  assert.equal(allow.disabled,false);
  el('desktopPreview').onclick({clientX:435,clientY:160});
  server.job={mode:'desktop',state:'running',id:'job1'};
  server.desktopAccess=desktopPermit;
  const request=allow.onclick();
  await apply.onclick();
  await request;
  assert.deepEqual(calls.filter(c=>c.path==='/api/action').map(c=>c.body),[
    {action:'approve',id:'job1',point:[500,250],reviewId:'once',desktopAuto:true}
  ]);
  assert.match(el('page').innerHTML,/Ctrl\+Shift\+F8/);
});
test('Desktop reviews use normalized pointer coordinates and an exact step identifier', async () => {
  const {el,click,server,calls}=await browser();
  server.job=desktopJob();
  await click('chat','one');
  const html=el('page').innerHTML;
  assert.match(html,/Window &lt;test&gt;/);
  assert.match(html,/15 seconds/);
  assert.doesNotMatch(html,/allowChat|data-do="retry"|data-do="approve"/);
  const apply=el('desktopApply'),preview=el('desktopPreview'),image=el('desktopImage');
  assert.equal(apply.disabled,true);
  Object.assign(image,{complete:true,naturalWidth:1600,getBoundingClientRect:()=>({left:35,top:60,width:800,height:400})});
  image.onload();
  assert.equal(apply.disabled,false);
  const aim=el('desktopAim');
  assert.deepEqual([aim.x,aim.y],['33%','60%']);
  preview.onclick({clientX:435,clientY:160});
  assert.deepEqual([aim.x,aim.y],['50%','25%']);
  el('desktopReset').onclick();
  assert.deepEqual([aim.x,aim.y],['33%','60%']);
  const move=(key,shiftKey)=>preview.onkeydown({key,shiftKey,preventDefault(){}});
  move('ArrowLeft');move('ArrowDown',true);
  assert.deepEqual([aim.x,aim.y],['32.9%','61%']);
  const request=apply.onclick();
  await apply.onclick();
  await request;
  assert.deepEqual(calls.filter(c=>c.path==='/api/action').map(c=>c.body),[
    {action:'approve',id:'job1',point:[329,610],reviewId:'once'}
  ]);
});

test('Desktop disallows stale reviews and invalid previews, sends null points for keyboard actions', async () => {
  const {el,click,server,calls}=await browser();
  server.job=desktopJob();
  Object.assign(el('desktopImage'),{complete:true,naturalWidth:1600});
  await click('chat','one');
  const stale=el('desktopApply').onclick;
  server.job=desktopJob(null);
  server.job.plan.reviewId='twice';
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/desktopAim/);
  assert.match(el('page').innerHTML,/Type &lt;test&gt;/);
  await stale();
  await el('desktopApply').onclick();
  assert.deepEqual(calls.filter(c=>c.path==='/api/action').map(c=>c.body),[
    {action:'approve',id:'job1',point:null,reviewId:'twice'}
  ]);
  server.job.plan.preview='https://example.invalid/preview';
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/desktopApply|example.invalid/);
  await click('decline','job1');
  assert.equal(calls.filter(c=>c.path==='/api/action').at(-1).body.action,'decline');
  server.job={id:'job1',mode:'desktop',state:'failed'};
  await click('chat','one');
  assert.doesNotMatch(el('page').innerHTML,/retry/);
});

test('paste handles anonymous images once, preserves the prompt, and offers explicit reattachment', async () => {
  const { paste, uploads, thumbs, el, click, sent } = await browser();
  const file={type:'image/png',name:'odd:name',size:1234};
  el('prompt').value='Describe this.';
  assert.equal(await paste({files:[file],items:[{kind:'file',getAsFile:()=>file}]}),true);
  assert.equal(uploads.length,1);
  assert.match(uploads[0].name,/^Screenshot-\d+\.png$/);
  assert.deepEqual(thumbs,[uploads[0].name]);
  assert.match(el('chips').innerHTML,/image-preview/);
  assert.equal(el('prompt').value,'Describe this.');
  await click('send');
  assert.equal(sent[0].prompt,'Describe this.');
  assert.deepEqual(sent[0].files,[uploads[0].name]);
  assert.match(el('page').innerHTML,/data-do="reattach"/);
  assert.equal(el('chips').innerHTML,'');
  await click('reattach',uploads[0].name);
  await click('reattach',uploads[0].name);
  await click('send');
  assert.equal(sent[1].prompt,'Analyze the attached image.');
  assert.deepEqual(sent[1].files,sent[0].files);
  assert.equal(uploads.length,1);
  assert.equal(thumbs.length,1);
});

test('pasting ordinary text, dictating, or editing a different dialog never uploads images', async () => {
  const { paste, uploads, voice, click } = await browser();
  const file={type:'image/png',name:'a.png',size:12};
  assert.equal(await paste({items:[{kind:'string',type:'text/plain'}]}),false);
  voice.active=true;
  assert.equal(await paste({files:[file]}),false);
  voice.active=false;
  await click('modes');
  assert.equal(await paste({files:[file]}),false);
  assert.equal(uploads.length,0);
});

async function drop(el,transfer){
  let prevented=false;
  await el('box').ondrop({dataTransfer:transfer,preventDefault(){prevented=true}});
  return prevented;
}

test('Image drops prefer local bytes over URLs, decode embedded images and never insert markup or links',async()=>{
  const {el,server,calls,uploads,thumbs}=await browser();
  const url='https://images.nasa.gov/picture.png';
  const file={name:'photo.png',type:'image/png',size:100};
  el('prompt').value='Keep this question.';
  assert.ok(await drop(el,{items:[{kind:'file',getAsFile:()=>file}],getData:()=>url}));
  assert.equal(uploads[0].file,file);
  server.imageSrc='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB';
  const markup=`<a href="${url}"><img src="${server.imageSrc}" onload="send()"></a>`;
  assert.ok(await drop(el,{getData:type=>type==='text/html'?markup:url}));
  assert.equal(uploads.length,2);
  assert.match(uploads[1].name,/^Screenshot-\d+\.png$/);
  assert.equal(uploads[1].file.type,'image/png');
  assert.equal(uploads[1].file.size,24);
  assert.deepEqual(thumbs.sort(),uploads.map(u=>u.name).sort());
  assert.doesNotMatch(el('chips').innerHTML,/onload=|data:image|nasa\.gov/);
  for(const src of ['data:image/svg+xml;base64,PHN2Zz4=','data:image/png;base64,SGVsbG8=',
    'http://images.nasa.gov/picture','https://127.0.0.1/private','file:///photo.png','blob:https://site.org/photo']){
    assert.ok(await drop(el,{getData:type=>type==='text/plain'?src:''}));
  }
  assert.equal(el('prompt').value,'Keep this question.');
  assert.equal(uploads.length,2);
  assert.equal(calls.some(c=>c.path==='/api/drop_image'),false);
  assert.equal(await drop(el,{getData:type=>type==='text/plain'?'ordinary text':''}),false);
});

test('A browser image drop attaches the verified file, updates Talk and sends the image instead of a URL',async()=>{
  const {el,click,server,calls,uploads,thumbs,sent}=await browser(new Map(),[],true,true,{home:{...standaloneHome,...autoHome}});
  await click('talk');
  const url='https://images.nasa.gov/frame.png?size=large';
  server.imageSrc=url+'#preview';
  const data={'text/uri-list':'https://www.nasa.gov/','text/html':`<img src="${server.imageSrc}">`};
  let accepted=false;
  el('box').ondragover({dataTransfer:{types:Object.keys(data)},preventDefault(){accepted=true}});
  assert.ok(accepted);
  assert.ok(await drop(el,{getData:type=>data[type]}));
  assert.deepEqual(calls.filter(c=>c.path==='/api/drop_image').map(c=>c.body),[{url}]);
  assert.ok(server.traffic.every(t=>t.path.startsWith('/api/')));
  assert.equal(el('prompt').value,'');
  assert.equal(uploads.length,0);
  assert.deepEqual(thumbs,['dropped.webp']);
  assert.match(el('chips').innerHTML,/data-preview="dropped.webp"/);
  await server.say('Animate this.');
  assert.equal(calls.find(c=>c.path==='/api/talk_turn').body.frame,'dropped.webp');
  await click('endTalk');
  await click('send');
  assert.equal(sent[0].prompt,'Analyze the attached image.');
  assert.deepEqual(sent[0].files,['dropped.webp']);
});

test('Web drops respect offline, project and paired scope, surface errors and ignore late arrivals after navigation',async()=>{
  const transfer={getData:type=>type==='text/uri-list'?'# Browser image\nhttps://images.nasa.gov/hubble.jpg':''};
  for(const [pc,home] of [[true,{offline:true}],[false,{}],[true,projectHome()]]){
    const {el,calls}=await browser(new Map(),[],false,pc,{home});
    assert.ok(await drop(el,transfer));
    assert.doesNotMatch(el('prompt').value,/https/);
    assert.equal(calls.some(c=>c.path==='/api/drop_image'),false);
    assert.match(el('snack').textContent,/local image file/);
  }
  const {el,click,server,thumbs}=await browser();
  server.imageError='Drop a direct image.';
  assert.ok(await drop(el,transfer));
  assert.equal(el('snack').textContent,server.imageError);
  server.imageError='';
  let finish;
  server.webImage=new Promise(done=>{finish=done});
  const pending=drop(el,transfer);
  await settle();
  assert.equal(el('send').disabled,true);
  await click('new');
  finish({name:'late.jpg'});
  await pending;
  assert.equal(server.traffic.filter(t=>t.path==='/api/drop_image').at(-1).signal.aborted,true);
  assert.deepEqual(thumbs,[]);
  assert.doesNotMatch(el('chips').innerHTML,/late\.jpg/);
});

test('picker, drop, and clipboard items share a four-file limit and an 8 MiB per-file limit', async () => {
  const { paste, uploads, el, click, targets, sent } = await browser();
  await click('choose','agent');
  targets.push({root:'folder',path:'reports/photo.JPEG'});
  const picker=el('pick');
  picker.files=[{name:'x.JPG',size:8388608},{name:'y.png',size:8388609}];
  await picker.onchange();
  assert.match(el('snack').textContent,/8 MB/);
  assert.equal(uploads.length,0);
  picker.files=[picker.files[0]];
  await picker.onchange();
  const gif={name:'animation.gif',size:20};
  let dropped=false;
  await el('box').ondrop({dataTransfer:{files:[gif]},preventDefault(){dropped=true}});
  assert.equal(dropped,true);
  const raw=new Blob(['RIFF0000WEBP']);
  await paste({items:[{kind:'file',getAsFile:()=>raw}]});
  assert.match(uploads[2].name,/\.webp$/);
  const bitmap={name:'screenshot.bmp',size:512,type:'image/bmp'};
  await paste({files:[bitmap]});
  assert.equal(uploads.length,3);
  assert.match(el('snack').textContent,/four files/);
  await click('detach','0');
  await paste({files:[bitmap]});
  await click('send');
  assert.equal(sent[0].mode,'agent');
  assert.equal(sent[0].prompt,'Analyze the attached images.');
  assert.equal(sent[0].targets.length,1);
  assert.deepEqual(sent[0].files,['animation.gif',uploads[2].name,'screenshot.bmp']);
});

test('file-only submissions do not switch document modes or invent a document prompt', async () => {
  const { paste, el, click, sent } = await browser();
  await click('choose','docx');
  await paste({files:[{name:'image.png',size:10}]});
  await click('send');
  assert.equal(sent.length,0);
  el('prompt').value='Write a report';
  await click('send');
  assert.equal(sent[0].mode,'docx');
  assert.equal(sent[0].prompt,'Write a report');
});

test('upload failures allow retries and interrupted uploads cannot attach to a different chat', async () => {
  const { paste, uploads, el, click } = await browser();
  await paste({files:[{name:'invalid.png',size:13,error:'Invalid PNG'}]});
  assert.equal(el('snack').textContent,'Invalid PNG');
  assert.equal(el('send').disabled,false);
  let resolve;
  const file={name:'A.png',size:10,pending:new Promise(r=>{resolve=r})};
  const waiting=paste({files:[file]});
  await new Promise(r=>setImmediate(r));
  await paste({files:[file]});
  assert.equal(uploads.length,2);
  assert.equal(el('send').disabled,true);
  await click('new');
  assert.equal(uploads[1].signal.aborted,true);
  resolve();
  await waiting;
  assert.equal(el('chips').innerHTML,'');
  assert.equal(el('send').disabled,false);
});

const talkHome={liveDesktop:true,desktopEpoch:'boot',liveGameVoice:true,desktopTalk:true};
const standaloneHome={...talkHome,talkSession:true};
test('Talk uses an attached image or the starting chat, keeps its choices separate and sends only changes',async()=>{
  const {el,click,server,calls,paste,uploads}=await browser(new Map(),[],true,true,{home:{...standaloneHome,...autoHome}});
  server.job={output:'still.JPEG'};
  await click('chat','original');
  await paste({files:[{type:'image/png',name:'',size:123}]});
  await click('comfy');
  await click('renderType','auto-animate');
  el('renderSeconds').value='10';el('renderSeconds').onchange();
  el('prompt').value='Unsent draft';
  await click('talk');
  assert.match(el('talkWidget').innerHTML,/<details class="talk-video">/);
  assert.ok(el('talkVideoLabel').textContent.includes(uploads[0].name));
  assert.deepEqual(calls.find(c=>c.path==='/api/talk_start').body,
    {desktop:false,topic:'original',frame:uploads[0].name,videoSeconds:10});
  const say=async text=>{
    await server.say(text);
    const {id,desktop,text:heard,...extra}=calls.filter(c=>c.path==='/api/talk_turn').at(-1).body;
    assert.equal(heard,text);
    return extra;
  };
  assert.deepEqual(await say('Animate this image.'),{});
  el('talkFrame').value='first.webp';el('talkFrame').onchange();
  el('talkSeconds').value='5';el('talkSeconds').onchange();
  assert.deepEqual(await say('Pan to the right.'),{frame:'first.webp',videoSeconds:5});
  assert.equal(el('prompt').value,'Unsent draft');
  assert.ok(el('chips').innerHTML.includes(uploads[0].name));
  el('talkFrame').value='';el('talkFrame').onchange();
  el('talkSeconds').value='';el('talkSeconds').onchange();
  assert.deepEqual(await say('Generate an ocean.'),{frame:'',generateFrame:true,videoSeconds:0});
  await click('chat','elsewhere');
  assert.deepEqual(await say('Are you listening?'),{});
  await paste({files:[{type:'image/webp',name:'attached.webp',size:123}]});
  assert.deepEqual(await say('Make this move.'),{frame:'attached.webp',generateFrame:false});
  await click('endTalk');
});
const voiceSettings={voice:'heart',speed:1,spoken:true,speeds:[.85,1,1.15],voices:[
  {id:'heart',name:'Heart',description:'Warm · US English'},
  {id:'michael',name:'Michael',description:'<local>'}
]};

const hubble={title:'Hubble Space Telescope',url:'https://en.wikipedia.org/wiki/Hubble_Space_Telescope'};
test('Chat links only structured HTTPS results and removes only an exact duplicate source list',async()=>{
  const {server,click,el}=await browser();
  const second={title:'NASA & <img src=x>'+' archive'.repeat(20),url:'https://science.nasa.gov/hubble/?a=1&b=2'};
  const sources=[hubble,second];
  const list=sources.map(({title,url},i)=>`[${i+1}] ${title} — ${url}`).join('\n');
  const prose='Summary [not a source](https://other.org/)';
  server.job={sources,answer:prose+'\n\nSearch sources\n'+list};
  await click('chat','topic');
  const page=()=>el('page').innerHTML;
  assert.equal(page().match(/<a href=/g).length,2);
  assert.equal(page().split(hubble.url).length,2);
  assert.ok(page().includes(prose));
  assert.match(page(),/NASA &amp; &lt;img src=x&gt;/);
  assert.match(page(),/href="https:\/\/science\.nasa\.gov\/hubble\/\?a=1&amp;b=2"/);
  assert.doesNotMatch(page(),/<img src=x|href="https:\/\/other/);
  server.job.answer='Summary\n\nSearch sources\nText written by the model';
  await click('chat','topic');
  assert.match(page(),/Text written by the model/);
  server.job.sources=['javascript:alert(1)','http://example.org/','https://name@example.org/',
    'https://127.0.0.1/','https://relay.local/'].map(url=>({url,title:'unsafe'}));
  await click('chat','topic');
  assert.doesNotMatch(page(),/<a href=|web-sources|unsafe/);
});

test('Research shows numbered links and locally expandable page excerpts and search previews',async()=>{
  const {server,click,el}=await browser();
  const sources=[
    {...hubble,kind:'page',accessed:'2026-12-23',excerpt:'Hubble & Webb. </p><img src=x> [click](https://other.org/)'},
    {title:'Mission',url:'https://science.nasa.gov/hubble/',kind:'preview',excerpt:'An observatory in space.'}
  ];
  const list=sources.map(({title,url},i)=>`[${i+1}] ${title} — ${url}`).join('\n');
  server.job={sources,answer:'Summary [1] [2]\n\n## Search sources\n'+list};
  await click('chat','topic');
  const html=el('page').innerHTML;
  assert.match(html,/Summary \[1\] \[2\]/);
  assert.match(html,/\[1\].*Hubble Space Telescope/);
  assert.match(html,/\[2\].*Mission/);
  assert.equal(html.match(/<a href=/g).length,2);
  assert.equal(html.match(/<details>/g).length,2);
  assert.match(html,/<summary>Page excerpt.*Accessed 2026-12-23 UTC.*<\/summary>/);
  assert.match(html,/<summary>Search preview<\/summary>.*An observatory in space\./s);
  assert.match(html,/Hubble &amp; Webb\. &lt;\/p&gt;&lt;img src=x&gt;/);
  assert.doesNotMatch(html,/## Search sources|<img src=x|href="https:\/\/other/);
  sources[0].title='Long paper title '+ 'x'.repeat(280);
  sources[0].excerpt='x'.repeat(4600)+'Discussion <button>Read</button>'+'x'.repeat(650)+'Beyond limit';
  await click('chat','topic');
  assert.match(el('page').innerHTML,/Long paper title.*Discussion &lt;button&gt;Read&lt;\/button&gt;/s);
  assert.doesNotMatch(el('page').innerHTML,/Beyond limit|<button>Read/);
  assert.ok(server.traffic.every(r=>r.path.startsWith('/api/')));
});

test('Research preserves citation numbers after a rejected link and ignores malformed source metadata',async()=>{
  const {server,click,el}=await browser();
  server.job={answer:'Evidence [2]',sources:[
    {title:'Unsafe',url:'http://127.0.0.1/',kind:'page',excerpt:'Secret'},
    {...hubble,kind:'preview',accessed:'<img src=x>',excerpt:'On orbit.'},
    {...hubble,kind:'<img src=x>',excerpt:'Untrusted'}
  ]};
  await click('chat','topic');
  const html=el('page').innerHTML;
  assert.match(html,/\[2\].*Hubble Space Telescope/);
  assert.match(html,/<summary>Search preview<\/summary>/);
  assert.doesNotMatch(html,/Unsafe|Secret|Untrusted|img src=x|Accessed /);
});

test('Talk opens saved task chats and downloads in place or popped out, leaving source links to the browser',async()=>{
  for(const popped of [false,true]){
    let focused=false;
    const pip={async requestWindow(){return {
      document:{createElement(){return {}},documentElement:{dataset:{}},head:{append(){}},
        body:{append(){}},getElementById:id=>el(id)},
      addEventListener(name,fn){this[name]=fn},close(){this.pagehide()}
    }}};
    const {el,server,click,calls,timers}=await browser(new Map(),[],true,true,{home:standaloneHome,pip});
    server.window.focus=()=>{focused=true};
    await click('talk');
    if(popped)await el('talkPop').onclick();
    await server.say('Can you pull me up a wiki article of it?');
    server.status={active:true,state:'result',job:'saved'};
    const article=popped?{...hubble,kind:'page',excerpt:'Space telescope in orbit.'}:hubble;
    server.result={message:'Here is the article.',topic:'wiki',sources:[article],output:'Summary & notes.docx'};
    const [poll]=[...timers].find(([,ms])=>ms===600);
    timers.delete(poll);
    await poll();
    await settle();
    const log=el('talkTurns');
    assert.match(log.innerHTML,/Here is the article\./);
    assert.match(log.innerHTML,/href="https:\/\/en\.wikipedia\.org\/wiki\/Hubble_Space_Telescope" target="_blank" rel="noopener noreferrer"/);
    assert.match(log.innerHTML,/Hubble Space Telescope<\/bdi> <small>en\.wikipedia\.org/);
    if(popped)assert.match(log.innerHTML,/<details><summary>Page excerpt<\/summary>.*Space telescope in orbit\./);
    else assert.doesNotMatch(log.innerHTML,/<details>/);
    assert.match(log.innerHTML,/data-do="chat" data-id="wiki".*Open chat/);
    assert.match(log.innerHTML,/data-do="download" data-id="Summary &amp; notes\.docx"/);
    assert.equal(log.scrollTop,log.lastElementChild.offsetTop);
    await log.onclick({target:{closest:()=>null}});
    assert.ok(calls.every(c=>!['/api/download','/api/thread','/api/action'].includes(c.path)));
    assert.ok(server.traffic.every(r=>r.path.startsWith('/api/')));
    log.focusWithin=true;log.scrollTop=20;log.scrollHeight=500;
    await server.say('Tell me more.');
    assert.equal(log.scrollTop,20);
    assert.ok(log.innerHTML.includes(hubble.url));
    const press=(action,id)=>popped?log.onclick({stopPropagation(){},
      target:{closest:()=>({dataset:{do:action,id}})}}):click(action,id);
    await press('download',server.result.output);
    assert.deepEqual(calls.filter(c=>c.path==='/api/download').map(c=>c.body),[{name:server.result.output}]);
    server.job={answer:'Full article summary',sources:[hubble]};
    await press('chat','wiki');
    assert.deepEqual(calls.filter(c=>c.path==='/api/thread').map(c=>c.body),[{topic:'wiki'}]);
    assert.match(el('page').innerHTML,/Full article summary/);
    assert.equal(focused,popped);
    if(popped)assert.equal(el('talkPop').textContent,'Pop out');
    assert.equal(server.connected,true);
    assert.ok(log.innerHTML.includes('Tell me more.'));
    assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
    await click('endTalk');
  }
});

test('Talk moves, clamps, minimizes and stays alive while typing or navigating without asking for desktop access',async()=>{
  const {el,server,click,calls,sent}=await browser(new Map(),[],true,true,{home:standaloneHome});
  await click('talk');
  const widget=el('talkWidget'),grip=el('talkGrip');
  assert.equal(el('dialog').open,false);
  assert.doesNotMatch(widget.innerHTML,/Pop out/);
  grip.onpointerdown({button:0,pointerId:6,clientX:450,clientY:95});
  assert.equal(grip.pointer,6);
  grip.onpointermove({pointerId:6,clientX:1200,clientY:-10});
  assert.deepEqual(widget.style,{left:'520px',top:'8px',right:'auto'});
  grip.onpointerup();
  grip.onpointermove({pointerId:6,clientX:32,clientY:18});
  assert.equal(widget.style.left,'520px');
  let prevented=false;
  grip.onkeydown({key:'ArrowLeft',shiftKey:true,preventDefault(){prevented=true}});
  assert.ok(prevented);
  assert.equal(widget.style.left,'472px');
  server.window.innerWidth=380;
  server.fit();
  assert.equal(widget.style.left,'8px');
  el('talkFold').onclick();
  assert.equal(el('talkBody').hidden,true);
  assert.equal(el('talkFold')['aria-expanded'],'false');
  await click('talk');
  assert.equal(el('talkBody').hidden,false);
  el('prompt').value='Also send this as a typed message.';
  await click('send');
  assert.equal(sent.length,1);
  await click('tasks');
  await click('new');
  await click('settings');
  assert.equal(el('dialog').open,true);
  await click('close');
  await server.say('Are you there?');
  assert.match(el('talkTurns').innerHTML,/Are you there/);
  assert.equal(server.track.stopped,false);
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
  assert.ok(!calls.some(c=>c.path==='/api/talk_access'));
  await click('endTalk');
  assert.equal(server.fit,null);
  assert.equal(server.track.stopped,true);
});

test('Compact Talk keeps captions separate and Pause drops unfinished speech without ending Talk',async()=>{
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome});
  await click('talk');
  assert.equal(el('talkSettings').hidden,true);
  assert.equal(el('talkNotice').hidden,true);
  assert.equal(el('talkPhase').textContent,'Listening');
  el('talkOptions').onclick();
  assert.equal(el('talkSettings').hidden,false);
  assert.equal(el('talkOptions')['aria-expanded'],'true');
  el('talkOptions').onclick();
  server.sound(.2,.35);
  assert.equal(el('talkIcon')['data-voicing'],'true');
  server.sound(0,.5);
  assert.equal(el('talkIcon')['data-voicing'],'false');
  server.sound(.2,.3);
  el('talkPause').onclick();
  assert.equal(el('talkIcon')['data-voicing'],'false');
  assert.equal(server.track.enabled,false);
  assert.equal(el('talkPhase').textContent,'Paused');
  assert.equal(el('talkPause')['aria-label'],'Resume microphone and speech');
  el('talkPause').onclick();
  assert.equal(server.track.enabled,true);
  server.sound(0,3);
  await settle();
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
  await server.say('One clean turn');
  assert.match(el('talkTurns').innerHTML,/talk-caption from-user.*One clean turn.*talk-caption from-relay.*This is a reply/s);
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
  assert.equal(calls.filter(c=>c.path==='/api/talk_turn').length,1);
  assert.ok(!calls.some(c=>c.path==='/api/talk_access'));
  await click('endTalk');
});

test('Reply volume stays local and follows Talk, pop-out, settings and reload',async()=>{
  const storage=new Map([['relay.talkVolume','150']]),levels=[];
  const preview={setVolume:v=>levels.push(v),stop(){},toggle(){}};
  const pip={async requestWindow(){return {
    document:{createElement(){return {}},documentElement:{dataset:{}},head:{append(){}},
      body:{append(){}},getElementById:id=>el(id)},addEventListener(){},close(){}
  }}};
  const launch={home:{...standaloneHome,voiceSettings},preview,pip};
  const {el,server,click,calls}=await browser(storage,[],true,true,launch);
  await click('talk');
  el('talkOptions').onclick();
  assert.match(el('talkWidget').innerHTML,/for="talkVolume">Reply volume/);
  assert.equal(el('talkVolume').value,'100');
  assert.equal(levels.at(-1),100);
  await el('talkPop').onclick();
  el('talkVolume').value='35';
  el('talkVolume').oninput();
  assert.equal(el('talkVolumeValue').textContent,'35%');
  assert.equal(el('talkVolume')['aria-valuetext'],'35%');
  assert.equal(levels.at(-1),35);
  assert.equal(storage.get('relay.talkVolume'),'35');
  await el('talkPop').onclick();
  await click('settings');
  assert.equal(el('settingsVolume').value,'35');
  assert.match(el('dialogbody').innerHTML,/for="settingsVolume">Reply volume/);
  el('settingsVolume').value='0';
  el('settingsVolume').oninput();
  assert.equal(el('talkVolume').value,'0');
  assert.equal(el('talkVolumeValue').textContent,'0%');
  assert.equal(el('talkSpoken').checked,true);
  assert.equal(el('talkDesktop').checked,false);
  assert.equal(server.track.stopped,false);
  assert.equal(levels.at(-1),0);
  assert.equal(calls.some(c=>c.path==='/api/voice_settings'),false);
  await click('close');
  await click('endTalk');
  const next=await browser(storage,[],true,true,launch);
  await next.click('settings');
  assert.equal(next.el('settingsVolume').value,'0');
  const save=storage.set.bind(storage);
  storage.set=(k,v)=>{if(k==='relay.talkVolume')throw Error('Storage blocked');return save(k,v)};
  next.el('settingsVolume').value='82';
  next.el('settingsVolume').oninput();
  assert.equal(levels.at(-1),82);
  await next.click('close');
  await next.click('talk');
  assert.equal(next.el('talkVolume').value,'82');
  await next.click('endTalk');
});

test('Talk silence preference changes the active recorder, persists locally and rejects unknown values',async()=>{
  const storage=new Map([['relay.talkPauseSeconds','0']]);
  for(const initial of ['2','5']){
    const {el,server,click,calls}=await browser(storage,[],true,true,{home:standaloneHome});
    await click('talk');
    el('talkOptions').onclick();
    const delay=el('talkDelay');
    assert.equal(delay.value,initial);
    delay.value='5';
    delay.onchange();
    delay.value='9';
    delay.onchange();
    assert.equal(delay.value,'5');
    server.transcript='A single thought';
    server.sound(.2,.3);
    server.sound(0,3);
    await settle();
    assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
    server.sound(.2,.3);
    server.sound(0,5.1);
    await settle();
    assert.equal(calls.filter(c=>c.path==='/api/talk_turn').length,1);
    assert.equal(storage.get('relay.talkPauseSeconds'),'5');
    assert.doesNotMatch(JSON.stringify([...storage]),/single thought/);
    await click('endTalk');
  }
});

test('Pop out and Dock move the same conversation, and closing the floating window releases access',async()=>{
  const styles=[],events={};
  const win={
    document:{createElement(){return {}},documentElement:{dataset:{}},head:{append(link){styles.push(link.href)}},
      body:{append(node){win.node=node}},getElementById:id=>el(id)},
    addEventListener(name,fn){events[name]=fn},close(){events.pagehide?.()}
  };
  const pip={async requestWindow(){return win}};
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome,pip});
  await click('talk');
  assert.match(el('talkWidget').innerHTML,/id="talkFold"[^]*id="talkPop"[^>]*>Pop out<\/button>[^]*id="talkOptions"[^]*id="talkSettings"/);
  assert.equal(el('talkSettings').hidden,true);
  el('talkFold').onclick();
  el('talkPause').onclick();
  await el('talkPop').onclick();
  assert.equal(win.node,el('talkWidget'));
  assert.equal(el('talkPop').textContent,'Dock');
  assert.equal(el('talkBody').hidden,true);
  assert.equal(server.track.enabled,false);
  el('talkPause').onclick();
  assert.equal(server.track.enabled,true);
  assert.deepEqual(styles,['style.css','desktop.css','appearance.css'].map(s=>'http://127.0.0.1:8765/'+s));
  await server.say('What can you do?');
  assert.match(el('talkTurns').innerHTML,/What can you do/);
  await el('talkPop').onclick();
  assert.equal(el('talkPop').textContent,'Pop out');
  assert.equal(el('talkBody').hidden,true);
  el('talkFold').onclick();
  assert.equal(el('talkBody').hidden,false);
  assert.equal(server.track.stopped,false);
  await el('talkPop').onclick();
  win.close();
  assert.equal(server.track.stopped,true);
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
  assert.equal(calls.filter(c=>c.path==='/api/talk_end').length,1);
});

test('browsers without Document Picture-in-Picture use a separate window and one microphone',async()=>{
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome});
  const events={};
  const win={document:{createElement(){return {}},documentElement:{dataset:{}},head:{append(){}},
    body:{append(node){win.node=node}},getElementById:id=>el(id)},
    addEventListener(name,fn){events[name]=fn},close(){events.pagehide?.()}};
  server.window.open=(url,target,features)=>{
    assert.equal(url,'about:blank');
    assert.equal(target,'_blank');
    assert.match(features,/popup,width=336,height=218/);
    return win;
  };
  await click('talk');
  await el('talkPop').onclick();
  assert.equal(win.opener,null);
  assert.equal(win.node,el('talkWidget'));
  await server.say('Are you there?');
  assert.match(el('talkTurns').innerHTML,/Are you there/);
  await el('talkPop').onclick();
  assert.equal(server.track.stopped,false);
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
  await click('endTalk');
  assert.equal(server.track.stopped,true);
});

test('A rejected always-on-top request offers a fresh pop-out click and a blocked popup keeps the original Talk running',async()=>{
  let pins=0,opens=0;
  const pip={async requestWindow(){pins++;throw Error('Unavailable')}};
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome,pip});
  const win={document:{createElement(){return {}},documentElement:{dataset:{}},head:{append(){}},
    body:{append(node){win.node=node}},getElementById:id=>el(id)},addEventListener(){},close(){}};
  server.window.open=()=>++opens===1?null:win;
  await click('talk');
  const button=el('talkPop');
  await button.onclick();
  assert.equal(opens,0);
  assert.match(el('snack').textContent,/Pop out again/);
  await button.onclick();
  assert.match(el('snack').textContent,/Allow pop-ups/);
  assert.equal(button.disabled,false);
  assert.equal(server.track.stopped,false);
  await button.onclick();
  assert.equal(pins,1);
  assert.equal(win.node,el('talkWidget'));
  assert.equal(button.textContent,'Dock');
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
  await button.onclick();
  await click('endTalk');
});

test('Closing Talk during a pending pop-out discards the late window and a blocked pop-out leaves Talk available',async()=>{
  let finish;
  const pip={async requestWindow(){throw Error('Unavailable')}};
  const {el,server,click}=await browser(new Map(),[],true,true,{home:standaloneHome,pip});
  await click('talk');
  await el('talkPop').onclick();
  assert.equal(server.track.stopped,false);
  assert.match(el('snack').textContent,/still drag/);
  assert.equal(el('talkPop').disabled,false);
  pip.requestWindow=()=>new Promise(resolve=>finish=resolve);
  const opening=el('talkPop').onclick();
  await click('endTalk');
  let closed=false;
  finish({close(){closed=true}});
  await opening;
  assert.equal(closed,true);
  assert.equal(server.track.stopped,true);
});

test('Personal voice, speaking speed and text replies persist between Talk and Settings without changing the microphone',async()=>{
  let previews=0,stops=0;
  const preview={toggle(button){assert.equal(button.id,'voicePreview');previews++},stop(){stops++}};
  const storage=new Map();
  const {el,server,click,calls,home}=await browser(storage,[],true,true,{home:{...standaloneHome,voiceSettings},preview});
  await click('settings');
  assert.match(el('dialogbody').innerHTML,/Spoken replies.*\s+.*Preview voice/);
  assert.equal(previews,0);
  assert.equal(el('settingsVoice').value,'heart');
  assert.match(el('settingsVoice').innerHTML,/Michael · &lt;local&gt;/);
  assert.match(el('settingsSpeed').innerHTML,/1× · Normal/);
  assert.equal(el('voicePreview').disabled,false);
  el('voicePreview').onclick();
  assert.equal(previews,1);
  const before=stops;
  el('settingsVoice').value='michael';
  await el('settingsVoice').onchange();
  assert.ok(stops>before);
  assert.equal(home.voiceSettings.voice,'michael');
  await click('close');
  await click('talk');
  assert.equal(el('talkVoice').value,'michael');
  assert.match(el('talkSpeakHint').textContent,/Talk slower/);
  el('talkSpeed').value='0.85';
  await el('talkSpeed').onchange();
  el('talkSpoken').checked=false;
  await el('talkSpoken').onchange();
  assert.match(el('talkSpeakHint').textContent,/Text only/);
  el('talkFold').onclick();
  assert.equal(el('talkOutput').textContent,'Text only');
  assert.ok(el('talkWidget').innerHTML.indexOf('id="talkSpoken"')<el('talkWidget').innerHTML.indexOf('id="talkBody"'));
  el('talkFold').onclick();
  await server.say('Can you still hear me?');
  assert.match(el('talkTurns').innerHTML,/This is a reply/);
  assert.equal(server.track.stopped,false);
  assert.equal(el('talkDesktop').checked,false);
  await click('settings');
  assert.equal(el('settingsSpoken').checked,false);
  assert.equal(el('settingsSpeed').value,'0.85');
  assert.equal(el('voicePreview').disabled,true);
  assert.match(el('settingsSpeakHint').textContent,/microphone/);
  el('settingsSpoken').checked=true;
  await el('settingsSpoken').onchange();
  assert.equal(el('talkSpoken').checked,true);
  assert.deepEqual(calls.filter(c=>c.path==='/api/voice_settings').map(c=>c.body),
    [{voice:'michael'},{speed:.85},{spoken:false},{spoken:true}]);
  assert.doesNotMatch(JSON.stringify([...storage]),/michael|spoken/i);
  server.key({key:'Escape',preventDefault(){}});
  assert.equal(server.track.stopped,true);
  assert.equal(el('voicePreview').disabled,false);
  assert.equal(el('dialog').open,true);
});

test('Voice save failures restore both selectors, concurrent changes wait and a home refresh syncs external preferences',async()=>{
  const {el,server,click,home,poll}=await browser(new Map(),[],true,true,{home:{...standaloneHome,voiceSettings}});
  await click('talk');
  server.voiceError='Voice is unavailable.';
  el('talkVoice').value='michael';
  await el('talkVoice').onchange();
  assert.equal(el('talkVoice').value,'heart');
  assert.match(el('talkVoiceNotice').textContent,/unavailable/);
  server.voiceError='';
  let confirm;
  server.savingVoice=new Promise(resolve=>confirm=resolve);
  el('talkSpeed').value='1.15';
  const pending=el('talkSpeed').onchange();
  assert.equal(el('talkVoice').disabled,true);
  assert.equal(el('talkSpoken').disabled,true);
  await poll().run();
  assert.equal(el('talkSpeed').value,'1.15');
  confirm();
  await pending;
  assert.equal(el('talkVoiceNotice').textContent,'');
  assert.equal(el('talkVoice').disabled,false);
  home.voiceSettings={...voiceSettings,spoken:false,voice:'michael'};
  await poll().run();
  assert.equal(el('talkVoice').value,'michael');
  assert.equal(el('talkSpoken').checked,false);
  await click('endTalk');
});

test('A spoken voice change updates the floating controls before the next home refresh without a second save',async()=>{
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:{...standaloneHome,voiceSettings}});
  await click('talk');
  server.answer={message:'Voice changed.',voiceSettings:{...voiceSettings,spoken:false,speed:.85,voice:'michael'}};
  await server.say('Change your voice.');
  assert.equal(el('talkSpoken').checked,false);
  assert.equal(el('talkSpeed').value,'0.85');
  assert.equal(el('talkVoice').value,'michael');
  assert.match(el('talkTurns').innerHTML,/Voice changed/);
  await click('settings');
  assert.equal(el('settingsSpoken').checked,false);
  assert.equal(el('settingsVoice').value,'michael');
  assert.equal(calls.filter(c=>c.path==='/api/voice_settings').length,0);
  await click('close');
  await click('endTalk');
});

test('Voice controls stay out of named, offline, paired and unsupported Settings panels',async()=>{
  for(const [pc,options] of [[true,{voiceSettings:null}],[true,{offline:true}],[false,{}],[true,projectHome()]]){
    const {el,click,calls}=await browser(new Map(),[],false,pc,{home:{...standaloneHome,voiceSettings,...options}});
    await click('settings');
    assert.doesNotMatch(el('dialogbody').innerHTML,/settingsSpeaker|Preview voice|Spoken replies/);
    assert.ok(!calls.some(c=>c.path==='/api/voice_settings'));
  }
});

test('Talk explains public search, downloads, automatic files and the explicit desktop phrase while listening',async()=>{
  const {el,click,calls}=await browser(new Map(),[],true,true,{home:{...autoHome,...standaloneHome}});
  await click('talk');
  const dialog=el('talkWidget').innerHTML;
  assert.match(dialog,/Search the web for lunar eclipses.*public queries to Bing or Wikipedia/);
  assert.match(dialog,/save new files in Relay Files.*drafts for review/);
  assert.match(dialog,/ComfyUI.*download missing pinned models.*65 GB/);
  assert.match(dialog,/On my desktop, search Google for hiking trails/);
  assert.equal(el('talkPhase').textContent,'Listening');
  assert.equal(calls.filter(c=>c.path==='/api/talk_access').length,0);
  await click('endTalk');
});

test('Talk with Relay starts from the sidebar or mode menu in one click without changing a draft',async()=>{
  for(const menu of ['sidebar','modes','pc']){
    const storage=new Map();
    const {el,server,click,calls,sent}=await browser(storage,[],true,true,{home:standaloneHome});
    el('prompt').value='Unsent draft';
    if(menu!=='sidebar')await click(menu);
    const entry=el(menu==='sidebar'?'nav':'dialogbody');
    assert.match(entry.innerHTML,/data-do="talk".*?Talk with Relay/s);
    await click('talk');
    assert.equal(server.connected,true);
    assert.equal(el('talkPhase').textContent,'Listening');
    assert.match(el('talkWidget').innerHTML,/Allow desktop actions for this conversation/);
    assert.doesNotMatch(el('talkWidget').innerHTML,/Start talking|type="checkbox"[^>]*checked/);
    assert.equal(el('dialog').open,false);
    assert.equal(el('talkDesktop').disabled,false);
    assert.deepEqual(calls.filter(c=>c.path==='/api/talk_start').map(c=>c.body),[{desktop:false}]);
    assert.equal(sent.length,0);
    assert.ok(!calls.some(c=>c.path==='/api/desktop_windows'));
    server.answer={message:'<img src=test>'};
    await server.say('<script>hello</script>');
    assert.match(el('talkTurns').innerHTML,/&lt;script&gt;hello/);
    assert.match(el('talkTurns').innerHTML,/&lt;img src=test&gt;/);
    assert.deepEqual(calls.find(c=>c.path==='/api/talk_turn').body,
      {id:'voice',text:'<script>hello</script>',desktop:false});
    assert.doesNotMatch(JSON.stringify([...storage]),/hello|img src|standalone/i);
    await click('endTalk');
    assert.equal(server.track.stopped,true);
    assert.equal(el('dialog').open,false);
    assert.equal(el('prompt').value,'Unsent draft');
    assert.equal(calls.filter(c=>c.path==='/api/talk_end').length,1);
    assert.equal(server.traffic.find(c=>c.path==='/api/talk_end').keepalive,true);
  }
});

test('Talk starts without a prompt or task in both Desktop composers and retains task voice for typed requests',async()=>{
  for(const kind of ['desktop','guide','act']){
    const {el,server,click,calls,sent}=await talkBrowser(kind,true,{talkSession:true});
    el('prompt').value=' ';
    el('prompt').oninput();
    assert.match(el('chips').innerHTML,/data-do="talk"/);
    assert.doesNotMatch(el('chips').innerHTML,/data-do="desktopTalk"/);
    if(kind!=='desktop')assert.match(el('below').textContent,/Mouse movement is fine.+Esc/);
    await click('talk');
    assert.ok(server.connected);
    assert.equal(sent.length,0);
    assert.ok(!calls.some(c=>c.path==='/api/talk_access'));
    await click('endTalk');
    el('prompt').value='Tell me what is selected.';
    el('prompt').oninput();
    assert.match(el('chips').innerHTML,/data-do="desktopTalk" aria-pressed="false"/);
    await click('desktopTalk');
    assert.match(el('chips').innerHTML,/Talk with Relay · On/);
    assert.equal(calls.filter(c=>c.path==='/api/talk_start').length,1);
    assert.equal(server.connected,false);
  }
});

test('Only explicit session access changes grant desktop actions and revocation keeps the mic active',async()=>{
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome});
  await click('talk');
  const box=el('talkDesktop');
  let confirm;
  server.access=new Promise(r=>confirm=r);
  box.checked=true;
  const change=box.onchange();
  await settle();
  assert.equal(box.disabled,true);
  assert.equal(box.checked,false);
  confirm({desktop:true});
  await change;
  assert.equal(box.checked,true);
  assert.equal(el('talkIdeas').hidden,false);
  server.sound(0,.4);
  await server.say('Open Firefox.');
  assert.equal(calls.find(c=>c.path==='/api/talk_turn').body.desktop,true);
  server.access=null;
  box.checked=false;
  await box.onchange();
  assert.equal(box.checked,false);
  assert.equal(server.connected,true);
  assert.deepEqual(calls.filter(c=>c.path==='/api/talk_access').map(c=>c.body.desktop),[true,false]);
  await click('endTalk');
  await click('talk');
  assert.equal(calls.filter(c=>c.path==='/api/talk_start').at(-1).body.desktop,false);
  await click('endTalk');
});

test('Esc, spoken stop, native stop or a restarted server close the standalone dialog and release the mic',async()=>{
  for(const exit of ['escape','spoken','native','restart','pagehide']){
    const {el,server,click,calls,home,timers,poll}=await browser(new Map(),[],true,true,{home:standaloneHome});
    await click('talk');
    if(exit==='escape'){
      let prevented=false;
      server.key({key:'Escape',preventDefault(){prevented=true}});
      assert.ok(prevented);
    }
    if(exit==='spoken'){
      server.answer={message:'Stopped.',stopped:true};
      await server.say('Stop.');
    }
    if(exit==='native'){
      server.status={active:false};
      const next=[...timers].find(([,ms])=>ms===600)[0];
      await next();
      await settle();
    }
    if(exit==='restart'){home.desktopEpoch='next';await poll().run()}
    if(exit==='pagehide')server.pagehide();
    assert.equal(server.track.stopped,true,exit);
    assert.equal(el('talkWidget').isConnected,false,exit);
    assert.equal(el('dialog').open,false,exit);
    assert.equal(el('dialogbody').innerHTML,'');
    assert.equal(calls.filter(c=>c.path==='/api/talk_end').length,1,exit);
  }
});

test('Closing a pending Talk request releases late permission and never starts work',async()=>{
  const {el,server,click,calls}=await browser(new Map(),[],true,true,{home:standaloneHome});
  let permission;
  server.permission=new Promise(resolve=>permission=resolve);
  const start=click('talk');
  await settle();
  assert.equal(el('talkWidget').isConnected,true);
  assert.equal(el('dialog').open,false);
  server.key({key:'Escape',preventDefault(){}});
  permission();
  await start;
  await settle();
  assert.equal(server.track.stopped,true);
  assert.equal(el('dialog').open,false);
  assert.ok(!calls.some(c=>c.path==='/api/talk_start'));
  server.denyMic=true;
  await click('talk');
  assert.equal(el('dialog').open,false);
  assert.match(el('snack').textContent,/microphone permission/i);
  assert.ok(!calls.some(c=>c.path==='/api/talk_start'));
});

test('Standalone Talk is unavailable to older, offline, paired or named workspaces',async()=>{
  for(const [pc,options] of [[true,{talkSession:false}],[true,{offline:true}],[false,{}],[true,projectHome()]]){
    const {el,server,click,calls}=await browser(new Map(),[],true,pc,{home:{...standaloneHome,...options}});
    assert.doesNotMatch(el('nav').innerHTML,/data-do="talk"/);
    await click('modes');
    assert.doesNotMatch(el('dialogbody').innerHTML,/data-do="talk"/);
    await click('talk');
    assert.equal(server.track,undefined);
    assert.ok(!calls.some(c=>c.path==='/api/talk_start'));
  }
});
async function talkBrowser(kind='desktop',entire=false,extra={}){
  const client=await browser(new Map(),[],true,true,{home:{...talkHome,...extra}});
  const {server,click,el}=client;
  const live=kind!=='desktop';
  server.liveEntire='all-live';
  server.windows=[desktopPermit];
  server.job={id:'job',topic:'one',mode:'desktop',desktopTalk:true,
    ...(live?{desktopLive:true,desktopGuide:kind==='guide'}:{}),
    state:'running',events:[],due:0,modified:1};
  await click('choose',live?'live':'desktop');
  if(entire)await el(live?'liveEntire':'desktopEntire').onclick();
  else await chooseWindow(el);
  if(kind==='act')await click('liveKind','act');
  el('prompt').value='Find the page count.';
  return client;
}

test('Desktop conversation works for manual and automatic tasks without changing their grants',async()=>{
  for(const scope of ['manual','window','entire']){
    const {el,click,server,calls,sent}=await talkBrowser('desktop',scope==='entire');
    if(scope==='window')await click('desktopToggle');
    assert.match(el('chips').innerHTML,/Talk with Relay · Off/);
    await click('desktopTalk');
    assert.match(el('chips').innerHTML,/Talk with Relay · On/);
    assert.match(el('chips').innerHTML,/background/);
    assert.equal(server.track,undefined);
    await click('send');
    assert.deepEqual(sent[0],{prompt:'Find the page count.',mode:'desktop',topic:'',
      ...(scope==='entire'?{desktopScope:'entire'}:{window:desktopPermit.id}),
      ...(scope==='manual'?{}:{desktopAuto:true})});
    assert.match(el('page').innerHTML,/End conversation/);
    assert.match(el('page').innerHTML,/What are you doing/);
    assert.equal(server.connected,true);
    await server.say("What have you already checked?");
    assert.deepEqual(calls.filter(c=>c.path==='/api/desktop_talk').map(c=>c.body),
      [{id:'job',text:'What have you already checked?'}]);
    assert.match(el('gameTalkState').textContent,/Checking the active window/);
    assert.ok(!calls.some(c=>['/api/steer','/api/live_game','/api/format_dictation'].includes(c.path)));
    await click('gameTalkOff','job');
    assert.equal(server.track.stopped,true);
    assert.ok(!calls.some(c=>c.path==='/api/action'));
  }
});

test('Live Guide and Act can talk on any desktop scope after a fresh running heartbeat, including in the background',async()=>{
  for(const kind of ['guide','act'])for(const entire of [false,true]){
    const {el,server,click,calls,sent,poll}=await talkBrowser(kind,entire);
    assert.match(el('chips').innerHTML,/data-do="desktopTalk" aria-pressed="false"/);
    await click('desktopTalk');
    delete server.job.desktopTalk;
    await click('startLive');
    assert.equal(sent[0].desktopGuide,kind==='guide');
    assert.equal(sent[0].window,entire?'all-live':desktopPermit.id);
    assert.equal(sent[0].desktopAuto,'live');
    assert.match(el('page').innerHTML,/Waiting for the desktop task/);
    await server.say('Stop.');
    assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
    server.document.hidden=true;
    server.progress={...server.job,modified:2,desktopTalk:true};
    delete server.progress.mode;
    await poll().run();
    assert.equal(server.connected,true);
    await server.say('What comes next?');
    assert.deepEqual(calls.find(c=>c.path==='/api/desktop_talk').body,{id:'job',text:'What comes next?'});
    delete server.progress.desktopTalk;
    server.progress.modified++;
    await poll().run();
    assert.equal(server.track.stopped,true);
    assert.equal(server.connected,false);
  }
});

test('Desktop resumes only on an explicit click after voice loss and reads the fresh pause flag',async()=>{
  const {el,server,click,calls,poll}=await talkBrowser();
  await click('desktopTalk');
  await click('send');
  server.progress={...server.job,desktopPaused:true,stage:'Reading the window'};
  delete server.progress.mode;
  await poll().run();
  assert.match(el('runStage').textContent,/Paused/);
  assert.equal(el('desktopResume').hidden,false);
  server.track.ended();
  await poll().run();
  assert.equal(server.track.stopped,true);
  assert.equal(el('desktopResume').hidden,false);
  const requests=()=>calls.filter(c=>c.path==='/api/desktop_resume').map(c=>c.body);
  await click('desktopResume','wrong-job');
  assert.deepEqual(requests(),[]);
  await click('desktopResume','job');
  assert.deepEqual(requests(),[{id:'job'}]);
  assert.equal(poll().delay,0);
  await poll().run();
  assert.equal(el('desktopResume').hidden,true);
  assert.equal(el('runStage').textContent,'Reading the window');
  await click('desktopResume','job');
  assert.equal(requests().length,1);
  assert.ok(!calls.some(c=>['/api/transcribe','/api/desktop_talk','/api/action'].includes(c.path)));
});

test('Paused Live tasks display voice and Stop instructions with no clickable Resume task',async()=>{
  for(const kind of ['guide','act']){
    const {el,server,click,calls,poll}=await talkBrowser(kind);
    server.job.desktopPaused=true;
    await click('desktopTalk');
    await click('startLive');
    assert.match(el('page').innerHTML,/Paused · Say “resume” or use Stop/);
    assert.doesNotMatch(el('page').innerHTML,/desktopResume|Resume task/);
    await click('desktopResume','job');
    assert.ok(!calls.some(c=>c.path==='/api/desktop_resume'));
    server.progress={...server.job};
    await click('gameTalkOff','job');
    await poll().run();
    assert.match(el('runStage').textContent,/Paused · Voice is off/);
    server.progress.desktopPaused=false;
    await poll().run();
    assert.doesNotMatch(el('runStage').textContent,/Paused/);
  }
});

test('A remembered Desktop grant never remembers conversation consent',async()=>{
  const storage=new Map([['relay.mode','desktop']]);
  const {el,click,server,sent,poll}=await browser(storage,[],true,true,{home:talkHome});
  server.desktopAccess={...entirePermit,remembered:true};
  server.job={mode:'desktop',id:'prior',state:'done'};
  await click('chat','one');
  await click('desktopTalk');
  el('prompt').value='Check the browser.';
  server.job={id:'job',topic:'one',mode:'desktop',state:'running',desktopTalk:true,modified:1};
  await click('send');
  assert.equal(server.connected,true);
  const firstTrack=server.track;
  server.progress=server.job={...server.job,state:'done',modified:2};
  await poll().run();
  assert.equal(firstTrack.stopped,true);
  assert.match(el('chips').innerHTML,/Talk with Relay · Off/);
  el('prompt').value='Check the browser again.';
  await click('send');
  assert.deepEqual(sent.map(body=>body.desktopAuto),['continue','continue']);
  assert.equal(server.track,firstTrack);
  assert.doesNotMatch(JSON.stringify([...storage]),/desktopTalk|gameTalk|Check the browser/);
});

test('Desktop conversation releases pending transcription on review, navigation, failure and Stop',async()=>{
  for(const exit of ['review','cancel','new','failed']){
    const {server,el,click,poll,calls}=await talkBrowser();
    await click('desktopTalk');
    await click('send');
    let resolve;
    await server.say(new Promise(r=>resolve=r));
    if(exit==='review'||exit==='failed'){
      server.progress=server.job={...server.job,modified:2,state:exit};
      await poll().run();
    }else await click(exit,'job');
    assert.equal(server.track.stopped,true,exit);
    assert.equal(calls.find(c=>c.path==='/api/transcribe').signal.aborted,true);
    resolve('Please pause.');
    await settle();
    assert.ok(!calls.some(c=>c.path==='/api/desktop_talk'));
    assert.equal(el('prompt').value,'');
  }
});

test('Desktop conversation needs a current task and microphone permission and closes on rejected send',async()=>{
  const {server,el,click,sent}=await talkBrowser();
  await click('desktopTalk');
  server.denyMic=true;
  await click('send');
  assert.equal(sent.length,0);
  assert.match(el('chips').innerHTML,/Talk with Relay · Off/);
  server.denyMic=false;
  let allow;
  server.permission=new Promise(r=>allow=r);
  await click('desktopTalk');
  const sending=click('send');
  await settle();
  el('prompt').value='Something else.';
  allow();
  await sending;
  assert.equal(sent.length,0);
  assert.equal(server.track.stopped,true);
  server.submitError='The desktop selection expired.';
  await click('desktopTalk');
  await click('send');
  assert.equal(sent.length,1);
  assert.equal(server.track.stopped,true);
  assert.equal(server.closed,true);
  assert.match(el('chips').innerHTML,/Talk with Relay · Off/);
});

test('The broad conversation switch replaces the game switch and is absent if the server disables voice',async()=>{
  for(const enabled of [true,false]){
    const {el,click,server,calls}=await talkBrowser('act',false,{desktopTalk:enabled});
    el('prompt').value='Play 2048';
    el('prompt').oninput();
    assert.doesNotMatch(el('chips').innerHTML,/data-do="gameTalk"/);
    assert.equal(el('chips').innerHTML.includes('Talk with Relay'),enabled);
    if(enabled)assert.match(el('chips').innerHTML,/separate Firefox window/);
    await click('desktopTalk');
    server.job.liveGame=true;
    await click('startLive');
    if(!enabled){assert.equal(server.track,undefined);continue}
    await server.say('Move left.');
    assert.deepEqual(calls.find(c=>c.path==='/api/desktop_talk').body,{id:'job',text:'Move left.'});
    await click('gameTalkOff','job');
  }
  const {el,click,home,server,poll}=await talkBrowser();
  await click('desktopTalk');
  home.desktopEpoch='restart';
  await poll().run();
  assert.match(el('chips').innerHTML,/Talk with Relay · Off/);
  await click('send');
  assert.equal(server.track,undefined);
});

async function gameBrowser(overrides={}){
  const client=await browser(new Map(),[],true,true,
    {home:{liveDesktop:true,desktopEpoch:'boot',liveGameVoice:true,...overrides}});
  const {server,el,click}=client;
  server.windows=[{id:'win',name:'Firefox'}];
  server.job={id:'job',topic:'one',mode:'desktop',desktopLive:true,desktopGuide:false,
    liveGame:true,state:'running',events:[],due:0,modified:1};
  await click('choose','live');
  await el('desktopWindows').onclick({target:{closest:()=>({dataset:{window:'0'}})}});
  client.prompt=value=>{el('prompt').value=value;el('prompt').oninput()};
  client.prompt('Play 2048 in Firefox until game over');
  assert.doesNotMatch(el('chips').innerHTML,/data-do="gameTalk"/);
  await click('liveKind','act');
  return client;
}

test('2048 voice requires a supported prompt, local speech model and explicit per-task opt-in',async()=>{
  const {el,click,server,prompt,sent}=await gameBrowser();
  for(const text of ['Play 2048','Play 2048 until the game is over','Open Firefox and play 2048 until game over']){
    prompt(text);
    assert.match(el('chips').innerHTML,/data-do="gameTalk" aria-pressed="false"/);
  }
  await click('gameTalk');
  assert.match(el('chips').innerHTML,/even in the background/);
  assert.equal(server.track,undefined);
  prompt('Play 2048 and type into another app');
  assert.doesNotMatch(el('chips').innerHTML,/data-do="gameTalk"/);
  prompt('Play 2048');
  assert.match(el('chips').innerHTML,/data-do="gameTalk" aria-pressed="false"/);
  await click('startLive');
  assert.equal(sent.length,1);
  assert.equal(server.track,undefined);
  const unavailable=await gameBrowser({liveGameVoice:false});
  assert.doesNotMatch(unavailable.el('chips').innerHTML,/data-do="gameTalk"/);
  await unavailable.click('gameTalk');
  await unavailable.click('startLive');
  assert.equal(unavailable.server.track,undefined);
});

test('2048 voice segments short commands in a background tab only after the job confirms a board',async()=>{
  const {el,click,server,calls,poll,events,sent}=await gameBrowser();
  server.job.liveGame=false;
  await click('gameTalk');
  await click('startLive');
  assert.equal(sent.length,1);
  assert.equal(sent[0].gameTalk,undefined);
  assert.match(el('page').innerHTML,/Waiting for the 2048 board/);
  assert.match(el('page').innerHTML,/Ctrl\+Shift\+F8/);
  await server.say('Stop.');
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
  server.document.hidden=true;
  events.visibilitychange();
  server.progress={...server.job,liveGame:true,modified:2};
  delete server.progress.mode; // The API returns mode in /thread only.
  await poll().run();
  assert.equal(server.connected,true);
  server.sound(0,6);
  server.sound(0.2,0.01);
  server.sound(0,0.6);
  server.sound(0.3,6);
  server.sound(0,0.6);
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
  await server.say('Do not stop. <img>');
  assert.match(el('gameTalkState').textContent,/No matching command/);
  assert.ok(!calls.some(c=>c.path==='/api/live_game'));
  const audio=calls.find(c=>c.path==='/api/transcribe');
  assert.ok(audio.pcm.length>=13000&&audio.pcm.length<=14000);
  assert.equal(Math.max(...audio.pcm),6553);
  for(const phrase of ['Relay, pause.', 'Why that move?', 'What are you doing?', 'Resume!',
    'Move left.', 'Go up.', 'Right.', 'Slide down.','Stop the game.'])await server.say(phrase);
  assert.deepEqual(calls.filter(c=>c.path==='/api/live_game').map(c=>c.body),
    ['pause','why','status','resume','left','up','right','down','stop'].map(command=>({id:'job',command})));
  assert.ok(!calls.some(c=>c.path==='/api/format_dictation'||c.path==='/api/steer'));
  assert.equal(el('prompt').value,'');
  assert.equal(server.track.stopped,true);
  assert.equal(server.closed,true);
  assert.equal(server.connected,false);
});

test('2048 voice keeps the whole phrase if recognition ends mid-sentence and accepts a quick Stop',async()=>{
  const {click,server,calls}=await gameBrowser();
  await click('gameTalk');
  await click('startLive');
  const audio=()=>calls.filter(c=>c.path==='/api/transcribe');
  const commands=()=>calls.filter(c=>c.path==='/api/live_game').map(c=>c.body.command);
  let resolve;
  await server.say(new Promise(r=>{resolve=r}));
  // Synthetic negative samples mark "don't" spoken during the first recognition.
  server.sound(-0.4,0.2);
  server.sound(0,0.1);
  resolve('Status.');
  await settle();
  await server.say("Don't move left.");
  assert.equal(audio().length,2);
  assert.equal(Math.min(...audio()[1].pcm),-13107);
  assert.equal(Math.max(...audio()[1].pcm),6553);
  assert.deepEqual(commands(),['status']);
  await server.say(new Promise(r=>{resolve=r}));
  await server.say('Stop.');
  assert.equal(audio().length,3);
  resolve('Why?');
  await settle();
  assert.equal(audio().length,4);
  assert.deepEqual(commands(),['status','why','stop']);
  assert.equal(server.track.stopped,true);
});

test('2048 voice retains only the latest complete follow-up and expires it after three seconds',async()=>{
  const {click,server,calls}=await gameBrowser();
  await click('gameTalk');
  await click('startLive');
  const audio=()=>calls.filter(c=>c.path==='/api/transcribe');
  let resolve;
  await server.say(new Promise(r=>{resolve=r}));
  server.sound(-0.4,0.18);
  server.sound(0,0.5);
  await server.say('Pause.');
  assert.equal(audio().length,1);
  resolve('Status.');
  await settle();
  assert.equal(audio().length,2);
  assert.equal(Math.min(...audio()[1].pcm),0);
  await server.say(new Promise(r=>{resolve=r}));
  await server.say('Resume.');
  server.sound(0,3.1);
  resolve('Why?');
  await settle();
  assert.equal(audio().length,3);
  assert.deepEqual(calls.filter(c=>c.path==='/api/live_game').map(c=>c.body.command),['status','pause','why']);
  await click('gameTalkOff','job');
});

test('2048 voice cancels pending speech on mic off, Stop, game end, lost controller and navigation',async()=>{
  for(const exit of ['gameTalkOff','cancel','done','detached','new','pagehide','timeout','stalled speech','mic lost']){
    const {click,server,poll,calls,timers}=await gameBrowser();
    await click('gameTalk');
    await click('startLive');
    let resolve;
    await server.say(new Promise(r=>{resolve=r}));
    await server.say('Move down.');
    const audio=calls.find(c=>c.path==='/api/transcribe');
    assert.equal(audio.signal.aborted,false);
    if(exit==='done'||exit==='detached'){
      server.progress={...server.job,state:exit==='done'?'done':'running',modified:2};
      delete server.progress.liveGame;
      server.job=server.progress;
      await poll().run();
    }else if(exit==='pagehide')server.pagehide();
    else if(exit==='timeout')[...timers].find(([,delay])=>delay===12000)[0]();
    else if(exit==='stalled speech')[...timers].find(([,delay])=>delay===15000)[0]();
    else if(exit==='mic lost')server.track.ended();
    else await click(exit,'job');
    assert.equal(server.track.stopped,true,exit);
    assert.equal(server.closed,true,exit);
    assert.equal(audio.signal.aborted,true,exit);
    resolve('Move right.');
    await settle();
    assert.equal(calls.filter(c=>c.path==='/api/transcribe').length,1,exit);
    assert.ok(!calls.some(c=>c.path==='/api/live_game'),exit);
  }
});

test('2048 mic denial or late permission cannot submit a task, and rejected starts release the mic',async()=>{
  const {el,click,server,sent,prompt}=await gameBrowser();
  await click('gameTalk');
  server.denyMic=true;
  await click('startLive');
  assert.equal(sent.length,0);
  assert.equal(server.closed,true);
  assert.ok(el('prompt').value.includes('2048'));
  server.denyMic=false;
  let allow;
  server.permission=new Promise(r=>{allow=r});
  const pending=click('startLive');
  await settle();
  prompt('Play 2048 for me');
  allow();
  await pending;
  assert.equal(sent.length,0);
  assert.equal(server.track.stopped,true);
  server.submitError='Expired';
  await click('startLive');
  assert.equal(sent.length,1);
  assert.equal(server.track.stopped,true);
  assert.equal(server.closed,true);
  const late=await gameBrowser();
  await late.click('gameTalk');
  late.server.permission=new Promise(r=>{allow=r});
  const request=late.click('startLive');
  await settle();
  await late.click('new');
  await request;
  allow();
  await settle();
  assert.equal(late.sent.length,0);
  assert.equal(late.server.track.stopped,true);
});

test('live desktop plans are escaped, update when revised, and clear at the next part', async () => {
  const {el,click,poll,server}=await browser(new Map([['relay.mode','desktop']]));
  server.desktopAccess=entirePermit;
  server.job={id:'job',topic:'one',mode:'desktop',state:'running',due:0,modified:1,
    events:['Part 1 of 2','Plan · Check <status>','Step 1 · Switched apps']};
  await click('chat','one');
  assert.match(el('page').innerHTML,/Task plan/);
  assert.match(el('page').innerHTML,/Check &lt;status&gt;/);
  assert.doesNotMatch(el('page').innerHTML,/Check <status>/);
  server.progress={...server.job,modified:2,events:[...server.job.events,'Revised plan · Check confirmation','Step 2 · Click']};
  await poll().run();
  assert.equal(el('desktopGoals').textContent,'Revised plan · Check confirmation');
  assert.equal(el('lastEvent').textContent,'Step 2 · Click');
  server.progress.events.push('Part 2 of 2');
  server.progress.modified++;
  await poll().run();
  assert.equal(el('desktopPart').textContent,'Part 2 of 2');
  assert.equal(el('desktopPlan').hidden,true);
  assert.equal(el('runEvent').hidden,true);
});

test('progress patches the live response, supports steering, and reloads only on completion', async () => {
  const { el, click, poll, server, calls } = await browser();
  server.job = {id:'job', topic:'one', state:'queued', due:0, modified:1};
  el('prompt').value='Check my files.';
  await click('send');
  assert.equal(poll().delay,0);
  const original=el('page').innerHTML;
  assert.match(original,/data-do="cancel"/);
  assert.match(original,/data-do="steer"[^>]*hidden/);
  const threadCount=()=>calls.filter(c=>c.path==='/api/thread').length;
  assert.equal(threadCount(),1);
  server.progress = {id:'job', topic:'one', state:'running', modified:2, answer:'<answer>', model:'selected model',
    elapsed:67, stage:'Reading a file', events:['Started','Checked rows'], can_steer:true};
  await poll().run();
  assert.equal(poll().delay,300);
  assert.deepEqual(calls.at(-1),{path:'/api/progress',body:{id:'job'}});
  assert.equal(el('page').innerHTML,original);
  assert.equal(el('liveAnswer').innerHTML,'&lt;answer&gt;');
  assert.equal(el('runStage').textContent,'Reading a file');
  assert.equal(el('runTime').textContent,'1:07');
  assert.equal(el('lastEvent').textContent,'Checked rows');
  assert.equal(el('runModel').textContent,'selected model');
  assert.equal(el('steerJob').hidden,false);
  await click('steer','job');
  assert.match(el('dialogbody').innerHTML,/maxlength="2000"/);
  el('steerText').value=' '.repeat(4);
  await click('sendSteer','job');
  assert.match(el('msg').textContent,/2,000/);
  el('steerText').value='Use the latest file.';
  await click('sendSteer','job');
  assert.deepEqual(calls.at(-1),{path:'/api/steer',body:{id:'job', text:'Use the latest file.'}});
  assert.equal(poll().delay,0);
  Object.assign(server.progress,{modified:3, can_steer:false, answer:'',stage:'Applying your instruction'});
  await poll().run();
  assert.equal(el('steerJob').hidden,true);
  assert.equal(el('liveAnswer').innerHTML,'');
  assert.equal(threadCount(),1);
  Object.assign(server.job,{state:'done',answer:'Complete'});
  server.progress.state='done';
  await poll().run();
  assert.equal(threadCount(),2);
  assert.match(el('page').innerHTML,/Complete/);
  assert.equal(el('compose').hidden,false);
  assert.ok(poll().delay>300);
});

test('old progress cannot change another chat, and scheduled work stays at idle cadence', async () => {
  const { el, click, poll, server } = await browser();
  server.job={id:'late',topic:'one',state:'queued',due:Date.now()/1000+3600};
  await click('chat','one');
  assert.ok(poll().delay>300);
  server.job.state='running';
  await click('chat','one');
  let finish;
  server.progress=new Promise(resolve=>{finish=resolve});
  const pending=poll().run();
  await click('new');
  const original=el('page').innerHTML;
  finish({id:'late',topic:'one',state:'running',answer:'stale',stage:'Reading',elapsed:12,events:[]});
  await pending;
  assert.equal(el('page').innerHTML,original);
  assert.equal(el('liveAnswer').innerHTML,'');
  assert.ok(poll().delay>300);
});

test('offline profile suggests the local kit when the server or loaded model is missing',async()=>{
  const {el,click,server}=await browser(new Map(),[],false,true,{home:{offline:true}});
  server.modelError='Could not reach LM Studio. Start its local server in Developer, then retry.';
  await click('settings');
  await settle();
  assert.match(el('modelList').innerHTML,/verified offline kit model/);
  assert.doesNotMatch(el('modelList').innerHTML,/Start Relay/);
  server.modelError='';
  server.models={models:[]};
  await click('scan');
  assert.match(el('modelList').innerHTML,/verified offline kit model/);
});

test('offline Settings reconnects without submitting a typed API token or resetting choices', async () => {
  const {el,click,calls,server,poll}=await browser(new Map(),[],false,true,{models:{models:[oraModel]}});
  server.modelError='Could not reach LM Studio. Start its local server in Developer, then retry.';
  await click('settings');
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(el('modelList').innerHTML,/Start Relay/);
  const count=()=>calls.filter(c=>c.path==='/api/models').length;
  const before=count();
  el('lmkey').value='unsaved';
  server.modelError='';
  await poll().run();
  assert.equal(count(),before);
  el('lmkey').value='';
  await poll().run();
  assert.equal(count(),before+1);
  assert.match(el('modelList').innerHTML,/Qwen4 35B Ora/);
  await poll().run();
  assert.equal(count(),before+1);
});

test('regular Settings offers Ora and one response speed control',async()=>{
  const {el,click,calls,home}=await browser(new Map(),[],false,true,{models:{models:[oraModel]}});
  await click('settings');await settle();
  const html=el('modelList').innerHTML;
  assert.match(html,/<label for="responseSpeed">Response speed<\/label>/);
  assert.match(html,/Qwen4 35B Ora/);
  assert.doesNotMatch(html,/reviewDepth|agentchoice|reasoningchoice|visionchoice/);
  el('responseSpeed').value='default';
  await click('saveSettings');
  assert.deepEqual(calls.find(c=>c.path==='/api/configure').body,
    {model:oraModel,agent_model:'',vision_model:'',reasoning_model:'',fast:false});
  assert.equal(home.fast,false);
  await click('settings');await settle();
  assert.match(el('modelList').innerHTML,/value="default" selected/);
});

test('only Settings requests model details and verifies Ora is available before saving',async()=>{
  const {el,click,calls,server}=await browser();
  const models=()=>calls.filter(c=>c.path==='/api/models');
  assert.deepEqual(models()[0].body,{residency:true});
  await click('settings');await settle();
  assert.deepEqual(models().at(-1).body,{details:true,residency:true});
  assert.match(el('modelList').innerHTML,/Load Qwen4 35B Ora in LM Studio/);
  assert.doesNotMatch(el('modelList').innerHTML,/data-do="saveSettings"/);
  server.models={models:[oraModel]};
  await click('scan');
  assert.match(el('modelList').innerHTML,/data-do="saveSettings"/);
});

test('regular model settings ignore retired model roles and comparison records',async()=>{
  const {el,click,server,calls}=await browser();
  server.models={models:[oraModel,'old'],vision_models:['vision'],previous:{model:'old'},
    comparisons:[{text:'test<sample>',vision:'vision',date:'2026-12-23',matched:7}]};
  await click('settings');await settle();
  assert.doesNotMatch(el('modelList').innerHTML,/Restore old|test&lt;sample&gt;|data-do="restoreModel"/);
  assert.match(el('modelList').innerHTML,/Qwen4 35B Ora/);
  assert.ok(!calls.some(c=>c.path==='/api/configure'));
});

test('Ora model description is escaped and opening settings does not save',async()=>{
  const {el,click,server,calls}=await browser();
  server.models={models:[oraModel,'tools'],guide:{
    [oraModel]:{description:'Draft <reports>'},tools:{description:'Calls tools'}
  }};
  await click('settings');await settle();
  assert.match(el('modelList').innerHTML,/Draft &lt;reports&gt;/);
  assert.doesNotMatch(el('modelList').innerHTML,/<reports>|Calls tools/);
  assert.ok(!calls.some(c=>c.path==='/api/configure'));
});

async function steeringDialog(storage=new Map()){
  const page=await browser(storage,[],true);
  page.server.job={id:'job',topic:'one',state:'running',can_steer:true,modified:1};
  page.server.transcript='latest';
  await page.click('chat','one');
  await page.click('steer','job');
  assert.match(page.el('dialogbody').innerHTML,/id="steerMic"/);
  page.el('prompt').value='Leave my main draft alone.';
  return page;
}

test('Steer dictation replaces only selected guidance, then waits for explicit send',async()=>{
  const {el,click,calls,server,sent}=await steeringDialog();
  const text=el('steerText');
  text.value='Use previous reports.';
  text.selectionStart=4;text.selectionEnd=12;
  await click('dictateSteer');
  assert.equal(el('voice').beforeId,'steerTools');
  assert.equal(el('steerTools').hidden,true);
  assert.equal(text.readOnly,true);
  el('voiceStop').onclick();
  await settle();
  assert.ok(server.track.stopped);
  assert.deepEqual(calls.find(c=>c.path==='/api/transcribe').pcm,[16384,-16383]);
  assert.ok(!calls.some(c=>c.path==='/api/format_dictation'),'Verbatim needs no language model');
  assert.equal(text.value,'Use latest reports.');
  assert.equal(text.lastEvent,'input');
  assert.equal(text.readOnly,false);
  assert.equal(el('prompt').value,'Leave my main draft alone.');
  assert.equal(el('voice').beforeId,'promptTools');
  assert.equal(el('voice').hidden,true);
  assert.equal(el('steerTools').hidden,false);
  assert.equal(sent.length,0);
  assert.ok(!calls.some(c=>c.path==='/api/steer'));
  await click('sendSteer','job');
  assert.deepEqual(calls.filter(c=>c.path==='/api/steer').map(c=>c.body),[{id:'job',text:'Use latest reports.'}]);
});

test('cancel and close release Steer microphone, and main dictation still works',async()=>{
  const {el,click,server,calls}=await steeringDialog();
  el('steerText').value='Keep this';
  await click('dictateSteer');
  el('voiceCancel').onclick();
  await settle();
  assert.ok(server.track.stopped);
  assert.equal(el('dialog').open,true);
  assert.equal(el('steerText').value,'Keep this');
  assert.equal(el('voice').beforeId,'promptTools');
  await click('dictateSteer');
  assert.equal(server.track.stopped,false);
  await click('close');
  await settle();
  assert.ok(server.track.stopped);
  assert.equal(el('voice').beforeId,'promptTools');
  assert.equal(el('voice').hidden,true);
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'||c.path==='/api/steer'));
  await click('new');
  el('mic').onclick();
  await settle();
  el('voiceStop').onclick();
  await settle();
  assert.equal(el('prompt').value,'latest');
  assert.equal(el('promptTools').hidden,false);
  assert.ok(server.track.stopped);
});

test('closing Steer aborts a pending transcription and ignores its late result',async()=>{
  const {el,click,server,calls}=await steeringDialog();
  let finish;
  server.transcript=new Promise(resolve=>{finish=resolve});
  await click('dictateSteer');
  el('voiceStop').onclick();
  await settle();
  const request=calls.find(c=>c.path==='/api/transcribe');
  assert.ok(request);
  await click('close');
  assert.equal(request.signal.aborted,true);
  finish('stale text');
  await settle();
  assert.equal(el('steerText').value,'');
  assert.equal(el('prompt').value,'Leave my main draft alone.');
  assert.ok(!calls.some(c=>c.path==='/api/steer'));
});

const savedVoice=(choice,custom=[])=>new Map([
  ['relay.voiceModes',JSON.stringify({choice,custom})]
]);

async function recordMessage({el}){
  await el('mic').onclick();
  el('voiceStop').onclick();
  await settle();
}

test('denied microphone preserves typed input and never sends audio',async()=>{
  const {el,server,calls}=await browser(new Map(),[],true);
  el('prompt').value='Typed request';
  server.denyMic=true;
  await el('mic').onclick();
  assert.equal(el('prompt').value,'Typed request');
  assert.equal(el('prompt').readOnly,false);
  assert.equal(el('voice').hidden,true);
  assert.match(el('snack').textContent,/blocked/);
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
});

function checkFormatting({server,calls,sent},mode,target,instructions=''){
  const requests=calls.filter(c=>c.path==='/api/format_dictation');
  assert.equal(requests.length,1);
  assert.equal(server.formatRequest.headers.Authorization,'Bearer fake');
  // Never include existing typed text, history, or another saved style in a rewrite.
  assert.deepEqual({instructions:'',...requests[0].body},{mode,target,text:server.transcript,instructions});
  assert.equal(sent.length,0);
  assert.ok(!calls.some(c=>c.path==='/api/steer'));
}

test('Smart prompt rewrites only the spoken selection and can restore it without losing typed text',async()=>{
  const storage=savedVoice('smart');
  const page=await browser(storage,[],true);
  const {el,server}=page;
  server.transcript='um, compare the totals';
  server.formatted='compare totals';
  const input=el('prompt');
  input.value='Please check everything today.';
  input.selectionStart=7;input.selectionEnd=23;
  await recordMessage(page);
  checkFormatting(page,'smart','message');
  assert.equal(input.readOnly,false);
  assert.equal(input.value,'Please compare totals today.');
  assert.equal(el('promptTools').hidden,false);
  el('voiceRestore').onclick();
  assert.equal(input.value,'Please um, compare the totals today.');
  el('voiceRestore').onclick();
  assert.equal(input.value,'Please compare totals today.');
  assert.ok(!JSON.stringify([...storage]).includes(server.transcript));
});

test('review after typing offers the original separately and clears it on navigation',async()=>{
  const page=await browser(savedVoice('cleanup'),[],true);
  const {el,click,server}=page;
  server.transcript='So, um, compare the reports';
  server.formatted='Compare the reports.';
  await recordMessage(page);
  const edit='Compare the reports for May only.';
  el('prompt').value=edit;
  el('voiceRestore').onclick();
  assert.equal(el('prompt').value,edit);
  assert.equal(el('voiceAlternate').value,server.transcript);
  assert.equal(el('voiceAlternate').hidden,false);
  await click('new');
  assert.equal(el('voiceAlternate').value,'');
  assert.equal(el('voiceReview').hidden,true);
  assert.equal(el('voiceRestore').onclick,null);
});

test('guidance near the character limit keeps the original if formatting will not fit',async()=>{
  const page=await steeringDialog(savedVoice('agent'));
  const {el,click,server}=page;
  const input=el('steerText');
  const prefix='a'.repeat(1990)+' ';
  input.value=prefix;
  input.selectionStart=input.selectionEnd=prefix.length;
  server.transcript='April';
  server.formatted='Focus on April only.';
  await click('dictateSteer');
  el('voiceStop').onclick();
  await settle();
  checkFormatting(page,'agent','steer');
  assert.equal(input.value,prefix+server.transcript);
  assert.equal(input.readOnly,false);
  assert.equal(el('steerRestore').hidden,true);
  el('steerRemove').onclick();
  assert.equal(input.value,prefix);
  assert.equal(el('steerReview').hidden,true);
});

test('Steer shares the selected dictation mode and keeps guidance separate from the main message',async()=>{
  const storage=savedVoice('cleanup');
  const page=await steeringDialog(storage);
  const {el,click,server}=page;
  const choice=el('steerVoiceChoice');
  assert.equal(choice.value,'cleanup');
  choice.value='agent';
  choice.onchange();
  assert.equal(el('voiceChoice').value,'agent');
  assert.equal(JSON.parse(storage.get('relay.voiceModes')).choice,'agent');
  server.transcript='uh, focus on April';
  server.formatted='Objective — Focus on April.';
  await click('dictateSteer');
  el('voiceStop').onclick();
  await settle();
  checkFormatting(page,'agent','steer');
  assert.equal(el('steerText').value,server.formatted);
  el('steerRestore').onclick();
  assert.equal(el('steerText').value,server.transcript);
  assert.equal(el('prompt').value,'Leave my main draft alone.');
});

test('a custom mode submits only the selected style and inserts an editable draft',async()=>{
  const styles=[
    {id:'custom-1',label:'Notes',instructions:'Use short bullets.'},
    {id:'custom-2',label:'Work',instructions:'Use an informal tone.'}
  ];
  const page=await browser(savedVoice('custom-1',styles),[],true);
  const {el,server}=page;
  server.transcript='buy milk and, uh, bread';
  server.formatted='- Buy milk\n- Buy bread';
    el('prompt').value='Shopping list';
    el('prompt').selectionStart=el('prompt').selectionEnd=el('prompt').value.length;
  await recordMessage(page);
  checkFormatting(page,'custom','message',styles[0].instructions);
    assert.equal(el('prompt').value,'Shopping list\n'+server.formatted);
    el('voiceRestore').onclick();
    assert.equal(el('prompt').value,'Shopping list '+server.transcript);
  assert.equal(el('prompt').readOnly,false);
});

test('unavailable formatter leaves the original transcript in the draft',async()=>{
  const page=await browser(savedVoice('cleanup'),[],true);
  const {el,server}=page;
  server.transcript='Um, check this.';
  server.formatError='The local model is offline.';
  await recordMessage(page);
  checkFormatting(page,'cleanup','message');
  assert.equal(el('prompt').value,server.transcript);
  assert.equal(el('prompt').readOnly,false);
  assert.equal(el('promptTools').hidden,false);
});

test('Use original aborts a slow formatter and a late reply cannot replace the draft',async()=>{
  const page=await browser(savedVoice('smart'),[],true);
  const {el,server}=page;
  server.transcript='Actually, just list the dates.';
  let finish;
  server.formatted=new Promise(resolve=>{finish=resolve});
  await recordMessage(page);
  checkFormatting(page,'smart','message');
  assert.equal(el('voiceRaw').hidden,false);
  el('voiceRaw').onclick();
  await settle();
  assert.ok(server.formatRequest.signal.aborted);
  assert.equal(el('prompt').value,server.transcript);
  el('prompt').value+=' By noon.';
  finish('stale result');
  await settle();
  assert.equal(el('prompt').value,server.transcript+' By noon.');
});

test('closing Steer cancels formatting and ignores late results',async()=>{
  const page=await steeringDialog(savedVoice('smart'));
  const {el,click,server}=page;
  let finish;
  server.formatted=new Promise(resolve=>{finish=resolve});
  await click('dictateSteer');
  el('voiceStop').onclick();
  await settle();
  checkFormatting(page,'smart','steer');
  await click('close');
  assert.ok(server.formatRequest.signal.aborted);
  finish('stale result');
  await settle();
  assert.equal(el('steerText').value,'');
  assert.equal(el('prompt').value,'Leave my main draft alone.');
});

test('Remove dictation restores the previous selection and refuses to overwrite later typing',async()=>{
  const page=await browser(savedVoice('smart'),[],true);
  const {el,server}=page,input=el('prompt');
  input.value='Use data only.';
  input.selectionStart=4;input.selectionEnd=8;
  server.transcript='the first sheet';
  server.formatted='the first worksheet';
  await recordMessage(page);
  el('voiceRestore').onclick();
  el('voiceRemove').onclick();
  assert.equal(input.value,'Use data only.');
  assert.equal(el('voiceReview').hidden,true);
  await recordMessage(page);
  input.value='My own edit';
  el('voiceRemove').onclick();
  assert.equal(input.value,'My own edit');
});

test('hold to talk releases the PC microphone on keyup without sending and does not start on a paired screen',async()=>{
  for(const pc of [true,false]){
    const page=await browser(new Map(),[],true,pc);
    const {el,events,server,calls,sent}=page;
    el('compose').hidden=false;
    const key={code:'Space',ctrlKey:true,shiftKey:true,target:el('prompt'),preventDefault(){}};
    events.keydown(key);
    await settle();
    events.keyup(key);
    await settle();
    assert.equal(calls.filter(c=>c.path==='/api/transcribe').length,pc?1:0);
    if(pc)assert.ok(server.track.stopped);
    assert.equal(sent.length,0);
  }
});

test('releasing before microphone permission resolves prevents a late recording',async()=>{
  const {el,events,server,calls}=await browser(new Map(),[],true);
  el('compose').hidden=false;
  const key={code:'Space',ctrlKey:true,shiftKey:true,target:el('prompt'),preventDefault(){}};
  events.keydown(key);events.keyup(key);
  await settle();
  assert.ok(server.track.stopped);
  assert.equal(el('voice').hidden,true);
  assert.ok(!calls.some(c=>c.path==='/api/transcribe'));
});

test('A narrow sidebar moves focus and Escape restores the main view',async()=>{
  const {click,server,el,events}=await browser();
  await click('sidebar');
  assert.equal(server.focus,'sidebarClose');
  assert.equal(el('mainView').inert,true);
  assert.equal(el('hamburger')['aria-expanded'],'true');
  let handled=0;
  const escape={key:'Escape',preventDefault(){handled++}};
  el('dialog').open=true;
  events.windowkeydown(escape);
  el('dialog').open=false;
  events.windowkeydown({...escape,isComposing:true});
  assert.equal(handled,0);
  events.windowkeydown(escape);
  assert.equal(handled,1);
  assert.equal(server.focus,'hamburger');
  assert.equal(el('mainView').inert,false);
  assert.equal(el('hamburger')['aria-expanded'],'false');
});
test('Navigation and a wider viewport both release the sidebar overlay',async()=>{
  const {click,server,el}=await browser();
  await click('sidebar');
  await click('new');
  assert.equal(el('mainView').inert,false);
  await click('sidebar');
  server.viewport.matches=false;
  server.viewport.changed();
  assert.equal(el('mainView').inert,false);
  assert.equal(server.focus,'sidebarClose');
});
