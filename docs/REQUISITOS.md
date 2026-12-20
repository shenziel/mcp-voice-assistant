# Assistente de voz ESP32 + opencode — requisitos funcionais

Versão: 1 de dezembro de 2026

## Âmbito

A versão 1 é um assistente de voz para casa: carregas num botão da M5StickS3, fazes uma pergunta em português ou inglês e ouves a resposta do opencode, que corre no Linux. Funciona só na rede de casa, com voz para texto e texto para voz locais.

Decisões que este documento assume:

| Tema | Decisão |
| --- | --- |
| Ativação | Botão (carregar e falar) |
| Línguas | Português europeu e inglês, com deteção automática |
| Contexto | Uma sessão que expira após um período sem uso; um botão reinicia-a |
| Ações que alteram algo | Confirmação obrigatória com botão; leituras sem confirmação |
| Endereço da ponte | mDNS (`ponte.local`) com endereço guardado na NVS como alternativa |
| STT e TTS | Locais (whisper.cpp e Piper), substituíveis por configuração |
| Rede | Só em casa; acesso remoto fica para depois |
| opencode | `opencode serve` no mesmo computador da ponte, só em `127.0.0.1`, com palavra-passe (decisão de 2026-12-19) |

Cada requisito tem um identificador, a prioridade (**Obrigatório** ou **Desejável**) e a fase do plano em que é implementado.

## Dispositivo (M5StickS3)

A placa grava, envia, toca e mostra o estado; não interpreta nada do que ouve. "Botão principal" é o botão frontal; "botão secundário" é o lateral.

| ID | Requisito | Prioridade | Fase |
| --- | --- | --- | --- |
| RF-DIS-01 | Enquanto o botão principal estiver carregado, o dispositivo grava áudio do microfone | Obrigatório | 3 |
| RF-DIS-02 | Ao largar o botão principal, o dispositivo termina a gravação e avisa a ponte de que o pedido está completo | Obrigatório | 3 |
| RF-DIS-03 | O áudio é enviado à ponte em blocos durante a gravação, em 16 kHz, mono, 16 bits | Obrigatório | 3 |
| RF-DIS-04 | Uma gravação que atinja a duração máxima termina e é enviada automaticamente | Obrigatório | 3 |
| RF-DIS-05 | Uma gravação mais curta do que a duração mínima é descartada sem pedido à ponte | Desejável | 3 |
| RF-DIS-06 | O ecrã mostra o estado atual: Inativo, A ouvir, A transcrever, A pensar, A falar, A aguardar confirmação ou Erro | Obrigatório | 5 |
| RF-DIS-07 | O ecrã mostra a transcrição da pergunta assim que a ponte a devolve | Obrigatório | 3 |
| RF-DIS-08 | O ecrã mostra o texto da resposta; o botão secundário faz scroll quando não cabe | Obrigatório | 4 |
| RF-DIS-09 | O dispositivo toca a resposta pelo altifalante à medida que o áudio chega | Obrigatório | 5 |
| RF-DIS-10 | Carregar no botão principal durante a resposta interrompe-a e começa uma nova gravação | Desejável | 5 |
| RF-DIS-11 | Uma pressão longa no botão secundário reinicia a conversa e o ecrã confirma-o | Obrigatório | 4 |
| RF-DIS-12 | O ecrã mostra o nível de bateria e o estado do Wi‑Fi | Desejável | 1 |
| RF-DIS-13 | O volume do altifalante é ajustável no dispositivo e mantido entre reinícios | Desejável | 5 |
| RF-DIS-14 | O ecrã desliga-se após um período sem uso e qualquer botão o volta a ligar | Desejável | 5 |

## Ponte de voz

A ponte recebe o áudio, transcreve-o, fala com o opencode e devolve a resposta em texto e em voz. A língua detetada na pergunta decide a língua da resposta.

| ID | Requisito | Prioridade | Fase |
| --- | --- | --- | --- |
| RF-PON-01 | A ponte aceita ligações WebSocket do dispositivo e troca mensagens de controlo em JSON e áudio em binário | Obrigatório | 2 |
| RF-PON-02 | A ponte junta os blocos de áudio de um pedido e transcreve-os quando recebe o aviso de fim | Obrigatório | 3 |
| RF-PON-03 | A transcrição deteta se a pergunta foi feita em português ou em inglês | Obrigatório | 3 |
| RF-PON-04 | A ponte devolve ao dispositivo o texto transcrito antes de chamar o opencode | Obrigatório | 3 |
| RF-PON-05 | Uma transcrição vazia ou sem fala é rejeitada com a mensagem "Não percebi" no ecrã, sem chamar o opencode | Obrigatório | 3 |
| RF-PON-06 | A ponte pede ao opencode que responda na língua detetada, de forma curta e adequada para ouvir | Obrigatório | 4 |
| RF-PON-07 | A resposta é convertida em voz com uma voz da mesma língua (português europeu ou inglês) | Obrigatório | 5 |
| RF-PON-08 | O áudio da resposta é enviado ao dispositivo em blocos, no formato que ele toca, começando antes de toda a síntese terminar | Desejável | 5 |
| RF-PON-09 | Excertos de código, tabelas ou listas longas na resposta são resumidos na voz e mostrados só no ecrã | Desejável | 5 |
| RF-PON-10 | O motor de STT e o de TTS são escolhidos por configuração, sem alterar o código da ponte | Obrigatório | 3 |
| RF-PON-11 | A ponte regista cada pedido (hora, língua, transcrição, duração de cada passo) num ficheiro de log | Desejável | 4 |

## Conversa, opencode e ferramentas

O opencode responde dentro de uma sessão que guarda o contexto enquanto a conversa estiver ativa. Nenhuma ferramenta que altere algo corre sem que carregues no botão.

| ID | Requisito | Prioridade | Fase |
| --- | --- | --- | --- |
| RF-CON-01 | A ponte mantém uma sessão do opencode por dispositivo e envia cada pergunta para essa sessão | Obrigatório | 4 |
| RF-CON-02 | Uma sessão sem pedidos durante o tempo limite expira; o pedido seguinte começa uma sessão nova | Obrigatório | 4 |
| RF-CON-03 | O reinício manual (RF-DIS-11) termina a sessão atual e o pedido seguinte começa uma nova | Obrigatório | 4 |
| RF-CON-04 | Os pedidos de voz usam um agente dedicado do opencode, com instruções e permissões próprias | Obrigatório | 4 |
| RF-CON-05 | O agente de voz não pode executar comandos de shell nem editar ficheiros; só usa as ferramentas MCP autorizadas | Obrigatório | 4 |
| RF-CON-06 | Cada ferramenta MCP está classificada como **leitura** ou **ação** | Obrigatório | 6 |
| RF-CON-07 | Ferramentas de leitura correm sem confirmação | Obrigatório | 6 |
| RF-CON-08 | Antes de uma ação, o ecrã mostra uma descrição curta e o assistente di-la em voz; a ação só corre se carregares no botão principal | Obrigatório | 6 |
| RF-CON-09 | O botão secundário, ou o fim do tempo de confirmação, cancela a ação; o opencode é informado e o assistente diz "Cancelado" | Obrigatório | 6 |
| RF-CON-10 | Uma resposta por voz nunca conta como confirmação de uma ação | Obrigatório | 6 |

Ferramentas MCP da versão 1:

| Ferramenta | Tipo | O que faz |
| --- | --- | --- |
| `estado_sistema` | Leitura | Devolve CPU, memória, disco e uptime do Linux |
| `ler_notas` | Leitura | Lê o ficheiro de notas configurado |
| `acrescentar_nota` | Ação | Acrescenta uma linha com data ao ficheiro de notas |
| `mostrar_no_ecra` | Leitura | Mostra uma mensagem curta no ecrã do dispositivo; não altera nada fora dele |

## Configuração, descoberta e segurança

O dispositivo encontra a ponte sozinho na rede de casa, e só dispositivos com o token certo são aceites.

| ID | Requisito | Prioridade | Fase |
| --- | --- | --- | --- |
| RF-CFG-01 | O dispositivo procura a ponte pelo nome mDNS `ponte.local` | Obrigatório | 2 |
| RF-CFG-02 | Se o mDNS falhar, o dispositivo usa o endereço guardado na NVS | Obrigatório | 2 |
| RF-CFG-03 | A rede Wi‑Fi, o endereço da ponte e o token configuram-se num portal web aberto pela placa (ponto de acesso próprio), sem recompilar | Desejável | 2 |
| RF-CFG-04 | Cada ligação à ponte apresenta um token; ligações sem token válido são recusadas | Obrigatório | 2 |
| RF-CFG-05 | A ponte só aceita ligações da rede local | Obrigatório | 2 |
| RF-CFG-06 | O `opencode serve` corre com palavra-passe e só é acessível pela ponte | Obrigatório | 4 |
| RF-CFG-07 | Tempos limite, vozes, modelos de STT e ficheiro de notas ficam num ficheiro de configuração da ponte | Obrigatório | 4 |
| RF-CFG-08 | Tokens e palavras-passe não ficam no código-fonte nem no repositório | Obrigatório | 2 |

## Erros e recuperação

Qualquer falha acaba num estado claro no ecrã e o dispositivo fica pronto para o pedido seguinte, sem ser preciso reiniciá-lo.

| ID | Requisito | Prioridade | Fase |
| --- | --- | --- | --- |
| RF-ERR-01 | Sem Wi‑Fi, o ecrã mostra "Sem rede" e o dispositivo tenta voltar a ligar-se sozinho | Obrigatório | 1 |
| RF-ERR-02 | Sem ligação à ponte, o ecrã mostra "Ponte indisponível" e o dispositivo volta a tentar com intervalos crescentes | Obrigatório | 2 |
| RF-ERR-03 | Se a ligação cair a meio de um pedido, esse pedido é descartado e o ecrã indica que deve ser repetido | Obrigatório | 3 |
| RF-ERR-04 | Se o opencode não responder dentro do tempo limite, o assistente diz que não conseguiu responder | Obrigatório | 4 |
| RF-ERR-05 | Se o TTS falhar, a resposta aparece só em texto no ecrã | Obrigatório | 5 |
| RF-ERR-06 | Uma ferramenta MCP que falhe é comunicada ao opencode, que a explica na resposta | Obrigatório | 6 |
| RF-ERR-07 | Com a bateria baixa, o ecrã avisa antes de o dispositivo se desligar | Desejável | 5 |
| RF-ERR-08 | Pedidos feitos enquanto outro está em curso são recusados com o aviso "Ocupado", exceto a interrupção de RF-DIS-10 | Obrigatório | 4 |

## Fora do âmbito da versão 1

Estes pontos ficam registados para versões posteriores e não condicionam o desenho da v1, exceto onde se indica.

- **Acesso fora de casa** por VPN ou servidor na nuvem. A v1 já separa a configuração do endereço (RF-CFG-02) para facilitar isto.
- **Palavra de ativação** em vez de botão.
- **Sueco** e outras línguas além de português e inglês.
- **Vários utilizadores** ou reconhecimento de quem fala.
- **Ferramentas de casa inteligente** (luzes, tomadas), que seguirão as regras de confirmação de RF-CON-08 a RF-CON-10.

## Valores propostos a confirmar

Estes valores são pontos de partida razoáveis; ajusta-os depois dos primeiros testes. Todos ficam no ficheiro de configuração (RF-CFG-07), exceto as durações de gravação, que ficam no dispositivo.

| Parâmetro | Valor proposto | Usado em |
| --- | --- | --- |
| Duração máxima de gravação | 30 s | RF-DIS-04 |
| Duração mínima de gravação | 0,5 s | RF-DIS-05 |
| Tempo limite da sessão | 5 min sem pedidos | RF-CON-02 |
| Pressão longa para reiniciar | 2 s | RF-DIS-11 |
| Tempo para confirmar uma ação | 15 s | RF-CON-09 |
| Tempo limite de resposta do opencode | 60 s | RF-ERR-04 |
| Ecrã desliga após | 60 s sem uso | RF-DIS-14 |
| Modelo de STT | whisper `small` (multilíngue) | RF-PON-03 |
| Intervalo de `ping` do dispositivo | 15 s (`pong` em até 10 s) | RF-ERR-02 |
| Ponte fecha por inatividade | 45 s sem mensagens | RF-ERR-02 |
| Tempo limite de uma tentativa de ligação à ponte | 10 s (resolução mDNS: 2 s) | RF-ERR-02, RF-CFG-01 |
| Esperas entre tentativas de ligação à ponte | 1, 2, 4, 8, 16, 30 s (máximo 30 s; 30 s logo após token ou versão inválidos) | RF-ERR-02 |
| Pré-buffer local antes de enviar o pedido | 0,5 s (igual à duração mínima; nada é enviado antes) | RF-DIS-05 |
| Tamanho dos blocos de áudio | 100 ms (3200 bytes, PCM 16 kHz mono 16 bits) | RF-DIS-03 |
| Ponte descarta o pedido sem blocos | 5 s sem blocos nem fim durante a gravação | RF-ERR-03 |
| Tempo limite do STT na ponte | 120 s depois do fim da gravação | RF-PON-02 |
| Espera do dispositivo pela transcrição | 130 s depois do fim da gravação | RF-DIS-07 |
| Energia mínima de um bloco de 100 ms com fala (`[stt].energia_minima`) | RMS 1500 (medido na placa a 2026-12-14: silêncio ~510–750, fala 1000–19000) | RF-PON-05 |
| Blocos com fala necessários para chamar o STT (`[stt].blocos_minimos`) | 3 (= 0,3 s de fala) | RF-PON-05 |
| Áudio ignorado no cálculo da energia | 300 ms no início e 300 ms no fim (cliques do botão ao carregar e ao largar) | RF-PON-05 |
| Língua da segunda transcrição quando a deteção dá uma língua fora de `pt`/`en` (`[stt].lingua_alternativa`) | `pt` | RF-PON-03 |
| Espera do dispositivo pela resposta depois da transcrição | 70 s (a ponte responde em até 60 s) | RF-ERR-04 |
| Tamanho máximo do texto da resposta | 2000 bytes UTF-8 (a ponte corta e acaba em `...`) | RF-DIS-08 |
| Retenção do log de pedidos (um ficheiro por dia, com transcrição e resposta) | 14 dias | RF-PON-11 |
| Intervalo de verificação dos IPv4 para o anúncio mDNS | 30 s | RF-CFG-01 |
| Ligações sem `bem_vindo` por IP (`[servidor].max_pendentes_por_ip`) | 2 (`max_ligacoes` = 4 conta só as autenticadas) | RF-CFG-04, RF-CFG-05 |
