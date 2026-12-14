# Protocolo dispositivo ↔ ponte

Versão do protocolo: **1** (Fase 2, só texto). Aprovado a 2026-12-11. Clarificado a 2026-12-14 com o comportamento implementado na Fase 2, sem mudança de versão.

Contrato entre `firmware/` e `ponte/`; só o `arquiteto` o altera e qualquer mudança é registada em `docs/DECISOES.md`.

Requisitos cobertos: RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02.

## 1. Descoberta da ponte (RF-CFG-01, RF-CFG-02)

| Item | Valor |
| --- | --- |
| Nome mDNS | `ponte.local` (registo A, IPv4) |
| Serviço mDNS anunciado | `_ponte-voz._tcp.local.`, instância `Ponte de voz`, servidor `ponte.local.`, porta 8765, TXT `versao=1`, `caminho=/ws` |
| Porta por omissão | 8765 (TCP) |

- A ponte anuncia o serviço e o nome `ponte.local` na rede local. O registo SRV serve para diagnóstico (`avahi-browse -rt _ponte-voz._tcp`) e para uso futuro; na v1 o dispositivo só resolve o nome.
- Em **cada** tentativa de ligação, o dispositivo:
  1. resolve `ponte.local` por mDNS, com 2 s de tempo limite;
  2. se falhar, usa o `host` guardado na NVS (IP ou nome);
  3. se também não houver `host` na NVS, a tentativa falha (secção 6).
- O dispositivo não guarda em cache, entre tentativas, o IP obtido por mDNS. Se o IP da ponte mudar, a tentativa seguinte apanha o novo.
- A porta vem da NVS (`porta`); sem valor, usa 8765.
- Para poder consultar o mDNS, a placa inicia o seu próprio responder mDNS (`MDNS.begin`). Por isso também se anuncia na rede como `<dispositivo>.local` (p. ex. `m5s3-a1b2c3.local`, o mesmo nome do campo `dispositivo` do `ola`).
- A ponte anuncia em `ponte.local` só os IPv4 das interfaces físicas, lidos uma vez no arranque. Ignora loopback, link-local e as interfaces virtuais cujo nome começa por `docker`, `br-`, `veth`, `virbr`, `cni`, `flannel`, `tun` ou `tap`. Se `escuta` for um IPv4 concreto, anuncia só esse. Se o IP do computador mudar, o anúncio fica errado até a ponte ser reiniciada; recomenda-se uma reserva DHCP no router para o computador da ponte.

### Configuração no dispositivo (NVS, namespace `ponte`)

| Chave | Tipo | Conteúdo |
| --- | --- | --- |
| `host` | string (máx. 63) | Endereço alternativo da ponte (RF-CFG-02) |
| `porta` | u16 | Porta do WebSocket (omissão 8765) |
| `token` | string (32 a 64) | Token de acesso (RF-CFG-04) |

Na Fase 2 ainda não há o portal de RF-CFG-03, por isso a fonte destes valores é `include/secrets.h` (`PONTE_HOST`, `PONTE_PORTA`, `PONTE_TOKEN`), que o git ignora (RF-CFG-08). Em cada arranque, o firmware compara os três valores de `secrets.h` com os da NVS. Copia para a NVS os que forem diferentes. Depois disso, a ligação lê sempre da NVS. Para mudar o token ou o endereço, edita-se `secrets.h` e volta-se a gravar o firmware.

## 2. Ligação

- URL: `ws://<endereço>:<porta>/ws`.
  - A comparação do caminho é exata e ignora a query string: `/ws?x=1` é aceite.
  - Outros caminhos recebem HTTP 404, incluindo `/ws/` e `/WS`.
- Sem TLS na v1: uso só na rede de casa (ver `docs/DECISOES.md`).
- A compressão `permessage-deflate` está desligada; a ponte não a negoceia.
- Mensagens de controlo: frames de **texto** com um objeto JSON em UTF-8.
- Frames **binários**: reservados para o áudio da Fase 3 (PCM 16 kHz, mono, 16 bits little-endian, RF-DIS-03).
  - Na versão 1 do protocolo, depois da autenticação, a ponte responde a um frame binário com `erro` de código `binario_nao_suportado` e mantém a ligação.
  - Antes da autenticação, um frame binário fecha com 4003 (secção 7).
  - O dispositivo ignora frames binários recebidos.
- Tamanho máximo de um frame: 4096 bytes. Na versão 1 este limite aplica-se a frames de texto **e** binários; acima dele, a ponte fecha com 1009. O tamanho dos blocos de áudio e o limite dos frames binários serão decididos antes da Fase 3.
- Ligações simultâneas na ponte: no máximo 4 (configurável). Acima disso, a ponte responde HTTP 503 antes do upgrade. Contam todas as ligações admitidas, desde o pedido HTTP até o TCP fechar, incluindo as que ainda não enviaram `ola` (questão em aberto em `docs/DECISOES.md`).

## 3. Restrição à rede local (RF-CFG-05)

- Antes do upgrade, a ponte verifica o IP de origem da ligação TCP contra `redes_permitidas` da configuração.
- Normaliza os endereços IPv4 mapeados em IPv6 (`::ffff:a.b.c.d`) para IPv4 antes da verificação.
- Se a origem não estiver permitida, responde **HTTP 403** e regista a recusa no log (IP e hora).
- Ignora cabeçalhos como `X-Forwarded-For`.
- Omissão no código: `127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `::1/128`, `fe80::/10`, `fc00::/7`.
- `ponte.toml.example`: `192.168.1.0/24`, `127.0.0.0/8`, `::1/128` (a sub-rede de casa).

## 4. Autenticação (RF-CFG-04, RF-CFG-08)

- A primeira mensagem do dispositivo, logo após o upgrade, tem de ser `ola` com o token. Tem de chegar em **5 s**.
- A ponte compara o token em tempo constante com `PONTE_TOKEN` (do `.env`). Há um único token, partilhado por todos os dispositivos. O token nunca aparece no log.
- Ordem de validação do primeiro frame (a primeira falha decide o fecho):
  1. frame de texto, com JSON que seja um objeto;
  2. `tipo` igual a `ola`;
  3. `token`: tem de ser texto não vazio e coincidir com `PONTE_TOKEN`. Em falta, não-texto ou errado: 4001;
  4. `versao`: tem de ser inteiro. Não inteiro: 4003 com `campo_invalido`. Inteiro não suportado: 4002;
  5. `dispositivo` e `firmware`: em formato inválido, 4003 com `campo_invalido`.

  O token é verificado antes da versão, para não dar informação a quem não o tem: token errado com `versao` 2 dá 4001.
- Com o token válido e uma versão suportada, a ponte responde `bem_vindo`. Só a partir daí aceita outras mensagens.
- Se a autenticação falhar, a ponte envia `erro` e fecha com o código da secção 7.
- A ponte recusa arrancar se `PONTE_TOKEN` faltar ou não tiver entre 32 e 64 caracteres, o mesmo intervalo que o firmware guarda na NVS.
- O campo `firmware` do `ola` é texto livre e opcional, sem formato definido. A ponte só o escreve no log, truncado a 32 caracteres e escapado (sem quebras de linha nem caracteres de controlo).
- Gera-se o token com `openssl rand -hex 32` (64 caracteres hexadecimais).
- Uma nova ligação autenticada com o mesmo `dispositivo` fecha a anterior com 4005.

## 5. Mensagens JSON (versão 1)

Regras gerais:

- Todos os objetos têm `tipo` (string).
- Campos desconhecidos são ignorados.
- Depois da autenticação, um `tipo` desconhecido recebe `erro` com `tipo_desconhecido` e a ligação mantém-se.
- Um `ola` repetido depois da autenticação recebe `erro` com `campo_invalido` e a ligação mantém-se.
- `id` (inteiro de 0 a 2^31-1) é opcional; quando existe, a resposta repete-o.

### Dispositivo → ponte

| tipo | Campos | Descrição |
| --- | --- | --- |
| `ola` | `versao` (int, =1), `token` (string), `dispositivo` (string `[a-z0-9-]{1,32}`, p. ex. `m5s3-a1b2c3` com os 3 últimos bytes do MAC), `firmware` (string livre, opcional; ver secção 4) | Primeira mensagem, obrigatória |
| `ping` | `id` (opcional) | Mantém a ligação viva (secção 6) |
| `eco` | `texto` (string UTF-8, 1 a 256 bytes), `id` (opcional) | Teste de ida e volta da Fase 2 |

### Ponte → dispositivo

| tipo | Campos | Descrição |
| --- | --- | --- |
| `bem_vindo` | `versao` (int), `ponte` (string, versão do software, opcional) | Autenticação aceite |
| `pong` | `id` (se veio no `ping`) | Resposta ao `ping` |
| `eco` | `texto` (o mesmo), `id` (se veio) | Resposta ao `eco` |
| `erro` | `codigo` (string), `mensagem` (string para o log, opcional), `id` (se o erro se referir a uma mensagem com `id`) | Erro; só fecha a ligação nos casos da secção 7 |

Códigos de `erro`: `json_invalido`, `tipo_desconhecido`, `campo_invalido`, `binario_nao_suportado`, `nao_autenticado`, `token_invalido`, `versao_incompativel`.

Exemplos:

```json
{"tipo":"ola","versao":1,"token":"<64 hex>","dispositivo":"m5s3-a1b2c3","firmware":"0.2.0"}
{"tipo":"bem_vindo","versao":1,"ponte":"0.2.0"}
{"tipo":"eco","texto":"teste 1","id":7}
{"tipo":"erro","codigo":"token_invalido"}
```

**Versões:** acrescentar campos opcionais ou tipos novos não muda `versao`. Remover algo ou mudar o seu significado muda `versao`. A ponte recusa versões não suportadas com 4002.

## 6. Manter a ligação e religar (RF-ERR-02)

O keepalive é feito ao nível da aplicação, em JSON. Os pings de controlo do WebSocket não fazem parte do contrato.

| Parâmetro | Valor |
| --- | --- |
| Dispositivo envia `ping` | a cada 15 s, com a ligação autenticada |
| Dispositivo dá a ligação como morta | sem `pong` 10 s após o `ping`: fecha (1000) e trata como falha |
| Ponte fecha por inatividade | 45 s sem nenhuma mensagem do dispositivo: 4006 |
| Tempo limite de uma tentativa | 10 s, do início da ligação TCP até `bem_vindo` |
| Esperas entre tentativas | 1 s, 2 s, 4 s, 8 s, 16 s, 30 s, 30 s… (dobra, máximo 30 s) |
| Reposição da espera | volta a 1 s ao receber `bem_vindo` |
| Depois de 4001 ou 4002 | espera logo 30 s |

Estados no ecrã (linha da ponte; sem acentos, porque os tipos de letra só têm ASCII):

| Situação | Texto |
| --- | --- |
| Sem Wi-Fi | Linha da ponte vazia. A linha do Wi-Fi mostra "Sem rede" (RF-ERR-01) e a máquina da ponte fica parada |
| Primeira tentativa depois de haver Wi-Fi | `Ponte: a ligar` |
| Qualquer outra falha, queda ou espera entre tentativas | `Ponte indisponivel` |
| Fecho 4001 | `Ponte: token invalido` |
| Fecho 4002 | `Ponte: versao incompat.` |
| `bem_vindo` recebido | `Ponte: ligada` |

Sequência normal:

```
Dispositivo                            Ponte
  | mDNS ponte.local? --------------->  |   (ou host da NVS)
  | TCP + upgrade GET /ws ----------->  |   verifica IP (403 se fora da rede)
  | {"tipo":"ola",...} -------------->  |   verifica token e versão (até 5 s)
  | <-------------- {"tipo":"bem_vindo"} |
  | {"tipo":"eco","texto":"ola"} ---->  |
  | <------------- {"tipo":"eco",...}   |
  | {"tipo":"ping"} (cada 15 s) ----->  |
  | <------------------- {"tipo":"pong"} |
```

**Eco de teste na Fase 2** (temporário, até às Fases 3 e 4):

- Logo após cada `bem_vindo`, o dispositivo envia automaticamente `{"tipo":"eco","texto":"ola"}`.
- Cada toque curto no botão secundário envia um eco numerado (`"teste 1"`, `"teste 2"`, …). O número serve também de `id`.
- O ecrã mostra o texto do último eco recebido.

## 7. Fecho da ligação

| Código | Quem | Significado | Reação do dispositivo |
| --- | --- | --- | --- |
| 1000 | ambos | Fecho normal | Indisponível, espera crescente |
| 1001 | ponte | Ponte a encerrar | Indisponível, espera crescente |
| 1009 | ponte | Frame demasiado grande | Indisponível, espera crescente |
| 4001 | ponte | Token em falta ou inválido | `Ponte: token invalido`, espera 30 s |
| 4002 | ponte | Versão do protocolo não suportada | `Ponte: versao incompat.`, espera 30 s |
| 4003 | ponte | A primeira mensagem não é um `ola` válido | Indisponível, espera crescente |
| 4004 | ponte | O `ola` não chegou em 5 s | Indisponível, espera crescente |
| 4005 | ponte | Substituída por nova ligação do mesmo dispositivo | Indisponível, espera crescente |
| 4006 | ponte | Inatividade (45 s) | Indisponível, espera crescente |
| 1011 | ponte | Erro interno da ponte (exceção inesperada). A ponte regista só o tipo da exceção e o IP, nunca o conteúdo dos frames | Indisponível, espera crescente |
| HTTP 403 / 404 / 503 | ponte | Fora da rede local / caminho errado / demasiadas ligações (antes do upgrade) | Indisponível, espera crescente |

Antes de fechar com 4001 a 4004, a ponte **tem de** enviar `erro` com o código correspondente:

| Fecho | `codigo` do `erro` | Quando |
| --- | --- | --- |
| 4001 | `token_invalido` | Token em falta, não-texto ou errado |
| 4002 | `versao_incompativel` | `versao` inteira mas não suportada |
| 4003 | `nao_autenticado` | A primeira mensagem não é `ola` |
| 4003 | `json_invalido` | O primeiro frame não é JSON ou não é um objeto |
| 4003 | `binario_nao_suportado` | O primeiro frame é binário |
| 4003 | `campo_invalido` | `ola` com campos inválidos (incluindo `versao` não inteira, `dispositivo` ou `firmware` inválidos) |
| 4004 | `nao_autenticado` | O `ola` não chegou em 5 s |

**Nota para o dispositivo:** a biblioteca WebSocket da placa não expõe o código de fecho recebido. Por isso o dispositivo deduz o fecho a partir do `erro` recebido antes de `bem_vindo`: `token_invalido` dá 4001 e `versao_incompativel` dá 4002. Qualquer outro fecho é tratado como "indisponível". É por esta razão que o envio do `erro` antes de 4001 a 4004 é obrigatório para a ponte.

## 8. Fora desta versão

Áudio e pedidos (Fase 3), sessões e confirmações (Fases 4 a 6) acrescentarão tipos novos a este documento.
