#include "tarefa_ponte.h"

#include <Arduino.h>
#include <ESPmDNS.h>
#include <WebSocketsClient.h>
#include <esp_heap_caps.h>
#include <esp_mac.h>

#include "config_ponte.h"

namespace {

constexpr uint32_t PERIODO_VERIFICACAO_MS = 10;  // ritmo de ws.loop()
constexpr uint32_t LIMITE_MDNS_MS = 2000;
constexpr char NOME_MDNS[] = "ponte";  // ponte.local
constexpr char CAMINHO[] = "/ws";
constexpr char VERSAO_FIRMWARE[] = "0.4.0";
constexpr size_t TAMANHO_ENVIO = 384;  // o maior é o ola, com um token de 64
constexpr uint32_t ESPERA_FILA_AUDIO_MS = 100;

// A links2004/WebSockets 2.7.3 não avisa quando a ligação TCP falha: chama
// connectFailedCb(), que está vazia, sem WStype_DISCONNECTED, e volta a tentar
// em cada loop() passado o intervalo de religação. Esta subclasse lê dois membros
// protegidos para a tarefa fazer exatamente uma ligação TCP por tentativa e saber
// logo se falhou (RF-ERR-02). Rever se a versão da biblioteca mudar.
class ClientePonte : public WebSocketsClient {
public:
    // Chamar depois de begin(): o próximo loop() liga já, mesmo com millis()
    // menor do que o intervalo de religação.
    void permitirLigacaoJa() {
        _lastConnectionFail = logica::ultimaFalhaParaLigarJa(millis(), _reconnectInterval);
    }
    // Sem ligação TCP aberta (falhou ou ainda não houve loop()).
    bool semTcp() const { return _client.status == WSC_NOT_CONNECTED; }
};

// Estado da tarefa. Só esta tarefa lhe toca (os callbacks da biblioteca
// correm dentro de ws.loop() e ws.disconnect(), isto é, nesta tarefa).
FilasPonte filas;
ClientePonte ws;
logica::MaquinaPonte maquina;
logica::MaquinaPedido pedido;
// Lugares para os blocos do pré-buffer (PSRAM). O bloco recebido vai sempre
// para o lugar pedido.proximoIndice() % PEDIDO_PENDENTES_MAX.
BlocoAudio* lugares = nullptr;
uint32_t bytes_enviados = 0;  // do pedido em curso, para o registo
uint16_t pico_pedido = 0;
uint32_t versao_ecra_pedido = 0;
ConfigPonte config;
char dispositivo[logica::TAMANHO_DISPOSITIVO];
bool mdns_iniciado = false;
bool a_desligar = false;    // ignora os eventos que nós próprios provocamos
uint16_t fecho_anunciado = logica::FECHO_DESCONHECIDO;
uint32_t tentativa = 0;
int32_t contador_ping = 0;

void tratar(const logica::EventoPonte& evento);

void mostrar(const MensagemEcra& mensagem) {
    // Espera por espaço: um estado perdido deixaria o ecrã errado.
    xQueueSend(filas.ecra, &mensagem, portMAX_DELAY);
}

// Manda o conteúdo da área do pedido ao ecrã, se mudou (secções 8.4 e 9.4).
void mostrarPedido() {
    if (pedido.versaoEcra() == versao_ecra_pedido) {
        return;
    }
    versao_ecra_pedido = pedido.versaoEcra();
    // Estático: tem 2 KB, e só esta tarefa lhe toca. A fila copia-o.
    static TextoPedido ecra;
    pedido.copiarEcra(ecra);
    xQueueOverwrite(filas.caixa_pedido, &ecra);
    mostrar(MensagemEcra::dePedido());
}

const char* nomeOrigem(logica::OrigemEndereco origem) {
    return origem == logica::OrigemEndereco::Mdns ? "via mDNS" : "via NVS";
}

bool enviar(const char* json, size_t tamanho) {
    if (tamanho == 0 || !ws.sendTXT(json, tamanho)) {
        log_w("Ponte: envio falhou");
        return false;
    }
    return true;
}

void ordemAudio(const EventoAudio& ordem) {
    if (xQueueSend(filas.audio, &ordem, pdMS_TO_TICKS(ESPERA_FILA_AUDIO_MS)) != pdTRUE) {
        log_e("Pedido: fila da tarefa de audio cheia, ordem perdida");
    }
}

const char* nomeMotivo(logica::MotivoFim motivo) {
    switch (motivo) {
        case logica::MotivoFim::Largado: return "largado";
        case logica::MotivoFim::Maximo: return "maximo";
        case logica::MotivoFim::Nenhum: break;
    }
    return "-";
}

// Executa por ordem as ações da máquina do pedido. Se um envio falhar, para
// (nunca envia áudio com falhas no meio) e cancela o pedido (regra 12).
void executarPedido(const logica::AcoesPedido& acoes) {
    using Tipo = logica::AcaoPedido::Tipo;
    for (size_t i = 0; i < acoes.n; ++i) {
        const logica::AcaoPedido& a = acoes.itens[i];
        char json[TAMANHO_ENVIO];
        bool enviado = true;
        switch (a.tipo) {
            case Tipo::IniciarCaptura:
                bytes_enviados = 0;
                pico_pedido = 0;
                log_i("Pedido: a gravar (captura %lu)", static_cast<unsigned long>(a.captura));
                ordemAudio(EventoAudio::iniciar(a.captura));
                break;
            case Tipo::PararCaptura:
                ordemAudio(EventoAudio::parar(a.captura));
                break;
            case Tipo::EnviarInicio:
                log_i("Pedido %ld: audio_inicio", static_cast<long>(a.pedido));
                enviado = enviar(json, logica::construirAudioInicio(json, sizeof(json), a.pedido));
                break;
            case Tipo::EnviarBloco: {
                BlocoAudio& bloco = lugares[a.indice % logica::PEDIDO_PENDENTES_MAX];
                const size_t bytes = a.amostras * logica::AUDIO_BYTES_AMOSTRA;
                // A biblioteca não altera o buffer: blocos grandes vão com máscara
                // nula e os pequenos (< 1400 bytes) são copiados antes.
                enviado = ws.sendBIN(reinterpret_cast<const uint8_t*>(bloco.dados), bytes);
                if (enviado) {
                    bytes_enviados += bytes;
                }
                break;
            }
            case Tipo::EnviarFim:
                log_i("Pedido %ld: audio_fim (%s), %lu bytes enviados (%lu ms), pico %u",
                      static_cast<long>(a.pedido), nomeMotivo(a.motivo),
                      static_cast<unsigned long>(bytes_enviados),
                      static_cast<unsigned long>(bytes_enviados / (logica::AUDIO_BYTES_AMOSTRA *
                                                                   logica::AUDIO_TAXA / 1000)),
                      pico_pedido);
                enviado = enviar(json, logica::construirAudioFim(json, sizeof(json), a.pedido, a.motivo));
                break;
            case Tipo::EnviarCancelar:
                // Sem resposta da ponte; se falhar, a ligação está a cair e a
                // ponte descarta o pedido ao fechar.
                log_i("Pedido %ld: audio_cancelar (%lu bytes enviados)", static_cast<long>(a.pedido),
                      static_cast<unsigned long>(bytes_enviados));
                enviar(json, logica::construirAudioCancelar(json, sizeof(json), a.pedido));
                break;
            case Tipo::EnviarReiniciar:
                log_i("Conversa: conversa_reiniciar (id %ld)", static_cast<long>(a.id));
                enviado = enviar(json, logica::construirConversaReiniciar(json, sizeof(json), a.id));
                break;
        }
        if (!enviado) {
            if (a.tipo == Tipo::EnviarReiniciar) {
                log_w("Conversa: envio falhou, reinicio descartado");
            } else {
                log_w("Pedido %ld: envio falhou, pedido descartado", static_cast<long>(a.pedido));
            }
            executarPedido(pedido.envioFalhou(millis()));
            return;
        }
    }
}

void tratarBlocos() {
    for (;;) {
        BlocoAudio* destino = &lugares[pedido.proximoIndice() % logica::PEDIDO_PENDENTES_MAX];
        if (xQueueReceive(filas.blocos, destino, 0) != pdTRUE) {
            return;
        }
        if (destino->tipo == BlocoAudio::Tipo::Fim) {
            const bool no_pre_buffer =
                pedido.aGravar() && pedido.amostras() < logica::PEDIDO_PRE_BUFFER_AMOSTRAS;
            executarPedido(pedido.capturaTerminada(destino->captura, millis()));
            if (no_pre_buffer && pedido.livre()) {
                log_i("Pedido: gravacao curta (%lu amostras), descartada sem enviar nada",
                      static_cast<unsigned long>(pedido.amostras()));
            }
            continue;
        }
        if (destino->captura == pedido.captura() && destino->pico > pico_pedido) {
            pico_pedido = destino->pico;
        }
        executarPedido(pedido.bloco(destino->captura, destino->amostras, millis()));
    }
}

void desligarWs() {
    // disconnect() chama o callback de imediato; esse fecho já é conhecido.
    a_desligar = true;
    ws.disconnect();
    a_desligar = false;
}

void resolverMdns() {
    ++tentativa;
    log_i("Ponte: tentativa %lu, a resolver %s.local", static_cast<unsigned long>(tentativa), NOME_MDNS);
    if (!mdns_iniciado) {
        mdns_iniciado = MDNS.begin(dispositivo);
        if (!mdns_iniciado) {
            log_w("Ponte: mDNS nao arrancou");
        }
    }
    // Bloqueia até 2 s; não há ligação aberta para servir entretanto.
    const IPAddress ip = mdns_iniciado ? MDNS.queryHost(NOME_MDNS, LIMITE_MDNS_MS) : IPAddress();
    if (ip == IPAddress()) {
        log_i("Ponte: mDNS sem resposta");
        tratar(logica::EventoPonte::de(logica::EventoPonte::Tipo::MdnsFalhou));
        return;
    }
    const String texto = ip.toString();
    tratar(logica::EventoPonte::mdnsResolvido(texto.c_str()));
}

void executar(const logica::AcaoPonte& acao) {
    using Tipo = logica::AcaoPonte::Tipo;
    switch (acao.tipo) {
        case Tipo::ResolverMdns:
            resolverMdns();
            break;
        case Tipo::Ligar:
            log_i("Ponte: a ligar a ws://%s:%u%s (%s)", acao.endereco, config.porta, CAMINHO,
                  nomeOrigem(acao.origem));
            desligarWs();  // liberta o que tiver ficado da tentativa anterior
            fecho_anunciado = logica::FECHO_DESCONHECIDO;
            ws.begin(acao.endereco, config.porta, CAMINHO);
            ws.permitirLigacaoJa();
            // A única ligação TCP desta tentativa. Bloqueia, no máximo,
            // WEBSOCKETS_TCP_TIMEOUT (platformio.ini) se o host não responder.
            ws.loop();
            if (maquina.socketAtivo() && ws.semTcp()) {
                log_i("Ponte: ligacao TCP falhou");
                desligarWs();  // liberta o socket já, não só na próxima tentativa
                tratar(logica::EventoPonte::de(logica::EventoPonte::Tipo::TcpFalhou));
            }
            break;
        case Tipo::EnviarOla: {
            char json[TAMANHO_ENVIO];
            enviar(json, logica::construirOla(json, sizeof(json), config.token, dispositivo, VERSAO_FIRMWARE));
            log_i("Ponte: ola enviado (dispositivo %s)", dispositivo);  // sem o token
            break;
        }
        case Tipo::EnviarPing: {
            char json[TAMANHO_ENVIO];
            contador_ping = contador_ping == INT32_MAX ? 0 : contador_ping + 1;
            enviar(json, logica::construirPing(json, sizeof(json), contador_ping));
            break;
        }
        case Tipo::Fechar:
            // Só por tempo esgotado (sem bem_vindo ou sem pong) ou por falta de Wi-Fi.
            log_i("Ponte: a fechar a ligacao (%s)",
                  maquina.estado() == logica::EstadoPonte::SemWifi ? "sem Wi-Fi" : "tempo esgotado");
            desligarWs();
            break;
        case Tipo::Nenhuma:
            break;
    }
}

// Mostra o estado se mudou e regista o início de cada espera.
void acompanhar() {
    static logica::EstadoPonte mostrado = logica::EstadoPonte::SemWifi;
    static bool estava_a_esperar = false;
    static bool estava_ligada = false;

    // Regra 11 (RF-ERR-03): qualquer saída de "ligada" (fecho, keepalive, Wi-Fi)
    // descarta o pedido em curso, sem envios.
    if (estava_ligada && !maquina.ligada()) {
        estava_ligada = false;
        if (!pedido.livre()) {
            log_w("Pedido %ld: ligacao perdida, pedido descartado", static_cast<long>(pedido.pedido()));
        }
        executarPedido(pedido.ligacaoPerdida(millis()));
    }
    estava_ligada = maquina.ligada();

    if (maquina.estado() != mostrado) {
        mostrado = maquina.estado();
        mostrar(MensagemEcra::dePonte(mostrado));
    }
    if (maquina.aEsperar() && !estava_a_esperar) {
        log_i("Ponte: nova tentativa daqui a %lu s",
              static_cast<unsigned long>(maquina.esperaMs() / 1000));
    }
    estava_a_esperar = maquina.aEsperar();
}

void tratar(const logica::EventoPonte& evento) {
    executar(maquina.tratarEvento(evento, millis()));
    acompanhar();
}

void tratarTexto(const char* json, size_t tamanho) {
    // Estática: com a resposta tem mais de 2 KB, e só esta tarefa a usa.
    static logica::MensagemPonte m;
    m = logica::interpretarMensagem(json, tamanho);
    bool do_pedido = false;
    switch (m.tipo) {
        case logica::TipoMensagem::BemVindo:
            log_i("Ponte: bem_vindo (versao %ld)", static_cast<long>(m.versao));
            break;
        case logica::TipoMensagem::Eco:
            log_i("Ponte: eco recebido (%u bytes)", static_cast<unsigned>(strlen(m.texto)));
            break;
        case logica::TipoMensagem::Erro:
            if (m.pedido != logica::SEM_PEDIDO) {
                log_w("Pedido %ld: erro '%s'", static_cast<long>(m.pedido), m.codigo);
                do_pedido = true;
            } else if (m.id != logica::SEM_ID) {
                log_w("Ponte: erro '%s' (id %ld)", m.codigo, static_cast<long>(m.id));
            } else {
                log_w("Ponte: erro '%s'", m.codigo);
            }
            // Antes de bem_vindo, o erro anuncia o código do fecho que vem a seguir.
            if (!maquina.ligada()) {
                fecho_anunciado = logica::fechoAnunciadoPorErro(m.codigo);
            }
            break;
        case logica::TipoMensagem::Estado:
            log_i("Pedido %ld: a transcrever", static_cast<long>(m.pedido));
            do_pedido = true;
            break;
        case logica::TipoMensagem::Transcricao:
            // O texto não vai para o registo, só o tamanho e a língua.
            log_i("Pedido %ld: transcricao (%s, %u bytes), a pensar", static_cast<long>(m.pedido),
                  m.lingua == logica::Lingua::En ? "en" : "pt", static_cast<unsigned>(strlen(m.texto)));
            do_pedido = true;
            break;
        case logica::TipoMensagem::Resposta:
            // Como na transcrição, o texto não vai para o registo.
            log_i("Pedido %ld: resposta (%u bytes)", static_cast<long>(m.pedido),
                  static_cast<unsigned>(strlen(m.texto)));
            do_pedido = true;
            break;
        case logica::TipoMensagem::ConversaReiniciada:
            log_i("Conversa: conversa_reiniciada (id %ld)", static_cast<long>(m.id));
            break;
        case logica::TipoMensagem::Pong:
            break;
        case logica::TipoMensagem::Desconhecida:
            log_i("Ponte: tipo desconhecido, ignorado");
            break;
        case logica::TipoMensagem::Invalida:
            log_w("Ponte: mensagem invalida, ignorada");
            break;
    }

    tratar(logica::EventoPonte::mensagemRecebida(m.tipo));
    if (!maquina.ligada()) {
        return;
    }
    // Mensagens de um pedido que já terminou (p. ex. pedido_invalido de um
    // audio_fim atrasado) não mudam nada: a máquina ignora-as.
    if (do_pedido) {
        const bool estava_ativo = pedido.pedidoAtivo() && m.pedido == pedido.pedido();
        executarPedido(pedido.mensagem(m, millis()));
        if (!estava_ativo) {
            log_i("Pedido %ld: mensagem ignorada (nao e o pedido em curso)", static_cast<long>(m.pedido));
        }
    } else if (m.tipo == logica::TipoMensagem::ConversaReiniciada ||
               (m.tipo == logica::TipoMensagem::Erro && m.id != logica::SEM_ID)) {
        // Resposta ao reinício da conversa (secção 9.1); outro `id` ignora-se.
        const bool esperado = pedido.reinicioPendente();
        executarPedido(pedido.mensagem(m, millis()));
        if (!esperado || pedido.reinicioPendente()) {
            log_i("Conversa: resposta ignorada (id %ld nao e o do reinicio)", static_cast<long>(m.id));
        }
    }
}

// Corre dentro de ws.loop() ou ws.disconnect(), nesta tarefa.
void aoEventoWs(WStype_t tipo, uint8_t* dados, size_t tamanho) {
    if (a_desligar) {
        return;
    }
    switch (tipo) {
        case WStype_CONNECTED:
            log_i("Ponte: WebSocket aberto");
            tratar(logica::EventoPonte::de(logica::EventoPonte::Tipo::Aberta));
            break;
        case WStype_TEXT:
            tratarTexto(reinterpret_cast<const char*>(dados), tamanho);
            break;
        case WStype_BIN:
            log_w("Ponte: frame binario ignorado");  // o áudio da resposta só na Fase 5
            break;
        case WStype_DISCONNECTED:
            // A biblioteca não dá o código do fecho; 4001 e 4002 deduzem-se do
            // `erro` que os precede (PROTOCOLO.md, secção 7).
            if (fecho_anunciado != logica::FECHO_DESCONHECIDO) {
                log_i("Ponte: ligacao fechada (codigo %u)", fecho_anunciado);
            } else {
                log_i("Ponte: ligacao fechada ou recusada");
            }
            tratar(logica::EventoPonte::fechada(fecho_anunciado));
            fecho_anunciado = logica::FECHO_DESCONHECIDO;
            break;
        default:
            break;
    }
}

void tratarAviso(const AvisoPonte& aviso) {
    using logica::EventoPonte;
    switch (aviso.tipo) {
        case AvisoPonte::Tipo::WifiLigado:
            tentativa = 0;
            tratar(EventoPonte::de(EventoPonte::Tipo::WifiLigado));
            break;
        case AvisoPonte::Tipo::WifiPerdido:
            tratar(EventoPonte::de(EventoPonte::Tipo::WifiPerdido));
            break;
        case AvisoPonte::Tipo::Gesto:
            if (aviso.gesto == logica::Gesto::PrincipalCarregado) {
                const logica::AcoesPedido acoes = pedido.carregar(maquina.ligada(), millis());
                if (acoes.n == 0) {
                    // Regra 13 (sem ponte) ou regra 3 e 9.3.4 (pedido ou reinício por terminar).
                    log_i("Pedido: botao ignorado (%s)",
                          maquina.ligada() ? "pedido ou reinicio por terminar" : "ponte nao ligada");
                }
                executarPedido(acoes);
            } else if (aviso.gesto == logica::Gesto::PrincipalLargado) {
                executarPedido(pedido.largar(millis()));
            } else if (aviso.gesto == logica::Gesto::SecundarioCurto) {
                // Página seguinte da resposta; sem resposta no ecrã não faz nada (9.4).
                if (pedido.secundarioCurto(millis())) {
                    log_i("Resposta: pagina %u/%u", pedido.pagina() + 1u, static_cast<unsigned>(pedido.paginas()));
                }
            } else if (aviso.gesto == logica::Gesto::SecundarioLongo) {
                const logica::AcoesPedido acoes = pedido.secundarioLongo(maquina.ligada(), millis());
                if (acoes.n == 0) {
                    log_i("Conversa: reinicio ignorado (%s)",
                          maquina.ligada() ? "ocupado" : "ponte nao ligada");
                }
                executarPedido(acoes);
            }
            break;
        case AvisoPonte::Tipo::FilaAudioCheia:
            if (pedido.aGravar() && aviso.captura == pedido.captura()) {
                log_w("Pedido: fila de audio cheia, pedido descartado");
            }
            executarPedido(pedido.filaCheia(aviso.captura, millis()));
            break;
    }
}

void tarefaPonte(void*) {
    config = carregarConfigPonte();
    const bool tem_token = logica::tokenComTamanhoValido(config.token);
    if (!tem_token) {
        log_w("Ponte: sem token valido (32 a 64 caracteres) na NVS");
    }
    log_i("Ponte: host na NVS '%s', porta %u", config.host, config.porta);

    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    logica::formarDispositivo(mac, dispositivo, sizeof(dispositivo));
    log_i("Ponte: dispositivo %s", dispositivo);

    maquina.configurar(tem_token, config.host);
    pedido.configurarPaginas(RESPOSTA_COLUNAS, RESPOSTA_LINHAS);
    ws.onEvent(aoEventoWs);
    ws.setReconnectInterval(logica::PONTE_RELIGACAO_BIBLIOTECA_MS);

    for (;;) {
        // A espera na fila marca o ritmo; os avisos chegam logo.
        AvisoPonte aviso;
        if (xQueueReceive(filas.ponte, &aviso, pdMS_TO_TICKS(PERIODO_VERIFICACAO_MS)) == pdTRUE) {
            tratarAviso(aviso);
        }
        // Fora de uma ligação, a biblioteca não corre: assim não religa sozinha.
        // Dentro dela, o intervalo de religação impede uma 2.ª ligação TCP.
        if (maquina.socketAtivo()) {
            ws.loop();
        }
        // Os blocos gravados entretanto (um a cada 100 ms) saem já.
        tratarBlocos();
        executar(maquina.avancar(millis()));
        acompanhar();
        {
            // Tempos limite (130 s, 70 s, 5 s do reinício) e fim do "Ocupado".
            const bool esperava = pedido.aEsperar();
            const bool pensava = pedido.aPensar();
            const bool reiniciava = pedido.reinicioPendente();
            const int32_t numero = pedido.pedido();
            executarPedido(pedido.avancar(millis()));
            if (esperava && pedido.livre()) {
                log_w("Pedido %ld: sem %s em %lu s, cancelado", static_cast<long>(numero),
                      pensava ? "resposta" : "transcricao",
                      static_cast<unsigned long>(
                          (pensava ? logica::PEDIDO_LIMITE_RESPOSTA_MS : logica::PEDIDO_LIMITE_TERMINAL_MS) / 1000));
            }
            if (reiniciava && !pedido.reinicioPendente()) {
                log_w("Conversa: sem conversa_reiniciada em %lu s",
                      static_cast<unsigned long>(logica::PEDIDO_LIMITE_REINICIO_MS / 1000));
            }
        }
        mostrarPedido();
    }
}

}  // namespace

bool iniciarTarefaPonte(const FilasPonte& filas_) {
    filas = filas_;
    lugares = static_cast<BlocoAudio*>(
        heap_caps_malloc(logica::PEDIDO_PENDENTES_MAX * sizeof(BlocoAudio), MALLOC_CAP_SPIRAM));
    if (lugares == nullptr) {
        return false;
    }
    return xTaskCreate(tarefaPonte, "ponte", 12288, nullptr, 2, nullptr) == pdPASS;
}
