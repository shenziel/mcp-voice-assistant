// Decisão sobre cada buffer que o microfone entrega (docs/PROTOCOLO.md, secção 8;
// RF-DIS-01, RF-DIS-02, RF-DIS-03, regra 12). C++ puro: a tarefa de áudio pede
// os buffers ao microfone e executa o que esta classe decide.
//
// O microfone enche os buffers pela ordem em que foram pedidos e, enquanto há
// um pedido na fila dele, o áudio é contínuo de um buffer para o seguinte.
// Por isso:
// - Ao parar, o buffer que está a encher tem o fim da fala (0 a 100 ms antes de
//   largar). Não se perde: o próximo buffer a ficar completo vai inteiro para a
//   captura que parou (inclui até 100 ms depois de largar), e só depois o
//   marcador de fim. Custa até 100 ms de espera pelo audio_fim.
// - Ao iniciar com buffers ainda no microfone (carregar logo depois de largar),
//   esses buffers passam a ser da captura nova, por ordem; não se deita nada fora.
#pragma once

#include <cstddef>
#include <cstdint>

namespace logica {

constexpr size_t CAPTURA_BUFFERS = 2;

// O que fazer com um buffer completo, por esta ordem.
struct DecisaoBuffer {
    bool enviar = false;         // enviar os dados como bloco da captura `captura_dados`
    uint32_t captura_dados = 0;
    bool enviar_fim = false;     // depois, o marcador de fim da captura `captura_fim`
    uint32_t captura_fim = 0;
    bool pedir_de_novo = false;  // voltar a pedir este buffer ao microfone
};

struct FimImediato {
    bool enviar_fim = false;  // não há buffer no microfone: o marcador sai já
    uint32_t captura = 0;
};

class CapturaAudio {
public:
    // Começa a captura `captura`. Escreve em `pedir` os índices dos buffers
    // livres a pedir ao microfone (já ficam marcados em uso) e devolve quantos.
    size_t iniciar(uint32_t captura, size_t* pedir, size_t max);

    // Para a captura `captura` (ordem da ponte). Se houver um buffer no
    // microfone, o fim sai com ele; senão sai já.
    FimImediato parar(uint32_t captura);

    // O microfone devolveu o buffer `indice`, completo.
    DecisaoBuffer bufferPronto(size_t indice);

    // O microfone recusou o pedido do buffer `indice`.
    void pedidoRecusado(size_t indice);

    // O envio de um bloco da captura `captura` falhou (fila cheia): para essa
    // captura sem enviar o fim. A tarefa avisa a ponte, que cancela (regra 12).
    void falhou(uint32_t captura);

    bool aCapturar() const { return a_capturar_; }
    uint32_t capturaAtual() const { return captura_; }
    bool emUso(size_t indice) const { return indice < CAPTURA_BUFFERS && em_uso_[indice]; }
    size_t buffersEmUso() const;

private:
    bool a_capturar_ = false;
    uint32_t captura_ = 0;
    bool em_uso_[CAPTURA_BUFFERS] = {};
    // Capturas paradas à espera do seu último buffer, por ordem (FIFO).
    uint32_t a_terminar_[CAPTURA_BUFFERS] = {};
    size_t n_a_terminar_ = 0;
};

}  // namespace logica
