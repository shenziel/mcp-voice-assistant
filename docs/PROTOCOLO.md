# Protocolo dispositivo ↔ ponte

Versão do protocolo: **2** (Fase 3, áudio e transcrição), aprovada a 2026-12-14. A versão 1 (Fase 2, só texto) foi aprovada a 2026-12-11 e clarificada a 2026-12-14. A 2026-12-14, as regras 7 e 8 de §8.3 passaram a filtrar silêncio por energia e a tratar línguas fora de `pt`/`en` com uma segunda transcrição forçada em `pt` (inicialmente davam `erro nao_percebi`), sem mudar a versão (só afeta a ponte). Ainda a 2026-12-14, depois dos testes na placa, a regra 7 passou a contar blocos de 100 ms com fala em vez de usar o RMS médio, também sem mudar a versão.

Contrato entre `firmware/` e `ponte/`; só o `arquiteto` o altera e qualquer mudança é registada em `docs/DECISOES.md`.

Requisitos cobertos: RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-05, RF-CFG-08, RF-ERR-02. A partir da versão 2, também RF-DIS-01, RF-DIS-02, RF-DIS-03, RF-DIS-04, RF-DIS-05, RF-DIS-07, RF-PON-02, RF-PON-03, RF-PON-04, RF-PON-05, RF-PON-10 e RF-ERR-03.

## 1. Descoberta da ponte (RF-CFG-01, RF-CFG-02)

| Item | Valor |
| --- | --- |
| Nome mDNS | `ponte.local` (registo A, IPv4) |
| Serviço mDNS anunciado | `_ponte-voz._tcp.local.`, instância `Ponte de voz`, servidor `ponte.local.`, porta 8765, TXT `versao=2`, `caminho=/ws` |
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
- Frames **binários**: blocos de áudio de um pedido (secção 8).
  - Antes da autenticação, um frame binário fecha com 4003 (secção 7).
  - Depois da autenticação, um frame binário fora de um pedido em gravação é descartado sem resposta. A ponte regista-o no log uma vez por sequência.
  - O dispositivo ignora frames binários recebidos (o áudio da resposta chega na Fase 5).
- Tamanho máximo de um frame: 4096 bytes, para texto e binário. Acima disso, a ponte fecha com 1009.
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

## 5. Mensagens JSON (versão 2)

Regras gerais:

- Todos os objetos têm `tipo` (string).
- Campos desconhecidos são ignorados.
- Depois da autenticação, um `tipo` desconhecido recebe `erro` com `tipo_desconhecido` e a ligação mantém-se.
- Um `ola` repetido depois da autenticação recebe `erro` com `campo_invalido` e a ligação mantém-se.
- `id` (inteiro de 0 a 2^31-1) é opcional; quando existe, a resposta repete-o.
- `pedido` (inteiro de 1 a 2^31-1) identifica um pedido de áudio (secção 8).

### Dispositivo → ponte

| tipo | Campos | Descrição |
| --- | --- | --- |
| `ola` | `versao` (int, =2), `token` (string), `dispositivo` (string `[a-z0-9-]{1,32}`, p. ex. `m5s3-a1b2c3` com os 3 últimos bytes do MAC), `firmware` (string livre, opcional; ver secção 4) | Primeira mensagem, obrigatória |
| `ping` | `id` (opcional) | Mantém a ligação viva (secção 6) |
| `eco` | `texto` (string UTF-8, 1 a 256 bytes), `id` (opcional) | Diagnóstico de ida e volta (secção 6) |
| `audio_inicio` | `pedido` (int), `formato` (`"pcm_s16le"`), `taxa` (16000), `canais` (1) | Começa um pedido; os frames binários seguintes são o seu áudio |
| `audio_fim` | `pedido`, `motivo` (`"largado"` ou `"maximo"`, opcional, só para o log) | Fim da gravação; a ponte transcreve (RF-DIS-02, RF-DIS-04) |
| `audio_cancelar` | `pedido` | Descarta o pedido; a ponte não responde |

### Ponte → dispositivo

| tipo | Campos | Descrição |
| --- | --- | --- |
| `bem_vindo` | `versao` (int, =2), `ponte` (string, versão do software, opcional) | Autenticação aceite |
| `pong` | `id` (se veio no `ping`) | Resposta ao `ping` |
| `eco` | `texto` (o mesmo), `id` (se veio) | Resposta ao `eco` |
| `estado` | `pedido`, `estado` (`"a_transcrever"`) | O áudio foi aceite e a transcrição começou |
| `transcricao` | `pedido`, `texto` (string UTF-8 não vazia, máx. 1024 bytes), `lingua` (`"pt"` ou `"en"`) | Texto transcrito (RF-PON-03, RF-PON-04, RF-DIS-07) |
| `erro` | `codigo` (string), `mensagem` (string para o log, opcional), `id` (se o erro se referir a uma mensagem com `id`), `pedido` (se o erro se referir a um pedido) | Erro; só fecha a ligação nos casos da secção 7 |

Códigos de `erro`:

- da ligação: `json_invalido`, `tipo_desconhecido`, `campo_invalido`, `binario_nao_suportado`, `nao_autenticado`, `token_invalido`, `versao_incompativel`;
- de um pedido, com o campo `pedido`: `ocupado`, `nao_percebi`, `audio_curto`, `audio_longo`, `audio_invalido`, `pedido_invalido`, `tempo_esgotado`, `stt_falhou`.

Exemplos:

```json
{"tipo":"ola","versao":2,"token":"<64 hex>","dispositivo":"m5s3-a1b2c3","firmware":"0.3.0"}
{"tipo":"bem_vindo","versao":2,"ponte":"0.3.0"}
{"tipo":"eco","texto":"teste 1","id":7}
{"tipo":"erro","codigo":"token_invalido"}
{"tipo":"audio_inicio","pedido":12,"formato":"pcm_s16le","taxa":16000,"canais":1}
{"tipo":"audio_fim","pedido":12,"motivo":"largado"}
{"tipo":"estado","pedido":12,"estado":"a_transcrever"}
{"tipo":"transcricao","pedido":12,"texto":"Que horas são?","lingua":"pt"}
{"tipo":"erro","pedido":12,"codigo":"nao_percebi"}
```

**Versões:** acrescentar campos opcionais ou tipos novos não muda `versao`. Remover algo ou mudar o seu significado muda `versao`. A ponte recusa versões não suportadas com 4002.

- A versão 2 mudou o significado dos frames binários depois da autenticação (antes davam `erro binario_nao_suportado`; agora são áudio).
- A ponte aceita só a versão 2, por isso uma placa ou ponte desatualizada vê-se logo no `ola` (`Ponte: versao incompat.`).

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

**Eco:** a mensagem `eco` continua no protocolo como diagnóstico (testes e clientes de depuração). Desde a Fase 3, o firmware não envia ecos: nem o automático depois de `bem_vindo`, nem o do toque curto no botão secundário. Esse toque fica livre até à Fase 4.

**Keepalive durante um pedido:**

- Continua durante a gravação e a transcrição.
- Os blocos de áudio contam como mensagens para a inatividade (4006).
- A ponte responde a `ping` mesmo enquanto transcreve.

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

## 8. Pedidos de áudio (RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-PON-02 a RF-PON-05, RF-ERR-03)

### 8.1 Formato do áudio

- PCM com sinal, 16 bits little-endian, 16 000 Hz, mono, sem cabeçalho (RF-DIS-03).
- Cada frame binário tem de 2 a 4096 bytes, em número par. O dispositivo envia blocos de 100 ms (3200 bytes); o último pode ser mais curto.
- Não há número de sequência. A ordem é a do TCP, e os blocos pertencem ao único pedido em gravação nessa ligação.

### 8.2 Sequência

```
Dispositivo                                      Ponte
  | botão principal carregado (grava localmente)    |
  | ... 0,5 s de áudio acumulado ...                |
  | {"tipo":"audio_inicio","pedido":N,...} ------->  |
  | [binário: os 0,5 s já gravados, em blocos] --->  |
  | [binário: bloco de 100 ms] ... --------------->  |  junta os blocos (RF-PON-02)
  | botão largado (ou 30 s)                         |
  | {"tipo":"audio_fim","pedido":N} ------------->  |
  | <--------- {"tipo":"estado","pedido":N,"estado":"a_transcrever"}
  |                                                 |  WAV temporário, STT
  | <--------- {"tipo":"transcricao","pedido":N,...} |  (ou erro nao_percebi)
```

### 8.3 Regras

1. **Duração mínima (RF-DIS-05):** o dispositivo guarda localmente os primeiros 0,5 s.
   - Só envia `audio_inicio` quando os atinge.
   - Se o botão for largado antes, descarta o áudio, não envia nada à ponte e volta ao ecrã anterior, sem mensagem.
   - A ponte também verifica: um `audio_fim` com menos de 0,5 s de áudio (16 000 bytes) recebe `erro audio_curto`.
2. **Duração máxima (RF-DIS-04):** o dispositivo para de gravar aos 30 s (960 000 bytes) e envia `audio_fim` com `motivo: "maximo"`. Ignora o resto da pressão até o botão ser largado.
   - A ponte aceita até 30,5 s (976 000 bytes).
   - Acima disso, descarta o pedido, responde `erro audio_longo` e ignora os binários seguintes e o `audio_fim` desse pedido.
3. **Um pedido de cada vez por ligação.** Um pedido está ativo desde `audio_inicio` até à sua mensagem terminal ou a `audio_cancelar`.
   - Um `audio_inicio` com outro pedido ativo recebe `erro ocupado` com o `pedido` novo; o ativo continua.
   - O dispositivo nunca começa um pedido sem ter recebido a mensagem terminal do anterior.
4. **`pedido`:** escolhido pelo dispositivo; começa em 1 e soma 1 em cada pedido, voltando a 1 depois de 2^31-1. Um `audio_fim` ou `audio_cancelar` cujo `pedido` não é o ativo recebe `erro pedido_invalido` e não tem efeito.
5. **Validação:**
   - um `audio_inicio` com `formato`, `taxa` ou `canais` diferentes dos de 8.1 recebe `erro audio_invalido` e o pedido não começa;
   - um bloco com número ímpar de bytes descarta o pedido, também com `erro audio_invalido`.
6. **Mensagem terminal:** cada `audio_inicio`, aceite ou recusado, termina com exatamente uma mensagem com o mesmo `pedido`:
   - `transcricao`; ou
   - `erro` com `ocupado`, `nao_percebi`, `audio_curto`, `audio_longo`, `audio_invalido`, `tempo_esgotado` ou `stt_falhou`.

   A exceção é `audio_cancelar`, que não tem resposta. Na Fase 4, a resposta do opencode virá depois de `transcricao`.
7. **Sem fala (RF-PON-05):** a ponte divide o áudio em blocos de 100 ms e ignora os primeiros e os últimos 300 ms (cliques do botão ao carregar e ao largar). Se, depois de ignorar as pontas, sobrarem menos de `[stt].blocos_minimos` blocos, usa todos os blocos. Só chama o STT se pelo menos `[stt].blocos_minimos` blocos (por omissão 3, ou seja 0,3 s de fala) tiverem RMS maior ou igual a `[stt].energia_minima` (por omissão 1500); caso contrário, responde `erro nao_percebi` sem chamar o STT. Se a transcrição ficar vazia depois de limpa de anotações como `[BLANK_AUDIO]`, a ponte também responde `erro nao_percebi` e não chama mais nada. Os limiares são configuração da ponte, não do protocolo.
8. **Língua (RF-PON-03):** é detetada pelo motor de STT. Se não for `pt` nem `en`, a ponte transcreve de novo o mesmo áudio com a língua forçada a `[stt].lingua_alternativa` (por omissão `pt`) e usa esse resultado, com `lingua` = `pt`. Se essa segunda transcrição ficar vazia depois de limpa (regra 7), a resposta é `erro nao_percebi`. As duas passagens contam para o mesmo tempo limite de STT (regra 9, 120 s), e o pedido continua a ter exatamente uma mensagem terminal (regra 6).
9. **Tempos limite na ponte:**
   - 5 s sem blocos nem `audio_fim` durante a gravação: o pedido é descartado com `erro tempo_esgotado`;
   - a mensagem terminal é enviada até 120 s depois de `audio_fim`;
   - se o STT falhar ou exceder esse tempo, a resposta é `erro stt_falhou`.
10. **Tempo limite no dispositivo:** sem mensagem terminal 130 s depois de `audio_fim`, o dispositivo descarta o pedido e mostra `Erro: repete`.
11. **Ligação perdida (RF-ERR-03):** se a ligação fechar com um pedido ativo (qualquer código ou falha de keepalive):
    - a ponte descarta o áudio e termina o STT em curso (mata o processo);
    - o dispositivo para de enviar, descarta o pedido e mostra `Repete o pedido`;
    - se o botão continuar carregado, só volta a gravar depois de largado e carregado de novo.
12. **Falha de envio no dispositivo:** se o envio de um bloco falhar ou a fila local de áudio (2 s) encher, o dispositivo:
    - envia `audio_cancelar`, se a ligação ainda existir;
    - descarta o pedido e mostra `Repete o pedido`.

    Nunca envia áudio com falhas no meio.
13. **Sem ponte ligada:** carregar no botão principal não grava. O ecrã continua a mostrar o estado da ponte.
14. A ponte nunca grava o áudio em disco permanente. O WAV temporário fica em `/tmp` (tmpfs no contentor) e é apagado depois do STT.

### 8.4 Ecrã (só ASCII)

| Situação | Texto |
| --- | --- |
| A gravar (incluindo os primeiros 0,5 s) | `A ouvir` com os segundos decorridos |
| Largado antes de 0,5 s | Volta ao ecrã anterior, sem mensagem |
| `estado a_transcrever` | `A transcrever` |
| `transcricao` | `PT: <texto>` ou `EN: <texto>`, com acentos transliterados (á→a, ç→c…) e quebra de linha |
| `nao_percebi` | `Nao percebi` |
| `ocupado` | `Ocupado` |
| `audio_curto` | `Curto demais` |
| `audio_longo`, `audio_invalido`, `tempo_esgotado`, `stt_falhou`, tempo limite local | `Erro: repete` |
| Ligação perdida ou falha de envio durante o pedido | `Repete o pedido` |

## 9. Fora desta versão

Sessões, resposta do opencode e confirmações (Fases 4 a 6) e o áudio da resposta (Fase 5) acrescentarão tipos novos a este documento.
