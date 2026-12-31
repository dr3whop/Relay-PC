"use strict";

function learningExplanation({action,change,purpose},installed=false){
  // Older project reminders only supplied the proposed change.
  if(!action)return '<p>'+esc(change)+'</p>';
  const entry=(label,text)=>'<div><dt>'+label+'</dt><dd>'+esc(text)+'</dd></div>';
  return '<dl class="learning-explanation">'+
    entry(installed?'What Relay did':'What Relay will do',action)+
    entry(installed?'What changed':'What will change',change)+
    entry('Why it matters',purpose)+'</dl>';
}

// The PC-wide source review is independent of the project's learned reminders.
function mountSourceImprovements(anchor,current,watchCount){
  const root=document.createElement('section');
  root.className='card learning-card source-review';
  root.setAttribute('aria-label','Improve Relay');
  anchor.before(root);
  let value=null,confirm='',goal='',controller=null,timer=null,closed=false;
  const labels=new Map([['idle','Ready'],['generating','Looking for a change'],['proposed','Review needed'],
    ['testing','Running tests'],['restarting','Restarting Relay'],['active','Installed'],
    ['failed','Failed'],['reverted','Rolled back']]);
  const busy=v=>['generating','testing','restarting'].includes(v.state);
  const rollback=v=>v.canRollback&&!busy(v)&&v.state!=='proposed';
  const actionErrors=new Set(['Finish current jobs, pending reviews and Talk before updating Relay.',
    'This review changed. Refresh Improve Relay and check the current diff.',
    'The source changed. Restart Relay before requesting a new review.',
    'Use a focus of up to 1,000 characters.','Choose a local chat model first.']);
  const diff=(v,title)=>'<pre dir="ltr" tabindex="0" aria-label="'+title+'"><code>'+esc(v.diff)+'</code></pre>';
  function validExplanation(info){
    const notes=[info?.action,info?.change,info?.purpose];
    if(!notes.every(t=>typeof t==='string'&&t.trim()&&t.length<=800&&[...t].length<=400)||
       new Set(notes.map(t=>t.trim().toLowerCase())).size!==3||
       !Array.isArray(info.files)||!info.files.length||info.files.length>3)return false;
    const seen=new Set();
    for(const file of info.files){
      if(typeof file?.path!=='string'||!file.path.trim()||file.path.length>1024||seen.has(file.path)||
         ![file.added,file.removed].every(n=>Number.isSafeInteger(n)&&n>=0)||!(file.added||file.removed))return false;
      seen.add(file.path);
    }
    return true;
  }
  function explain(v){
    const info=v.explanation;
    if(!info)return v.summary?'<p class="source-summary">'+esc(v.summary)+'</p>':'';
    const files=info.files.map(f=>'<li><code dir="ltr">'+esc(f.path)+'</code>'+
      '<span class="source-counts"><span>+'+f.added+' added</span><span>−'+f.removed+' removed</span></span></li>');
    const risk=['low','medium','high'].includes(info.risk)?
      '<p><span class="learning-label'+(info.risk==='high'?' danger':'')+'">'+esc(info.risk)+' risk</span></p>':'';
    return risk+learningExplanation(info,rollback(v))+
      '<div class="source-files"><strong>Files affected</strong><ul>'+files.join('')+'</ul></div>';
  }
  function validate(v){
    if(!labels.has(v?.state)||typeof v.canRollback!=='boolean'||typeof v.automatic!=='boolean'||(v.autoApply!==undefined&&typeof v.autoApply!=='boolean')||
       typeof v.id!=='string'||(v.id&&!/^[a-f0-9]{64}$/.test(v.id))||
       (!v.id&&(v.canRollback||['generating','proposed','testing'].includes(v.state)))||
       typeof v.message!=='string'||v.message.length>2000||
       typeof v.summary!=='string'||v.summary.length>6000||
       typeof v.diff!=='string'||v.diff.length>65536||
       (v.explanation!=null&&!validExplanation(v.explanation))||
       (v.state==='proposed'&&(!v.diff.trim()||!v.summary.trim()||!v.explanation)))
      throw Error('Unexpected improvement status');
    return {...v,autoApply:v.autoApply===true};
  }
  const button=(op,label,style='secondary')=>'<button type="button" class="'+style+
    ' mini" data-improve="'+op+'">'+label+'</button>';
  const focus=op=>root.querySelector('[data-improve="'+op+'"]')?.focus();
  function shadowPanel(state){
    if(!state)return '';
    const report=state.report;
    const busy=['running','queued'].includes(state.state);
    const metrics=report?'<p><strong>'+esc(report.model)+'</strong> · '+esc(report.passed)+' / '+esc(report.total)+
      ' routes matched · '+esc(report.completedChains)+' / '+esc(report.chains)+' ordered chains · p95 Pass 1 '+esc(report.p95Milliseconds)+' ms</p>':'';
    const previous=report?.previous?'<p class="small">Previous replay · '+esc(report.previous.model)+' · p95 '+esc(report.previous.p95Milliseconds)+' ms.</p>':'';
    const cases=report?.cases?.length?'<details><summary>Routing results</summary><ul>'+report.cases.map(row=>
      '<li>'+esc(row.id)+' · '+esc(row.outcome)+' · expected '+esc(row.expected.join(', ')||'chat')+
      ' · returned '+esc(row.actual.join(', ')||(row.outcome==='match'?'chat':'none'))+'</li>').join('')+'</ul></details>':'';
    return '<section class="stack"><h3>Shadow replay</h3><p class="small">Replay fixed synthetic cases with the active model. '+
      'The replay does not run tools. Changes require review.</p>'+
      (state.message?'<p role="status">'+esc(state.message)+'</p>':'')+metrics+previous+cases+
      '<div class="learning-actions">'+(busy?button('shadow_cancel','Cancel replay'):button('shadow_run','Replay routing cases','primary'))+
      button('shadow_auto',state.automatic?'Turn idle replay off':'Enable idle replay')+
      (!busy&&state.canPropose?button('shadow_propose','Draft a routing diff'):'')+'</div></section>';
  }
  function render(error=''){
    const v=value;
    let body='';
    if(v){
      body='<div class="learning-summary"><span class="learning-label'+(v.state==='failed'?' danger':'')+
        '">'+labels.get(v.state)+'</span><span class="small">All users on this PC</span></div>'+
        (v.message?'<p role="status">'+esc(v.message)+'</p>':'')+explain(v);
      if(confirm==='rollback'){
        body+='<div class="learning-confirm"><h3>Roll back Relay?</h3>'+
          '<p>Relay will restart with the previous code and its profile backup. Chats, files and settings '+
          'saved since then will be preserved in a separate backup. They will no longer appear in Relay.</p>'+
          '<div class="learning-actions">'+button('back','Cancel')+
          button('rollback','Restore previous version','secondary danger')+'</div></div>';
      }else if(v.state==='proposed'){
        if(confirm==='approve'){
          body+='<h3>Review all changes</h3><p class="small">Lines starting with − are removed. Lines starting with + are added.</p>'+
            diff(v,'Proposed changes')+
            '<div class="learning-confirm"><strong>Approve this change for everyone on this PC?</strong>'+
            '<p>Relay installs source only after its targeted checks pass in a Windows sandbox. Installed code runs with your '+
            'Windows account privileges. Approve only code you trust.</p>'+
            '<p>Relay saves a local Git checkpoint and restarts. A failed startup restores the prior version automatically.</p>'+
            '<div class="learning-actions">'+button('back','Back')+
            button('approve','Approve &amp; install','primary')+'</div></div>';
        }else body+='<div class="learning-actions">'+button('review','Review changes','primary')+
          button('dismiss','Dismiss')+'</div>';
      }else if(busy(v)){
        if(v.state!=='restarting')body+='<div class="learning-actions">'+button('cancel','Cancel')+'</div>';
        if(v.state==='restarting')body+='<p class="small">Reload this page after Relay restarts.</p>';
      }else{
        if(rollback(v)&&v.diff)body+='<details><summary>View installed changes</summary>'+
          diff(v,'Installed changes')+'</details>';
        body+='<p>Relay prioritizes recurring problems and tests a focused patch with your local model.</p>'+
          '<label>Focus (optional)<textarea rows="2" maxlength="1000" placeholder="Improve desktop completion checks"></textarea></label>'+
          '<div class="learning-actions">'+button('propose','Find an improvement','primary')+
          (rollback(v)?button('undo','Roll back Relay'):'')+'</div>';
      }
      if(!confirm)body+=shadowPanel(v.shadow);
      if(!confirm&&!busy(v))body+='<div class="source-auto split"><div><strong id="source-auto-label">Idle improvements</strong>'+
        '<p class="small">Look for recurring problems while the GPU is idle. Requires memory and learning.</p></div>'+
        '<button type="button" class="secondary mini" data-improve="automatic" role="switch" '+
        'aria-labelledby="source-auto-label" aria-checked="'+(v.automatic||v.autoApply)+'"'+(v.autoApply?' disabled':'')+'>'+
        (v.automatic||v.autoApply?'On':'Off')+'</button></div>'+
        '<fieldset class="source-auto"><legend>Installation mode</legend>'+
        '<button type="button" class="secondary mini" data-improve="auto_apply" data-enabled="false" aria-pressed="'+!v.autoApply+'">Review &amp; Approve</button> '+
        '<button type="button" class="secondary mini" data-improve="auto_apply" data-enabled="true" aria-pressed="'+v.autoApply+'">Auto-Apply Verified Patches</button>'+
        '<p class="small">Auto-apply enables idle improvements and can restart Relay after the targeted checks pass. '+
        'Installed code runs with your Windows account privileges.</p></fieldset>';
    }
    root.innerHTML='<div class="split"><h2>Improve Relay</h2>'+button('status','Refresh')+'</div>'+body+
      (error?'<p role="alert" class="danger">'+esc(error)+'</p>':'');
    const input=root.querySelector('textarea');
    if(input)input.value=goal;
  }
  const editing=()=>root.contains(document.activeElement)||Boolean(root.querySelector('textarea')?.value);
  async function run(body,passive=false){
    if(closed||controller||!current()||(passive&&editing()))return;
    const restoreStatus=!passive&&(body.op!=='status'||root.contains(document.activeElement));
    clearTimeout(timer);
    controller=new AbortController();
    let publish;
    const request=payload=>{
      publish=watchCount?.();
      return api('improvements',payload,null,controller.signal);
    };
    root.setAttribute('aria-busy','true');
    if(!passive)for(const b of root.querySelectorAll('button,textarea'))b.disabled=true;
    try{
      if(body.op==='approve'||body.op==='rollback'){
        const latest=await request({op:'status'});
        if(closed||!current())return;
        validate(latest);
        if(['id','state','diff','summary','canRollback'].some(k=>latest[k]!==value[k])||
           JSON.stringify(latest.explanation)!==JSON.stringify(value.explanation)){
          value=latest;
          publish?.(value.improvementCount);
          confirm='';
          render('The change has been updated. Review it again before continuing.');
          focus('status');
          return;
        }
      }
      const result=await request(body);
      if(closed||!current()||(passive&&editing()))return;
      value=validate(result);
      publish?.(value.improvementCount);
      confirm='';
      if(body.op==='propose')goal='';
      render();
      if(restoreStatus)focus('status');
    }catch(e){
      if(closed||!current()||(passive&&editing()))return;
      const restart=['testing','restarting'].includes(value?.state)||['approve','rollback'].includes(body.op);
      value=null;
      confirm='';
      render(actionErrors.has(e?.message)?e.message:restart?'Relay may be restarting. Reload this page to check what was installed.':
        'Could not confirm the latest change. Refresh to check the status before trying again.');
      if(!passive)focus('status');
    }finally{
      controller=null;
      if(!closed&&current()){
        root.setAttribute('aria-busy','false');
        if(value&&(busy(value)||['running','queued'].includes(value.shadow?.state)))timer=setTimeout(()=>run({op:'status'}),2500);
      }
    }
  }
  root.onclick=event=>{
    const clicked=event.target.closest('button[data-improve]');
    if(closed||controller||!clicked||!root.contains(clicked)||!current())return;
    const op=clicked.dataset.improve,v=value;
    const input=root.querySelector('textarea');
    if(input)goal=input.value;
    if(op==='status')return run({op});
    if(!v)return;
    if(!confirm&&['shadow_run','shadow_cancel','shadow_auto','shadow_propose'].includes(op)){
      return run(op==='shadow_auto'?{op,enabled:!v.shadow.automatic}:{op});
    }
    if(confirm){
      if(op==='back'){
        const previous=confirm;
        confirm='';
        render();
        focus(previous==='approve'?'review':'undo');
      }else if(op===confirm)return run({op,id:v.id});
    }else if(op==='review'&&v.state==='proposed'){
      confirm='approve';
      render();
      root.querySelector('pre')?.focus();
    }else if(op==='undo'&&rollback(v)){
      confirm='rollback';
      render();
      focus('back');
    }else if((op==='dismiss'&&v.state==='proposed')||(op==='cancel'&&['generating','testing'].includes(v.state)))
      return run({op,id:v.id});
    else if(op==='automatic'&&!busy(v)&&!v.autoApply)return run({op,enabled:!v.automatic});
    else if(op==='auto_apply'&&!busy(v))return run({op,enabled:clicked.dataset.enabled==='true'});
    else if(op==='propose'&&!busy(v)&&v.state!=='proposed')return run({op,goal:goal.trim()});
  };
  root.innerHTML='<h2>Improve Relay</h2><p role="status">Checking for suggestions…</p>';
  run({op:'status'});
  function close(){
    closed=true;
    clearTimeout(timer);
    controller?.abort();
    root.onclick=null;
    root.remove();
  }
  function sync(){
    if(!confirm&&value&&!busy(value))run({op:'status'},true);
  }
  return {close,sync};
}

// Only the server can schedule a practice trial. This view reads summaries
// and sends explicit controls for the project selected by the signed-in PC.
function setupLearning(watchCount){
  let mounted=null;
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  const checkNames=new Map([['bullets','bullet count'],['json','valid JSON'],['words','word count'],
    ['arithmetic','local arithmetic'],['expression','multi-step arithmetic']]);
  function valid(){
    const w=data?.workspace;
    return ['memory','analysis'].includes(view)&&ticket&&data?.pc===true&&typeof w?.project==='string'
      &&/^(owner|space-[a-f0-9]{24})$/.test(w.project)&&count(w.version)
      &&typeof w.memory==='boolean'&&count(w.memoryRevision);
  }
  const target=evidenceOnly=>$(evidenceOnly?'evidenceLearningPanel':'learningPanel');
  function cleanup(){
    const s=mounted;
    if(!s)return;
    mounted=null;
    s.source?.close();
    s.controller?.abort();
    s.root.onclick=null;
    s.root.replaceChildren();
    if(s.evidenceOnly)s.root.hidden=true;
  }
  function current(s){
    if(mounted!==s)return false;
    const w=data?.workspace;
    if(valid()&&s.view===view&&s.session===ticket&&s.scope===data.draftScope&&s.root===target(s.evidenceOnly)
       &&s.improvements===(data.sourceImprovements===true)
       &&s.offline===data.offline&&s.model===data.model&&s.project===w.project&&s.version===w.version
       &&s.memory===w.memory&&s.revision===w.memoryRevision)return true;
    cleanup();
    return false;
  }
  function validProgress(v){
    const rows=v.reviewProgress;
    if(rows===undefined)return true;
    if(!Array.isArray(rows)||rows.length>2*checkNames.size||(rows.length&&(!v.memory||!v.config)))return false;
    const seen=new Set();
    for(const row of rows){
      if(!checkNames.has(row?.kind)||!['chat','agent'].includes(row.mode))return false;
      const key=row.mode+'/'+row.kind;
      if(seen.has(key))return false;
      seen.add(key);
      const {firstPass,corrected,unresolved,unknown,reminded,passedWithReminder,recentMisses,recentChecked,suggestion}=row;
      if(![firstPass,corrected,unresolved,unknown,reminded,passedWithReminder,recentMisses,recentChecked].every(count))return false;
      const missed=corrected+unresolved,graded=firstPass+missed;
      if(graded+unknown<1||graded+unknown>64||passedWithReminder>Math.min(firstPass,reminded)||
         reminded-passedWithReminder>missed||recentChecked!==Math.min(5,graded)||
         recentMisses>Math.min(recentChecked,missed)||recentChecked-recentMisses>firstPass)return false;
      if(suggestion!==null&&(recentMisses<2||![suggestion?.change,suggestion?.example,suggestion?.expected]
          .every(text=>typeof text==='string'&&text.length<=300&&text.trim())))return false;
      if(suggestion&&(suggestion.action!==undefined||suggestion.purpose!==undefined)&&
         ![suggestion.action,suggestion.purpose].every(t=>typeof t==='string'&&t.trim()&&t.length<=300))return false;
    }
    return true;
  }
  function validCode(v){
    const rows=v.codeChanges;
    if(rows===undefined)return true;
    if(!Array.isArray(rows)||rows.length>2*checkNames.size||(rows.length&&!v.config))return false;
    const ids=new Set(),targets=new Set();
    for(const row of rows){
      if(!checkNames.has(row?.kind)||!['chat','agent'].includes(row.mode)||
        !['proposed','active','failed','reverted'].includes(row.state)||
        typeof row.id!=='string'||!/^[a-f0-9]{64}$/.test(row.id)||ids.has(row.id)||
        typeof row.source!=='string'||row.source.length>4096||
        (['proposed','active'].includes(row.state)&&!row.source.trim())||
        typeof row.reason!=='string'||row.reason.length>300||!count(row.passed)||row.passed>100)return false;
      const target=row.mode+'/'+row.kind;
      if(targets.has(target))return false;
      targets.add(target);
      ids.add(row.id);
    }
    return true;
  }
  const guidanceStates=['active','paused','failed','undone','expired'];
  function validEvidenceCards(cards){
    if(cards===undefined)return true;
    if(!Array.isArray(cards)||cards.length>2||new Set(cards.map(row=>row?.kind)).size!==cards.length)return false;
    return cards.every(row=>{
      if(!['citations','print_log'].includes(row?.kind)||!['before','beforeTotal','after','afterTotal',
          'corrected','verified','unknown','unresolved','regressed'].every(key=>count(row[key])&&row[key]<=64)||
          row.before>row.beforeTotal||row.after>row.afterTotal)return false;
      const g=row.guidance;
      return g===undefined||(row.kind==='citations'&&guidanceStates.includes(g?.state)&&count(g.checked)&&
        count(g.total)&&g.checked<=g.total&&g.total>0&&g.total<=32&&Number.isFinite(g.since)&&
        g.since>=0&&g.since<=8.64e12);
    });
  }
  function validate(s,v){
    const r=v?.rule;
    if(!v||v.memory!==s.memory||v.profile!==(s.offline?'offline':'online')||
       typeof v.paused!=='boolean'||typeof v.blocked!=='boolean'||v.method!==1||
       !(v.config===null||count(v.config)&&v.config>0)||
       !validProgress(v)||!validCode(v)||!validEvidenceCards(v.evidenceCards)||
       (v.reviewSkills!==undefined&&(!Array.isArray(v.reviewSkills)||v.reviewSkills.length>checkNames.size||
        (v.reviewSkills.length&&(!v.memory||!v.config))||new Set(v.reviewSkills).size!==v.reviewSkills.length||
        !v.reviewSkills.every(code=>checkNames.has(code))))||
       (v.enabled!==undefined&&typeof v.enabled!=='boolean')||
       (r!==null&&(!v.memory||!v.config||typeof r?.id!=='string'||!/^[a-f0-9]{24}$/.test(r.id)||
        !['pending','tested','active','reverted'].includes(r.state)||r.previous!=='direct'||
        ![r.total,r.passed,r.elapsed].every(count)||r.passed>r.total||
        (['tested','active'].includes(r.state)&&(!r.total||r.total!==r.passed)))))
      throw Error('Unexpected learning status');
    return v;
  }
  const button=(op,label,danger=false,target=null)=>'<button type="button" class="'+
    (op==='confirm'&&!danger?'primary':'secondary')+' mini'+
    (danger?' danger':'')+'" data-learning="'+op+'"'+
    (target?' aria-label="'+label+' for '+checkName(target)+'"':'')+'>'+label+'</button>';
  const focus=(s,op)=>s.root.querySelector('[data-learning="'+op+'"]')?.focus();
  const enabled=v=>v.memory&&!v.paused&&!v.blocked&&v.enabled!==false;
  const canToggle=v=>v.memory&&(v.paused||v.enabled!==false);
  const canUndo=v=>enabled(v)&&v.rule?.state==='active';
  const confirmations={
    undo_evidence:['Undo citation guidance','Future research uses the original instructions. Existing answers and scores stay available.'],
    undo:['Undo this rule','Return to the original calculator for future questions. Completed answers stay unchanged.'],
    forget:['Forget this case','Remove this practice result and its rule. Your original chat and attachment stay in Relay.'],
    reset:['Reset learned changes','Restore built-in code and remove approvals, arithmetic and format reminders, review results and suggestions, desktop methods, practice cases and rules for this project across model settings and profiles. Keep your files, chats and preferences.']
  };
  const sameCheck=(a,b)=>a.mode===b.mode&&a.kind===b.kind;
  const checkName=row=>(row.mode==='chat'?'Chat':'Agent')+' · '+checkNames.get(row.kind);
  const evidence=(v,c)=>v.reviewProgress?.find(row=>sameCheck(c,row))?.suggestion;
  function codeAction(v,c){
    if(c.state==='active')return 'rollback_code:'+c.id;
    if(v.memory&&!v.paused&&v.enabled!==false&&!v.unavailable&&c.source.trim()&&evidence(v,c))
      return 'approve_code:'+c.id;
  }
  const selectedCode=(v,op)=>op&&v?.codeChanges?.find(c=>codeAction(v,c)===op);
  function controls(v){
    if(!v)return ['status'];
    const actions=['status','reset'];
    if(canToggle(v))actions.push(v.paused?'resume':'pause');
    if(v.rule)actions.push('forget');
    if(canUndo(v))actions.push('undo');
    if(v.evidenceCards?.some(row=>row.guidance?.state==='active'))actions.push('undo_evidence');
    for(const c of v.codeChanges||[]){
      const action=codeAction(v,c);
      if(action)actions.push(action);
    }
    return actions;
  }
  function description(v){
    const r=v.rule;
    if(v.unavailable)return 'A practice check was unavailable. Your original answers are unchanged.';
    if(!v.memory)return 'Project memory is off. Relay skips learning and leaves previous practice records unused.';
    if(!r)return v.blocked?'The previous calculator rule remains blocked.':
      'No practice case for these model settings yet. Relay can check new wording for a part’s share of extra grams.';
    if(r.state==='reverted'||v.blocked)return r.reason==='Undone by owner'?
      'You undid this rule. The original calculator remains in use.':
      'This rule was set aside. The original calculator remains in use.';
    if(r.state==='active')return enabled(v)?
      'The calculator rule is enabled for matching questions. No improvement on later questions has been measured.':
      'This rule is inactive while learning is off.';
    if(r.state==='tested')return 'The practice checks passed. Release checks are still pending. Your answers have not changed.';
    return 'The calculator missed a way of asking about extra grams. Relay could check the math after rewording the question. The original answer was not graded.';
  }
  const codeBlock=c=>'<pre tabindex="0" aria-label="Python code"><code>'+esc(c.source)+'</code></pre>';
  function codeHistory(v){
    const history=v.codeChanges?.filter(c=>c.state!=='proposed');
    if(!history?.length)return '';
    let html='<div class="learning-progress"><h3>Code changes</h3>';
    for(const c of history){
      const active=c.state==='active';
      const label=active?(v.paused||!v.memory?'Paused':'Active'):c.state==='failed'?'Failed':'Rolled back';
      html+='<section><div class="learning-summary"><strong>'+checkName(c)+'</strong>'+
        '<span class="learning-label'+(c.state==='failed'?' danger':'')+'">'+label+'</span></div>'+
        '<p class="small">'+c.passed+(c.passed===1?' check':' checks')+' passed</p>'+
        (c.reason?'<p>'+esc(c.reason)+'</p>':'');
      if(active)html+='<details><summary>View approved code</summary>'+codeBlock(c)+'</details>'+
        button(codeAction(v,c),'Roll back',false,c);
      html+='</section>';
    }
    return html+'</div>';
  }
  function codeReview(v,c){
    const rollback=c.state==='active',idea=evidence(v,c);
    const scope='<p>'+checkName(c)+' · '+(v.profile==='offline'?'Offline':'Standard')+
      ' · Model settings revision '+v.config+'</p>';
    const review=rollback?'<p>Restore the built-in code for future requests. Past answers stay unchanged.</p>':
      learningExplanation(idea)+'<p>Applies only to new matching requests in this project with the mode and model settings shown above.</p>'+
      codeBlock(c)+'<p><strong>Example test</strong> · '+esc(idea.example)+'</p>'+
      '<p><strong>Expected result</strong> · '+esc(idea.expected)+'</p>'+
      '<p>Relay activates this function only if all local tests pass. It rolls back automatically if a later check fails.</p>';
    return '<div class="learning-confirm" role="group" aria-labelledby="learnQuestion">'+
      '<h3 id="learnQuestion" tabindex="-1">'+(rollback?'Roll back this change?':'Review code')+'</h3>'+scope+review+
      '<div class="learning-actions">'+button('cancel','Cancel')+
      button('confirm',rollback?'Roll back':'Approve &amp; test',rollback)+'</div></div>';
  }
  function reviewProgress(v){
    const code=row=>v.codeChanges?.find(c=>sameCheck(c,row));
    const suggested=row=>code(row)?.state==='active'?null:row.suggestion;
    const sorted=[...v.reviewProgress].sort((a,b)=>Number(!!suggested(b))-Number(!!suggested(a)));
    let html='<div class="learning-progress"><h3>Recent checks</h3>'+
      '<p class="small">Up to 64 recent requests from this project in the last 90 days. Only the current model settings are shown. A format check can’t verify facts.</p>';
    if(suggested(sorted[0]))html+='<p>Suggestions stay private. Each code change needs your approval.</p>';
    for(const row of sorted){
      const graded=row.firstPass+row.corrected+row.unresolved;
      const result=graded?row.firstPass+' of '+graded+' passed on the first try':'No graded attempts yet';
      const name=checkName(row),idea=suggested(row),candidate=code(row);
      const action=candidate&&codeAction(v,candidate);
      html+='<section class="learning-score"><div class="learning-summary"><strong>'+name+
        '</strong><span>'+result+'</span></div><p class="small">'+row.corrected+' corrected · '+
        row.unresolved+' unresolved · '+row.unknown+' unknown</p>';
      if(row.reminded)html+='<p class="small">With a reminder, '+row.passedWithReminder+' of '+
        row.reminded+' passed on the first try.</p>';
      if(idea)html+='<div class="learning-idea"><p><strong>Suggested change</strong> · '+row.recentMisses+
        ' of the last '+row.recentChecked+' graded drafts failed this check on the first try.</p>'+learningExplanation(idea)+
        '<details><summary>Example test for '+name+'</summary><p>'+esc(idea.example)+
        '</p><p><strong>Expected result</strong> · '+esc(idea.expected)+'</p></details>'+
        (action?button(action,'Review code',false,candidate):'')+'</div>';
      html+='</section>';
    }
    return html+'</div>';
  }
  function evidenceCards(v,confirming=false){
    if(!v.evidenceCards?.length)return '';
    const statuses={active:'Active',paused:'Paused',undone:'Undone',expired:'Evidence expired',failed:'Holdout failed'};
    const reading=(passed,total)=>total?passed+' of '+total:'No graded answers yet';
    return '<div class="learning-progress"><h3>Evidence checks</h3>'+v.evidenceCards.map(row=>{
      const citation=row.kind==='citations',g=row.guidance;
      const note=citation?'Checks whether inline citations refer to retrieved passages from separate publishers.':
        'Checks the requested arithmetic against current print-log cells.';
      const scores='<p class="small">'+(citation?'Before guidance · ':'First drafts · ')+reading(row.before,row.beforeTotal)+
        (citation?' · With guidance · '+reading(row.after,row.afterTotal):'')+'</p><p class="small">'+row.verified+
        ' verified · '+row.corrected+' corrected · '+row.unresolved+' unresolved · '+row.unknown+' first drafts ungraded'+
        (row.regressed?' · '+row.regressed+' lost verification during revision':'')+'</p>';
      const holdout=g?'<p><strong>Citation guidance · '+statuses[g.state]+'</strong></p>'+
        '<p>Two recent drafts missed independent citations. This rule points the writer to retrieved passages from separate publishers when they are available.</p>'+
        '<p class="small">'+g.checked+' of '+g.total+' changed-input checks passed · Current project and model settings · '+
        esc(new Date(g.since*1000).toLocaleDateString())+'</p>'+
        (g.state==='active'&&!confirming?button('undo_evidence','Undo citation guidance'):''):'';
      return '<section class="learning-score"><h4>'+(citation?'Independent citations':'Print-log numbers')+
        '</h4><p>'+note+'</p>'+scores+holdout+'</section>';
    }).join('')+'</div>';
  }
  function render(s,note='',error=false){
    const v=s.value,r=v?.rule;
    if(s.evidenceOnly){
      s.root.hidden=!v?.evidenceCards?.length;
      if(s.root.hidden)return;
      const toggle=canToggle(v)?button(v.paused?'resume':'pause',v.paused?'Resume learning':'Pause learning'):'';
      const confirm=s.confirm==='undo_evidence'
        ? '<div class="learning-confirm" role="group"><p>'+confirmations.undo_evidence[1]+
          '</p><div class="learning-actions">'+button('cancel','Cancel')+button('confirm','Undo citation guidance')+'</div></div>'
        : '';
      s.root.innerHTML='<div class="card evidence-learning-card"><div class="split"><h2>What improved</h2>'+
        button('status','Refresh')+'</div>'+evidenceCards(v,Boolean(confirm))+'<div class="learning-actions">'+toggle+
        '</div>'+confirm+'<p class="learning-feedback '+(error?'danger':'small')+'" role="'+
        (error?'alert':'status')+'">'+esc(note)+'</p></div>';
      return;
    }
    const change=selectedCode(v,s.confirm);
    let body='';
    if(change)body=codeReview(v,change);
    else if(v){
      const reminders=v.reviewSkills?.map(code=>checkNames.get(code))||[];
      if(reminders.length){
        const paused=v.paused||v.enabled===false;
        const title=v.reviewSkills.some(k=>k==='arithmetic'||k==='expression')?'Review reminders':'Format reminders';
        body='<div class="learning-summary"><strong>'+title+'</strong>'+
          '<span class="learning-label">'+(paused?'Paused':'Active')+'</span></div>'+
          '<p>After correcting earlier drafts, Relay saved reminders about '+new Intl.ListFormat('en').format(reminders)+
          '. They apply only to matching requests in this project.</p>';
      }
      body+=codeHistory(v)+evidenceCards(v);
      if(v.reviewProgress?.length)body+=reviewProgress(v);
      else if(v.reviewProgress&&v.memory&&!v.paused&&!v.unavailable&&v.enabled!==false)
        body+='<p>Relay checks arithmetic and answer formats in new Chat and Agent conversations. '+
          'When a check fails repeatedly, Relay suggests a program change here.</p>';
      if(v.reviewProgress&&v.memory&&s.project==='owner'&&!s.offline&&!v.paused)
        body+='<p class="small">Ask “How can you improve yourself?” in Auto or Talk for a summary.</p>';
      const legacyEmpty=!v.reviewProgress&&!reminders.length;
      if(legacyEmpty||!v.memory||r||v.blocked||v.unavailable){
        const label=!v.memory?'Memory off':v.paused?'Paused':v.blocked?'Blocked':
          v.enabled===false?'Off':canUndo(v)?'Rule enabled':r?.state==='pending'?'Awaiting practice':'Practice only';
        body+='<div class="learning-summary"><strong>'+(r||v.blocked?'Print log percentages':'Project learning')+'</strong>'+
          '<span class="learning-label">'+label+'</span></div><p>'+description(v)+'</p>';
      }
      if(v.paused&&v.memory)body+='<p class="small">Collection and practice are paused in this project. Review reminders are paused too.</p>';
      if(r){
        if(r.total)body+='<p class="learning-score"><b>'+r.passed+' of '+r.total+
          ' checks passed</b> · '+r.elapsed+' ms on sample print logs</p>';
        body+='<p class="small">'+(v.profile==='offline'?'Offline':'Standard')+
          ' · Model settings revision '+v.config+' · Method '+v.method+'</p>';
      }
      if(s.confirm){
        const [label,details]=confirmations[s.confirm];
        body+='<div class="learning-confirm" role="group" aria-labelledby="learnQuestion"><strong id="learnQuestion">'+
          label+'?</strong><p>'+details+'</p><div class="learning-actions">'+button('cancel','Cancel')+
          button('confirm',label,true)+'</div></div>';
      }else{
        body+='<div class="learning-actions">'+
          (canToggle(v)?button(v.paused?'resume':'pause',v.paused?'Resume learning':'Pause learning'):'')+
          (canUndo(v)?button('undo','Undo rule'):'')+(r?button('forget','Forget case',true):'')+
          button('reset','Reset learned changes',true)+'</div>';
      }
      body+='<p class="small">'+(r||!v.reviewProgress?.length?'Calculator practice uses invented examples. ':'')+
        'Temporary chats are excluded.</p>';
    }
    s.root.innerHTML='<div class="card learning-card"><div class="split"><h2>What improved</h2>'+
      button('status','Refresh')+'</div>'+body+'<p class="learning-feedback '+(error?'danger':'small')+
      '" role="'+(error?'alert':'status')+'">'+esc(note)+'</p></div>';
  }
  function snapshot(v){
    return JSON.stringify([v.config,v.profile,v.method,v.paused,v.memory,v.blocked,v.enabled,
      v.revision,v.epoch,v.unavailable,v.reviewSkills,v.reviewProgress,v.codeChanges,v.evidenceCards,
      v.rule?.revision,v.rule?.id,v.rule?.state,v.rule?.passed,v.rule?.total]);
  }
  async function run(s,op,background=false){
    if(!current(s)||s.controller||!controls(s.value).includes(op))return;
    const controller=s.controller=new AbortController();
    let publish;
    const request=body=>{
      publish=watchCount?.();
      return api('learning',body,null,controller.signal);
    };
    s.root.setAttribute('aria-busy','true');
    for(const b of s.root.querySelectorAll('button'))b.disabled=true;
    s.confirm=null;
    let writing=false;
    try{
      const change=selectedCode(s.value,op);
      const body=change?{op:change.state==='active'?'rollback_code':'approve_code',id:change.id}:{op};
      if(change||op in confirmations){
        // A case may have been forgotten or replaced during confirmation.
        const latest=await request({op:'status'});
        if(!current(s))return;
        if(snapshot(validate(s,latest))!==snapshot(s.value)){
          s.value=latest;
          publish?.(latest.improvementCount);
          render(s,'Learning status changed. Review the current settings before trying again.');
          focus(s,'status');
          return;
        }
        if(!change&&!['reset','undo_evidence'].includes(op))body.id=s.value.rule.id;
      }
      writing=op!=='status';
      const result=await request(body);
      if(!current(s))return;
      s.value=validate(s,result);
      publish?.(result.improvementCount);
      if(change){
        const updated=result.codeChanges?.find(c=>sameCheck(c,change));
        const approving=body.op==='approve_code';
        const applied=approving?updated?.state==='active'&&updated.source===change.source:
          updated?.state==='reverted';
        render(s,applied?(approving?'Code tested and activated.':'Built-in code restored.'):
          'The change did not take effect. Check the latest status.',!applied);
      }else render(s,writing?'Project learning settings updated.':'');
      if(!s.initial&&!background)focus(s,op==='pause'?'resume':op==='resume'?'pause':'status');
    }catch{
      if(!current(s))return;
      s.value=null;
      render(s,writing?'Change unconfirmed. Refresh to check the current settings.':
        'Learning status unavailable. Refresh to try again.',true);
      if(!s.initial&&!background)focus(s,'status');
    }finally{
      if(current(s)){
        s.initial=false;
        s.controller=null;
        s.root.setAttribute('aria-busy','false');
      }
    }
  }
  function mount({evidenceOnly=false}={}){
    cleanup();
    const root=target(evidenceOnly);
    if(!root||!valid())return;
    const w=data.workspace;
    const s=mounted={root,view,session:ticket,scope:data.draftScope,offline:data.offline,model:data.model,
      evidenceOnly,improvements:data.sourceImprovements===true,
      project:w.project,version:w.version,memory:w.memory,revision:w.memoryRevision,initial:true,value:null};
    if(!evidenceOnly&&s.improvements&&s.offline===false&&s.project==='owner')
      s.source=mountSourceImprovements(root,()=>current(s),watchCount);
    if(view==='analysis'){root.hidden=true;return;}
    root.onclick=event=>{
      const clicked=event.target.closest('button[data-learning]');
      if(!clicked||!root.contains(clicked)||!current(s)||s.controller)return;
      const op=clicked.dataset.learning;
      if(op==='confirm'&&s.confirm)return run(s,s.confirm);
      if(op==='cancel'&&s.confirm){
        const previous=s.confirm;
        s.confirm=null;
        render(s);
        focus(s,previous);
        return;
      }
      if(!controls(s.value).includes(op))return;
      const change=selectedCode(s.value,op);
      if(op in confirmations||change){
        s.confirm=op;
        render(s);
        if(change)s.root.querySelector('#learnQuestion')?.focus();
        else focus(s,'cancel');
        return;
      }
      return run(s,op);
    };
    render(s,'Checking project learning…');
    return run(s,'status');
  }
  function sync(){
    const s=mounted;
    if(!s||!current(s))return;
    s.source?.sync();
    if(s.view==='memory'&&!s.confirm)run(s,'status',true);
  }
  return {mount,cleanup,sync};
}
