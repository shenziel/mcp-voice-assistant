#include "tarefa_ponte.h"

#include <Arduino.h>
#include <ESPmDNS.h>
#include <WebSocketsClient.h>
#include <esp_mac.h>

#include "config_ponte.h"

namespace {

constexpr uint32_t PERIODO_VERIFICACAO_MS = 10;  // ritmo de ws.loop()
constexpr uint32_t LIMITE_MDNS_MS = 2000;
constexpr char NOME_MDNS[] = "ponte";  // ponte.local
constexpr char CAMINHO[] = "/ws";
constexpr char VERSAO_FIRMWARE[] = "0.2.0";
constexpr size_t TAMANHO_ENVIO = 384;  // cabe um eco de 256 bytes com escapes simples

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
QueueHandle_t fila_ecra = nullptr;
QueueHandle_t fila_ponte = nullptr;
ClientePonte ws;
logica::MaquinaPonte maquina;
ConfigPonte config;
char dispositivo[logica::TAMANHO_DISPOSITIVO];
bool mdns_iniciado = false;
bool a_desligar = false;    // ignora os eventos que nós próprios provocamos
uint16_t fecho_anunciado = logica::FECHO_DESCONHECIDO;
uint32_t tentativa = 0;
int32_t contador_eco = 0;
int32_t contador_ping = 0;

void tratar(const logica::EventoPonte& evento);

void mostrar(const MensagemEcra& mensagem) {
    // Espera por espaço: um estado perdido deixaria o ecrã errado.
    xQueueSend(fila_ecra, &mensagem, portMAX_DELAY);
}

const char* nomeOrigem(logica::OrigemEndereco origem) {
    return origem == logica::OrigemEndereco::Mdns ? "via mDNS" : "via NVS";
}

void enviar(const char* json, size_t tamanho) {
    if (tamanho == 0 || !ws.sendTXT(json, tamanho)) {
        log_w("Ponte: envio falhou");
    }
}

void enviarEco(const char* texto, int32_t id) {
    char json[TAMANHO_ENVIO];
    enviar(json, logica::construirEco(json, sizeof(json), texto, id));
    log_i("Ponte: eco enviado \"%s\"", texto);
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
    const logica::MensagemPonte m = logica::interpretarMensagem(json, tamanho);
    switch (m.tipo) {
        case logica::TipoMensagem::BemVindo:
            log_i("Ponte: bem_vindo (versao %ld)", static_cast<long>(m.versao));
            break;
        case logica::TipoMensagem::Eco:
            log_i("Ponte: eco recebido \"%s\"", m.texto);
            mostrar(MensagemEcra::deEco(m.texto));
            break;
        case logica::TipoMensagem::Erro:
            log_w("Ponte: erro '%s'", m.codigo);
            // Antes de bem_vindo, o erro anuncia o código do fecho que vem a seguir.
            if (!maquina.ligada()) {
                fecho_anunciado = logica::fechoAnunciadoPorErro(m.codigo);
            }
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

    const bool estava_ligada = maquina.ligada();
    tratar(logica::EventoPonte::mensagemRecebida(m.tipo));
    if (!estava_ligada && maquina.ligada()) {
        enviarEco("ola", logica::SEM_ID);  // eco de teste da Fase 2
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
            log_w("Ponte: frame binario ignorado");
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
            if (aviso.gesto != logica::Gesto::SecundarioCurto) {
                break;
            }
            if (!maquina.ligada()) {
                log_i("Ponte: eco de teste ignorado, ponte nao ligada");
                break;
            }
            contador_eco = contador_eco == INT32_MAX ? 1 : contador_eco + 1;
            char texto[24];
            snprintf(texto, sizeof(texto), "teste %ld", static_cast<long>(contador_eco));
            enviarEco(texto, contador_eco);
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
    ws.onEvent(aoEventoWs);
    ws.setReconnectInterval(logica::PONTE_RELIGACAO_BIBLIOTECA_MS);

    for (;;) {
        // A espera na fila marca o ritmo; os avisos chegam logo.
        AvisoPonte aviso;
        if (xQueueReceive(fila_ponte, &aviso, pdMS_TO_TICKS(PERIODO_VERIFICACAO_MS)) == pdTRUE) {
            tratarAviso(aviso);
        }
        // Fora de uma ligação, a biblioteca não corre: assim não religa sozinha.
        // Dentro dela, o intervalo de religação impede uma 2.ª ligação TCP.
        if (maquina.socketAtivo()) {
            ws.loop();
        }
        executar(maquina.avancar(millis()));
        acompanhar();
    }
}

}  // namespace

bool iniciarTarefaPonte(QueueHandle_t fila_ecra_, QueueHandle_t fila_ponte_) {
    fila_ecra = fila_ecra_;
    fila_ponte = fila_ponte_;
    return xTaskCreate(tarefaPonte, "ponte", 8192, nullptr, 2, nullptr) == pdPASS;
}
