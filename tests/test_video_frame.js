// Synthetic file headers, paused media events and canvas callbacks only.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {File}=require('node:buffer');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const code=readFileSync(join(__dirname, '..', 'web','video-frame.js'),'utf8');
const png=()=>new Blob(['frame pixels'],{type:'image/png'});
function mp4(name='my private recording.MP4',type='video/mp4',brand='isom',compat='mp42'){
  const bytes=Buffer.alloc(48);
  bytes.writeUInt32BE(20);
  bytes.write('ftyp'+brand,4);
  bytes.write(compat,16);
  return new File([bytes],name,{type});
}
function webm(){
  return new File([Buffer.from('1a45dfa38b4282847765626d42878104','hex')],'clip.webm',{type:'video/webm'});
}
function fixture(){
  const state={videos:[],urls:[],released:[],attached:[],draws:[],timers:new Set(),messages:[],targets:[]};
  const dialog={open:false};
  const $=id=>state.nodes[id];
  const compose={hidden:false};
  state.nodes={compose,dialog};
  const listeners=new Map();
  const window={
    addEventListener(name,fn){listeners.set(name,fn)},
    removeEventListener(name,fn){if(listeners.get(name)===fn)listeners.delete(name)}
  };
  function control(){
    return {hidden:false,disabled:false,value:'',textContent:'',
      get valueAsNumber(){return this.value===''?NaN:Number(this.value)},
      setAttribute(k,v){this[k]=v},focus(){this.focused=true}};
  }
  function popup(title,html,tag){
    assert.equal(tag,'videoFrame');
    assert.equal(title,'Choose a video frame');
    if(env.liveDialog==='videoFrame')state.controller.cleanup();
    env.liveDialog=tag;
    state.markup=html;
    state.nodes={compose,dialog};
    for(const [,id] of html.matchAll(/id="(\w+)"/g))state.nodes[id]=control();
    $('frameTools').hidden=$('frameAttach').disabled=true;
    Object.assign($('framePreview'),{
      getContext(){return {drawImage(...args){state.draws.push(args)}}},
      toBlob(done,type){
        assert.equal(type,'image/png');
        if(state.encode)state.encode(done);
        else done(png());
      }
    });
    dialog.open=true;
  }
  function closePop(){
    if(env.liveDialog==='videoFrame')state.controller.cleanup();
    dialog.open=false;env.liveDialog='';
  }
  const document={createElement(tag){
    assert.equal(tag,'video');
    const video={readyState:0,seeking:false,at:0,duration:12.4,videoWidth:1280,videoHeight:720,
      pause(){this.paused=true},load(){this.reset=true},removeAttribute(k){delete this[k]},
      get currentTime(){return this.at},
      set currentTime(t){this.seeking=true;this.at=t}
    };
    state.videos.push(video);
    return video;
  }};
  const URL={
    createObjectURL(f){state.urls.push(f);return 'blob:local-'+state.urls.length},
    revokeObjectURL(url){state.released.push(url)}
  };
  const env=state.env={window,document,URL,File,$,popup,closePop,
    setTimeout(fn){state.timers.add(fn);return fn},clearTimeout(id){state.timers.delete(id)},
    notify(msg){state.messages.push(msg)},namedProject:()=>env.data.workspace.project!=='owner',
    data:{pc:true,workspace:{project:'owner',version:3},draftScope:'scope'},
    current:'topic',view:'chat',mode:'chat',ticket:'device',pageGeneration:1,
    liveDialog:'',branchDraft:null,changingProject:false,busy:false,isUploading:false,voice:{active:false},
    files:[],pcFiles:{request:()=>({targets:state.targets})},
    attach(file){
      assert.equal(dialog.open,false);
      assert.equal(state.released.length,state.urls.length);
      state.attached.push(file);
    }};
  state.controller=vm.runInNewContext(code+'\nsetupVideoFrame({attach})',env);
  state.choose=file=>{
    $('frameFile').files=file?[file]:[];
    return $('frameFile').onchange();
  };
  state.metadata=(overrides={})=>{
    const v=state.videos.at(-1);
    Object.assign(v,{readyState:1},overrides);
    v.onloadedmetadata();
    return v;
  };
  state.show=async(file=mp4(),overrides={})=>{
    await state.choose(file);
    const v=state.metadata(overrides);
    v.readyState=2;
    v.onloadeddata();
    return v;
  };
  state.input=(id,value)=>{$(id).value=String(value);$(id).oninput()};
  state.seeked=()=>{
    const v=state.videos.at(-1);
    v.seeking=false;v.readyState=2;v.onseeked();
  };
  state.hide=()=>listeners.get('pagehide')?.();
  return Object.assign(state,{$,open:state.controller.open});
}

test('Chat previews a local paused video and explicitly attaches only the selected PNG',async()=>{
  const f=fixture(),{$}=f;
  f.open();
  assert.match(f.markup,/accept="\.mp4,\.webm,video\/mp4,video\/webm"/);
  assert.equal($('frameFile').focused,true);
  assert.equal($('frameAttach').disabled,true);
  const file=mp4();
  await f.choose(file);
  assert.deepEqual(f.urls,[file]);
  const video=f.metadata();
  assert.equal(video.src,'blob:local-1');
  assert.equal(video.muted,true);
  assert.equal(video.disableRemotePlayback,true);
  assert.equal(video.autoplay,false);
  assert.equal(video.controls,false);
  assert.equal($('frameAttach').disabled,true);
  assert.equal($('frameSeek').max,'12399');
  assert.equal($('frameSeconds').max,'12.399');
  video.readyState=2;video.onloadeddata();
  assert.equal($('frameAttach').disabled,false);
  assert.match($('frameClock').textContent,/00:00:00\.000 \/ 00:00:12\.400/);
  f.input('frameSeconds','1.25');
  assert.equal(video.currentTime,1.25);
  assert.equal($('frameSeek').value,'1250');
  assert.equal($('frameAttach').disabled,true);
  assert.equal($('framePreview').hidden,true);
  await $('frameAttach').onclick();
  assert.deepEqual(f.attached,[]);
  f.seeked();
  assert.equal($('framePreview')['aria-label'],'Video frame at 00:00:01.250');
  assert.equal($('frameSeek')['aria-valuetext'],'00:00:01.250');
  assert.deepEqual(f.draws.at(-1),[video,0,0,1280,720]);
  assert.equal(f.timers.size,0);
  assert.deepEqual(f.attached,[]);
  await $('frameAttach').onclick();
  assert.equal(f.attached.length,1);
  const [image]=f.attached;
  assert.ok(image instanceof File);
  assert.equal(image.name,'Frame 00-00-01-250.png');
  assert.equal(image.type,'image/png');
  assert.equal(await image.text(),'frame pixels');
  assert.deepEqual(f.released,['blob:local-1']);
  assert.ok(video.reset&&video.paused&&!video.src);
  assert.equal($('framePreview').width,0);
  assert.equal($('frameFile').value,'');
  assert.equal(f.timers.size,0);
});
test('Agent WebM seeks use the displayed playback time and scale large frames proportionally',async()=>{
  const f=fixture(),{$}=f;
  f.env.mode='agent';f.env.view='new';
  f.open();
  const v=await f.show(webm(),{videoWidth:3840,videoHeight:2160,duration:7400});
  const canvas=$('framePreview');
  assert.ok(canvas.width<1920&&canvas.width*canvas.height<=1920000);
  assert.ok(Math.abs(canvas.width/canvas.height-16/9)<0.002);
  f.input('frameSeek',3612456);
  assert.equal($('frameSeconds').value,'3612.456');
  v.at=3612.46;
  f.seeked();
  assert.match($('frameStatus').textContent,/01:00:12\.460.+Scaled/);
  await $('frameAttach').onclick();
  assert.equal(f.attached[0].name,'Frame 01-00-12-460.png');
});
test('PC, Chat or Agent, composer state and attachment quota are checked before selecting',()=>{
  const states=[{ticket:''},{data:null},{data:{pc:false}},{mode:'desktop'},{mode:'docx'},
    {view:'files'},{branchDraft:{}},{changingProject:true},{isUploading:true},{busy:true},{voice:{active:true}},
    {mode:'agent',data:{pc:true,workspace:{project:'study'}}}];
  for(const overrides of states){
    const f=fixture();
    Object.assign(f.env,overrides);f.open();
    assert.equal(f.$('dialog').open,false);
  }
  const f=fixture();
  f.env.files=['one','two','three'];f.targets=[{}];
  f.open();
  assert.equal(f.$('dialog').open,false);
  assert.match(f.messages[0],/four files/);
  f.env.files=[];f.env.data.workspace.project='study';
  f.open();
  assert.match(f.markup,/this project/);
  assert.equal(f.$('dialog').open,true);
});
test('invalid paths, renamed streams, playlists, empty, malformed and oversized inputs never get object URLs',async()=>{
  const f=fixture();f.open();
  const huge=mp4();
  Object.defineProperty(huge,'size',{value:256*1024*1024+1});
  const candidates=['https://untrusted.test/a.mp4',{name:'fake.mp4',size:1},huge,
    mp4('../outside.mp4'),mp4('https://untrusted.test/a.mp4'),mp4('path\\clip.mp4'),mp4('v\u202e.mp4'),
    mp4('list.m3u8'),mp4('v.mp4','application/vnd.apple.mpegurl'),mp4('v.webm','video/webm'),
    mp4('v.mp4','','dash'),mp4('v.mp4','','isom','dash'),mp4('v.mp4','','avif'),
    new File([],'empty.mp4'),new File(['#EXTM3U\nhttps://untrusted.test/stream'],'list.mp4'),
    new File(['<MPD><BaseURL>https://untrusted.test</BaseURL></MPD>'],'list.webm'),
    new File([Buffer.from('1a45dfa38b4282846d6b76','hex')],'bad.webm')];
  for(const rejected of candidates){
    await f.choose(rejected);
    assert.ok(f.$('frameError').textContent);
    assert.equal(f.$('frameAttach').disabled,true);
    assert.equal(f.timers.size,0);
  }
  assert.deepEqual(f.urls,[]);
  assert.deepEqual(f.videos,[]);
  assert.deepEqual(f.attached,[]);
});
test('invalid dimensions, unknown duration, long and audio-only media are released immediately',async()=>{
  const f=fixture();f.open();
  for(const bad of [{videoWidth:4097},{videoHeight:0},{videoWidth:4096,videoHeight:4096},
    {videoHeight:0.1},{videoWidth:NaN},{duration:Infinity},{duration:NaN},{duration:0},{duration:21601}]){
    await f.choose(mp4());
    f.metadata(bad);
    assert.ok(f.$('frameError').textContent);
    assert.equal(f.$('frameAttach').disabled,true);
    assert.equal(f.released.length,f.urls.length);
    assert.equal(f.timers.size,0);
  }
  const v=await f.show();
  f.input('frameSeconds',2);
  v.videoWidth=6000;f.seeked();
  assert.equal(f.draws.length,1);
  assert.match(f.$('frameError').textContent,/megapixels/);
  assert.equal(f.released.length,f.urls.length);
});
test('rapid changes and invalid positions cannot attach stale pixels',async()=>{
  const f=fixture(),{$}=f;f.open();
  const v=await f.show();
  f.input('frameSeek',1700);f.input('frameSeek',2850);
  v.onseeked();
  assert.equal(f.draws.length,1);
  assert.equal($('frameAttach').disabled,true);
  f.seeked();
  for(const bad of ['',-1,12.4,1.2345,'invalid',Infinity]){
    f.input('frameSeconds',bad);
    v.onloadeddata();
    await $('frameAttach').onclick();
    assert.equal($('frameAttach').disabled,true);
    assert.match($('frameError').textContent,/Enter a time/);
    assert.equal(f.timers.size,0);
  }
  f.input('frameSeconds',2.85);
  assert.equal($('frameAttach').disabled,false);
  await $('frameAttach').onclick();
  assert.equal(f.attached.length,1);
  assert.equal(f.attached[0].name,'Frame 00-00-02-850.png');
});
test('late header and old decoder callbacks cannot replace a newer choice',async()=>{
  const f=fixture();f.open();
  const slow=mp4();
  let finish;
  slow.slice=(start,end)=>{
    assert.deepEqual([start,end],[0,4096]);
    return {arrayBuffer:()=>new Promise(resolve=>{finish=resolve})};
  };
  const request=f.choose(slow);
  const v=await f.show(webm());
  const lateError=v.onerror,lateFrame=v.onseeked;
  finish(await mp4().arrayBuffer());
  await request;
  assert.equal(f.urls.length,1);
  await f.show(mp4());
  lateError();lateFrame();
  assert.equal(f.draws.length,2);
  assert.equal(f.$('frameError').textContent,'');
  assert.deepEqual(f.released,['blob:local-1']);
  f.$('frameCancel').onclick();
  f.controller.cleanup();
  assert.deepEqual(f.released,['blob:local-1','blob:local-2']);
  assert.equal(f.$('dialog').open,false);
  assert.deepEqual(f.attached,[]);
});
test('cancel, pagehide, stale scope, quota change and dialog replacement prevent in-flight conversion',async()=>{
  for(const revoke of [
    f=>f.$('frameCancel').onclick(),f=>f.hide(),f=>f.controller.cleanup(),f=>{f.env.ticket='new'},
    f=>{f.env.data.workspace.version++},f=>{f.env.data.workspace.project='study'},
    f=>{f.env.data.draftScope='changed'},f=>{f.env.pageGeneration++},f=>{f.env.mode='agent'},
    f=>{f.env.current='other'},f=>{f.env.liveDialog='settings'},f=>{f.env.data=null},
    f=>{f.env.files=['a','b','c','d']},f=>f.open()
  ]){
    const f=fixture();f.open();
    await f.show();
    let finish;
    f.encode=done=>{finish=done};
    const pending=f.$('frameAttach').onclick();
    revoke(f);finish(png());await pending;
    assert.deepEqual(f.attached,[]);
    assert.deepEqual(f.released,['blob:local-1']);
    assert.equal(f.timers.size,0);
    if(f.env.liveDialog==='settings')assert.ok(f.$('dialog').open);
  }
});
test('timeouts, decode failures and bad canvas output allow a fresh choice without attachment',async()=>{
  const f=fixture();f.open();
  await f.choose(mp4());
  const timeout=[...f.timers][0];timeout();
  assert.match(f.$('frameError').textContent,/too long/);
  await f.choose(webm());
  f.videos.at(-1).onerror();
  assert.match(f.$('frameError').textContent,/browser/);
  const v=await f.show();
  f.input('frameSeconds',3);
  v.at=0;f.seeked();
  assert.match(f.$('frameError').textContent,/seek/);
  for(const encode of [cb=>cb(null),cb=>cb(new Blob([],{type:'image/png'})),
    cb=>cb({type:'image/png',size:8388609}),cb=>cb(new Blob(['bad'])),()=>{throw Error('blocked')}]){
    f.encode=encode;
    await f.show();
    await f.$('frameAttach').onclick();
    assert.match(f.$('frameError').textContent,/PNG/);
    assert.equal(f.$('frameFile').disabled,false);
    assert.equal(f.released.length,f.urls.length);
    assert.equal(f.timers.size,0);
  }
  assert.deepEqual(f.attached,[]);
});
test('the same selection cannot be queued twice',async()=>{
  const f=fixture();f.open();
  await f.show();
  let finish,calls=0;
  f.encode=done=>{calls++;finish=done};
  const button=f.$('frameAttach');
  const request=button.onclick();
  assert.equal(button.disabled,true);
  await button.onclick();
  finish(png());await request;
  await button.onclick();
  assert.equal(calls,1);
  assert.equal(f.attached.length,1);
  assert.deepEqual(f.released,['blob:local-1']);
});
