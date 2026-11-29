/* #220 Chromium regression: Mesh Gateway como primeiro item de Ferramentas, rota antiga e indicador. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8813','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8813/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const errors=[],dialogs=[];
  const json=(r,body)=>r.fulfill({contentType:'application/json',body:JSON.stringify(body)});
  const open=async url=>{
   const p=await browser.newPage({viewport:{width:1400,height:900}});
   p.on('pageerror',e=>errors.push(String(e)));
   p.on('dialog',d=>{dialogs.push(d.message());d.dismiss();});
   if(process.env.MESH_LEAFLET_PATH)await p.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
   await p.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
   await p.goto(url,{waitUntil:'domcontentloaded'});
   return p;
  };
  let page;
  const out={};

  // 1. O endereço antigo leva à tela nova.
  page=await open('http://127.0.0.1:8813/configuracoes/ponte');
  await page.waitForFunction(()=>typeof openMeshGateway==='function'&&$('viewGateway').classList.contains('active'));
  await page.evaluate(()=>{firstRunDialogChecked=true;dismissFirstRunDialog();});
  out.redirect=await page.evaluate(()=>location.pathname);
  assert.equal(out.redirect,'/ferramentas/mesh-gateway');
  assert.equal(await page.evaluate(()=>$('viewSettings').classList.contains('active')),false);
  assert.equal(await page.locator('.settingsTab[data-panel="bridge"]').count(),0);
  assert.equal(await page.locator('#viewGateway h2').innerText(),'Mesh Gateway');
  await page.waitForFunction(()=>$('bridgeState').textContent.trim()&&$('bridgeState').textContent!=='Carregando…');
  out.state=(await page.locator('#bridgeState').innerText()).split('\n')[0];

  // 2. Primeiro item do menu Ferramentas abre a tela.
  page=await open('http://127.0.0.1:8813/mapa');
  await page.waitForFunction(()=>typeof openMeshGateway==='function'&&view==='map');
  await page.evaluate(()=>{firstRunDialogChecked=true;dismissFirstRunDialog();});
  await page.click('#mapToolsBtn');
  out.firstTool=await page.evaluate(()=>{const head=document.querySelector('#mapToolsPanel .verHead');return head.nextElementSibling.id;});
  assert.equal(out.firstTool,'mapToolGateway');
  out.firstToolText=await page.locator('#mapToolGateway').innerText();
  assert.match(out.firstToolText,/Mesh Gateway/);
  assert.match(out.firstToolText,/ponte Meshtastic ⇄ MeshCore/);
  await page.click('#mapToolGateway');
  await page.waitForFunction(()=>view==='gateway');
  assert.equal(await page.evaluate(()=>location.pathname),'/ferramentas/mesh-gateway');
  assert.equal(await page.evaluate(()=>$('mapToolsPanel').hidden),true);
  assert.equal(await page.evaluate(()=>$('mapToolsBtn').classList.contains('active')),true);
  assert.equal(await page.locator('#bridgeEnabled').isVisible(),true);
  assert.equal(await page.locator('#bridgeRoutes').isVisible(),true);
  assert.equal(await page.locator('#bridgeLimits').isVisible(),true);
  assert.equal(await page.locator('#bridgeLog').count(),1);

  // 3. Indicador do topo leva ao Mesh Gateway.
  await page.evaluate(()=>{setView('map');state.bridge={enabled:true,running:true,counters:{relayed:2},radios:{}};updateBridgeIndicator();});
  assert.equal(await page.locator('#bridgeStatus').isVisible(),true);
  out.pillTitle=await page.locator('#bridgeStatus').getAttribute('title');
  assert.match(out.pillTitle,/Clique para abrir Ferramentas → Mesh Gateway\./);
  await page.click('#bridgeStatus');
  await page.waitForFunction(()=>view==='gateway');
  await page.evaluate(()=>setView('map'));
  await page.focus('#bridgeStatus');await page.keyboard.press('Enter');
  await page.waitForFunction(()=>view==='gateway');

  // 4. Aviso de canal público continua antes de salvar (o diálogo é recusado: nada é gravado).
  await page.evaluate(()=>{bridgeDraft=[{type:'group',a:[{ep:'meshtastic',ch:'0'},{ep:'meshcore',ch:'0'}]}];renderBridgeRoutes();$('bridgeEnabled').checked=true;});
  await page.click('#bridgeForm button[type="submit"]');
  await page.waitForTimeout(300);
  out.dialogs=dialogs.length;
  assert.equal(dialogs.length,1);
  assert.match(dialogs[0],/canal 0, que normalmente é o canal público/);

  // 5. Configurações continua abrindo nas outras abas.
  page=await open('http://127.0.0.1:8813/configuracoes/alertas');
  await page.waitForFunction(()=>typeof openMeshGateway==='function'&&$('settingsAlerts').classList.contains('active'));
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify(out));
 }catch(e){console.error(e);process.exitCode=1;}
 finally{if(browser)await browser.close();server.kill();}
})();
