const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1100,height:700}});let bad=0;p.on('pageerror',e=>{bad++;console.log('ERR',e.message)});
const v=async(l,t,on)=>{const T=await p.inputValue('#text'),O=(await p.locator('#to [aria-pressed=true]').allTextContents()).join(' '),ok=T==t&&O==on;if(!ok)bad++;console.log(ok?'ok ':'BAD',l,JSON.stringify(T),O)};
const K=async(...k)=>{for(const x of k)await p.keyboard.press(x)},set=async t=>{await p.fill('#text','');await p.keyboard.type(t);await K('Escape')};
await p.goto('http://localhost:'+process.env.PORT+'/');await p.waitForTimeout(900);
await p.fill('#text','');await v('all cleared','','');
await p.click('#to .Claude');await v('button','@claude ','@Claude');await K('Backspace');await v('backspace after button','','');
await p.click('#to .Claude');await p.click('#to .Codex');await v('both','@claude @codex ','@Claude @Codex');await K('Backspace');await v('one goes','@claude ','@Claude');await K('Backspace');await v('other goes','','');
await set('@claude hi');await K('Backspace');await v('normal letter','@claude h','@Claude');await K('Home','Delete');await v('delete key at start','h','');
for(const n of ['all','everyone','both']){await set('@'+n+' hi');await v('@'+n,'@'+n+' hi','@Claude @Codex')}await p.fill('#text','');await p.keyboard.type('@');const m=(await p.locator('#menu > div').allTextContents()).join();console.log(m=='@claude,@codex,@all,@everyone'?'ok ':(bad++,'BAD'),m);await K('Escape');await set('hey @codex look');await K('Home');for(let i=0;i<5;i++)await K('ArrowRight');await p.keyboard.type('!');await v('arrow steps over','hey @codex! look','@Codex');
await K('Backspace');await v('only the mark','hey @codex look','@Codex');await K('ArrowLeft');await p.keyboard.type('a ');await v('arrow back over','hey a @codex look','@Codex');
await set('@claude hello');await K('Control+a','Backspace');await v('select all','','');
await set('@claude fine');await K('Home','Shift+ArrowRight','Shift+ArrowRight','Backspace');await v('part selected','fine','');
await K('Enter');const e=await p.textContent('#error');console.log(e.startsWith('Pick who')?'ok ':(bad++,'BAD'),e);
await set('@claude PINGPONG');await K('Enter');let seen=false;for(let i=0;i<60&&!seen;i++){seen=await p.locator('#live details').count()>0;await p.waitForTimeout(80)}
const open=seen&&await p.locator('#live details').first().evaluate(d=>d.open);console.log(seen&&!open?'ok ':(bad++,'BAD'),'thinking collapsed',seen,open);
if(seen){await p.locator('#live summary').first().click();await p.waitForTimeout(500);const n=await p.locator('#live details').count();console.log('stays open',n?await p.locator('#live details').first().evaluate(d=>d.open):'answer finished')}
await b.close();console.log('one-char',bad);process.exit(bad?1:0)})().catch(e=>{console.log('FAILED',e.message);process.exit(1)})
