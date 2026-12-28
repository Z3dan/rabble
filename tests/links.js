// A link in an answer or a note is http, https or mailto. Anything else stays text, and a script that got in anyway does not run
const {chromium}=require('playwright'),fs=require('fs');(async()=>{const b=await chromium.launch(),p=await b.newPage({viewport:{width:1400,height:800}});p.setDefaultTimeout(8000);const errs=[];p.on('pageerror',e=>errs.push(e.message));let bad=0;const ok=(l,c,x='')=>{if(!c)bad++;console.log(c?'ok ':'BAD',l,x)};
const R=process.env.ROOM,odd=['javascript:document.title="RAN"','JavaScript:alert(1)','vscode://file/etc/passwd','file:///etc/passwd','data:text/html,x','//evil.example','https:evil'];
const text=[...odd.flatMap((u,i)=>['[odd'+i+']('+u+')','','- [odd'+i+']('+u+')','','# [odd'+i+']('+u+')','','**[odd'+i+']('+u+')**','']),'See [one](https://example.com/a?b=1), [two](http://example.com) and [three](mailto:sam@example.com).','','[four](HTTPS://example.com/four)'].join('\n');
const post=(path,d)=>p.evaluate(([path,d])=>fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}).then(r=>r.json()),[path,d]);
const hrefs=s=>p.locator(s+' a').evaluateAll(l=>l.map(a=>a.getAttribute('href')).join(' ')),good='https://example.com/a?b=1 http://example.com mailto:sam@example.com HTTPS://example.com/four';
await p.goto('http://localhost:'+process.env.PORT+'/');await p.waitForSelector('#done article');
await p.evaluate(t=>document.querySelector('#done').append(msg({who:'Claude',kind:'message',text:t,at:1,steps:[['read',t.split('\n')[0]]]})),text);
const A='#done article:last-child',got=await hrefs(A);ok('an answer: only the four good links',got==good,got);ok('the others stay as written',(await p.textContent(A)).includes('[odd2](vscode://file/etc/passwd)'));
await post('note',{chat:'first',name:'links.md',text,base:null});await p.click('#notesBtn');await p.click('.nrow button');await p.waitForSelector('#nbody .body');const note=await hrefs('#nbody');ok('a note: the same',note==good,note);
// The second wall: put such a link in the page by hand and click it
await p.evaluate(()=>{const a=document.createElement('a');a.href='javascript:document.title="RAN"';a.textContent='go';a.id='bad';document.body.prepend(a);const i=document.createElement('img');i.src='x:';i.setAttribute('onerror','document.title="RAN"');document.body.append(i);document.querySelector('#bad').click()});await p.waitForTimeout(400);
ok('no script but the page\'s own runs',await p.title()!='RAN',await p.title());
ok('errors',!errs.length,errs.join());await b.close();process.exit(bad?1:0)})().catch(e=>{console.log('FAILED',e.message);process.exit(1)})
