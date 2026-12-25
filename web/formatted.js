"use strict";

// Local presentation only. The original string remains the copy/edit source.
// Generated text is escaped at the last step and never used as HTML attributes,
// URLs, tool identifiers, template names or evidence of a verified result.
function formatMessage(value){
  const text=String(value??'').replace(/\r\n?/g,'\n');
  const entities={'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'};
  const escape=s=>s.replace(/[&<>"']/g,c=>entities[c]);
  const plain=()=>'<div class="formatted fm-plain">'+escape(text)+'</div>';
  if(text.length>100000)return plain();
  const lines=text.split('\n');
  if(lines.length>2000)return plain();

  // Each paired span consumes its interior. Remember missing closing delimiters
  // to avoid scanning the rest of a long line for every unmatched opener.
  let spans=0,cells=0;
  function inline(s){
    if(spans>3000)return escape(s);
    const out=[],missing=new Set();
    let from=0,strong=-1;
    for(let i=0;i<s.length;i++){
      if(spans>3000)return escape(s);
      if(s.startsWith('**',i)){
        if(strong>=0&&!/\s/.test(s[i-1])){
          out.push(escape(s.slice(from,i)),'</strong>');
          out[strong]='<strong>';strong=-1;spans++;
        }else if(strong<0&&i+2<s.length&&!/[\s*]/.test(s[i+2])&&(!i||!/\w/.test(s[i-1]))){
          out.push(escape(s.slice(from,i)));
          strong=out.push('**')-1; // Remains literal unless the pair closes.
        }else{ i++;continue }
        from=i+2;i++;continue;
      }
      const code=s[i]==='`';
      const close=code?'`':s.startsWith('\\(',i)?'\\)':s.startsWith('\\[',i)?'\\]':
        s.startsWith('$$',i)?'$$':s[i]==='$'&&/[a-zA-Z\\]/.test(s[i+1]||'')?'$':'';
      if(!close||missing.has(close))continue;
      const start=i+close.length,end=s.indexOf(close,start);
      if(end<0){missing.add(close);continue}
      if(end===start)continue;
      if(close==='$'&&/\s/.test(s[end-1]))continue;
      out.push(escape(s.slice(from,i)));
      from=end+close.length;
      out.push(code?'<code>'+escape(s.slice(start,end))+'</code>':
        '<span class="fm-math">'+escape(s.slice(i,from))+'</span>');
      i=from-1;spans++;
    }
    out.push(escape(s.slice(from)));
    return out.join('');
  }

  // Pipes inside code or escaped by a backslash belong to the cell.
  function row(line){
    if(!line.includes('|'))return null;
    const result=[];
    let cell=[],code=false;
    for(const ch of line.trim()){
      if(ch==='`')code=!code;
      if(!code&&ch==='|'){
        if(cell.at(-1)==='\\')cell[cell.length-1]='|';
        else{
          result.push(cell.join('').trim());cell=[];
          if(result.length>21)return null;
        }
      }else cell.push(ch);
    }
    result.push(cell.join('').trim());
    if(result[0]==='')result.shift();
    if(result.at(-1)==='')result.pop();
    return !code&&result.length>=2&&result.length<=20?result:null;
  }
  function table(start){
    const divider=row(lines[start+1]);
    if(!divider||!divider.every(v=>/^:?-{3,}:?$/.test(v)))return null;
    const head=row(lines[start]);
    if(head?.length!==divider.length)return null;
    const rows=[];
    let end=start+2;
    while(end<lines.length&&rows.length<200){
      const next=row(lines[end]);
      if(next?.length!==head.length)break;
      rows.push(next);end++;
    }
    if(!rows.length)return null;
    cells+=(rows.length+1)*head.length;
    const alignment=divider.map(v=>v.endsWith(':')?v.startsWith(':')?' class="fm-center"':' class="fm-right"':'');
    const render=(values,header)=>'<tr>'+values.map((v,i)=>
      (header?'<th scope="col"':'<td')+alignment[i]+'>'+inline(v)+(header?'</th>':'</td>')).join('')+'</tr>';
    return {end,html:'<div class="fm-table" role="region" aria-label="Table" tabindex="0">'+
      '<table><thead>'+render(head,true)+'</thead><tbody>'+
      rows.map(r=>render(r,false)).join('')+'</tbody></table></div>'};
  }

  const blocks=[],paragraph=[];
  const bullet=/^ {0,3}(?:[-+*]|([0-9]{1,9})[.)])[ \t]+(\S.*)$/;
  const quote=/^ {0,3}>[ \t]?(.*)$/;
  function flush(){
    if(paragraph.length){
      blocks.push('<p>'+paragraph.join('\n')+'</p>');
      paragraph.length=0;
    }
  }
  for(let i=0;i<lines.length;){
    if(spans>3000||cells>2000)return plain();
    const line=lines[i],trimmed=line.trim();
    if(!trimmed){flush();i++;continue}
    const fence=/^ {0,3}(`{3,}|~{3,})/.exec(line);
    const math=trimmed==='$$'?'$$':trimmed==='\\['?'\\]':'';
    if(fence||math){
      flush();
      const start=i++;
      for(;i<lines.length;i++){
        const marker=lines[i].trim();
        if(math?marker===math:marker.length>=fence[1].length&&
            (fence[1][0]==='`'?/^`+$/:/^~+$/).test(marker))break;
      }
      const complete=i<lines.length;
      const label=complete&&fence?line.slice(fence[0].length).trim():'';
      const body=math||!complete?lines.slice(start,i+1).join('\n'):lines.slice(start+1,i).join('\n');
      const toolbar=complete&&fence?'<div class="fm-toolbar"><span class="fm-label">'+escape(label||'Code')+
        '</span><button type="button" data-do="copyCode" aria-label="Copy code">Copy</button></div>':'';
      blocks.push('<div class="fm-block">'+toolbar+
        '<pre tabindex="0" aria-label="'+(math?'Math notation':'Code')+'">'+
        (math?'<span class="fm-math">'+escape(body)+'</span>':'<code>'+escape(body)+'</code>')+'</pre></div>');
      i++;continue;
    }
    if(/^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(line)){
      flush();blocks.push('<hr>');i++;continue;
    }
    const title=/^ {0,3}(#{1,6})[ \t]+(\S.*)$/.exec(line);
    if(title){
      flush();
      const tag='h'+Math.min(6,title[1].length+1);
      blocks.push('<'+tag+'>'+inline(title[2])+'</'+tag+'>');
      i++;continue;
    }
    if(quote.test(line)){
      flush();
      const parts=[];
      while(i<lines.length&&quote.test(lines[i]))parts.push(inline(lines[i++].replace(quote,'$1')));
      const callout=/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]$/.exec(parts[0]);
      blocks.push(callout?'<blockquote class="fm-callout"><strong>'+callout[1]+'</strong>'+
        '<p>'+parts.slice(1).join('\n')+'</p></blockquote>':'<blockquote>'+parts.join('\n')+'</blockquote>');
      continue;
    }
    // An incomplete table divider such as "- | -" stays readable as text.
    const first=line.includes('|')&&/^[ \t|:-]+$/.test(line)?null:bullet.exec(line);
    if(first){
      flush();
      const ordered=first[1]!==undefined,tag=ordered?'ol':'ul',items=[];
      while(i<lines.length){
        const item=bullet.exec(lines[i]);
        if(!item||(item[1]!==undefined)!==ordered)break;
        const number=ordered?' value="'+Number(item[1])+'"':'';
        items.push('<li'+number+'>'+inline(item[2])+'</li>');
        i++;
      }
      blocks.push('<'+tag+'>'+items.join('')+'</'+tag+'>');
      continue;
    }
    if(i+2<lines.length&&line.includes('|')){
      const grid=table(i);
      if(grid){flush();blocks.push(grid.html);i=grid.end;continue}
    }
    paragraph.push(inline(line));i++;
  }
  if(spans>3000||cells>2000)return plain();
  flush();
  return '<div class="formatted">'+blocks.join('')+'</div>';
}
