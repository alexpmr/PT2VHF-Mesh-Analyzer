/* PT2VHF Support no Chromium: botão permanente na barra superior, modal de contribuição,
   Pix (valores, QR Code, Copia e Cola, PNG), links validados, indisponibilidade, idiomas e temas.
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
  const context=await browser.newContext({viewport:{width:1400,height:900},acceptDownloads:true});
  await context.grantPermissions(['clipboard-read','clipboard-write'],{origin:'http://127.0.0.1:8826'});
  const page=await context.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(String(e)));
  page.on('dialog',d=>d.dismiss());
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body,status=200)=>r.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));

  // Backend de apoio simulado. Chave e beneficiário fictícios (domínio reservado .invalid).
  const PAYLOAD='00020126520014br.gov.bcb.pix0130teste-nao-usar@example.invalid5204000053039865802BR5914TESTE NAO USAR6008BRASILIA62070503***6304ABCD';
  const QR=Array.from({length:29},(_,r)=>Array.from({length:29},(_,c)=>((r*7+c*3)%5<2||r<7&&c<7)?'1':'0').join(''));
  const OK={success:true,available:true,state:'ok',reason:'ok',site:'https://www.pt2vhf.com',methods:{
   pix:{enabled:true,merchant_name:'TESTE NAO USAR',merchant_city:'BRASILIA',currency:'BRL',amounts:['10.00','25.00','50.00','100.00'],min_amount:'1.00',max_amount:'10000.00'},
   buy_me_a_coffee:{enabled:false},github_sponsors:{enabled:true,url:'https://github.com/sponsors/alexpmr'}}};
  const OFF={success:true,available:false,state:'unavailable',reason:'offline',site:'https://www.pt2vhf.com',
   message:'Contribuições temporariamente indisponíveis. As demais funcionalidades permanecem operacionais.',
   methods:{pix:{enabled:false},buy_me_a_coffee:{enabled:false},github_sponsors:{enabled:false}}};
  let statusQueue=[],statusCalls=0,pixBodies=[],pixError=null;
  await page.route('**/api/support/status',r=>{statusCalls++;json(r,statusQueue.length>1?statusQueue.shift():statusQueue[0]);});
  await page.route('**/api/support/pix',r=>{
   const body=JSON.parse(r.request().postData());pixBodies.push(body);
   assert.equal(r.request().headers()['x-pt2vhf-csrf'].length>0,true,'POST leva o token CSRF');
   if(pixError)return json(r,{success:false,error:pixError},400);
   json(r,{success:true,amount:body.amount===null?null:String(body.amount).replace(',','.').replace(/^(\d+)$/,'$1.00').replace(/\.(\d)$/,'.$10'),
    payload:PAYLOAD,qr:QR,merchant_name:'TESTE NAO USAR',merchant_city:'BRASILIA'});});
  const external=[];
  await page.route(u=>!/^http:\/\/127\.0\.0\.1:8826\//.test(u.href)&&!/tile|leaflet|unpkg|openstreetmap|arcgis|opentopomap/.test(u.href),r=>{external.push(r.request().url());r.abort();});

  const norm=s=>String(s).replace(/ /g,' ').replace(/\s+/g,' ').trim();
  const open=async(selector='#supportButton')=>{await page.click(selector);await page.waitForSelector('#supportDialog.open');};
  const close=async()=>{await page.keyboard.press('Escape');await page.waitForFunction(()=>!$('supportDialog').classList.contains('open'));};
  const visible=id=>page.evaluate(i=>{const e=$(i);return !!e&&!e.hidden&&e.offsetParent!==null;},id);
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
  await page.waitForFunction(()=>!$('supportPix').hidden&&$('supportAmounts').querySelectorAll('button').length===5,null,{timeout:8000});
  assert(statusCalls>=2,'consulta de novo enquanto a verificação está em andamento');
  out.amounts=(await page.$$eval('#supportAmounts button',bs=>bs.map(b=>b.textContent))).map(norm);
  assert.deepEqual(out.amounts,['R$ 10,00','R$ 25,00','R$ 50,00','R$ 100,00','Valor livre']);
  assert.equal(norm(await page.textContent('#supportRange')),'Mínimo R$ 1,00 · máximo R$ 10.000,00');
  assert.equal(await page.textContent('#supportStatus'),'');
  // Aviso permanente do Pix, visível antes mesmo de gerar um código.
  const WARNING='Antes de confirmar o Pix, confira o nome e os dados do beneficiário apresentados pelo seu banco.';
  assert.equal(await page.textContent('.supportWarning'),WARNING);
  assert.equal(await page.isVisible('.supportWarning'),true);
  // Links: só o GitHub Sponsors está habilitado; o destino aparece para o usuário.
  out.links=await page.evaluate(()=>['supportBmc','supportSponsors'].map(id=>{const a=$(id);return {id,hidden:a.hidden,href:a.getAttribute('href'),target:a.target,rel:a.rel,host:a.querySelector('small').textContent};}));
  assert.deepEqual(out.links,[{id:'supportBmc',hidden:true,href:null,target:'_blank',rel:'noopener noreferrer',host:''},
   {id:'supportSponsors',hidden:false,href:'https://github.com/sponsors/alexpmr',target:'_blank',rel:'noopener noreferrer',host:'github.com'}]);

  // 3) Valor sugerido: gera QR Code e Copia e Cola, mostra beneficiário e valor.
  await page.click('#supportAmounts button:nth-of-type(2)');
  await page.waitForSelector('#supportPixResult:not([hidden])');
  assert.deepEqual(pixBodies.at(-1),{amount:'25.00'});
  out.pix=await page.evaluate(()=>{const c=$('supportQr'),d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let dark=0,other=0;
   for(let i=0;i<d.length;i+=4){if(d[i]<40&&d[i+1]<40&&d[i+2]<40)dark++;else if(d[i]<250)other++;}
   const q=4,s=c.width/(29+2*q),px=(r,col)=>d[(Math.floor((r+q+.5)*s)*c.width+Math.floor((col+q+.5)*s))*4];
   return {size:c.width,dark,other,corner:d[0],finder:px(0,0),beneficiary:$('supportBeneficiary').textContent,amount:$('supportAmountText').textContent,
    payload:$('supportPayload').value,readonly:$('supportPayload').readOnly,pressed:[...$('supportAmounts').querySelectorAll('button')].map(b=>b.getAttribute('aria-pressed'))};});
  assert(out.pix.size>=200&&out.pix.dark>1000&&out.pix.other===0,'QR desenhado em preto e branco: '+JSON.stringify(out.pix));
  assert.equal(out.pix.corner,255,'margem branca em volta do QR');
  assert.equal(out.pix.finder,0,'primeiro módulo (canto do localizador) é escuro');
  assert.equal(out.pix.beneficiary,'TESTE NAO USAR — BRASILIA');
  assert.equal(norm(out.pix.amount),'R$ 25,00');
  assert.equal(out.pix.payload,PAYLOAD);
  assert.equal(out.pix.readonly,true);
  assert.deepEqual(out.pix.pressed,['false','true','false','false','false']);

  // 4) Copiar: confirma a cópia sem tratar como pagamento; a cópia não sai de um campo adulterado.
  await page.click('#supportCopy');
  await page.waitForFunction(()=>$('supportCopyStatus').textContent.includes('copiado'));
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),PAYLOAD);
  assert(( await page.textContent('#supportCopyStatus')).includes('Copiar não confirma o pagamento'));
  await page.evaluate(()=>{$('supportPayload').readOnly=false;$('supportPayload').value='00020126CHAVE-DE-OUTRA-PESSOA';$('supportCopyStatus').textContent='';});
  await page.click('#supportCopy');
  await page.waitForFunction(()=>$('supportCopyStatus').textContent.includes('copiado'));
  assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),PAYLOAD,'copia o código recebido do backend');
  assert.equal(await page.inputValue('#supportPayload'),PAYLOAD,'campo adulterado é restaurado');

  // 5) Salvar o QR Code em PNG.
  const [download]=await Promise.all([page.waitForEvent('download'),page.click('#supportSavePng')]);
  assert.equal(download.suggestedFilename(),'PT2VHF-Pix-QRCode.png');
  const saved=path.join(dir,'qr.png');await download.saveAs(saved);
  assert.equal(fs.readFileSync(saved).subarray(0,8).toString('hex'),'89504e470d0a1a0a','arquivo PNG de verdade');

  // 6) Outro valor, valor vazio, valor livre e erro devolvido pelo backend.
  await page.fill('#supportCustom','33,5');await page.press('#supportCustom','Enter');
  await page.waitForFunction(()=>!$('supportPixResult').hidden&&$('supportAmountText').textContent.includes('33'));
  assert.deepEqual(pixBodies.at(-1),{amount:'33,5'});
  const before=pixBodies.length;
  await page.fill('#supportCustom','   ');await page.click('#supportCustomGo');
  await page.waitForFunction(()=>$('supportStatus').textContent==='Informe um valor.');
  assert.equal(pixBodies.length,before,'valor vazio não gera requisição');
  assert.equal(await visible('supportPixResult'),false);
  await page.click('#supportAmounts button:nth-of-type(5)');
  await page.waitForSelector('#supportPixResult:not([hidden])');
  assert.deepEqual(pixBodies.at(-1),{amount:null});
  assert((await page.textContent('#supportAmountText')).startsWith('Valor livre'));
  pixError='Valor fora da faixa permitida.';
  await page.fill('#supportCustom','99999');await page.click('#supportCustomGo');
  await page.waitForFunction(()=>$('supportStatus').textContent==='Valor fora da faixa permitida.');
  assert.equal(await visible('supportPixResult'),false,'erro não deixa um código antigo na tela');
  assert.equal(await page.inputValue('#supportPayload'),'');
  pixError=null;

  // 6b) Na janela do aplicativo (pywebview): quem abre o link é o backend, no navegador padrão,
  // recebendo só o nome do meio (nunca um endereço); o PNG é salvo pelo diálogo nativo.
  const opened=[];
  await page.route('**/api/support/open',r=>{opened.push(JSON.parse(r.request().postData()));json(r,{success:true,opened:true,url:'https://github.com/sponsors/alexpmr'});});
  await page.evaluate(()=>{window.__saved=[];window.pywebview={api:{save_png:async(data,name)=>{window.__saved.push([atob(data).slice(1,4),name]);return {saved:true};}}};});
  await Promise.all([page.waitForRequest('**/api/support/open'),page.click('#supportSponsors')]);
  await page.waitForTimeout(300);
  assert.deepEqual(opened,[{method:'github_sponsors'}]);
  assert.equal(context.pages().length,1,'o pagamento nunca abre dentro do aplicativo');
  await page.click('#supportAmounts button:nth-of-type(1)');
  await page.waitForSelector('#supportPixResult:not([hidden])');
  await page.click('#supportSavePng');
  await page.waitForFunction(()=>$('supportCopyStatus').textContent==='QR Code salvo.');
  assert.deepEqual(await page.evaluate(()=>window.__saved),[['PNG','PT2VHF-Pix-QRCode.png']]);
  await page.evaluate(()=>{delete window.pywebview;});

  // 7) Foco preso no modal, Escape fecha e o foco volta ao botão.
  await page.focus('#supportClose');await page.keyboard.press('Tab');
  assert.equal(await page.evaluate(()=>!!document.activeElement.closest('#supportDialog')),true,'Tab não sai do modal');
  await close();
  assert.equal(await page.evaluate(()=>document.activeElement.id),'supportButton');

  // 8) Endereços hostis vindos do backend nunca viram link.
  statusQueue=[{...OK,methods:{...OK.methods,github_sponsors:{enabled:true,url:'https://github.com.evil.example/sponsors/alexpmr'},
   buy_me_a_coffee:{enabled:true,url:'javascript:alert(1)'}}}];
  await open();
  await page.waitForFunction(()=>!$('supportPix').hidden&&$('supportAmounts').querySelectorAll('button').length===5);
  out.hostile=await page.evaluate(()=>['supportBmc','supportSponsors'].map(id=>[$(id).hidden,$(id).getAttribute('href')]).concat([[$('supportLinks').hidden]]));
  assert.deepEqual(out.hostile,[[true,null],[true,null],[true]]);
  await close();
  for(const url of ['http://github.com/sponsors/alexpmr','https://user@github.com/sponsors/alexpmr','https://github.com:8443/sponsors/alexpmr','https://buymeacoffee.com/x?ref=1','https://GITHUB.com/sponsors/alexpmr','//github.com/sponsors/alexpmr'])
   assert.equal(await page.evaluate(u=>supportSafeUrl(u.includes('buymeacoffee')?'buy_me_a_coffee':'github_sponsors',u),url),null,url);
  assert.equal(await page.evaluate(()=>supportSafeUrl('buy_me_a_coffee','https://www.buymeacoffee.com/exemplo')),'https://www.buymeacoffee.com/exemplo');

  // 9) Indisponível: mensagem clara, nenhum meio à mostra e o resto do app segue funcionando.
  statusQueue=[OFF];
  await open();
  await page.waitForFunction(m=>$('supportStatus').textContent===m,OFF.message);
  assert.deepEqual([await visible('supportPix'),await visible('supportLinks'),await visible('supportSite'),await visible('supportClose')],[false,false,true,true]);
  await page.click('#supportClose');
  await page.waitForFunction(()=>!$('supportDialog').classList.contains('open'));
  await page.evaluate(()=>setView('nodes'));
  await page.waitForFunction(()=>document.querySelector('.view.active')?.id==='viewNodes');

  // 10) Acesso redundante por Ajuda e Sobre.
  statusQueue=[OK];
  for(const [view,id] of [['help','viewHelp'],['about','viewAbout']]){
   await page.evaluate(v=>setView(v),view);
   await page.waitForFunction(i=>document.querySelector('.view.active')?.id===i,id);
   await open('#'+id+' [data-open-support]');
   await page.waitForFunction(()=>!$('supportPix').hidden&&$('supportAmounts').querySelectorAll('button').length===5);
   await close();
  }

  // 11) Idiomas: inglês e espanhol, com o aviso do Pix traduzido e o Pix sempre disponível.
  for(const [lang,label,warning,money] of [['en','Support the project',"Before confirming the Pix, check the recipient's name and details shown by your bank.",'R$10.00'],
    ['es','Apoya el proyecto','Antes de confirmar el Pix, verifica el nombre y los datos del beneficiario que muestra tu banco.',null]]){
   await page.evaluate(l=>applyLanguage(l,false),lang);
   await page.waitForFunction(t=>document.querySelector('#supportButton .supportLabel').textContent===t,label);
   await open();
   await page.waitForFunction(()=>!$('supportPix').hidden&&$('supportAmounts').querySelectorAll('button').length===5);
   await page.waitForFunction(w=>document.querySelector('.supportWarning').textContent===w,warning);
   assert.equal(await page.textContent('#supportTitle'),'♥PT2VHF Support','o nome do módulo não é traduzido');
   const shown=(await page.$$eval('#supportAmounts button',bs=>bs.map(b=>b.textContent))).map(norm);
   if(money)assert.deepEqual([shown[0],shown[4]],[money,'Open amount']);else assert.equal(shown[4],'Valor libre');
   assert.equal(await visible('supportPix'),true);
   await close();
  }
  await page.evaluate(()=>applyLanguage('pt',false));

  // 12) Tema claro e janela estreita.
  await page.evaluate(()=>{document.documentElement.dataset.theme='light';});
  await open();
  out.light=await page.evaluate(()=>{const b=document.querySelector('#supportDialog .supportBox'),s=getComputedStyle(b);return {bg:s.backgroundColor,ink:s.color};});
  assert.equal(out.light.bg,'rgb(255, 255, 255)');
  assert.notEqual(out.light.ink,'rgb(255, 255, 255)','texto legível no tema claro');
  await close();
  await page.setViewportSize({width:420,height:800});
  out.narrow=await page.evaluate(()=>{const b=$('supportButton'),r=b.getBoundingClientRect();return {w:r.width,right:r.right,vw:innerWidth,label:getComputedStyle(b.querySelector('.supportLabel')).display,name:b.title};});
  assert(out.narrow.w>0&&out.narrow.right<=out.narrow.vw+1&&out.narrow.label==='none'&&out.narrow.name.length>10,JSON.stringify(out.narrow));
  await open();
  await page.waitForFunction(()=>!$('supportPix').hidden&&$('supportAmounts').querySelectorAll('button').length===5);
  await page.click('#supportAmounts button:nth-of-type(1)');
  await page.waitForSelector('#supportPixResult:not([hidden])');
  out.narrowBox=await page.evaluate(()=>{const r=document.querySelector('#supportDialog .supportBox').getBoundingClientRect();return {left:r.left,right:r.right,vw:innerWidth,overflow:document.querySelector('#supportDialog .supportBox').scrollWidth>document.querySelector('#supportDialog .supportBox').clientWidth+1};});
  assert(out.narrowBox.left>=0&&out.narrowBox.right<=out.narrowBox.vw&&!out.narrowBox.overflow,JSON.stringify(out.narrowBox));
  await close();

  assert.deepEqual(external.filter(u=>/support|qr|pix|buymeacoffee|github|sponsor/i.test(u)),[],'nenhuma chamada externa ligada ao apoio');
  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log(JSON.stringify(out));
  console.log('PT2VHF Support UI OK: botão, modal, Pix, links, indisponibilidade, idiomas e temas.');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
