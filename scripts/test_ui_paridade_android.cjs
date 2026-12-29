/* Novidades do Android no PC, em Chromium: reações, novas tentativas, room server, administração
   e ajustes MeshCore, rota com SNR e o mapa dela.
   API real em pasta temporária; rádios, nós, mensagens e respostas da malha simulados. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
const BASE='http://127.0.0.1:8843';
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8843','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<150;i++){try{ready=(await fetch(BASE+'/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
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
  const json=(r,body)=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));
  await page.route(/\/api\/state(\?|$)/,async r=>{let body;try{body=await (await r.fetch()).json();}catch(e){return r.abort().catch(()=>{});}
   body.sources=[{id:1,kind:'serial',name:'USB',enabled:true,config:{}},{id:2,kind:'serial',name:'MeshCore USB',enabled:true,config:{protocol:'meshcore'}}];
   body.connections={'1':{status:'connected',tx_capable:true},'2':{status:'connected',tx_capable:true}};json(r,body);});
  const ALFA=0x0a0a0a0a,MEIO=0x0b0b0b0b,SALA=0x0c0c0c0c,MARIA=0x0d0d0d0d,OWN=0x99999999;
  const node=(num,name,more={})=>({node_num:num,node_id:'!'+num.toString(16).padStart(8,'0'),long_name:name,short_name:name.slice(0,4),
   last_seen_ms:Date.now(),favorite:false,favorite_pending_source_ids:[],favorite_source_ids:[],aliases:[],source_ids:[1],...more});
  const nodes=[node(ALFA,'Alfa',{latitude:-15.7,longitude:-47.9}),node(MEIO,'Meio',{latitude:-15.75,longitude:-47.95}),
   node(SALA,'Sala Brasília',{hw_model:'MeshCore Room server',source_ids:[2]}),node(MARIA,'Maria',{hw_model:'MeshCore Companion',source_ids:[2]}),
   node(OWN,'Base',{latitude:-15.8,longitude:-48})];
  await page.route(/\/api\/nodes(\?|$)/,r=>json(r,{success:true,data:nodes}));
  const t0=Date.now()-600e3;
  const rows=[
   {id:1,source_id:1,timestamp_ms:t0,from_node:ALFA,to_node:OWN,channel:0,direction:'rx',text:'Boa tarde',state:'received',
    reactions:[{emoji:'👍',count:2,nodes:[ALFA,OWN],own:true}]},
   {id:2,source_id:1,timestamp_ms:t0+1000,from_node:OWN,to_node:ALFA,channel:0,direction:'tx',text:'Chegou?',state:'sending',tries:2,next_try_ms:Date.now()+300e3,reactions:[]},
   {id:3,source_id:2,timestamp_ms:t0+2000,from_node:SALA,to_node:OWN,channel:0,direction:'rx',text:'Oi, sala',state:'received',author_node:MARIA,reactions:[]}];
  await page.route(/\/api\/messages(\?|$)/,r=>json(r,{success:true,data:rows.slice().reverse()}));
  const posts=[];
  for(const what of ['react','retry'])await page.route('**/api/messages/'+what,r=>{posts.push([what,JSON.parse(r.request().postData())]);
   if(what==='retry')rows[1].next_try_ms=null;else rows[0].reactions.push({emoji:'🎉',count:1,nodes:[OWN],own:true});json(r,{success:true});});
  // MeshCore: logado como administrador só depois do login simulado.
  const overview={success:true,connected:true,source_id:2,logins:{},automation:{config:{enabled:false,targets:[]},with_password:[],auto_rooms:[]},self:{},device:{},
   paths:[],path_changes:[],stale:[],collisions:[],by_type:{},occupancy:{}};
  await page.route('**/api/meshcore',r=>json(r,overview));
  const fields=[{name:'name',label:'Nome',group:'Identificação',type:'text'},{name:'repeat',label:'Retransmitir pacotes',group:'Encaminhamento',type:'switch'},
   {name:'loop.detect',label:'Detecção de laços',group:'Encaminhamento',type:'choice',options:[['off','Desligada'],['minimal','Mínima']]}];
  const values={name:'Sala Brasília',repeat:'on'},actions=[];
  await page.route('**/api/meshcore/action',r=>{
   const b=JSON.parse(r.request().postData());actions.push(b);let data={};
   if(b.action==='login')overview.logins[String(SALA)]={is_admin:b.password==='mestre'};
   if(b.action==='admin_fields')data={fields,login:overview.logins[String(SALA)]||null};
   if(b.action==='admin_read')data=b.field in values?{supported:true,value:values[b.field]}:{supported:false};
   if(b.action==='admin_write')data={supported:true,value:values[b.field]=b.value,confirmed:true};
   if(b.action==='admin_action')data={reply:'v1.10.0'};
   if(b.action==='settings')data={model:'Heltec V3',firmware:'1.10.0',bandwidths:[62.5,125,250],max_tx_power:22,values:{name:'Base',latitude:-15.8,longitude:-48,
    adv_loc_policy:0,radio_freq:910.525,radio_bw:62.5,radio_sf:7,radio_cr:5,tx_power:20,telemetry_mode_base:1,telemetry_mode_loc:0,telemetry_mode_env:0,auto_add:true,multi_acks:0,path_hash_mode:0}};
   if(b.action==='settings_save')data={ok:true,checked:true,results:Object.keys(b.changes).map(field=>({field,state:'confirmed'}))};
   json(r,{success:true,data});});
  await page.route(/\/api\/queries\?/,r=>json(r,{success:true,data:[{request_id:'q1',kind:'traceroute',state:'replied',created_ms:Date.now(),response:{},
   route_detail:{towards:[{node:OWN,snr_db:null},{node:MEIO,snr_db:6.25},{node:ALFA,snr_db:-3.5}],back:[]}}]}));

  await page.goto(BASE+'/mensagens');
  await page.waitForFunction(()=>document.querySelectorAll('#contacts [data-chat]').length>=2);
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});

  // 1) Reações no balão e o seletor no menu da mensagem.
  await page.click('[data-chat="node:'+ALFA+'"]');
  await page.waitForSelector('#bubbles [data-react="👍"].own');
  assert.equal(await page.textContent('#bubbles [data-react="👍"]'),'👍 2');
  await page.locator('#bubbles [data-msg-index]').first().click();
  await shot('reacoes');
  for(const id of ['messageRetryAction','messageRetryNowAction','messageStopAction'])assert(!await page.isVisible('#'+id),id+' não vale para mensagem recebida');
  await page.click('#messageReactPick [data-pick="🎉"]');
  await page.waitForSelector('#bubbles [data-react="🎉"]');
  assert.deepEqual(posts,[['react',{message_id:1,emoji:'🎉'}]]);

  // 2) Mensagem que vai de novo sozinha: aviso no balão e parar.
  const retry=await page.textContent('#bubbles .msgRetry');
  assert.match(retry,/tenta de novo às \d\d:\d\d \(2\/8\)/);
  await page.locator('#bubbles [data-msg-index]').nth(1).click();
  assert(await page.isVisible('#messageRetryNowAction'));
  await page.click('#messageStopAction');
  await page.waitForFunction(()=>!document.querySelector('#bubbles .msgRetry'));
  assert.deepEqual(posts[1],['retry',{message_id:2,stop:true}]);

  // 3) Room server: autor do post, barra e login.
  await page.click('[data-chat="node:'+SALA+'"]');
  await page.waitForSelector('#chatRoomBar [data-room=login]');
  assert.match(await page.textContent('#bubbles'),/Maria/,'o post mostra quem escreveu, não a sala');
  assert.match(await page.textContent('#chatRoomBar'),/Entre na sala/);
  await page.click('#chatRoomBar [data-room=login]');
  await page.fill('#mcLoginPass','convidado');await page.check('#mcLoginAuto');
  await shot('sala');
  await page.click('dialog [type=submit]');
  await page.waitForFunction(()=>/Você está na sala/.test(document.getElementById('chatRoomBar').textContent));
  assert.deepEqual(actions.filter(a=>['login','room_auto'].includes(a.action)),
   [{action:'login',node:'0xc0c0c0c',remember:false,password:'convidado'},{action:'room_auto',node:'0xc0c0c0c',enabled:true}]);

  // 4) Administração: convidado é avisado; administrador lê e grava com conferência.
  await page.click('#chatRoomBar [data-room=admin]');
  await page.waitForFunction(()=>/convidado/.test(document.getElementById('mcAdminOut')?.textContent||''));
  await page.click('#mcAdminLogin');await page.fill('#mcLoginPass','mestre');await page.locator('dialog [type=submit]').last().click();
  await page.waitForFunction(()=>/administrador\./.test(document.getElementById('mcAdminOut').textContent)&&!document.getElementById('mcAdminLogin'));
  await page.locator('#mcAdminBody summary',{hasText:'Encaminhamento'}).click();
  await page.click('[data-read="Encaminhamento"]');
  await page.waitForFunction(()=>/Leitura concluída/.test(document.getElementById('mcAdminOut').textContent));
  assert.equal(await page.inputValue('[data-f=repeat]'),'on');
  assert.match(await page.textContent('[data-row="loop.detect"] small'),/não tem este ajuste/);
  await page.selectOption('[data-f=repeat]','off');await page.click('[data-save=repeat]');
  await page.waitForFunction(()=>/Gravado e conferido/.test(document.getElementById('mcAdminOut').textContent));
  assert.match(asked.at(-1),/fora do alcance da rede/,'pede confirmação antes de tirar o nó da rede');
  await shot('administrar');
  await page.locator('dialog [data-close]').click();

  // 5) Rota com SNR por trecho e desenho no mapa.
  await page.evaluate(n=>showNode(nodes.find(x=>Number(x.node_num)===n)),ALFA);
  await page.waitForSelector('[data-show-route]');
  const route=await page.textContent('#nodeQueryLive');
  assert(route.includes('6,25 dB')&&route.includes('-3,5 dB')&&route.includes('Volta: o rádio não informou'),route);
  await shot('rota');
  await page.click('[data-show-route]');
  await page.waitForSelector('.routeClose');
  assert.equal(await page.evaluate(()=>shownRouteLayer.getLayers().filter(l=>l instanceof L.Polyline).length),2,'dois trechos no mapa');
  await page.waitForTimeout(400);await shot('rota-mapa');
  await page.locator('.routeClose').click();
  assert.equal(await page.evaluate(()=>shownRouteLayer.getLayers().length),0);

  // 6) Ajustes do rádio MeshCore ligado ao computador: só vai o que mudou.
  await page.goto(BASE+'/configuracoes/dispositivo');
  await page.waitForFunction(()=>[...document.querySelectorAll('#loraSource option')].some(o=>o.value==='2'));
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}
   $('loraSource').value='2';$('loraSource').dispatchEvent(new Event('change'));$('loraRead').onclick();});
  await page.waitForSelector('#mcSettingsForm',{state:'attached'});
  await page.evaluate(()=>{let e=$('mcSettingsForm');while(e){if(e.dataset?.settingsPane&&typeof selectSettingsTab==='function')selectSettingsTab(e.dataset.settingsPane);e=e.parentElement;}});
  await page.evaluate(()=>{$('mcs-radio_sf').value='10';$('mcs-name').value='Base 2';});
  if(await page.isVisible('#mcSettingsForm')){await page.locator('#mcSettingsForm').scrollIntoViewIfNeeded();await shot('ajustes');}
  await page.evaluate(()=>$('mcSettingsForm').requestSubmit());
  await page.waitForFunction(()=>/gravados e conferidos/.test($('loraStatus').textContent));
  assert.deepEqual(actions.find(a=>a.action==='settings_save'),{action:'settings_save',source_id:2,changes:{name:'Base 2',radio_sf:10}});
  assert.match(asked.at(-1),/tira este rádio da rede/);

  // 7) Em inglês, nada disso fica em português.
  await page.evaluate(()=>{applyLanguage('en');});
  await page.waitForFunction(()=>/Save to the radio/.test($('mcSettingsForm').textContent));
  const text=await page.evaluate(()=>$('mcSettingsForm').textContent);
  assert(!/Potência|Privacidade|Gravar/.test(text),text);
  await page.evaluate(()=>{applyLanguage('pt');});
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log('Novidades do Android no PC, UI OK: reações, tentativas, sala, administração, rota e ajustes.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
