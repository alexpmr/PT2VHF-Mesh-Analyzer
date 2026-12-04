/* #3 Chromium: acesso pela rede com senha e escolha do que fica aberto.
   O dono configura em Configurações → Sistema (janela local, porta 8830). O visitante abre a
   escuta da rede (porta 8831): vê só o que está publicado, entra com a senha para o restante e
   nunca alcança o que é só da janela local. API real em pasta temporária; sem rádio.
   O que este teste não cobre: outro computador de verdade na rede e o aviso do firewall. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
const LOCAL='http://127.0.0.1:8830',LAN='http://127.0.0.1:8831';
const PASSWORD='radio-na-serra-2026';
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8830','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch(LOCAL+'/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const json=(r,body)=>r.fulfill({status:200,contentType:'application/json',body:JSON.stringify(body)});
  const prepare=async page=>{
   if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
   page.on('dialog',d=>d.dismiss());
  };
  const out={};

  // ---------- 1) O dono, na janela local ----------
  const owner=await browser.newPage({viewport:{width:1400,height:900}}),ownerErrors=[];
  owner.on('pageerror',e=>ownerErrors.push(String(e)));
  await prepare(owner);
  await owner.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await owner.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));
  await owner.goto(LOCAL+'/configuracoes/sistema');
  await owner.waitForSelector('#webAccessCard');
  await owner.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});
  await owner.waitForFunction(()=>document.getElementById('webAccessLinks').textContent.includes('desligado'));
  const localToken=await owner.evaluate(()=>document.querySelector('meta[name="pt2vhf-csrf"]').content);
  assert(localToken.length>10,'janela local tem o seu token');
  assert.equal(await owner.isVisible('#supportButton'),true,'a janela local mostra o botão Apoie o projeto');
  out.defaults=await owner.evaluate(()=>({enabled:$('webAccessEnabled').checked,port:$('webAccessPort').value,
   levels:Object.fromEntries([...document.querySelectorAll('[data-web-section]')].map(s=>[s.dataset.webSection,s.value])),
   options:Object.fromEntries([...document.querySelectorAll('[data-web-section]')].map(s=>[s.dataset.webSection,[...s.options].map(o=>o.value)]))}));
  assert.equal(out.defaults.enabled,false,'desligado por padrão');
  assert.deepEqual(out.defaults.levels,{map:'auth',traffic:'auth',stats:'auth',channel_messages:'off',private_messages:'off',send:'off'});
  assert.deepEqual(out.defaults.options.private_messages,['auth','off'],'conversa particular nunca aberta a todos');
  assert.deepEqual(out.defaults.options.send,['auth','off'],'envio pelo rádio nunca aberto a todos');
  assert.deepEqual(out.defaults.options.map,['public','auth','off']);

  // Sem senha não liga.
  await owner.check('#webAccessEnabled');
  await owner.click('#webAccessSave');
  await owner.waitForFunction(()=>$('toast').style.display==='block'&&/senha/i.test($('toast').textContent));
  let config=(await owner.evaluate(()=>api('/api/web-access'))).data;
  assert.equal(config.enabled,false,'não liga sem senha');

  // Senha, porta e o que publicar: mapa aberto, tráfego com senha, estatísticas desligadas, canais abertos.
  await owner.fill('#webAccessPassword',PASSWORD);
  await owner.fill('#webAccessPort','8831');
  await owner.selectOption('#webAccess_map','public');
  await owner.selectOption('#webAccess_traffic','auth');
  await owner.selectOption('#webAccess_stats','off');
  await owner.selectOption('#webAccess_channel_messages','public');
  const saved=[];
  owner.on('response',async r=>{if(r.url().includes('/api/web-access/'))saved.push(await r.text().catch(()=>''));});
  await owner.click('#webAccessSave');
  await owner.waitForFunction(()=>/8831|Acesso ligado/.test($('webAccessLinks').textContent),null,{timeout:60000});
  config=(await owner.evaluate(()=>api('/api/web-access'))).data;
  assert.equal(config.enabled&&config.password_set&&config.listening,true,JSON.stringify(config));
  assert.equal(config.error,'');
  assert.equal(await owner.inputValue('#webAccessPassword'),'','o campo da senha é limpo depois de salvar');
  assert(saved.length>=2&&saved.every(text=>!text.includes(PASSWORD)&&!text.includes('hash')),'a senha não volta do servidor');
  out.links=await owner.evaluate(()=>$('webAccessLinks').textContent.trim());
  assert.deepEqual(ownerErrors,[],'janela local sem erros de JavaScript');

  // ---------- 2) Visitante sem senha ----------
  const context=await browser.newContext({viewport:{width:1400,height:900}});
  const guest=await context.newPage(),errors=[],refused=[];
  guest.on('pageerror',e=>errors.push(String(e)));
  guest.on('response',r=>{if([401,403].includes(r.status()))refused.push(r.status()+' '+new URL(r.url()).pathname);});
  await prepare(guest);
  const nav=()=>guest.evaluate(()=>Object.fromEntries([...document.querySelectorAll('#nav .navbtn')].map(b=>[b.dataset.view||b.id,getComputedStyle(b).display!=='none'])));
  const errorToast=()=>guest.evaluate(()=>{const t=$('toast');return t.style.display==='block'&&t.style.borderColor==='rgb(244, 140, 140)'?t.textContent:'';});
  await guest.goto(LAN+'/');
  await guest.waitForFunction(()=>document.body.classList.contains('remote'));
  out.guestNav=await nav();
  assert.deepEqual(out.guestNav,{map:true,messages:true,nodes:true,traffic:false,stats:false,automations:false,mapToolsBtn:false,settings:false,help:false,about:false});
  assert.equal(await guest.evaluate(()=>document.querySelector('meta[name="pt2vhf-csrf"]').content),'','visitante sem sessão não recebe token');
  // PT2VHF Support: a tela de apoio é só da janela local (abre o navegador deste computador).
  // #258: o visitante vê o botão; ele abre a página oficial de apoio, sem a tela de apoio deste computador.
  assert.equal(await guest.isVisible('#supportButton'),true,'visitante vê o botão Apoie o projeto');
  await guest.evaluate(()=>{window.open=(...a)=>{window._opened=a;return null;};});
  await guest.click('#supportButton');
  assert.deepEqual(await guest.evaluate(()=>window._opened),['https://www.pt2vhf.com/support','_blank','noopener,noreferrer']);
  assert.equal(await guest.evaluate(()=>$('supportDialog').classList.contains('open')),false,'a tela de apoio não abre pela rede');
  // As novidades da versão são da janela local. Para o visitante a consulta nem vai ao servidor
  // e a janela abria vazia, com o título "Novidades da versão undefined".
  // (Num navegador automatizado o app não dispara a consulta sozinho: fecha o aviso inicial, como o usuário faria.)
  await guest.evaluate(()=>closeOfficialSiteNotice());
  await guest.waitForFunction(()=>whatsNewChecked===true,null,{timeout:20000});
  assert.equal(await guest.evaluate(()=>$('whatsNewDialog').classList.contains('open')),false,'visitante não recebe a janela de novidades');
  assert(!(await guest.content()).includes(localToken),'o token da janela local nunca chega à rede');
  assert.equal(await guest.isVisible('#remoteLogin'),true);
  assert.equal(await guest.isVisible('#remoteLogout'),false);
  assert.equal(await guest.isVisible('.composer'),false,'sem envio publicado não há campo de mensagem');
  // Dois ciclos de atualização: a página não pede nada que não esteja publicado.
  await guest.waitForTimeout(9000);
  assert.deepEqual(refused,[],'visitante não gera pedidos recusados');
  assert.equal(await errorToast(),'','sem aviso de erro');
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  // O servidor recusa por conta própria, mesmo que alguém peça à mão.
  const probe=(method,url,headers={})=>guest.evaluate(async([m,u,h])=>(await fetch(u,{method:m,headers:{'Content-Type':'application/json',...h},body:m==='POST'?'{"theme":"light"}':undefined})).status,[method,url,headers]);
  assert.equal(await probe('GET','/api/nodes'),200,'mapa aberto');
  assert.equal(await probe('GET','/api/packets'),401,'tráfego pede senha');
  assert.equal(await probe('GET','/api/stats'),403,'estatísticas desligadas');
  for(const url of ['/api/system/settings','/api/web-access','/api/sources','/api/backup/status','/health','/configuracoes/sistema'])
   assert.equal(await probe('GET',url),403,'só na janela local: '+url);
  assert.equal(await probe('POST','/api/system/settings',{'X-PT2VHF-CSRF':localToken}),403,'token local não vale pela rede');
  assert.equal(await probe('POST','/api/web-access/save',{'X-PT2VHF-CSRF':localToken}),403);
  refused.length=0;

  // ---------- 3) Entrar com a senha ----------
  await guest.click('#remoteLogin');
  await guest.waitForSelector('#loginForm');
  assert.equal(await guest.evaluate(()=>Boolean(document.getElementById('app'))),false,'página de entrada não carrega a aplicação');
  await guest.fill('#password','senha-errada-123');
  await guest.click('#loginSubmit');
  await guest.waitForFunction(()=>document.getElementById('loginStatus').textContent.length>0,null,{timeout:60000});
  out.wrong=await guest.textContent('#loginStatus');
  assert.match(out.wrong,/incorreta/i);
  await guest.fill('#password',PASSWORD);
  await guest.click('#loginSubmit');
  await guest.waitForFunction(()=>document.body.classList.contains('remote'),null,{timeout:60000});
  refused.length=0;
  out.memberNav=await nav();
  assert.deepEqual(out.memberNav,{map:true,messages:true,nodes:true,traffic:true,stats:false,automations:false,mapToolsBtn:false,settings:false,help:false,about:false});
  assert.equal(await guest.isVisible('#remoteLogout'),true);
  assert.equal(await guest.isVisible('#supportButton'),true,'com senha, o botão Apoie o projeto continua visível');
  assert.equal(await guest.isVisible('#remoteLogin'),false);
  const cookies=await context.cookies(LAN);
  const cookie=cookies.find(c=>c.name==='pt2vhf_session');
  assert(cookie&&cookie.httpOnly&&cookie.sameSite==='Strict','cookie de sessão HttpOnly e SameSite=Strict');
  const sessionToken=await guest.evaluate(()=>document.querySelector('meta[name="pt2vhf-csrf"]').content);
  assert(sessionToken.length>10&&sessionToken!==localToken,'token próprio da sessão');
  await guest.click('#nav [data-view="traffic"]');
  await guest.waitForFunction(()=>document.getElementById('viewTraffic').classList.contains('active'));
  assert.equal(new URL(guest.url()).pathname,'/trafego');
  await guest.waitForTimeout(9000);
  assert.deepEqual(refused,[],'depois de entrar também não há pedidos recusados');
  assert.equal(await errorToast(),'');
  assert.deepEqual(errors,[],'sem erros de JavaScript depois de entrar');
  // Com sessão válida, o que é da janela local continua fechado.
  assert.equal(await probe('GET','/api/packets'),200);
  assert.equal(await probe('GET','/api/system/settings'),403);
  assert.equal(await probe('POST','/api/system/settings',{'X-PT2VHF-CSRF':sessionToken}),403);
  assert.equal(await probe('POST','/api/messages/send',{'X-PT2VHF-CSRF':sessionToken}),403,'envio desligado');
  out.blocked=await guest.evaluate(()=>api('/api/system/settings',{theme:'light'}).then(()=>'passou',e=>e.message));
  assert.match(out.blocked,/somente na janela/,'a própria página avisa, sem pedir ao servidor');
  assert.equal((await owner.evaluate(()=>api('/api/system/settings'))).settings.theme,'dark','nada mudou no dono');

  // ---------- 4) Sair ----------
  await guest.click('#remoteLogout');
  await guest.waitForFunction(()=>document.body.classList.contains('remote')&&!document.getElementById('remoteLogin').hidden,null,{timeout:30000});
  assert.equal((await nav()).traffic,false,'sem sessão o tráfego some de novo');
  assert.equal(await probe('GET','/api/packets'),401);

  // ---------- 5) Tudo com senha: o visitante só recebe a página de entrada ----------
  await owner.evaluate(()=>api('/api/web-access/save',{sections:{map:'auth',channel_messages:'off'}}));
  const response=await guest.goto(LAN+'/mapa');
  await guest.waitForSelector('#loginForm');
  assert.equal(await guest.evaluate(()=>Boolean(document.getElementById('app'))),false);
  assert.match(response.headers()['content-security-policy'],/default-src 'none'/);

  // ---------- 6) Desligar fecha a porta ----------
  await owner.evaluate(()=>api('/api/web-access/save',{enabled:false}));
  out.afterOff=await fetch(LAN+'/').then(r=>r.status,()=>'fechada');
  assert(out.afterOff===403||out.afterOff==='fechada','desligado: '+out.afterOff);
  assert.equal((await fetch(LOCAL+'/health')).ok,true,'a janela local segue normal');
  console.log(JSON.stringify(out));
  console.log('PT2VHF #3 UI OK: acesso pela rede com senha e seções publicadas.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
