// Every agent stays running after an answer: a process for each chat and agent
const {chromium}=require('playwright'),fs=require('fs');(async()=>{const b=await chromium.launch();const p=await b.newPage({viewport:{width:1400,height:800}});p.setDefaultTimeout(8000);const R=process.env.ROOM,errs=[];p.on('pageerror',e=>errs.push(e.message));let bad=0;const ok=(l,c,x='')=>{if(!c)bad++;console.log(c?'ok ':'BAD',l,x)},W=ms=>new Promise(f=>setTimeout(f,ms));
const log=n=>{try{return fs.readFileSync(R+'/home/'+n+'-ran','utf8').trim().split('\n').map(l=>l.split(' '))}catch{return[]}},alive=id=>{try{return!/\) Z/.test(fs.readFileSync('/proc/'+id+'/stat','utf8'))}catch{return false}};
// The stand-ins that are running now: only those of this run's own folder
const running=()=>fs.readdirSync('/proc').filter(d=>/^\d+$/.test(d)).filter(d=>{try{return fs.readFileSync('/proc/'+d+'/cmdline','utf8').includes(R+'/home/.local/bin/')&&alive(d)}catch{return false}});
// How often a process was given the message: the Claude stand-in writes down messages only
const sent=(l,agent)=>l.filter(x=>agent=='Claude'||/prompt|turn\/start/.test(x[1])).length;
const get=async q=>await(await fetch('http://localhost:'+process.env.PORT+'/'+q)).json(),post=async(q,d)=>await(await fetch('http://localhost:'+process.env.PORT+'/'+q,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)})).json();
const idle=async chat=>{for(let i=0;i<150;i++){await W(100);const s=await get('state?chat='+chat);if(Object.values(s.agents).every(a=>a.state=='idle'))return s}throw Error('never idle '+JSON.stringify((await get('state?chat='+chat)).messages.slice(-4).map(m=>[m.who,m.text.slice(0,60)])))};
// Sends, waits for the answer and returns [process, what it was started with or asked, all of them, the answer]
const say=async(chat,agent,text)=>{const n=agent=='Claude'?'claude':agent=='Codex'?'codex':'agy',had=log(n).length,d=await post('send',{chat,text:'@'+agent.toLowerCase()+' '+text+(agent=='Codex'&&text[0]!='/'?' QUIET':''),to:[agent]});if(d.error)throw Error(d.error);const s=await idle(d.chat),l=log(n).slice(had);return{pid:l.at(-1)?.[0],how:l.map(x=>x[1]).join(),lines:l,pids:[...new Set(l.map(x=>x[0]))],chat:d.chat,last:s.messages.at(-1)}};
const stopped=async(chat,agent,text)=>{const d=await post('send',{chat,text:'@'+agent.toLowerCase()+' '+text+(agent=='Codex'?' QUIET':''),to:[agent]});if(d.error)throw Error(d.error);await W(300);await p.evaluate(([chat,agent])=>fetch('stop',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chat,agent})}),[chat,agent]);return idle(chat)};
fs.writeFileSync(R+'/home/google','');await p.goto('http://localhost:'+process.env.PORT+'/');await p.waitForSelector('#done article');await p.evaluate(()=>fetch('signin'));await p.waitForSelector('#to .Gemini');
for(const agent of['Claude','Gemini','Codex']){const A=agent+': ';
const one=await say('',agent,'one'),chat=one.chat,two=await say(chat,agent,'two');ok(A+'two messages reach the same process',two.pid==one.pid&&two.pids.length==1&&alive(one.pid),one.pid+' '+two.pid+' '+two.how);
const other=await say('',agent,'elsewhere');ok(A+'another chat leaves it running',other.pid!=one.pid&&alive(one.pid)&&alive(other.pid));const back=await say(chat,agent,'back');ok(A+'and going back reaches it',back.pid==one.pid&&back.last.kind!='error',back.pid);
await say(chat,agent,'/model '+{Claude:'sonnet',Gemini:'hydrogen',Codex:'astra'}[agent]);const model=await say(chat,agent,'model');
if(agent=='Gemini')ok(A+'a changed model is set in it, same session',model.pid==one.pid&&model.how=='session/set_config_option,session/prompt',model.how);
else ok(A+'a changed model starts it again in its session',model.pid!=one.pid&&!alive(one.pid)&&(agent=='Claude'?model.lines[0][1]=='c1':model.how=='thread/resume,turn/start'),model.how);
ok(A+'the other chat still waits',alive(other.pid));
process.kill(+model.pid,'SIGKILL');await W(300);let n=(await get('state?chat='+chat)).messages.length;const again=await say(chat,agent,'killed');let msgs=(await get('state?chat='+chat)).messages;
ok(A+'killed while waiting: a new one, nobody notices',again.pid!=model.pid&&again.last.kind!='error'&&msgs.length==n+2,again.how+' '+again.last.text);
ok(A+'no message twice',sent(again.lines,agent)==1,again.how);
if(agent!='Codex'){fs.writeFileSync(R+'/home/die','');n=msgs.length;const died=await say(chat,agent,'dies');msgs=(await get('state?chat='+chat)).messages;ok(A+'gone just as the message is sent: sent once to a new one',died.pid!=again.pid&&died.last.kind!='error'&&msgs.length==n+2&&sent(died.lines.filter(x=>x[0]==died.pid),agent)==1&&!fs.existsSync(R+'/home/die'),JSON.stringify(died.lines)+died.last.text)}
const before=(await say(chat,agent,'before')).pid;fs.writeFileSync(R+'/home/slow','');await stopped(chat,agent,'slow');fs.rmSync(R+'/home/slow');await W(300);ok(A+'Stop leaves nothing running in this chat',!alive(before)&&alive(other.pid),running().join());
const fresh=await say(chat,agent,'fresh');ok(A+'and it goes on',fresh.last.kind!='error'&&alive(fresh.pid),fresh.last.text);
await say(chat,agent,'/clear');await W(300);ok(A+'/clear closes it',!alive(fresh.pid)&&alive(other.pid));const cleared=await say(chat,agent,'cleared');
const gone=await post('chat/delete',{chat});await W(300);ok(A+'deleting the chat closes it, the other stays',!gone.error&&!alive(cleared.pid)&&alive(other.pid));
await post('chat/delete',{chat:other.chat});await W(300);ok(A+'none left',!alive(other.pid),running().join())}
// Signing out and saving the settings reach every chat
let a=await say('','Claude','a'),c=await say('','Claude','c');const d=await post('settings',{name:'Alex',models:[]});await W(300);ok('saving the settings closes all',!d.error&&!alive(a.pid)&&!alive(c.pid),d.error);
a=await say(a.chat,'Gemini','a');c=await say(c.chat,'Gemini','c');const out=await post('login',{agent:'Gemini',out:true});await W(300);ok('signing out closes its processes in all chats',!out.error&&!alive(a.pid)&&!alive(c.pid),out.error);
await say(a.chat,'Claude','last');await say(c.chat,'Codex','last');ok('something waits when the server ends',running().length>0);
ok('errors',!errs.length,errs.join());await b.close();process.exit(bad?1:0)})().catch(e=>{console.log('FAILED',e.message);process.exit(1)})
