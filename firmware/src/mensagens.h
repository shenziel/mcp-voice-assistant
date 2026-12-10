// Mensagens que circulam nas filas FreeRTOS (copiadas por valor).
#pragma once

#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

#include <gestos.h>
#include <maquina_wifi.h>

constexpr int8_t BATERIA_DESCONHECIDA = -1;

// Tudo o que chega à tarefa do ecrã.
struct MensagemEcra {
    enum class Tipo : uint8_t { Gesto, Bateria, Wifi };

    Tipo tipo;
    union {
        logica::Gesto gesto;
        int8_t bateria;  // 0 a 100, ou BATERIA_DESCONHECIDA
        logica::EstadoWifi wifi;
    };

    static MensagemEcra deGesto(logica::Gesto g) {
        MensagemEcra m;
        m.tipo = Tipo::Gesto;
        m.gesto = g;
        return m;
    }
    static MensagemEcra deBateria(int8_t percentagem) {
        MensagemEcra m;
        m.tipo = Tipo::Bateria;
        m.bateria = percentagem;
        return m;
    }
    static MensagemEcra deWifi(logica::EstadoWifi estado) {
        MensagemEcra m;
        m.tipo = Tipo::Wifi;
        m.wifi = estado;
        return m;
    }
};
