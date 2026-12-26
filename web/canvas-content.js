'use strict';

const canvasFormats={html:['HTML','.html','.html'],htm:['HTML','.html','.html'],
  mermaid:['Mermaid','.mmd','.md'],mmd:['Mermaid','.mmd','.md'],scad:['OpenSCAD','.scad','.scad'],
  openscad:['OpenSCAD','.scad','.scad'],markdown:['Markdown','.md','.md'],md:['Markdown','.md','.md'],
  svg:['SVG outline','.svg','.txt'],text:['Text','.txt','.txt'],txt:['Text','.txt','.txt'],
  javascript:['JavaScript','.js','.txt'],js:['JavaScript','.js','.txt'],typescript:['TypeScript','.ts','.txt'],
  ts:['TypeScript','.ts','.txt'],python:['Python','.py','.txt'],py:['Python','.py','.txt'],
  css:['CSS','.css','.txt'],json:['JSON','.json','.json'],sql:['SQL','.sql','.txt']};

function canvasFormat(language){
  const key=language.toLowerCase().slice(0,32);
  const info=Object.hasOwn(canvasFormats,key)?canvasFormats[key]:[key||'Code','.txt','.txt'];
  return {language:key,label:info[0],extension:info[1],fileExtension:info[2]};
}

function canvasSources(job, answer){
  const entries=[];
  const blocks=/^ {0,3}(`{3,}|~{3,})[ \t]*([a-zA-Z0-9_.+#-]{0,32})[^\r\n]*\r?\n([\s\S]*?)^ {0,3}\1[ \t]*\r?$/gm;
  for(const match of answer.matchAll(blocks)){
    if(!match[3].trim())continue;
    entries.push({...canvasFormat(match[2]),id:'block-'+entries.length,text:match[3]});
    if(entries.length>=12)break;
  }
  if(typeof job.output==='string'&&/\.(html?|mmd|scad|md|svg|txt|json|py|js|css|sql)$/i.test(job.output)){
    const ext=job.output.split('.').at(-1);
    entries.unshift({...canvasFormat(ext),id:'file',name:job.output});
  }
  if(answer)entries.push({...canvasFormat('md'),id:'answer',label:'Full answer',text:answer});
  return entries;
}

function canvasFileSource(source,value){
  // Diagram exports carry their editable source alongside the generated page.
  const match=source.extension==='.html'&&/<pre><code id="source">([\s\S]*?)<\/code><\/pre>/.exec(value);
  if(!match)return {...source,text:value};
  const entities={'&amp;':'&','&lt;':'<','&gt;':'>'};
  return {...source,...canvasFormat('mermaid'),text:match[1].replace(/&(?:amp|lt|gt);/g,m=>entities[m])};
}

function canvasReadableHTML(host, text){
  // Keep the source inert. Build a new tree with text and structural elements only.
  const input=document.createElement('template');input.innerHTML=text;
  const permitted=new Set('article aside blockquote br caption code dd details div dl dt em figure figcaption footer h1 h2 h3 h4 h5 h6 header hr kbd li main mark ol p pre s section small span strong sub summary sup table tbody td th thead tr ul'.split(' '));
  const ignored=new Set('audio base embed frame iframe img input link meta noscript object script source style svg template video'.split(' '));
  const css=['color','background-color','border-color','border-style','border-width','border-radius','font-size','font-weight','font-style','text-align','text-decoration','padding','margin','gap'];
  let remaining=1500;
  function copy(node,parent,depth){
    if(--remaining<0||depth>40)return;
    if(node.nodeType===3){parent.appendChild(document.createTextNode(node.textContent));return;}
    if(node.nodeType!==1||ignored.has(node.localName))return;
    let next=parent;
    if(permitted.has(node.localName)){
      next=document.createElement(node.localName);
      if(node.localName==='details'&&node.hasAttribute('open'))next.open=true;
      for(const name of css){
        const value=node.style?.getPropertyValue(name);
        if(value&&value.length<=80&&/^[\w\s.,%#()\-]+$/.test(value)&&!/\b(?:url|var|calc)\s*\(/i.test(value))
          next.style.setProperty(name,value);
      }
      parent.appendChild(next);
    }
    for(const child of node.childNodes)copy(child,next,depth+1);
  }
  for(const child of input.content.childNodes)copy(child,host,0);
}

function paintCanvasPreview(host, source, text){
  host.replaceChildren();
  if(source.extension==='.html')return canvasReadableHTML(host,text);
  if(source.extension==='.md'){
    host.innerHTML=formatMessage(text);
    return;
  }
  if(source.extension==='.mmd'||source.extension==='.svg'){
    try{
      const svg=source.extension==='.mmd'?diagramSvg('<pre><code id="source">'+esc(text)+'</code></pre>'):safeOutline(text);
      const image=document.createElement('img');image.alt=source.label+' preview';
      image.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
      host.appendChild(image);return;
    }catch{
      const note=document.createElement('p');note.className='small';
      note.textContent='Preview is unavailable for this diagram. The source is still editable.';
      host.appendChild(note);
    }
  }
  const code=document.createElement('pre');code.textContent=text;host.appendChild(code);
}
