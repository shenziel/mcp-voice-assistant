#include "tarefa_ecra.h"

#include <M5Unified.h>

namespace {

// Cinco linhas em 240 x 135 com FreeSans9pt7b (22 px por linha).
constexpr int32_t MARGEM = 8;
constexpr int32_t LINHA_BATERIA_Y = 4;
constexpr int32_t LINHA_WIFI_Y = 30;
constexpr int32_t LINHA_PONTE_Y = 56;
constexpr int32_t LINHA_ECO_Y = 82;
constexpr int32_t LINHA_GESTO_Y = 108;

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

// RF-ERR-02: a linha fica vazia sem Wi-Fi (a linha do Wi-Fi já diz "Sem rede").
void desenharPonte(logica::EstadoPonte estado) {
    switch (estado) {
        case logica::EstadoPonte::SemWifi:
            desenharLinha(LINHA_PONTE_Y, " ", TFT_WHITE);
            break;
        case logica::EstadoPonte::ALigar:
            desenharLinha(LINHA_PONTE_Y, "Ponte: a ligar", TFT_YELLOW);
            break;
        case logica::EstadoPonte::Ligada:
            desenharLinha(LINHA_PONTE_Y, "Ponte: ligada", TFT_GREEN);
            break;
        case logica::EstadoPonte::Indisponivel:
            desenharLinha(LINHA_PONTE_Y, "Ponte indisponivel", TFT_RED);
            break;
        case logica::EstadoPonte::TokenInvalido:
            desenharLinha(LINHA_PONTE_Y, "Ponte: token invalido", TFT_RED);
            break;
        case logica::EstadoPonte::VersaoIncompativel:
            desenharLinha(LINHA_PONTE_Y, "Ponte: versao incompat.", TFT_RED);
            break;
    }
}

void desenharEco(const char* texto) {
    char linha[TAMANHO_ECO_ECRA + 8];
    snprintf(linha, sizeof(linha), "Eco: %s", texto);
    desenharLinha(LINHA_ECO_Y, linha, TFT_WHITE);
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
    M5.Display.setFont(&fonts::FreeSans9pt7b);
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
            case MensagemEcra::Tipo::Ponte:
                desenharPonte(mensagem.ponte);
                break;
            case MensagemEcra::Tipo::Eco:
                desenharEco(mensagem.eco);
                break;
        }
    }
}

}  // namespace

bool iniciarTarefaEcra(QueueHandle_t fila_ecra) {
    return xTaskCreate(tarefaEcra, "ecra", 8192, fila_ecra, 1, nullptr) == pdPASS;
}
