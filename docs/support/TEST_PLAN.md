# PT2VHF Support — Plano de testes

Os testes usam chaves geradas em memória e descartadas, uma "rede" simulada e uma chave Pix
fictícia em domínio reservado (`teste-nao-usar@example.invalid`). Nenhum teste faz pagamento,
acessa serviço externo ou usa chave de produção.

## Como rodar

```bash
python -m unittest discover -s tests -p "test_support*.py" -v     # módulo
python -m unittest discover -s tests -v                            # suíte inteira
node scripts/test_ui_v0700.cjs                                     # interface, no Chrome (precisa de `npm i playwright`)
```

No CI (`.github/workflows/windows.yml`) a suíte Python roda em Windows, Linux e macOS, e o
teste de interface roda no Chrome do job Windows, junto com os demais `test_ui_*`.

## O que é coberto

| Arquivo | O que exercita |
|---|---|
| `tests/test_support_core.py` | Assinatura, JSON estrito, esquema, endereços, serviço (cache, rollback, bloqueio, intervalo entre tentativas), cliente HTTPS |
| `tests/test_support_pix.py` | CRC16, BR Code (incluindo o exemplo do manual do Banco Central), chaves, valores, matriz do QR Code |
| `tests/test_support_signer.py` | Ferramenta de assinatura: geração e proteção da chave, assinar, verificar, recusas, linha de comando |
| `tests/test_support_app.py` | Rotas da API local pelo `Handler` real, ponte de salvar PNG, textos e traduções da interface, ausência de rastreamento, exemplo e esquema publicados |
| `scripts/test_ui_v0700.cjs` | Interface no Chrome: botão, modal, Pix, QR Code, copiar, PNG, links, indisponibilidade, foco, idiomas, tema claro, janela estreita |

### Testes funcionais

| Requisito | Teste |
|---|---|
| Configuração válida; funcionalidade habilitada | `Service.test_valid_configuration_enables_methods` |
| Funcionalidade desabilitada | `Service.test_global_switch_off`, `ConfigSchema.test_global_switch_disables_every_method` |
| Habilitação individual dos meios | `Service.test_pix_disabled_in_configuration`, `Service.test_buy_me_a_coffee_enabled_by_signed_configuration`, `ConfigSchema.test_disabled_methods_may_be_empty` |
| QR Code | `QrCode.*`; no Chrome, o desenho do canvas |
| Pix Copia e Cola | `Payload.*`, `Service.test_pix_payload_from_validated_configuration`, `Service.test_pix_with_open_amount` |
| Valores monetários | `Amounts.*`, `Payload.test_amount_formatting_never_uses_floats` |
| Internacionalização | `Wiring.test_translations_cover_every_supported_language`; no Chrome, inglês e espanhol |
| Temas claro e escuro, responsividade | `scripts/test_ui_v0700.cjs` (passos 12) |
| Abertura de links externos | `Http.test_open_uses_only_the_validated_address`; no Chrome, passo 6b |

### Testes criptográficos

| Requisito | Teste |
|---|---|
| Assinatura válida | `Signature.test_valid_signature_returns_key_id` |
| Assinatura inválida; um byte alterado; valor, chave Pix e links alterados | `Signature.test_changed_byte_is_rejected`, `Service.test_tampered_content_blocks_and_drops_cache` |
| Assinatura ausente | `Service.test_unsigned_or_missing_signature_never_enables` |
| Chave pública desconhecida | `Signature.test_unknown_key_is_rejected`, `Signature.test_wrong_key_under_trusted_id_is_rejected` |
| Chave revogada | `Signature.test_revoked_key_is_rejected_even_if_trusted`, `Service.test_cache_not_trusted_after_key_revocation` |
| Algoritmo não autorizado | `Signature.test_only_ed25519_is_accepted` |
| Base64 inválido | `Signature.test_malformed_signature_files` |
| Rotação de chaves | `Signature.test_multiple_trusted_keys_allow_rotation` |
| Sem chave embutida, nada vale | `Signature.test_no_trusted_keys_means_nothing_verifies`, `Service.test_embedded_production_trust_is_fail_secure` |

### Testes adversariais

| Requisito | Teste |
|---|---|
| Replay e rollback | `Service.test_rollback_is_rejected` |
| Mesma versão, conteúdo diferente | `Service.test_same_version_with_other_content_is_rejected` |
| Expirada; emitida no futuro | `Service.test_expired_and_future_configurations`, `ConfigSchema.test_validity_window` |
| Relógio incorreto | `Service.test_clock_moved_backwards_invalidates_cache` |
| Campos duplicados | `StrictJson.test_duplicate_keys` |
| JSON grande ou profundo | `StrictJson.test_size_depth_and_shape`, `StrictJson.test_long_strings_and_many_items` |
| Caracteres de controle | `StrictJson.test_control_and_invisible_characters` |
| Injeção de HTML, JavaScript e comandos | `ConfigSchema.test_enabled_pix_must_be_complete`, `Payload.test_rejects_bad_beneficiary_data`, `Urls.test_hostile_urls` |
| URL com credenciais, porta, domínio parecido, homógrafos | `Urls.test_hostile_urls`, `Urls.test_exact_github_sponsors`, `Urls.test_buymeacoffee_only_the_confirmed_address` |
| Redirecionamento malicioso | `Client.test_redirects_and_status` |
| Cache adulterado | `Service.test_cache_is_revalidated_on_load`, `Service.test_corrupted_state_file_is_fail_secure` |
| Certificado inválido, nome incompatível | `Client.test_network_errors_become_transport_errors`, `Client.test_tls_context_verifies_and_requires_tls12` (**simulado**, ver limites) |
| Downgrade para HTTP | `Client.test_only_official_https_endpoints` |
| Falha de conectividade | `Service.test_network_failure_uses_valid_cache_for_24h`, `Service.test_network_failure_without_cache` |
| Resposta parcial ou grande | `Client.test_size_limit`, `Service.test_tampered_content_blocks_and_drops_cache` |
| JSON e assinatura de versões incompatíveis | `Service.test_tampered_content_blocks_and_drops_cache` |
| Falha inesperada não derruba o app | `Service.test_unexpected_exception_never_escapes` |
| Logs sem dados sensíveis | `Service.test_logs_carry_no_sensitive_data` |

### Testes de regressão

| Requisito | Como é coberto |
|---|---|
| Inicialização, funcionalidades existentes, OTA, internacionalização existente | Suíte existente do projeto (`tests/` e `scripts/test_ui_*.cjs`), que continua rodando inteira no CI |
| Nenhuma função depende de contribuição | `Wiring.test_no_feature_depends_on_contributions`, `Wiring.test_never_opens_by_itself` |
| Comunicação de rede | `Client.test_returns_body_and_sends_no_identifiers`; nada é buscado antes de abrir a tela (Chrome, passo 1) |
| Contadores cumulativos | Não são tocados pelo módulo; `download-stats.yml` não foi alterado |
| Desempenho e memória | **Não medidos.** O módulo só é carregado quando a tela de apoio é aberta |
| Build e empacotamento | **Só no CI** (PyInstaller, Setup, DMG, `.deb`, container) |

## Resultados desta entrega (02/12/2026)

Esta máquina de desenvolvimento não tem Python nativo. Os testes Python rodaram em **Pyodide
0.27.7 (CPython 3.12.7 em WebAssembly) sobre Node.js**: é o mesmo interpretador e a mesma
biblioteca `cryptography`, mas sem threads, sem sockets e sem as bibliotecas de rádio. **É uma
simulação do ambiente, não o CI.**

| Verificação | Onde rodou | Resultado |
|---|---|---|
| `tests/test_support_*.py` | Pyodide (simulação) | **105 testes, todos passaram** |
| Suíte inteira do projeto | Pyodide (simulação) | 723 executados; 582 passaram ou foram pulados; 141 não passam (10 falhas, 131 erros). **Os mesmos 141, pelo nome, não passam no `main`**: dependem de threads, processos ou das bibliotecas `meshtastic`, `serial`, `meshcore` e `truststore`, que o ambiente simulado não tem. Nenhum teste passou a falhar por causa desta entrega. |
| Mutação (20 controles de segurança desligados, um por vez, numa cópia) | Pyodide (simulação) | **20 de 20 detectadas** pela suíte: assinatura, rollback, reúso de versão, idade do cache, bloqueio, validade, emissão futura, chaves duplicadas, campos extras, chave revogada, algoritmo, `key_id`, lista de servidores, endereços fixos, redirecionamento, teto de tamanho, CRC16, endereço escolhido pelo cliente e abertura automática da tela |
| `scripts/test_ui_v0700.cjs` | **Chrome real** (Windows 11), com o backend real servido a partir do Pyodide | Passou, 3 execuções seguidas |
| Mutação na interface (link para servidor fora da lista; cópia a partir do campo editável) | Chrome real | **2 de 2 detectadas** |
| Ponta a ponta sem simular a API: configuração assinada com chave descartável → backend → tela → QR Code lido de volta do canvas com decodificador independente (jsQR) | Chrome real + Pyodide | QR Code igual ao Pix Copia e Cola; CRC16 conferido por implementação independente; campo de valor presente só quando há valor; os dois links abertos pelo backend só com o nome do meio; nenhuma requisição externa ligada ao apoio |
| Os 18 `scripts/test_ui_*.cjs` que já existiam | Chrome real, mesmo arranjo | 16 passaram. `test_ui_v0638` e `test_ui_v0641` falham **com o mesmo erro no `main`** neste arranjo (dependem de tarefas em segundo plano do backend) |
| BR Code contra o exemplo do manual do Banco Central | Pyodide | Igual byte a byte (`...63041D3D`) |
| Suíte inteira, CPython nativo | **CI** (run 46925300061, commit `bf3c3cb`): Windows, Linux, macOS x64 e macOS arm64 | **789 testes, todos passaram** nos quatro sistemas (6 pulados no Windows, 8 nos demais; os pulados já existiam: `amqtt`, `pypdf`, portable e PowerShell). Os 105 testes do módulo rodaram e nenhum falhou. `cryptography` instalada: 51.0.0 |
| Empacotamento (PyInstaller, `.deb`, DMG, container) | **CI**, mesmo run | Linux, macOS x64, macOS arm64 e container: **concluídos**. Windows: **não executado** (o job parou antes, no teste de interface abaixo) |
| Testes de interface no Chrome | **CI**, Windows, mesmo run | Os 15 testes anteriores da lista do workflow passaram. `test_ui_v0668` (da versão anterior) **falhou** duas vezes com `route.fetch: connect ECONNREFUSED 127.0.0.1:8825`; por isso `test_ui_v0700` **não chegou a rodar** nesse run |
| Tudo de novo, com a correção do `test_ui_v0668` | **CI** (run 46928636676, commit `e285dd0`): os mesmos quatro sistemas e o container | **Todos os jobs concluídos.** Windows: 789 testes (6 pulados), os 17 testes de interface no Chrome sem repetição, incluindo `test_ui_v0668` e `test_ui_v0700`, EXE, teste de HTTPS do EXE, atualizador com o portable, ZIP e instalador. O PyInstaller processou o `hook-cryptography`. Publicação de release e de container: puladas (só rodam na `main`) |

Durante a verificação no Chrome apareceu e foi corrigida uma falha do próprio teste de
interface: ao reabrir a tela, ele lia os botões da abertura anterior antes de a resposta nova
chegar. Agora ele espera a seção Pix ficar visível.

## Limites da validação

- **Falha do `test_ui_v0668` no CI do Windows**: a rota de `/api/state` do teste chamava
  `route.fetch()` sem tratar erro, e uma consulta recusada derrubava o Node (mesma fragilidade
  já corrigida em v0637, v0647 e v0648, #196). Reproduzido localmente no Chrome recusando só a
  primeira consulta: o teste original cai com o mesmo erro, o corrigido passa. Com a correção
  (`e285dd0`) o job do Windows passou inteiro no run 46928636676. **Por que o runner recusou a
  conexão não foi determinado**: uma única execução aprovada não prova que a recusa deixou de
  acontecer, só que ela não derruba mais o teste.
- **Tela de apoio no executável não aberta**: o build do Windows foi concluído e incluiu a
  `cryptography`, mas o CI não tem um passo que abra a tela de apoio no executável. Falta
  conferir isso à mão em um pacote gerado.
- **macOS x64 compila a `cryptography` do código-fonte** (não há pacote pronto para essa
  plataforma na versão 51.0.0): funcionou, mas deixa o build mais lento e dependente do
  compilador Rust do runner.
- **TLS real não testado**: certificado inválido e nome incompatível são simulados com erros
  injetados. O contexto TLS é o mesmo já usado pelo restante do aplicativo.
- **Busca em segundo plano**: os testes executam a busca de forma síncrona; a thread real só
  roda em CPython.
- **Janela nativa (pywebview)**: `save_png` e a abertura de links pelo backend foram testadas
  com a janela simulada. Falta conferir no aplicativo instalado em Windows, macOS e Linux.
- **Configuração de produção**: não existe chave nem arquivo publicado; o caminho de ponta a
  ponta com o site real não foi exercitado.
- **Pagamento real**: nunca é feito por teste automatizado.
- **Análise de vulnerabilidades das dependências** (`pip-audit` ou similar): não executada.

## Testes manuais pendentes (mantenedor)

- [x] Rodar o CI no branch e conferir os quatro sistemas e os testes do Chrome
      (run 46928636676, 02/12/2026).
- [ ] Abrir o executável gerado pelo CI e a tela **Apoie o projeto** (confirma o empacotamento).
- [ ] Depois de criar a chave e publicar a configuração: gerar um Pix, ler o QR Code no
      aplicativo do banco e conferir beneficiário e valor **antes** de confirmar.
- [ ] Colar o Pix Copia e Cola no aplicativo do banco e conferir o mesmo.
- [ ] Clicar nos links na janela do aplicativo e conferir que abrem no navegador padrão.
- [ ] Salvar o QR Code em PNG pela janela do aplicativo.
- [ ] Publicar de propósito, numa cópia de teste, um par adulterado e conferir que o
      aplicativo mostra "Contribuições temporariamente indisponíveis".
- [ ] Conferir os três idiomas e os dois temas no aplicativo instalado.
