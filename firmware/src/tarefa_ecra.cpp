#include "tarefa_ecra.h"

#include <M5Unified.h>

namespace {

constexpr int32_t MARGEM = 8;
constexpr int32_t LINHA_BATERIA_Y = 8;
constexpr int32_t LINHA_WIFI_Y = 48;
constexpr int32_t LINHA_GESTO_Y = 96;

// Os tipos de letra usados só têm ASCII, por isso os textos não levam acentos.
void desenharLinha(int32_t y, const char* texto, uint32_t cor) {
    M5.Display.setTextColor(cor, TFT_BLACK);
    // O preenchimento apaga o resto da linha sem a piscar.
    M5.Display.setTextPadding(M5.Display.width() - 2 * MARGEM);
    M5.Display.drawString(texto, MARGEM, y);
}

void desenharBateria(int8_t percentagem) {
    char texto[20];
    if (percentagem == BATERIA_DESCONHECIDA) {
        snprintf(texto, sizeof(texto), "Bateria: --%%");
    } else {
        snprintf(texto, sizeof(texto), "Bateria: %d%%", percentagem);
    }
    desenharLinha(LINHA_BATERIA_Y, texto, TFT_WHITE);
}

void desenharWifi(logica::EstadoWifi estado) {
    switch (estado) {
        case logica::EstadoWifi::ALigar:
            desenharLinha(LINHA_WIFI_Y, "Wi-Fi: A ligar", TFT_YELLOW);
            break;
        case logica::EstadoWifi::SemRede:
            desenharLinha(LINHA_WIFI_Y, "Wi-Fi: Sem rede", TFT_RED);
            break;
        case logica::EstadoWifi::Ligado:
            desenharLinha(LINHA_WIFI_Y, "Wi-Fi: Ligado", TFT_GREEN);
            break;
    }
}

void desenharGesto(logica::Gesto gesto) {
    switch (gesto) {
        case logica::Gesto::PrincipalCarregado:
            desenharLinha(LINHA_GESTO_Y, "Botao A: carregado", TFT_CYAN);
            break;
        case logica::Gesto::PrincipalLargado:
            desenharLinha(LINHA_GESTO_Y, "Botao A: largado", TFT_CYAN);
            break;
        case logica::Gesto::SecundarioCurto:
            desenharLinha(LINHA_GESTO_Y, "Botao B: curto", TFT_CYAN);
            break;
        case logica::Gesto::SecundarioLongo:
            desenharLinha(LINHA_GESTO_Y, "Botao B: longo", TFT_CYAN);
            break;
        case logica::Gesto::Nenhum:
            break;
    }
}

void tarefaEcra(void* parametro) {
    const auto fila_ecra = static_cast<QueueHandle_t>(parametro);

    M5.Display.setRotation(1);  // horizontal, 240 x 135
    M5.Display.fillScreen(TFT_BLACK);
    M5.Display.setFont(&fonts::FreeSans12pt7b);
    M5.Display.setTextDatum(top_left);
    desenharBateria(BATERIA_DESCONHECIDA);

    for (;;) {
        MensagemEcra mensagem;
        xQueueReceive(fila_ecra, &mensagem, portMAX_DELAY);
        switch (mensagem.tipo) {
            case MensagemEcra::Tipo::Gesto:
                desenharGesto(mensagem.gesto);
                break;
            case MensagemEcra::Tipo::Bateria:
                desenharBateria(mensagem.bateria);
                break;
            case MensagemEcra::Tipo::Wifi:
                desenharWifi(mensagem.wifi);
                break;
        }
    }
}

}  // namespace

bool iniciarTarefaEcra(QueueHandle_t fila_ecra) {
    return xTaskCreate(tarefaEcra, "ecra", 8192, fila_ecra, 1, nullptr) == pdPASS;
}
