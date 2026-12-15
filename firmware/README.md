# Firmware da M5StickS3 (Fase 3)

Mostra no ecrã a bateria, o estado do Wi-Fi e da ponte, e volta a ligar-se sozinho à rede (Fase 1: RF-DIS-12, RF-ERR-01, RF-CFG-08).

Liga-se à ponte por WebSocket, segundo `docs/PROTOCOLO.md`, agora na **versão 2** (Fase 2: RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-ERR-02):

- Encontra a ponte por mDNS (`ponte.local`). Se falhar, usa o `PONTE_HOST`, que fica guardado na NVS.
- Autentica-se com o token e mantém a ligação viva com um `ping` a cada 15 s.
- Se a ligação cair, volta a tentar com esperas de 1, 2, 4, 8, 16 e 30 s.

Na Fase 3, grava a pergunta e mostra a transcrição (RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-ERR-03; a língua detetada, RF-PON-03, aparece como `PT:` ou `EN:`):

- Enquanto carregas no **botão A** (o da frente), a placa grava o microfone a 16 kHz, mono, 16 bits.
- Os primeiros 0,5 s ficam só na placa. Se largares antes, nada é enviado e o ecrã volta ao que estava.
- A partir de 0,5 s, a placa envia `audio_inicio` e o áudio à ponte em blocos de 100 ms (3200 bytes), enquanto gravas.
- Ao largar (ou aos 30 s), envia `audio_fim`. A ponte transcreve e devolve o texto. Para não cortar a última sílaba, o bloco que estava a gravar quando largaste vai inteiro (inclui até 100 ms depois de largar), e o `audio_fim` sai logo a seguir (até 100 ms de espera).
- Só há um pedido de cada vez: enquanto a ponte não responde, carregar no botão A não faz nada.
- Sem ponte ligada, o botão A não grava.
- A placa já não envia ecos de teste. O toque curto no **botão B** fica livre até à Fase 4.

O ecrã (240 x 135) tem três linhas de estado e, por baixo, a área do pedido:

| Linha | Exemplo |
| --- | --- |
| Bateria | `Bateria: 87%` |
| Wi-Fi | `Wi-Fi: Ligado` |
| Ponte | `Ponte: a ligar`, `Ponte: ligada`, `Ponte indisponivel`, `Ponte: token invalido`, `Ponte: versao incompat.` (vazia sem Wi-Fi) |
| Pedido (até 3 linhas) | ver a tabela seguinte |

| Situação | Área do pedido |
| --- | --- |
| A gravar (também nos primeiros 0,5 s) | `A ouvir 3s` (segundos gravados) |
| Largado antes de 0,5 s | Volta ao que estava, sem mensagem |
| A ponte recebeu o áudio | `A transcrever` |
| Transcrição | `PT: Que horas sao?` ou `EN: What time is it?`, sem acentos (á→a, ç→c) e com quebra de linha. Se não couber em duas linhas, usa uma letra mais pequena (três linhas) e acaba em `...`; o scroll fica para a Fase 4 |
| Sem fala | `Nao percebi` |
| A ponte está ocupada com outro pedido | `Ocupado` |
| Áudio curto demais para a ponte | `Curto demais` |
| Outro erro da ponte, ou 130 s sem resposta | `Erro: repete` |
| A ligação caiu, um envio falhou ou a fila de áudio (2 s) encheu | `Repete o pedido` |

Se a ligação cair a meio de um pedido com o botão ainda carregado, a placa só volta a gravar depois de largares e carregares de novo.

A linha dos gestos da Fase 1 e a do eco da Fase 2 saíram do ecrã, para dar lugar à transcrição. Os gestos continuam no registo série (`Entrada: botao A carregado`).

## Instalar

Tudo fica dentro de `firmware/` (vários GB, ignorados pelo git):

Só em Linux nativo (Debian ou Ubuntu), uma vez:

```bash
sudo apt install python3-venv
sudo usermod -aG dialout $USER   # acesso à porta USB; termina a sessão e volta a entrar
```

Depois:

```bash
cd firmware
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export PLATFORMIO_CORE_DIR="$PWD/.platformio"   # repetir em cada terminal novo
```

## Credenciais (Wi-Fi e ponte)

```bash
cp include/secrets.example.h include/secrets.h   # e preenche-o
```

O git ignora `secrets.h`, por isso ele não vem no clone: cria-o em cada computador. O binário em `.pio/` contém a palavra-passe e o token: não o partilhes.

| Chave | Conteúdo |
| --- | --- |
| `WIFI_SSID`, `WIFI_PASSWORD` | Rede de casa. A placa só usa Wi-Fi de 2,4 GHz; uma rede só de 5 GHz dá "Sem rede" |
| `PONTE_HOST` | IP ou nome da ponte, usado se o mDNS falhar (até 63 caracteres); `""` para usar só o mDNS |
| `PONTE_PORTA` | Porta do WebSocket, normalmente `8765` |
| `PONTE_TOKEN` | O mesmo valor que `PONTE_TOKEN` no `.env` da ponte (32 a 64 caracteres) |

O token gera-se uma vez, no computador da ponte:

```bash
openssl rand -hex 32
```

Copia o resultado para `PONTE_TOKEN` em `ponte/.env` e em `include/secrets.h`. Os dois têm de ser iguais; senão, o ecrã mostra "Ponte: token invalido".

Em cada arranque, o firmware copia `PONTE_HOST`, `PONTE_PORTA` e `PONTE_TOKEN` para a NVS (namespace `ponte`), mas só os que mudaram, e liga-se com os valores da NVS. Para mudar o token ou o endereço, edita `secrets.h` e volta a gravar o firmware. O token nunca aparece no registo série.

Sem `secrets.h`, o firmware compila com um aviso e mostra "Sem rede". Sem as chaves `PONTE_*`, compila com outro aviso e mostra "Ponte indisponivel".

**Atenção:** `secrets.h` é a única fonte da configuração da ponte. Uma chave `PONTE_*` em falta ou vazia (`""`) conta como vazia e, no arranque seguinte, **apaga** da NVS o valor que lá estava (a porta volta a `8765`). Gravar um firmware compilado sem as chaves `PONTE_*` (ou sem `secrets.h`) deixa, portanto, a placa sem host nem token: é preciso voltar a preenchê-las e gravar de novo.

Se copiares `secrets.example.h` sem o editar, a placa fica num estado seguro: `PONTE_HOST` é `""` (só procura `ponte.local`) e o marcador do token é curto de mais, por isso não tenta ligar e mostra "Ponte indisponivel".

## Compilar e testar

```bash
.venv/bin/pio run -e m5sticks3   # compila para a placa
.venv/bin/pio test -e native     # testa a lógica no computador, sem placa
```

## Gravar na placa

Usa um cabo USB-C de dados: com um cabo só de carga, a placa não aparece em `lsusb`.

Antes de gravar, põe a placa em modo de download: ligada por USB, mantém o botão de energia premido até o LED verde piscar. O ecrã fica apagado e `lsusb` mostra `303a:1001 Espressif USB JTAG/serial`. Fora deste modo (por exemplo, com o firmware de fábrica UiFlow2, que aparece como `303a:832b`), a porta desaparece a meio e a gravação falha com `could not open port /dev/ttyACM0`.

Depois de gravar, a placa fica parada: carrega uma vez no botão de energia para arrancar o firmware.

**Linux nativo** (com o grupo `dialout`, ver Instalar), dentro de `firmware/`:

```bash
export PLATFORMIO_CORE_DIR="$PWD/.platformio"
.venv/bin/pio run -e m5sticks3 -t upload
.venv/bin/pio device monitor     # Ctrl+C para sair
```

**WSL2**, que não vê o USB do Windows sem ajuda. No PowerShell do Windows:

```powershell
winget install usbipd                    # só uma vez
usbipd list                              # anota o BUSID da placa
usbipd bind --busid <BUSID>              # só uma vez, como administrador
usbipd attach --wsl --busid <BUSID>      # sempre que se liga a placa
```

Depois, no WSL2, confirma com `ls /dev/ttyACM*` e usa os comandos do Linux. A placa pode desligar-se do WSL2 quando reinicia; nesse caso repete o `attach` (ou usa `--auto-attach`).

## Estrutura

| Pasta | Conteúdo |
| --- | --- |
| `lib/logica/` | Gestos, máquinas de estados do Wi-Fi, da ponte e do pedido de áudio, mensagens JSON do protocolo e texto do ecrã (transliteração e quebra de linha), em C++ puro |
| `src/` | Tarefas FreeRTOS: entrada (botões e bateria), áudio (microfone), Wi-Fi, ponte e ecrã, ligadas por filas; `config_ponte.cpp` lê e grava a NVS |
| `test/` | Testes da lógica, com Unity |

## Registo série da ponte

Com `pio device monitor`, cada tentativa aparece assim (sem o prefixo de cada linha):

```
Ponte: tentativa 1, a resolver ponte.local
Ponte: a ligar a ws://192.168.1.20:8765/ws (via mDNS)
Ponte: WebSocket aberto
Ponte: ola enviado (dispositivo m5s3-a1b2c3)
Ponte: bem_vindo (versao 2)
```

Se o mDNS falhar, aparece `mDNS sem resposta` e depois `(via NVS)`. Se a ponte estiver desligada ou inalcançável, aparece `ligacao TCP falhou`: cada tentativa faz uma só ligação TCP (no máximo 3 s) e a espera seguinte começa logo. Quando a ligação fecha, aparece o código, se for conhecido, e a espera até à próxima tentativa (`nova tentativa daqui a 2 s`).

A biblioteca WebSocket (links2004) não indica o código com que a ponte fecha a ligação. Os códigos 4001 e 4002 deduzem-se da mensagem `erro` que a ponte envia sempre antes desse fecho (`token_invalido` ou `versao_incompativel`).

## Tarefas e memória (Fase 3)

| Tarefa | Prioridade | O que faz | Único dono de |
| --- | --- | --- | --- |
| `mic_task` (do M5Unified) | 5 | Lê o I2S por DMA e enche os buffers pedidos | o canal I2S do microfone |
| `audio` | 4 | Pede ao microfone blocos de 100 ms e põe-nos na fila de áudio | `M5.Mic` (depois do arranque) |
| `entrada` | 3 | Botões e bateria; manda os gestos do botão A à ponte | `M5.update()`, `M5.Power` (I2C interno) |
| `ponte` | 2 | WebSocket, máquina da ponte e máquina do pedido; envia o áudio | cliente WebSocket, mDNS |
| `wifi` | 2 | Ligação Wi-Fi | `WiFi` |
| `ecra` | 1 | Desenha o ecrã | `M5.Display` |

- O microfone (codec ES8311) configura-se pelo I2C interno, o mesmo barramento do PMIC que `M5.update()` usa. Por isso o `M5.Mic.begin()` corre no `setup()`, antes de haver tarefas. Depois disso, `record()` é sempre chamado à mesma taxa (16 kHz), e assim nunca reconfigura o codec nem volta a usar o I2C.
- A decisão sobre cada buffer do microfone (para que captura vai, se leva o fim, se se pede de novo) está em `lib/logica/captura_audio.*`, testada no computador. Os avisos do microfone têm uma fila própria, do tamanho do número de buffers, por isso nunca se perdem; se se perdessem, o pedido era cancelado em vez de ir com um buraco.
- Carregar logo depois de largar (RF-DIS-01, RF-DIS-02): até a placa fechar a captura anterior (o bloco em curso ao largar acaba até 100 ms depois), o pedido ainda não terminou e o toque é **ignorado**. Como o botão A só conta quando passa de largado a carregado, mantê-lo carregado não serve: é preciso largar e carregar de novo. Depois de uma gravação normal (0,5 s ou mais), a placa fica à espera da resposta e o toque também é ignorado (regra 3). Só depois de um toque curto (menos de 0,5 s, nada enviado) é que se pode carregar logo a seguir e gravar.
- A gravação pode começar um pouco **antes** de carregares, porque o microfone não para entre blocos:
  - Se o microfone ainda está a encher um buffer da captura anterior (só acontece logo a seguir a um toque curto), esse buffer passa inteiro para a gravação nova, pela ordem certa. Como os blocos são contínuos e têm 100 ms, o início pode ser até 100 ms antes de carregares.
  - Com o microfone parado (o caso normal), o primeiro bloco começa com o que o I2S já tinha na fila de DMA: até 8 x 128 tramas a 32 kHz (16 kHz com sobreamostragem 2), cerca de 32 ms antes de carregares.
- A fila de áudio (20 blocos, 2 s, 64 KB), os buffers do microfone e o pré-buffer da ponte ficam na PSRAM. O registo série mostra a memória livre no arranque.
- O altifalante continua desligado: partilha o ES8311 e os sinais do I2S com o microfone, e entra na Fase 5.

## Testar a Fase 3 na placa

Testado na placa a 2026-12-14/15: frases em português e inglês, sussurro, 30 s, silêncio, toque curto e ligação perdida a meio.

Com a ponte a correr (`ponte/`, protocolo v2) e o `pio device monitor` aberto:

1. Espera por `Ponte: ligada`. No registo aparece `bem_vindo (versao 2)` e já não aparecem ecos.
2. Carrega no botão A, diz "Que horas são?" e larga. O ecrã mostra `A ouvir 1s`, `A ouvir 2s`…, depois `A transcrever` e por fim `PT: Que horas sao?`.
3. Repete em inglês ("What time is it?"): deve aparecer `EN: …`.
4. Dá um toque rápido (menos de 0,5 s) no botão A: o ecrã mostra `A ouvir 0s` e volta à transcrição anterior. No registo aparece `gravacao curta`, e no log da ponte não aparece nenhum pedido.
5. Carrega sem dizer nada durante 2 s: `Nao percebi` (ou uma frase inventada pelo whisper, um risco registado em `docs/DECISOES.md`).
6. Mantém o botão A carregado mais de 30 s: aos 30 s aparece `audio_fim (maximo)` no registo e a transcrição chega sem largares.
7. Desliga a ponte (ou o Wi-Fi) a meio de uma gravação: `Repete o pedido`. Com o botão ainda carregado, a placa não volta a gravar; larga e carrega de novo depois de `Ponte: ligada`.
8. Com a ponte desligada, carrega no botão A: não grava e o ecrã continua com `Ponte indisponivel`.

Cada pedido aparece assim no registo série (sem o prefixo de cada linha):

```
Entrada: botao A carregado
Pedido: a gravar (captura 3)
Pedido 2: audio_inicio
Entrada: botao A largado
Pedido 2: audio_fim (largado), 41600 bytes enviados (1300 ms), pico 9120
Pedido 2: a transcrever
Pedido 2: transcricao (pt, 15 bytes)
```

O `pico` é o maior valor absoluto das amostras do pedido. Na prática fica sempre perto de 32752 (o máximo depois do corte do M5Unified), por causa do clique do botão no início e no fim da gravação, por isso não serve para avaliar o volume da voz. Para isso, usa a linha `energia` do registo da ponte (`rms_100ms`). Os erros da ponte aparecem como `Pedido 2: erro 'nao_percebi'`. O texto transcrito e o token nunca vão para o registo.
