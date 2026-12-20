#include "tarefa_ecra.h"

#include <M5Unified.h>
#include <texto_ecra.h>

namespace {

// Ecrã de 240 x 135 (rotação 1), com dois modos:
//
// - Normal: em cima, três linhas de estado com FreeSans9pt7b (22 px por linha);
//   em baixo, a área do pedido (RF-DIS-07, PROTOCOLO.md secções 8.4 e 9.4).
// - Resposta (RF-DIS-08, secção 9.4): a resposta precisa de mais espaço do que a
//   área do pedido (55 px, 3 linhas), por isso ocupa o ecrã quase todo. Fica só
//   uma linha de estado em cima (Wi-Fi ou ponte, e o indicador p/n à direita) e,
//   por baixo, uma página de RESPOSTA_LINHAS x RESPOSTA_COLUNAS caracteres no
//   tipo de letra de largura fixa AsciiFont8x16. As três linhas de estado voltam
//   quando a resposta sai do ecrã (pedido seguinte ou reinício).
constexpr int32_t LARGURA_ECRA = 240;
constexpr int32_t ALTURA_ECRA = 135;
constexpr int32_t MARGEM = 8;
constexpr int32_t LINHA_BATERIA_Y = 4;
constexpr int32_t LINHA_WIFI_Y = 30;
constexpr int32_t LINHA_PONTE_Y = 56;
constexpr int32_t AREA_PEDIDO_Y = 80;
constexpr int32_t AREA_PEDIDO_ALTURA = ALTURA_ECRA - AREA_PEDIDO_Y;
// Duas linhas no tipo de letra grande; se não chegar, três no pequeno (Font2,
// 16 px) e "..." no fim. Com "A pensar" por baixo, uma linha a menos em cada.
constexpr int32_t PEDIDO_GRANDE_Y = 82;
constexpr int32_t PEDIDO_GRANDE_ALTURA = 24;
constexpr size_t PEDIDO_GRANDE_LINHAS = 2;
constexpr int32_t PEDIDO_PEQUENO_Y = 82;
constexpr int32_t PEDIDO_PEQUENO_ALTURA = 17;
constexpr size_t PEDIDO_PEQUENO_LINHAS = 3;

// Modo resposta, com AsciiFont8x16 (8 x 16 px, só ASCII).
constexpr int32_t FONTE_FIXA_LARGURA = 8;
constexpr int32_t FONTE_FIXA_ALTURA = 16;
constexpr int32_t RESPOSTA_MARGEM = 4;
constexpr int32_t RESPOSTA_ESTADO_Y = 0;
constexpr int32_t RESPOSTA_SEPARADOR_Y = 17;
constexpr int32_t RESPOSTA_TEXTO_Y = 19;
static_assert(RESPOSTA_COLUNAS * FONTE_FIXA_LARGURA <= LARGURA_ECRA - 2 * RESPOSTA_MARGEM,
              "as colunas da resposta não cabem na largura do ecrã");
static_assert((RESPOSTA_COLUNAS + 1) * FONTE_FIXA_LARGURA > LARGURA_ECRA - 2 * RESPOSTA_MARGEM,
              "cabe mais uma coluna: atualizar RESPOSTA_COLUNAS");
static_assert(RESPOSTA_TEXTO_Y + static_cast<int32_t>(RESPOSTA_LINHAS) * FONTE_FIXA_ALTURA <= ALTURA_ECRA,
              "as linhas da resposta não cabem na altura do ecrã");
static_assert(RESPOSTA_TEXTO_Y + static_cast<int32_t>(RESPOSTA_LINHAS + 1) * FONTE_FIXA_ALTURA > ALTURA_ECRA,
              "cabe mais uma linha: atualizar RESPOSTA_LINHAS");

// Maior linha que se mede ou desenha. Em 224 px nunca cabem mais de ~75
// caracteres (o mais estreito tem 3 px), por isso cortar a 127 não muda a quebra.
constexpr size_t MAX_LINHA = 128;

QueueHandle_t caixa_pedido = nullptr;
TextoPedido ecra_pedido;  // só esta tarefa lhe toca (2 KB, fora da pilha)
int8_t bateria = BATERIA_DESCONHECIDA;
logica::EstadoWifi wifi = logica::EstadoWifi::ALigar;
logica::EstadoPonte ponte = logica::EstadoPonte::SemWifi;
bool modo_resposta = false;

// Os tipos de letra usados só têm ASCII, por isso os textos não levam acentos.
void desenharLinha(int32_t y, const char* texto, uint32_t cor) {
    M5.Display.setTextColor(cor, TFT_BLACK);
    // O preenchimento apaga o resto da linha sem a piscar.
    M5.Display.setTextPadding(M5.Display.width() - 2 * MARGEM);
    M5.Display.drawString(texto, MARGEM, y);
}

void desenharBateria() {
    char texto[20];
    if (bateria == BATERIA_DESCONHECIDA) {
        snprintf(texto, sizeof(texto), "Bateria: --%%");
    } else {
        snprintf(texto, sizeof(texto), "Bateria: %d%%", bateria);
    }
    desenharLinha(LINHA_BATERIA_Y, texto, TFT_WHITE);
}

struct TextoEstado {
    const char* texto;
    uint32_t cor;
};

TextoEstado textoWifi() {
    switch (wifi) {
        case logica::EstadoWifi::ALigar: return {"Wi-Fi: A ligar", TFT_YELLOW};
        case logica::EstadoWifi::SemRede: return {"Wi-Fi: Sem rede", TFT_RED};
        case logica::EstadoWifi::Ligado: break;
    }
    return {"Wi-Fi: Ligado", TFT_GREEN};
}

// RF-ERR-02: a linha fica vazia sem Wi-Fi (a linha do Wi-Fi já diz "Sem rede").
TextoEstado textoPonte() {
    switch (ponte) {
        case logica::EstadoPonte::SemWifi: return {" ", TFT_WHITE};
        case logica::EstadoPonte::ALigar: return {"Ponte: a ligar", TFT_YELLOW};
        case logica::EstadoPonte::Ligada: return {"Ponte: ligada", TFT_GREEN};
        case logica::EstadoPonte::Indisponivel: return {"Ponte indisponivel", TFT_RED};
        case logica::EstadoPonte::TokenInvalido: return {"Ponte: token invalido", TFT_RED};
        case logica::EstadoPonte::VersaoIncompativel: break;
    }
    return {"Ponte: versao incompat.", TFT_RED};
}

void desenharWifi() {
    const TextoEstado t = textoWifi();
    desenharLinha(LINHA_WIFI_Y, t.texto, t.cor);
}

void desenharPonte() {
    const TextoEstado t = textoPonte();
    desenharLinha(LINHA_PONTE_Y, t.texto, t.cor);
}

// Largura em píxeis no tipo de letra atual; o texto pode não ter '\0'.
int32_t medirLargura(const char* texto, size_t n, void*) {
    char copia[MAX_LINHA];
    if (n >= sizeof(copia)) {
        n = sizeof(copia) - 1;
    }
    memcpy(copia, texto, n);
    copia[n] = '\0';
    return M5.Display.textWidth(copia);
}

void desenharTrecho(const char* texto, const logica::LinhaTexto& l, const char* fim, int32_t x, int32_t y) {
    char linha[MAX_LINHA];
    const size_t n = l.tamanho < sizeof(linha) - 4 ? l.tamanho : sizeof(linha) - 4;
    memcpy(linha, texto + l.inicio, n);
    snprintf(linha + n, sizeof(linha) - n, "%s", fim);
    M5.Display.drawString(linha, x, y);
}

// Tenta escrever `texto` em `max_linhas` com o tipo de letra atual e, por baixo,
// `extra` (ou nada, se for nullptr). Devolve false (sem desenhar) se não couber e
// `obrigatorio` for false.
bool desenharLinhasPedido(const char* texto, const char* extra, int32_t y, int32_t altura, size_t max_linhas,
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
        const bool ultima_cortada = q.cortado && i + 1 == q.linhas;
        desenharTrecho(texto, linhas[i], ultima_cortada ? "..." : "", MARGEM, y + static_cast<int32_t>(i) * altura);
    }
    if (extra != nullptr) {
        M5.Display.setTextColor(TFT_YELLOW, TFT_BLACK);
        M5.Display.drawString(extra, MARGEM, y + static_cast<int32_t>(q.linhas) * altura);
    }
    return true;
}

// A área do pedido no modo normal: vazia, "A ouvir 3s", "A transcrever",
// "PT: ..." com "A pensar" por baixo, "Conversa nova", "Ocupado", erros.
void desenharPedido(const TextoPedido& e) {
    const char* extra = e.a_pensar ? "A pensar" : nullptr;
    const size_t menos = extra != nullptr ? 1 : 0;
    M5.Display.setFont(&fonts::FreeSans9pt7b);
    if (!desenharLinhasPedido(e.texto, extra, PEDIDO_GRANDE_Y, PEDIDO_GRANDE_ALTURA, PEDIDO_GRANDE_LINHAS - menos,
                              false)) {
        M5.Display.setFont(&fonts::Font2);
        desenharLinhasPedido(e.texto, extra, PEDIDO_PEQUENO_Y, PEDIDO_PEQUENO_ALTURA, PEDIDO_PEQUENO_LINHAS - menos,
                             true);
    }
    M5.Display.setFont(&fonts::FreeSans9pt7b);  // o das linhas de estado
}

// Linha de estado do modo resposta: o Wi-Fi se não estiver ligado, senão a
// ponte; à direita, "p/n" se houver mais de uma página.
void desenharEstadoResposta() {
    M5.Display.setFont(&fonts::AsciiFont8x16);
    M5.Display.fillRect(0, RESPOSTA_ESTADO_Y, LARGURA_ECRA, RESPOSTA_SEPARADOR_Y, TFT_BLACK);
    M5.Display.setTextPadding(0);
    const TextoEstado t = wifi == logica::EstadoWifi::Ligado ? textoPonte() : textoWifi();
    M5.Display.setTextColor(t.cor, TFT_BLACK);
    M5.Display.drawString(t.texto, RESPOSTA_MARGEM, RESPOSTA_ESTADO_Y);
    if (ecra_pedido.paginas > 1) {
        char indicador[12];
        snprintf(indicador, sizeof(indicador), "%u/%u", ecra_pedido.pagina + 1u,
                 static_cast<unsigned>(ecra_pedido.paginas));
        M5.Display.setTextColor(TFT_CYAN, TFT_BLACK);
        M5.Display.setTextDatum(top_right);
        M5.Display.drawString(indicador, LARGURA_ECRA - RESPOSTA_MARGEM, RESPOSTA_ESTADO_Y);
        M5.Display.setTextDatum(top_left);
    }
    M5.Display.setFont(&fonts::FreeSans9pt7b);
}

void desenharPaginaResposta() {
    logica::LinhaTexto linhas[RESPOSTA_LINHAS];
    const logica::PaginaTexto p =
        logica::paginar(ecra_pedido.texto, RESPOSTA_COLUNAS, RESPOSTA_LINHAS, ecra_pedido.pagina, linhas);
    M5.Display.fillRect(0, RESPOSTA_TEXTO_Y, LARGURA_ECRA, ALTURA_ECRA - RESPOSTA_TEXTO_Y, TFT_BLACK);
    M5.Display.setFont(&fonts::AsciiFont8x16);
    M5.Display.setTextColor(TFT_WHITE, TFT_BLACK);
    M5.Display.setTextPadding(0);
    for (size_t i = 0; i < p.linhas; ++i) {
        desenharTrecho(ecra_pedido.texto, linhas[i], "", RESPOSTA_MARGEM,
                       RESPOSTA_TEXTO_Y + static_cast<int32_t>(i) * FONTE_FIXA_ALTURA);
    }
    M5.Display.setFont(&fonts::FreeSans9pt7b);
}

// Desenha tudo no modo atual (ao mudar de modo).
void desenharTudo() {
    M5.Display.fillScreen(TFT_BLACK);
    if (modo_resposta) {
        desenharEstadoResposta();
        M5.Display.drawFastHLine(0, RESPOSTA_SEPARADOR_Y, LARGURA_ECRA, TFT_DARKGREY);
        desenharPaginaResposta();
    } else {
        desenharBateria();
        desenharWifi();
        desenharPonte();
        desenharPedido(ecra_pedido);
    }
}

// Confirma com o ecrã e o tipo de letra reais as contas da página da resposta.
void confirmarDimensoes() {
    M5.Display.setFont(&fonts::AsciiFont8x16);
    const int32_t largura_letra = M5.Display.textWidth("M");
    const int32_t altura_letra = M5.Display.fontHeight();
    M5.Display.setFont(&fonts::FreeSans9pt7b);
    if (M5.Display.width() != LARGURA_ECRA || M5.Display.height() != ALTURA_ECRA ||
        largura_letra != FONTE_FIXA_LARGURA || altura_letra != FONTE_FIXA_ALTURA) {
        log_e("Ecra: %ldx%ld, letra %ldx%ld; a resposta espera %ldx%ld e %ldx%ld",
              static_cast<long>(M5.Display.width()), static_cast<long>(M5.Display.height()),
              static_cast<long>(largura_letra), static_cast<long>(altura_letra), static_cast<long>(LARGURA_ECRA),
              static_cast<long>(ALTURA_ECRA), static_cast<long>(FONTE_FIXA_LARGURA),
              static_cast<long>(FONTE_FIXA_ALTURA));
    } else {
        log_i("Ecra: resposta em paginas de %u colunas x %u linhas", static_cast<unsigned>(RESPOSTA_COLUNAS),
              static_cast<unsigned>(RESPOSTA_LINHAS));
    }
}

void tarefaEcra(void* parametro) {
    const auto fila_ecra = static_cast<QueueHandle_t>(parametro);

    M5.Display.setRotation(1);  // horizontal, 240 x 135
    M5.Display.setTextDatum(top_left);
    confirmarDimensoes();
    desenharTudo();

    for (;;) {
        MensagemEcra mensagem;
        xQueueReceive(fila_ecra, &mensagem, portMAX_DELAY);
        switch (mensagem.tipo) {
            case MensagemEcra::Tipo::Bateria:
                bateria = mensagem.bateria;
                if (!modo_resposta) {
                    desenharBateria();
                }
                break;
            case MensagemEcra::Tipo::Wifi:
                wifi = mensagem.wifi;
                modo_resposta ? desenharEstadoResposta() : desenharWifi();
                break;
            case MensagemEcra::Tipo::Ponte:
                ponte = mensagem.ponte;
                modo_resposta ? desenharEstadoResposta() : desenharPonte();
                break;
            case MensagemEcra::Tipo::Pedido: {
                // Vazia se um aviso anterior já levou o conteúdo mais recente.
                if (xQueueReceive(caixa_pedido, &ecra_pedido, 0) != pdTRUE) {
                    break;
                }
                if (ecra_pedido.resposta != modo_resposta) {
                    modo_resposta = ecra_pedido.resposta;
                    desenharTudo();
                } else if (modo_resposta) {
                    desenharEstadoResposta();  // o indicador p/n mudou
                    desenharPaginaResposta();
                } else {
                    desenharPedido(ecra_pedido);
                }
                break;
            }
        }
    }
}

}  // namespace

bool iniciarTarefaEcra(QueueHandle_t fila_ecra, QueueHandle_t caixa_pedido_) {
    caixa_pedido = caixa_pedido_;
    return xTaskCreate(tarefaEcra, "ecra", 8192, fila_ecra, 1, nullptr) == pdPASS;
}
