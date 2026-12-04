/* #262: o envio recupera o token de segurança quando o aplicativo reiniciou com a página aberta.
   Roda o trecho real da ui.html no Node, com um servidor falso. Não precisa de navegador. */
const fs=require('fs');
const path=require('path');
const assert=require('assert/strict');
const html=fs.readFileSync(path.join(__dirname,'..','mesh_analyzer','ui.html'),'utf8');
const from=html.indexOf("const CSRF_ERROR="),to=html.indexOf('async function api(path,body){');
assert(from>0&&to>from,'trecho do envio não encontrado na ui.html');
const code=html.slice(from,to);
const page=token=>'<html><head>\n<meta name="pt2vhf-csrf" content="'+token+'">\n</head></html>';
function world({serverToken,pageToken,remote=false,pageStatus=200,error='Token de segurança inválido'}){
 const log=[];
 const fetch=async(url,options={})=>{
  const method=options.method||'GET';
  log.push(method+' '+url+(method==='POST'?' '+options.headers['X-PT2VHF-CSRF']+' '+options.headers['Content-Type']:''));
  if(method==='GET')return {ok:pageStatus===200,status:pageStatus,text:async()=>page(serverToken)};
  const good=options.headers['X-PT2VHF-CSRF']===serverToken;
  const body=good?{success:true,echo:options.body}:{success:false,error};
  const res={ok:good,status:good?200:403,json:async()=>body};
  res.clone=()=>res;
  return res;
 };
 const run=new Function('fetch','REMOTE','csrf',code+'\nreturn {csrfFetch,token:()=>csrf};');
 return {...run(fetch,remote,pageToken),log};
}
(async()=>{
 // Token em dia: um envio só, sem buscar a página.
 let w=world({serverToken:'novo',pageToken:'novo'});
 let r=await w.csrfFetch('/api/nodes/friendly',{body:'{"a":1}'});
 assert.equal(r.status,200);assert.deepEqual(w.log,['POST /api/nodes/friendly novo application/json']);
 assert.equal((await r.json()).echo,'{"a":1}');

 // Aplicativo reiniciou: busca o token atual na própria origem e repete uma vez, com o mesmo corpo.
 w=world({serverToken:'novo',pageToken:'velho'});
 r=await w.csrfFetch('/api/nodes/friendly',{body:'{"a":1}'});
 assert.equal(r.status,200);assert.equal(w.token(),'novo');
 assert.deepEqual(w.log,['POST /api/nodes/friendly velho application/json','GET /','POST /api/nodes/friendly novo application/json']);
 assert.equal((await r.json()).echo,'{"a":1}');
 // Os envios seguintes já saem com o token novo.
 await w.csrfFetch('/api/x',{body:'{}'});
 assert.equal(w.log[3],'POST /api/x novo application/json');assert.equal(w.log.length,4);

 // Tipo de conteúdo próprio (restauração de backup).
 w=world({serverToken:'novo',pageToken:'velho'});
 r=await w.csrfFetch('/api/backup/restore',{body:'zip'},'application/zip');
 assert.equal(r.status,200);assert.equal(w.log[2],'POST /api/backup/restore novo application/zip');

 // Outro 403 (não é o token): devolve a resposta, sem buscar a página nem repetir.
 w=world({serverToken:'novo',pageToken:'velho',error:'Origem não autorizada'});
 r=await w.csrfFetch('/api/x',{body:'{}'});
 assert.equal(r.status,403);assert.equal(w.log.length,1);

 // A página não pôde ser lida: devolve a recusa, sem repetir (sem laço).
 w=world({serverToken:'novo',pageToken:'velho',pageStatus:500});
 r=await w.csrfFetch('/api/x',{body:'{}'});
 assert.equal(r.status,403);assert.deepEqual(w.log,['POST /api/x velho application/json','GET /']);assert.equal(w.token(),'velho');

 // Acesso pela rede: nada muda (a sessão tem token próprio e a página se recarrega sozinha).
 w=world({serverToken:'novo',pageToken:'velho',remote:true});
 r=await w.csrfFetch('/api/x',{body:'{}'});
 assert.equal(r.status,403);assert.equal(w.log.length,1);
 console.log('CSRF #262 OK');
})().catch(e=>{console.error(e);process.exitCode=1;});
