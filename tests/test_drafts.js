// No browser, network, actual prompts or machine storage.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','drafts.js'),'utf8');
const crypto=require('node:crypto').webcrypto;
const setup=vm.runInNewContext(source+'\nsetupDrafts',{crypto});

function fixture(){
  const records=new Map(),errors=[];
  let time=1700000000000;
  const storage={
    getItem:key=>records.get(key)??null,
    setItem:(key,text)=>records.set(key,text),
    removeItem:key=>records.delete(key)
  };
  const open=()=>setup({storage,now:()=>time++,onError:m=>errors.push(m)});
  const home={pc:true,draftScope:'sample-scope-123456',model:'first',items:[],
    topics:[{topic:'A',title:'Existing project'},{topic:'B',title:'Source'}],
    files:[{name:'image.png',size:320,ts:12.25},{name:'parts.csv',size:128,ts:17}]};
  const draft={topic:'A',prompt:{value:'Read the tray\nthen compare',selectionStart:5,
    selectionEnd:13,selectionDirection:'backward'},files:['image.png','parts.csv'],links:['B'],mode:'agent'};
  return {records,storage,errors,open,home,draft,advance:ms=>time+=ms};
}

test('drafts explicitly reopen after model changes and offline restart with exact selection and evidence',()=>{
  const {open,home,draft}=fixture();
  const saved=open().save(home,draft);
  const second=open();
  home.offline=true;home.model='replacement';home.vision_model='other';
  home.topics[1].title='Current source name';
  assert.equal(second.list(home).length,1);
  assert.equal(second.list(home)[0].blocked,'');
  assert.deepEqual(structuredClone(second.restore(home,saved.id)),{
    topic:'A',mode:'agent',text:draft.prompt.value,start:5,end:13,direction:'backward',
    files:['image.png','parts.csv'],links:[{topic:'B',title:'Current source name'}],
    skippedFiles:0,skippedLinks:0
  });
  assert.equal(open().list(home).length,1,'recovery is not a send');
});

test('branch drafts keep only their source pointer and change request ID on detach',()=>{
  const {open,home,draft,records}=fixture();
  const branch={id:'one',topic:'B',include:true};
  const input={mode:'chat',prompt:draft.prompt,branch:{...branch,grant:'private'}};
  const saved=open().save(home,input), second=open();
  assert.deepEqual(structuredClone(second.restore(home,saved.id).branch),branch);
  assert.doesNotMatch([...records.values()][0],/private/);
  assert.notEqual(second.save(home,{...input,branch:null}).revision,saved.revision);
  open().save(home,input);
  second.forgetTopic(home,'B');
  assert.equal(second.list(home).length,1);
  assert.equal(second.restore(home,saved.id).branch,undefined);
});

test('draft storage requires a PC session scope and clears only the signed-out workspace',()=>{
  const {open,home,draft,records}=fixture();
  const drafts=open(),saved=drafts.save(home,draft);
  for(const other of [{...home,pc:false},{...home,draftScope:null},{...home,draftScope:'invalid/path'}]){
    assert.equal(drafts.list(other).length,0);
    assert.equal(drafts.restore(other,saved.id),null);
    assert.equal(drafts.save(other,draft),null);
    assert.equal(drafts.clear(other),false);
  }
  const other={...home,draftScope:'other-session-456789'};
  assert.equal(drafts.restore(other,saved.id),null);
  drafts.save(other,draft);
  assert.equal(records.size,2);
  assert.equal(drafts.clear(home),true);
  assert.equal(open().list(home).length,0);
  assert.equal(open().list(other).length,1);
  assert.equal(records.size,1);
});

test('draft persistence excludes capabilities, raw uploads, schedules and PC paths',()=>{
  const {home,draft,records,open}=fixture();
  const hidden='private-fixture';
  Object.assign(home,{token:hidden,origin:hidden,folder:hidden});
  home.files[0].data=hidden;
  const drafts=open(),saved=drafts.save(home,{...draft,mode:'desktop',due:12345,
    desktopScope:'entire',desktopRemember:true,window:hidden,requestId:hidden,
    token:hidden,targets:[{root:hidden,path:hidden}],option:hidden,
    files:['image.png','C:\\private-fixture\\a.txt','../outside.txt','a/b.png'],
    links:['B','B','A','C:\\bad']});
  const raw=JSON.stringify([...records]);
  assert.doesNotMatch(raw,/private-fixture|desktop|window|token|outside|requestId|12345\b|C:\\|targets|option|Source/);
  const row=open().restore(home,saved.id);
  assert.equal(row.mode,'chat');
  assert.deepEqual(Array.from(row.files),['image.png']);
  assert.equal(row.links.length,1);
  assert.equal(row.links[0].topic,'B');
  for(const key of ['due','targets','window','desktopScope','option','token','requestId'])assert.ok(!(key in row));
});

test('typed paths and recognizable credential text are kept out of saved drafts',()=>{
  const {home,draft,records,open,errors}=fixture();
  const drafts=open();
  for(const value of ['Read C:\\Private\\file.txt','Open //example/share','\\\\server\\folder',
                       'Bearer example','API_KEY=example','access_token: example','x'.repeat(12001)]){
    drafts.save(home,draft);
    assert.equal(drafts.save(home,{...draft,prompt:{value}}),null);
    assert.equal(records.size,0);
  }
  assert.equal(errors.length,1);
  assert.equal(draft.prompt.value,'Read the tray\nthen compare');
});

test('edited, missing and unknown attachments and deleted links stay detached on restore',()=>{
  const {home,draft,open}=fixture();
  const drafts=open();
  draft.files.push('unlisted.pdf');
  const old=drafts.save(home,draft);
  home.files[0].ts++;
  home.files.pop();
  home.topics.pop();
  draft.prompt.value='Edited draft';
  const saved=drafts.save(home,draft);
  assert.equal(old.id,saved.id);
  const recovered=open().restore(home,saved.id);
  assert.equal(recovered.text,'Edited draft');
  assert.equal(recovered.files.length,0);
  assert.equal(recovered.links.length,0);
  assert.equal(recovered.skippedFiles,3);
  assert.equal(recovered.skippedLinks,1);
});

test('drafts skip unavailable chats and cannot resume an active job',()=>{
  const {home,draft,open}=fixture();
  const drafts=open(),saved=drafts.save(home,draft);
  for(const state of ['queued','running','review','applying']){
    home.items=[{topic:'A',state}];
    assert.ok(drafts.list(home)[0].blocked);
    assert.equal(drafts.restore(home,saved.id),null);
    assert.equal(drafts.save(home,draft),null);
  }
  home.items=[];
  home.topics=[];
  assert.equal(drafts.restore(home,saved.id),null);
  assert.ok(drafts.discard(home,saved.id));
  assert.equal(drafts.list(home).length,0);
});

test('acknowledged send clears only the submitted version and preserves later edits',()=>{
  const {home,draft,open}=fixture();
  const drafts=open(),original=drafts.save(home,draft);
  assert.equal(open().list(home).length,1);
  draft.prompt.value='A newer change';
  const updated=drafts.save(home,draft);
  assert.equal(original.id,updated.id);
  assert.equal(drafts.acknowledge(home,original),false);
  assert.equal(open().restore(home,updated.id).text,draft.prompt.value);
  assert.equal(drafts.acknowledge(home,updated),true);
  assert.equal(open().list(home).length,0);
});

test('new conversations and tabs keep separate drafts until discard, clear or topic deletion',()=>{
  const {home,draft,open}=fixture();
  const drafts=open(),old=drafts.save(home,draft);
  drafts.leave();
  const newer=drafts.save(home,draft);
  assert.notEqual(old.id,newer.id);
  open().save(home,{...draft,topic:'',prompt:{value:''},links:[],files:['image.png']});
  assert.equal(drafts.list(home).length,3);
  assert.ok(drafts.forgetTopic(home,'A'));
  const [image]=drafts.list(home);
  assert.equal(image.preview,'image.png');
  assert.equal(drafts.list(home).length,1);
  assert.equal(drafts.restore(home,image.id).topic,'');
  drafts.save(home,{prompt:{value:''}});
  assert.equal(drafts.list(home).length,0);
});

test('draft count and age are bounded even after repeated navigation',()=>{
  const {open,home,draft,advance,records}=fixture();
  const drafts=open();
  for(let i=0;i<12;i++){
    drafts.save(home,{...draft,prompt:{value:'Entry '+i}});
    drafts.leave();
  }
  assert.equal(drafts.list(home).length,8);
  assert.equal(drafts.list(home)[0].preview,'Entry 11');
  advance(15*86400000);
  assert.equal(open().list(home).length,0);
  assert.equal(records.size,0);
});

test('denied storage, malformed rows and quota errors leave the live editor intact',()=>{
  const {home,draft,open,storage,records,errors}=fixture();
  const drafts=open(),ticket=drafts.save(home,draft);
  const [[key,raw]]=records;
  records.set(key,'{');
  assert.equal(drafts.list(home).length,0);
  const row=JSON.parse(raw)[0];
  records.set(key,JSON.stringify([null,{...row,mode:'comfy',start:-100,end:99999,window:'ignored'}]));
  const item=drafts.restore(home,ticket.id);
  assert.equal(item.mode,'chat');
  assert.equal(item.start,0);
  assert.equal(item.end,draft.prompt.value.length);
  assert.equal(item.window,undefined);
  storage.setItem=()=>{throw Error('quota')};
  assert.equal(drafts.save(home,draft),null);
  storage.getItem=storage.removeItem=()=>{throw Error('denied')};
  assert.equal(drafts.restore(home,ticket.id),null);
  assert.equal(drafts.clear(home),false);
  assert.equal(errors.length,1);
  assert.equal(draft.prompt.value,'Read the tray\nthen compare');
});
