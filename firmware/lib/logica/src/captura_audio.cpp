#include "captura_audio.h"

namespace logica {

size_t CapturaAudio::buffersEmUso() const {
    size_t n = 0;
    for (bool usado : em_uso_) {
        n += usado ? 1 : 0;
    }
    return n;
}

size_t CapturaAudio::iniciar(uint32_t captura, size_t* pedir, size_t max) {
    captura_ = captura;
    a_capturar_ = true;
    // Os buffers ainda no microfone continuam a encher e passam a ser desta
    // captura (depois de servirem o fim das capturas a terminar).
    size_t n = 0;
    for (size_t i = 0; i < CAPTURA_BUFFERS && n < max && pedir != nullptr; ++i) {
        if (!em_uso_[i]) {
            em_uso_[i] = true;
            pedir[n++] = i;
        }
    }
    return n;
}

FimImediato CapturaAudio::parar(uint32_t captura) {
    FimImediato r;
    if (captura != captura_) {
        return r;  // ordem atrasada de uma captura antiga
    }
    for (size_t k = 0; k < n_a_terminar_; ++k) {
        if (a_terminar_[k] == captura) {
            return r;  // já a terminar
        }
    }
    const bool estava = a_capturar_;
    a_capturar_ = false;
    // Cada captura a terminar precisa de um buffer que ainda vá chegar.
    if (estava && n_a_terminar_ < buffersEmUso()) {
        a_terminar_[n_a_terminar_++] = captura;
        return r;
    }
    // Sem buffer no microfone (p. ex. depois de uma falha): o fim sai já.
    r.enviar_fim = true;
    r.captura = captura;
    return r;
}

DecisaoBuffer CapturaAudio::bufferPronto(size_t indice) {
    DecisaoBuffer d;
    if (indice >= CAPTURA_BUFFERS || !em_uso_[indice]) {
        return d;  // aviso estranho: ignora
    }
    em_uso_[indice] = false;
    if (n_a_terminar_ > 0) {
        // O último bloco da captura mais antiga a terminar, e o seu fim.
        const uint32_t c = a_terminar_[0];
        for (size_t k = 1; k < n_a_terminar_; ++k) {
            a_terminar_[k - 1] = a_terminar_[k];
        }
        --n_a_terminar_;
        d.enviar = true;
        d.captura_dados = c;
        d.enviar_fim = true;
        d.captura_fim = c;
    } else if (a_capturar_) {
        d.enviar = true;
        d.captura_dados = captura_;
    }
    if (a_capturar_) {
        em_uso_[indice] = true;
        d.pedir_de_novo = true;
    }
    return d;
}

void CapturaAudio::pedidoRecusado(size_t indice) {
    if (indice < CAPTURA_BUFFERS) {
        em_uso_[indice] = false;
    }
    falhou(captura_);
}

void CapturaAudio::falhou(uint32_t captura) {
    if (captura == captura_) {
        a_capturar_ = false;
    }
    size_t n = 0;
    for (size_t k = 0; k < n_a_terminar_; ++k) {
        if (a_terminar_[k] != captura) {
            a_terminar_[n++] = a_terminar_[k];
        }
    }
    n_a_terminar_ = n;
}

}  // namespace logica
