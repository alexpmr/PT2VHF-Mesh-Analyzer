/* #227 Chromium: restaurar a configuração do rádio a partir do backup (API simulada, sem rádio e sem rede). */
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
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900},acceptDownloads:true}),errors=[],posts=[],dialogs=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>{dialogs.push(d.message());d.accept();});
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body,status=200)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  const SECRET='AQIDBAUGBwgJCgsMDQ4PEBESExQVFhcYGRobHB0eHyA=';  // nunca pode aparecer na tela
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/state',r=>json(r,{success:true,version:'0.6.64',sources:[{id:1,name:'Heltec casa',kind:'serial',enabled:true,config:{port:'COM7'}}],
   connections:{'1':{status:'connected',tx_capable:true}},counts:{},retention:{},system:{}}));
  await page.route('**/api/firmware/status',r=>json(r,{success:true,data:{phase:'done',progress:100,busy:false,message:'Firmware 2.7.26.54e0d8d gravado.',
   log:[],error:'',recovery:'',radio_backup:'/x/radio-1-20261129-230500.json',radio_backup_file:'radio-1-20261129-230500.json'}}));
  let backups=[{file:'radio-1-20261129-230500.json',created:'2026-11-29T23:05:00',protocol:'meshtastic',radio:'PT2VHF Base',node:'!0a1b2c3d',model:'HELTEC_V3'},
   {file:'radio-2-20261101-080000.json',created:'2026-11-01T08:00:00',protocol:'meshtastic',radio:'Outro Heltec',node:'!0badcafe',model:'TBEAM'}];
  await page.route('**/api/firmware/backups',r=>json(r,{success:true,data:{backups}}));
  await page.route('**/api/firmware/backups/download**',r=>r.fulfill({status:200,headers:{'Content-Type':'application/json','Content-Disposition':'attachment; filename=radio-1-20261129-230500.json'},body:'{}'}));
  await page.route('**/api/firmware/backups/delete',r=>{const b=JSON.parse(r.request().postData());posts.push(['delete',b]);
   backups=backups.filter(x=>x.file!==b.file);json(r,{success:true,data:{backups}});});
  const summary={protocol:'meshtastic',created:'2026-11-29T23:05:00',node:'!0a1b2c3d',model:'HELTEC_V3',firmware:'2.5.6.abc1234',radio:'PT2VHF Base',
   owner:'PT2VHF Base (PT2V)',region:'BR_902',modem_preset:'MEDIUM_FAST',role:'ROUTER_LATE',modules:['mqtt'],
   channels:[{index:0,role:'PRIMARY',name:'(padrão do preset)',key:'chave padrão'},{index:1,role:'SECONDARY',name:'Equipe',key:'canal com chave'}]};
  const radio={node:'!0a1b2c3d',model:'HELTEC_V3',firmware:'2.7.26.54e0d8d',name:'Meshtastic 2c3d',protocol:'meshtastic'};
  await page.route('**/api/firmware/restore/preview',r=>{const b=JSON.parse(r.request().postData());posts.push(['preview',b]);
   const other=b.file.startsWith('radio-2');
   json(r,{success:true,data:{token:(other?'o':'t').repeat(64),file:b.file,summary:other?{...summary,node:'!0badcafe',model:'TBEAM',radio:'Outro Heltec'}:summary,radio,
    same_radio:!other,mismatch:other?['nó diferente: backup !0badcafe, rádio conectado !0a1b2c3d','modelo diferente: backup TBEAM, rádio conectado HELTEC_V3']:[],
    warning:other?'O backup é de outro rádio. Aplicar copia canais, região, papel e nome para este aparelho; as chaves do nó não são copiadas.':'',
    apply:['nome','canal 1','localConfig.lora','localConfig.device','moduleConfig.mqtt'],unchanged:['localConfig.bluetooth'],
    skipped:[{item:'localConfig.lora.campoDoFuturo',reason:'não existe nesta versão do firmware'}],legacy:false}});});
  await page.route('**/api/firmware/restore',r=>{const b=JSON.parse(r.request().postData());posts.push(['restore',b]);
   json(r,{success:true,data:{state:'write_requested',transaction:true,applied:['nome','canal 1','localConfig.lora'],skipped:[{item:'localConfig.lora.campoDoFuturo',reason:'x'}],
    unchanged:[],same_radio:true,note:'Comandos enviados ao rádio em uma transação. O rádio pode reiniciar; reconecte e confira a configuração.'}});});
  await page.goto('http://127.0.0.1:8824/mapa');
  await page.waitForFunction(()=>typeof openFirmwareTool==='function'&&state.sources.length===1);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  const out={};
  await page.click('#mapToolsBtn');await page.click('#mapToolFirmware');
  await page.waitForFunction(()=>$('firmwareDialog').open&&!$('fwRestoreOffer').hidden);
  // 1) Depois de gravar: botão "Restaurar configuração" com confirmação.
  out.offer=await page.evaluate(()=>$('fwRestoreOfferText').textContent);
  await page.click('#fwRestoreAfter');
  await page.waitForFunction(()=>!$('fwRestoreBox').hidden);
  out.text=await page.evaluate(()=>$('fwRestoreText').textContent);
  out.warn=await page.evaluate(()=>$('fwRestoreWarn').innerText);
  out.otherHidden=await page.evaluate(()=>$('fwRestoreOtherRow').hidden);
  out.disabledBefore=await page.evaluate(()=>$('fwRestoreGo').disabled);
  await page.check('#fwRestoreConfirmed');
  out.disabledAfter=await page.evaluate(()=>$('fwRestoreGo').disabled);
  await page.click('#fwRestoreGo');
  await page.waitForFunction(()=>$('fwRestoreResult').textContent.includes('Restauração enviada'));
  out.result=await page.evaluate(()=>$('fwRestoreResult').innerText);
  // 2) Fora do fluxo: seção Backups com a lista, restaurar (outro rádio), baixar e apagar.
  await page.click('#fwBackupsBox summary');
  await page.waitForFunction(()=>$('fwBackups').querySelectorAll('.fwBackupRow').length===2);
  out.rows=await page.evaluate(()=>[...$('fwBackups').querySelectorAll('.fwBackupRow')].map(r=>r.innerText.replace(/\s+/g,' ')));
  await page.click('.fwBackupRow[data-file="radio-2-20261101-080000.json"] .fwBkRestore');
  await page.waitForFunction(()=>!$('fwRestoreBox').hidden&&!$('fwRestoreOtherRow').hidden);
  out.otherWarn=await page.evaluate(()=>$('fwRestoreWarn').innerText);
  await page.check('#fwRestoreConfirmed');
  out.otherOnlyConfirm=await page.evaluate(()=>$('fwRestoreGo').disabled);
  await page.check('#fwRestoreOther');
  out.otherBoth=await page.evaluate(()=>$('fwRestoreGo').disabled);
  await page.click('#fwRestoreGo');
  await page.waitForFunction(()=>$('fwRestoreBox').hidden);
  const [download]=await Promise.all([page.waitForEvent('download'),page.click('.fwBackupRow[data-file="radio-1-20261129-230500.json"] .fwBkDownload')]);
  out.download=download.suggestedFilename();
  await page.click('.fwBackupRow[data-file="radio-2-20261101-080000.json"] .fwBkDelete');
  await page.waitForFunction(()=>$('fwBackups').querySelectorAll('.fwBackupRow').length===1);
  out.html=await page.evaluate(()=>$('firmwareDialog').innerHTML);
  if(process.env.MESH_DEBUG)console.log(JSON.stringify({out:{...out,html:undefined},posts,dialogs},null,1));
  assert(out.offer.includes('radio-1-20261129-230500.json'));
  for(const piece of ['Meshtastic 2c3d','!0a1b2c3d','HELTEC_V3','29/11/2026','PT2VHF Base (PT2V)','BR_902','ROUTER_LATE','Equipe (canal com chave)','mqtt'])
   assert(out.text.includes(piece),'falta no resumo: '+piece);
  assert(out.warn.includes('campoDoFuturo'));
  assert.equal(out.otherHidden,true);
  assert.equal(out.disabledBefore,true);assert.equal(out.disabledAfter,false);
  assert(out.result.includes('Restauração enviada')&&out.result.includes('transação'));
  const restores=posts.filter(p=>p[0]==='restore').map(p=>p[1]);
  assert.deepEqual(restores[0],{file:'radio-1-20261129-230500.json',source_id:1,token:'t'.repeat(64),confirmed:true,accept_other_radio:false});
  assert.deepEqual(restores[1],{file:'radio-2-20261101-080000.json',source_id:1,token:'o'.repeat(64),confirmed:true,accept_other_radio:true});
  assert(out.rows[0].includes('PT2VHF Base')&&out.rows[0].includes('29/11/2026')&&out.rows[0].includes('Restaurar')&&out.rows[0].includes('Baixar')&&out.rows[0].includes('Apagar'));
  assert(out.otherWarn.includes('outro rádio')&&out.otherWarn.includes('nó diferente'));
  assert.equal(out.otherOnlyConfirm,true);assert.equal(out.otherBoth,false);
  assert(dialogs.some(d=>d.includes('OUTRO rádio')));
  assert.equal(out.download,'radio-1-20261129-230500.json');
  assert.deepEqual(posts.find(p=>p[0]==='delete')[1],{file:'radio-2-20261101-080000.json',confirmed:true});
  assert(dialogs.some(d=>d.includes('Apagar o arquivo de backup')));
  assert(!out.html.includes(SECRET));
  assert.deepEqual(errors,[]);console.log('Chromium UI restaurar configuração #227 OK',JSON.stringify({restores:restores.length,download:out.download}));
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
