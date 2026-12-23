"use strict";

// Call only after evidence.js checks the attachment, request and arithmetic.
// Pass the serialized Evidence object, not generated answer text. A missing
// or malformed preview leaves the source table available without a chart.
function renderVerifiedChart(id,evidence){
  const {source,selected,rows}=evidence||{};
  const last=source?.last_row;
  if(typeof id!=='string'||!/^[\w-]{1,64}$/.test(id)||
    !Number.isInteger(last)||last<2||last>10001||!['CSV','Report'].includes(source.sheet)||
    !Array.isArray(rows)||rows.length!==Math.min(last-1,12))return '';
  const escape=s=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  // A single part has up to eight whole and three fractional digits. Keep
  // exact integer milligrams until calculating the shared SVG scale.
  function mg(value){
    if(typeof value!=='string'||!/^-?(?:0|[1-9]\d{0,7})(?:\.\d{1,3})?$/.test(value))return NaN;
    const [whole,fraction='']=value.split('.');
    return Number(whole+fraction.padEnd(3,'0'));
  }
  const parts=[];
  let peak=0,maximum='0',found=false;
  for(let i=0;i<rows.length;i++){
    const a=rows[i],row=a?.row;
    // The server reserves the last slot for the selected part if it falls
    // outside the first twelve source rows.
    if(!Number.isInteger(row)||row>last||row!==(i===11&&selected?.row>13?selected.row:i+2)||
      a.unit!=='g'||a.planned_cells!=='B'+row||a.used_cells!=='C'+row||
      typeof a.part!=='string'||a.part.length>240||!a.part.trim()||Array.from(a.part).length>120||
      /[\x00-\x1f\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u.test(a.part))return '';
    const planned=mg(a.planned),used=mg(a.used),delta=mg(a.difference);
    if(!(planned>=0&&used>=0&&used-planned===delta))return '';
    const match=selected?.row===row;
    if(match){
      if(selected.part!==a.part||selected.unit!=='g'||selected.planned_cells!==a.planned_cells||
        selected.used_cells!==a.used_cells||mg(selected.planned)!==planned||mg(selected.used)!==used||
        mg(selected.difference)!==delta)return '';
      found=true;
    }
    if(planned>peak){peak=planned;maximum=a.planned}
    if(used>peak){peak=used;maximum=a.used}
    parts.push({a,planned,used,delta,match});
  }
  if(selected!==null&&!found)return '';

  const width=n=>peak?100*n/peak:0;
  const buttons=parts.map(({a,planned,used,delta,match})=>{
    const name=escape(a.part),magnitude=delta?a.difference.replace(/^-/,''):'0';
    const sign=delta<0?'−':delta>0?'+':'';
    const relation=delta<0?'under plan':delta>0?'over plan':'on plan';
    const cells=a.planned_cells+' · '+a.used_cells;
    return `<button type="button" class="ev-row${match?' ev-selected':''}" data-do="evidenceCells" data-id="${id}.${a.row}"
      aria-label="${name}. ${match?'Selected part. ':''}Planned ${a.planned} g, used ${a.used} g. ${magnitude} g ${relation}. View ${source.sheet} cells ${a.planned_cells} and ${a.used_cells}.">
      <span class="vc-name"><bdi>${name}</bdi><small>${cells}${match?' · Selected':''}</small></span>
      <span class="vc-series">
        <svg aria-hidden="true" focusable="false" viewBox="0 0 100 32" preserveAspectRatio="none">
          <path class="vc-grid" d="M0 0V32 M50 0V32 M100 0V32"/>
          <rect class="vc-plan" x="0" y="2" width="${width(planned)}" height="11"/>
          <rect class="vc-use" x="0" y="19" width="${width(used)}" height="11"/>
        </svg>
        <span class="vc-values"><span>${a.planned} g</span><span>${a.used} g</span></span>
      </span>
      <span class="vc-change"><strong>${sign}${magnitude} g</strong><small>${relation}</small></span>
    </button>`;
  });
  const sample=last-1>parts.length?'Showing '+parts.length+' of '+(last-1)+' parts. Totals use the full log. ':'';
  const scale=peak?'All bars use the same scale from 0 to '+maximum+' g.':'All displayed amounts are zero.';
  return `<figure class="verified-chart">
    <figcaption><strong>Filament in grams</strong>
      <span class="vc-legend"><span>Planned</span><span>Used</span></span></figcaption>
    <p>${sample}${scale} Select a part to check its source cells.</p>
    <div class="vc-rows" role="group" aria-label="Planned and used filament by part">${buttons.join('')}</div>
  </figure>`;
}
