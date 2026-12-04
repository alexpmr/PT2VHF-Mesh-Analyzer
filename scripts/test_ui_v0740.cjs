/* #260 no Chrome real: Ver → Enlaces RF e Enlaces MQTT separados, e legenda das duas linhas. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const base=process.env.MESH_UI_URL||'http://127.0.0.1:8831';
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=process.env.MESH_UI_URL?null:spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8831','--data-dir',dir],{stdio:'ignore'});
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
   const ts=Date.now(),at={observations:1,last_seen_ms:ts,source_id:1};
   nodes=[1,2,3].map(n=>({node_num:n,long_name:'Nó '+n,latitude:-15,longitude:-48+n,last_seen_ms:ts}));
   links=[{...at,a:1,b:2,quality:'confirmed_direct_rf'},{...at,a:2,b:3,quality:'mqtt_reported_non_rf'}];
   communications=[{...at,from_node:1,to_node:3,transport:'radio'},{...at,from_node:3,to_node:1,transport:'mqtt'}];
   $('showMapNodes').checked=true;$('mapIdentifiedOnly').checked=false;$('mapWindow').value='all';$('mapMinObservations').value=1;$('mapSearchInput').value='';
   const draw=(rf,mqtt)=>{$('showMapLinks').checked=rf;$('showMapMqttLinks').checked=mqtt;renderMap();
     return linkLayer.getLayers().map(l=>l.options.dashArray?'mqtt':'rf').sort().join(',');};
   const out={both:draw(true,true),rfOnly:draw(true,false),mqttOnly:draw(false,true),none:draw(false,false)};
   out.reasons=$('mapMissingLinkInfo').textContent;
   out.counts=[$('mapLinksCount').textContent,$('mapMqttLinksCount').textContent];
   out.labels=['showMapLinks','showMapMqttLinks'].map(id=>$(id).parentElement.textContent.replace(/\d+/,'').trim());
   // Cada caixa guarda a própria escolha.
   $('showMapLinks').checked=true;$('showMapMqttLinks').checked=false;$('showMapMqttLinks').dispatchEvent(new Event('change'));
   out.afterMqttOff=linkLayer.getLayers().length;
   out.snapshot=[mapPreferenceSnapshot().showMapMqttLinks,mapPreferenceSnapshot().mapShowLinksSetting];
   out.stored=JSON.parse(localStorage.getItem('mesh.map.controls')).showMapMqttLinks;
   // Selecionar tudo / Remover tudo alcançam as duas.
   $('mapHideAll').click();out.hideAll=[$('showMapLinks').checked,$('showMapMqttLinks').checked];
   $('mapShowAll').click();out.showAll=[$('showMapLinks').checked,$('showMapMqttLinks').checked];
   // Configurações → "Mostrar linhas" continua valendo para todas as linhas.
   $('mapShowLinksSetting').checked=false;$('mapShowLinksSetting').dispatchEvent(new Event('change',{bubbles:true}));
   out.settingOff=[$('showMapLinks').checked,$('showMapMqttLinks').checked];
   $('mapShowLinksSetting').checked=true;$('mapShowLinksSetting').dispatchEvent(new Event('change',{bubbles:true}));
   out.settingOn=[$('showMapLinks').checked,$('showMapMqttLinks').checked];
   // Legenda: amostras seguem as cores escolhidas nas Configurações.
   $('mapRfColor').value='#00ff00';$('mapInternetColor').value='#ff00ff';renderMap();
   $('mapLegend').open=true;
   const line=id=>{const s=getComputedStyle($(id));return [s.borderTopStyle,s.borderTopColor,$(id).getBoundingClientRect().width>=16];};
   out.legend=[line('legendRfLine'),line('legendMqttLine')];
   out.legendText=$('mapLegend').textContent;
   return out;
  });
  assert.equal(r.both,'mqtt,mqtt,rf,rf');assert.equal(r.rfOnly,'rf,rf');assert.equal(r.mqttOnly,'mqtt,mqtt');assert.equal(r.none,'');
  assert(r.reasons.includes('Ver → Enlaces RF desligado: 2')&&r.reasons.includes('Ver → Enlaces MQTT desligado: 2'),r.reasons);
  assert.deepEqual(r.counts,['2','2']);
  assert.deepEqual(r.labels,['Enlaces RF','Enlaces MQTT']);
  assert.equal(r.afterMqttOff,2);assert.deepEqual(r.snapshot,[false,true]);assert.equal(r.stored,false);
  assert.deepEqual(r.hideAll,[false,false]);assert.deepEqual(r.showAll,[true,true]);
  assert.deepEqual(r.settingOff,[false,false]);assert.deepEqual(r.settingOn,[true,true]);
  assert.deepEqual(r.legend,[['solid','rgb(0, 255, 0)',true],['dashed','rgb(255, 0, 255)',true]]);
  assert(r.legendText.includes('Linha contínua: Enlace RF')&&r.legendText.includes('Linha tracejada: Enlace MQTT'),r.legendText);
  assert.deepEqual(errors,[]);console.log('Chromium UI #260 OK',JSON.stringify(r));
 }finally{if(browser)await browser.close();if(server)server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
