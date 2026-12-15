#include "tarefa_ecra.h"

#include <M5Unified.h>
#include <texto_ecra.h>

namespace {

// Ecrã de 240 x 135. Em cima, três linhas de estado com FreeSans9pt7b (22 px
// por linha); em baixo, a área do pedido (RF-DIS-07, PROTOCOLO.md secção 8.4).
constexpr int32_t MARGEM = 8;
constexpr int32_t LINHA_BATERIA_Y = 4;
constexpr int32_t LINHA_WIFI_Y = 30;
constexpr int32_t LINHA_PONTE_Y = 56;
constexpr int32_t AREA_PEDIDO_Y = 80;
constexpr int32_t AREA_PEDIDO_ALTURA = 135 - AREA_PEDIDO_Y;
// Duas linhas no tipo de letra grande; se não chegar, três no pequeno (Font2,
// 16 px) e "..." no fim. O scroll do texto completo fica para a Fase 4 (RF-DIS-08).
constexpr int32_t PEDIDO_GRANDE_Y = 82;
constexpr int32_t PEDIDO_GRANDE_ALTURA = 24;
constexpr size_t PEDIDO_GRANDE_LINHAS = 2;
constexpr int32_t PEDIDO_PEQUENO_Y = 82;
constexpr int32_t PEDIDO_PEQUENO_ALTURA = 17;
constexpr size_t PEDIDO_PEQUENO_LINHAS = 3;

QueueHandle_t caixa_pedido = nullptr;
TextoPedido texto_pedido;  // só esta tarefa lhe toca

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

// Largura em píxeis no tipo de letra atual; o texto pode não ter '\0'.
int32_t medirLargura(const char* texto, size_t n, void*) {
    char copia[logica::PEDIDO_TEXTO_ECRA];
    if (n >= sizeof(copia)) {
        n = sizeof(copia) - 1;
    }
    memcpy(copia, texto, n);
    copia[n] = '\0';
    return M5.Display.textWidth(copia);
}

// Tenta escrever `texto` em `max_linhas` com o tipo de letra atual. Devolve
// false (sem desenhar) se não couber e `obrigatorio` for false.
bool desenharLinhasPedido(const char* texto, int32_t y, int32_t altura, size_t max_linhas,
                          bool obrigatorio) {
    logica::LinhaTexto linhas[PEDIDO_PEQUENO_LINHAS];
    const int32_t largura = M5.Display.width() - 2 * MARGEM;
    const logica::QuebraLinhas q =
        logica::quebrarLinhas(texto, largura, medirLargura, nullptr, linhas, max_linhas);
    if (q.cortado && !obrigatorio) {
        return false;
    }
    M5.Display.fillRect(0, AREA_PEDIDO_Y, M5.Display.width(), AREA_PEDIDO_ALTURA, TFT_BLACK);
    M5.Display.setTextColor(TFT_WHITE, TFT_BLACK);
    M5.Display.setTextPadding(0);
    for (size_t i = 0; i < q.linhas; ++i) {
        char linha[logica::PEDIDO_TEXTO_ECRA];
        const size_t n = linhas[i].tamanho;
        memcpy(linha, texto + linhas[i].inicio, n);
        const bool ultima_cortada = q.cortado && i + 1 == q.linhas;
        snprintf(linha + n, sizeof(linha) - n, "%s", ultima_cortada ? "..." : "");
        M5.Display.drawString(linha, MARGEM, y + static_cast<int32_t>(i) * altura);
    }
    return true;
}

// A área do pedido: vazia, "A ouvir 3s", "A transcrever", "PT: ..." (só ASCII).
void desenharPedido(const char* texto) {
    M5.Display.setFont(&fonts::FreeSans9pt7b);
    if (!desenharLinhasPedido(texto, PEDIDO_GRANDE_Y, PEDIDO_GRANDE_ALTURA, PEDIDO_GRANDE_LINHAS, false)) {
        M5.Display.setFont(&fonts::Font2);
        desenharLinhasPedido(texto, PEDIDO_PEQUENO_Y, PEDIDO_PEQUENO_ALTURA, PEDIDO_PEQUENO_LINHAS, true);
    }
    M5.Display.setFont(&fonts::FreeSans9pt7b);  // o das linhas de estado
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
            case MensagemEcra::Tipo::Bateria:
                desenharBateria(mensagem.bateria);
                break;
            case MensagemEcra::Tipo::Wifi:
                desenharWifi(mensagem.wifi);
                break;
            case MensagemEcra::Tipo::Ponte:
                desenharPonte(mensagem.ponte);
                break;
            case MensagemEcra::Tipo::Pedido:
                // Vazia se um aviso anterior já levou o texto mais recente.
                if (xQueueReceive(caixa_pedido, &texto_pedido, 0) == pdTRUE) {
                    desenharPedido(texto_pedido.texto);
                }
                break;
        }
    }
}

}  // namespace

bool iniciarTarefaEcra(QueueHandle_t fila_ecra, QueueHandle_t caixa_pedido_) {
    caixa_pedido = caixa_pedido_;
    return xTaskCreate(tarefaEcra, "ecra", 8192, fila_ecra, 1, nullptr) == pdPASS;
}
