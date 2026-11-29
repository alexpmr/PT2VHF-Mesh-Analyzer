/* #223 Chromium: Ferramentas → Atualização de firmware, com API simulada (sem rádio e sem rede). */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8823','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8823/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[],posts=[],dialogs=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>{dialogs.push(d.message());d.accept();});
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body,status=200)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/state',r=>json(r,{success:true,version:'0.6.63',sources:[{id:1,name:'Heltec casa',kind:'serial',enabled:true,config:{port:'COM7'}}],
   connections:{'1':{status:'connected',tx_capable:true}},counts:{},retention:{},system:{}}));
  let phase='idle',polls=0;
  await page.route('**/api/firmware/status',r=>{polls++;
   const done=phase==='running'&&polls>2;
   json(r,{success:true,data:{phase:done?'done':phase==='running'?'flashing':'idle',progress:done?100:60,busy:phase==='running'&&!done,
    message:done?'Firmware 2.7.26.54e0d8d gravado.':'Gravando com esptool em COM7',log:['Baixado e conferido: firmware-heltec-v3-2.7.26.54e0d8d.bin'],error:'',recovery:'segure BOOT'}});});
  const plan=(full)=>({protocol:'meshtastic',target:'heltec-v3',display:'Heltec V3',version:'2.7.26.54e0d8d',platform:'esp32',method:'esptool',chip:'esp32s3',
   erase_all:full,erases_config:full,mode:full?'full':'update',channel:'stable',manual_model:false,
   writes:full?[{name:'firmware-heltec-v3-2.7.26.54e0d8d.factory.bin',offset:'0x0',bytes:1}]:[{name:'firmware-heltec-v3-2.7.26.54e0d8d.bin',offset:'0x10000',bytes:1},{name:'mt-esp32s3-ota.bin',offset:'0x340000',bytes:1}]});
  await page.route('**/api/firmware/check',r=>{const b=JSON.parse(r.request().postData());posts.push(['check',b]);const full=b.mode==='full';
   json(r,{success:true,data:{identity:{source_id:1,protocol:'meshtastic',kind:'serial',connected:true,pio_env:'heltec-v3',hw_model:43,firmware:'2.5.6.abc1234'},
    release:{version:'2.7.26.54e0d8d',channel:'stable',title:'Meshtastic Firmware 2.7.26',notes:'## Bug fixes\n- Lora led rx',page_url:'https://github.com/meshtastic/firmware/releases/tag/v2.7.26.54e0d8d'},
    candidates:[{id:'heltec-v3',label:'Heltec V3 (heltec-v3)',platform:'esp32'}],selected:{id:'heltec-v3',label:'Heltec V3 (heltec-v3)'},manual_model:false,warnings:[],
    newer:true,needs_port:false,token:'t'.repeat(64),recovery:'segure BOOT',plan:plan(full),
    confirmation:'Modelo: Heltec V3 (heltec-v3)\nVersão: 2.5.6.abc1234 → 2.7.26.54e0d8d\n'+(full?'APAGA toda a memória do rádio':'Atualização: mantém a configuração do rádio.')}});});
  await page.route('**/api/firmware/start',r=>{posts.push(['start',JSON.parse(r.request().postData())]);phase='running';polls=0;
   json(r,{success:true,data:{phase:'starting',progress:0,busy:true,message:'Preparando',log:[]}});});
  await page.goto('http://127.0.0.1:8823/mapa');
  await page.waitForFunction(()=>typeof openFirmwareTool==='function'&&state.sources.length===1);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  const out={};
  await page.click('#mapToolsBtn');
  out.tools=await page.evaluate(()=>[...$('mapToolsPanel').querySelectorAll('.verTool')].slice(0,2).map(x=>x.id));
  await page.click('#mapToolFirmware');
  await page.waitForFunction(()=>$('firmwareDialog').open);
  out.source=await page.evaluate(()=>$('fwSource').selectedOptions[0].textContent);
  await page.click('#fwCheckBtn');
  await page.waitForFunction(()=>!$('fwConfirmBox').hidden);
  out.info=await page.evaluate(()=>$('fwInfo').innerText);
  out.notes=await page.evaluate(()=>$('fwNotes').textContent);
  out.confirm=await page.evaluate(()=>$('fwConfirmText').textContent);
  out.disabledBefore=await page.evaluate(()=>$('fwStart').disabled);
  // Apagar tudo exige um aceite a mais.
  await page.selectOption('#fwMode','full');await page.click('#fwCheckBtn');
  await page.waitForFunction(()=>!$('fwAcceptEraseRow').hidden);
  await page.check('#fwConfirmed');
  out.disabledWithoutErase=await page.evaluate(()=>$('fwStart').disabled);
  await page.check('#fwAcceptErase');
  out.disabledAfter=await page.evaluate(()=>$('fwStart').disabled);
  await page.click('#fwStart');
  await page.waitForFunction(()=>$('fwPhase').textContent.startsWith('Concluído'),null,{timeout:10000});
  out.phase=await page.evaluate(()=>$('fwPhase').textContent);
  out.progress=await page.evaluate(()=>$('fwProgress').value);
  if(process.env.MESH_DEBUG)console.log(JSON.stringify({out,posts,dialogs},null,1));
  assert.deepEqual(out.tools,['mapToolGateway','mapToolFirmware']);  // Mesh Gateway (#220) primeiro, firmware logo depois
  assert(out.source.includes('Heltec casa'));
  assert(out.info.includes('2.5.6.abc1234')&&out.info.includes('2.7.26.54e0d8d'));
  assert(out.notes.includes('Lora led rx'));
  assert(out.confirm.includes('2.5.6.abc1234 → 2.7.26.54e0d8d')&&out.confirm.includes('@ 0x10000'));
  assert.equal(out.disabledBefore,true);assert.equal(out.disabledWithoutErase,true);assert.equal(out.disabledAfter,false);
  const start=posts.find(p=>p[0]==='start')[1];
  assert.deepEqual({token:start.token,confirmed:start.confirmed,accept_erase:start.accept_erase,backup_app:start.backup_app,backup_radio:start.backup_radio},
   {token:'t'.repeat(64),confirmed:true,accept_erase:true,backup_app:true,backup_radio:true});
  assert(dialogs[0].includes('Não desconecte o cabo'));
  assert.equal(out.progress,100);
  assert.deepEqual(errors,[]);console.log('Chromium UI firmware #223 OK',JSON.stringify({phase:out.phase}));
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
