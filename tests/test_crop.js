// Synthetic raster headers and canvas calls. No browser, file uploads or downloads.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {File}=require('node:buffer');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const code=readFileSync(join(__dirname, '..', 'web','crop.js'),'utf8');
const settle=()=>new Promise(done=>setImmediate(done));

function png(width=1200,height=800){
  const bytes=Buffer.alloc(33);
  bytes.write('\x89PNG\r\n\x1a\n','latin1');
  bytes.write('IHDR',12);
  bytes.writeUInt32BE(width,16);
  bytes.writeUInt32BE(height,20);
  return new Blob([bytes]);
}
function fixture(deriveOnServer=false){
  const state={width:1200,height:800,choices:[],downloads:[],outputs:[],bitmaps:[],current:true};
  const listeners=new Set();
  const dialog={open:false,
    addEventListener(name,handler){assert.equal(name,'close');listeners.add(handler)},
    removeEventListener(name,handler){listeners.delete(handler)}
  };
  function closePop(){
    dialog.open=false;
    for(const listener of [...listeners])listener();
    state.nodes.relayCrop.isConnected=false;
  }
  function control(){
    return {disabled:false,hidden:false,isConnected:true,focus(){this.focused=true},
      get valueAsNumber(){return this.value===''?NaN:Number(this.value)}};
  }
  function canvas(){
    const draws=[];
    const ctx={drawImage(...args){draws.push(args)},clearRect(){},fillRect(){},strokeRect(){}};
    return Object.assign(control(),{draws,getContext(){return ctx},setPointerCapture(id){this.pointer=id},
      getBoundingClientRect(){return {left:30,top:20,width:300,height:200}},
      toBlob(done,type){
        assert.equal(type,'image/png');
        if(state.encode)state.encode(done);
        else done(new Blob(['png'],{type}));
      }});
  }
  function popup(title,html,id){
    assert.equal(title,'Crop image');
    assert.equal(id,'crop');
    state.markup=html;
    const nodes=state.nodes={dialog};
    for(const [,key] of html.matchAll(/id="([a-zA-Z]+)"/g))nodes[key]=control();
    nodes.cropSource=canvas();nodes.cropPreview=canvas();
    nodes.cropSave.disabled=nodes.cropTools.hidden=nodes.cropError.hidden=true;
    dialog.open=true;
  }
  const document={getElementById:id=>state.nodes[id],createElement(tag){
    assert.equal(tag,'canvas');
    const output=canvas();
    state.outputs.push(output);
    return output;
  }};
  async function createImageBitmap(blob,options){
    assert.equal(options.imageOrientation,'from-image');
    const image={width:state.width,height:state.height,closed:0,close(){this.closed++}};
    state.bitmaps.push(image);
    if(state.decode)await state.decode;
    return image;
  }
  const crypto={subtle:{async digest(algorithm,bytes){return require('node:crypto').createHash('sha256').update(new Uint8Array(bytes)).digest()}}};
  const setup=vm.runInNewContext(code+'\nsetupCrop',{document,createImageBitmap,AbortController,File,crypto});
  const editor=setup({popup,closePop,deriveOnServer,download(name,signal){
    state.downloads.push({name,signal});
    return state.source??png();
  }});
  state.open=(name='photo.png')=>editor.open(name,{isCurrent:()=>state.current,
    submit:async (result,signal)=>{
      state.choices.push({result,signal});
      if(state.onSubmit)await state.onSubmit(result,signal);
    }});
  state.close=closePop;state.dispose=editor.dispose;
  return state;
}
function move(node,type,x,y,id=1){
  node['on'+type]({type,button:0,pointerId:id,clientX:x,clientY:y});
}
function select(node){
  move(node,'pointerdown',255,170);
  move(node,'pointermove',110,90);
  move(node,'pointerup',105,70);
}
function arrow(node,key,shiftKey=false){
  let prevented=false;
  node.onkeydown({key,shiftKey,preventDefault(){prevented=true}});
  assert.ok(prevented);
}

test('crop translates reverse drags from displayed bounds to original PNG pixels and fractions',async()=>{
  const f=fixture(),done=f.open('original.png');
  await settle();
  const {cropSource:source,cropPreview:preview,cropSave:save}=f.nodes;
  assert.ok(f.markup.includes('aria-describedby="cropHelp cropSize"'));
  assert.equal(f.downloads[0].name,'original.png');
  assert.equal(save.disabled,true);
  select(source);
  assert.deepEqual(preview.draws.at(-1).slice(1,5),[300,200,600,400]);
  assert.equal(f.choices.length,0);
  await save.onclick();
  assert.equal(await done,true);
  const {name,file,crop}=f.choices[0].result;
  assert.equal(name,'original - crop.png');
  assert.equal(file.name,name);
  assert.equal(file.type,'image/png');
  assert.deepEqual(structuredClone(crop),{x:300,y:200,width:600,height:400,
    sourceWidth:1200,sourceHeight:800,normalized:{x:.25,y:.25,width:.5,height:.5}});
  assert.deepEqual(f.outputs[0].draws[0].slice(1),[300,200,600,400,0,0,600,400]);
  assert.equal(f.bitmaps[0].closed,1);
  assert.equal(f.nodes.dialog.open,false);
});

test('server crop binds the exact original without uploading browser pixels',async()=>{
  const f=fixture(true),done=f.open();
  await settle();
  select(f.nodes.cropSource);
  await f.nodes.cropSave.onclick();
  assert.equal(await done,true);
  const saved=f.choices[0].result;
  const hash=require('node:crypto').createHash('sha256').update(new Uint8Array(await png().arrayBuffer())).digest('hex');
  assert.equal(saved.sourceSha256,hash);
  assert.equal(saved.file,null);
  assert.equal(f.outputs.length,0);
  assert.equal(saved.crop.width,600);
});

test('crop keyboard, numeric controls, reset and cancellation remain in bounds',async()=>{
  const f=fixture(),done=f.open();
  await settle();
  const n=f.nodes,s=n.cropSource;
  assert.ok(s.focused);
  arrow(s,'ArrowLeft',true);arrow(s,'ArrowUp',true);arrow(s,'ArrowRight');arrow(s,'ArrowDown');
  assert.deepEqual(n.cropPreview.draws.at(-1).slice(1,5),[1,1,1199,799]);
  n.cropX.value='1202';n.cropX.onchange();
  n.cropHeight.value='-4';n.cropHeight.onchange();
  n.cropY.value='';n.cropY.onchange();
  assert.deepEqual(n.cropPreview.draws.at(-1).slice(1,5),[1199,1,1,1]);
  n.cropReset.onclick();
  assert.equal(n.cropSave.disabled,true);
  select(s);
  move(s,'pointerdown',20,8);move(s,'pointermove',190,88);
  move(s,'pointercancel',190,88);
  assert.deepEqual(n.cropPreview.draws.at(-1).slice(1,5),[300,200,600,400]);
  n.cropCancel.onclick();
  assert.equal(await done,false);
  assert.equal(f.choices.length,0);
  assert.equal(f.bitmaps[0].closed,1);
});

test('crop uses browser-oriented dimensions and clips captured pointers to image edges',async()=>{
  const f=fixture();f.width=800;f.height=1200;
  const done=f.open();
  await settle();
  const s=f.nodes.cropSource;
  move(s,'pointerdown',180,120);move(s,'pointermove',160,80,2);
  assert.equal(f.nodes.cropSave.disabled,true);
  move(s,'pointerup',430,-90);
  await f.nodes.cropSave.onclick();
  assert.ok(await done);
  const crop=f.choices[0].result.crop;
  assert.deepEqual([crop.x,crop.y,crop.width,crop.height],[400,0,400,600]);
});

test('crop rejects paths, foreign formats, invalid headers and oversized images before decoding',async()=>{
  const f=fixture();
  for(const path of ['https://example.invalid/a.png','C:\\data\\photo.png','../file.png','draw.svg'])
    assert.throws(()=>f.open(path),/Relay Files/);
  assert.equal(f.downloads.length,0);
  for(const source of [new Blob(),new Blob(['fake']),png(0),png(16385,1),png(6500,6500),
                        {size:8388609}]){
    f.source=source;
    const done=f.open();
    await settle();
    assert.ok(f.nodes.cropError.textContent);
    assert.equal(f.bitmaps.length,0);
    assert.equal(f.nodes.cropSave.disabled,true);
    f.close();
    assert.equal(await done,false);
  }
  f.source=png();
  const mismatch=f.open('photo.jpg');
  await settle();
  assert.equal(f.bitmaps.length,0);
  f.close();await mismatch;
});

test('crop verifies supported non-PNG raster dimensions and rejects oversized decoded frames',async()=>{
  for(const [ext,write] of [
    ['gif',b=>{b.write('GIF87a');b.writeUInt16LE(3,6);b.writeUInt16LE(4,8)}],
    ['bmp',b=>{b.write('BM');b.writeUInt32LE(40,14);b.writeUInt32LE(30,18);b.writeInt32LE(-20,22)}],
    ['webp',b=>{b.write('RIFF');b.write('WEBPVP8X',8);b[24]=12;b[27]=17}],
    ['jpeg',b=>{b.set([255,216,255,224,0,4,0,0,255,194,0,11,8,0,30,0,12])}]
  ]){
    const f=fixture(),raw=Buffer.alloc(42);
    write(raw);f.source=new Blob([raw]);f.width=30000;
    const done=f.open('test.'+ext);
    await settle();
    assert.equal(f.bitmaps[0].closed,1);
    assert.equal(f.nodes.cropSave.disabled,true);
    assert.match(f.nodes.cropError.textContent,/megapixels/);
    f.close();await done;
  }
});

test('crop cancellation and superseded downloads never update a newer dialog',async()=>{
  const f=fixture();
  let resolve;
  f.source=new Promise(done=>{resolve=done});
  const old=f.open('old.png');
  f.source=png();
  const fresh=f.open('next.png');
  assert.equal(await old,false);
  assert.equal(f.downloads[0].signal.aborted,true);
  resolve(png());
  await settle();
  assert.equal(f.bitmaps.length,1);
  assert.match(f.nodes.cropName.textContent,/next\.png/);
  f.close();
  assert.equal(await fresh,false);
  assert.equal(f.bitmaps[0].closed,1);
});

test('crop closes a late decoded bitmap when a user leaves or loses access',async()=>{
  const f=fixture();
  let decode;
  f.decode=new Promise(done=>{decode=done});
  const result=f.open();
  await settle();
  f.current=false;
  decode();
  assert.equal(await result,false);
  assert.equal(f.bitmaps[0].closed,1);
  assert.equal(f.choices.length,0);
});

test('crop failed encoding and rejected uploads preserve the edit for a deliberate retry',async()=>{
  const f=fixture(),done=f.open('a'.repeat(100)+'.png');
  await settle();
  const save=f.nodes.cropSave;
  select(f.nodes.cropSource);
  f.encode=send=>send({size:8388609,type:'image/png'});
  await save.onclick();
  assert.equal(f.choices.length,0);
  assert.match(f.nodes.cropError.textContent,/8 MB/);
  f.encode=null;
  f.onSubmit=()=>{throw Error('Could not save in Relay Files.')};
  await save.onclick();
  assert.equal(save.disabled,false);
  assert.equal(f.nodes.dialog.open,true);
  assert.match(f.nodes.cropError.textContent,/Relay Files/);
  f.onSubmit=null;
  await Promise.all([save.onclick(),save.onclick()]);
  assert.equal(await done,true);
  assert.equal(f.choices.length,2);
  assert.ok(f.choices[1].result.name.length<=110);
});

test('crop disposal during PNG encoding or upload blocks stale results and aborts work',async()=>{
  const f=fixture();
  let encode,finishUpload;
  f.encode=done=>{encode=done};
  const first=f.open();
  await settle();
  select(f.nodes.cropSource);
  const saving=f.nodes.cropSave.onclick();
  f.dispose();
  encode(new Blob(['png'],{type:'image/png'}));
  await saving;
  assert.equal(await first,false);
  assert.equal(f.choices.length,0);
  f.encode=null;
  f.onSubmit=()=>new Promise(done=>{finishUpload=done});
  const second=f.open();
  await settle();
  select(f.nodes.cropSource);
  const upload=f.nodes.cropSave.onclick();
  await settle();
  f.nodes.cropCancel.onclick();
  assert.ok(f.choices[0].signal.aborted);
  finishUpload();await upload;
  assert.equal(await second,false);
  assert.equal(f.bitmaps[1].closed,1);
});
