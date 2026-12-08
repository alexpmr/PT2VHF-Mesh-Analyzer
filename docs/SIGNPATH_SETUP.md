# Assinatura Windows pela SignPath Foundation

O programa gratuito da SignPath Foundation para projetos de código aberto assina os binários Windows. Ele usa o mesmo fluxo do PT2VHF APRS Client.

## Como o CI está preparado

No job `package-win10-win11` de `.github/workflows/windows.yml`:

1. `SIGNPATH_ENABLED` só vale `true` quando os segredos `SIGNPATH_API_TOKEN` e `SIGNPATH_ORGANIZATION_ID` existem e o evento não é um pull request.
   - Sem os segredos, o passo "Assinatura SignPath desativada" registra um aviso e o build segue sem assinatura, como antes.
2. Logo depois do PyInstaller, o `PT2VHF-Mesh-Analyzer.exe` vai para a SignPath. O CI espera a assinatura, confere `Get-AuthenticodeSignature` = `Valid` (senão falha) e troca o EXE pelo assinado.
   - Os testes do EXE, o portátil, o ZIP e o instalador usam o EXE já assinado.
3. Depois do Inno Setup, o instalador passa pelo mesmo processo. O CI copia o instalador assinado para os quatro nomes publicados e recalcula o `SHA256SUMS.txt`.
4. O job de release publica esses arquivos. O SHA-256 do catálogo do site é calculado sobre eles, portanto bate com os assinados.

Linux, macOS e container não mudam.

## Segredos e variáveis no GitHub

Ficam em Settings → Secrets and variables → Actions.

| Nome | Tipo | Valor |
|---|---|---|
| `SIGNPATH_API_TOKEN` | Segredo | Token da API do usuário CI criado na SignPath, só com permissão de enviar pedidos |
| `SIGNPATH_ORGANIZATION_ID` | Segredo | ID da organização em app.signpath.io |
| `SIGNPATH_PROJECT_SLUG` | Variável (opcional) | Padrão: `PT2VHF-Mesh-Analyzer` |
| `SIGNPATH_SIGNING_POLICY_SLUG` | Variável (opcional) | Padrão: `release-signing` |
| `SIGNPATH_EXE_ARTIFACT_CONFIGURATION_SLUG` | Variável (opcional) | Configuração de artefato do EXE. Vazia, usa a padrão do projeto |
| `SIGNPATH_SETUP_ARTIFACT_CONFIGURATION_SLUG` | Variável (opcional) | Configuração de artefato do instalador. Vazia, usa a padrão do projeto |

## Configuração em app.signpath.io (depois da aprovação)

1. Ative a autenticação em dois fatores no GitHub e na SignPath.
2. Instale o app da SignPath no GitHub, só para `alexpmr/PT2VHF-Mesh-Analyzer`.
3. Crie o projeto com o slug `PT2VHF-Mesh-Analyzer`, ligado ao repositório, e vincule o Trusted Build System "GitHub.com".
4. Crie as configurações de artefato. Cada artefato do GitHub é um ZIP com um `.exe` na raiz:
   - EXE: `<zip-file><pe-file path="PT2VHF-Mesh-Analyzer.exe"><authenticode-sign/></pe-file></zip-file>`
   - Instalador: `<zip-file><pe-file path="PT2VHF-Mesh-Analyzer-Setup-Win10-Win11-x64.exe"><authenticode-sign/></pe-file></zip-file>`
   - Defina a que tiver o slug da variável, ou deixe uma delas como padrão do projeto.
5. Crie a política `release-signing` com aprovação manual. Restrinja a origem ao repositório, ao branch `main` e a tags `v*`.
6. Crie um usuário CI, gere o token e grave o token e o ID da organização como segredos no GitHub.
7. No próximo push na `main`, aprove os dois pedidos na SignPath. O job fica esperando até 10 minutos por pedido.
   - Confira no log "EXE assinado por …" e, no Windows, Propriedades → Assinaturas Digitais do arquivo baixado.
8. Quando a primeira versão assinada sair, troque o texto de estado do aviso no site (`status` em `assets/js/mesh-site-data.js`) e em `CODE_SIGNING_POLICY.md`.

## Limites

- O desinstalador gerado pelo Inno Setup (`unins000.exe`) fica dentro do instalador e não é assinado por este fluxo.
- Confira a versão da action `signpath/github-action-submit-signing-request` (hoje `v2`) antes de ativar.
