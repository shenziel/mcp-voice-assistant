// Arranque: prepara a placa, cria as filas e lança as tarefas.
#include <M5Unified.h>
#include <esp_heap_caps.h>
#include <freertos/idf_additions.h>

#include "mensagens.h"
#include "tarefa_audio.h"
#include "tarefa_ecra.h"
#include "tarefa_entrada.h"
#include "tarefa_ponte.h"
#include "tarefa_wifi.h"

namespace {
constexpr UBaseType_t TAMANHO_FILA_ECRA = 16;
constexpr UBaseType_t TAMANHO_FILA_PONTE = 16;
}

void setup() {
    auto config = M5.config();
    config.serial_baudrate = 115200;
    config.output_power = false;  // sem 5 V nas portas externas
    // Ainda sem uso nesta fase: menos tráfego no barramento I2C.
    config.internal_imu = false;
    // Microfone (Fase 3, RF-DIS-01). O altifalante fica desligado até à Fase 5:
    // partilha o codec ES8311 e os sinais BCLK/LRCK/MCLK do I2S com o microfone.
    config.internal_mic = true;
    config.internal_spk = false;

    // Corre antes de haver tarefas, por isso pode tocar em todos os periféricos.
    M5.begin(config);
    Serial.setTxTimeoutMs(0);  // sem computador ligado, o registo não bloqueia

    // Também antes das tarefas: configura o ES8311 pelo I2C interno, que depois
    // passa a ser só da tarefa de entrada (M5.update e M5.Power).
    if (!prepararMicrofone()) {
        log_e("Microfone nao arrancou: os pedidos vao falhar com 'Repete o pedido'");
    }

    const QueueHandle_t fila_ecra = xQueueCreate(TAMANHO_FILA_ECRA, sizeof(MensagemEcra));
    const QueueHandle_t caixa_pedido = xQueueCreate(1, sizeof(TextoPedido));
    const QueueHandle_t fila_ponte = xQueueCreate(TAMANHO_FILA_PONTE, sizeof(AvisoPonte));
    // 2 s de áudio (64 KB) em PSRAM; só tarefas lhe tocam, nunca interrupções.
    const QueueHandle_t fila_blocos =
        xQueueCreateWithCaps(BLOCOS_FILA_AUDIO, sizeof(BlocoAudio), MALLOC_CAP_SPIRAM);
    if (fila_ecra == nullptr || caixa_pedido == nullptr || fila_ponte == nullptr || fila_blocos == nullptr) {
        // Sem PSRAM (p. ex. tipo de memória errado em platformio.ini) a fila de áudio falha aqui.
        log_e("Sem memoria para as filas (PSRAM livre: %u bytes)",
              static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)));
        abort();
    }
    const QueueHandle_t fila_audio = iniciarTarefaAudio(fila_blocos, fila_ponte);
    const FilasPonte filas{fila_ecra, caixa_pedido, fila_ponte, fila_blocos, fila_audio};
    if (fila_audio == nullptr || !iniciarTarefaEcra(fila_ecra, caixa_pedido) || !iniciarTarefaPonte(filas) ||
        !iniciarTarefaWifi(fila_ecra, fila_ponte) || !iniciarTarefaEntrada(fila_ecra, fila_ponte)) {
        log_e("Sem memoria para arrancar");
        abort();
    }
    log_i("Memoria livre: %u bytes internos, %u bytes de PSRAM",
          static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL)),
          static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)));
}

void loop() {
    vTaskDelete(nullptr);  // o trabalho é todo feito nas outras tarefas
}
