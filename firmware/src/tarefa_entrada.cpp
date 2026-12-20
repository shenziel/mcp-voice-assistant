#include "tarefa_entrada.h"

#include <M5Unified.h>

namespace {

constexpr uint32_t PERIODO_LEITURA_MS = 10;
constexpr uint32_t PERIODO_BATERIA_MS = 10000;
constexpr uint32_t ESPERA_FILA_PONTE_MS = 20;

QueueHandle_t fila_ponte = nullptr;

void enviar(QueueHandle_t fila, const MensagemEcra& mensagem) {
    // Sem esperar: um ecrã ocupado não pode atrasar a leitura dos botões.
    if (xQueueSend(fila, &mensagem, 0) != pdTRUE) {
        log_w("Fila do ecra cheia: mensagem perdida");
    }
}

const char* nomeGesto(logica::Gesto gesto) {
    switch (gesto) {
        case logica::Gesto::PrincipalCarregado: return "botao A carregado";
        case logica::Gesto::PrincipalLargado: return "botao A largado";
        case logica::Gesto::SecundarioCurto: return "botao B curto";
        case logica::Gesto::SecundarioLongo: return "botao B longo";
        case logica::Gesto::Nenhum: break;
    }
    return "";
}

void tratarGesto(logica::Gesto gesto) {
    if (gesto == logica::Gesto::Nenhum) {
        return;
    }
    log_i("Entrada: %s", nomeGesto(gesto));
    // Todos os gestos vão para a ponte: o principal grava, o secundário muda de
    // página ou reinicia a conversa (PROTOCOLO.md secção 9.4, RF-DIS-11).
    // Um "largado" perdido deixava a gravação a correr até aos 30 s: espera um
    // pouco por espaço (a tarefa da ponte esvazia a fila a cada 10 ms).
    const auto aviso = AvisoPonte::deGesto(gesto);
    if (xQueueSend(fila_ponte, &aviso, pdMS_TO_TICKS(ESPERA_FILA_PONTE_MS)) != pdTRUE) {
        log_w("Fila da ponte cheia: gesto perdido");
    }
}

void tarefaEntrada(void* parametro) {
    const auto fila_ecra = static_cast<QueueHandle_t>(parametro);
    logica::DetetorGestos detetor;
    uint32_t ultima_bateria_ms = millis() - PERIODO_BATERIA_MS;  // lê logo à partida
    TickType_t ultimo_despertar = xTaskGetTickCount();

    for (;;) {
        M5.update();
        const uint32_t agora = millis();

        const auto gestos = detetor.atualizar(M5.BtnA.isPressed(), M5.BtnB.isPressed(), agora);
        tratarGesto(gestos.principal);
        tratarGesto(gestos.secundario);

        if (agora - ultima_bateria_ms >= PERIODO_BATERIA_MS) {
            ultima_bateria_ms = agora;
            const int32_t nivel = M5.Power.getBatteryLevel();  // negativo se falhar
            const bool valido = nivel >= 0 && nivel <= 100;
            enviar(fila_ecra, MensagemEcra::deBateria(valido ? static_cast<int8_t>(nivel)
                                                             : BATERIA_DESCONHECIDA));
        }
        vTaskDelayUntil(&ultimo_despertar, pdMS_TO_TICKS(PERIODO_LEITURA_MS));
    }
}

}  // namespace

bool iniciarTarefaEntrada(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte_) {
    fila_ponte = fila_ponte_;
    return xTaskCreate(tarefaEntrada, "entrada", 4096, fila_ecra, 3, nullptr) == pdPASS;
}
