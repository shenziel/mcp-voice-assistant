// Deteção de gestos nos dois botões (base de RF-DIS-01, RF-DIS-02 e RF-DIS-11).
// C++ puro: recebe o estado dos botões e o tempo, por isso testa-se no computador.
#pragma once

#include <cstdint>

namespace logica {

constexpr uint32_t DURACAO_LONGO_MS = 2000;

enum class Gesto : uint8_t {
    Nenhum,
    PrincipalCarregado,
    PrincipalLargado,
    SecundarioCurto,
    SecundarioLongo,
};

// Os dois botões podem produzir um gesto na mesma leitura.
struct GestosDetetados {
    Gesto principal;
    Gesto secundario;
};

class DetetorGestos {
public:
    // Chamar periodicamente. `agora_ms` pode dar a volta a zero (32 bits).
    GestosDetetados atualizar(bool principal, bool secundario, uint32_t agora_ms);

private:
    Gesto atualizarPrincipal(bool premido);
    Gesto atualizarSecundario(bool premido, uint32_t agora_ms);

    bool principal_premido_ = false;
    bool secundario_premido_ = false;
    bool longo_emitido_ = false;
    uint32_t inicio_secundario_ms_ = 0;
};

}  // namespace logica
