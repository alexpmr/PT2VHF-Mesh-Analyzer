/* v0.8.0 em Chromium: mensagem que espera o rádio e sobrevive ao fechar, lista só com conversas, ping,
   configurações prontas, precisão da posição, desenhos dos rádios, camadas do mapa, pacote em movimento,
   previsão × malha e melhor ponto pela cobertura.
   Servidor e banco reais em pasta temporária; relevo sintético e nenhum rádio de verdade. */
const {chromium}=require('playwright');
const {spawn,spawnSync}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
const BASE='http://127.0.0.1:8846',PY=process.env.PYTHON||'python';
const SEED=`
import sys
from pathlib import Path
from mesh_analyzer.database import Database,now_ms
db=Database(Path(sys.argv[1])/"mesh-analyzer.sqlite3")
db.upsert_source({"kind":"serial","name":"Base USB","enabled":False,"config":{"port":"COM99","node_num":0x99999999}})
now=now_ms()
for num,name,hw,lat,lon in ((0x99999999,"Base","HELTEC_V3",-16.10,-47.90),(0x0a0a0a0a,"Alfa","RAK4631",-16.12,-47.90),(0x0b0b0b0b,"Bravo","T_ECHO",-16.13,-47.92),
    (0x0c0c0c0c,"Charlie","TBEAM",-16.125,-47.88),(0x0d0d0d0d,"Delta","STATION_G2",-16.05,-47.90),(0x0e0e0e0e,"Eco","",-16.14,-47.90)):
    db.upsert_node(num,1,now,observed=True,long_name=name,short_name=name[:4],hw_model=hw,latitude=lat,longitude=lon)
def packet(key,num,start,limit):
    with db._db:db._db.execute("INSERT INTO packets(source_id,packet_id,source_packet_key,timestamp_ms,from_node,port,rx_snr,rx_rssi,hop_start,hop_limit,via_mqtt) VALUES(1,?,?,?,?,'TEXT_MESSAGE_APP',5,-95,?,?,0)",(key,key,now-60000,num,start,limit))
packet("a",0x0a0a0a0a,3,3);packet("b",0x0b0b0b0b,3,3);packet("c",0x0c0c0c0c,3,3);packet("d",0x0d0d0d0d,3,3);packet("e",0x0e0e0e0e,3,2)
db.add_message({"source_id":1,"packet_key":"m1","packet_id":"9","timestamp_ms":now-60000,"from_node":0x0a0a0a0a,"to_node":0x99999999,"channel":0,"direction":"rx","text":"Boa tarde","state":"received"})
db.close()
`;
const RUN=`
import math,runpy,sys
from array import array
import mesh_analyzer.survey as s, mesh_analyzer.coverage as c
s.default_fetcher=lambda cache_dir=None: lambda points:[900+200*math.exp(-((la+16.12)**2+(lo+47.90)**2)/0.01**2)+90*math.exp(-((la+16.09)**2+(lo+47.93)**2)/0.01**2) for la,lo in points]
def load(self,key):
    # Plano, com uma serra de leste a oeste entre a base e o nó Delta.
    n=256*2**self.z;grid=array('f')
    for py in range(256):
        lat=math.degrees(math.atan(math.sinh(math.pi*(1-2*(key[1]*256+py+.5)/n))))
        grid.extend([900.0+(300 if -16.08<lat<-16.07 else 0)]*256)
    return grid
c._Raster._load=load
import mesh_analyzer.basemap as b
def offline(url):raise OSError("sem rede")
b.Streets._get=staticmethod(offline)
sys.argv=['launch.py']+sys.argv[1:]
runpy.run_path('launch.py',run_name='__main__')
`;
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const seeded=spawnSync(PY,['-c',SEED,dir],{encoding:'utf8'});assert.equal(seeded.status,0,seeded.stderr);
 let server,browser;
 const start=async()=>{
  server=spawn(PY,['-c',RUN,'--headless','--no-browser','--port','8846','--data-dir',dir],{stdio:'ignore'});
  for(let i=0;i<200;i++){try{if((await fetch(BASE+'/health')).ok)return;}catch{} await new Promise(r=>setTimeout(r,100));}
  assert.fail('HTTP service did not start');
 };
 const stop=()=>new Promise(r=>{server.once('exit',r);server.kill();});
 try{
  await start();
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[],asked=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>{asked.push(d.message());d.accept();});
  const shot=async name=>{if(process.env.MESH_SHOTS)await page.screenshot({path:path.join(process.env.MESH_SHOTS,name+'.png')});};
  if(process.env.MESH_LEAFLET_PATH)for(const [ext,type] of [['js','text/javascript'],['css','text/css']])
   await page.route('**/leaflet.'+ext,r=>r.fulfill({contentType:type,headers:{'Access-Control-Allow-Origin':'*'},body:fs.readFileSync(process.env.MESH_LEAFLET_PATH.replace(/js$/,ext),'utf8')}));
  await page.route(/tile\.|arcgisonline/,r=>r.fulfill({status:204,body:''}));
  const json=(r,body)=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/devices/detected',r=>json(r,{success:true,data:[]}));
  await page.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));
  const quiet=()=>page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}try{closeOfficialSiteNotice();}catch(e){}});
  const ALFA=0x0a0a0a0a,BASE_NODE=0x99999999,DELTA=0x0d0d0d0d;

  // 1) A lista mostra só as conversas; "+ Nova conversa" mostra os outros nós.
  await page.goto(BASE+'/mensagens');
  await page.waitForSelector('[data-chat="node:'+ALFA+'"]');await quiet();
  const chats=()=>page.evaluate(()=>[...document.querySelectorAll('#viewMessages [data-chat^="node:"]')].map(x=>Number(x.dataset.chat.slice(5))));
  assert.deepEqual(await chats(),[ALFA]);
  await page.click('#newChat');
  await page.waitForFunction(()=>document.querySelectorAll('#viewMessages [data-chat^="node:"]').length>=5);
  await page.click('#newChat');
  await page.waitForFunction(()=>document.querySelectorAll('#viewMessages [data-chat^="node:"]').length===1);

  // 2) Sem rádio ligado a mensagem é aceita, fica gravada e continua esperando depois de fechar o programa.
  await page.click('[data-chat="node:'+ALFA+'"]');
  await page.fill('#messageText','Estou sem rádio agora');
  await page.click('#messageSend');
  await page.waitForFunction(()=>/esperando o rádio/.test(document.querySelector('#bubbles').textContent));
  await shot('esperando');
  await stop();await start();
  await page.goto(BASE+'/mensagens');await page.waitForSelector('[data-chat="node:'+ALFA+'"]');await quiet();
  await page.click('[data-chat="node:'+ALFA+'"]');
  await page.waitForFunction(()=>/Estou sem rádio agora/.test(document.querySelector('#bubbles').textContent)&&/esperando o rádio/.test(document.querySelector('#bubbles').textContent));
  const kept=await page.evaluate(async()=>(await (await fetch('/api/messages')).json()).data.filter(m=>m.direction==='tx').map(m=>[m.state,m.tries]));
  assert.deepEqual(kept,[['waiting_radio',0]]);
  // O contador avisa quando o texto vai em blocos.
  await page.fill('#messageText','palavra '.repeat(60));
  assert.match(await page.evaluate(()=>document.querySelector('.composer').textContent),/3/);
  await page.fill('#messageText','');

  // 3) Desenho do rádio na lista de nós e nos detalhes.
  await page.click('[data-view=nodes]');
  await page.waitForSelector('#nodesRows .hwCell svg');
  assert.equal(await page.locator('#nodesRows .hwCell svg').count(),5,'o nó sem modelo não tem desenho');
  await shot('nos');
  await page.evaluate(n=>showNode(nodes.find(x=>x.node_num===n)),DELTA);
  await page.waitForSelector('.hwBig svg');await shot('detalhes');
  await page.evaluate(()=>closeNodeDetails());

  // 4) Mapa: camadas de análise ligadas de fábrica, e o pacote anda pelo trecho conhecido.
  await page.click('[data-view=map]');
  await page.waitForFunction(()=>map&&nodes.length>=6&&window._preferencesLoaded);
  assert.deepEqual(await page.evaluate(()=>[$('mapCoverage').checked,$('mapRoutes').checked,$('mapMeshcorePaths').checked,$('mapRadar').checked,$('mapInsightHours').value]),[true,true,true,false,'0']);
  await page.evaluate(()=>map.setView([-16.10,-47.90],12,{animate:false}));
  const moved=await page.evaluate(async([a,b])=>{
   $('mapAnimateNodes').checked=true;movePacket({trails:[[a,b]]},'#63b9fb','teste');
   const at=async ms=>{await new Promise(r=>setTimeout(r,ms));let found=null;map.eachLayer(l=>{if(l.options?.className==='movingPacket')found=l.getLatLng();});return found&&[found.lat,found.lng];};
   return [await at(120),await at(250)];},[ALFA,BASE_NODE]);
  assert(moved[0]&&moved[1]&&moved[1][0]>moved[0][0],'o ponto anda de Alfa para a Base: '+JSON.stringify(moved));

  // 5) Previsão × malha: o nó atrás da serra foi ouvido direto, e a previsão dizia que não.
  await page.evaluate(()=>openCoverageTool());
  await page.waitForSelector('#coverageRun',{state:'attached'});
  await page.evaluate(n=>{mapTool.params.max_km=10;setCoverageTx([-16.10,-47.90],n);return runCoverage();},BASE_NODE);
  await page.waitForFunction(()=>mapTool.result?.check,null,{timeout:60000});
  const check=await page.evaluate(()=>{const c=mapTool.result.check;return {right:c.right,compared:c.compared,wrong:c.wrong_heard.map(x=>x.node_num),silent:c.wrong_silent.length+c.right_silent.length,marks:document.querySelectorAll('.coverageSeen').length,text:$('coverageCheck').textContent};});
  assert.deepEqual([check.wrong,check.compared,check.silent,check.marks],[[DELTA],5,1,5],JSON.stringify(check));
  assert(check.text.includes(check.right+' / 5'));
  await page.locator('#coverageCheck').scrollIntoViewIfNeeded();await shot('previsao');
  // O PDF sai do resultado da tela, mesmo com um campo já mudado.
  const pdf=await page.evaluate(async()=>{mapTool.params.max_km=55;let sent=null;const old=csrfFetch;csrfFetch=(u,o)=>{sent=JSON.parse(o.body);return old(u,o);};
   let saved=null;savePdfBlob=async b=>{saved=b.size;};$('coveragePdf').onclick({target:$('coveragePdf')});
   for(let i=0;i<200&&!saved;i++)await new Promise(r=>setTimeout(r,50));csrfFetch=old;return {km:sent.params.max_km,node:sent.node,saved};});
  assert.equal(pdf.km,10);assert.equal(pdf.node,BASE_NODE);assert(pdf.saved>5000);

  // 6) Melhor ponto: ordem pela cobertura, com área e nós.
  await page.evaluate(()=>{closeMapTool();return openSurveyTool({name:'x',count:5,polygon:[[-16.16,-47.98],[-16.16,-47.86],[-16.05,-47.86],[-16.05,-47.98]],reference:null});});
  await page.waitForFunction(()=>mapTool?.result?.points?.length>=2,null,{timeout:60000});
  const best=await page.evaluate(()=>({order:mapTool.result.order,ranks:mapTool.result.points.map(p=>p.rank),area:mapTool.result.points.every(p=>p.covered_km2>0),reached:mapTool.result.points[0].nodes_reached}));
  assert.equal(best.order,'coverage');assert.deepEqual(best.ranks,best.ranks.slice().sort((a,b)=>a-b));assert(best.area&&best.reached>=4);
  await shot('melhor-ponto');
  await page.evaluate(()=>closeMapTool());

  // 7) Ping com janela própria, precisão da posição e configurações prontas: rádio simulado daqui em diante.
  await page.route(/\/api\/state(\?|$)/,async r=>{let body;try{body=await (await r.fetch()).json();}catch(e){return r.abort().catch(()=>{});}
   body.sources=[{id:1,kind:'serial',name:'Base USB',enabled:true,config:{}}];body.connections={'1':{status:'connected',tx_capable:true,local_node_num:BASE_NODE}};json(r,body);});
  let ping='awaiting_reply';const posts=[];
  await page.route('**/api/queries/send',r=>{posts.push(JSON.parse(r.request().postData()));json(r,{success:true,data:{request_id:'p1'}});});
  await page.route(/\/api\/queries\?/,r=>json(r,{success:true,data:posts.length?[{request_id:'p1',kind:'ping',state:ping,created_ms:Date.now(),elapsed_ms:ping==='replied'?2400:null}]:[]}));
  await page.route(/\/api\/channels(\?|$)/,r=>json(r,{success:true,channels:[{index:0,name:'',role:'PRIMARY',encryption:'default',precision:32,public:true},{index:1,name:'Grupo',role:'SECONDARY',encryption:'custom',precision:0,public:false}]}));
  await page.route('**/api/channels/precision',r=>{posts.push(JSON.parse(r.request().postData()));json(r,{success:true,channels:[]});});
  await page.route('**/api/device/config*',r=>json(r,{success:true,data:{firmware:'2.8.0',editable_sections:{},sections:{}}}));
  let plan={revision:'r1',steps:[{group:'device',name:'role',label:'Papel',from:'CLIENT_BASE',to:'CLIENT'}],notes:['region_kept']};
  await page.route('**/api/device/ready',r=>json(r,{success:true,data:plan}));
  await page.route('**/api/device/apply',r=>{posts.push(JSON.parse(r.request().postData()));json(r,{success:true,steps:[{group:'device',state:'enviado'}]});});
  await page.click('[data-view=nodes]');
  await page.waitForFunction(()=>state.connections?.['1']?.status==='connected');
  await page.evaluate(n=>openNodeContext(n,300,200),ALFA);
  await page.click('[data-node-action="query-ping"]');
  await page.waitForSelector('#nodeQueryDialog progress');
  assert.equal(posts[0].kind,'ping');ping='replied';
  await page.waitForFunction(()=>/2,4 s/.test(document.getElementById('nodeQueryDialog').textContent));
  await shot('ping');await page.click('[data-query-close]');
  await page.click('[data-view=messages]');await page.evaluate(()=>openChannelManager());
  await page.waitForSelector('[data-chan-precision="0"]');await shot('precisao');
  assert.match(await page.locator('dialog.messageContextDialog').last().textContent(),/a chave é pública/);
  await page.selectOption('[data-chan-precision="0"]','14');
  await page.waitForTimeout(300);
  const sent=posts.find(p=>'bits' in p);assert(sent&&sent.index===0&&sent.bits===14,JSON.stringify(posts));
  await page.evaluate(()=>document.querySelectorAll('dialog[open]').forEach(d=>d.close()));
  await page.goto(BASE+'/configuracoes/dispositivo');
  await page.waitForFunction(()=>[...document.querySelectorAll('#loraSource option')].some(o=>o.value==='1'));await quiet();
  await page.evaluate(()=>{$('loraSource').value='1';$('loraSource').dispatchEvent(new Event('change'));$('loraRead').onclick();});
  await page.waitForSelector('#readySetups [data-ready="with_me"]',{state:'attached'});
  await page.evaluate(()=>{let e=$('readySetups');while(e){if(e.dataset?.settingsPane&&typeof selectSettingsTab==='function')selectSettingsTab(e.dataset.settingsPane);e=e.parentElement;}});
  await shot('prontas');
  await page.evaluate(()=>document.querySelector('[data-ready="with_me"]').click());
  await page.waitForFunction(()=>/device: enviado/.test($('loraStatus').textContent));
  assert.match(asked.at(-1),/CLIENT_BASE → CLIENT/);assert.match(asked.at(-1),/região foi mantida/);
  assert.deepEqual(posts.at(-1).changes,{device:{role:'CLIENT'}});

  // 8) Nos outros idiomas nada do que é novo fica em português.
  for(const lang of ['en','es','de','fr','it','pl','ms','tr']){
   const left=await page.evaluate(l=>{applyLanguage(l);const out=[];
    for(const k of ['+ Nova conversa','esperando o rádio','Previsão comparada com a malha','Área coberta','Configurações prontas','Usar e recalcular','Pedir mensagens guardadas','Nós recebidos do rádio'])if(!(k in I18N[l]))out.push(k);
    return out;},lang);
   assert.deepEqual(left,[],lang);
  }
  await page.evaluate(()=>applyLanguage('en'));
  await page.waitForFunction(()=>/Ready-made setups/.test($('readySetups').textContent)&&/With me/.test($('readySetups').textContent));
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log('UI v0.8.0 OK: mensagem que espera o rádio, conversas, desenhos, mapa, previsão, melhor ponto, ping, precisão e configurações prontas.');
 }finally{
  if(browser)await browser.close();
  if(server)server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
