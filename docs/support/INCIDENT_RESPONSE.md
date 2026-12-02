# PT2VHF Support — Resposta a incidentes

Procedimentos para quando houver suspeita de fraude ou comprometimento. Leia antes de precisar.

## Como perceber

- Um usuário relata que o banco mostrou um beneficiário diferente do esperado.
- Os arquivos em `https://www.pt2vhf.com/api/` não passam em `verify`, ou mudaram sem você
  ter publicado.
- O aplicativo passa a mostrar "Contribuições temporariamente indisponíveis" para todos, e o
  log traz `PT2VHF Support: configuração recusada (...)`.
- Aviso de acesso estranho na Hostinger, no GitHub, no Buy Me a Coffee ou no banco.
- Arquivos novos ou alterados no site que você não reconhece.

Códigos de recusa no log do aplicativo: `bad_signature`, `signature_format`, `unknown_key`,
`revoked_key`, `rollback`, `version_reused`, `expired`, `not_yet_valid`, `json`, `schema`,
`pix`, `url`. Um `bad_signature` ou `rollback` isolado durante uma publicação sua é esperado;
fora disso, trate como incidente.

Conferência rápida do que está publicado:

```bash
curl -fsS -o agora.json https://www.pt2vhf.com/api/support.json
curl -fsS -o agora.sig  https://www.pt2vhf.com/api/support.json.sig
python3 tools/pt2vhf_support_signer.py verify agora.json agora.sig
python3 tools/pt2vhf_support_signer.py validate agora.json     # mostra chave Pix, beneficiário e links
```

Compare com a última versão do seu arquivo offline.

## Classificação

| Cenário | O que o atacante consegue | Gravidade |
|---|---|---|
| A. Hospedagem comprometida, chave privada segura | Tirar as contribuições do ar; republicar configuração antiga ainda válida; **adulterar downloads e atualizações do aplicativo** | Alta, pelo OTA |
| B. Chave privada comprometida | Publicar configuração válida com outra chave Pix (se também tiver a hospedagem ou a rede) | Crítica |
| C. Página do projeto em serviço externo comprometida (GitHub, Buy Me a Coffee) | Desviar o que for pago por aquele serviço | Alta |
| D. Erro seu (chave Pix errada assinada) | — | Média |

## Primeiras ações (qualquer cenário)

1. **Preserve evidências antes de limpar**: baixe os arquivos publicados como estão, os logs
   de acesso da hospedagem, a lista de arquivos com datas e os registros de login. Guarde
   cópias com data e hora. Anote o que foi observado e quando.
2. **Desabilite as contribuições** com uma configuração de emergência (abaixo), se a chave
   privada for considerada segura.
3. Troque as senhas e encerre as sessões das contas envolvidas, a partir de uma máquina limpa.

## Desabilitação emergencial

Use sempre uma configuração **assinada e com versão maior**. Apagar os arquivos não basta: quem
controla o site pode recolocar um par antigo, e aparelhos com cache seguem usando-o por até 24 h.

```bash
# em support.json: "enabled": false
python3 tools/pt2vhf_support_signer.py stamp support.json --days 30
python3 tools/pt2vhf_support_signer.py sign support.json --key <chave> --previous <último publicado>
```

Publique conforme [DEPLOYMENT.md](DEPLOYMENT.md). Com a versão maior registrada, cada aplicativo
que a receber passa a recusar as versões anteriores.

Limites: aparelhos sem rede só recebem a mudança quando voltarem a consultar (cache de até
24 h); aparelhos recém-instalados não têm histórico e aceitariam um par antigo ainda válido,
se o atacante o recolocar no site. Para fechar essa brecha depois de um incidente sério, troque
a chave de assinatura (cenário B), mesmo que ela não tenha vazado.

## Cenário A — hospedagem comprometida

1. Evidências e desabilitação emergencial, como acima.
2. Trate o site inteiro como não confiável, **incluindo os instaladores e o `updates.json`**.
   Hoje a atualização automática confere os pacotes só por SHA-256 publicado no mesmo site.
   Compare os arquivos publicados com os artefatos gerados pelo GitHub Actions (o
   `SHA256SUMS.txt` da release no GitHub, também impresso no registro do workflow) e retire
   do ar o que não conferir.
3. Investigue: logs de acesso e de erro, arquivos alterados recentemente, contas FTP/SSH,
   tarefas agendadas, plugins e temas, outros sites na mesma conta. Abra chamado na Hostinger.
4. Recupere: troque todas as credenciais, remova acessos desconhecidos, restaure o site a
   partir de fonte limpa (não do próprio servidor), republique os instaladores a partir dos
   artefatos do CI e a configuração a partir do seu arquivo offline, com versão maior.
5. Se houve chance de instaladores adulterados terem sido baixados, avise os usuários
   (abaixo) e publique uma versão nova.

## Cenário B — chave privada comprometida ou sob suspeita

Uma revogação assinada pela chave comprometida não tem valor: o atacante assinaria o
contrário. A recuperação usa um canal independente, que é a atualização do aplicativo.

1. Evidências. Tire a máquina suspeita da rede.
2. Crie uma chave nova em **outra** máquina de confiança.
3. Em `mesh_analyzer/support/trust.py`: inclua a chave nova em `TRUSTED_KEYS`, retire a antiga
   e inclua o `key_id` antigo em `REVOKED_KEY_IDS`. Publique a versão em todos os aplicativos
   PT2VHF que usam o módulo.
4. Assine a configuração com a chave nova e publique. Aplicativos atualizados passam a
   recusar tudo o que foi assinado com a chave antiga, inclusive o cache local.
5. Se a chave Pix legítima continuar a mesma, não é preciso mudá-la; o que muda é quem
   consegue publicar.
6. Avise os usuários para atualizar. **Versões antigas do aplicativo continuam confiando na
   chave comprometida** até serem atualizadas: enquanto existirem, o atacante que também
   controlar o site ou a rede consegue enganá-las.
7. Considere também o cenário A: se o atacante chegou à chave, pode ter chegado ao site.

Este cenário depende da atualização do aplicativo ser confiável. Enquanto o manifesto de
atualização não for assinado, um atacante com o site e a chave pode bloquear a recuperação.
Nesse caso, publique os instaladores por um canal alternativo conferível (GitHub Releases, com
os SHA-256 do CI) e comunique-o fora do site.

## Cenário C — conta externa comprometida

1. Desabilite só aquele meio (`"enabled": false` nele) e publique com versão maior.
2. Recupere a conta no serviço (senha, 2FA, sessões, dados de recebimento).
3. Reabilite depois de conferir a página.

## Cenário D — erro na configuração

Corrija, `stamp`, `sign`, publique. A versão maior substitui a errada. Para voltar a um
conteúdo anterior, assine-o de novo com versão maior: os aplicativos nunca aceitam versão menor.

## Comunicação aos usuários

Seja direto e rápido. Canais: página do projeto, README do repositório, grupos de
radioamadores onde os programas são divulgados, e as notas da versão seguinte.

Informe: o que aconteceu e em que período; quais versões e meios foram afetados; a chave Pix
e o nome do beneficiário corretos; o que o usuário deve fazer (atualizar; se fez Pix para
beneficiário desconhecido no período, acionar o próprio banco, que pode abrir o Mecanismo
Especial de Devolução); e o que foi feito para corrigir. Não peça dados bancários a ninguém.

Avalie com apoio jurídico se há obrigação de comunicar o incidente a autoridades. O módulo não
coleta dados pessoais, mas o site e os serviços externos podem ter registros.

## Validação depois da recuperação

- [ ] `verify` e `validate` nos arquivos baixados do site conferem com o arquivo offline.
- [ ] Num aplicativo atualizado, a tela mostra os meios certos; o QR Code lido no banco mostra o beneficiário certo.
- [ ] Num aplicativo com dados antigos, a configuração nova substitui a anterior.
- [ ] O par antigo, recolocado numa cópia de teste, é recusado (`rollback` ou `revoked_key`).
- [ ] Instaladores e `updates.json` conferem com os SHA-256 do CI.
- [ ] Senhas trocadas, 2FA ativo, acessos desconhecidos removidos.
- [ ] Registro do incidente guardado: linha do tempo, causa, impacto, correções.
- [ ] [THREAT_MODEL.md](THREAT_MODEL.md) revisto com o que foi aprendido.
