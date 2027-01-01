'use strict';

const todayStateLabels={
  queued:'Queued',running:'Running',review:'Needs review',applying:'Applying',
  done:'Done',failed:'Failed',cancelled:'Cancelled',
  idle:'Idle',pause:'Paused',prepare:'Preparing',finish:'Finished',
  stale:'Status needs a fresh reading',unavailable:'Status unavailable'
};
const goalStateLabels={blocked:'Workspace access changed',review:'Check interrupted publication',
  interrupted:'Interrupted before verification'};
const todayScheduleLabels={chat:'Scheduled chat',workbook:'Workbook check',briefing:'Briefing',overnight:'Overnight check'};

function renderAssistantCenter(container,snapshot,health,readStatus='',greeting=''){
  const element=(tag,text,className)=>{
    const node=container.ownerDocument.createElement(tag);
    if(text)node.textContent=text;
    if(className)node.className=className;
    return node;
  };
  const panel=(label,lines,fallback)=>{
    const section=element('section','','today-card');
    section.append(element('h2',label));
    if(lines.length){
      const list=element('ul','','today-list');
      for(const line of lines)list.append(element('li',line));
      section.append(list);
    }else section.append(element('p',fallback,'today-note'));
    return section;
  };
  const timeLabel=seconds=>{
    const date=new Date(seconds*1000);
    return Number.isFinite(seconds)&&Number.isFinite(date.valueOf())?date.toLocaleString(undefined,{
      month:'short',day:'numeric',hour:'numeric',minute:'2-digit'
    }):'Time unavailable';
  };
  const tasks=rows=>(rows||[]).map(row=>row.title+' · '+(todayStateLabels[row.state]||'Status unavailable'));
  const data=snapshot||{};
  const attention=[
    ...(data.events||[]).map(event=>event.label),
    ...(data.printer_alerts||[]).map(alert=>alert.summary)
  ];
  const header=element('div','','today-heading');
  const start=element('button','New chat','primary');
  start.type='button';start.dataset.do='new';
  const heading=element('div','','today-title');
  heading.append(element('h1','Today'));
  if(greeting)heading.append(element('p',greeting,'today-greeting'));
  header.append(heading);
  if(!container.querySelector?.('[data-today-heading]'))header.append(start);
  const identity=data.identity;
  if(identity?.alias)header.append(element('span',identity.alias,'today-note'));
  let personalize=null;
  if(identity?.editable){
    personalize=element('button','Personalize','secondary');
    personalize.type='button';personalize.dataset.do='personalize';header.append(personalize);
  }
  const status=element('p',readStatus,'today-note');
  status.setAttribute('role','status');status.hidden=!readStatus;
  const grid=element('div','','today-grid');
  const unset=readStatus?'Waiting for this workspace.':'Status unavailable.';
  const panels=new Map([
    ['active',panel('In progress',tasks(data.active),snapshot?'No active work.':unset)],
    ['upcoming',panel('Upcoming',(data.upcoming||[]).map(row=>(todayScheduleLabels[row.kind]||'Scheduled check')+
      ' · '+timeLabel(row.due)),data.availability?.schedules?'No upcoming checks.':'Schedules unavailable here.')],
    ['attention',panel('Attention',attention,data.availability?.events?'No active notices.':'Event status unavailable here.')],
    ['recent',panel('Recently completed',tasks(data.recent),snapshot?'No recent outcomes.':unset)],
    ['printer',panel('Printer',[todayStateLabels[data.printer_status]||'Status unavailable'],unset)],
    ['pc',panel('PC status',[health||'Status unavailable'],unset)]
  ]);
  const focused=container.ownerDocument.activeElement;
  const restore=container.contains(focused)?focused.dataset:{};
  let focusTarget=restore?.do==='new'?start:restore?.do==='personalize'?personalize:null;
  if(Array.isArray(data.goals)){
    const goals=panel('Verified reports',[],data.goals.length?'':'No print-log reports in this session.');
    if(data.goals.length)goals.replaceChildren(element('h2','Verified reports'));
    const list=element('ul','','today-list today-goals');
    for(const goal of data.goals){
      const row=element('li');
      const link=element('button','Print-log report','secondary');
      link.type='button';link.dataset.do='goalThread';link.dataset.id=goal.id;
      row.append(link,element('small',goal.verified+' of '+goal.total+' steps verified · '+
        (goalStateLabels[goal.state]||todayStateLabels[goal.state]||'Status unavailable')));
      list.append(row);
      if(restore?.do==='goalThread'&&restore.id===goal.id)focusTarget=link;
    }
    if(data.goals.length)goals.append(list);
    const create=element('button','Start print-log report','secondary');
    create.type='button';create.dataset.do='goalReport';goals.append(create);
    if(restore?.do==='goalReport')focusTarget=create;
    panels.set('reports',goals);
  }
  const order=Array.isArray(identity?.cards)?identity.cards:[];
  for(const id of new Set([...order,...panels.keys()])){
    if(panels.has(id))grid.append(panels.get(id));
  }
  const headingSlot=container.querySelector?.('[data-today-heading]');
  if(headingSlot){
    headingSlot.replaceChildren(header);
    container.querySelector('[data-today-content]').replaceChildren(status,grid);
  }else container.replaceChildren(header,status,grid);
  focusTarget?.focus({preventScroll:true});
}

function setupAssistantCenter({api,target,health,greeting=()=>'',now=Date.now}){
  let root=null,snapshot=null,stamp=0,running=null,sequence=0,signature='',notice='';
  function paint(status=notice){
    notice=status;
    if(!root)return;
    const currentHealth=health(),salutation=greeting();
    const key=JSON.stringify([snapshot,currentHealth,status,salutation]);
    if(signature===key)return;
    signature=key;
    renderAssistantCenter(root,snapshot,currentHealth,status,salutation);
  }
  async function sync(force=false){
    if(!root||running)return;
    if(!force&&now()-stamp<8000){paint();return}
    const turn=++sequence;
    const controller=running=new AbortController();
    const deadline=setTimeout(()=>controller.abort(),12000);
    try{
      const value=await api('assistant-center',{},null,controller.signal);
      if(turn!==sequence)return;
      if(controller.signal.aborted)throw Error('Dashboard read timed out.');
      snapshot=value;stamp=now();paint('');
    }catch{
      if(turn===sequence){
        stamp=now();
        const unavailable=snapshot?'Showing the last dashboard snapshot.':'Dashboard is temporarily unavailable.';
        paint(controller.signal.aborted?unavailable+' The refresh timed out.':unavailable);
      }
    }finally{
      clearTimeout(deadline);
      if(turn===sequence)running=null;
    }
  }
  function stop(){
    sequence++;running?.abort();running=null;root=null;snapshot=null;signature='';notice='';stamp=0;
  }
  async function mount(){
    stop();
    root=target();
    paint('Loading Today…');
    await sync(true);
  }
  return {mount,sync,stop};
}
if(typeof module==='object')module.exports={renderAssistantCenter,setupAssistantCenter};
