/* PT2VHF Support no Chromium: botão permanente na barra superior, modal de contribuição,
   Pix (chave e cópia da chave), links validados, indisponibilidade, idiomas e temas.
   A API de apoio (/api/support/*) é simulada: nenhuma rede externa, nenhuma chave real e
   nenhum pagamento. O restante é a API real em pasta temporária. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8826','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8826/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const context=await browser.newContext({viewport:{width:1400,height:900}});
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:8826'});
  const page=await context.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>d.dismiss());
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body,status=200)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));

  // Backend de apoio simulado. Chave e beneficiário fictícios (domínio reservado .invalid).
  const KEY='teste-nao-usar@example.invalid';
  // QR fictício 21x21: módulo (0,0) escuro e (0,2) claro, para conferir o desenho.
  const QR=Array.from({length:21},(_,r)=>Array.from({length:21},(_,c)=>((r*3+c*5)%4<2?'1':'0')).join(''));
  const OK={success:true,available:true,state:'ok',reason:'ok',site:'https://www.pt2vhf.com',methods:{
   pix:{enabled:true,key:KEY,qr:QR,merchant_name:'TESTE NAO USAR',merchant_city:'BRASILIA'},
   buy_me_a_coffee:{enabled:false},github_sponsors:{enabled:true,url:'https://github.com/sponsors/alexpmr'}}};
  const OFF={success:true,available:false,state:'unavailable',reason:'offline',site:'https://www.pt2vhf.com',
   message:'Contribuições temporariamente indisponíveis. As demais funcionalidades permanecem operacionais.',
   methods:{pix:{enabled:false},buy_me_a_coffee:{enabled:false},github_sponsors:{enabled:false}}};
  let statusQueue=[],statusCalls=0,pixCalls=0;
  await page.route('**/api/support/status',r=>{statusCalls++;json(r,statusQueue.length>1?statusQueue.shift():statusQueue[0]);});
  await page.route('**/api/support/pix',r=>{pixCalls++;json(r,{success:false,error:'não deveria ser chamada'},400);});
  const external=[];
  await page.route(u=>!/^http:\/\/127\.0\.0\.1:8826\//.test(u.href)&&!/tile|leaflet|unpkg|openstreetmap|arcgis|opentopomap/.test(u.href),r=>{external.push(r.request().url());r.abort();});

  const open=async(selector='#supportButton')=>{await page.click(selector);await page.waitForSelector('#supportDialog.open');};
  const close=async()=>{await page.keyboard.press('Escape');await page.waitForFunction(()=>!$('supportDialog').classList.contains('open'));};
  const visible=id=>page.evaluate(i=>{const e=$(i);return !!e&&!e.hidden&&e.offsetParent!==null;},id);
  const pixReady=()=>page.waitForFunction(()=>!$('supportPix').hidden&&!!$('supportPixKey')&&$('supportPixKey').textContent!=='',null,{timeout:8000});
  const out={};

  await page.goto('http://127.0.0.1:8826/mapa');
  await page.waitForSelector('#supportButton');
  await page.evaluate(()=>{firstRunDialogChecked=true;try{dismissFirstRunDialog();}catch(e){}});

  // 1) Botão permanente, à direita da barra superior, com texto e dica; nada abre sozinho.
  out.button=await page.evaluate(()=>{const b=$('supportButton'),u=$('topUpdate'),r=b.getBoundingClientRect();
   return {text:b.textContent.trim(),title:b.title,inHeader:!!b.closest('header'),right:r.left>=u.getBoundingClientRect().right-1,
    visible:r.width>0&&r.height>0,inside:r.right<=innerWidth+1,label:getComputedStyle(b.querySelector('.supportLabel')).display};});
  assert.equal(out.button.text,'♥Apoie o projeto');
  assert(out.button.title.startsWith('Apoie o projeto: contribuição voluntária'),out.button.title);
  assert(out.button.inHeader&&out.button.right&&out.button.visible&&out.button.inside,JSON.stringify(out.button));
  await page.waitForTimeout(1500);
  assert.equal(await page.evaluate(()=>$('supportDialog').classList.contains('open')),false,'não há aviso automático pedindo contribuição');
  assert.equal(statusCalls,0,'nada é consultado antes de o usuário abrir a tela');

  // 2) Abre, mostra "verificando" e depois os meios habilitados.
  statusQueue=[{...OFF,state:'loading',reason:'loading',message:undefined},OK];
  await open();
  out.dialog=await page.evaluate(()=>({title:$('supportTitle').textContent.trim(),intro:$('supportIntro').textContent,
   footer:document.querySelector('.supportFooter').textContent,site:$('supportSite').href,siteTarget:$('supportSite').target,
   siteRel:$('supportSite').rel,focus:document.activeElement.id,modal:$('supportDialog').getAttribute('aria-modal')}));
  assert.equal(out.dialog.title,'♥PT2VHF Support');
  assert(out.dialog.intro.startsWith('Todos os aplicativos PT2VHF são 100% gratuitos, sem publicidade'),out.dialog.intro);
  assert(out.dialog.footer.includes('Obrigado pelo apoio! 73 de PT2VHF'));
  assert.deepEqual([out.dialog.site,out.dialog.siteTarget,out.dialog.siteRel,out.dialog.focus,out.dialog.modal],
   ['https://www.pt2vhf.com/','_blank','noopener noreferrer','supportClose','true']);
  await pixReady();
  assert(statusCalls>=2,'consulta de novo enquanto a verificação está em andamento');
  assert.equal(await page.textContent('#supportStatus'),'');

  // 2b) #254: o Pix é um cartão branco com a marca, o QR Code e a chave embaixo, mais o beneficiário,
  // num bloco com a cor Verde Pix. Não há título, botão de copiar, valores nem "Gerar Pix".
  const shape=()=>page.evaluate(()=>({key:$('supportPixKey').textContent,beneficiary:$('supportBeneficiary').textContent,
   gone:['supportAmounts','supportCustom','supportCustomGo','supportRange','supportPixResult','supportPayload','supportSavePng','supportCopy','supportCopyStatus','supportPixTitle'].filter(id=>$(id)),
   steps:document.querySelectorAll('#supportPix ol,#supportPix input,#supportPix textarea,#supportPix h3').length,
   card:(()=>{const card=$('supportCard'),q=$('supportQr'),k=$('supportPixKey'),m=$('supportPixMark');if(!card||!q)return null;
    const r=q.getBoundingClientRect(),cr=card.getBoundingClientRect(),scale=q.width/29,ctx=q.getContext('2d');
    const px=(row,col)=>Array.from(ctx.getImageData(Math.floor((col+4.5)*scale),Math.floor((row+4.5)*scale),1,1).data).slice(0,3).join(',');
    return {inside:card.contains(q)&&card.contains(k)&&card.contains(m),canvases:document.querySelectorAll('#supportPix canvas').length,
     shown:!q.hidden&&r.width>=150,square:Math.abs(r.width-r.height)<1,fits:r.left>=cr.left&&r.right<=cr.right+1,
     modules:q.width/Math.round(scale),dark:px(0,0),light:px(0,2),margin:px(-2,-2),
     order:!!(m.compareDocumentPosition(q)&4)&&!!(q.compareDocumentPosition(k)&4),
     bg:getComputedStyle(card).backgroundColor,keyColor:getComputedStyle(k).color,select:getComputedStyle(k).userSelect,
     keyBelow:k.getBoundingClientRect().top>=r.bottom-1};})(),
   buttons:document.querySelectorAll('#supportPix button').length,
   accent:getComputedStyle($('supportPix')).borderLeftColor,
   intro:[...$('supportIntro').children].map(e=>e.textContent),
   others:($('supportLinks').querySelector('h3')||{textContent:''}).textContent}));
  out.shape=await shape();
  assert.deepEqual([out.shape.key,out.shape.beneficiary],[KEY,'TESTE NAO USAR — BRASILIA'],JSON.stringify(out.shape));
  assert.deepEqual([out.shape.gone,out.shape.steps,out.shape.buttons],[[],0,0],'sem título, botão ou campos: '+JSON.stringify(out.shape));
  assert(out.shape.card,'cartão Pix na tela');
  assert.deepEqual([out.shape.card.inside,out.shape.card.canvases,out.shape.card.shown,out.shape.card.square,out.shape.card.fits,out.shape.card.order,out.shape.card.keyBelow],
   [true,1,true,true,true,true,true],JSON.stringify(out.shape.card));
  assert.deepEqual([out.shape.card.modules,out.shape.card.dark,out.shape.card.light,out.shape.card.margin],[29,'0,0,0','255,255,255','255,255,255'],
   'QR desenhado da matriz recebida, com margem de 4 módulos: '+JSON.stringify(out.shape.card));
  assert.deepEqual([out.shape.card.bg,out.shape.card.keyColor,out.shape.card.select],['rgb(255, 255, 255)','rgb(0, 0, 0)','all'],
   'cartão branco com a chave em preto, selecionável: '+JSON.stringify(out.shape.card));
  assert.equal(out.shape.accent,'rgb(119, 182, 168)','cor Verde Pix do manual da marca');
  assert.equal(out.shape.intro.length,2,'introdução em duas frases');
  assert(out.shape.intro[0].startsWith('Todos os aplicativos PT2VHF são 100% gratuitos')&&out.shape.intro[1].startsWith('Sua contribuição voluntária'),JSON.stringify(out.shape.intro));
  assert.equal(out.shape.others,'Outras formas de contribuir');
  // 2c) #249: marca Pix (imagem fornecida pelo mantenedor) antes da chave, sem distorção nem efeitos,
  // com pelo menos 145 px de largura (manual da marca) e sobre fundo branco também no tema escuro.
  out.mark=await page.evaluate(()=>{const m=$('supportPixMark');if(!m)return null;const r=m.getBoundingClientRect(),s=getComputedStyle(m);
   return {tag:m.tagName,alt:m.alt,loaded:m.complete&&m.naturalWidth>0,width:r.width,ratio:Math.abs(r.width/r.height-m.naturalWidth/m.naturalHeight),
    bg:s.backgroundColor,filter:s.filter,shadow:s.boxShadow,opacity:s.opacity,
    before:!!(m.compareDocumentPosition($('supportPixKey'))&Node.DOCUMENT_POSITION_FOLLOWING)};});
  assert(out.mark,'marca Pix na tela');
  assert.deepEqual([out.mark.tag,out.mark.alt,out.mark.loaded,out.mark.before],['IMG','Pix',true,true],JSON.stringify(out.mark));
  assert(out.mark.width>=145&&out.mark.ratio<0.02,'tamanho mínimo e proporção: '+JSON.stringify(out.mark));
  assert.deepEqual([out.mark.bg,out.mark.filter,out.mark.shadow,out.mark.opacity],['rgb(255, 255, 255)','none','none','1']);
  // Aviso permanente do Pix.
  const WARNING='Antes de confirmar o Pix, confira o nome e os dados do beneficiário apresentados pelo seu banco.';
  assert.equal(await page.textContent('.supportWarning'),WARNING);
  assert.equal(await page.isVisible('.supportWarning'),true);
  // Links: só o GitHub Sponsors está habilitado; o destino aparece para o usuário.
  out.links=await page.evaluate(()=>['supportBmc','supportSponsors'].map(id=>{const a=$(id);return {id,hidden:a.hidden,href:a.getAttribute('href'),target:a.target,rel:a.rel,host:a.querySelector('small').textContent};}));
  assert.deepEqual(out.links,[{id:'supportBmc',hidden:true,href:null,target:'_blank',rel:'noopener noreferrer',host:''},
   {id:'supportSponsors',hidden:false,href:'https://github.com/sponsors/alexpmr',target:'_blank',rel:'noopener noreferrer',host:'github.com'}]);

  // 3) Sem QR Code (falha ao gerar) ou com matriz inválida: o cartão mostra a marca e a chave, sem erro.
  for(const qr of [undefined,[],'1111',['10','0x'],["<img src=x>"],Array(400).fill('1'.repeat(400))]){
   await close();statusQueue=[{...OK,methods:{...OK.methods,pix:{...OK.methods.pix,qr}}}];await open();await pixReady();
   assert.deepEqual(await page.evaluate(()=>[$('supportQr').hidden,$('supportPixKey').textContent]),[true,KEY],'matriz recusada: '+String(JSON.stringify(qr)).slice(0,40));
  }
  await close();statusQueue=[OK];await open();await pixReady();
  assert.equal(await page.evaluate(()=>$('supportQr').hidden),false,'o QR volta com a matriz válida');

  // 4) Na janela do aplicativo (pywebview): quem abre o link é o backend, no navegador padrão,
  // recebendo só o nome do meio (nunca um endereço).
  const opened=[];
  await page.route('**/api/support/open',r=>{opened.push(JSON.parse(r.request().postData()));json(r,{success:true,opened:true,url:'https://github.com/sponsors/alexpmr'});});
  await page.evaluate(()=>{window.pywebview={api:{}};});
  await Promise.all([page.waitForRequest('**/api/support/open'),page.click('#supportSponsors')]);
  await page.waitForTimeout(300);
  assert.deepEqual(opened,[{method:'github_sponsors'}]);
  assert.equal(context.pages().length,1,'o pagamento nunca abre dentro do aplicativo');
  await page.evaluate(()=>{delete window.pywebview;});

  // 5) Foco preso no modal, Escape fecha e o foco volta ao botão.
  await page.focus('#supportClose');await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>!!document.activeElement.closest('#supportDialog')),true,'Tab não sai do modal');
  await close();
  assert.equal(await page.evaluate(()=>document.activeElement.id),'supportButton');

  // 6) Dados hostis vindos do backend: endereço nunca vira link e a chave entra só como texto.
  const HOSTILE_KEY='<img src=x onerror=alert(1)>';
  statusQueue=[{...OK,methods:{pix:{...OK.methods.pix,key:HOSTILE_KEY,merchant_name:'<b>X</b>'},github_sponsors:{enabled:true,url:'https://github.com.evil.example/sponsors/alexpmr'},
   buy_me_a_coffee:{enabled:true,url:'javascript:alert(1)'}}}];
  await open();
  await pixReady();
  out.hostile=await page.evaluate(()=>['supportBmc','supportSponsors'].map(id=>[$(id).hidden,$(id).getAttribute('href')]).concat([[$('supportLinks').hidden]]));
  assert.deepEqual(out.hostile,[[true,null],[true,null],[true]]);
  assert.deepEqual(await page.evaluate(()=>[$('supportPixKey').textContent,$('supportBeneficiary').textContent,document.querySelectorAll('#supportPix img:not(#supportPixMark),#supportPix b b').length]),
   [HOSTILE_KEY,'<b>X</b> — BRASILIA',0],'dado recebido entra como texto puro');
  await close();
  for(const url of ['http://github.com/sponsors/alexpmr','https://user@github.com/sponsors/alexpmr','https://github.com:8443/sponsors/alexpmr','https://buymeacoffee.com/x?ref=1','https://GITHUB.com/sponsors/alexpmr','//github.com/sponsors/alexpmr'])
   assert.equal(await page.evaluate(u=>supportSafeUrl(u.includes('buymeacoffee')?'buy_me_a_coffee':'github_sponsors',u),url),null,url);
  assert.equal(await page.evaluate(()=>supportSafeUrl('buy_me_a_coffee','https://www.buymeacoffee.com/exemplo')),'https://www.buymeacoffee.com/exemplo');
  // Pix habilitado sem chave não aparece.
  statusQueue=[{...OK,methods:{...OK.methods,pix:{enabled:true,merchant_name:'TESTE NAO USAR',merchant_city:'BRASILIA'}}}];
  await open();
  await page.waitForFunction(()=>!$('supportLinks').hidden);
  assert.equal(await visible('supportPix'),false,'sem chave não há bloco do Pix');
  await close();

  // 7) Indisponível: mensagem clara, nenhum meio à mostra e o resto do app segue funcionando.
  statusQueue=[OFF];
  await open();
  await page.waitForFunction(m=>$('supportStatus').textContent===m,OFF.message);
  assert.deepEqual([await visible('supportPix'),await visible('supportLinks'),await visible('supportSite'),await visible('supportClose')],[false,false,true,true]);
  assert.equal(await page.textContent('#supportPixKey'),'','a chave não fica na tela quando o apoio está indisponível');
  await page.click('#supportClose');
  await page.waitForFunction(()=>!$('supportDialog').classList.contains('open'));
  await page.evaluate(()=>setView('nodes'));
  await page.waitForFunction(()=>document.querySelector('.view.active')?.id==='viewNodes');

  // 8) Acesso redundante por Ajuda e Sobre.
  statusQueue=[OK];
  for(const [view,id] of [['help','viewHelp'],['about','viewAbout']]){
   await page.evaluate(v=>setView(v),view);
   await page.waitForFunction(i=>document.querySelector('.view.active')?.id===i,id);
   await open('#'+id+' [data-open-support]');
   await pixReady();
   await close();
  }

  // 9) Idiomas: inglês e espanhol, com o aviso do Pix traduzido e a chave sem tradução.
  for(const [lang,label,warning,texts] of [
    ['en','Support the project',"Before confirming the Pix, check the recipient's name and details shown by your bank.",['Other ways to contribute','All PT2VHF applications ']],
    ['es','Apoya el proyecto','Antes de confirmar el Pix, verifica el nombre y los datos del beneficiario que muestra tu banco.',['Otras formas de contribuir','Todas las aplicaciones P']]]){
   await page.evaluate(l=>applyLanguage(l,false),lang);
   await page.waitForFunction(t=>document.querySelector('#supportButton .supportLabel').textContent===t,label);
   await open();
   await pixReady();
   await page.waitForFunction(w=>document.querySelector('.supportWarning').textContent===w,warning);
   assert.equal(await page.textContent('#supportTitle'),'♥PT2VHF Support','o nome do módulo não é traduzido');
   const translated=await shape();
   assert.deepEqual([translated.others,translated.intro[0].slice(0,24)],texts,lang+': '+JSON.stringify(translated));
   assert.deepEqual([translated.key,translated.beneficiary],[KEY,'TESTE NAO USAR — BRASILIA']);
   await close();
  }
  await page.evaluate(()=>applyLanguage('pt',false));

  // 10) Tema claro e janela estreita.
  await page.evaluate(()=>{document.documentElement.dataset.theme='light';});
  await open();
  out.light=await page.evaluate(()=>{const b=document.querySelector('#supportDialog .supportBox'),s=getComputedStyle(b);return {bg:s.backgroundColor,ink:s.color};});
  assert.equal(out.light.bg,'rgb(255, 255, 255)');
  assert.notEqual(out.light.ink,'rgb(255, 255, 255)','texto legível no tema claro');
  await close();
  await page.setViewportSize({width:420,height:800});
  out.narrow=await page.evaluate(()=>{const b=$('supportButton'),r=b.getBoundingClientRect();return {w:r.width,right:r.right,vw:innerWidth,label:getComputedStyle(b.querySelector('.supportLabel')).display,name:b.title};});
  assert(out.narrow.w>0&&out.narrow.right<=out.narrow.vw+1&&out.narrow.label==='none'&&out.narrow.name.length>10,JSON.stringify(out.narrow));
  // Chave longa (as aleatórias têm 36 caracteres; o limite do Pix é 77) não estoura a tela.
  statusQueue=[{...OK,methods:{...OK.methods,pix:{...OK.methods.pix,key:'a'.repeat(60)+'@example.invalid'}}}];
  await open();
  await pixReady();
  out.narrowBox=await page.evaluate(()=>{const b=document.querySelector('#supportDialog .supportBox'),r=b.getBoundingClientRect();return {left:r.left,right:r.right,vw:innerWidth,overflow:b.scrollWidth>b.clientWidth+1};});
  assert(out.narrowBox.left>=0&&out.narrowBox.right<=out.narrowBox.vw&&!out.narrowBox.overflow,JSON.stringify(out.narrowBox));
  await close();

  assert.equal(pixCalls,0,'a tela não pede mais a geração de código Pix');
  assert.deepEqual(external.filter(u=>/support|qr|pix|buymeacoffee|github|sponsor/i.test(u)),[],'nenhuma chamada externa ligada ao apoio');
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log(JSON.stringify(out));
  console.log('PT2VHF Support UI OK: botão, modal, Pix, links, indisponibilidade, idiomas e temas.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
