"use strict";

// Only the server's separate print-log result can supply a checked source.
// Never extract controls, cell references or values from the message text.
const {renderEvidence,openEvidence}=(()=>{
  const stale=new WeakSet();
  const changed='The source changed or is unavailable. Check the attachment and ask again.';
  const uncertain='Relay could not confirm the source cells and calculation. Check the attachment and ask again.';
  const notice=message=>'<p class="ev-note">'+message+'</p>';
  const valid=ok=>{if(!ok)throw Error('Invalid print log data')};
  const label=(s,max)=>typeof s==='string'&&s.trim()&&s.length<=max*2&&Array.from(s).length<=max&&
    !/[\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(s);
  const maxPart=99999999999n;
  // Milligrams and tenths of a percent preserve the checked decimal arithmetic.
  function mg(s){
    valid(typeof s==='string'&&/^-?(?:0|[1-9]\d{0,11})(?:\.\d{1,3})?$/.test(s));
    const [whole,fraction='']=s.split('.');
    return BigInt(whole+fraction.padEnd(3,'0'));
  }
  function amount(a,last,total=false){
    const n=a.row,limit=total?BigInt(last-1)*maxPart:maxPart;
    valid(a.unit==='g'&&(total?n===null&&a.part===null:
      Number.isInteger(n)&&n>=2&&n<=last&&label(a.part,120)));
    valid(a.planned_cells===(total?'B2:B'+last:'B'+n)&&a.used_cells===(total?'C2:C'+last:'C'+n));
    const planned=mg(a.planned),used=mg(a.used),difference=mg(a.difference);
    valid(planned>=0n&&planned<=limit&&used>=0n&&used<=limit&&used-planned===difference);
    return {a,planned,used,difference};
  }
  function checkRatio(r,base,part,totals){
    const num=(base==='total plan'?totals:part).difference;
    const den=base==='total excess'?totals.difference:base==='part plan'?part.planned:totals.planned;
    valid(r.unit==='%'&&r.base===base&&mg(r.numerator_g)===num&&mg(r.denominator_g)===den);
    if(den<=0n){valid(r.value===null);return}
    valid(typeof r.value==='string'&&/^-?(?:0|[1-9]\d{0,16})\.\d$/.test(r.value));
    const rounded=((num<0n?-num:num)*2000n+den)/(2n*den);
    valid(BigInt(r.value.replace('.',''))===(num<0n?-rounded:rounded));
  }
  function checked(job){
    const result=job.evidence;
    valid(job.state==='done'&&typeof job.id==='string'&&/^[\w-]{1,64}$/.test(job.id));
    valid(['chat','agent'].includes(job.mode)&&typeof job.answer==='string'&&job.answer===result.answer);
    valid(result.current===true&&!stale.has(result)&&(
      (result.status==='checked'&&result.rechecks===0)||(result.status==='corrected'&&result.rechecks===1)));
    const {source,request,totals,selected,rows,percentages}=result.evidence,last=source.last_row;
    valid(label(source.name,110)&&!/[\\/:*?"<>|]/.test(source.name)&&
      Array.isArray(job.files)&&job.files.length===1&&job.files[0]===source.name);
    valid((source.sheet==='CSV'&&/\.csv$/i.test(source.name))||
      (source.sheet==='Report'&&/\.xlsx$/i.test(source.name)));
    valid(typeof source.sha256==='string'&&/^[a-f0-9]{64}$/.test(source.sha256)&&
      Number.isInteger(last)&&last>=2&&last<=10001);
    valid(Array.isArray(rows)&&rows.length===Math.min(last-1,12));
    const all=amount(totals,last,true),part=selected===null?null:amount(selected,last);
    const series=rows.map(r=>amount(r,last)),byRow=new Map(series.map(row=>[row.a.row,row]));
    // The final preview slot can be reserved for a distant selected row.
    valid(series.every(({a},i)=>a.row===(i===11&&selected?.row>13?selected.row:i+2)));
    for(const key of ['planned','used']){
      const sum=series.reduce((total,row)=>total+row[key],0n);
      valid(last<=13?sum===all[key]:sum<=all[key]);
    }
    if(part){
      const same=byRow.get(selected.row);
      valid(same&&same.a.part===selected.part&&same.planned===part.planned&&same.used===part.used);
    }
    const {metric,compare}=request;
    valid(['totals','overall','difference','plan','share','cost'].includes(metric)&&typeof compare==='boolean');
    valid(!compare||metric==='share');
    if(['totals','overall','cost'].includes(metric))valid(!part);
    else if(!part)valid(metric!=='plan'&&request.part===null&&all.difference<=0n&&series.every(r=>r.difference<=0n));
    let price='';
    const cost=result.evidence.cost,rate=request.dollars_per_kg;
    if(metric==='cost'){
      valid(request.part===null&&typeof rate==='string'&&/^(?:0|[1-9]\d{0,5})(?:\.\d{1,2})?$/.test(rate));
      valid(cost&&typeof cost.extra_kg==='string'&&/^(?:0|[1-9]\d{0,8})(?:\.\d{1,6})?$/.test(cost.extra_kg));
      valid(typeof cost.dollars==='string'&&/^(?:0|[1-9]\d{0,14})\.\d{2}$/.test(cost.dollars));
      const [whole,fraction='']=cost.extra_kg.split('.'),[units,cents='']=rate.split('.');
      const mass=BigInt(whole+fraction.padEnd(6,'0')),perKg=BigInt(units+cents.padEnd(2,'0'));
      valid(mass===(all.difference>0n?all.difference:0n));
      valid(all.difference>0n?series.every(r=>r.difference>=0n):series.every(r=>r.difference<=0n));
      valid(BigInt(cost.dollars.replace('.',''))===(mass*perKg+500000n)/1000000n);
      price='<p><strong>Extra filament cost</strong><br>'+cost.extra_kg+' kg × $'+rate+' per kg = $'+cost.dollars+'</p>';
    }else valid(cost==null&&rate==null);
    const bases=[];
    if(metric==='overall')bases.push('total plan');
    if(part&&metric==='share')bases.push('total excess');
    if(part&&(metric==='plan'||compare))bases.push('part plan');
    valid(Array.isArray(percentages)&&percentages.length===bases.length);
    bases.forEach((base,i)=>checkRatio(percentages[i],base,part,all));
    return {id:job.id,source,totals,selected,percentages,series,byRow,price};
  }
  const ratioTitle={'part plan':'Change from this part’s own plan','total excess':'Share of all extra grams',
    'total plan':'Change from the whole log’s plan'};
  function ratio(r){
    const explanation=r.value===null?(r.base==='total excess'?'Undefined without a net overrun.':
      'Undefined because the planned amount is zero.'):
      r.numerator_g+' g ÷ '+r.denominator_g+' g × 100 = '+r.value+'%';
    return '<p><strong>'+ratioTitle[r.base]+'</strong><br>'+explanation+'</p>';
  }
  function math(a){
    return a.used+' g − '+a.planned+' g = '+a.difference+' g';
  }
  function trigger(id,a,cls,body){
    return `<button type="button" class="${cls}" data-do="evidenceCells" data-id="${id}.${a.row||0}"
      aria-label="View ${a.planned_cells} planned ${a.planned} g and ${a.used_cells} used ${a.used} g for ${esc(a.part||'all parts')}">${body}</button>`;
  }
  function calculation(id,a){
    return `<div class="ev-calculation">${trigger(id,a,'secondary ev-link',a.planned_cells+' · '+a.used_cells)}
      <span>${math(a)}</span></div>`;
  }
  function table({id,source,series,totals}){
    const sample=series.length<source.last_row-1;
    const count=sample?'Showing '+series.length+' of '+(source.last_row-1)+' parts. Totals use the full log.':'';
    function line(a){
      return `<tr><th scope="row">${trigger(id,a,'ev-link',`<bdi>${esc(a.part||'All parts')}</bdi>`)}</th>
        <td>${a.planned}<small>${a.planned_cells}</small></td><td>${a.used}<small>${a.used_cells}</small></td>
        <td>${a.difference}</td></tr>`;
    }
    return `<details><summary>View data table</summary>
        <div class="ev-scroll" role="region" aria-label="Print log table" tabindex="0">
          <table><caption>Planned and used grams. ${count}</caption><thead><tr><th scope="col">Part</th>
          <th scope="col">Planned</th><th scope="col">Used</th><th scope="col">Difference</th></tr></thead>
          <tbody>${series.map(r=>line(r.a)).join('')}</tbody><tfoot>${line(totals)}</tfoot></table>
        </div></details>`;
  }
  function renderEvidence(job){
    const result=job?.evidence;
    if(!result||job.state!=='done')return '';
    if(result.status==='clarify')return notice('Needs clarification before Relay can check the calculation.');
    if(result.status==='conflict')return notice('The source or arithmetic still disagreed after one recheck.');
    if(result.status==='unavailable')return notice('Print log unavailable for verification.');
    if(result.current===false||stale.has(result))return notice(changed);
    try{
      const facts=checked(job),{id,source,selected,totals,percentages}=facts;
      return `<section id="ev-${id}" class="ev-card" aria-label="Checked print log">
        <div class="ev-heading"><strong>${result.status==='corrected'?'Corrected after recheck':'Checked'}</strong>
          <span><bdi>${esc(source.name)}</bdi> · ${source.sheet}</span></div>
        ${selected?`<div><strong><bdi>${esc(selected.part)}</bdi></strong> · A${selected.row}${calculation(id,selected)}</div>`:''}
        <div><strong>All parts</strong>${calculation(id,totals)}</div>
        ${facts.price}
        ${percentages.length?'<div class="ev-ratios">'+percentages.map(ratio).join('')+'</div>':''}
        ${typeof renderVerifiedChart==='function'?renderVerifiedChart(id,result.evidence):''}
        ${table(facts)}</section>`;
    }catch{return notice(uncertain)}
  }

  function details(facts,row,result){
    const {source,byRow,totals}=facts,{cells,truncated}=result;
    valid(result.current===true&&['name','sheet','last_row','sha256'].every(k=>result.source[k]===source[k]));
    const n=row?1:Math.min(12,source.last_row-1);
    valid(Array.isArray(cells)&&cells.length===n*2&&truncated===(!row&&source.last_row>13));
    let planned=0n,used=0n;
    const rows=[];
    for(let i=0;i<n;i++){
      const num=row||facts.series[i].a.row,b=cells[2*i],c=cells[2*i+1],match=byRow.get(num);
      valid(b.cell==='B'+num&&c.cell==='C'+num);
      const p=mg(b.value),u=mg(c.value);
      valid(p>=0n&&p<=maxPart&&u>=0n&&u<=maxPart);
      valid(match&&p===match.planned&&u===match.used);
      planned+=p;used+=u;
      rows.push(`<tr><th scope="row">${num} · <bdi>${esc(match.a.part)}</bdi></th>
        <td><strong>${b.cell}</strong><br>${b.value} g</td><td><strong>${c.cell}</strong><br>${c.value} g</td></tr>`);
    }
    if(!row&&!truncated)valid(planned===mg(totals.planned)&&used===mg(totals.used));
    const a=row?byRow.get(row).a:totals;
    return `<p><bdi>${esc(source.name)}</bdi> · ${source.sheet}</p>
      <p><strong>${a.planned_cells} · ${a.used_cells}</strong><br>${math(a)}</p>
      ${truncated?`<p class="ev-note">Showing 12 of ${source.last_row-1} parts. Totals use the full log.</p>`:''}
      <div class="ev-scroll" role="region" aria-label="Source cells" tabindex="0">
        <table><caption>Rechecked against the original attachment</caption>
        <thead><tr><th scope="col">Row</th><th scope="col">Planned</th><th scope="col">Used</th></tr></thead>
        <tbody>${rows.join('')}</tbody></table></div>`;
  }
  async function openEvidence(id){
    const click=typeof id==='string'&&/^([\w-]{1,64})\.(0|[1-9]\d{0,4})$/.exec(id);
    if(!click||view!=='chat'||!ticket||!data||!current)return;
    const [_,jid,num]=click,row=Number(num),owner=ticket,topic=current,scope=data.draftScope;
    const job=()=>topicData.find(j=>j.topic===topic&&j.id===jid);
    let facts;
    try{facts=checked(job())}catch{return}
    if(row&&!facts.byRow.has(row))return;
    popup('Source cells','<div class="ev-detail stack" id="evDetail" role="status">Checking the attachment…</div>','evidenceCells');
    const pane=$('evDetail');
    const live=()=>data&&owner===ticket&&scope===data.draftScope&&topic===current&&view==='chat'&&
      liveDialog==='evidenceCells'&&$('dialog').open&&pane===$('evDetail');
    let result;
    try{result=await api('evidence_cells',{id:jid,row})}
    catch{if(live())pane.textContent='Could not recheck the attachment. Close this view and try again.';return}
    if(!live())return;
    const now=job();
    try{
      const fresh=checked(now);
      valid(facts.source.sha256===fresh.source.sha256&&facts.source.name===fresh.source.name);
      pane.innerHTML=details(fresh,row,result);
    }catch{
      pane.textContent=changed;
      if(now?.evidence&&typeof now.evidence==='object'){
        stale.add(now.evidence);
        const card=$('ev-'+jid);
        if(card)card.outerHTML=notice(changed);
      }
    }
  }
  return {renderEvidence,openEvidence};
})();
