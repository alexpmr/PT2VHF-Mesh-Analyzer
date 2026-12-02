# Acesso pela rede

Desde a v0.6.69 o Mesh Analyzer pode ser aberto no navegador de outros computadores e celulares
da mesma rede, com senha e com escolha do que cada visitante vê (#3).

## Como ligar

1. Abra **Configurações → Sistema → Acesso pela rede**, na janela do computador onde o Mesh
   Analyzer está instalado.
2. Crie a senha (10 a 128 caracteres).
3. Escolha, para cada item, **Aberto a todos**, **Com senha** ou **Desligado**.
4. Marque **Permitir acesso de outros computadores pela rede** e salve.
5. Nos outros aparelhos, abra o endereço mostrado no cartão, por exemplo `http://192.168.0.10:8790`.

No Windows, o firewall pode perguntar se o programa pode receber conexões: permita em **redes
privadas**. Em container, publique também a porta escolhida (por exemplo `-p 8790:8790`).

## O que pode ser publicado

| Item | Aberto a todos | Com senha | Padrão |
|---|---|---|---|
| Mapa e nós | sim | sim | Com senha |
| Tráfego | sim | sim | Com senha |
| Estatísticas | sim | sim | Com senha |
| Mensagens de canais | sim | sim | Desligado |
| Mensagens particulares | não | sim | Desligado |
| Enviar mensagens e consultas pelo rádio | não | sim | Desligado |

Sempre só na janela local, com ou sem senha: Configurações, Ferramentas, Automações, Mesh
Gateway, backup, firmware, atualização, alertas e a tela Apoie o projeto (que abre o navegador
deste computador).

Sem "Mapa e nós" publicado, Tráfego e Mensagens mostram os nós pelo identificador, sem o nome.

## Como funciona

- **Duas escutas.** A janela local continua em `127.0.0.1`, com acesso completo e sem senha. A
  rede entra por uma segunda escuta, em outra porta (padrão 8790), criada só quando o acesso está
  ligado e existe senha. Quem é "local" e quem é "rede" é decidido pela escuta, não pelo endereço
  informado na requisição.
- **Nega por padrão.** A escuta da rede só atende as rotas da lista `ROUTES` de
  `mesh_analyzer/webaccess.py`, cada uma ligada a um item. Rota fora da lista responde 403, mesmo
  com senha.
- **Senha.** Guardada só como hash PBKDF2-HMAC-SHA256 com sal de 16 bytes e 600 000 iterações,
  na chave `web_access` das configurações. Não é devolvida por nenhuma rota nem escrita no log.
- **Tentativas.** 5 senhas erradas bloqueiam aquele computador por 60 s; o tempo dobra a cada
  novo bloqueio, até 15 minutos. A tentativa conta antes de a senha ser verificada.
- **Sessão.** 12 horas, em cookie `HttpOnly` e `SameSite=Strict`. O servidor guarda só o SHA-256
  do identificador, em memória: reiniciar o programa, trocar a senha ou desligar o acesso encerra
  todas as sessões.
- **Envio.** Cada sessão tem o seu token; o token da janela local não chega à rede e não vale
  nela. Todo envio pela rede exige cabeçalho `Origin` igual ao endereço acessado.
- **Endereço.** A escuta da rede só aceita requisições cujo `Host` seja um endereço IP ou o nome
  deste computador (proteção contra DNS rebinding).
- **Respostas reduzidas.** O estado geral sai sem endereços das conexões nem preferências do
  dono. O texto das mensagens não aparece no Tráfego quando a conversa não está publicada. O
  detalhe de um pacote só sai para os tipos conhecidos (telemetria, posição, informações do nó,
  rota, confirmação e vizinhos); administração e tipos desconhecidos ficam de fora, porque podem
  conter chaves e senhas do rádio.
- **Entrada.** Quem ainda não pode ver nada recebe só uma página pequena de entrada, não a
  aplicação.

## Limites

- **HTTP sem criptografia.** Quem estiver na mesma rede e puder capturar o tráfego lê a senha e
  o conteúdo. Use somente em rede local de confiança. **Não exponha a porta à internet** (sem
  redirecionamento no roteador).
- Uma senha só, sem usuários nem perfis.
- O bloqueio por tentativas é por endereço IP: aparelhos atrás do mesmo roteador de outra rede
  contam como um só.
- Dentro de Mapa, Nós e Mensagens, botões de ações locais continuam visíveis para o visitante;
  ao clicar, a página avisa que a ação só existe na janela local, e o servidor recusa de qualquer
  forma.

## Testes

- `tests/test_web_access.py`: configuração, senha, sessões, bloqueio, política de rotas, filtros
  e o servidor HTTP real em modo local e em modo rede (requisições entregues por socket falso).
- `scripts/test_ui_v0669.cjs`: no Chrome, o dono configura, o visitante vê só o publicado, entra
  com a senha, sai, e o que é local responde 403.

Não coberto por teste automático: outro computador ou celular de verdade na rede, o aviso do
firewall do Windows e o uso em container.
