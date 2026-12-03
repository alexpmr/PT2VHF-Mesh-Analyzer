/* v0.6.65 Chromium: Retenções com seletor do tamanho das opções e botão Limpar (#229)
   e som ao receber mensagem (#231). API real em pasta temporária; contagem, purge e
   mensagens simuladas. Não confirma que o som saiu da caixa de som: só que foi disparado. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8824','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8824/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox','--autoplay-policy=no-user-gesture-required']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[],dialogs=[],purges=[];
  let acceptDialogs=true;
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>{dialogs.push(d.message());acceptDialogs?d.accept():d.dismiss();});
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body,status=200)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/retention/counts',r=>json(r,{success:true,data:{nodes:0,packets:12,messages:5,positions:0,traces:0,links:0,events:0,waypoints:0}}));
  await page.route('**/api/retention/purge',r=>{const b=JSON.parse(r.request().postData());purges.push(b);json(r,{success:true,removed:{[b.category]:5}});});
  const t0=Date.now();
  let rows=[{id:1,source_id:1,timestamp_ms:t0-3600e3,from_node:0x11111111,to_node:0x22222222,channel:0,direction:'rx',text:'antiga',state:'received'}];
  await page.route(/\/api\/messages(\?|$)/,r=>json(r,{success:true,data:rows.slice().reverse()}));

  await page.goto('http://127.0.0.1:8824/configuracoes/retencoes');
  await page.waitForFunction(()=>typeof renderRetention==='function'&&document.querySelectorAll('[data-purge]').length===8);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  const out={};

  // #229: seletor do tamanho das opções, com o botão Limpar na mesma linha.
  out.layout=await page.evaluate(()=>[...document.querySelectorAll('[data-retention]')].map(sel=>{
   const field=sel.closest('.field').getBoundingClientRect(),box=sel.getBoundingClientRect(),
         btn=sel.parentElement.querySelector('[data-purge]').getBoundingClientRect();
   return {key:sel.dataset.retention,sel:Math.round(box.width),field:Math.round(field.width),
           sameRow:Math.abs((btn.top+btn.bottom)/2-(box.top+box.bottom)/2)<4,right:btn.left>=box.right};}));
  for(const row of out.layout){
   assert(row.sel<row.field*0.6,'seletor deve ter o tamanho das opções: '+JSON.stringify(row));
   assert(row.sel>=60,'seletor não pode cortar o texto: '+JSON.stringify(row));
   assert(row.sameRow&&row.right,'botão Limpar ao lado do seletor: '+JSON.stringify(row));
  }

  // Limpar com registros: confirma com a contagem e manda só a categoria.
  await page.click('[data-purge="messages"]');
  await page.waitForFunction(()=>!document.querySelector('[data-purge="messages"]').disabled);
  await page.waitForTimeout(300);
  assert.equal(purges.length,1,'purge deve ser enviado depois de confirmar');
  assert.deepEqual(purges[0],{category:'messages'});
  assert(dialogs.at(-1).includes('Mensagens e conversas: 5'),'confirmação mostra categoria e total: '+dialogs.at(-1));
  assert(dialogs.at(-1).includes('não pode ser desfeita'),'confirmação avisa que não dá para desfazer');
  // Cancelar a confirmação não apaga nada.
  acceptDialogs=false;
  await page.click('[data-purge="packets"]');
  await page.waitForTimeout(500);
  assert.equal(purges.length,1,'cancelar não pode apagar');
  acceptDialogs=true;
  // Categoria vazia não pede confirmação nem apaga.
  const before=dialogs.length;
  await page.click('[data-purge="nodes"]');
  await page.waitForTimeout(500);
  assert.equal(dialogs.length,before,'categoria vazia não abre confirmação');
  assert.equal(purges.length,1);
  // O botão Limpar não marca a tela como alterada.
  out.dirtyAfterPurge=await page.evaluate(()=>settingsPending.has('retention'));
  assert.equal(out.dirtyAfterPurge,false);

  // #231: cartão em Alertas com som padrão ligado para privadas e desligado para canal.
  await page.goto('http://127.0.0.1:8824/configuracoes/alertas');
  await page.waitForFunction(()=>typeof notifyIncomingMessages==='function'&&lastMsgSoundId!==null&&window._preferencesLoaded);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  out.defaults=await page.evaluate(()=>({on:$('msgSoundEnabled').checked,dm:$('msgSoundPrivate').checked,ch:$('msgSoundChannel').checked,
   tones:[...$('msgSoundTone').options].map(o=>o.value),visible:!!$('msgSoundCard').offsetParent}));
  assert.deepEqual(out.defaults,{on:true,dm:true,ch:false,tones:['bip','duplo','sino','cristal','morse','suave'],visible:true});
  // O histórico carregado na abertura não toca.
  assert.equal(await page.evaluate(()=>(window.__msgSoundEvents||[]).length),0,'histórico não pode tocar');
  // Mensagem privada nova, pelo ciclo normal de atualização da tela.
  rows.push({id:2,source_id:1,timestamp_ms:Date.now(),from_node:0x11111111,to_node:0x22222222,channel:0,direction:'rx',text:'oi',state:'received'});
  await page.waitForFunction(()=>(window.__msgSoundEvents||[]).length===1,null,{timeout:15000});
  assert.deepEqual(await page.evaluate(()=>window.__msgSoundEvents[0]),[2]);
  // Regras: enviada não toca; canal desligado não toca; opção desligada não toca; rajada vira um aviso.
  out.rules=await page.evaluate(()=>{
   const now=Date.now(),msg=(id,extra)=>({id,source_id:1,timestamp_ms:now,from_node:0x11111111,to_node:0x22222222,direction:'rx',...extra});
   const run=(list)=>{lastMsgSoundAt=0;const n=(window.__msgSoundEvents||[]).length;notifyIncomingMessages(list);return (window.__msgSoundEvents||[]).length-n;};
   const r={};
   r.sent=run([msg(10,{direction:'tx'})]);
   r.channelOff=run([msg(11,{to_node:4294967295})]);
   $('msgSoundChannel').checked=true;r.channelOn=run([msg(12,{to_node:4294967295})]);
   r.old=run([msg(13,{timestamp_ms:now-3600e3})]);
   r.repeat=run([msg(12,{to_node:4294967295})]);
   r.burst=run([msg(14),msg(15),msg(16)]);r.burstIds=window.__msgSoundEvents.at(-1);
   lastMsgSoundAt=Date.now();r.tooSoon=(()=>{const n=window.__msgSoundEvents.length;notifyIncomingMessages([msg(17)]);return window.__msgSoundEvents.length-n;})();
   $('msgSoundEnabled').checked=false;r.disabled=run([msg(18)]);
   $('msgSoundEnabled').checked=true;$('msgSoundChannel').checked=false;
   return r;});
  assert.deepEqual(out.rules,{sent:0,channelOff:0,channelOn:1,old:0,repeat:0,burst:1,burstIds:[14,15,16],tooSoon:0,disabled:0});
  // Botão Testar dispara o som escolhido.
  await page.selectOption('#msgSoundTone','sino');
  await page.click('#msgSoundTest');
  assert.deepEqual(await page.evaluate(()=>window.__msgSoundEvents.at(-1)),['test']);
  // As escolhas entram no Salvar configurações e ficam no banco.
  await page.waitForFunction(()=>!$('saveAllSettings').disabled);
  await page.click('#saveAllSettings');
  await page.waitForFunction(()=>$('saveAllSettings').disabled);
  const prefs=await page.evaluate(async()=>(await api('/api/preferences/map')).settings);
  assert.equal(prefs.msgSoundTone,'sino');
  assert.equal(prefs.msgSoundEnabled,true);
  assert.equal(prefs.msgSoundChannel,false);
  // Valor fora da lista é recusado pelo servidor.
  out.badTone=await page.evaluate(async()=>{try{await api('/api/preferences/map',{msgSoundTone:'../x.wav'});return 'aceito';}catch(e){return 'recusado';}});
  assert.equal(out.badTone,'recusado');
  // Traduções.
  out.en=await page.evaluate(()=>{renderRetention();applyLanguage('en');return {clear:document.querySelector('[data-purge="messages"]').textContent,
   title:$('msgSoundCard').querySelector('h3').textContent,test:$('msgSoundTest').textContent};});
  assert.deepEqual(out.en,{clear:'Clear',title:'Sound on incoming message',test:'Test sound'});
  await page.evaluate(()=>applyLanguage('pt'));

  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log(JSON.stringify(out));
  console.log('PT2VHF v0.6.65 UI OK: Retenções com Limpar e som de mensagem.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
