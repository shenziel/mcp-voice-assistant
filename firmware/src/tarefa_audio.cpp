#include "tarefa_audio.h"

#include <M5Unified.h>
#include <captura_audio.h>
#include <esp_heap_caps.h>

#include <atomic>
#include <cstdlib>

namespace {

constexpr UBaseType_t TAMANHO_FILA_ORDENS = 8;
// Dois buffers chegam: enquanto um enche, o outro é entregue e volta a ser
// pedido, sempre antes de o primeiro acabar (100 ms), por isso a gravação é contínua.
constexpr size_t NUMERO_BUFFERS = logica::CAPTURA_BUFFERS;
// Cada buffer só é pedido de novo depois de o seu aviso ser tratado, por isso
// nunca há mais avisos por tratar do que buffers: esta fila nunca transborda.
constexpr UBaseType_t TAMANHO_FILA_PRONTOS = NUMERO_BUFFERS;
// A tarefa interna do M5.Mic lê o I2S; fica acima das nossas para o DMA nunca transbordar.
constexpr uint8_t PRIORIDADE_TAREFA_MIC = 5;

QueueHandle_t fila_ordens = nullptr;   // EventoAudio, da tarefa da ponte
QueueHandle_t fila_prontos = nullptr;  // size_t (índice do buffer), do microfone
QueueSetHandle_t conjunto = nullptr;   // espera pelas duas filas ao mesmo tempo
QueueHandle_t fila_blocos = nullptr;
QueueHandle_t fila_ponte = nullptr;
BlocoAudio* buffers[NUMERO_BUFFERS] = {};  // em PSRAM; o microfone escreve em dados
BlocoAudio* marcador = nullptr;            // em PSRAM; só o cabeçalho é usado
logica::CapturaAudio captura;              // só esta tarefa lhe toca
// Defesa: se um aviso do microfone se perdesse, o buffer ficava preso.
std::atomic<bool> aviso_perdido{false};

// Corre na tarefa interna do M5.Mic: só põe o índice na fila, sem esperar.
void aoBufferPronto(void*, void* dados, size_t) {
    for (size_t i = 0; i < NUMERO_BUFFERS; ++i) {
        if (buffers[i] != nullptr && buffers[i]->dados == dados) {
            if (xQueueSend(fila_prontos, &i, 0) != pdTRUE) {
                aviso_perdido.store(true);
            }
            return;
        }
    }
}

void avisarFilaCheia(uint32_t numero) {
    const auto aviso = AvisoPonte::deFilaCheia(numero);
    if (xQueueSend(fila_ponte, &aviso, pdMS_TO_TICKS(50)) != pdTRUE) {
        log_e("Audio: aviso de fila cheia perdido");
    }
}

void pedir(size_t indice) {
    // À taxa atual (16 kHz, a do arranque): assim record() não reconfigura o
    // I2S nem toca no codec, e o barramento I2C interno fica livre.
    if (!M5.Mic.record(buffers[indice]->dados, AMOSTRAS_BLOCO)) {
        log_e("Audio: o microfone recusou o pedido");
        const uint32_t numero = captura.capturaAtual();
        captura.pedidoRecusado(indice);
        avisarFilaCheia(numero);  // a ponte descarta o pedido (regra 12)
    }
}

uint16_t pico(const int16_t* dados, size_t n) {
    int32_t maior = 0;
    for (size_t i = 0; i < n; ++i) {
        const int32_t v = std::abs(static_cast<int32_t>(dados[i]));
        maior = v > maior ? v : maior;
    }
    return static_cast<uint16_t>(maior);
}

// O marcador vai pela mesma fila, por isso chega depois de todos os blocos
// da captura `numero`.
void enviarFim(uint32_t numero) {
    marcador->tipo = BlocoAudio::Tipo::Fim;
    marcador->amostras = 0;
    marcador->pico = 0;
    marcador->captura = numero;
    if (xQueueSend(fila_blocos, marcador, 0) != pdTRUE) {
        avisarFilaCheia(numero);  // a fila está cheia: o pedido cai na mesma
    }
}

void bufferPronto(size_t indice) {
    const logica::DecisaoBuffer d = captura.bufferPronto(indice);
    bool enviado = true;
    if (d.enviar) {
        BlocoAudio& bloco = *buffers[indice];
        bloco.tipo = BlocoAudio::Tipo::Dados;
        bloco.amostras = AMOSTRAS_BLOCO;  // a máquina do pedido corta aos 30 s
        bloco.captura = d.captura_dados;
        bloco.pico = pico(bloco.dados, AMOSTRAS_BLOCO);
        // Sem esperar: se a ponte não tira os blocos a tempo, o pedido cai (regra 12).
        if (xQueueSend(fila_blocos, &bloco, 0) != pdTRUE) {
            enviado = false;
            log_w("Audio: fila de audio cheia (2 s), captura %lu parada",
                  static_cast<unsigned long>(d.captura_dados));
            captura.falhou(d.captura_dados);
            avisarFilaCheia(d.captura_dados);
        }
    }
    // Nunca um fim depois de um bloco perdido: o pedido é cancelado.
    if (d.enviar_fim && enviado) {
        enviarFim(d.captura_fim);
    }
    if (d.pedir_de_novo && captura.emUso(indice)) {
        pedir(indice);
    }
}

void tratarOrdem(const EventoAudio& ordem) {
    switch (ordem.tipo) {
        case EventoAudio::Tipo::Iniciar: {
            log_d("Audio: captura %lu", static_cast<unsigned long>(ordem.captura));
            size_t livres[NUMERO_BUFFERS];
            const size_t n = captura.iniciar(ordem.captura, livres, NUMERO_BUFFERS);
            for (size_t k = 0; k < n; ++k) {
                if (captura.aCapturar()) {
                    pedir(livres[k]);
                } else {
                    captura.pedidoRecusado(livres[k]);  // não chegou a ser pedido: fica livre
                }
            }
            break;
        }
        case EventoAudio::Tipo::Parar: {
            const logica::FimImediato f = captura.parar(ordem.captura);
            if (f.enviar_fim) {
                enviarFim(f.captura);
            }
            break;
        }
    }
}

void tarefaAudio(void*) {
    for (;;) {
        const QueueSetMemberHandle_t pronta = xQueueSelectFromSet(conjunto, portMAX_DELAY);
        if (pronta == fila_prontos) {
            size_t indice;
            if (xQueueReceive(fila_prontos, &indice, 0) == pdTRUE) {
                bufferPronto(indice);
            }
        } else if (pronta == fila_ordens) {
            EventoAudio ordem;
            if (xQueueReceive(fila_ordens, &ordem, 0) == pdTRUE) {
                tratarOrdem(ordem);
            }
        }
        // Não devia acontecer (ver TAMANHO_FILA_PRONTOS). Se acontecer, a captura
        // em curso teria um buraco: é cancelada, nunca enviada com falhas (regra 12).
        if (aviso_perdido.exchange(false)) {
            log_e("Audio: aviso do microfone perdido");
            if (captura.aCapturar()) {
                const uint32_t numero = captura.capturaAtual();
                captura.falhou(numero);
                avisarFilaCheia(numero);
            }
        }
    }
}

}  // namespace

bool prepararMicrofone() {
    auto cfg = M5.Mic.config();
    // Pinos, porta I2S e codec vêm do M5Unified para a M5StickS3 (iguais aos da
    // documentação oficial: MCLK G18, BCLK G17, LRCK G15, dados G16; ES8311 em 0x18).
    cfg.sample_rate = logica::AUDIO_TAXA;
    cfg.task_priority = PRIORIDADE_TAREFA_MIC;
    M5.Mic.config(cfg);
    M5.Mic.setBufferReleaseCallback(nullptr, aoBufferPronto);
    // Arranca já: o ES8311 precisa de cerca de 1 s depois de ligado e assim a
    // configuração pelo I2C acontece antes de haver outras tarefas.
    return M5.Mic.begin();
}

QueueHandle_t iniciarTarefaAudio(QueueHandle_t fila_blocos_, QueueHandle_t fila_ponte_) {
    fila_blocos = fila_blocos_;
    fila_ponte = fila_ponte_;
    // Os buffers existem antes da fila de prontos: o callback só os compara.
    for (auto& b : buffers) {
        b = static_cast<BlocoAudio*>(heap_caps_malloc(sizeof(BlocoAudio), MALLOC_CAP_SPIRAM));
        if (b == nullptr) {
            return nullptr;
        }
    }
    marcador = static_cast<BlocoAudio*>(heap_caps_malloc(sizeof(BlocoAudio), MALLOC_CAP_SPIRAM));
    fila_ordens = xQueueCreate(TAMANHO_FILA_ORDENS, sizeof(EventoAudio));
    fila_prontos = xQueueCreate(TAMANHO_FILA_PRONTOS, sizeof(size_t));
    conjunto = xQueueCreateSet(TAMANHO_FILA_ORDENS + TAMANHO_FILA_PRONTOS);
    if (marcador == nullptr || fila_ordens == nullptr || fila_prontos == nullptr || conjunto == nullptr ||
        xQueueAddToSet(fila_ordens, conjunto) != pdPASS || xQueueAddToSet(fila_prontos, conjunto) != pdPASS) {
        return nullptr;
    }
    if (xTaskCreate(tarefaAudio, "audio", 4096, nullptr, 4, nullptr) != pdPASS) {
        return nullptr;
    }
    return fila_ordens;
}
