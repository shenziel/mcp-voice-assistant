// Arranque: prepara a placa, cria a fila do ecrã e lança as tarefas.
#include <M5Unified.h>

#include "mensagens.h"
#include "tarefa_ecra.h"
#include "tarefa_entrada.h"
#include "tarefa_wifi.h"

namespace {
constexpr UBaseType_t TAMANHO_FILA_ECRA = 16;
}

void setup() {
    auto config = M5.config();
    config.serial_baudrate = 115200;
    config.output_power = false;  // sem 5 V nas portas externas
    // Ainda sem uso nesta fase: menos tráfego no barramento I2C.
    config.internal_imu = false;
    config.internal_mic = false;
    config.internal_spk = false;

    // Corre antes de haver tarefas, por isso pode tocar em todos os periféricos.
    M5.begin(config);
    Serial.setTxTimeoutMs(0);  // sem computador ligado, o registo não bloqueia

    const QueueHandle_t fila_ecra = xQueueCreate(TAMANHO_FILA_ECRA, sizeof(MensagemEcra));
    if (fila_ecra == nullptr || !iniciarTarefaEcra(fila_ecra) || !iniciarTarefaWifi(fila_ecra) ||
        !iniciarTarefaEntrada(fila_ecra)) {
        log_e("Sem memoria para arrancar");
        abort();
    }
}

void loop() {
    vTaskDelete(nullptr);  // o trabalho é todo feito nas outras tarefas
}
