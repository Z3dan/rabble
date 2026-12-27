// Codex stays running between answers, in one chat only
const {chromium}=require('playwright'),fs=require('fs');(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1400,height:800}});p.setDefaultTimeout(8000);const errs=[];p.on('pageerror',e=>errs.push(e.message));let bad=0;const ok=(l,c,x='')=>{if(!c)bad++;console.log(c?'ok ':'BAD',l,x)};
const ran=()=>{try{return fs.readFileSync(process.env.ROOM+'/home/codex-ran','utf8').trim().split('\n').map(l=>l.split(' '))}catch{return[]}},alive=id=>{try{return!/\) Z/.test(fs.readFileSync('/proc/'+id+'/stat','utf8'))}catch{return false}};
const idle=()=>p.waitForFunction(()=>document.querySelector('#stopAll').hidden);
// Returns [process, what it was asked]
const put=async t=>{const n=await p.locator('#done article').count(),had=ran().length;await p.fill('#text',t);await p.keyboard.press('Escape');await p.keyboard.press('Enter');await p.waitForFunction(n=>document.querySelectorAll('#done article').length>n,n);await p.click('#stopAll',{timeout:300}).catch(()=>{});await idle();const l=ran().slice(had);return[l[0]?.[0],l.map(x=>x[1]).join()]};
const post=(path,d)=>p.evaluate(([path,d])=>fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}).then(r=>r.json()),[path,d]);
await p.goto('http://localhost:'+process.env.PORT+'/');await p.waitForSelector('#done article');
const one=await put('@codex one'),two=await put('@codex two');ok('starts',one[1]=='thread/start,turn/start',one.join());ok('the next answer comes from the same one, straight away',two[0]==one[0]&&two[1]=='turn/start',two.join());ok('it waits',alive(one[0]));
await put('@codex /clear');const three=await put('@codex three');ok('/clear: a new session in it',three[1]=='thread/start,turn/start',three.join());
await put('@codex /model gpt-6.3-astra');const four=await put('@codex four');ok('another model starts it again, in its session',four[0]!=three[0]&&four[1]=='thread/resume,turn/start'&&!alive(three[0]),four.join());
await post('send',{chat:'',text:'@claude hi',to:['Claude']});await p.waitForTimeout(300);ok('writing in another chat closes it',!alive(four[0]));
const five=await put('@codex five');ok('back again: same session, new process',five[0]!=four[0]&&five[1]=='thread/resume,turn/start',five.join());
await p.fill('#text','@codex six');await p.keyboard.press('Escape');await p.keyboard.press('Enter');await p.click('[aria-label="Stop Codex"]');await p.waitForSelector('text=Stopped by you');await p.waitForTimeout(200);ok('Stop closes it',!alive(five[0]));
const seven=await put('@codex seven');ok('answers after Stop',seven[1]=='thread/resume,turn/start',seven.join());
const until=Date.now()+8000;while(alive(seven[0])&&Date.now()<until)await p.waitForTimeout(200);ok('closes when nobody writes',!alive(seven[0]));const eight=await put('@codex eight');ok('and goes on after that',eight[1]=='thread/resume,turn/start',eight.join());
const gone=await post('chat/delete',{chat:await p.evaluate(()=>cur)});await p.waitForTimeout(200);ok('deleting the chat closes it',!gone.error&&!alive(eight[0]),JSON.stringify(gone));
ok('errors',!errs.length,errs.join());await b.close();process.exit(bad?1:0)})().catch(e=>{console.log('FAILED',e.message);process.exit(1)})
