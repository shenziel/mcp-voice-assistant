#include "maquina_wifi.h"

namespace logica {

AcaoWifi MaquinaWifi::iniciar(bool tem_credenciais, uint32_t agora_ms) {
    if (!tem_credenciais || fase_ != Fase::Parada) {
        return AcaoWifi::Nenhuma;
    }
    estado_ = EstadoWifi::ALigar;  // só nesta primeira tentativa
    return tentar(agora_ms);
}

AcaoWifi MaquinaWifi::tratarEvento(EventoWifi evento, uint32_t agora_ms) {
    // Fora de uma tentativa ou ligação, qualquer evento é tardio ou repetido:
    // o rádio já recebeu ordem para desligar.
    if (fase_ == Fase::Parada || fase_ == Fase::AEsperar) {
        return AcaoWifi::Nenhuma;
    }
    switch (evento) {
        case EventoWifi::LigacaoPerdida:
            return falhar(agora_ms);
        case EventoWifi::IpPerdido:
            return fase_ == Fase::Ligada ? falhar(agora_ms) : AcaoWifi::Nenhuma;
        case EventoWifi::IpObtido:
            fase_ = Fase::Ligada;
            estado_ = EstadoWifi::Ligado;
            espera_ms_ = ESPERA_INICIAL_MS;
            break;
    }
    return AcaoWifi::Nenhuma;
}

AcaoWifi MaquinaWifi::avancar(uint32_t agora_ms) {
    const uint32_t decorrido = agora_ms - inicio_fase_ms_;
    if (fase_ == Fase::ATentar && decorrido >= LIMITE_TENTATIVA_MS) {
        return falhar(agora_ms);
    }
    if (fase_ == Fase::AEsperar && decorrido >= espera_ms_) {
        // A próxima espera, se esta tentativa falhar, é o dobro.
        espera_ms_ = espera_ms_ >= ESPERA_MAXIMA_MS / 2 ? ESPERA_MAXIMA_MS : espera_ms_ * 2;
        return tentar(agora_ms);
    }
    return AcaoWifi::Nenhuma;
}

AcaoWifi MaquinaWifi::tentar(uint32_t agora_ms) {
    fase_ = Fase::ATentar;
    inicio_fase_ms_ = agora_ms;
    return AcaoWifi::Ligar;
}

AcaoWifi MaquinaWifi::falhar(uint32_t agora_ms) {
    fase_ = Fase::AEsperar;
    estado_ = EstadoWifi::SemRede;
    inicio_fase_ms_ = agora_ms;
    return AcaoWifi::Desligar;
}

}  // namespace logica
