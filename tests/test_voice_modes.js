// Run with node --test test_voice_modes.js. No live browser, microphone or persisted data.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','voice-modes.js'),'utf8');
const key='relay.voiceModes';

function control(){
  return {
    isConnected:true,
    focus(){this.focused=true},
    addEventListener(name,callback){this['on'+name]=callback},
    pick(value){this.value=value;this.onchange()}
  };
}

// Stub only the secondary dialog. The editor must not touch an underlying draft.
function editor(){
  let nodes;
  const modal={
    ...control(),
    setAttribute(){},
    showModal(){this.open=true},
    close(){this.open=false;this.onclose()},
    replaceChildren(){this.innerHTML=''},
    set innerHTML(html){
      this.html=html;
      nodes=new Map();
      if(html.includes('<form')){
        nodes.set('form',{elements:{label:control(),instructions:control()},querySelector:s=>this.querySelector(s)});
      }
      for(const [,name,value] of html.matchAll(/data-(vm|use|edit)="([^"]+)"/g)){
        nodes.set('[data-'+name+'="'+value+'"]',{...control(),dataset:{[name]:value}});
      }
    },
    querySelector(selector){
      if(!nodes.has(selector)){
        assert.ok(['[role="alert"]','[aria-pressed="true"]','.hint','.vm-actions'].includes(selector),selector);
        nodes.set(selector,control());
      }
      return nodes.get(selector);
    },
    querySelectorAll(selector){
      return [...nodes.values()].filter(node=>node.dataset?.[selector.slice(6,-1)]);
    }
  };
  modal.click=(action,group='vm')=>modal.querySelector('[data-'+group+'="'+action+'"]').onclick();
  modal.submit=(label,instructions)=>{
    const form=modal.querySelector('form');
    form.elements.label.value=label;
    form.elements.instructions.value=instructions;
    form.onsubmit({preventDefault(){}});
  };
  return modal;
}

function browser(storage=new Map()){
  const modal=editor(),main=control(),steer=control();
  const scope={
    document:{createElement:tag=>{assert.equal(tag,'dialog');return modal},body:{appendChild(){}}},
    localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},
    esc:string=>string.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
    I:()=>'',notify:message=>{scope.notice=message}
  };
  const modes=vm.runInNewContext(source+'\nsetupVoiceModes()',scope);
  modes.bind(main);
  modes.bind(steer);
  return {modal,main,steer,storage,modes,scope};
}

test('the shared microphone choice persists independently of chat mode',()=>{
  const {main,steer,storage,modes}=browser();
  assert.equal(main.value,'verbatim');
  for(const name of ['cleanup','smart','agent','verbatim']){
    steer.pick(name);
    assert.equal(main.value,name);
    assert.equal(modes.selected().instructions,'');
    assert.equal(browser(storage).modes.selected().mode,name);
  }
  assert.deepEqual([...storage.keys()],[key]);
  main.pick('smart');
  assert.equal(steer.value,'smart');
});

test('custom modes can be saved, selected, edited and removed independently',()=>{
  const {main,steer,modal,storage,modes}=browser();
  steer.pick('new');
  assert.equal(steer.value,'verbatim');
  modal.submit(' Notes ',' Use bullet points. ');
  const first=main.value;
  assert.equal(steer.value,first);
  assert.equal(modal.open,false);
  assert.deepEqual({...browser(storage).modes.selected()},{mode:'custom',label:'Notes',instructions:'Use bullet points.'});
  modes.manage();
  modal.click('new');
  modal.submit('Email','Format as a short email.');
  const second=steer.value;
  assert.notEqual(second,first);
  main.pick('manage');
  modal.click(first,'use');
  assert.equal(steer.value,first);
  modes.manage();
  modal.click(first,'edit');
  assert.equal(modal.querySelector('form').elements.label.value,'Notes');
  modal.submit('Daily notes','Use numbered items.');
  assert.equal(modes.selected().instructions,'Use numbered items.');
  assert.equal(steer.value,first);
  modes.manage();
  modal.click(second,'edit');
  modal.click('delete');
  modal.click('keep');
  modal.click('back');
  assert.ok(modal.html.includes('Email'));
  modal.click(second,'edit');
  modal.click('delete');
  modal.click('confirm');
  assert.equal(steer.value,first);
  assert.ok(!main.innerHTML.includes('Email'));
  modes.manage();
  modal.click(first,'edit');
  modal.click('delete');
  modal.click('confirm');
  assert.equal(main.value,'verbatim');
  assert.equal(browser(storage).modes.selected().mode,'verbatim');
});

test('the editor validates input, escapes user values and can be dismissed without saving',()=>{
  const {main,modal,storage,modes}=browser();
  main.pick('new');
  for(const values of [[' ','Text'],['clean UP','Test'],['Name',' '],['x'.repeat(41),'Test'],['Test','x'.repeat(2001)]]){
    modal.submit(...values);
    assert.ok(modal.querySelector('[role="alert"]').textContent);
    assert.ok(modal.open);
  }
  modes.close();
  assert.equal(storage.size,0);
  main.pick('new');
  modal.submit('"><img>','</small><script>test</script>');
  assert.ok(!main.innerHTML.includes('<img>'));
  modes.manage();
  assert.ok(!modal.html.includes('<img>')&&!modal.html.includes('<script>'));
  assert.ok(modal.html.includes('&lt;script&gt;'));
});

test('invalid saved modes fall back to Verbatim and unsuccessful saves preserve the current choice',()=>{
  for(const broken of ['{',JSON.stringify({choice:'custom-2',custom:[null,{id:'custom-2',instructions:3}]})]){
    const {main,modes,storage,scope}=browser(new Map([[key,broken]]));
    assert.equal(modes.selected().mode,'verbatim');
    storage.set=()=>{throw Error('Quota')};
    main.pick('smart');
    assert.equal(main.value,'verbatim');
    assert.match(scope.notice,/browser storage/);
  }
});
