/* v0.7.5 no Chrome real: #256 botão Apresentação (tela cheia) e #262 token de segurança vencido. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const base=process.env.MESH_UI_URL||'http://127.0.0.1:8832';
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=process.env.MESH_UI_URL?null:spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8832','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch(base+'/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:950}}),errors=[];
  page.on('pageerror',e=>errors.push(String(e)));
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  await page.goto(base+'/mapa');
  await page.waitForFunction(()=>typeof renderMap==='function'&&map!==null);
  await page.evaluate(()=>{refreshAll=async()=>{};});
  const r=await page.evaluate(async()=>{
   await setView('map');
   const out={},b=$('mapPresent');
   // #256: posição, rótulo e ícone.
   out.order=[b.previousElementSibling.id,b.nextElementSibling.id];
   out.label=b.textContent.trim();out.icon=Boolean(b.querySelector('svg'));
   out.visible=b.getBoundingClientRect().width>40;
   // No navegador: pede tela cheia à página.
   const calls=[];
   document.documentElement.requestFullscreen=async()=>{calls.push('entrar');};
   b.click();await new Promise(r=>setTimeout(r,50));
   out.browser=calls.slice();out.toast=$('toast').style.display;
   // Na janela do aplicativo: quem amplia é a janela; Esc sai.
   let full=false;
   window.pywebview={api:{toggle_fullscreen:async()=>{calls.push('janela');full=!full;return {fullscreen:full};}}};
   b.click();await new Promise(r=>setTimeout(r,50));
   out.appOn=b.getAttribute('aria-pressed');
   return out;
  });
  assert.deepEqual(r.order,['mapFit','mapRefresh']);assert.equal(r.label,'Apresentação');assert(r.icon&&r.visible);
  assert.deepEqual(r.browser,['entrar']);assert.notEqual(r.toast,'block');
  assert.equal(r.appOn,'true');
  // Com um diálogo aberto, o Esc fecha o diálogo e a tela cheia continua.
  await page.evaluate(()=>{window.pywebviewSaved=window.pywebview;openSupport();});
  await page.keyboard.press('Escape');
  const withDialog=await page.evaluate(()=>[$('supportDialog').classList.contains('open'),$('mapPresent').getAttribute('aria-pressed')]);
  assert.deepEqual(withDialog,[false,'true']);
  // Cada Esc fecha um diálogo que ainda esteja aberto (no primeiro uso há o de boas-vindas); o seguinte sai da tela cheia.
  let pressed='true';
  for(let i=0;i<5&&pressed==='true';i++){
   await page.keyboard.press('Escape');await page.waitForTimeout(150);
   pressed=await page.evaluate(()=>$('mapPresent').getAttribute('aria-pressed'));
  }
  assert.equal(pressed,'false','Esc sai da tela cheia na janela do aplicativo');
  assert.equal(await page.evaluate(()=>document.querySelectorAll('.open[role=dialog]').length),0);
  // #262: token vencido (o aplicativo reiniciou com a página aberta) é trocado sem erro para o usuário.
  const t=await page.evaluate(async()=>{
   delete window.pywebview;
   const before=csrf;csrf='token-de-antes-de-reiniciar';
   const saved=await api('/api/preferences/map',mapPreferenceSnapshot());
   const out={success:saved.success,recovered:csrf===before};
   applyLanguage('en',false);
   out.en=[$('mapPresent').textContent.trim(),$('mapPresent').title];
   return out;
  });
  assert.equal(t.success,true);assert.equal(t.recovered,true);
  assert.deepEqual(t.en,['Presentation','Full screen. Press Esc or the same button to exit.']);
  assert.deepEqual(errors,[]);console.log('Chromium UI v0.7.5 OK',JSON.stringify({...r,...t}));
 }finally{if(browser)await browser.close();if(server)server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
