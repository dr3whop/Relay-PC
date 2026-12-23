"use strict";

// Both HTML inputs must come from Relay's escaped templates. Keep the last
// template string, not live outerHTML. Loading a thumbnail, opening details
// and selecting a desktop point can all change a message after rendering.
const mountMessages=(()=>{
  // Cache only for the lifetime of the mounted section, not the shared page.
  const lists=new WeakMap();
  return function mountMessages(page,rows,tail=''){
    const doc=page.ownerDocument,previous=page.childNodes.length===1&&lists.get(page.firstChild);
    const section=previous?page.firstChild:doc.createElement('section');
    if(!previous)section.className='messages wrapbox';
    const items=new Map();
    let template;
    function parse(html){
      template??=doc.createElement('template');
      template.innerHTML=html.trim();
      return Array.from(template.content.childNodes);
    }
    // Prepare changes before touching the connected tree. A malformed row
    // must not leave the old thread half replaced or reuse a different key.
    for(const {id,html} of rows){
      if(typeof id!=='string'||!id||items.has(id))throw Error('Expected unique message IDs.');
      const prior=previous&&previous.items.get(id);
      if(prior&&prior.html===html&&prior.node.parentNode===section){
        items.set(id,prior);
      }else{
        const nodes=parse(html);
        if(nodes.length!==1||!nodes[0].classList?.contains('message'))throw Error('Expected one message element.');
        items.set(id,{html,node:nodes[0]});
      }
    }
    const controls=previous&&previous.tail===tail&&previous.controls.every(node=>node.parentNode===section)
      ?previous.controls:tail?parse(tail):[];
    const ordered=[...items.values()].map(item=>item.node).concat(controls);
    // Removing obsolete nodes first prevents a replacement or deletion near
    // the top from detaching every unchanged (and possibly focused) sibling.
    const keep=new Set(ordered);
    for(const node of Array.from(section.childNodes))if(!keep.has(node))node.remove();
    let cursor=section.firstChild;
    for(const node of ordered){
      if(node===cursor)cursor=node.nextSibling;
      else if(section.moveBefore&&node.parentNode===section)section.moveBefore(node,cursor);
      else section.insertBefore(node,cursor);
    }
    lists.set(section,{items,tail,controls});
    if(!previous)page.replaceChildren(section);
    return section;
  };
})();
