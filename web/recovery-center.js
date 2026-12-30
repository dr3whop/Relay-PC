"use strict";
async function openRecovery({api,popup,esc,pc}){
  popup("Recovery",'<div class="stack" id="recoveryContent"><p role="status">Checking Recovery…</p></div>');
  const panel=document.getElementById("recoveryContent");
  const action=(op,label)=>`<button type="button" class="secondary" data-recovery="${op}">${label}</button>`;
  const message=text=>{const status=panel.querySelector("[role=status]");if(status)status.textContent=text};
  const render=data=>{
    if(!pc){
      panel.innerHTML="<p>Relay on your PC is responding. Manage backups and repairs on the PC.</p>";
      return;
    }
    const rows=[["Listener",data.listener],["Ora",data.ora],["Local media",data.media],["GPU queue",data.gpu],
      ["Free profile storage",data.disk_free_gib+" GiB"],["Database",data.database],["Phone",data.phone],
      ["Providers",Object.entries(data.providers).map(([label,count])=>count+" "+label.replaceAll("_"," ")).join(", ")||"unknown"]];
    const backup=data.backup.created?`Verified ${new Date(data.backup.created*1000).toLocaleString()} · ${data.backup.seconds}s`:"No verified backup";
    panel.innerHTML=`<dl>${rows.map(([label,value])=>`<dt><strong>${esc(label)}</strong></dt><dd>${esc(value)}</dd>`).join("")}</dl>
      <p class="hint">Observed by Relay at ${esc(new Date(data.checked*1000).toLocaleTimeString())}</p>
      <p><strong>${esc(backup)}</strong></p>
      ${data.last_attempt==="failed"?'<p>The latest backup attempt failed. Check available storage and the app revision.</p>':""}
      <p>Interrupted work may have completed. Review its receipt before retrying.</p>
      <div class="row wrap">${action("refresh","Refresh")}${action("diagnostics","Export diagnostic summary")}
      ${action("backup","Create backup")}${action("verify","Verify backup")}${action("restore","Restore review")}
      ${action("ora","Retry Ora readiness")}${action("media","Restart owned media worker")}</div>
      <label>Back up on an idle restart every N days (0 disables)<input id="recoveryDays" type="number" min="0" max="30" value="${esc(data.policy.days)}"></label>
      <label>Backup quota in GiB<input id="recoveryQuota" type="number" min="1" max="64" value="${esc(data.policy.quota_gib)}"></label>
      ${action("policy","Save backup schedule")}<div id="recoveryReview" class="stack"></div><p role="status"></p>`;
  };
  panel.addEventListener("click",async event=>{
    const button=event.target.closest("button[data-recovery]");
    if(!button||button.disabled)return;
    const op=button.dataset.recovery;
    button.disabled=true;
    try{
      if(op==="refresh"){render(await api("recovery",{op}));return}
      if(op==="diagnostics"){
        const data=await api("recovery",{op});
        const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
        const link=document.createElement("a");link.href=url;link.download="relay-recovery-summary.json";link.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        return;
      }
      if(op==="policy"){
        const days=panel.querySelector("#recoveryDays").valueAsNumber;
        const quota_gib=panel.querySelector("#recoveryQuota").valueAsNumber;
        render(await api("recovery",{op,days,quota_gib}));message("Backup schedule saved.");return;
      }
      if(op==="confirm"){
        const result=await api("recovery",{op:"apply",token:button.dataset.token});
        panel.querySelector("#recoveryReview").replaceChildren();
        message(result.restart?"Relay is restarting to make a stopped backup.":result.message);
        return;
      }
      const {token,label,detail}=await api("recovery",{op:"review",action:op});
      const review=panel.querySelector("#recoveryReview");
      review.innerHTML=`<strong>${esc(label)}</strong><p>${esc(detail)}</p>${action("confirm","Confirm reviewed action")}`;
      review.querySelector("button").dataset.token=token;
      review.querySelector("button").focus();
    }catch(error){message(error.message)}finally{button.disabled=false}
  });
  try{render(await api("recovery"))}catch(error){message(error.message)}
}
