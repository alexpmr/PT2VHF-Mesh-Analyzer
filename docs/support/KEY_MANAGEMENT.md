# PT2VHF Support — Gestão de chaves

A segurança do módulo depende de uma chave privada Ed25519 que só o mantenedor possui. Este
documento descreve como criar, guardar, usar, trocar e revogar essa chave.

**Chave de produção em uso** (criada pelo mantenedor em 2026-12-02; a parte pública está em
`TRUSTED_KEYS`, em `mesh_analyzer/support/trust.py`):

| | |
|---|---|
| `key_id` | `c166fd0e203c8a4c` |
| Impressão digital | `SHA256:c166:fd0e:203c:8a4c:23b4:4b9c:fd56:727e:4f19:ebb5:2107:027f:757e:60f0:b33f:9ebc` |

Se `TRUSTED_KEYS` ficar vazio, o módulo fica desabilitado no aplicativo. Criar ou trocar a chave
é uma decisão do mantenedor e não é feita por automação.

## Regras

A chave privada **nunca** vai para: Hostinger, GitHub (código, issues, releases, secrets de
Actions), aplicativos, arquivos versionados, logs, serviços externos, pipelines ou pastas
sincronizadas com a nuvem. A hospedagem recebe só `support.json` e `support.json.sig`.

Esta chave serve só para assinar a configuração de apoio. Assinatura de binários e de
manifestos de atualização, quando existirem, devem usar chaves diferentes.

## Onde rodar a ferramenta

Numa máquina de confiança, de preferência sem uso geral e desconectada da rede durante a
assinatura. Requisitos: Python 3.12 e `pip install cryptography`.

Windows (PowerShell), a partir da pasta do repositório:

```powershell
py -3.12 tools\pt2vhf_support_signer.py --version
```

Linux:

```bash
python3 tools/pt2vhf_support_signer.py --version
```

Os exemplos abaixo usam a forma do Linux; no Windows, troque `python3` por `py -3.12` e use
caminhos como `E:\pt2vhf\support-signing.pem`.

## Criar a chave

```bash
python3 tools/pt2vhf_support_signer.py keygen --out /media/cofre/pt2vhf/support-signing.pem
```

A ferramenta pede uma senha de pelo menos 12 caracteres, grava a chave cifrada (PKCS#8) e
mostra o `key_id`, a impressão digital e a chave pública em Base64. Ela recusa sobrescrever um
arquivo e recusa gravar dentro de um repositório Git. A chave privada não aparece na tela.

Anote o `key_id` e a impressão digital em papel ou em um gerenciador de senhas: servem para
conferir, mais tarde, que a chave embutida no aplicativo é a sua.

Para usar uma chave Ed25519 que já exista:

```bash
python3 tools/pt2vhf_support_signer.py import --in chave-antiga.pem --out /media/cofre/pt2vhf/support-signing.pem
```

Depois apague a cópia sem senha.

## Guardar

- Arquivo da chave em mídia removível cifrada (BitLocker To Go, LUKS ou VeraCrypt), guardada
  fora do computador de uso diário.
- Uma segunda cópia, também cifrada, em outro lugar físico.
- Senha em gerenciador de senhas, separada do arquivo.
- No Linux: `chmod 600` no arquivo. No Windows: acesso só para o seu usuário.
- A senha é sempre digitada; a ferramenta não a aceita por argumento nem por variável de ambiente.
- Se houver token de hardware (YubiKey, por exemplo), considere migrar: a ferramenta atual lê
  a chave de arquivo, então isso exige adaptação.

## Colocar a chave pública no aplicativo

```bash
python3 tools/pt2vhf_support_signer.py pubkey --key /media/cofre/pt2vhf/support-signing.pem
```

Copie para `TRUSTED_KEYS` em `mesh_analyzer/support/trust.py`:

```python
TRUSTED_KEYS: dict[str, str] = {
    "0123456789abcdef": "<chave pública em Base64>",   # produção, criada em AAAA-MM-DD
}
```

O teste `test_embedded_trust_anchors_are_consistent` confere que cada `key_id` corresponde à
chave. Outro teste (`test_no_production_secrets_in_the_repository`) exige exatamente as chaves
de produção em vigor: ajuste-o no mesmo commit, de propósito, ao acrescentar ou trocar uma
chave. A chave pública pode ser divulgada.

Os aplicativos só passam a aceitar a configuração depois de atualizados para a versão que traz
a chave. Para conferir uma chave pública recebida por outro meio:

```bash
python3 tools/pt2vhf_support_signer.py fingerprint --public "<Base64>"
```

## Assinar uma configuração

```bash
# Primeira vez: cria a versão 1, com tudo desabilitado e validade de 90 dias. Edite em seguida.
python3 tools/pt2vhf_support_signer.py new --out support.json
# Nas alterações seguintes: edite e depois suba a versão (+1) e renove emissão e validade (UTC).
python3 tools/pt2vhf_support_signer.py stamp support.json --days 90
# Sempre:
python3 tools/pt2vhf_support_signer.py validate support.json
python3 tools/pt2vhf_support_signer.py sign support.json --key /media/cofre/pt2vhf/support-signing.pem --previous publicado/support.json
python3 tools/pt2vhf_support_signer.py verify support.json support.json.sig
```

`sign` mostra o resumo (chave Pix, beneficiário, links e o que mudou em relação ao arquivo
publicado) e pede a palavra `ASSINAR`. Com `--previous`, recusa versão igual ou menor que a
publicada. O arquivo é assinado exatamente como foi conferido. **Depois de assinar, não edite
nem reformate o `support.json`**: qualquer byte diferente invalida a assinatura.

Guarde cada par assinado numa pasta datada, offline. É o seu histórico de versões.

## Rotação programada

Sugestão: a cada dois anos, ou quando mudar a máquina de assinatura.

1. Crie a chave nova (`keygen`).
2. Publique uma versão do aplicativo com **as duas** chaves em `TRUSTED_KEYS`.
3. Continue assinando com a chave antiga até a maioria dos usuários ter atualizado.
4. Passe a assinar com a chave nova. Versões antigas do aplicativo, que só conhecem a chave
   antiga, mostram as contribuições como indisponíveis; nada mais é afetado.
5. Numa versão seguinte, retire a chave antiga de `TRUSTED_KEYS` e inclua o `key_id` dela em
   `REVOKED_KEY_IDS`.
6. Destrua as cópias da chave antiga.

## Perda da chave privada

Sem a chave não é possível assinar. A configuração publicada continua valendo até `expires_at`;
depois disso as contribuições ficam indisponíveis nos aplicativos.

1. Crie uma chave nova.
2. Publique uma versão do aplicativo que confie na chave nova e revogue a perdida.
3. Assine e publique a configuração com a chave nova, com `config_version` maior.

## Suspeita de comprometimento e revogação emergencial

Ver [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md). Em resumo: a revogação é feita por uma nova
versão do aplicativo, porque uma revogação assinada pela própria chave comprometida não teria
valor. A configuração comum de pagamento não consegue alterar as chaves confiáveis.

## Recuperação de confiança

A raiz de confiança deste módulo é o próprio aplicativo distribuído. Hoje a atualização
automática confere os pacotes por SHA-256 publicado no mesmo site, sem assinatura. Enquanto
isso não mudar, um atacante com controle do site consegue distribuir um aplicativo com outras
chaves. Depois de um incidente desse tipo, a confiança só volta com instalação manual a partir
de uma fonte conferida. A correção (manifesto de atualização assinado por uma chave separada)
está registrada no backlog.
