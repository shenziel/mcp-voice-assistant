#include "tarefa_wifi.h"

#include <WiFi.h>

// Credenciais (RF-CFG-08): só de secrets.h, nunca no código nem no registo.
#if __has_include("secrets.h")
#include "secrets.h"
#else
#warning "include/secrets.h nao existe: o Wi-Fi fica em 'Sem rede' (ver secrets.example.h)"
#define WIFI_SSID ""
#define WIFI_PASSWORD ""
#endif

namespace {

constexpr UBaseType_t TAMANHO_FILA_EVENTOS = 16;
constexpr uint32_t PERIODO_VERIFICACAO_MS = 100;

QueueHandle_t fila_eventos = nullptr;
QueueHandle_t fila_ponte = nullptr;

// Corre na tarefa de eventos do Arduino: só põe o evento na fila.
void aoEventoWifi(arduino_event_id_t id) {
    logica::EventoWifi evento;
    switch (id) {
        case ARDUINO_EVENT_WIFI_STA_GOT_IP:
            evento = logica::EventoWifi::IpObtido;
            break;
        case ARDUINO_EVENT_WIFI_STA_DISCONNECTED:
            evento = logica::EventoWifi::LigacaoPerdida;
            break;
        default:
            // STA_LOST_IP fica de fora: chega até 120 s atrasado e pode ser de uma
            // ligação anterior. A tarefa vê ela própria se ainda há IP.
            return;
    }
    if (xQueueSend(fila_eventos, &evento, 0) != pdTRUE) {
        // Recupera-se sozinho: pelo tempo limite da tentativa ou pela verificação do IP.
        log_w("Wi-Fi: fila cheia, evento perdido");
    }
}

void executar(logica::AcaoWifi acao) {
    switch (acao) {
        case logica::AcaoWifi::Ligar:
            log_i("Wi-Fi: nova tentativa");
            WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
            break;
        case logica::AcaoWifi::Desligar:
            // Também cancela a repetição que o Arduino faz por si na primeira falha,
            // mesmo com setAutoReconnect(false) (STA.cpp, `first_connect`). A rotina
            // dele corre antes da nossa, por isso esta ordem chega sempre depois.
            log_i("Wi-Fi: sem rede");
            WiFi.disconnect();
            break;
        case logica::AcaoWifi::Nenhuma:
            break;
    }
}

void mostrar(QueueHandle_t fila_ecra, logica::EstadoWifi estado) {
    // Espera por espaço: um estado perdido deixaria o ecrã errado.
    const auto mensagem = MensagemEcra::deWifi(estado);
    xQueueSend(fila_ecra, &mensagem, portMAX_DELAY);
}

void avisarPonte(bool ligado) {
    // Espera por espaço: a ponte tem de saber sempre se há rede.
    const auto aviso = AvisoPonte::deWifi(ligado);
    xQueueSend(fila_ponte, &aviso, portMAX_DELAY);
}

void tarefaWifi(void* parametro) {
    const auto fila_ecra = static_cast<QueueHandle_t>(parametro);
    const bool tem_credenciais = WIFI_SSID[0] != '\0';
    logica::MaquinaWifi maquina;

    // O ecrã vem primeiro: preparar o rádio demora e a linha ficaria vazia.
    const logica::AcaoWifi primeira_acao = maquina.iniciar(tem_credenciais, millis());
    logica::EstadoWifi mostrado = maquina.estado();
    mostrar(fila_ecra, mostrado);
    bool ponte_avisada = false;  // a ponte arranca a supor que não há rede

    if (tem_credenciais) {
        WiFi.persistent(false);
        WiFi.mode(WIFI_STA);
        WiFi.setAutoReconnect(false);  // só a máquina de estados religa
        WiFi.onEvent(aoEventoWifi);
    } else {
        log_w("Wi-Fi: sem credenciais");
    }

    executar(primeira_acao);

    for (;;) {
        // Trata primeiro os eventos pendentes e só depois os tempos, para que um
        // evento antigo nunca seja atribuído a uma tentativa nova.
        logica::EventoWifi evento;
        if (xQueueReceive(fila_eventos, &evento, pdMS_TO_TICKS(PERIODO_VERIFICACAO_MS)) == pdTRUE) {
            executar(maquina.tratarEvento(evento, millis()));
        } else if (maquina.estado() == logica::EstadoWifi::Ligado && !WiFi.STA.hasIP()) {
            // "Ligado" só com IP (RF-ERR-01). Não há quedas falsas depois de ligar: o
            // Arduino marca o IP antes de enviar o evento que nos pôs em "Ligado".
            executar(maquina.tratarEvento(logica::EventoWifi::IpPerdido, millis()));
        } else {
            executar(maquina.avancar(millis()));
        }

        if (maquina.estado() != mostrado) {
            mostrado = maquina.estado();
            mostrar(fila_ecra, mostrado);
        }
        const bool ligado = mostrado == logica::EstadoWifi::Ligado;
        if (ligado != ponte_avisada) {
            ponte_avisada = ligado;
            avisarPonte(ligado);
        }
    }
}

}  // namespace

bool iniciarTarefaWifi(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte_) {
    fila_ponte = fila_ponte_;
    fila_eventos = xQueueCreate(TAMANHO_FILA_EVENTOS, sizeof(logica::EventoWifi));
    return fila_eventos != nullptr &&
           xTaskCreate(tarefaWifi, "wifi", 4096, fila_ecra, 2, nullptr) == pdPASS;
}
