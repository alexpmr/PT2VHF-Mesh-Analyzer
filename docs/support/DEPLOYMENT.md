# PT2VHF Support — Publicação

A publicação é manual e feita pelo mantenedor. Nenhuma automação deste repositório envia
arquivos para a hospedagem, e nenhuma credencial da Hostinger deve ser colocada no GitHub.

## Situação atual

| Item | Estado |
|---|---|
| Código do módulo no aplicativo | Implementado |
| Chave de assinatura de produção | Criada pelo mantenedor em 2026-12-02 (`key_id` `c166fd0e203c8a4c`) |
| Chave pública em `trust.TRUSTED_KEYS` | Embutida; chega aos usuários com a versão 0.7.0, **ainda não publicada** |
| Pasta `api/` no site | Publicada em 2026-12-02 (`.htaccess` e `.gitattributes`); sem `support.json` |
| `support.json` e `.sig` no site | **Não publicados** (os dois endereços respondem 404) |
| Chave Pix e nome do beneficiário | **A definir pelo mantenedor** |
| Buy Me a Coffee | Endereço confirmado: `https://buymeacoffee.com/pt2vhf` |
| GitHub Sponsors | `https://github.com/sponsors/alexpmr` |

Até os passos abaixo serem concluídos, o botão **Apoie o projeto** abre a tela com a mensagem
"Contribuições temporariamente indisponíveis. As demais funcionalidades permanecem operacionais."

## Ativação (uma vez)

A ordem importa: o aplicativo precisa conhecer a chave antes de existir algo assinado por ela.

1. **Criar a chave** numa máquina de confiança: [KEY_MANAGEMENT.md](KEY_MANAGEMENT.md).
2. **Embutir a chave pública** em `mesh_analyzer/support/trust.py` e publicar uma versão do
   aplicativo. Fazer o mesmo nos outros programas PT2VHF que adotarem o módulo.
3. **Preparar o `support.json`** (`new`, editar, `validate`). Habilite só os meios com dados
   reais e conferidos. Exemplo de preenchimento em [`support.example.json`](support.example.json).
4. **Assinar** (`sign`) e conferir (`verify`).
5. **Publicar** os dois arquivos, como descrito abaixo.
6. **Conferir no aplicativo**: abrir a tela, gerar um Pix, ler o QR Code no aplicativo do
   banco e verificar o nome do beneficiário **sem concluir o pagamento** (ou concluir com um
   valor mínimo, por decisão sua).

## Arquivos e endereços

| Arquivo | Endereço | Pasta na Hostinger |
|---|---|---|
| `support.json` | `https://www.pt2vhf.com/api/support.json` | `public_html/api/` |
| `support.json.sig` | `https://www.pt2vhf.com/api/support.json.sig` | `public_html/api/` |

Os endereços são fixos no aplicativo. Eles precisam responder com **200 direto**: o aplicativo
recusa qualquer redirecionamento, inclusive de `pt2vhf.com` para `www.pt2vhf.com` ou para uma
barra final.

## Como publicar uma versão

O site é publicado pela integração Git da Hostinger: o repositório `PT2VHF-Site` inteiro vai
para `public_html` a cada push na `main`. Por isso os dois arquivos entram pela pasta `api/`
daquele repositório, **no mesmo commit**. O passo a passo completo está em
`docs/support-api.md` do repositório do site. Em resumo:

1. Copie `support.json` e `support.json.sig` para a pasta `api/` do repositório do site.
2. Confira a assinatura a partir do que o Git guardou, e não do arquivo de origem:

   ```bash
   git add api/support.json api/support.json.sig
   git show :api/support.json > conferir.json
   git show :api/support.json.sig > conferir.sig
   python3 tools/pt2vhf_support_signer.py verify conferir.json conferir.sig
   ```

3. Faça um único commit com os dois arquivos e envie para a `main` do site.
4. Baixe os dois arquivos dos endereços públicos e repita o `verify`.

O `api/.gitattributes` do site (`* -text`) impede o Git de converter o fim de linha. Sem ele,
um `support.json` salvo no Windows seria alterado ao entrar no repositório e a assinatura
deixaria de valer no servidor. Não abra nem salve o `support.json` depois de assinado, nem
pelo painel da Hostinger nem pelo editor do GitHub: um byte diferente invalida a assinatura.

Se os dois arquivos ficarem desencontrados por algum tempo, um aplicativo que consulte o site
vê um par que não combina, recusa e mostra as contribuições como indisponíveis até a próxima
tentativa (em torno de um minuto).

## Recomendações para a Hostinger

Conta:

- Senha única e autenticação em dois fatores no painel.
- Preferir SFTP/SSH com chave; desativar FTP simples se não for usado.
- Não reutilizar a senha da hospedagem em outros serviços.
- Rever periodicamente usuários, chaves SSH e acessos registrados.
- Manter o WordPress ou outros sistemas da conta atualizados: uma falha neles dá acesso de
  escrita à mesma pasta.

Servidor (`api/.htaccess` no repositório do site), **ainda não validado no ambiente real**:

```apache
Options -Indexes
<FilesMatch "^support\.json(\.sig)?$">
  ForceType "application/json; charset=utf-8"
  Header set Content-Type "application/json; charset=utf-8"
  Header set Cache-Control "no-cache"
  Header set X-Content-Type-Options "nosniff"
</FilesMatch>
```

- HTTPS com certificado válido e renovação automática; TLS 1.2 ou superior.
- Sem regras de redirecionamento para esses dois arquivos.
- O site fica atrás da CDN da Hostinger. O `no-cache` (o mesmo do `updates.json`) faz a CDN e
  os clientes revalidarem a cada consulta: os dois arquivos precisam combinar, e em um
  incidente a configuração de emergência precisa chegar na hora.
- Não é necessário CORS: o aplicativo baixa os arquivos pelo backend, não pela página.

Nada disso substitui a assinatura. Mesmo com a hospedagem comprometida, uma configuração sem
assinatura válida é recusada; as recomendações reduzem a chance de indisponibilidade e de
adulteração do restante do site.

## Alterar a chave Pix ou os links

1. Edite o `support.json` de trabalho.
2. `stamp` (sobe a versão e renova a validade), `validate`, `sign --previous <arquivo publicado>`.
3. Confira no resumo o que mudou. A ferramenta destaca troca de chave Pix e de beneficiário.
4. Publique como acima.

O endereço do Buy Me a Coffee e o do GitHub Sponsors são fixos no aplicativo. Mudá-los exige
alterar `trust.py` e publicar uma nova versão; só a configuração não basta.

Os aplicativos buscam a configuração quando o usuário abre a tela de apoio e, com cache
válido, de novo depois de 1 hora. Um aparelho sem rede pode continuar usando a configuração
anterior por até 24 horas. A mudança não é instantânea.

## Renovar a validade

Uma configuração vale até `expires_at` (padrão da ferramenta: 90 dias; máximo aceito: 366).
Depois disso os aplicativos mostram as contribuições como indisponíveis. Agende a renovação
(`stamp`, `sign`, publicar) com folga, por exemplo a cada 60 dias.

## Desabilitar tudo

Publique uma configuração assinada, com versão maior e `"enabled": false`. Ver
[INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md). Apagar os arquivos do site também interrompe as
contribuições em até 24 horas, mas não protege contra a republicação de um par antigo.

## Configuração dos aplicativos

Não há nada para o usuário configurar. Não existe opção para desligar a verificação da
assinatura nem para apontar o aplicativo para outro endereço.
