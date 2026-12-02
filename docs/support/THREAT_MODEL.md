# PT2VHF Support — Modelo de ameaças

Metodologia: STRIDE (**S**poofing, **T**ampering, **R**epudiation, **I**nformation disclosure,
**D**enial of service, **E**levation of privilege). Probabilidade e impacto em três níveis
(baixa, média, alta), estimados pelo mantenedor do código; não são medições.

Este modelo não afirma que os riscos foram eliminados. Cada linha traz o risco que sobra.

## Ativos

| Ativo | Por que importa |
|---|---|
| A1. Destino das contribuições (chave Pix, beneficiário, endereços) | Uma troca desvia dinheiro de quem quis ajudar o projeto. |
| A2. Chave privada de assinatura | Quem a tem publica configurações que os aplicativos aceitam. |
| A3. Âncoras de confiança embutidas (`trust.py`) | Definem em quem o aplicativo confia. |
| A4. Disponibilidade do aplicativo | O módulo não pode prejudicar as funções principais. |
| A5. Privacidade do usuário | Nenhum dado de contribuição deve sair da máquina. |
| A6. Reputação do projeto | Um desvio, mesmo pequeno, abala a confiança nos programas PT2VHF. |

## Fronteiras de confiança

1. Máquina do mantenedor (chave privada) ↔ hospedagem.
2. Hospedagem e internet ↔ aplicativo.
3. Backend local do aplicativo ↔ interface (WebView ou navegador).
4. Aplicativo ↔ navegador padrão e aplicativo do banco.
5. Canal de distribuição e atualização do aplicativo ↔ máquina do usuário.

## Ameaças

| # | Ameaça (STRIDE) | Ativo | Vetor | Impacto | Prob. | Controles implementados | Risco residual | Mitigação recomendada |
|---|---|---|---|---|---|---|---|---|
| 1 | Comprometimento da Hostinger (T, S) | A1, A6 | Senha vazada, falha do painel ou de outro site da conta; atacante troca `support.json` | Alto | Média | Assinatura Ed25519 obrigatória; sem a chave privada o arquivo trocado é recusado e as contribuições ficam indisponíveis | Indisponibilidade das contribuições; republicação de configuração antiga (ver 9 e 10); adulteração do OTA (ver 17) | 2FA e senha única na hospedagem; conferir os arquivos publicados com `verify` |
| 2 | Substituição da chave Pix (T) | A1 | Editar `support.json`, o cache local ou a resposta em trânsito | Alto | Média | Assinatura cobre todos os bytes; cache revalidado a cada carga; aviso permanente para conferir o beneficiário no banco | Chave privada comprometida (ver 6); programa malicioso local que troque a área de transferência | Conferência do nome no banco pelo usuário; validade curta das configurações |
| 3 | Substituição dos links externos (T, S) | A1, A5 | Configurar um endereço de terceiro | Alto | Média | Endereços fixados no código por comparação exata; conferidos na validação e de novo ao abrir; a interface confere uma terceira vez | Comprometimento da página do projeto no próprio serviço (GitHub ou Buy Me a Coffee) | 2FA nas contas desses serviços |
| 4 | Adulteração do JSON (T) | A1 | Alterar um byte, trocar valores, injetar campos | Alto | Média | Assinatura sobre os bytes originais, antes de interpretar; JSON estrito; campos desconhecidos recusados | Nenhum conhecido sem a chave privada | — |
| 5 | Adulteração da assinatura (T, S) | A1 | Trocar algoritmo, `key_id` ou assinatura; Base64 malformado | Alto | Baixa | Algoritmo fixo no código; formato fechado; Base64 canônico; `key_id` conferido contra a chave embutida | Nenhum conhecido | — |
| 6 | Comprometimento da chave privada (S, E) | A1, A2, A6 | Roubo do arquivo e da senha; malware na máquina do mantenedor; backup exposto | Alto | Baixa | Chave cifrada com senha; ferramenta recusa gravá-la em repositório Git e nunca a exibe; fora de CI, GitHub e hospedagem | **Alto enquanto durar**: o atacante assina configurações válidas até os usuários atualizarem para uma versão que revogue a chave | Máquina dedicada ou token de hardware; versão nova do app com revogação; comunicação pública (ver INCIDENT_RESPONSE) |
| 7 | Homem no meio (T, I) | A1, A5 | Rede hostil, proxy corporativo com certificado próprio | Médio | Baixa | TLS 1.2 ou superior com cadeia e nome conferidos; a assinatura vale mesmo se o TLS falhar como proteção | Bloqueio do acesso (indisponibilidade); observação de que o aparelho consultou o site | — |
| 8 | DNS spoofing (S) | A1 | Resposta DNS falsa para `www.pt2vhf.com` | Médio | Baixa | O servidor falso não tem certificado válido para o nome; e não tem a chave de assinatura | Indisponibilidade | — |
| 9 | Replay de configuração antiga (T) | A1 | Republicar um par antigo, validamente assinado | Médio | Média | Maior versão aceita gravada localmente; validade com data de expiração | Aparelho novo ou com dados apagados aceita configuração antiga ainda dentro da validade | Validade curta (90 dias); ao trocar a chave Pix por incidente, trocar também a chave de assinatura |
| 10 | Rollback (T) | A1 | Apagar `state.json` para reduzir a versão conhecida | Médio | Baixa | Exige acesso local; a configuração ainda precisa de assinatura válida e estar na validade | Igual ao 9 | Igual ao 9 |
| 11 | Adulteração do cache local (T) | A1 | Editar os arquivos em `support/` na pasta de dados | Alto | Baixa | Cache passa de novo por assinatura, esquema, validade e versão; cache inválido é apagado; estado corrompido desabilita | Quem escreve na pasta de dados costuma poder alterar o próprio aplicativo | Permissões padrão da pasta do usuário |
| 12 | Injeção de código (T, E) | A4, A5 | HTML, JavaScript, comandos ou caminhos em campos da configuração | Alto | Baixa | Tipos e formatos fechados; caracteres de controle e invisíveis recusados; interface usa só `textContent`; nenhum valor vira comando, caminho ou SQL | Falha ainda desconhecida em biblioteca de terceiros | Manter dependências atualizadas |
| 13 | Exploração de dependências (T, E) | A4 | Vulnerabilidade em `cryptography` ou `reportlab`; pacote adulterado no índice | Alto | Baixa | Uma dependência nova, consolidada; entradas limitadas em tamanho antes de chegar às bibliotecas | Versões não fixadas por hash; sem análise automática de vulnerabilidades no CI | Arquivo de versões travadas com hash e `pip-audit` no CI (proposta separada) |
| 14 | Redirecionamento malicioso (S) | A1 | Resposta 3xx para outro servidor | Médio | Baixa | O cliente recusa todo redirecionamento e confere o endereço final | Nenhum conhecido | Configurar a hospedagem para responder direto, sem redirecionar |
| 15 | URLs fraudulentas (S) | A1, A5 | Domínio parecido, homógrafo, subdomínio, credenciais ou porta no endereço | Alto | Média | Lista fechada com comparação exata; expressão regular só com ASCII; conferência cruzada com `urlsplit` | Igual ao 3 | — |
| 16 | Comprometimento da cadeia de distribuição (T, E) | A3, A1 | Conta GitHub, workflow ou dependência de build adulterados; binário trocado no site | Alto | Baixa | A chave privada não existe em CI nem no repositório; teste impede chave privada versionada | Um aplicativo adulterado pode trazer outras âncoras de confiança; binários não são assinados | 2FA no GitHub; regra de proteção da `main`; assinatura de binários (proposta separada) |
| 17 | Comprometimento do mecanismo OTA (T, E) | A3, A1, A4 | Trocar `updates.json` e o pacote no site; o SHA-256 vem do mesmo lugar | Alto | Média | **Nenhum controle criptográfico hoje**: a atualização é conferida só por tamanho e SHA-256 do mesmo site | **Alto**: quem controla o site distribui um aplicativo adulterado, o que anula este módulo | Assinar o manifesto de atualização com chave separada e offline (registrado no BACKLOG) |
| 18 | Exfiltração de dados (I) | A5 | O módulo enviar valor, código Pix ou identificador | Médio | Baixa | A única rede do módulo são dois `GET` sem corpo nem identificador; valor e código ficam locais; logs só com códigos de motivo | IP e hora ficam nos registros da hospedagem, como em qualquer acesso | Política de retenção de logs da hospedagem |
| 19 | Negação de serviço (D) | A4 | Site fora do ar, resposta gigante ou lenta, JSON profundo, tentativas em sequência | Baixo | Média | Busca em segundo plano e só ao abrir a tela; 8 s de tempo limite; tetos de 16 KiB e 1 KiB; profundidade limitada; intervalo crescente entre tentativas; exceção inesperada desabilita só o módulo | Contribuições indisponíveis enquanto durar | — |
| 20 | Repúdio (R) | A6 | Dúvida sobre quem publicou uma configuração | Baixo | Baixa | Só o detentor da chave assina; `key_id` e versão vão para o log do aplicativo | Não há registro público das versões publicadas | Guardar cada par assinado em arquivo offline datado |
| 21 | Engenharia social no pagamento (S) | A1 | Convencer o usuário de que o app confirma pagamento ou pede dados | Médio | Baixa | O app nunca pede senha, token ou cartão e nunca confirma pagamento; textos dizem isso | Golpes fora do aplicativo usando o nome do projeto | Comunicar os canais oficiais no site |

## Hipóteses

- A biblioteca `cryptography` e o Ed25519 são considerados corretos.
- O sistema operacional e a pasta de dados do usuário não estão sob controle de um atacante.
- O mantenedor confere o resumo mostrado pela ferramenta antes de assinar.

## Revisão

Rever este modelo a cada mudança de formato da configuração, a cada novo meio de contribuição
e quando o mecanismo de atualização passar a ser assinado.
