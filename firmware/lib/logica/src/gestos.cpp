#include "gestos.h"

namespace logica {

GestosDetetados DetetorGestos::atualizar(bool principal, bool secundario, uint32_t agora_ms) {
    return {atualizarPrincipal(principal), atualizarSecundario(secundario, agora_ms)};
}

Gesto DetetorGestos::atualizarPrincipal(bool premido) {
    if (premido == principal_premido_) {
        return Gesto::Nenhum;
    }
    principal_premido_ = premido;
    return premido ? Gesto::PrincipalCarregado : Gesto::PrincipalLargado;
}

Gesto DetetorGestos::atualizarSecundario(bool premido, uint32_t agora_ms) {
    if (premido && !secundario_premido_) {
        secundario_premido_ = true;
        longo_emitido_ = false;
        inicio_secundario_ms_ = agora_ms;
        return Gesto::Nenhum;
    }
    if (!secundario_premido_) {
        return Gesto::Nenhum;
    }

    secundario_premido_ = premido;
    // Subtração sem sinal: dá certo mesmo que o contador volte a zero a meio.
    const bool passou_limite = agora_ms - inicio_secundario_ms_ >= DURACAO_LONGO_MS;

    // Se o limite passou entre duas leituras e o botão já foi largado, conta
    // como longo: nunca é um "curto" e o gesto não se perde.
    if (passou_limite && !longo_emitido_) {
        longo_emitido_ = true;
        return Gesto::SecundarioLongo;
    }
    return (!premido && !longo_emitido_) ? Gesto::SecundarioCurto : Gesto::Nenhum;
}

}  // namespace logica
