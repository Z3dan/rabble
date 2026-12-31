// The page when the room is slow, an answer gets lost or two cross, and by keyboard and screen reader
const {chromium}=require('playwright'),fs=require('fs'),{spawn,spawnSync}=require('child_process');(async()=>{const U='http://localhost:'+process.env.PORT+'/',R=process.env.ROOM,b=await chromium.launch();const errs=[];let bad=0;
const ok=(l,c,x='')=>{if(!c)bad++;console.log(c?'ok ':'BAD',l,x)},W=ms=>new Promise(f=>setTimeout(f,ms)),until=async(f,ms=8000)=>{for(const t=Date.now();Date.now()-t<ms;await W(50))if(await f())return true;return false};
const open=async(path='',size={width:1900,height:900},before)=>{const x=await b.newContext({viewport:size}),p=await x.newPage();p.setDefaultTimeout(12000);p.on('pageerror',e=>errs.push(e.message));if(before)await before(p);await p.goto(U+path);return p};
const state=async(c='first')=>(await fetch(U+'state?chat='+c)).json(),post=async(path,d)=>(await fetch(U+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)})).json(),idle=c=>until(async()=>Object.values((await state(c)).agents).every(a=>a.state=='idle'),20000);
const text=p=>p.inputValue('#text'),files=p=>p.locator('#add .file').count(),file={name:'plan.txt',mimeType:'text/plain',buffer:Buffer.from('made up')},count=async(c,t)=>(await state(c)).messages.filter(m=>m.text.includes(t)).length;
const ready=p=>p.waitForSelector('#done article');

// 1. What you type and add before the first answer of the room stays
{let go;const held=new Promise(f=>go=f),p=await open('',undefined,p=>p.route('**/state*',async r=>{await held;await r.continue()}));
await p.fill('#text','@claude typed early');await p.setInputFiles('#pick',file);await until(async()=>await files(p)==1);go();await ready(p);await W(300);
ok('text typed before the first answer stays',await text(p)=='@claude typed early',await text(p));ok('and the file',await files(p)==1);await p.context().close()}
{let go;const held=new Promise(f=>go=f),p=await open('',undefined,async p=>{await p.addInitScript(()=>{const read=FileReader.prototype.readAsDataURL;FileReader.prototype.readAsDataURL=function(f){setTimeout(()=>read.call(this,f),1500)}});await p.route('**/state*',async r=>{await held;await r.continue()})});
await p.setInputFiles('#pick',file);go();await ready(p);await W(2000);ok('a file still being read then is added too',await files(p)==1);
await p.setInputFiles('#pick',file);await p.click('#new');await W(2000);ok('but not to another chat',await files(p)==0);await p.setInputFiles('#pick',file);await p.click('#chats [data-id="first"]');await W(300);await p.click('#new');await W(2000);ok('but still when you come back in time',await files(p)==1);await p.context().close()}

// 2. Another chat opens slowly: nothing of the old one is left to press
const A=(await post('send',{chat:'',text:'@claude HEAVY one',to:['Claude']})).chat;await idle(A);
fs.mkdirSync(R+'/notes/'+A,{recursive:true});fs.writeFileSync(R+'/notes/'+A+'/list.md','- [ ] first job\n');
{const p=await open('#'+A);await p.waitForSelector('#heavy button');await p.click('#notesBtn');await p.click('.nrow button');await p.waitForSelector('#nbody .tick input');
await p.route('**/state?chat=first*',r=>r.abort());const at=(await state()).messages.length;await p.click('#chats [data-id="first"]');await W(300);
const fresh=p.locator('#heavy button:has-text("Start fresh")');if(await fresh.count()){await fresh.click({timeout:2000}).catch(()=>{});await W(500)}
ok('Start fresh of one chat never works on another',(await state()).messages.length==at&&!await p.locator('#heavy button').count(),(await state()).messages.slice(at).map(m=>m.text).join(' | '));
ok('no note of the old chat stays open',!await p.locator('#nbody .tick').count());ok('nor does it say that there are none',!/No notes/.test(await p.textContent('#nbody')));ok('the notes can still be closed',await p.locator('[aria-label="Close notes"]').count()==1);
await p.unroute('**/state?chat=first*');await p.waitForSelector('#nbody .empty');ok('then the new chat shows its own',/No notes in this chat yet/.test(await p.textContent('#nbody')));await p.context().close()}
{fs.writeFileSync(R+'/home/slow','');const two=(await post('send',{chat:'',text:'@claude busy',to:['Claude']})).chat;await post('send',{chat:A,text:'@claude busy too',to:['Claude']});const p=await open('#'+A);await p.waitForSelector('#stopAll:visible');
await p.route('**/state?chat='+two+'*',r=>r.abort());await p.click('#chats [data-id="'+two+'"]');await W(300);if(await p.isVisible('#stopAll')){await p.click('#stopAll');await W(800)}
ok('Stop all of one chat never stops another',Object.values((await state(two)).agents).some(a=>a.state!='idle')&&!await p.isVisible('#stopAll'));fs.unlinkSync(R+'/home/slow');for(const c of[A,two])await post('stop',{chat:c,all:true});await idle(A);await idle(two);await p.context().close()}

// 3. The room has the message, only its answer got lost
{const p=await open('#first');await ready(p);await p.fill('#text','@claude lost answer');await p.route('**/send',async r=>{await r.fetch();await r.abort()});await p.keyboard.press('Enter');await until(async()=>await count('first','lost answer')==1);await until(async()=>await p.textContent('#error'));const said=await p.textContent('#error');
ok('a lost answer is not called "Not sent"',!/^Not sent/.test(said)&&/before you send it again/.test(said),said);ok('the text is still there',await text(p)=='@claude lost answer');
await p.route('**/state*',r=>r.abort());await p.waitForSelector('text=No connection to the room');await p.unroute('**/state*');await until(async()=>!/No connection/.test(await p.textContent('#error')));ok('and it says so again once reconnected',/before you send it again/.test(await p.textContent('#error')),await p.textContent('#error'));
await p.unroute('**/send');await p.fill('#text','@claude next one');await p.keyboard.press('Enter');await until(async()=>!await text(p).then(t=>/next/.test(t)));ok('until the next message is sent',!await p.textContent('#error'));await idle('first');await p.context().close()}
{const p=await open('#first');await ready(p);const blip=async()=>{await p.route('**/state*',r=>r.abort());await p.waitForSelector('text=No connection to the room');await p.unroute('**/state*');await until(async()=>!/No connection/.test(await p.textContent('#error')))},said=()=>p.textContent('#error');
let go;const held=new Promise(f=>go=f);await p.route('**/send',async r=>{await r.fetch();await held;await r.abort()});await p.fill('#text','@claude lost while away');await p.keyboard.press('Enter');await until(async()=>await count('first','lost while away')==1);await p.click('#chats [data-id="'+A+'"]');await ready(p);go();await until(said);
ok('lost while you are in another chat: says which',/another chat/.test(await said())&&!/still here/.test(await said()),await said());await blip();ok('and does not come back there',!await said(),await said());
await p.click('#chats [data-id="first"]');await ready(p);await W(300);ok('it waits in its own chat, with the text',/before you send it again/.test(await said())&&/lost while away/.test(await text(p)),await said());
await p.fill('#text','@codex ');await blip();ok('and is gone once the text is',!await said(),await said());await idle('first');await p.context().close()}

// 4. You open another chat before the room confirms
{const p=await open('#first');await ready(p);let go;const held=new Promise(f=>go=f);await p.route('**/send',async r=>{const a=await r.fetch();await held;await r.fulfill({response:a})});
await p.setInputFiles('#pick',file);await until(async()=>await files(p)==1);await p.fill('#text','@claude FILES? sent then away');await p.keyboard.press('Enter');await until(async()=>await count('first','sent then away')>0);await p.click('#chats [data-id="'+A+'"]');await ready(p);go();await W(500);
await p.click('#chats [data-id="first"]');await ready(p);await W(300);ok('a sent message is no draft when you come back',!/sent then away/.test(await text(p)),await text(p));ok('nor is its file',await files(p)==0);
let on;const later=new Promise(f=>on=f);await p.unroute('**/send');await p.route('**/send',async r=>{await later;await r.fulfill({status:409,contentType:'application/json',body:'{"error":"Refused for the test."}'})});await idle('first');await p.fill('#text','@claude refused while away');await p.keyboard.press('Enter');await W(200);await p.click('#chats [data-id="'+A+'"]');await ready(p);on();await W(400);
await p.click('#chats [data-id="first"]');await ready(p);await W(300);ok('a refused one still is',/refused while away/.test(await text(p)),await text(p));await p.context().close()}
{const p=await open('#first');await ready(p);let go;const held=new Promise(f=>go=f);await p.route('**/send',async r=>{const a=await r.fetch();await held;await r.fulfill({response:a})});await p.click('#new');await p.fill('#text','@claude first of a new chat');await p.keyboard.press('Enter');await until(async()=>(await state()).chats.some(c=>/first of a new/.test(c.name)));await p.click('#chats [data-id="first"]');await ready(p);go();await W(500);
await p.click('#new');await W(500);ok('the same for the first message of a new chat',!/first of a new/.test(await text(p)),await text(p));await p.context().close()}
await idle('first');

// 5. An older answer comes in after a newer one
{const p=await open('#first');await ready(p);let go,caught=false;const held=new Promise(f=>go=f);await p.route('**/state*',async r=>{if(caught)return r.continue();caught=true;const a=await r.fetch();await held;await r.fulfill({response:a}).catch(()=>{})});await until(()=>caught);
await p.fill('#text','@claude crossing');await p.keyboard.press('Enter');await p.waitForSelector('#done .me:has-text("crossing")');await p.evaluate(()=>{window.lost=0;new MutationObserver(()=>{if(!document.querySelector('#done').textContent.includes('crossing'))window.lost++}).observe(document.querySelector('#done'),{childList:true})});go();await W(1500);
ok('an older answer takes nothing off the page',await p.evaluate(()=>window.lost)==0);await p.context().close()}
await idle('first');
{const p=await open('#first');await ready(p);let go,caught=false;const held=new Promise(f=>go=f);await p.route('**/state*',async r=>{if(caught)return r.continue();caught=true;await held;await r.fulfill({status:401,contentType:'application/json',body:'{"error":"Type the password first."}'}).catch(()=>{})});await until(()=>caught);await p.fill('#text','@claude crossing again');await p.keyboard.press('Enter');await p.waitForSelector('#done .me:has-text("crossing again")');
await p.evaluate(()=>{window.shut=0;new MutationObserver(()=>window.shut++).observe(document.querySelector('#locked'),{attributes:true})});go();await W(1000);ok('nor does an old "signed out" lock it',await p.evaluate(()=>window.shut)==0);await p.context().close()}
await idle('first');

// 6. The room no longer has the messages this page shows, and sends them all again
{let swap=false,full;const p=await open('#first',undefined,p=>p.route('**/state*',async r=>{if(!swap)return r.continue();const u=new URL(r.request().url());if(!full&&u.searchParams.has('last'))u.searchParams.set('last','1');const d=await(await r.fetch({url:u.href})).json();if(d.have==0){full=true;d.messages[1].text='Replaced answer.'}await r.fulfill({json:d})}));
await ready(p);swap=true;await until(()=>full);await W(400);ok('messages that changed are drawn again',/Replaced answer/.test(await p.textContent('#done')),(await p.textContent('#done article .body')));await p.context().close()}

// 7. On a phone the notes cover the chat: the keyboard stays out of what is behind
{const p=await open('#'+A,{width:390,height:760});await ready(p);await p.click('#notesBtn');await p.waitForSelector('.nrow');let behind='';for(let i=0;i<15;i++){await p.keyboard.press('Tab');behind+=await p.evaluate(()=>document.activeElement.closest('#room')?(document.activeElement.id||document.activeElement.className||document.activeElement.tagName)+' ':'')}
ok('Tab never goes behind the notes',!behind,behind);await p.click('[aria-label="Close notes"]');await p.focus('#text');ok('back in the chat after closing',await p.evaluate(()=>document.activeElement.id)=='text');
await p.setViewportSize({width:1200,height:760});await p.click('#notesBtn');await p.waitForSelector('.nrow');await p.focus('#text');ok('beside the chat both can be used',await p.evaluate(()=>document.activeElement.id)=='text');await p.context().close()}

// 8. Suggestions
{const p=await open('#first');await ready(p);const active=()=>p.evaluate(()=>{const t=document.querySelector('#text'),o=document.getElementById(t.getAttribute('aria-activedescendant'));return o&&o.getAttribute('aria-selected')=='true'?o.textContent:null});
await p.fill('#text','');await p.type('#text','@');await p.waitForSelector('#menu div');const one=await active();await p.keyboard.press('ArrowDown');const two=await active();ok('a screen reader hears which one is picked',one&&two&&one!=two,one+' '+two);await p.keyboard.press('Escape');ok('and nothing once it is closed',await p.getAttribute('#text','aria-activedescendant')==null);
await p.fill('#text','');await p.type('#text','@');await p.waitForSelector('#menu div');await p.keyboard.press('Shift+Tab');ok('Shift+Tab leaves the box',await text(p)=='@'&&await p.evaluate(()=>document.activeElement.id)!='text',await text(p));
await p.focus('#text');await p.fill('#text','');const cdp=await p.context().newCDPSession(p);await p.evaluate(()=>{window.keys=[];document.querySelector('#text').addEventListener('keydown',e=>window.keys.push(e.key+' '+e.isComposing+' '+e.defaultPrevented))});
await cdp.send('Input.imeSetComposition',{text:'@c',selectionStart:2,selectionEnd:2});await p.waitForSelector('#menu div');await p.keyboard.press('ArrowDown');await p.keyboard.press('Enter');const keys=await p.evaluate(()=>window.keys);
ok('keys belong to the input method while it composes',keys.length==2&&keys.every(k=>/ true false$/.test(k)),keys.join(', ')+' '+await text(p));await p.context().close()}

// 9. A finished answer is told to a screen reader, an old chat that opens is not read out
{const p=await open('#first');await ready(p);await W(300);const heard=()=>p.evaluate(()=>[...document.querySelectorAll('[role=status]:not(.undo,#nsay),[role=log],[aria-live]')].map(e=>e.textContent).join('|'));const before=await heard();await p.fill('#text','@claude say something');await p.keyboard.press('Enter');await p.waitForSelector('#live article');await idle('first');await W(1200);const after=await heard();
ok('nothing is read out when a chat opens',!before,before.slice(0,80));ok('a finished answer is told',/Claude/.test(after),after.slice(0,80));await p.click('#chats [data-id="'+A+'"]');await ready(p);await W(300);ok('and not again in another chat',!await heard(),(await heard()).slice(0,80));await p.context().close()}

// 10. A browser that does not keep the login: secure_cookies_only over plain http, from another address than this machine
const far=Object.values(require('os').networkInterfaces()).flat().find(i=>i.family=='IPv4'&&!i.internal)?.address;
if(far){const D=R+'/locked',at=+process.env.PORT+200,V='http://'+far+':'+at+'/',PY=process.env.PYTHON||spawnSync('which',['python3'],{encoding:'utf8'}).stdout.trim();fs.mkdirSync(D);fs.writeFileSync(D+'/config.json',JSON.stringify({name:'Sam',port:at,secure_cookies_only:true}));
const srv=spawn(PY,['rabble.py','--data',D,'--listen','0.0.0.0','--password'],{cwd:R,env:{...process.env,HOME:R+'/home'},stdio:['pipe','ignore','ignore']});srv.stdin.end('made up horse\n');process.on('exit',()=>srv.kill('SIGKILL'));await until(async()=>{try{return(await fetch(V)).status==401}catch{}});
const p=await b.newPage();let loads=0;p.on('load',()=>loads++);await p.goto(V);await p.fill('#p','made up horse');await p.keyboard.press('Enter');await W(2500);const said=await p.textContent('[role=alert]');ok('a login the browser does not keep says why',loads==1&&/https/.test(said),loads+' loads, '+JSON.stringify(said));await p.close();srv.kill();await until(()=>srv.exitCode!=null||srv.signalCode)}else console.log('not tried: no network address for the login');
ok('errors',!errs.length,errs.join());await b.close();process.exit(bad?1:0)})().catch(e=>{console.log('FAILED',e.message);process.exit(1)})
