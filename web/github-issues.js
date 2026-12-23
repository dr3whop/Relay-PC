"use strict";

// No provider requests from timers or from opening this dialog. Only the
// authenticated local Relay API handles credentials and contacts GitHub.
function setupGitHubIssues(){
  const verify='https://github.com/login/device';
  const allowed=()=>ticket&&data?.pc===true&&data.offline===false&&data.github===true&&
    data.workspace?.project==='owner'&&!changingProject;
  const repository=s=>typeof s==='string'&&/^[a-z0-9][a-z0-9-]{0,38}\/[a-z0-9_.-]{1,100}$/i.test(s)&&
    !['.','..'].includes(s.split('/')[1])&&!s.toLowerCase().endsWith('.git');
  const positive=v=>Number.isSafeInteger(v)&&v>0;
  const stamp=t=>new Date(t*1000).toLocaleString();
  const markup='<section id="githubPanel" class="stack">'+
    '<p class="hint">Read recent issue titles, numbers, states and dates from one repository. GitHub receives sign-in details and repository queries. Relay keeps chats and files local.</p>'+
    '<p id="githubApp" class="small"></p><p id="githubStatus" role="status"></p>'+
    '<div id="githubSetup" class="stack" hidden>'+
      '<label>Repository<input id="githubRepo" autocomplete="off" spellcheck="false" maxlength="140" placeholder="owner/name"></label>'+
      '<label>Repository ID<input id="githubRepoId" inputmode="numeric" autocomplete="off" maxlength="16" placeholder="Numeric ID"></label>'+
      '<p class="small">Confirm the GitHub App has read access to Issues and Metadata for only this repository.</p>'+
      '<button type="button" id="githubBegin" class="primary">Start GitHub sign-in</button></div>'+
    '<div id="githubPending" class="card stack" hidden>'+
      '<p id="githubInstruction"></p><strong id="githubCode" dir="ltr"></strong><div id="githubLink"></div>'+
      '<p id="githubWait" class="small" role="status"></p>'+
      '<button type="button" id="githubPoll" class="primary">Check sign-in</button></div>'+
    '<div id="githubConnected" class="stack" hidden>'+
      '<p id="githubActivity" class="small"></p><div class="row wrap">'+
      '<button type="button" class="primary" id="githubRefresh">Read recent issues</button>'+
      '<button type="button" class="secondary" id="githubClear">Clear list and activity</button></div></div>'+
    '<p class="err" role="alert" id="githubError"></p>'+
    '<button type="button" class="secondary" id="githubRetry" hidden>Check local status</button>'+
    '<div class="row wrap"><button type="button" class="secondary danger" id="githubDisconnect" hidden>Disconnect</button>'+
    '<button type="button" id="githubClose">Close</button></div>'+
    '<p class="small" id="githubPrivacy" hidden>Disconnect clears local access. Revoke the app separately on GitHub to remove its authorization.</p>'+
    '<p id="githubCount" role="status" class="small"></p>'+
    '<div id="githubResults" role="list" aria-label="Recent issues" class="list" hidden></div></section>';

  function issues(r){
    if(!Array.isArray(r.issues)||r.issues.length>12||typeof r.truncated!=='boolean')throw Error();
    const seen=new Set();
    return r.issues.map(item=>{
      if(!positive(item?.number)||seen.has(item.number)||typeof item.title!=='string'||[...item.title].length>256||
        !['open','closed'].includes(item.state)||typeof item.updated!=='string'||
        !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(item.updated)||
        new Date(item.updated).toISOString()!==item.updated.replace('Z','.000Z'))throw Error();
      seen.add(item.number);
      const row=document.createElement('div'),title=document.createElement('p'),meta=document.createElement('small');
      row.className='listrow';row.setAttribute('role','listitem');
      title.textContent=item.title.replace(/[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g,' ')
        .replace(/(?:gh[psuor]_|github_pat_)[\w-]+/g,'[redacted]');
      meta.textContent='#'+item.number+' · '+item.state+' · '+item.updated.slice(0,10)+' UTC';
      title.appendChild(meta);row.appendChild(title);
      return row;
    });
  }

  let active=null;
  function cleanup(){active?.dispose()}
  async function open(){
    if(!allowed())return;
    cleanup();
    popup('GitHub issues',markup,'github');
    const el={};
    for(const key of ['Panel','App','Status','Setup','Repo','RepoId','Begin','Pending','Instruction','Code',
      'Link','Wait','Poll','Connected','Activity','Refresh','Clear','Error','Retry','Disconnect','Close',
      'Privacy','Count','Results'])el[key]=$('github'+key);
    const owner=ticket,scope=data.draftScope,version=data.workspace.version,page=pageGeneration;
    const s=active={dispose};
    let connection=null,appId=null,requestId='',operation='',controller,retryTimer,expiryTimer,earliest=0;
    const same=()=>allowed()&&owner===ticket&&scope===data.draftScope&&version===data.workspace.version;
    function current(){
      if(active!==s)return false;
      if(same()&&page===pageGeneration&&liveDialog==='github'&&$('dialog').open&&$('githubPanel')===el.Panel)return true;
      dispose();
      return false;
    }
    function clearList(){
      el.Results.replaceChildren();el.Results.hidden=true;
      el.Count.textContent=el.Activity.textContent='';
    }
    function clearCode(){
      clearTimeout(retryTimer);
      el.Link.replaceChildren();
      el.Code.textContent=el.Instruction.textContent=el.Wait.textContent='';
    }
    function wipe(){
      clearTimeout(expiryTimer);
      clearList();clearCode();
      el.Repo.value=el.RepoId.value=el.App.textContent=el.Status.textContent=el.Error.textContent='';
      el.Setup.hidden=el.Pending.hidden=el.Connected.hidden=el.Privacy.hidden=el.Disconnect.hidden=true;
      connection=null;requestId='';
    }
    function dropPending(){
      const stop=connection?.state==='pending'?{op:'disconnect',id:connection.id}:
        requestId?{op:'cancel',requestId}:null;
      if(stop&&same())api('github',stop).catch(()=>{});
    }
    function dispose(){
      if(active!==s)return;
      active=null;
      window.removeEventListener('pagehide',dispose);
      // These two operations only drop local service state. Never use a new
      // actor or another project to clean up the original session.
      if(operation!=='disconnect')controller?.abort();
      dropPending();
      wipe();
    }
    function controls(){
      el.Repo.disabled=el.RepoId.disabled=el.Begin.disabled=el.Refresh.disabled=el.Clear.disabled=!!operation;
      el.Poll.disabled=!!operation||Date.now()<earliest;
      el.Disconnect.hidden=!connection&&!requestId;
      el.Disconnect.disabled=operation==='disconnect';
      el.Disconnect.textContent=connection?.state==='connected'?'Disconnect':'Cancel sign-in';
      el.Privacy.hidden=el.Disconnect.hidden;
    }
    function expired(){
      if(!current()||!connection)return;
      controller?.abort();controller=null;operation='';
      wipe();
      el.Status.textContent='This sign-in expired.';
      el.Retry.hidden=false;
    }
    function show(r,body){
      const op=body.op;
      if(!positive(r?.appId)||(appId&&appId!==r.appId))throw Error();
      appId=r.appId;
      if(r.state==='disconnected'&&['status','disconnect','cancel'].includes(op)){
        wipe();
        el.App.textContent='GitHub App ID '+appId+' · Personal · Read only';
        el.Status.textContent='Disconnected';
        el.Setup.hidden=false;
        return;
      }
      const pending=r.state==='pending',connected=r.state==='connected';
      const prior=op==='begin'?body:connection;
      if(!pending&&!connected||r.readOnly!==true||typeof r.id!=='string'||!/^[0-9a-f]{24}$/.test(r.id)||
        !repository(r.repository)||!positive(r.repositoryId)||!Number.isFinite(r.expires)||
        r.expires*1000<=Date.now()||r.expires*1000>Date.now()+(pending?901000:28801000)||
        !Number.isSafeInteger(r.retryAfter)||r.retryAfter<0||r.retryAfter>900||
        (prior&&(prior.repository!==r.repository||prior.repositoryId!==r.repositoryId))||
        (connection&&(r.id!==connection.id||(connection.account&&connection.account!==r.account)))||
        (pending&&(r.account!==null||r.lastRead!==null||!['begin','status','poll'].includes(op)))||
        (connected&&(typeof r.account!=='string'||!/^[a-z0-9-]{1,39}$/i.test(r.account)||
          !['poll','status','issues','clear'].includes(op)||r.retryAfter!==0))||
        (r.lastRead!==null&&(!Number.isFinite(r.lastRead)||r.lastRead<=0||r.lastRead*1000>Date.now()+1000))||
        (op==='clear'&&r.lastRead!==null)||(op==='issues'&&!r.lastRead))throw Error();
      if(op==='begin'){
        if(r.verificationUri!==verify||typeof r.userCode!=='string'||!/^[A-Z0-9]{4}-[A-Z0-9]{4}$/.test(r.userCode))
          throw Error();
        el.Code.textContent=r.userCode;
        const link=document.createElement('a');
        link.href=verify;link.rel='noopener noreferrer';link.target='_blank';
        link.textContent='Open github.com/login/device';
        el.Link.replaceChildren(link);
      }
      requestId='';
      connection={id:r.id,state:r.state,repository:r.repository,repositoryId:r.repositoryId,account:r.account,expires:r.expires};
      clearTimeout(expiryTimer);
      expiryTimer=setTimeout(expired,Math.ceil(r.expires*1000-Date.now()));
      el.Repo.value=el.RepoId.value='';
      el.Setup.hidden=true;el.Pending.hidden=!pending;el.Connected.hidden=!connected;
      el.App.textContent='GitHub App ID '+appId+' · '+r.repository+' · Repository ID '+r.repositoryId;
      if(pending){
        el.Status.textContent='Waiting for sign-in · Code expires '+stamp(r.expires);
        el.Instruction.textContent=el.Code.textContent?
          'Check the app and repository above. Enter this code only on GitHub. Return here to check sign-in.':
          'A sign-in is already pending. Finish on GitHub or cancel and start again for a new code.';
        clearTimeout(retryTimer);
        earliest=Date.now()+r.retryAfter*1000;
        el.Wait.textContent=r.retryAfter?'Check again in '+r.retryAfter+' seconds.':'Ready to check.';
        if(r.retryAfter)retryTimer=setTimeout(()=>{
          if(current()){el.Wait.textContent='Ready to check.';controls()}
        },r.retryAfter*1000);
        return;
      }
      clearCode();
      el.Status.textContent='Signed in as '+r.account+' · Read only · Expires '+stamp(r.expires);
      el.Activity.textContent=r.lastRead?'Last read '+stamp(r.lastRead):'No recorded reads.';
      el.Refresh.textContent=r.lastRead?'Refresh issues':'Read recent issues';
      el.Count.textContent=op==='clear'?'List and local activity cleared.':'';
      if(op==='issues'){
        const rows=issues(r);
        el.Results.replaceChildren(...rows);el.Results.hidden=!rows.length;
        el.Count.textContent=(rows.length?rows.length+' recent issue'+(rows.length===1?'':'s'):'No issues in this result')+
          (r.truncated?' · More may exist.':'');
      }
    }
    async function run(body){
      if(!current()||(operation&&body.op!=='disconnect'&&body.op!=='cancel'))return;
      if(connection&&connection.expires*1000<=Date.now())return expired();
      controller?.abort();
      const req=controller=new AbortController();
      operation=body.op==='cancel'?'disconnect':body.op;
      el.Error.textContent='';el.Retry.hidden=true;
      clearList();
      if(operation==='disconnect'){
        wipe();
        el.Status.textContent='Disconnecting locally…';
      }else if(operation==='status')el.Status.textContent='Checking local status…';
      else if(operation==='begin')el.Status.textContent='Requesting a GitHub sign-in code…';
      else if(operation==='poll')el.Wait.textContent='Checking sign-in…';
      else el.Count.textContent=operation==='issues'?'Checking access and reading issues…':'Clearing local activity…';
      controls();
      try{
        const r=await api('github',body,null,req.signal);
        if(req===controller&&current())show(r,body);
      }catch(error){
        if(req!==controller||!current())return;
        // Response bodies and exception messages can contain provider data.
        dropPending();
        wipe();
        el.Error.textContent=error?.message==='Configure the public GitHub App ID and client ID before connecting.'?
          'Set the public GitHub App ID and client ID on this PC before connecting.':
          'Could not confirm GitHub access. Check the configured app, repository and local connection.';
        el.Retry.hidden=false;
      }finally{
        if(req===controller&&current()){operation='';controller=null;controls()}
      }
    }
    el.Begin.onclick=()=>{
      if(!current()||operation||connection||el.Setup.hidden)return;
      const repo=el.Repo.value.trim(),number=el.RepoId.value.trim();
      if(!repository(repo)||!/^[1-9]\d{0,15}$/.test(number)||!positive(Number(number))){
        el.Error.textContent='Enter owner/name and the positive numeric repository ID.';
        return;
      }
      requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
      return run({op:'begin',repository:repo,repositoryId:Number(number),requestId});
    };
    el.Poll.onclick=()=>{
      if(connection?.state==='pending'&&Date.now()>=earliest)return run({op:'poll',id:connection.id});
    };
    el.Refresh.onclick=()=>{if(connection?.state==='connected')return run({op:'issues',id:connection.id})};
    el.Clear.onclick=()=>{if(connection?.state==='connected')return run({op:'clear',id:connection.id})};
    el.Disconnect.onclick=()=>{
      if(connection)return run({op:'disconnect',id:connection.id});
      if(requestId)return run({op:'cancel',requestId});
    };
    el.Retry.onclick=()=>{if(!el.Retry.hidden)return run({op:'status'})};
    el.Close.onclick=()=>{if(current()){dispose();closePop()}};
    window.addEventListener('pagehide',dispose);
    await run({op:'status'});
  }
  return {open,cleanup};
}
