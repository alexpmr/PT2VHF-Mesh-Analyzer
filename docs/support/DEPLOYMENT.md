# PT2VHF Support — Publicação

A publicação é manual e feita pelo mantenedor. Nenhuma automação deste repositório envia
arquivos para a hospedagem, e nenhuma credencial da Hostinger deve ser colocada no GitHub.

## Situação atual

| Item | Estado |
|---|---|
| Código do módulo no aplicativo | Implementado |
| Chave de assinatura de produção | **Não criada** |
| Chave pública em `trust.TRUSTED_KEYS` | **Vazio**: o módulo fica desabilitado e não acessa a rede |
| `support.json` e `.sig` no site | **Não publicados** |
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

1. Envie os dois arquivos para uma pasta de preparo (por exemplo `public_html/api/novo/`).
2. Baixe-os de volta e confira, na sua máquina:

   ```bash
   curl -fsS -o baixado.json https://www.pt2vhf.com/api/novo/support.json
   curl -fsS -o baixado.sig  https://www.pt2vhf.com/api/novo/support.json.sig
   python3 tools/pt2vhf_support_signer.py verify baixado.json baixado.sig
   ```

   Isso detecta transferência em modo texto, conversão de fim de linha ou arquivo truncado.
3. Mova os dois para `public_html/api/`, um logo depois do outro.
4. Repita a conferência nos endereços definitivos e apague a pasta de preparo.

Entre a troca do primeiro e do segundo arquivo, um aplicativo que consulte o site vê um par
que não combina, recusa e mostra as contribuições como indisponíveis até a próxima tentativa
(em torno de um minuto). Por isso a troca deve ser rápida.

Envie em **modo binário** (SFTP ou o gerenciador de arquivos). Não abra nem salve o
`support.json` em editores do painel: um byte diferente invalida a assinatura.

## Recomendações para a Hostinger

Conta:

- Senha única e autenticação em dois fatores no painel.
- Preferir SFTP/SSH com chave; desativar FTP simples se não for usado.
- Não reutilizar a senha da hospedagem em outros serviços.
- Rever periodicamente usuários, chaves SSH e acessos registrados.
- Manter o WordPress ou outros sistemas da conta atualizados: uma falha neles dá acesso de
  escrita à mesma pasta.

Servidor (`public_html/api/.htaccess`), como sugestão a validar no ambiente real:

```apache
Options -Indexes
<FilesMatch "^support\.json(\.sig)?$">
  Header set Cache-Control "public, max-age=300"
  Header set X-Content-Type-Options "nosniff"
  ForceType application/json
</FilesMatch>
```

- HTTPS com certificado válido e renovação automática; TLS 1.2 ou superior.
- Sem regras de redirecionamento para esses dois arquivos.
- Se houver CDN ou cache na frente, mantenha o tempo de cache curto (5 minutos): em um
  incidente, a configuração de emergência precisa chegar rápido.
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
