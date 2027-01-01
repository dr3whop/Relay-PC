// Standalone DOM and HTTP simulation. Nothing opens a real file, browser or network.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const script=readFileSync(join(__dirname, '..', 'web','connections.js'),'utf8');

function deferred(){
  let resolve;
  const promise=new Promise(done=>{resolve=done});
  return {resolve,promise};
}

function panel(){
  const nodes={dialog:{open:false},msg:{textContent:''}};
  const calls=[],alerts=[];
  const mail={id:'mail',target:'<unsafe>.eml',kind:'mail',format:'eml',count:1,revision:1,
              imported:5,last_access:6,truncated:true};
  const calendar={...mail,id:'calendar',target:'event.ics',format:'ics',kind:'calendar',revision:2};
  const server={
    snapshots:[mail,calendar],
    folders:[{id:'drive',full:true,write:true,path:'C:\\'},
             {id:'folder',full:false,write:false,path:'C:\\<repo>'}],
    details:{
      mail:{...mail,entries:[{position:1,title:'<button data-connection="disconnect">click</button>',
        text:'<img src="https://outside.invalid/x"> https://outside.invalid/path',
        received:'2026-01-02',sent:'2026-01-01',truncated:true,omitted_attachments:true}]},
      calendar:{...calendar,entries:[{position:1,title:'<style>private</style>',text:'Keep this local.',
        start:'2026-01-02',end:'2026-01-03',all_day:true,recurring:true}]}
    },
    repository:{id:'folder',target:'<repo>',branch:'main&feature',commit:'abc123',detached:false,
                refs:[{name:'<branch>',commit:'cafebabe0001'}],last_access:9}
  };
  let draft='draft1';
  const ctx={
    data:{pc:true,offline:false,workbookCopies:true,model:'test',workflows:[{name:'<flow>.json'}]},
    current:'',ticket:'session1',liveDialog:'',crypto:require('node:crypto').webcrypto,
    pcFiles:{auto:false,request:()=>({draft}),restore:value=>{server.access=value}},
    showRepositoryJob:job=>{server.followed=job},
    $:id=>nodes[id], I:name=>'<svg>'+name+'</svg>',
    esc:value=>String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;'),
    when:t=>'time '+t,
    btn:(op,label)=>'<button data-do="'+op+'">'+label+'</button>',
    popup(title,content,id){
      if(nodes.connectionPanel)nodes.connectionPanel.isConnected=false;
      ctx.liveDialog=id;
      nodes.dialog.open=true;
      nodes.connectionPanel={isConnected:true,innerHTML:'',attributes:{},controls:[],focus(){nodes.focus='panel'},
        contains:button=>!!button,setAttribute(name,value){this.attributes[name]=value},
        querySelectorAll(selector){
          assert.equal(selector,'button[data-connection]:enabled');
          return this.controls.filter(button=>!button.disabled);
        },
        querySelector(selector){
          assert.equal(selector,'button[data-connection="git"]');
          return this.innerHTML.includes('Retry Git inspection')?{focus(){nodes.focus='retry'}}:null;
        },
        addEventListener(type,handler){this[type]=handler}};
      nodes.connectionGitStatus={textContent:''};
      nodes.connectionFile={value:'',files:[],click(){this.opened=true}};
      nodes.msg.textContent='';
    },
    notify:message=>alerts.push(message),
    fetch(){throw new Error('Network access outside api()')},
    async api(route,body,file){
      calls.push({route,body:structuredClone(body),file});
      if(server.intercept)return server.intercept(route,body,file);
      if(route.startsWith('import_snapshot?name='))return mail;
      if(route==='repository')return {id:'job',topic:body.topic||'new'};
      if(route==='access'&&body.op==='pick')return {path:'C:\\sample'};
      if(route==='access'&&body.op==='add'){
        server.folders.push({id:'sample',path:body.path,write:body.write,full:false});
        return {roots:server.folders,auto:false};
      }
      assert.equal(route,'connections');
      switch(body.op){
        case 'list':return structuredClone({snapshots:server.snapshots,folders:server.folders});
        case 'preview':return structuredClone(server.details[body.id]);
        case 'disconnect':
          server.snapshots=server.snapshots.filter(item=>item.id!==body.id);
          return {id:body.id,disconnected:true};
        case 'git':return structuredClone(server.repository);
        default:throw Error('Unexpected operation');
      }
    }
  };
  const app=vm.runInNewContext(script+'\nsetupConnections()',ctx);
  const button=(connection,index='')=>({disabled:false,dataset:{connection,index:String(index)}});
  const activate=control=>nodes.connectionPanel.click({target:{closest:()=>control}});
  const click=(connection,index='')=>activate(button(connection,index));
  function choose(file){
    nodes.connectionFile.files=file?[file]:[];
    return nodes.connectionPanel.change({target:nodes.connectionFile});
  }
  return {open:app.open,ctx,server,calls,alerts,nodes,click,choose,button,activate,
          changeDraft:value=>{draft=value},html:()=>nodes.connectionPanel.innerHTML};
}

function coding(){
  const p=panel();
  Object.assign(p.ctx.data,{repositoryCoding:true,workspace:{project:'owner',version:1}});
  p.server.folders[1].write=true;
  Object.assign(p.nodes,{repoRoot:{value:''},repoGoal:{value:'Fix tax rounding'},repoPath:{value:'billing.py'},
    repoTest:{value:''},repoSupport:{value:''},repoSymbol:{value:''},repoSave:{checked:false,disabled:true},
    repoForm:{disabled:false},repoRun:{textContent:''}});
  return p;
}

test('Code shortcut picks a folder without granting access until explicitly requested',async()=>{
  const p=coding();
  p.ctx.data.repositoryCopy='C:\\sample\\Relay-Code';
  await p.open(true);
  assert.doesNotMatch(p.html(),/Mail &amp; calendar|Entire drive/);
  assert.match(p.html(),/Grant read &amp; write/);
  assert.match(p.html(),/Use Relay copy/);
  await p.click('self');
  assert.equal(p.nodes.repoRoot.value,p.ctx.data.repositoryCopy);
  assert.equal(p.calls.length,1);
  await p.click('pick');
  assert.equal(p.nodes.repoRoot.value,'C:\\sample');
  assert.deepEqual(p.calls.map(c=>c.body.op),['list','pick']);
  await Promise.all([p.click('grant'),p.click('grant')]);
  assert.equal(p.calls.filter(c=>c.route==='access'&&c.body.op==='add').length,1);
  assert.deepEqual(p.calls[2].body,{op:'add',draft:'draft1',topic:'',path:'C:\\sample',write:true});
  assert.deepEqual(p.server.access.roots.at(-1),{id:'sample',path:'C:\\sample',write:true,full:false});
  assert.match(p.html(),/sample/);
  assert.ok(!p.calls.some(c=>c.route==='repository'));
});

test('Coding request binds the inspected writable branch to the active chat and selected inputs only',async()=>{
  const p=coding();
  p.ctx.current='chat1';
  await p.open();
  await p.click('git',1);
  assert.match(p.html(),/Code with Relay/);
  assert.match(p.html(),/syntax only/i);
  assert.match(p.html(),/id="repoSave" disabled/);
  p.nodes.repoTest.value=' tests/test_billing.py ';
  p.nodes.connectionPanel.input({target:p.nodes.repoTest});
  assert.equal(p.nodes.repoSave.disabled,false);
  p.nodes.repoSave.checked=true;
  p.nodes.repoSymbol.value='Invoice.round';
  p.nodes.repoSupport.value='price.py\n\n fees.py ';
  await Promise.all([p.click('code'),p.click('code')]);
  assert.equal(p.calls.length,3);
  const {route,body}=p.calls[2];
  assert.equal(route,'repository');
  assert.match(body.requestId,/^[0-9a-f]{32}$/);
  assert.deepEqual(body,{root:'folder',branch:'main&feature',commit:'abc123',path:'billing.py',symbol:'Invoice.round',
    test:'tests/test_billing.py',support:['price.py','fees.py'],save:true,topic:'chat1',draft:'',
    prompt:'Fix tax rounding',requestId:body.requestId});
  assert.equal(p.server.followed.topic,'chat1');
});

test('Code never auto-saves syntax checks and a lost acknowledgment reuses the request ID',async()=>{
  const p=coding();
  await p.open(true);
  await p.click('git',1);
  p.nodes.repoSave.checked=true;
  p.nodes.connectionPanel.input({target:p.nodes.repoTest});
  assert.equal(p.nodes.repoSave.checked,false);
  p.nodes.repoSave.checked=true;
  p.server.intercept=()=>{throw Error('Network interruption')};
  await p.click('code');
  assert.equal(p.nodes.repoForm.disabled,false);
  assert.equal(p.calls[2].body.save,false);
  assert.match(p.html(),/repoGoal/);
  await p.click('code');
  assert.deepEqual(p.calls[3].body,p.calls[2].body);
  p.nodes.repoGoal.value='Recheck tax rounding';
  await p.click('code');
  assert.notEqual(p.calls[4].body.requestId,p.calls[2].body.requestId);
});

test('A private journal request disables automatic saving and remains scoped to the selected repository',async()=>{
  const p=coding();
  p.nodes.repoJournal={checked:false};
  p.ctx.current='chat1';
  await p.open(true);
  await p.click('git',1);
  assert.match(p.html(),/Keep a private repair journal/);
  p.nodes.repoTest.value='tests/test_billing.py';
  p.nodes.connectionPanel.input({target:p.nodes.repoTest});
  p.nodes.repoSave.checked=true;
  p.nodes.repoJournal.checked=true;
  p.nodes.connectionPanel.input({target:p.nodes.repoJournal});
  assert.equal(p.nodes.repoSave.checked,false);
  assert.equal(p.nodes.repoSave.disabled,true);
  await p.click('code');
  const {route,body}=p.calls.at(-1);
  assert.equal(route,'repository');
  assert.deepEqual({journal:body.journal,save:body.save,root:body.root,topic:body.topic},
    {journal:true,save:false,root:'folder',topic:'chat1'});
  assert.equal(p.calls.some(call=>call.route==='access'),false);
});

test('Coding controls require a writable attached branch and Personal on a supported PC',async()=>{
  for(const change of [p=>p.server.folders[1].write=false,p=>p.server.repository.detached=true,
                      p=>p.server.repository.commit=null,p=>p.ctx.data.offline=true,
                      p=>p.ctx.data.workspace.project='other',p=>p.ctx.data.repositoryCoding=false]){
    const p=coding();
    change(p);
    await p.open();
    if(p.calls.length)await p.click('git',1);
    if(p.calls.length)assert.doesNotMatch(p.html(),/repoGoal/);
    if(p.calls.length)await p.click('code');
    assert.ok(!p.calls.some(c=>c.route==='repository'));
  }
});

test('Coding checks inputs and ignores late results after a project or dialog change',async()=>{
  for(const change of [p=>p.ctx.data.workspace.version++,p=>p.ctx.liveDialog='settings',p=>p.changeDraft('other')]){
    const p=coding(),wait=deferred();
    await p.open(true);
    await p.click('git',1);
    p.nodes.repoSupport.value='a.py\nb.py\nc.py\nd.py\ne.py';
    await p.click('code');
    assert.match(p.alerts.at(-1),/four/i);
    assert.equal(p.calls.length,2);
    p.nodes.repoSupport.value='';
    p.server.intercept=()=>wait.promise;
    const running=p.click('code');
    change(p);
    wait.resolve({id:'job',topic:'new'});
    await running;
    assert.equal(p.server.followed,undefined);
  }
});

test('Git controls include the safe displayed folder in their accessible name',async()=>{
  const p=coding();
  const path='C:\\Second & "<img onerror=alert(1)>"'+"'";
  p.server.folders.push({id:'second',full:false,write:true,path});
  await p.open(true);
  const gitButtons=[...p.html().matchAll(/<button type="button"[^>]*data-connection="git"[^>]*aria-label="([^"]+)"[^>]*>(.*?)<\/button>/g)];
  assert.deepEqual(gitButtons.map(([,name])=>name),[
    'Inspect Git for C:\\&lt;repo&gt;',
    'Inspect Git for C:\\Second &amp; &quot;&lt;img onerror=alert(1)&gt;&quot;&#39;',
  ]);
  assert.ok(gitButtons.every(([, ,label])=>label.endsWith('Inspect Git')));
  assert.doesNotMatch(p.html(),/<img|aria-label="Inspect Git for second"/);
  p.server.repository.id='second';
  await p.click('git',2);
  const {body}=p.calls.find(c=>c.body.op==='git');
  assert.deepEqual(body,{op:'git',root:'second',draft:'draft1',topic:''});
  assert.match(p.html(),/id="repoForm"/);
});

test('Git inspection blocks repeated and disabled activations, then focuses the selected-folder retry',async()=>{
  const p=coding();
  p.server.folders.push({id:'other',full:false,write:true,path:'C:\\Other'});
  await p.open(true);
  const panel=p.nodes.connectionPanel,first=p.button('git',1),second=p.button('git',2);
  panel.controls=[first,second];
  first.disabled=true;
  await p.activate(first);
  assert.equal(p.calls.length,1);
  first.disabled=false;

  let reject;
  const waiting=new Promise((resolve,fail)=>{reject=fail});
  p.server.intercept=()=>waiting;
  const inspecting=p.activate(first);
  try{
    assert.equal(panel.attributes['aria-busy'],'true');
    assert.equal(first.disabled,true);
    assert.equal(second.disabled,true);
    assert.equal(p.nodes.connectionGitStatus.textContent,'Inspecting Git for C:\\<repo>…');
    await p.activate(second);
    await p.click('git',2);
    assert.equal(p.calls.filter(c=>c.body.op==='git').length,1);
  }finally{
    reject(Error('Cannot inspect this folder.'));
    await inspecting;
  }
  assert.equal(p.alerts.at(-1),'Cannot inspect this folder.');
  assert.equal(panel.attributes['aria-busy'],'false');
  assert.equal(p.nodes.connectionGitStatus.textContent,'');
  assert.equal(first.disabled,false);
  assert.equal(second.disabled,false);
  assert.equal(p.nodes.focus,'retry');
  assert.match(p.html(),/aria-label="Retry Git inspection for C:\\&lt;repo&gt;"/);

  p.server.intercept=null;
  await p.click('git',1);
  assert.equal(p.calls.filter(c=>c.body.op==='git').length,2);
  assert.equal(p.calls.filter(c=>c.body.op==='git')[1].body.root,'folder');
  assert.match(p.html(),/id="repoForm"/);
  assert.equal(p.nodes.focus,'panel');
});

test('Failed Git inspection labels the return destination in each picker',async()=>{
  for(const codeOnly of [false,true]){
    const p=coding();
    await p.open(codeOnly);
    p.server.intercept=()=>{throw Error('Fixture Git failure.')};
    await p.click('git',1);
    const label=codeOnly?'Folders':'Connections';
    assert.match(p.html(),new RegExp('data-connection="back"[^>]*>.*'+label+'</button>'));
    assert.equal(p.calls.filter(c=>c.body.op==='git').length,1);
    p.server.intercept=null;
    await p.click('back');
    assert.match(p.html(),codeOnly?/Writable folders in this chat/:/Mail &amp; calendar/);
  }
});

test('Connections requires an unlocked PC and never lists another device',async()=>{
  const p=panel();
  p.ctx.data.pc=false;
  await p.open();
  p.ctx.data.pc=true;p.ctx.ticket='';
  await p.open();
  assert.equal(p.calls.length,0);
  assert.equal(p.nodes.dialog.open,false);
});

test('Connections shows owner capabilities and current grants with no automatic preview or Git inspection',async()=>{
  const p=panel();
  await p.open();
  assert.deepEqual(p.calls.map(c=>c.body),[{op:'list',topic:'',draft:'draft1'}]);
  const page=p.html();
  assert.match(page,/Owner workspace/);
  assert.match(page,/Verified workbook copies<\/b> · On/);
  assert.match(page,/Word &amp; Slides/);
  assert.match(page,/drafts for review/);
  assert.match(page,/Trusted workflow files/);
  assert.match(page,/&lt;flow&gt;\.json/);
  assert.match(page,/&lt;unsafe&gt;\.eml/);
  assert.match(page,/Imported time 5 · Last access time 6/);
  assert.match(page,/&lt;repo&gt;/);
  assert.match(page,/Entire drive · Read &amp; write/);
  assert.match(page,/data-do="accessPicker"/);
  assert.equal((page.match(/data-connection="git"/g)||[]).length,1);
  assert.doesNotMatch(page,/<repo>|<unsafe>|<flow>|outside.invalid/);
});

test('Offline Connections hides workflows and keeps snapshot imports and document controls available',async()=>{
  const p=panel();
  p.ctx.data.offline=true;p.ctx.data.workbookCopies=false;p.ctx.data.model='';
  p.ctx.pcFiles.auto=true;
  p.changeDraft('');
  p.server.folders=[];
  await p.open();
  assert.match(p.html(),/Off in offline mode/);
  assert.match(p.html(),/Verified workbook copies<\/b> · Off/);
  assert.match(p.html(),/Select a model/);
  assert.match(p.html(),/drafts for review/);
  assert.match(p.html(),/data-connection="import"/);
  assert.match(p.html(),/Open a chat/);
  assert.doesNotMatch(p.html(),/flow&gt;|data-do="accessPicker"/);
});

test('Connection previews escape untrusted export data without URL or instruction actions',async()=>{
  const p=panel();
  await p.open();
  await p.click('preview',0);
  assert.deepEqual(p.calls[1].body,{op:'preview',id:'mail',revision:1});
  assert.match(p.html(),/Received 2026-01-02 · Sent 2026-01-01/);
  assert.match(p.html(),/Attachments omitted/);
  assert.match(p.html(),/Text shortened/);
  assert.match(p.html(),/&lt;img src=/);
  assert.doesNotMatch(p.html(),/<img|<a\s|<script|<iframe/);
  assert.equal(p.calls.length,2);
  await p.click('back');
  await p.click('preview',1);
  assert.match(p.html(),/2026-01-03 \(exclusive\)/);
  assert.match(p.html(),/Recurring series/);
  assert.doesNotMatch(p.html(),/<style>|outside.invalid/);
  assert.deepEqual(p.calls.map(c=>c.body.op),['list','preview','list','preview']);
});

test('Connection uploads validate the file, encode its name and send bytes only once',async()=>{
  const p=panel();
  await p.open();
  await p.click('import');
  assert.ok(p.nodes.connectionFile.opened);
  for(const file of [null,{name:'a.eml',size:0},{name:'a.ics',size:8388609},{name:'a.txt',size:1}]){
    await p.choose(file);
  }
  assert.equal(p.alerts.length,3);
  assert.equal(p.calls.length,1);
  const file={name:'a #b&c.MBOX',size:80};
  await Promise.all([p.choose(file),p.choose(file)]);
  assert.equal(p.calls.length,3);
  assert.equal(p.calls[1].route,'import_snapshot?name=a%20%23b%26c.MBOX');
  assert.equal(p.calls[1].file,file);
  assert.deepEqual(p.calls[1].body,{});
  assert.equal(p.calls[2].body.op,'list');
  assert.match(p.html(),/ready to preview/);
});

test('Disconnect clears the preview and refreshes the list without replaying the request',async()=>{
  const p=panel();
  await p.open();
  await p.click('preview',0);
  await Promise.all([p.click('disconnect',0),p.click('disconnect',0)]);
  assert.deepEqual(p.calls[2].body,{op:'disconnect',id:'mail',revision:1});
  assert.deepEqual(p.calls.map(c=>c.body.op),['list','preview','disconnect','list']);
  assert.match(p.html(),/disconnected and cleared/);
  assert.match(p.html(),/event\.ics/);
  assert.doesNotMatch(p.html(),/unsafe|outside\.invalid/);
});

test('Git inspection sends only the selected grant and chat context and ignores drive grants',async()=>{
  const p=panel();
  p.ctx.current='chat1';
  await p.open();
  await p.click('git',0);
  assert.equal(p.calls.length,1);
  await p.click('git',1);
  assert.deepEqual(p.calls[1].body,{op:'git',topic:'chat1',draft:'',root:'folder'});
  assert.match(p.html(),/main&amp;feature/);
  assert.match(p.html(),/Checked time 9/);
  assert.match(p.html(),/cafebabe0001/);
  assert.doesNotMatch(p.html(),/<branch>|<repo>/);
  await p.click('back');
  p.server.repository.detached=true;
  p.server.repository.branch=null;
  await p.click('git',1);
  assert.match(p.html(),/Detached HEAD/);
});

test('Connections discards late private results after session, dialog or chat changes',async()=>{
  for(const change of [p=>p.ctx.ticket='other',p=>p.ctx.data.pc=false,p=>p.ctx.liveDialog='settings',
                       p=>p.nodes.dialog.open=false,p=>p.changeDraft('other'),p=>p.ctx.current='chat2']){
    const p=panel(),wait=deferred();
    await p.open();
    p.server.intercept=()=>wait.promise;
    const pending=p.click('preview',0);
    change(p);
    wait.resolve(p.server.details.mail);
    await pending;
    assert.doesNotMatch(p.html(),/outside\.invalid/);
    await p.click('disconnect',0);
    assert.equal(p.calls.length,2);
    assert.equal(p.alerts.length,0);
  }
});

test('Connections rejects mismatched revisions and grants and keeps errors out of HTML',async()=>{
  const p=panel();
  p.server.details.mail.revision=9;
  await p.open();
  await p.click('preview',0);
  assert.doesNotMatch(p.html(),/outside\.invalid/);
  assert.match(p.alerts.at(-1),/changed/);
  await p.click('back');
  p.server.repository.id='old';
  await p.click('git',1);
  assert.doesNotMatch(p.html(),/cafebabe0001/);
  assert.match(p.alerts.at(-1),/changed/);
  p.server.intercept=()=>{throw Error('<img src=bad>')};
  await p.click('back');
  assert.doesNotMatch(p.html(),/<img/);
  assert.equal(p.alerts.at(-1),'<img src=bad>');
});

test('Reopening Connections supersedes an older pending import response',async()=>{
  const p=panel(),wait=deferred();
  await p.open();
  p.server.intercept=()=>wait.promise;
  const pending=p.choose({name:'copy.eml',size:50});
  p.server.intercept=null;
  await p.open();
  const latest=p.html();
  wait.resolve({});
  await pending;
  assert.equal(p.html(),latest);
  assert.equal(p.calls.length,3);
});

test('Selected-file manifests use the inspected grant and render observations only after a click',async()=>{
  const p=panel();
  p.ctx.data.workspace={project:'owner',version:0};
  p.ctx.current='chat1';
  await p.open();
  await p.click('git',1);
  assert.match(p.html(),/Read file manifest/);
  assert.equal(p.calls.filter(call=>call.body.op==='git-manifest').length,0);
  p.nodes.connectionManifestPaths={value:'app.py\nlib/helpers.py'};
  p.nodes.connectionManifestResult={textContent:'',innerHTML:''};
  const request=deferred();
  p.server.intercept=()=>request.promise;
  const pending=p.click('git-manifest');
  assert.deepEqual(p.calls.at(-1).body,{op:'git-manifest',topic:'chat1',draft:'',root:'folder',
    branch:'main&feature',commit:'abc123',files:['app.py','lib/helpers.py']});
  request.resolve({kind:'observed_snapshot',branch:'main&feature',commit:'abc123',
    files:[{path:'<app>.py',bytes:3,sha256:'digest'}]});
  await pending;
  assert.match(p.nodes.connectionManifestResult.innerHTML,/Observed snapshot/);
  assert.match(p.nodes.connectionManifestResult.innerHTML,/&lt;app&gt;\.py/);
  const late=deferred();
  p.server.intercept=()=>late.promise;
  const before=p.nodes.connectionManifestResult.innerHTML;
  const switched=p.click('git-manifest');
  p.ctx.current='chat2';
  late.resolve({kind:'observed_snapshot',branch:'unexpected',commit:'abc123',files:[]});
  await switched;
  assert.equal(p.nodes.connectionManifestResult.innerHTML,before);
});
