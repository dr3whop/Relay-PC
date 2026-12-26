const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','message-list.js'),'utf8');
const mount=vm.runInNewContext(source+'\nmountMessages');
const row=(id,text=id)=>({id,html:'<div class="message">'+text+'</div>'});

// Tiny DOM model for this helper's node operations. Detaching a subtree
// clears its focus and selection, just as a full chat replacement would.
function fixture(atomic=true){
  const doc={activeElement:null,selection:null,parses:0,writes:0};
  class Element{
    constructor(tag){
      this.tag=tag;this.ownerDocument=doc;this.parentNode=null;this.childNodes=[];
      this.scrollTop=0;this.detachments=0;this.className='';
      this.classList={contains:name=>this.className.split(' ').includes(name)};
      if(!atomic)this.moveBefore=undefined;
    }
    get firstChild(){return this.childNodes[0]||null}
    get nextSibling(){
      const siblings=this.parentNode.childNodes;
      return siblings[siblings.indexOf(this)+1]||null;
    }
    get connected(){return this.tag==='page'||!!this.parentNode?.connected}
    contains(node){return node===this||this.childNodes.some(n=>n.contains(node))}
    remove(){
      if(!this.parentNode)return;
      if(this.connected){
        this.detachments++;doc.writes++;
        if(this.contains(doc.activeElement))doc.activeElement=null;
        if(this.contains(doc.selection?.node))doc.selection=null;
      }
      this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this),1);
      this.parentNode=null;
    }
    insertBefore(node,cursor){
      assert.ok(!cursor||cursor.parentNode===this);
      node.remove();
      this.childNodes.splice(cursor?this.childNodes.indexOf(cursor):this.childNodes.length,0,node);
      node.parentNode=this;
      if(this.connected)doc.writes++;
    }
    moveBefore(node,cursor){
      assert.equal(node.parentNode,this);
      this.childNodes.splice(this.childNodes.indexOf(node),1);node.parentNode=null;
      this.insertBefore(node,cursor);
    }
    replaceChildren(...nodes){
      for(const node of this.childNodes.slice())node.remove();
      for(const node of nodes)this.insertBefore(node,null);
      this.scrollTop=0;
    }
    focus(){doc.activeElement=this}
  }
  doc.createElement=tag=>{
    if(tag!=='template')return new Element(tag);
    return {content:new Element('fragment'),set innerHTML(html){
      doc.parses++;
      const nodes=Array.from(html.matchAll(/<(div|button)(?: class="([^"]+)")?>(.*?)<\/\1>/g),m=>{
        const node=new Element(m[1]);node.className=m[2]||'';node.text=m[3];return node;
      });
      this.content.replaceChildren(...nodes);
    }};
  };
  const page=doc.createElement('page');
  const render=(rows,tail)=>mount(page,rows,tail);
  return {doc,page,render};
}

test('streaming one response preserves prior selection, focus, details, scroll and loaded image nodes',()=>{
  const {page,render,doc}=fixture();
  const section=render([row('earlier'),row('running')]);
  assert.equal(section.className,'messages wrapbox');
  assert.equal(section,page.firstChild);
  const first=section.firstChild;
  const image=doc.createElement('img'),details=doc.createElement('details'),link=doc.createElement('button');
  image.src='decoded thumbnail';details.open=true;details.scrollTop=46;
  first.replaceChildren(image,details,link);link.focus();
  const selection={node:details,start:2,end:11};doc.selection=selection;page.scrollTop=315;
  for(let i=1;i<=40;i++){
    assert.equal(render([row('earlier'),row('running','Token '+i)]),section);
    assert.equal(section.firstChild,first);
    assert.equal(section.childNodes[1].text,'Token '+i);
  }
  assert.equal(first.detachments,0);assert.equal(first.firstChild,image);
  assert.equal(doc.activeElement,link);assert.equal(doc.selection,selection);
  assert.equal(page.scrollTop,315);assert.equal(details.scrollTop,46);assert.ok(details.open);
  assert.equal(doc.parses,42);
});

test('unchanged markup leaves runtime preview and progress mutations untouched with no DOM writes',()=>{
  const {render,doc}=fixture();
  const rows=[row('one'),row('two')],tail='<button>Delete chat</button>';
  const section=render(rows,tail),{parses,writes}=doc;
  section.childNodes[1].text='A later streamed token';
  section.childNodes[2].focus();
  render(structuredClone(rows),tail);
  assert.equal(doc.parses,parses);assert.equal(doc.writes,writes);
  assert.equal(section.childNodes[1].text,'A later streamed token');
  assert.equal(doc.activeElement,section.childNodes[2]);
});

test('prepend, delete, replace and append do not detach surviving siblings on older DOM implementations',()=>{
  const {render,doc}=fixture(false);
  const section=render([row('one'),row('two'),row('three')]);
  const [old,discard,keep]=section.childNodes;
  keep.focus();doc.selection={node:keep};
  render([row('zero'),row('one','new content'),row('three'),row('four')]);
  assert.deepEqual(section.childNodes.map(n=>n.text),['zero','new content','three','four']);
  assert.equal(old.detachments,1);assert.equal(discard.detachments,1);
  assert.equal(keep.detachments,0);assert.equal(doc.activeElement,keep);assert.equal(doc.selection.node,keep);
  render([row('three')]);
  assert.equal(section.firstChild,keep);assert.equal(keep.detachments,0);
});

test('multiple tail controls update independently and disappear when no longer applicable',()=>{
  const {render}=fixture();
  const tail='<button>Stop</button><button>Revoke</button>';
  const section=render([row('task')],tail),[task,stop,revoke]=section.childNodes;
  render([row('task'),row('later')],tail);
  assert.equal(section.childNodes[2],stop);assert.equal(section.childNodes[3],revoke);
  render([row('task')],'<button>Delete</button>');
  assert.equal(section.firstChild,task);assert.equal(section.childNodes[1].text,'Delete');
  assert.equal(stop.parentNode,null);assert.equal(revoke.parentNode,null);
  render([]);assert.equal(section.childNodes.length,0);
});

test('navigation and a new page cannot reuse detached or unrelated message state',()=>{
  const {render,page,doc}=fixture(),rows=[row('same-id')];
  const first=render(rows);
  first.firstChild.text='private view state';
  const other=mount(doc.createElement('page'),rows);
  assert.equal(other.firstChild.text,'same-id');
  page.replaceChildren(doc.createElement('home'));
  const next=render(rows);assert.notEqual(first,next);
  assert.equal(next.firstChild.text,'same-id');
  const removed=next.firstChild;removed.remove();
  render(rows);assert.notEqual(next.firstChild,removed);
});

test('reordering uses stable IDs rather than equal markup and preserves focus when moveBefore is available',()=>{
  for(const atomic of [false,true]){
    const {render,doc}=fixture(atomic),rows=[row('__proto__','same'),row('two','same')];
    const section=render(rows),[a,b]=section.childNodes;
    b.focus();render(rows.reverse());
    assert.equal(section.firstChild,b);assert.equal(section.childNodes[1],a);
    if(atomic)assert.equal(doc.activeElement,b);
  }
});

test('invalid keys or multiple roots fail before mutating an existing thread',()=>{
  const {render,doc}=fixture();
  const section=render([row('ok')]),message=section.firstChild;
  message.focus();
  for(const bad of [[row('')],[row('ok','changed'),row('ok')],[{id:'bad',html:'<button>Button</button>'}],
    [{id:'bad',html:row('a').html+row('b').html}]]){
    assert.throws(()=>render(bad),/Expected/);
    assert.equal(section.firstChild,message);assert.equal(doc.activeElement,message);
    assert.equal(message.detachments,0);
  }
});
