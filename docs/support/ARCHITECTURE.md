# PT2VHF Support — Arquitetura

Módulo de contribuição voluntária (Pix, Buy Me a Coffee e GitHub Sponsors) dos aplicativos PT2VHF.
O aplicativo continua 100% gratuito: nenhuma função consulta o módulo, e uma falha dele nunca
interrompe o restante.

## Visão geral

```
 Mantenedor (máquina de confiança)          Hostinger (só arquivos públicos)
 ┌──────────────────────────────┐           ┌───────────────────────────────────┐
 │ tools/pt2vhf_support_signer  │  envio    │ /api/support.json                 │
 │ chave privada Ed25519 cifrada│ ────────► │ /api/support.json.sig             │
 └──────────────────────────────┘  manual   └────────────────┬──────────────────┘
                                                             │ HTTPS (GET, sem dados do usuário)
 Aplicativo                                                  ▼
 ┌─────────────────────────────────────────────────────────────────────────────┐
 │ ui.html  ──►  /api/support/*  ──►  mesh_analyzer/support (SupportService)   │
 │ (botão ♥, modal)  (API local)      assinatura → JSON estrito → esquema →    │
 │                                    validade → versão → cache                │
 └─────────────────────────────────────────────────────────────────────────────┘
```

O servidor só hospeda dois arquivos estáticos. Ele não recebe valores, códigos Pix nem
identificadores, e não participa do pagamento. Quem decide se a configuração vale é o
aplicativo, com a chave pública embutida nele.

## Componentes

| Responsabilidade (especificação) | Onde está |
|---|---|
| UI | `mesh_analyzer/ui.html`: botão `#supportButton`, modal `#supportDialog`, cartões em Ajuda e Sobre |
| Configuration | `support/schema.py` (leitura estrita e validação), `support/service.py` (orquestração) |
| Cryptography | `support/crypto.py` (verificação Ed25519 com a biblioteca `cryptography`) |
| Security | `support/trust.py` (âncoras de confiança e limites), `support/errors.py` |
| Pix | `support/pix.py` (BR Code, CRC16, valores em `Decimal`, matriz do QR Code) |
| ExternalLinks | `support/urls.py` (lista fechada de destinos) e rota `/api/support/open` |
| Localization | tabela `I18N` do `ui.html` (pt, en, es) |
| Cache | `support/store.py` (gravação atômica, estado e cache) |
| Rede | `support/client.py` (HTTPS, sem redirecionamento, com limites) |
| Ferramenta administrativa | `tools/pt2vhf_support_signer.py` |
| Tests | `tests/test_support_*.py`, `scripts/test_ui_v0700.cjs` |
| Documentation | esta pasta |

O pacote `mesh_analyzer/support` não depende de rádio, banco de dados nem interface. Ele usa do
aplicativo apenas `net.ssl_context()` e `__version__`, o que permite copiá-lo para os outros
programas PT2VHF trocando esses dois pontos.

## Fluxo de validação

Nada é buscado até o usuário abrir a tela de apoio. A busca roda em segundo plano.

1. Baixa `support.json` (até 16 KiB) e `support.json.sig` (até 1 KiB).
2. Confere a assinatura Ed25519 **sobre os bytes recebidos**, antes de interpretar o JSON.
   O `key_id` precisa estar em `TRUSTED_KEYS` e fora de `REVOKED_KEY_IDS`. O algoritmo é fixo
   no código; o campo `algorithm` do arquivo só é aceito se disser `ed25519`.
3. Lê o JSON de forma estrita: UTF-8 sem BOM, sem chaves duplicadas, sem ponto flutuante,
   sem `null`, profundidade até 6, textos até 512 caracteres, sem caracteres de controle ou
   invisíveis.
4. Confere o esquema: conjunto exato de campos, tipos, datas UTC, chave Pix (com dígitos
   verificadores de CPF/CNPJ), nome e cidade do beneficiário, valores sugeridos e endereços.
5. Confere a validade (`expires_at`, e `issued_at` no máximo 4 h à frente do relógio).
6. Confere a versão: menor que a maior já aceita é recusada (rollback); igual com conteúdo
   diferente também.
7. Grava cache e estado de forma atômica e libera os meios habilitados.

Falha de rede (passos 1): usa o cache, se ele passar de novo por todos os passos e tiver até
24 h. Falha de segurança (passos 2 a 6): desabilita as contribuições, apaga o cache e mantém o
bloqueio até a próxima validação bem-sucedida.

## API local

Todas as rotas passam pelas proteções já existentes do aplicativo (endereço local e, nos
`POST`, o cabeçalho `X-PT2VHF-CSRF`).

| Rota | Função |
|---|---|
| `GET /api/support/status` | Situação e meios habilitados. Para o Pix devolve a chave, o beneficiário e a matriz do QR Code de valor livre (lista vazia se não for possível gerar). Só na janela local. |
| `POST /api/support/pix` `{"amount": "25.00"}` ou `{"amount": null}` | Gera o Pix Copia e Cola e a matriz do QR Code. `null` gera código de valor livre. **Sem uso pela tela desde a v0.7.1**, que mostra só a chave Pix devolvida por `/api/support/status`. |
| `POST /api/support/open` `{"method": "github_sponsors"}` | Abre no navegador padrão o endereço validado. O cliente informa só o nome do meio. |

## Formato dos arquivos

`support.json`: ver [`support.example.json`](support.example.json) e
[`support.schema.json`](support.schema.json). Campos desconhecidos são recusados.

`support.json.sig`:

```json
{"schema_version": 1, "key_id": "<16 dígitos hex>", "algorithm": "ed25519", "signature": "<Base64 de 64 bytes>"}
```

`key_id` são os 16 primeiros dígitos hexadecimais do SHA-256 da chave pública (32 bytes).

## Arquivos locais

Em `<pasta de dados do aplicativo>/support/`:

- `support.json` e `support.json.sig`: última configuração validada, como recebida;
- `state.json`: maior versão aceita e seu SHA-256, hora da última busca, bloqueio e contagem de
  falhas (para o intervalo entre tentativas).

## Limites e tempos (`support/trust.py`)

| Constante | Valor |
|---|---|
| Tempo limite de rede | 8 s |
| Cache | até 24 h, e nunca além de `expires_at` |
| Nova consulta com cache válido | após 1 h, ao abrir a tela |
| Intervalo entre tentativas após falha | 60 s, dobrando até 1 h |
| Validade máxima de uma configuração | 366 dias |
| Tolerância para `issued_at` no futuro | 4 h |
| Valor digitado | R$ 1,00 a R$ 10.000,00 |

## Uso em outro aplicativo PT2VHF

1. Copiar `mesh_analyzer/support/` e `tools/pt2vhf_support_signer.py`.
2. Trocar em `client.py` a origem do contexto TLS e da versão.
3. Expor as três rotas (ou chamar `SupportService` direto) e portar a interface.
4. Usar as mesmas chaves públicas em `trust.py`: a configuração publicada é uma só para todos.
