/* Seletor de idioma no cabeçalho, no Chrome real: bandeira e nome, menu, troca, gravação e teclado. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const base=process.env.MESH_UI_URL||'http://127.0.0.1:8833';
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=process.env.MESH_UI_URL?null:spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8833','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch(base+'/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[];
  page.on('pageerror',e=>errors.push(String(e)));
  await page.goto(base+'/mapa');
  await page.waitForFunction(()=>typeof applyLanguage==='function'&&window._themeFromSQLite===true);
  await page.evaluate(()=>{for(const d of document.querySelectorAll('[role=dialog].open'))d.classList.remove('open');});
  const state=()=>page.evaluate(()=>({
   label:$('langCurrent').textContent.trim(),title:$('langCurrent').title,open:!$('langMenu').hidden,
   expanded:$('langCurrent').getAttribute('aria-expanded'),
   checked:[...document.querySelectorAll('.langOption')].filter(b=>b.getAttribute('aria-checked')==='true').map(b=>b.dataset.lang),
   nav:document.querySelector('.navbtn[data-view="settings"]').textContent.trim(),select:$('systemLanguage').value,
   inHeader:Boolean($('langSwitch').closest('header')),visible:$('langCurrent').getBoundingClientRect().width>20}));
  const s0=await state();
  assert.deepEqual(s0,{label:'Português (Brasil)▾',title:'Trocar idioma',open:false,expanded:'false',checked:['pt'],
   nav:'Configurações',select:'pt',inHeader:true,visible:true});
  // Abre, troca para inglês e fecha.
  await page.click('#langCurrent');
  assert.equal((await state()).open,true);
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.lang),'pt','o foco vai para o idioma atual');
  await page.click('.langOption[data-lang="en"]');
  await page.waitForFunction(()=>document.documentElement.lang==='en');
  const s1=await state();
  assert.deepEqual(s1,{label:'English▾',title:'Change language',open:false,expanded:'false',checked:['en'],
   nav:'Settings',select:'en',inHeader:true,visible:true});
  // Gravado no servidor: vale ao reabrir.
  await page.waitForFunction(async()=>(await (await fetch('/api/state')).json()).system.language==='en');
  await page.reload();
  await page.waitForFunction(()=>window._themeFromSQLite===true);
  assert.equal((await state()).label,'English▾');
  // Esc fecha o menu sem trocar o idioma; clique fora também fecha.
  await page.click('#langCurrent');
  await page.keyboard.press('Escape');
  assert.equal((await state()).open,false);
  assert.equal(await page.evaluate(()=>document.activeElement.id),'langCurrent');
  await page.click('#langCurrent');
  await page.mouse.click(700,600);
  assert.equal((await state()).open,false);
  // Teclado: setas e Enter.
  await page.click('#langCurrent');
  await page.keyboard.press('ArrowDown');
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.lang),'es');
  await page.keyboard.press('Enter');
  await page.waitForFunction(()=>document.documentElement.lang==='es');
  assert.deepEqual((await state()).checked,['es']);
  // Fica na linha do logotipo, à direita, e o menu abre dentro da tela.
  const spot=await page.evaluate(()=>{const b=$('langCurrent').getBoundingClientRect(),logo=document.querySelector('header .logo').getBoundingClientRect();
   $('langCurrent').click();const m=$('langMenu').getBoundingClientRect();$('langCurrent').click();
   return {sameRow:b.top<logo.bottom,right:innerWidth-b.right<40,menuInside:m.left>=0&&m.right<=innerWidth};});
  assert.deepEqual(spot,{sameRow:true,right:true,menuInside:true});
  // Idiomas novos: nove no menu, que cabe na tela; o alemão traduz a navegação; todos cobrem o inglês.
  await page.click('#langCurrent');
  await page.click('.langOption[data-lang="de"]');
  await page.waitForFunction(()=>document.documentElement.lang==='de');
  const more=await page.evaluate(()=>{$('langCurrent').click();const m=$('langMenu').getBoundingClientRect();$('langCurrent').click();
   return {count:document.querySelectorAll('.langOption').length,menuInside:m.bottom<=innerHeight,
    nav:document.querySelector('.navbtn[data-view="settings"]').textContent.trim(),label:$('langCurrent').textContent.trim(),
    missing:['de','fr','it','pl','ms','tr'].map(l=>Object.keys(I18N.en).filter(k=>!(k.trim() in I18N[l])).length)};});
  assert.deepEqual(more,{count:9,menuInside:true,nav:'Einstellungen',label:'Deutsch▾',missing:[0,0,0,0,0,0]});
  // Tela estreita: só a bandeira, com o nome no título.
  await page.setViewportSize({width:700,height:800});
  const narrow=await page.evaluate(()=>({label:getComputedStyle(document.querySelector('#langCurrent .langLabel')).display,
   right:$('langCurrent').getBoundingClientRect().right<=innerWidth}));
  assert.deepEqual(narrow,{label:'none',right:true});
  await page.evaluate(async()=>{await api('/api/system/settings',{language:'pt'});applyLanguage('pt');});
  assert.deepEqual(errors,[]);
  console.log('Chromium UI seletor de idioma OK',JSON.stringify({s0,s1,narrow}));
 }finally{if(browser)await browser.close();if(server)server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
