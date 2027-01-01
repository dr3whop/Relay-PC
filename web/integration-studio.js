"use strict";

async function openIntegrationStudio(){
  popup('Integration Studio','<section id="integrationStudioPanel" class="stack" aria-live="polite">'+
    '<p role="status" data-provider-status>Loading providers…</p><div data-provider-editor></div>'+
    '<div class="stack" data-provider-list></div></section>','integrationStudio');
  const root=$('integrationStudioPanel'),session=ticket,scope=data?.draftScope;
  const active=()=>root.isConnected&&liveDialog==='integrationStudio'&&session===ticket&&scope===data?.draftScope;
  const call=(op,fields={})=>api('integration-studio',{op,...fields});
  const list=root.querySelector('[data-provider-list]'),editor=root.querySelector('[data-provider-editor]');
  const status=root.querySelector('[data-provider-status]');
  const action=(op,label,id='',disabled=false)=>'<button type="button" class="secondary" data-integration="'+op+
    '" data-item="'+esc(id)+'"'+(disabled?' disabled':'')+'>'+esc(label)+'</button>';
  const labels={ready:'Ready',tested:'Test passed',needs_setup:'Needs setup',offline:'Offline / error',
                changed_schema:'Changed schema',disabled:'Disabled'};
  const categories={local_process:'Local process',loopback:'This PC',lan:'Home network'};
  let snapshot,busy=false,manifestEdit=null,preview=null,choice=null;

  function rows(){
    list.innerHTML=(snapshot.manage?action('add','Add provider'):'<p>Manage providers on the PC.</p>')+
      (snapshot.providers.map(provider=>'<article class="card stack" data-integration-provider="'+esc(provider.id)+'"><div>'+
        '<h3><bdi>'+esc(provider.name)+'</bdi></h3><p>'+esc(provider.description)+'</p><p class="device-state" data-state="'+
        (provider.state==='offline'?'offline':provider.state==='ready'?'connected':'needs_setup')+'">'+
        esc(labels[provider.state]||provider.state)+'</p>'+
        (provider.checked?'<p class="small">Last tested '+esc(new Date(provider.checked*1000).toLocaleString())+'</p>':'')+'</div>'+
        (snapshot.manage&&provider.configured===false?'<p class="small">Save setup before testing this provider.</p>':'')+
        (snapshot.manage?'<div class="library-actions">'+action('configure','Setup',provider.id)+
        action('test','Test',provider.id,provider.configured===false)+
        action('contracts','Capabilities',provider.id)+action('edit','Edit manifest',provider.id)+action('export','Export manifest',provider.id)+
        (provider.enabled?action('disable','Disable',provider.id):['tested','disabled'].includes(provider.state)?action('enable','Enable',provider.id):'')+
        (provider.enabled?action('share','Paired status',provider.id):'')+'</div>':'')+'</article>').join('')
        ||'<p>'+ (snapshot.manage?'No reviewed providers yet.':'No integration status is shared with this browser.')+'</p>');
  }
  async function refresh(){
    const result=await call('list');
    if(active()){snapshot=result;rows();}
  }
  function say(message){
    if(active())status.textContent=message;
  }
  async function run(fn){
    if(!active()||busy)return;
    busy=true;
    try{await fn();}
    catch(error){say(error.message);}
    finally{busy=false;}
  }
  function contracts(tools){
    return tools.map(tool=>'<details><summary>'+esc(tool.id)+' · '+esc(tool.effect)+'</summary><p>'+esc(tool.description)+
      '</p><p>Inputs</p><pre class="integration-schema">'+esc(JSON.stringify(tool.input,null,2))+
      '</pre><p>Result</p><pre class="integration-schema">'+esc(JSON.stringify(tool.result,null,2))+'</pre></details>').join('');
  }
  function renderManifest(manifest=null,provider=null){
    manifestEdit=provider;
    preview=null;
    editor.innerHTML='<form class="card stack" data-integration-form="manifest"><h3>'+ (provider?'Edit provider':'Add provider')+
      '</h3><label>Template<select name="template"><option value="temperature">Local temperature</option>'+
      '<option value="bambu-status">Printer status</option><option value="home-status">Home Assistant status</option>'+
      '<option value="mcp_stdio">Approved MCP stdio</option><option value="mcp_streamable_http">Approved MCP HTTP</option></select></label>'+
      action('template','Load template')+'<label>Manifest JSON<textarea name="raw" rows="9" maxlength="16000" spellcheck="false" required></textarea></label>'+
      '<p>Use a data-only manifest. Configure credentials and network destinations in approved connection settings.</p>'+
      '<div class="library-actions"><button class="primary" type="submit">Preview manifest</button>'+
      action('close-editor','Cancel')+'</div><div data-integration-preview></div></form>';
    if(manifest)editor.querySelector('textarea').value=JSON.stringify(manifest,null,2);
  }
  function configure(provider){
    choice=provider;
    let field='<p>This provider uses the saved device connection.</p>';
    if(provider.protocol==='local_rest'){
      field='<label>Local port<input name="port" type="number" min="1024" max="65535" required inputmode="numeric"></label>'+
        '<p>Relay sends a read-only GET to the fixed temperature endpoint on this PC.</p>';
    }else if(provider.protocol.startsWith('mcp_')){
      const transport=provider.protocol==='mcp_stdio'?'stdio':'http';
      const approved=snapshot.servers.filter(row=>row.transport===transport);
      field='<label>Approved MCP server<select name="server" required><option value="">Choose a server</option>'+
        approved.map(row=>'<option value="'+esc(row.id)+'">'+esc(row.id)+'</option>').join('')+'</select></label>'+
        '<p>Approve the tool IDs in the private MCP configuration. Only read-only tools can be enabled from Studio.</p>';
    }
    editor.innerHTML='<form class="card stack" data-integration-form="setup"><h3>'+esc(provider.name)+'</h3>'+field+
      '<div class="library-actions"><button type="submit" class="primary">Save setup</button>'+action('close-editor','Cancel')+'</div></form>';
  }
  function share(provider){
    choice=provider;
    editor.innerHTML='<section class="card stack"><h3>Share connection status</h3>'+
      '<p>Paired browsers can see this provider’s readiness. They cannot invoke its tools or edit the connection.</p>'+
      (snapshot.devices.map((device,index)=>'<div class="listrow"><span>Paired browser · '+
        esc(new Date(device.created*1000).toLocaleString())+'</span>'+
        action('device',provider.shared.includes(device.id)?'Revoke status':'Share status',index)+'</div>').join('')||
      '<p>No active paired browsers.</p>')+action('close-editor','Done')+'</section>';
  }
  root.onclick=event=>{
    const button=event.target.closest('button[data-integration]');
    if(!button||button.disabled||!snapshot?.manage)return;
    const op=button.dataset.integration;
    const provider=snapshot.providers.find(row=>row.id===button.dataset.item);
    run(async()=>{
      if(op==='close-editor'){editor.replaceChildren();choice=preview=manifestEdit=null;return;}
      if(op==='add'){
        const doc=await call('template',{kind:'temperature'});
        if(active())renderManifest(doc.manifest);
        return;
      }
      const form=editor.querySelector('[data-integration-form="manifest"]');
      if(op==='template'&&form){
        const doc=await call('template',{kind:form.elements.template.value});
        if(active()&&form.isConnected){
          form.elements.raw.value=JSON.stringify(doc.manifest,null,2);
          form.querySelector('[data-integration-preview]').replaceChildren();
          preview=null;
        }
        return;
      }
      if(op==='save'&&preview&&form){
        if(form.elements.raw.value!==preview.raw)throw Error('Preview the edited manifest before saving.');
        const updated=await call('save',{raw:preview.raw,digest:preview.digest,revision:manifestEdit?.revision??null});
        await refresh();
        if(active()){
          say('Manifest saved for setup and testing.');
          configure(updated);
        }
        return;
      }
      if(op==='device'&&choice){
        const row=snapshot.devices[Number(button.dataset.item)];
        const enabled=!choice.shared.includes(row.id);
        if(enabled&&!window.confirm('Share read-only status with this paired browser?'))return;
        const checked=await call('share',{id:choice.id,revision:choice.revision,device:row.id,enabled});
        await refresh();
        if(active())share(checked);
        return;
      }
      if(!provider)return;
      const fields={id:provider.id,revision:provider.revision};
      if(op==='configure')return configure(provider);
      if(op==='test'){
        say('Testing the reviewed provider…');
        const result=await call('test',fields);
        await refresh();
        say(result.status==='ready'?result.tested+' reviewed operation checks passed.':result.message||labels[result.status]);
        return;
      }
      if(op==='contracts'){
        editor.innerHTML='<section class="card stack"><h3>'+esc(provider.name)+'</h3><p>'+
          esc(categories[provider.zone])+' · '+esc(provider.permissions.join(', '))+'</p>'+contracts(provider.tools)+
          action('close-editor','Done')+'</section>';
        return;
      }
      if(op==='share')return share(provider);
      if(op==='edit'||op==='export'){
        const result=await call('export',fields);
        if(!active())return;
        if(op==='edit')return renderManifest(result.manifest,provider);
        const url=URL.createObjectURL(new Blob([JSON.stringify(result.manifest,null,2)],{type:'application/json'}));
        const anchor=document.createElement('a');
        anchor.href=url;anchor.download=provider.id+'.relay-provider.json';anchor.click();
        setTimeout(()=>URL.revokeObjectURL(url),1000);
        return;
      }
      if(op==='enable'||op==='disable'){
        await call('state',{...fields,enabled:op==='enable'});
        await refresh();
        say(op==='enable'?'Provider enabled.':'Provider disabled.');
      }
    });
  };
  root.oninput=event=>{
    if(event.target.name==='raw'){
      preview=null;
      event.target.closest('form').querySelector('[data-integration-preview]').replaceChildren();
    }
  };
  root.onsubmit=event=>{
    const form=event.target;
    if(!form.matches('[data-integration-form]')||!snapshot?.manage)return;
    event.preventDefault();
    run(async()=>{
      if(form.dataset.integrationForm==='manifest'){
        const raw=form.elements.raw.value;
        const reviewed=await call('preview',{raw});
        if(!active()||!form.isConnected||form.elements.raw.value!==raw)return;
        preview={raw,digest:reviewed.digest};
        const m=reviewed.manifest;
        form.querySelector('[data-integration-preview]').innerHTML='<div class="stack"><h4>Review '+esc(m.name)+'</h4><p>'+
          esc(categories[m.zone])+' · '+esc(m.permissions.join(', '))+'</p>'+contracts(m.tools)+action('save','Save draft')+'</div>';
      }else if(choice){
        const settings=choice.protocol==='local_rest'?{port:Number(form.elements.port.value)}:
          choice.protocol.startsWith('mcp_')?{server:form.elements.server.value}:{};
        await call('setup',{id:choice.id,revision:choice.revision,settings});
        if(active()){editor.replaceChildren();choice=null;}
        await refresh();
        say('Setup saved. Test the connection before enabling tools.');
      }
    });
  };
  await run(async()=>{await refresh();say('');});
}
