const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const vm=require('node:vm');
const source=readFileSync(join(__dirname, '..', 'web','formatted.js'),'utf8');
const format=vm.runInNewContext(source+'\nformatMessage');
const app=readFileSync(join(__dirname, '..', 'web','app.js'),'utf8');
const stream=vm.runInNewContext(source+'\n'+
  app.slice(app.indexOf('function rich('),app.indexOf('function desktopStep('))+'\nstreamingAnswer');

// Only examine actual tags. A code example can legitimately contain the
// words "button", "script" or an entire URL as visible text.
function safeMarkup(html){
  const stack=[];
  for(const [tag] of html.matchAll(/<[^>]*>/g)){
    if(tag.startsWith('</')){
      assert.equal(tag,'</'+stack.pop()+'>');
      continue;
    }
    if(tag==='<hr>')continue;
    if(tag==='<button type="button" data-do="copyCode" aria-label="Copy code">'){
      stack.push('button');continue;
    }
    const match=/^<(div|p|h[2-6]|ul|ol|li|strong|code|pre|blockquote|span|table|thead|tbody|tr|th|td)((?: (?:class="(?:formatted(?: fm-plain)?|fm-(?:math|label|block|table|right|center|toolbar|callout))"|role="region"|aria-label="(?:Code|Math notation|Table)"|tabindex="0"|scope="col"|value="[0-9]{1,9}"))*)>$/.exec(tag);
    assert.ok(match,tag);
    stack.push(match[1]);
  }
  assert.equal(stack.length,0);
}

test('headings, paragraphs, quotes and ordered or bulleted lists keep their structure',()=>{
  const html=format('# Title\r\n\r\nFirst\nsecond\n## Section\n- One\n* Two\n3. Count\n8) Jump\n> A **quote**\n> Line two');
  assert.match(html,/<h2>Title<\/h2><p>First\nsecond<\/p><h3>Section<\/h3>/);
  assert.match(html,/<ul><li>One<\/li><li>Two<\/li><\/ul>/);
  assert.match(html,/<ol><li value="3">Count<\/li><li value="8">Jump<\/li><\/ol>/);
  assert.match(html,/<blockquote>A <strong>quote<\/strong>\nLine two<\/blockquote>/);
  safeMarkup(html);
});

test('inline code stays literal inside emphasis and unmatched punctuation survives',()=>{
  const html=format('**Read `x < y && z`** then `**plain**`\nA **partial and `open\n2**3 + 4**2 = 24');
  assert.match(html,/<strong>Read <code>x &lt; y &amp;&amp; z<\/code><\/strong>/);
  assert.match(html,/<code>\*\*plain\*\*<\/code>/);
  assert.ok(html.includes('A **partial and `open'));
  assert.ok(html.includes('2**3 + 4**2 = 24'));
  safeMarkup(html);
});

test('stream previews render emphasis, lists, open fences and emerging tables using safe markup',()=>{
  for(const [input,expected] of [
    ['**Title',/<strong>Title<\/strong>/],
    ['**Title*',/<strong>Title<\/strong>/],
    ['**Title**\n\n- First\n- Second',/<ul><li>First<\/li><li>Second<\/li><\/ul>/],
    ['Intro **',/<p>Intro<\/p>/],
    ['```html\n  <img onerror=run()>',/<code>  &lt;img onerror=run\(\)&gt;<\/code>/],
    ['| Part | Count |\n| --- | --- |\n| A | 2 |',/<td>A<\/td><td>2<\/td>/],
    ['| Part | Count |\n| --- | --- |\n| A | 2 |\n| B',/<td>A<\/td><td>2<\/td>/]
  ]){
    const output=stream(input);
    assert.match(output,expected);
    safeMarkup(output);
  }
  assert.doesNotMatch(stream('| Part | Count |\n| ---'),/Part|---/);
  assert.equal(stream(''), '');
});

test('fences keep raw indentation and embedded short fences while escaping arbitrary language labels',()=>{
  const html=format('````html"><img src=x>\n  <script>\n```\n**literal**\n````\n~~~text\n  <a>\n~~~');
  assert.ok(html.includes('html&quot;&gt;&lt;img src=x&gt;'));
  assert.ok(html.includes('<code>  &lt;script&gt;\n```\n**literal**</code>'));
  assert.ok(html.includes('<code>  &lt;a&gt;</code>'));
  assert.ok(format('```js\n  <tag>').includes('<code>```js\n  &lt;tag&gt;</code>'));
  safeMarkup(html);
});

test('tables preserve pipes in code and cells, label columns and permit keyboard scrolling',()=>{
  const html=format('|Part|Count|Value|\n|:---|:---:|---:|\n|A \\| B|**2**|`a | b`|\n|C|3|<b>|\nLater');
  assert.ok(html.includes('role="region" aria-label="Table" tabindex="0"'));
  assert.ok(html.includes('<th scope="col" class="fm-center">Count</th>'));
  assert.ok(html.includes('<td>A | B</td><td class="fm-center"><strong>2</strong></td>'));
  assert.ok(html.includes('<td class="fm-right"><code>a | b</code></td>'));
  assert.ok(html.includes('<td class="fm-right">&lt;b&gt;</td>'));
  assert.ok(html.includes('</table></div><p>Later</p>'));
  assert.match(format('A | B\n--- | ---\n1 | 2'),/<table>/);
  for(const input of ['A | B\n--- | ---\n1 | 2 | 3','x | y\n- | -\n1 | 2','A | B\n--- | ---']){
    assert.ok(format(input).includes(input));
  }
  safeMarkup(html);
});

test('equations remain escaped local notation and prices are unchanged',()=>{
  const html=format('Cost $13 or $47. Solve \\(a < b\\) and $x$.\n$$\nx**2 = \\href{url}{<a>}\n$$\n\\[\n\\frac{1}{2}\n\\]');
  assert.ok(html.includes('Cost $13 or $47.'));
  assert.ok(html.includes('<span class="fm-math">\\(a &lt; b\\)</span>'));
  assert.ok(html.includes('<span class="fm-math">$x$</span>'));
  assert.ok(html.includes('$$\nx**2 = \\href{url}{&lt;a&gt;}\n$$'));
  assert.ok(html.includes('\\[\n\\frac{1}{2}\n\\]'));
  safeMarkup(html);
});

test('untrusted markup, links, network references and action controls never become HTML',()=>{
  const payload='</p><button data-do="approve">Click</button><img src="//outside"><svg onload=run()>';
  const links='[Open](javascript:alert(1)) ![image](https://example.test) file:///C:/Example';
  const html=format([payload,'# '+payload,'- '+payload,'> '+payload,'**'+payload+'**',
    'A | B','--- | ---','x | '+payload,links,'&lt;script&gt;'].join('\n'));
  assert.ok(html.includes('&lt;button data-do=&quot;approve&quot;&gt;'));
  assert.ok(html.includes('&amp;lt;script&amp;gt;'));
  assert.ok(html.includes(links));
  safeMarkup(html);
});

test('oversize documents and dense markup fall back to complete escaped text',()=>{
  const dense=['a'.repeat(100001),'body\n'.repeat(2000),'**item** '.repeat(3100),
    ['a|b|c|d|e|f|g|h|i|j','---|'.repeat(10),...Array(200).fill('1|2|3|4|5|6|7|8|9|0')].join('\n')];
  for(const input of dense){
    const html=format(input+'\n<end>');
    assert.equal(html,'<div class="formatted fm-plain">'+input+'\n&lt;end&gt;</div>');
  }
});

test('hostile unmatched notation and long delimiter runs do not stall the renderer',()=>{
  const render=new vm.Script(source+'\nformatMessage(input)');
  for(const input of ['\\('.repeat(46000),'`'.repeat(88000)+'\u2028x',
    'A|B\n---|---\n'+String.raw`x\|`.repeat(29000)+'|end','*'.repeat(95000)]){
    const output=render.runInNewContext({input},{timeout:3000});
    assert.ok(output.includes('formatted'));
    safeMarkup(output);
  }
});

test('thematic breaks, callouts and copy controls stay outside literal code',()=>{
  const html=format('Before\n---\n> [!WARNING]\n> Keep <tags> literal.\n\x60\x60\x60js\n  ---\n\x60\x60\x60');
  assert.match(html,/<p>Before<\/p><hr><blockquote class="fm-callout"><strong>WARNING<\/strong>/);
  assert.ok(html.includes('Keep &lt;tags&gt; literal.'));
  assert.ok(html.includes('<button type="button" data-do="copyCode" aria-label="Copy code">Copy</button>'));
  assert.ok(html.includes('<code>  ---</code>'));
  safeMarkup(html);
});
