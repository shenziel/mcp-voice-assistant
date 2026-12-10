#include "tarefa_entrada.h"

#include <M5Unified.h>

namespace {

constexpr uint32_t PERIODO_LEITURA_MS = 10;
constexpr uint32_t PERIODO_BATERIA_MS = 10000;

void enviar(QueueHandle_t fila, const MensagemEcra& mensagem) {
    // Sem esperar: um ecrã ocupado não pode atrasar a leitura dos botões.
    if (xQueueSend(fila, &mensagem, 0) != pdTRUE) {
        log_w("Fila do ecra cheia: mensagem perdida");
    }
}

void enviarGesto(QueueHandle_t fila, logica::Gesto gesto) {
    if (gesto != logica::Gesto::Nenhum) {
        enviar(fila, MensagemEcra::deGesto(gesto));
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
        enviarGesto(fila_ecra, gestos.principal);
        enviarGesto(fila_ecra, gestos.secundario);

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

bool iniciarTarefaEntrada(QueueHandle_t fila_ecra) {
    return xTaskCreate(tarefaEntrada, "entrada", 4096, fila_ecra, 3, nullptr) == pdPASS;
}
