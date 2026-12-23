"use strict";

// Only the composer calls save. Loading the index never changes the composer,
// sends a message, chooses an app, schedules work or restores PC permissions.
function setupDrafts({storage,now=Date.now,onError=()=>{}}={}){
  const limit=8, lifetime=14*24*60*60*1000;
  const safeModes=['chat','agent','docx','xlsx','pptx'];
  const prefix='relay.drafts.v1.';
  const scope=value=>typeof value==='string'&&/^[a-zA-Z0-9_-]{16,128}$/.test(value);
  const sessionPrefix=home=>scope(home?.draftSession)?prefix+home.draftSession+'.':'';
  const validId=id=>typeof id==='string'&&/^[a-zA-Z0-9_-]{1,64}$/.test(id);
  const pointer=b=>validId(b?.id)&&typeof b?.include==='boolean'&&validId(b?.topic)
    ?{id:b.id,include:b.include,topic:b.topic}:null;
  const randomId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),
    b=>b.toString(16).padStart(2,'0')).join('');
  const validName=name=>typeof name==='string'&&name.length<=110&&!!name
    &&!/^[.]|[. ]$|[\\/:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]/.test(name);
  const validFile=file=>validName(file?.name)&&Number.isSafeInteger(file.size)
    &&file.size>=0&&Number.isFinite(file.ts);
  const sensitive=text=>/(?:\b[a-z]:[\\/]|\\\\[^\\\s]|(?:^|\s)\/\/[^\s/]+\/|\bbearer\s+\S+|\b(?:api[_ -]?key|access[_ -]?token)\s*[:=]\s*\S+)/i.test(text);
  const selection=(text,start,end,direction)=>{
    const index=n=>Number.isInteger(n)?Math.max(0,Math.min(n,text.length)):text.length;
    return {start:index(start),end:Math.max(index(start),index(end)),
      direction:['forward','backward'].includes(direction)?direction:'none'};
  };
  const unique=(items,valid,max)=>Array.isArray(items)?[...new Set(items.filter(valid))].slice(0,max):[];
  const active=new Set(['queued','running','applying','review']);
  let current=null,warned=false;
  function leave(){current=null}
  function warn(message){
    if(!warned){warned=true;onError(message)}
  }
  function access(home,fallback,action){
    if(home?.pc!==true||!scope(home.draftScope))return fallback;
    const session=sessionPrefix(home),legacy=prefix+home.draftScope,key=(session||prefix)+home.draftScope;
    try{
      const store=storage??globalThis.localStorage;
      // Migrate only the authenticated project's previous draft key. The
      // session prefix makes sign-out work across tabs and project reloads.
      if(session){
        const old=store.getItem(legacy);
        if(old!==null){
          if(store.getItem(key)===null)store.setItem(key,old);
          store.removeItem(legacy);
        }
      }
      return action(store,key);
    }
    catch{
      warn('This browser could not access local drafts. Keep the original text before leaving.');
      return fallback;
    }
  }
  function read(store,key){
    const raw=store.getItem(key);
    if(!raw||raw.length>800000)return [];
    let rows;
    try{rows=JSON.parse(raw)}catch{return []}
    if(!Array.isArray(rows))return [];
    const time=now(),seen=new Set(),valid=[];
    for(const row of rows.slice(0,limit)){
      if(!validId(row?.id)||!validId(row.revision)||seen.has(row.id)
        ||!(row.topic===''||validId(row.topic))||!Number.isSafeInteger(row.updated)
        ||row.updated>time+60000||time-row.updated>lifetime
        ||typeof row.text!=='string'||row.text.length>12000||sensitive(row.text)
        ||!Array.isArray(row.files)||!Array.isArray(row.links))continue;
      seen.add(row.id);
      // Rebuild every record, including older drafts, from an allowlist.
      const files=row.files.filter(validFile).slice(0,4).map(({name,size,ts})=>({name,size,ts}));
      const fileCount=Number.isInteger(row.fileCount)?Math.min(4,Math.max(row.fileCount,files.length)):files.length;
      valid.push({id:row.id,revision:row.revision,topic:row.topic,updated:row.updated,
        branch:row.topic===''&&row.mode==='chat'?pointer(row.branch):null,
        mode:safeModes.includes(row.mode)?row.mode:'chat',text:row.text,
        ...selection(row.text,row.start,row.end,row.direction),
        files,fileCount,links:unique(row.links,id=>validId(id)&&id!==row.topic,3)});
    }
    if(valid.length!==rows.length)write(store,key,valid);
    return valid;
  }
  function write(store,key,rows){
    if(rows.length)store.setItem(key,JSON.stringify(rows.slice(0,limit)));
    else store.removeItem(key);
  }
  function disabled(home,topic){
    if(!topic)return '';
    if(!home.topics?.some(t=>t.topic===topic))return 'Chat unavailable';
    return home.items?.some(j=>j.topic===topic&&active.has(j.state))?'Finish the current task first':'';
  }
  function list(home){
    return access(home,[],(store,key)=>read(store,key).map(row=>({
      id:row.id,topic:row.topic,title:row.topic
        ?home.topics?.find(t=>t.topic===row.topic)?.title||'Previous chat':'New chat',
      preview:row.text.trim().slice(0,100)||row.files[0]?.name||(row.fileCount?'Attachment unavailable':'Linked chats'),
      updated:row.updated,blocked:disabled(home,row.topic)
    })));
  }
  function save(home,{topic='',prompt,files=[],links=[],mode,branch},pendingRevision){
    if((topic!==''&&!validId(topic))||typeof prompt?.value!=='string')return null;
    return access(home,null,(store,key)=>{
      if(disabled(home,topic))return null;
      const rows=read(store,key);
      const previous=current?.key===key&&current.topic===topic
        ?rows.find(r=>r.id===current.id&&r.revision===current.revision):null;
      const remainder=previous?rows.filter(r=>r!==previous):rows;
      const text=prompt.value;
      const names=unique(files,validName,4);
      const references=unique(links,id=>validId(id)&&id!==topic,3);
      const privateText=text.length>12000||sensitive(text);
      if(privateText||(!text.trim()&&!names.length&&!references.length)){
        leave();
        if(previous)write(store,key,remainder);
        if(privateText)warn('This draft contains a PC path, a possible credential or too much text. It stays in the editor only.');
        return null;
      }
      // Keep the original stamps if the inventory changes while editing.
      const attached=[];
      for(const name of names){
        const match=previous?.files.find(f=>f.name===name)||home.files?.find(f=>f.name===name);
        if(validFile(match))attached.push({name,size:match.size,ts:match.ts});
      }
      const row={id:previous?.id||randomId(),updated:now(),
        topic,mode:safeModes.includes(mode)?mode:'chat',text,
        ...selection(text,prompt.selectionStart,prompt.selectionEnd,prompt.selectionDirection),
        files:attached,fileCount:names.length,links:references,
        branch:!topic&&mode==='chat'&&!names.length&&!references.length?pointer(branch):null};
      // Selection and time can change while retrying the exact same request.
      const content=r=>JSON.stringify([r.mode,r.text,r.files,r.fileCount,r.links,r.branch]);
      row.revision=previous&&/^[0-9a-f]{32}$/.test(previous.revision)&&content(row)===content(previous)
        ?previous.revision:randomId();
      if(typeof pendingRevision==='string'&&/^[0-9a-f]{32}$/.test(pendingRevision))row.revision=pendingRevision;
      write(store,key,[row,...remainder]);
      current={key,topic,id:row.id,revision:row.revision};
      return {id:row.id,revision:row.revision};
    });
  }
  function restore(home,id){
    return access(home,null,(store,key)=>{
      const row=read(store,key).find(r=>r.id===id);
      if(!row||disabled(home,row.topic))return null;
      const files=row.files.filter(f=>home.files?.some(item=>item.name===f.name
        &&item.size===f.size&&item.ts===f.ts)).map(f=>f.name);
      const links=row.links.flatMap(topic=>{
        const match=home.topics?.find(item=>item.topic===topic);
        return match?[{topic,title:match.title}]:[];
      });
      current={key,topic:row.topic,id:row.id,revision:row.revision};
      return {topic:row.topic,mode:row.mode,text:row.text,start:row.start,end:row.end,
        ...(row.branch?{branch:row.branch}:{}),
        direction:row.direction,files,links,
        skippedFiles:row.fileCount-files.length,skippedLinks:row.links.length-links.length};
    });
  }
  function remove(home,matches){
    return access(home,false,(store,key)=>{
      const rows=read(store,key),remaining=rows.filter(r=>!matches(r));
      if(current?.key===key&&matches(current))leave();
      if(rows.length===remaining.length)return false;
      write(store,key,remaining);
      return true;
    });
  }
  // A late acknowledgement must never erase edits made after sending.
  const acknowledge=(home,receipt)=>remove(home,r=>r.id===receipt?.id&&r.revision===receipt?.revision);
  const discard=(home,id)=>remove(home,r=>r.id===id);
  const forgetTopic=(home,topic)=>remove(home,r=>r.topic===topic||r.branch?.topic===topic);
  function clear(home){
    leave();
    return access(home,false,(store,key)=>{store.removeItem(key);return true});
  }
  function clearSession(home){
    const session=sessionPrefix(home);
    if(!session)return clear(home);
    leave();
    return access(home,false,store=>{
      for(let i=store.length-1;i>=0;i--){
        const key=store.key(i);
        if(key?.startsWith(session))store.removeItem(key);
      }
      return true;
    });
  }
  return {save,list,restore,leave,acknowledge,discard,forgetTopic,clear,clearSession};
}
