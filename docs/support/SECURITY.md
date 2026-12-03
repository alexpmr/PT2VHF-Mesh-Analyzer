# PT2VHF Support — Segurança

Este documento descreve os controles implementados e seus limites. Ele não afirma que o módulo
é seguro em sentido absoluto; os riscos que sobram estão em [THREAT_MODEL.md](THREAT_MODEL.md).

## O que se quer proteger

- O destino do dinheiro: a chave Pix, o nome do beneficiário e os endereços de pagamento.
- O usuário: nenhum dado dele é coletado, e ele não pode ser levado a um site falso pelo app.
- O aplicativo: uma falha deste módulo não pode derrubar nem travar o restante.

## Princípios

1. **A hospedagem não é confiável.** Quem invadir o site troca arquivos, mas não consegue
   assinar. Só vale configuração assinada com Ed25519 por uma chave embutida no aplicativo.
2. **Não existe caminho sem assinatura.** Não há opção, variável de ambiente ou modo de
   depuração que desligue a verificação. Sem chave embutida, o módulo fica desabilitado e nem
   acessa a rede.
3. **Falha segura.** Na dúvida, as contribuições ficam indisponíveis e o resto do aplicativo
   segue funcionando.
4. **Dados são dados.** Nenhum valor recebido é tratado como código, HTML, caminho, comando ou
   SQL. Na interface, tudo entra por `textContent`.

## Controles

| Controle | Implementação | Teste |
|---|---|---|
| Assinatura obrigatória, antes de ler o JSON | `crypto.verify`, chamada primeiro em `SupportService._validate` | `Signature.*`, `Service.test_unsigned_or_missing_signature_never_enables` |
| Assinatura sobre os bytes originais, sem reserializar | `verify(signature, bytes(config_raw))` | `test_changed_byte_is_rejected` |
| Algoritmo fixo | `trust.ALGORITHM`; o servidor não escolhe | `test_only_ed25519_is_accepted` |
| Várias chaves confiáveis, com identificador | `trust.TRUSTED_KEYS` | `test_multiple_trusted_keys_allow_rotation` |
| Chaves revogadas | `trust.REVOKED_KEY_IDS`, conferido antes da lista de confiáveis e também no cache | `test_revoked_key_is_rejected_even_if_trusted`, `test_cache_not_trusted_after_key_revocation` |
| A configuração não altera as âncoras de confiança | chaves e revogações ficam só no código | `test_unknown_missing_and_wrong_types` (campos extras recusados) |
| Rollback e replay | maior versão e SHA-256 gravados em `state.json` | `test_rollback_is_rejected`, `test_same_version_with_other_content_is_rejected` |
| Validade | `schema.check_validity` | `test_expired_and_future_configurations`, `test_validity_window` |
| JSON estrito | `schema.parse_strict` | `StrictJson.*` |
| Esquema fechado | `schema.validate_config` | `ConfigSchema.*` |
| Destinos em lista fechada, por comparação exata | `urls.validate` | `Urls.*` |
| Endereço conferido de novo ao abrir | `SupportService.url` | `test_link_addresses_are_revalidated_when_opened` |
| HTTPS com cadeia e nome conferidos, TLS 1.2 ou superior | `client.tls_context` (contexto único do app) | `test_tls_context_verifies_and_requires_tls12` |
| Sem redirecionamento, com tempo limite e teto de tamanho | `client.fetch` | `Client.*` |
| Cache só de configuração validada, revalidado a cada carga | `SupportService._load_cache` | `test_cache_is_revalidated_on_load`, `test_tampered_content_blocks_and_drops_cache` |
| Gravação atômica | `store.atomic_write` | `test_files_on_disk` |
| Logs sem dados sensíveis | só códigos de motivo e número da versão | `test_logs_carry_no_sensitive_data` |
| Pix gerado localmente | `pix.build_payload`, `pix.qr_rows` (ReportLab, já usado pelo app) | `test_support_pix.py`, `test_no_tracking_external_qr_or_weakened_tls` |
| Rotas locais protegidas | endereço local e CSRF do próprio aplicativo | `Http.test_requests_are_protected` |

### Endereços permitidos

| Meio | Regra |
|---|---|
| GitHub Sponsors | exatamente `https://github.com/sponsors/alexpmr` |
| Buy Me a Coffee | exatamente `https://buymeacoffee.com/pt2vhf` (confirmado pelo mantenedor em 02/12/2026) |
| Site | exatamente `https://www.pt2vhf.com` |

São recusados: `http`, usuário ou senha no endereço, porta, parâmetros e fragmentos, IP,
`localhost`, subdomínios não previstos, domínios parecidos, letras de outros alfabetos, espaços,
caracteres de controle, codificação percentual e qualquer esquema que não seja `https`. Não há
comparação por trecho do texto.

Os links abrem no navegador padrão do sistema. O aplicativo não usa janela interna para
pagamento e mostra o nome do servidor de destino ao lado de cada link.

### Pix

- O aplicativo nunca pede senha de banco, token, código de autenticação ou dados de cartão.
- Ele não acompanha pagamentos e nunca diz que um pagamento foi confirmado. Copiar o código
  não é tratado como pagamento.
- O aviso "Antes de confirmar o Pix, confira o nome e os dados do beneficiário apresentados
  pelo seu banco." fica sempre visível. Essa conferência no banco é a última barreira contra
  uma chave trocada, e depende do usuário.
- O QR Code (desde o #254) é gerado no backend, da chave e do beneficiário já validados, como
  Pix de valor livre. A tela recebe só a matriz e a desenha se ela for quadrada, de 21 a 177
  módulos e feita só de "0" e "1"; caso contrário mostra a marca e a chave, sem QR Code.
- O valor escolhido fica na máquina do usuário. Não vai ao site PT2VHF nem para o log.

## Privacidade (LGPD)

O módulo não coleta nome, CPF, dados bancários, dados de cartão, credenciais nem informação
sobre pagamentos. Não há rastreamento, pixels ou analytics.

| Fluxo | O que sai da máquina |
|---|---|
| Abrir a tela de apoio | Dois `GET` a `www.pt2vhf.com`, com `User-Agent: PT2VHF-Mesh-Analyzer/<versão>`. Sem cookies, sem identificador do aparelho. A hospedagem registra o IP e a hora, como em qualquer acesso web. |
| Copiar a chave Pix | Nada. A chave vem da configuração assinada e a cópia acontece no aparelho. |
| Pagar o Pix | Acontece no aplicativo do banco do usuário. O PT2VHF não participa. |
| Abrir Buy Me a Coffee ou GitHub Sponsors | O navegador do usuário acessa o serviço, sob a política de privacidade dele. |

## Dependência nova

| Pacote | Uso | Justificativa |
|---|---|---|
| `cryptography>=42.0.0` | Verificação e geração de assinaturas Ed25519; cifragem da chave privada na ferramenta | Biblioteca da Python Cryptographic Authority, licença Apache-2.0/BSD, amplamente usada e mantida. Evita implementar criptografia própria, o que a especificação proíbe. |

O QR Code usa o `reportlab`, que o aplicativo já tinha. Nenhuma outra dependência foi
adicionada. Não foi executada análise automática de vulnerabilidades das dependências nesta
entrega; ver [TEST_PLAN.md](TEST_PLAN.md).

## Cadeia de distribuição (CI/CD)

Os workflows existentes foram preservados. A única mudança foi incluir o teste de interface
`test_ui_v0700` na lista de testes do Chrome. A chave de assinatura das configurações não
existe em nenhum workflow, secret ou artefato, e um teste impede chave privada versionada.

Avaliação do que a especificação pede, com o que ficou como proposta separada (BACKLOG):

| Item | Situação |
|---|---|
| Permissões mínimas do GitHub Actions | `windows.yml` concede `contents: write` e `packages: write` ao workflow inteiro. Proposta: conceder só aos jobs de publicação. Não alterado nesta entrega para não mexer no fluxo de release. |
| Controle de alterações em workflows | Proposta: `CODEOWNERS` para `.github/` e proteção efetiva da `main`. |
| Revisão de dependências e análise de vulnerabilidades | Não há `pip-audit` nem Dependabot. Proposta: incluir no CI. |
| Secret scanning | Depende de configuração do repositório no GitHub (não verificada aqui). |
| Análise estática de segurança | Não há (CodeQL ou Bandit). Proposta. |
| Verificação dos artefatos gerados | Já existe: `SHA256SUMS.txt` gerado e publicado pelo CI. |
| SBOM | Não há. Proposta. |
| Assinatura de binários | Não há; os aplicativos não são assinados. |
| Integridade do OTA e do manifesto | SHA-256 do mesmo site, sem assinatura. **Risco relevante**, ver abaixo. |

Chaves diferentes para finalidades diferentes: a chave deste módulo assina só a configuração
de apoio. Assinatura de binários e do manifesto de atualização, quando forem implementadas,
devem ter chaves próprias.

## Limites das garantias

- **Aparelho recém-instalado ou com dados apagados** não tem histórico de versão: aceita
  qualquer configuração assinada e ainda válida, mesmo que antiga. Por isso a validade das
  configurações deve ser curta (sugestão: 90 dias).
- **Relógio errado**: com o relógio atrasado, uma configuração vencida pode ser aceita; com o
  relógio adiantado, uma configuração válida é recusada.
- **Revogação não é imediata**: um aparelho sem rede usa o cache por até 24 h, e a lista de
  chaves revogadas só muda com uma nova versão do aplicativo.
- **Chave privada comprometida**: quem a tiver assina configurações válidas. O remédio é uma
  nova versão do aplicativo com a chave revogada; ver [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md).
- **Atualização do aplicativo (OTA)**: os pacotes são conferidos por SHA-256 publicado no
  mesmo site, sem assinatura. Quem controlar o site pode distribuir um aplicativo adulterado,
  o que anula todos os controles deste módulo. É o maior risco residual e está registrado no
  backlog como correção separada.
- **Máquina do usuário comprometida**: um programa malicioso local pode trocar o conteúdo da
  área de transferência ou alterar o aplicativo. Está fora do alcance do módulo.
