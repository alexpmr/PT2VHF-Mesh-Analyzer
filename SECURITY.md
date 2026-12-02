# Política de segurança

## Como relatar uma falha

Não abra issue pública para falhas de segurança. Use o relato privado do GitHub, em
**Security → Report a vulnerability**, no repositório
[alexpmr/PT2VHF-Mesh-Analyzer](https://github.com/alexpmr/PT2VHF-Mesh-Analyzer/security/advisories/new).

Inclua a versão do aplicativo, o sistema operacional, os passos para reproduzir e o impacto que
você enxerga. Não envie senhas, chaves privadas nem dados bancários.

Só a versão mais recente publicada em [www.pt2vhf.com/mesh](https://www.pt2vhf.com/mesh)
recebe correções.

## Contribuições financeiras (PT2VHF Support)

O aplicativo é gratuito e a contribuição é voluntária. Para a sua segurança:

- O aplicativo **nunca** pede senha de banco, token, código de autenticação ou dados de cartão.
- O aplicativo **não confirma pagamentos** nem libera nada em troca de contribuição.
- Antes de confirmar um Pix, confira no aplicativo do seu banco o nome do beneficiário.
- Os únicos endereços de contribuição do projeto são os mostrados na tela **Apoie o projeto**:
  `https://github.com/sponsors/alexpmr` e `https://buymeacoffee.com/pt2vhf`.
- Se o banco mostrar um beneficiário que você não reconhece, **não pague** e avise pelo relato
  privado acima.

A configuração das contribuições é assinada digitalmente (Ed25519) e conferida pelo aplicativo
antes de ser usada. Detalhes:

- [Arquitetura](docs/support/ARCHITECTURE.md)
- [Segurança e privacidade](docs/support/SECURITY.md)
- [Modelo de ameaças](docs/support/THREAT_MODEL.md)
- [Gestão de chaves](docs/support/KEY_MANAGEMENT.md)
- [Publicação](docs/support/DEPLOYMENT.md)
- [Resposta a incidentes](docs/support/INCIDENT_RESPONSE.md)
- [Plano de testes](docs/support/TEST_PLAN.md)

## Limitações conhecidas

- A atualização automática confere os pacotes por tamanho e SHA-256 publicados no mesmo site,
  sem assinatura digital. A correção está registrada no backlog.
- Os instaladores não são assinados (Windows) nem notarizados (macOS).
