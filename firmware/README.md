# Firmware da M5StickS3 (Fase 2)

Mostra no ecrã a bateria, o estado do Wi-Fi e o último gesto nos botões, e volta a ligar-se sozinho à rede (Fase 1: RF-DIS-12, RF-ERR-01, RF-CFG-08).

Na Fase 2, liga-se também à ponte por WebSocket, segundo `docs/PROTOCOLO.md` (versão 1). Ainda não há áudio. Requisitos: RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-CFG-08 e RF-ERR-02.

- Encontra a ponte por mDNS (`ponte.local`). Se falhar, usa o `PONTE_HOST`, que fica guardado na NVS.
- Autentica-se com o token e mantém a ligação viva com um `ping` a cada 15 s.
- Se a ligação cair, volta a tentar com esperas de 1, 2, 4, 8, 16 e 30 s.

O ecrã tem cinco linhas:

| Linha | Exemplo |
| --- | --- |
| Bateria | `Bateria: 87%` |
| Wi-Fi | `Wi-Fi: Ligado` |
| Ponte | `Ponte: a ligar`, `Ponte: ligada`, `Ponte indisponivel`, `Ponte: token invalido`, `Ponte: versao incompat.` (vazia sem Wi-Fi) |
| Último eco recebido | `Eco: teste 3` |
| Último gesto | `Botao B: curto` |

**Eco de teste**, temporário até à Fase 3: depois de cada ligação, a placa envia `ola` à ponte, que o devolve, e o ecrã mostra `Eco: ola`. Cada toque curto no botão B envia `teste 1`, `teste 2`, …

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
| `lib/logica/` | Gestos, máquinas de estados do Wi-Fi e da ponte e mensagens JSON do protocolo, em C++ puro |
| `src/` | Tarefas FreeRTOS: entrada (botões e bateria), Wi-Fi, ponte e ecrã, ligadas por filas; `config_ponte.cpp` lê e grava a NVS |
| `test/` | Testes da lógica, com Unity |

## Registo série da ponte

Com `pio device monitor`, cada tentativa aparece assim (sem o prefixo de cada linha):

```
Ponte: tentativa 1, a resolver ponte.local
Ponte: a ligar a ws://192.168.1.20:8765/ws (via mDNS)
Ponte: WebSocket aberto
Ponte: ola enviado (dispositivo m5s3-a1b2c3)
Ponte: bem_vindo (versao 1)
Ponte: eco enviado "ola"
Ponte: eco recebido "ola"
```

Se o mDNS falhar, aparece `mDNS sem resposta` e depois `(via NVS)`. Se a ponte estiver desligada ou inalcançável, aparece `ligacao TCP falhou`: cada tentativa faz uma só ligação TCP (no máximo 3 s) e a espera seguinte começa logo. Quando a ligação fecha, aparece o código, se for conhecido, e a espera até à próxima tentativa (`nova tentativa daqui a 2 s`).

A biblioteca WebSocket (links2004) não indica o código com que a ponte fecha a ligação. Os códigos 4001 e 4002 deduzem-se da mensagem `erro` que a ponte envia sempre antes desse fecho (`token_invalido` ou `versao_incompativel`).
