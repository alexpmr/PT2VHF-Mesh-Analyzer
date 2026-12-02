/* v0.7.0 no Chromium (#245): no mapa, o nó que tem apelido aparece com o apelido.
   Rótulo fixo, dica, texto alternativo, mapa de calor, busca e "somente identificados".
   Nó sem apelido continua como antes. */
const {chromium}=require('playwright');
const {spawn}=require('child_process');
const fs=require('fs');
const assert=require('assert/strict');
const os=require('os');
const path=require('path');
(async()=>{
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'mesh-ui-'));
 const server=spawn(process.env.PYTHON||'python',['launch.py','--headless','--no-browser','--port','8827','--data-dir',dir],{stdio:'ignore'});
 let browser;
 try{
  let ready=false;
  for(let i=0;i<80;i++){try{ready=(await fetch('http://127.0.0.1:8827/health')).ok;}catch{} if(ready)break;await new Promise(r=>setTimeout(r,100));}
  assert(ready,'HTTP service did not start');
  const options={headless:true,args:['--no-sandbox']};
  if(process.env.MESH_CHROMIUM_EXE)options.executablePath=process.env.MESH_CHROMIUM_EXE;
  else if(process.platform==='win32')options.channel='chrome';
  browser=await chromium.launch(options);
  const page=await browser.newPage({viewport:{width:1400,height:900}}),errors=[],posts=[];
  page.on('pageerror',e=>errors.push(String(e)));
  let answer='Torre Nova';page.on('dialog',d=>d.accept(answer));
  if(process.env.MESH_LEAFLET_PATH)await page.route('**/leaflet.js',r=>r.fulfill({contentType:'text/javascript',body:fs.readFileSync(process.env.MESH_LEAFLET_PATH,'utf8')}));
  const json=(r,body)=>r.fulfill({contentType:'application/json',body:JSON.stringify(body)});
  await page.route('**/api/devices/autoadd',r=>json(r,{success:true,data:{first_run:false,running:false,phase:'done',results:[],added:[]}}));
  await page.route('**/api/whats-new',r=>json(r,{success:true,data:null,seen:true}));

  const A=0x441bf670,LONG='Estação do morro, torre norte, com painel solar e bateria nova instalada em 2026';
  assert.equal(LONG.length,80,'o apelido mais longo que o app aceita');
  let nick='Repetidor da Serra';
  const node=(num,lat,extra)=>Object.assign({node_num:num,node_id:'!'+num.toString(16),long_name:'',short_name:'',friendly_name:'',
   latitude:lat,longitude:-47.93,last_seen_ms:Date.now(),position_ms:Date.now()},extra);
  await page.route('**/api/nodes',r=>json(r,{success:true,data:[
   node(A,-15.70,{long_name:'VHF4_8a68',short_name:'V4',friendly_name:nick}),   // com apelido
   node(A+1,-15.72,{long_name:'Base Dois',short_name:'B2'}),                    // sem apelido
   node(A+2,-15.74,{friendly_name:LONG}),                                       // só apelido, bem longo
   node(A+3,-15.76,{})]}));                                                     // sem nome nenhum
  await page.route('**/api/nodes/friendly',r=>{const b=JSON.parse(r.request().postData());posts.push(b);nick=b.friendly_name;
   return json(r,{success:true,node:{node_num:b.node_num,friendly_name:nick}});});

  await page.goto('http://127.0.0.1:8827/mapa');
  await page.waitForFunction(()=>typeof renderMap==='function'&&typeof map!=='undefined'&&map&&nodes.length===4);
  await page.evaluate(()=>{firstRunDialogChecked=true;dismissFirstRunDialog();});

  // Estado do mapa por latitude: texto da dica, se é fixa, classes e texto alternativo do marcador.
  const draw=changes=>page.evaluate(changes=>{
   const base={showNames:true,mapIdentifiedOnly:false,mapHeatmap:false,showMapNodes:true};
   for(const [id,value] of Object.entries(Object.assign(base,changes.checks||{})))$(id).checked=value;
   $('mapSearchInput').value=changes.search||'';
   if(changes.packets)packets=changes.packets;
   renderMap();
   const out={nodes:{},heat:[]};
   nodeLayer.eachLayer(l=>{const t=l.getTooltip();out.nodes[l.getLatLng().lat.toFixed(2)]={tip:t.getContent(),
     fixed:!!t.options.permanent,cls:t.options.className||'',alt:l.options.alt};});
   if(heatLayer)heatLayer.eachLayer(l=>out.heat.push(l.getTooltip().getContent()));
   return out;
  },changes||{});
  const out={};

  // 1) Rótulo fixo (nomes ligados): apelido para quem tem; nome curto ou Node ID para quem não tem.
  out.fixed=(await draw()).nodes;
  assert.deepEqual(Object.fromEntries(Object.entries(out.fixed).map(([k,v])=>[k,v.tip])),
   {'-15.70':'Repetidor da Serra','-15.72':'B2','-15.74':LONG.replace(/&/g,'&amp;'),'-15.76':'!441bf673'});
  assert(Object.values(out.fixed).every(v=>v.fixed),'rótulos fixos');
  assert(out.fixed['-15.70'].alt.startsWith('Repetidor da Serra · '),out.fixed['-15.70'].alt);
  assert(out.fixed['-15.72'].alt.startsWith('B2 · '),out.fixed['-15.72'].alt);
  // O apelido pode ter 80 caracteres: o rótulo dele é limitado na largura; os demais não mudam.
  assert(/\bnodeNickLabel\b/.test(out.fixed['-15.70'].cls)&&/\bnodeNickLabel\b/.test(out.fixed['-15.74'].cls));
  assert(!/nodeNickLabel/.test(out.fixed['-15.72'].cls)&&!/nodeNickLabel/.test(out.fixed['-15.76'].cls));
  // O Leaflet tira os rótulos do desenho anterior com um esmaecimento de 200 ms: espera sobrar só o atual.
  await page.waitForFunction(()=>document.querySelectorAll('.leaflet-tooltip.nodeShortLabel').length===4);
  out.widths=await page.evaluate(()=>[...document.querySelectorAll('.leaflet-tooltip.nodeShortLabel')].map(e=>({text:e.textContent.slice(0,12),w:Math.round(e.getBoundingClientRect().width),clipped:e.scrollWidth>e.clientWidth})));
  assert.equal(out.widths.length,4);
  const long=out.widths.find(w=>w.text.startsWith('Estação'));
  assert(long&&long.w<=230&&long.clipped,'apelido longo cortado com reticências: '+JSON.stringify(out.widths));
  assert(out.widths.filter(w=>w!==long).every(w=>!w.clipped),JSON.stringify(out.widths));

  // 2) Nomes desligados: a dica ao passar o mouse traz o apelido e o papel.
  out.hover=(await draw({checks:{showNames:false}})).nodes;
  assert(out.hover['-15.70'].tip.startsWith('Repetidor da Serra · ')&&!out.hover['-15.70'].fixed,JSON.stringify(out.hover['-15.70']));
  assert(out.hover['-15.72'].tip.startsWith('B2 · '),out.hover['-15.72'].tip);

  // 3) "Somente identificados": quem recebeu apelido conta como identificado.
  out.identified=Object.keys((await draw({checks:{mapIdentifiedOnly:true}})).nodes).sort();
  assert.deepEqual(out.identified,['-15.70','-15.72','-15.74']);

  // 4) A busca do mapa encontra pelo apelido (e continua encontrando pelo nome do rádio).
  out.searchNick=Object.keys((await draw({search:'repetidor da serra'})).nodes);
  assert.deepEqual(out.searchNick,['-15.70']);
  out.searchReal=Object.keys((await draw({search:'VHF4'})).nodes);
  assert.deepEqual(out.searchReal,['-15.70']);

  // 5) Mapa de calor: a dica também usa o apelido.
  out.heat=(await draw({checks:{mapHeatmap:true},packets:[{from_node:A,timestamp_ms:Date.now()},{from_node:A+1,timestamp_ms:Date.now()}]})).heat;
  assert(out.heat.some(t=>t.startsWith('Repetidor da Serra: '))&&out.heat.some(t=>t.startsWith('B2: ')),JSON.stringify(out.heat));

  // 6) Trocar e remover o apelido atualiza o mapa sem recarregar a página.
  await draw();
  await page.evaluate(num=>openNodeContext(num,200,200),A);
  await page.click('[data-node-action="nickname"]');
  await page.waitForFunction(()=>{let tip='';nodeLayer.eachLayer(l=>{if(l.getLatLng().lat.toFixed(2)==='-15.70')tip=l.getTooltip().getContent();});return tip==='Torre Nova';});
  answer='';
  await page.evaluate(num=>openNodeContext(num,200,200),A);
  await page.click('[data-node-action="nickname"]');
  await page.waitForFunction(()=>{let tip='';nodeLayer.eachLayer(l=>{if(l.getLatLng().lat.toFixed(2)==='-15.70')tip=l.getTooltip().getContent();});return tip==='V4';});
  assert.deepEqual(posts,[{node_num:A,friendly_name:'Torre Nova'},{node_num:A,friendly_name:''}]);
  out.afterRemoval=(await draw()).nodes['-15.70'];
  assert(!/nodeNickLabel/.test(out.afterRemoval.cls)&&out.afterRemoval.alt.startsWith('V4 · '),JSON.stringify(out.afterRemoval));

  assert.deepEqual(errors,[],'sem erros de JavaScript');
  console.log(JSON.stringify(out));
  console.log('v0.7.0 mapa OK (#245): apelido no rótulo, na dica, no mapa de calor, na busca e em "somente identificados".');
 }finally{
  if(browser)await browser.close();
  server.kill();
 }
})().catch(e=>{console.error(e);process.exit(1);});
