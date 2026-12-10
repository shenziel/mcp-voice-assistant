// Máquina de estados da ligação Wi-Fi (RF-ERR-01, RF-DIS-12).
// C++ puro: não fala com o rádio, só diz à tarefa Wi-Fi o que fazer.
#pragma once

#include <cstdint>

namespace logica {

constexpr uint32_t LIMITE_TENTATIVA_MS = 15000;
constexpr uint32_t ESPERA_INICIAL_MS = 1000;
constexpr uint32_t ESPERA_MAXIMA_MS = 30000;

// O que se mostra no ecrã.
enum class EstadoWifi : uint8_t { ALigar, SemRede, Ligado };

// IpPerdido só conta com a ligação feita: durante uma tentativa, não ter IP é normal.
enum class EventoWifi : uint8_t { IpObtido, LigacaoPerdida, IpPerdido };

// O que a tarefa Wi-Fi deve pedir ao rádio.
enum class AcaoWifi : uint8_t { Nenhuma, Ligar, Desligar };

class MaquinaWifi {
public:
    // Sem credenciais fica em SemRede para sempre.
    AcaoWifi iniciar(bool tem_credenciais, uint32_t agora_ms);
    AcaoWifi tratarEvento(EventoWifi evento, uint32_t agora_ms);
    // Chamar periodicamente: trata os tempos limite e as esperas.
    AcaoWifi avancar(uint32_t agora_ms);

    EstadoWifi estado() const { return estado_; }

private:
    enum class Fase : uint8_t { Parada, ATentar, AEsperar, Ligada };

    AcaoWifi tentar(uint32_t agora_ms);
    AcaoWifi falhar(uint32_t agora_ms);

    Fase fase_ = Fase::Parada;
    EstadoWifi estado_ = EstadoWifi::SemRede;
    uint32_t inicio_fase_ms_ = 0;
    uint32_t espera_ms_ = ESPERA_INICIAL_MS;
};

}  // namespace logica
