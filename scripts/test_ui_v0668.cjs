/* #237 Chromium: lista de conversas como no WhatsApp/Telegram.
   Favoritos ordenados pela mensagem mais recente, prévia com a última mensagem (a API devolve
   da mais nova para a mais antiga) e aviso de sincronização separado do nome do contato.
   API real em pasta temporária; nós, mensagens e conexão simulados. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8825','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8825/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>d.dismiss());
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body)=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  // Rádio USB 1 conectado, para o aviso de sincronização pendente valer para ele.
  await page.route(/\/api\/state(\?|$)/,async r=>{const res=await r.fetch();const body=await res.json();
   body.sources=[{id:1,kind:'serial',name:'USB',enabled:true,config:{}}];
   body.connections={'1':{status:'connected',tx_capable:true}};json(r,body);});
  const ALFA=0x0a0a0a0a,BRAVO=0x0b0b0b0b,THAYS=0x139c139c,DELTA=0x0d0d0d0d;
  const node=(num,name,favorite,pending=[])=>({node_num:num,node_id:'!'+num.toString(16),long_name:name,short_name:name.slice(0,4),
   last_seen_ms:Date.now(),favorite,favorite_pending_source_ids:pending,favorite_source_ids:favorite?[1]:[],aliases:[]});
  const nodes=[node(ALFA,'Alfa',true),node(BRAVO,'Bravo',true),node(THAYS,'Thays Móvel 139c',false,[1]),node(DELTA,'Delta',false)];
  await page.route(/\/api\/nodes(\?|$)/,r=>json(r,{success:true,data:nodes}));
  const t0=Date.now()-3600e3;let id=0;
  const msg=(from,text,dt)=>({id:++id,source_id:1,timestamp_ms:t0+dt*1000,from_node:from,to_node:0x99999999,channel:0,direction:'rx',text,state:'received'});
  const rows=[msg(ALFA,'alfa antiga',10),msg(THAYS,'Boa noite!',20),msg(BRAVO,'bravo nova',30),msg(THAYS,'Hahahaha',40),msg(DELTA,'delta',50)];
  // Como a API real: da mais nova para a mais antiga.
  await page.route(/\/api\/messages(\?|$)/,r=>json(r,{success:true,data:rows.slice().sort((a,b)=>b.timestamp_ms-a.timestamp_ms)}));

  await page.goto('http://127.0.0.1:8825/mensagens');
  await page.waitForFunction(()=>document.querySelectorAll('#contactPinned [data-chat]').length===3);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  const read=()=>page.evaluate(()=>{
   const item=el=>({key:el.dataset.chat,name:(el.querySelector('.contactName')||el).childNodes[0]?.textContent?.trim(),
    text:el.textContent,preview:el.querySelector('small:not(.syncPending)')?.textContent||'',
    sync:el.querySelector('.syncPending')?.getAttribute('title')||''});
   return {pinned:[...document.querySelectorAll('#contactPinned [data-chat]')].map(item),
           others:[...document.querySelectorAll('#contacts [data-chat]')].map(item)};});
  const out={};
  out.before=await read();
  // 1) Favoritos pela mensagem mais recente: Bravo (30 s) antes de Alfa (10 s).
  assert.deepEqual(out.before.pinned.map(x=>x.key),['channel:0','node:'+BRAVO,'node:'+ALFA],JSON.stringify(out.before.pinned));
  // 2) Prévia com a última mensagem, não a primeira.
  const thays=out.before.others.find(x=>x.key==='node:'+THAYS);
  assert.equal(thays.preview,'Hahahaha','prévia deve ser a última mensagem: '+JSON.stringify(thays));
  // Demais conversas continuam pela mais recente.
  assert.deepEqual(out.before.others.slice(0,2).map(x=>x.key),['node:'+DELTA,'node:'+THAYS]);
  // 3) Aviso de sincronização fora do nome, como selo com dica.
  assert(!thays.text.includes('sincronização pendente'),'aviso não pode ficar colado ao nome: '+thays.text);
  assert(thays.sync.includes('confirma'),'selo com dica explicando a pendência: '+JSON.stringify(thays));
  // Mensagem nova de um favorito: sobe para o topo e a prévia muda no ciclo normal de atualização.
  rows.push(msg(ALFA,'alfa chegou agora',60));
  await page.waitForFunction(a=>document.querySelector('#contactPinned [data-chat]:nth-of-type(2)')?.dataset.chat==='node:'+a,ALFA,{timeout:15000});
  out.after=await read();
  assert.deepEqual(out.after.pinned.map(x=>x.key),['channel:0','node:'+ALFA,'node:'+BRAVO]);
  assert.equal(out.after.pinned[1].preview,'alfa chegou agora');
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log(JSON.stringify(out));
  console.log('PT2VHF #237 UI OK: favoritos por mensagem recente, prévia da última e selo de sincronização.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
