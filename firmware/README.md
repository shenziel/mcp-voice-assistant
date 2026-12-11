# Firmware da M5StickS3 (Fase 1)

Mostra no ecrã a bateria, o estado do Wi-Fi e o último gesto nos botões, e volta a ligar-se sozinho à rede. Ainda sem áudio nem ponte. Requisitos: RF-DIS-12, RF-ERR-01 e RF-CFG-08 (preparação de RF-DIS-01, RF-DIS-02 e RF-DIS-11).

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

## Credenciais do Wi-Fi

```bash
cp include/secrets.example.h include/secrets.h   # e preenche-o
```

O git ignora `secrets.h`, por isso ele não vem no clone: cria-o em cada computador. A placa só usa Wi-Fi de 2,4 GHz; uma rede só de 5 GHz dá "Sem rede". Sem `secrets.h`, o firmware compila com um aviso e mostra "Sem rede". O binário em `.pio/` contém a palavra-passe: não o partilhes.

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
| `lib/logica/` | Gestos e máquina de estados do Wi-Fi, em C++ puro |
| `src/` | Tarefas FreeRTOS: entrada (botões e bateria), Wi-Fi e ecrã, ligadas por filas |
| `test/` | Testes da lógica, com Unity |
