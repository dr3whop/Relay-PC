"use strict";

// Windows owns the clock and the occurrence ledger. This screen only previews
// server times, submits explicit changes and refreshes the current sign-in.
function setupRecurrences(cache){
  let mounted=null;
  const days=['Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday'];
  const states={done:'Completed',queued:'Queued',running:'Running',review:'Awaiting review',applying:'Saving',
    failed:'Failed',cancelled:'Stopped',no_issues:'No recurring issues',interrupted:'Interrupted',
    missed:'Skipped outside the scheduled minute',busy:'Skipped while busy',deleted:'Chat removed',
    baseline:'Watching for changes',print_finished:'Print finished',unchanged:'No change',changed:'Change detected',check_failed:'Check failed'};
  const conditions={always:'Every scheduled time',file_changed:'File or folder changes',url_changed:'URL changes',print_finished:'Current print finishes'};
  const validId=v=>typeof v==='string'&&/^[a-f0-9]{24}$/.test(v);
  const validTime=v=>typeof v==='string'&&/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(v);
  const eligible=()=>view==='recurrences'&&ticket&&data?.pc===true&&data.workspace?.project==='owner';
  const live=row=>['running','queued'].includes(row.last?.state);
  const cadence=row=>row.watch?'Conditional watch':row.cadence==='weekly'?'Every '+days[row.weekday]:row.cadence==='weekdays'?'Weekdays':'Daily';
  const choice=row=>row.kind==='chat'?row.prompt:row.kind==='workbook'?row.source:
    row.kind==='overnight'?'Prepares one sandbox-tested patch for Memory → Improve Relay.':row.condition.target;
  const short=text=>text.length>130?text.slice(0,129)+'…':text;

  function cleanup(){
    const s=mounted;
    if(!s)return;
    mounted=null;
    clearTimeout(s.timer);
    s.request?.abort();
    if(liveDialog==='recurrenceStop')closePop();
    s.root.replaceChildren();
  }
  function current(s){
    if(s!==mounted)return false;
    if(eligible()&&ticket===s.session&&data.workspace.version===s.version&&data.offline===s.offline
        &&data.draftScope===s.scope&&s.root===$('recurrencePanel'))return true;
    cleanup();
    return false;
  }
  function status(note,error=''){
    $('recStatus').textContent=note;
    $('recError').textContent=error;
  }
  function updateForm(s){
    const kind=$('recKind').value,copy=kind==='workbook',chat=kind==='chat',overnight=kind==='overnight';
    if(overnight){
      $('recCondition').value='always';
      $('recMissed').value='skip';
    }
    $('recCondition').disabled=overnight;
    $('recMissed').disabled=overnight;
    $('recOvernight').hidden=!overnight;
    const weekly=$('recCadence').value==='weekly',condition=$('recCondition').value;
    const watch=condition!=='always';
    $('recUrlOption').disabled=!!data.offline;
    $('recWatch').hidden=!watch;
    $('recTarget').disabled=!watch;
    $('recQuiet').disabled=!watch;
    $('recTargetLabel').textContent=condition==='url_changed'?'HTTP or HTTPS URL':'Absolute file or folder path';
    $('recDayLabel').hidden=!weekly;
    $('recDay').disabled=!weekly;
    $('recText').hidden=!chat;
    $('recPrompt').disabled=!chat;
    $('recCopy').hidden=!copy;
    $('recSource').disabled=!copy;
    $('recSubmit').textContent=copy?'Schedule copies':chat?'Schedule chat':overnight?'Schedule overnight scan':'Schedule check';
    const warning=!s.available?'Check the time zone and refresh before scheduling.':
      overnight&&!data.sourceImprovements?'Improve Relay is unavailable in this profile.':
      (chat||overnight)&&!data.model?'Choose a Chat model in Local settings.':
      kind==='check'&&!watch?'Choose a target for the check.':
      condition==='url_changed'&&data.offline?'URL checks are available in the Standard profile.':
      copy&&!data.workbookCopies?'Enable verified workbook copies in Local settings.':
      copy&&!s.files.length?'Upload a CSV or XLSX print log in Files.':'';
    $('recWarning').textContent=warning;
    $('recSubmit').disabled=!!warning;
    $('recMissedHelp').textContent=$('recMissed').value==='latest'?
      'After a delay, run only the most recent missed task. Older runs stay skipped.':
      'Skip a run if it cannot start during the scheduled minute.';
  }
  function inventory(s){
    const files=(data.files||[]).filter(f=>/\.(csv|xlsx)$/i.test(f.name))
      .map(({name,id,size,ts})=>({name,id,size,ts}));
    const select=$('recSource'),previous=s.files.find(f=>f.name===select.value);
    const mark=file=>JSON.stringify([file.id,file.name,file.ts,file.size]);
    const signature=JSON.stringify(files);
    if(signature!==s.inventory){
      s.files=files;
      s.inventory=signature;
      select.innerHTML='<option value="">Select a print log</option>'+
        files.map(f=>'<option value="'+esc(f.name)+'">'+esc(f.name)+'</option>').join('');
      select.value=previous&&files.some(f=>mark(f)===mark(previous))?previous.name:'';
    }
    $('recModel').textContent=data.model?'Chat model · '+data.model:'';
    updateForm(s);
  }
  function showForm(s,open,focus=true){
    $('recForm').hidden=!open;
    $('recNew').setAttribute('aria-expanded',String(open));
    $('recNew').innerHTML=open?'Hide form':I('Plus')+'New schedule';
    if(open)inventory(s);
    if(focus)(open?$('recKind'):$('recNew')).focus();
  }
  function valid(row){
    const last=row?.last;
    const condition=row?.condition;
    const validRun=run=>run&&/^\d{4}-\d{2}-\d{2}$/.test(run.day)&&Object.hasOwn(states,run.state)
      &&Number.isFinite(run.timestamp)&&typeof run.summary==='string'&&typeof run.outcome==='string'
      &&(run.id===null||validId(run.id));
    return validId(row?.id)&&Number.isSafeInteger(row.revision)&&row.revision>0
      &&['active','paused'].includes(row.state)&&['chat','workbook','check','overnight'].includes(row.kind)
      &&Object.hasOwn(conditions,condition?.type)&&(condition.type==='always'||typeof condition.target==='string')
      &&typeof row.notify_only_on_change==='boolean'
      &&['daily','weekdays','weekly'].includes(row.cadence)
      &&(row.cadence!=='weekly'||Number.isInteger(row.weekday)&&!!days[row.weekday])
      &&['skip','latest'].includes(row.missed)&&validTime(row.at)
      &&typeof choice(row)==='string'&&!!choice(row)&&typeof row.timezone==='string'&&!!row.timezone
      &&typeof row.reason==='string'&&typeof row.model==='string'&&(row.kind!=='chat'||!!row.model)
      &&(row.state==='paused'||Number.isFinite(row.next)&&typeof row.nextLocal==='string'&&!!row.nextLocal)
      &&(last===null||validRun(last))
      &&Array.isArray(row.history)&&row.history.length<=12&&row.history.every(validRun);
  }
  function checkResponse(result,body){
    const rows=result?.schedules;
    if(typeof result?.timezone!=='string'||!result.timezone||result.graceSeconds!==60
        ||!Array.isArray(rows)||rows.length>12||!rows.every(valid)||new Set(rows.map(r=>r.id)).size!==rows.length)
      throw Error('Could not verify the schedule list. Refresh to check again.');
    const row=rows.find(r=>r.id===body.id);
    const expected={pause:'paused',resume:'active'}[body.op];
    const created=r=>r.kind===body.kind&&r.at===body.at&&r.missed===body.missed
      &&r.cadence===body.cadence&&(r.cadence!=='weekly'||r.weekday===body.weekday)&&choice(r)===choice(body)
      &&r.condition.type===(body.condition?.type||'always')&&r.condition.target===body.condition?.target
      &&r.notify_only_on_change===(body.notify_only_on_change??false);
    if((body.op==='create'&&!rows.some(created))||(body.op==='cancel'&&row)
      ||(expected&&(row?.state!==expected||row.revision<=body.revision)))
      throw Error('The change was not confirmed. Refresh before trying again.');
  }
  function card(s,row){
    const paused=row.state==='paused',copy=row.kind==='workbook',last=row.last,text=choice(row);
    const control=(action,label,cls='')=>'<button type="button" class="secondary mini '+cls+
      '" data-recurrence="'+action+'" data-id="'+row.id+'" data-revision="'+row.revision+'"'+
      (action==='resume'&&(!s.available||row.timezone!==s.zone)?' disabled':'')+'>'+label+'</button>';
    const title=copy?'Verified workbook copy':row.kind==='chat'?'Chat':
      row.kind==='overnight'?'Overnight self-improvement':'Check only';
    const watch=row.condition.type!=='always';
    const description=copy?'Save a separate copy':esc(row.model);
    const runDetails=run=>esc(new Date(run.timestamp*1000).toLocaleString())+
      ' · '+states[run.state]+' · '+esc(run.summary);
    return '<article class="card rec-item"><div class="rec-head"><h3>'+title+' · '+cadence(row)+' at '+row.at+
      '</h3><span class="rec-state'+(paused?' paused':'')+'">'+(paused?'Paused':'Active')+'</span></div>'+
      (text.length>130?'<details><summary><bdi>'+esc(short(text))+'</bdi></summary><p dir="auto">'+esc(text)+'</p></details>':
        '<p dir="auto">'+esc(text)+'</p>')+
      '<p class="small">'+(description?description+' · ':'')+esc(row.timezone)+' · '+
      (row.missed==='latest'?'Catch up once':'Skip missed runs')+'</p>'+
      (watch?'<p class="small">'+conditions[row.condition.type]+(row.kind==='check'?'':' · '+esc(row.condition.target))+
        (row.notify_only_on_change?' · Notify only on change':'')+'</p>':'')+
      (paused?'':'<p><strong>Next run</strong> · '+esc(row.nextLocal)+'</p>')+
      (last?'<p class="small">Last run · '+runDetails(last)+'</p>':'')+
      (row.history.length>1?'<details class="small"><summary>Recent runs</summary><ul>'+
        row.history.slice(1).map(run=>'<li>'+runDetails(run)+'</li>').join('')+'</ul></details>':'')+
      (row.watch?'<p class="small">'+(row.watch.repeat?'Repeats until expiration':'Stops after the first notice')+' · Expires '+esc(new Date(row.watch.expires*1000).toLocaleString())+'</p>':'')+
      (row.reason?'<p class="rec-warning">'+esc(row.reason)+'</p>':'')+
      (row.timezone!==s.zone?'<p class="rec-warning">The Windows time zone changed. Check it before resuming.</p>':'')+
      '<div class="rec-actions">'+(last?.id?btn('chat','Open last run','ChevronRight','secondary mini',last.id):'')+
      (paused?(['Watch finished.','Watch expired.'].includes(row.reason)?'':control('resume','Resume')):control('pause','Pause'))+control('cancel','Cancel schedule','danger')+
      '</div></article>';
  }
  function render(s){
    $('recZone').textContent=s.available?s.zone:'Windows time zone unavailable';
    $('recCount').textContent=String(s.rows.length);
    $('recList').innerHTML=s.rows.length?s.rows.map(row=>card(s,row)).join(''):
      '<p class="hint">No schedules yet. Choose a task and time to create the first one.</p>';
    $('recNew').disabled=!s.available;
    inventory(s);
  }
  function scheduleRefresh(s){
    clearTimeout(s.timer);
    const next=Math.min(...s.rows.filter(r=>r.state==='active').map(r=>r.next));
    if(!Number.isFinite(next))return;
    // Check once just after the due time, then follow an active run. The time
    // on this browser never determines whether an occurrence should execute.
    const delay=s.rows.some(live)?6000:Math.max(10000,Math.min(3600000,next*1000-Date.now()+2200));
    s.timer=setTimeout(()=>{
      if(!current(s))return;
      if(document.hidden||liveDialog||s.request)return scheduleRefresh(s);
      return request(s,{op:'list'},true);
    },delay);
  }
  async function request(s,body,quiet=false){
    if(!current(s))return;
    if(s.request){
      if(quiet||!s.quiet)return;
      s.request.abort();
    }
    const op=body.op,controller=s.request=new AbortController();
    if(op!=='list')cache?.delete('recurrences');
    s.quiet=quiet;
    clearTimeout(s.timer);
    if(!quiet){
      $('recFields').disabled=$('recList').disabled=$('recRefresh').disabled=true;
      s.refreshError=false;
      status(op==='list'?'Checking schedules…':'Saving changes…');
    }
    try{
      const result=await api('recurrences',body,null,controller.signal);
      if(!current(s)||controller!==s.request)return;
      checkResponse(result,body);
      const first=!s.zone,changed=s.zone!==result.timezone||JSON.stringify(s.rows)!==JSON.stringify(result.schedules);
      const notices=quiet?result.schedules.filter(row=>{
        const prior=s.rows.find(old=>old.id===row.id);
        const last=row.last;
        return prior&&last&&row.condition.type!=='always'&&last.day!==prior.last?.day
          &&(!row.notify_only_on_change||['changed','claimed'].includes(last.outcome));
      }):[];
      s.rows=result.schedules;
      s.zone=result.timezone;
      s.available=s.zone!=='Unavailable';
      cache?.set('recurrences',{rows:s.rows,zone:s.zone,delayed:result.delayed===true});
      if(changed||!quiet)render(s);
      if(first&&s.available&&!s.rows.length)showForm(s,true,false);
      if(op==='create'){
        s.creation=null;
        $('recForm').reset();
        showForm(s,false);
      }
      if(!quiet||s.refreshError)status(({create:'Schedule saved.',pause:'Schedule paused. Any pending run was stopped.',
        resume:'Schedule resumed at the next scheduled time.',cancel:'Schedule cancelled. Existing chats and files remain.'})[op]||'');
      if(notices.length)status(notices.map(row=>
        (row.last.outcome==='claimed'?'Watched target changed. ':'')+row.last.summary).join(' '));
      s.refreshError=result.delayed===true;
      if(s.refreshError)status('','One or more scheduled runs are delayed. Check storage and time settings. Relay will retry.');
    }catch(error){
      if(!current(s)||controller!==s.request)return;
      s.refreshError=op==='list';
      status('',String(error?.message||'Could not reach Relay.').slice(0,300)+
        (op==='list'?' Refresh to check the latest status.':' Refresh to check whether your change was saved.'));
    }finally{
      if(current(s)&&controller===s.request){
        s.request=null;
        $('recFields').disabled=$('recList').disabled=$('recRefresh').disabled=false;
        if(!quiet&&body.id)$('recRefresh').focus({preventScroll:true});
        scheduleRefresh(s);
      }
    }
  }
  function create(s){
    const kind=$('recKind').value,at=$('recTime').value,cadence=$('recCadence').value,missed=$('recMissed').value;
    const trigger=$('recCondition').value,target=$('recTarget').value.trim();
    if(!s.available||!validTime(at)||!['daily','weekdays','weekly'].includes(cadence)
        ||!['chat','workbook','check','overnight'].includes(kind)||!['latest','skip'].includes(missed))
      return status('','Choose a task, time, repeat interval and missed-run policy.');
    const body={op:'create',kind,at,cadence,missed};
    if(trigger!=='always'){
      if(!Object.hasOwn(conditions,trigger)||!target||target.length>2048||(trigger==='url_changed'&&data.offline))
        return status('','Choose a condition and enter a watch target.');
      body.condition={type:trigger,target};
      body.notify_only_on_change=$('recQuiet').checked;
    }else if(kind==='check'){
      return status('','Choose a target for the check.');
    }
    if(cadence==='weekly'){
      if(!/^[0-6]$/.test($('recDay').value))return status('','Choose a weekday.');
      body.weekday=Number($('recDay').value);
    }
    if(kind==='chat'){
      body.prompt=$('recPrompt').value.trim();
      if(!data.model||!body.prompt||body.prompt.length>4000)
        return status('','Choose a Chat model and enter a request of up to 4,000 characters.');
    }else if(kind==='workbook'){
      body.source=$('recSource').value;
      inventory(s);
      if(!data.workbookCopies||!body.source||$('recSource').value!==body.source||!s.files.some(f=>f.name===body.source))
        return status('','Check workbook access and choose a current Personal print log.');
    }
    // A lost HTTP response may follow a committed creation. Reuse the exact
    // request ID for an unchanged retry until Relay confirms the schedule.
    const signature=JSON.stringify(body);
    if(s.creation?.signature!==signature)s.creation={signature,
      id:Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')};
    return request(s,{...body,requestId:s.creation.id});
  }
  function manage(s,button){
    const {recurrence:op,id,revision}=button.dataset;
    const row=s.rows.find(r=>r.id===id&&String(r.revision)===revision);
    if(!row||!['cancel',row.state==='active'?'pause':'resume'].includes(op))return;
    const body={op,id,revision:row.revision};
    if(op==='resume'&&(!s.available||s.zone!==row.timezone))return;
    if(op==='resume'||op==='pause'&&!live(row))return request(s,body);
    const pause=op==='pause';
    popup(pause?'Pause and stop this run?':'Cancel this schedule?',
      '<p><bdi>'+esc(short(choice(row)))+'</bdi></p><p>Any queued or running task for this schedule will stop. '+
      'Existing chats and saved copies remain. '+(pause?'You can resume later.':'To run it again, create a new schedule.')+
      '</p><div class="rec-actions">'+btn('close','Keep schedule')+
      '<button class="secondary danger" type="button" id="recConfirm">'+(pause?'Pause and stop':'Cancel schedule')+
      '</button></div>','recurrenceStop');
    const confirm=$('recConfirm');
    confirm.onclick=()=>{
      if(!current(s)||liveDialog!=='recurrenceStop'||$('recConfirm')!==confirm)return;
      closePop();
      if(!s.rows.some(r=>r.id===id&&r.revision===row.revision))return status('','This schedule changed. Check the list.');
      return request(s,body);
    };
  }
  function sync(){
    if(!eligible())return cleanup();
    if(!mounted||!current(mounted))return mount();
    inventory(mounted);
  }
  async function mount(){
    cleanup();
    if(!eligible())return;
    screen('Schedules','Personal · '+(data.offline?'Offline':'Standard')+' profile · This PC sign-in only',
      btn('tasks','View tasks','ListChecks')+
      (data.offline?'':btn('reflexSettings','Event reflexes','Bell','secondary')),
      '<section class="stack" id="recurrencePanel"><div class="rec-head">'+
      '<div><strong id="recZone">Checking Windows time…</strong><p class="small">Keep Relay running and Personal selected. Signing out removes these schedules.</p></div>'+
      '<button class="secondary" id="recNew" type="button" aria-controls="recForm" aria-expanded="false" disabled>'+I('Plus')+'New schedule</button></div>'+
      '<form id="recForm" autocomplete="off" hidden><fieldset id="recFields" class="card stack" aria-label="New schedule">'+
      '<div class="rec-grid"><label>Task<select id="recKind"><option value="chat">Chat</option>'+
      '<option value="workbook">Verified workbook copy</option><option value="check">Check only</option>'+
      '<option value="overnight">Overnight self-improvement</option></select></label>'+
      '<label>Windows local time<input id="recTime" type="time" required step="60" aria-describedby="recZone"></label>'+
      '<label>Repeat<select id="recCadence"><option value="daily">Daily</option><option value="weekdays">Weekdays</option>'+
      '<option value="weekly">Weekly</option></select></label>'+
      '<label id="recDayLabel" hidden>Day<select id="recDay">'+days.map((name,i)=>'<option value="'+i+'">'+name+'</option>').join('')+'</select></label>'+
      '<label>If a run is missed<select id="recMissed" aria-describedby="recMissedHelp"><option value="skip">Skip missed runs</option>'+
      '<option value="latest">Catch up once</option></select></label></div><p class="small" id="recMissedHelp"></p>'+
      '<label>Run when<select id="recCondition"><option value="always">Every scheduled time</option>'+
      '<option value="file_changed">A file or folder changes</option>'+
      '<option id="recUrlOption" value="url_changed">A URL changes</option></select></label>'+
      '<div id="recWatch" class="rec-entry" hidden><label><span id="recTargetLabel">Watch target</span>'+
      '<input id="recTarget" maxlength="2048" required></label>'+
      '<label><input id="recQuiet" type="checkbox" checked> Notify only on change</label>'+
      '<p class="small">The first check saves a baseline. Later checks run the task only when the target changes.</p></div>'+
      '<div class="rec-entry" id="recText"><label>Request<textarea id="recPrompt" required maxlength="4000" rows="3" dir="auto" '+
      'placeholder="Suggest a 10-minute writing exercise."></textarea></label><p class="small" id="recModel"></p>'+
      '<p class="small">Each run starts a new text-only chat without notes, files, tools or past messages.</p></div>'+
      '<div class="rec-entry" id="recCopy" hidden><label>Personal print log<select id="recSource" required></select></label>'+
      '<p class="small">Use a CSV or XLSX file with Part, Planned_g and Used_g. Each run saves and verifies a separate copy with Extra_g in Relay Files. '+
      'The original must stay unchanged. Relay won’t open the copy.</p>'+btn('files','Go to Files','FolderClosed','secondary mini')+'</div>'+
      '<p class="small" id="recOvernight" hidden>Choose a quiet time while Relay is running. A verified patch waits in Memory → Improve Relay for your approval.</p>'+
      '<p id="recWarning" class="rec-warning" role="status"></p><div class="rec-actions">'+
      '<button class="primary" type="submit" id="recSubmit">Schedule chat</button>'+btn('settings','Local settings','','secondary')+'</div>'+
      '</fieldset></form><p id="recStatus" role="status" aria-live="polite"></p><p class="err" id="recError" role="alert"></p>'+
      '<div class="rec-head"><h2>Your schedules <span class="small" id="recCount"></span></h2>'+
      '<button class="secondary mini" type="button" id="recRefresh">'+I('RefreshCw')+'Refresh</button></div>'+
      '<fieldset class="stack" id="recList" aria-label="Your schedules"></fieldset>'+
      '<details class="small"><summary>How timing and access work</summary>'+
      '<p>Windows skips times that disappear when clocks advance. When a time repeats, Relay uses its first occurrence.</p>'+
      '<p>Pause stops current and future runs. Resume starts with the next scheduled time. A full queue or an unfinished run can cause a skip.</p>'+
      '<p>Changes to the project, time zone, Chat model, print log or its access can pause a schedule.</p></details></section>');
    const s=mounted={session:ticket,version:data.workspace.version,scope:data.draftScope,offline:data.offline,
      root:$('recurrencePanel'),files:[],rows:[],available:false};
    inventory(s);
    $('recNew').onclick=()=>{if(current(s)&&s.available&&(!s.request||s.quiet))showForm(s,$('recForm').hidden)};
    $('recRefresh').onclick=()=>request(s,{op:'list'});
    $('recForm').onchange=()=>{if(current(s))updateForm(s)};
    $('recForm').onsubmit=event=>{
      event.preventDefault();
      if(current(s)&&!$('recForm').hidden&&(!s.request||s.quiet))return create(s);
    };
    $('recList').onclick=event=>{
      const button=event.target.closest('button[data-recurrence]');
      if(button&&current(s)&&(!s.request||s.quiet))return manage(s,button);
    };
    const prior=cache?.get('recurrences');
    if(prior){
      Object.assign(s,prior,{available:prior.zone!=='Unavailable',refreshError:prior.delayed});
      render(s);
      if(s.available&&!s.rows.length)showForm(s,true,false);
      if(prior.delayed)status('','One or more scheduled runs are delayed. Check storage and time settings. Relay will retry.');
      await request(s,{op:'list'},true);
    }else await request(s,{op:'list'});
  }
  return {mount,cleanup,sync};
}
