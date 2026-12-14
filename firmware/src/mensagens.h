// Mensagens que circulam nas filas FreeRTOS (copiadas por valor).
#pragma once

#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

#include <gestos.h>
#include <maquina_ponte.h>
#include <maquina_wifi.h>

#include <cstddef>

constexpr int8_t BATERIA_DESCONHECIDA = -1;
constexpr size_t TAMANHO_ECO_ECRA = 33;  // o ecrã só mostra o início do eco

// Tudo o que chega à tarefa do ecrã.
struct MensagemEcra {
    enum class Tipo : uint8_t { Gesto, Bateria, Wifi, Ponte, Eco };

    Tipo tipo;
    union {
        logica::Gesto gesto;
        int8_t bateria;  // 0 a 100, ou BATERIA_DESCONHECIDA
        logica::EstadoWifi wifi;
        logica::EstadoPonte ponte;
        char eco[TAMANHO_ECO_ECRA];  // só ASCII visível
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
    static MensagemEcra dePonte(logica::EstadoPonte estado) {
        MensagemEcra m;
        m.tipo = Tipo::Ponte;
        m.ponte = estado;
        return m;
    }
    // Corta o texto e troca o que o tipo de letra não tem (acentos, controlo) por '?'.
    static MensagemEcra deEco(const char* texto) {
        MensagemEcra m;
        m.tipo = Tipo::Eco;
        size_t i = 0;
        for (; texto != nullptr && texto[i] != '\0' && i + 1 < sizeof(m.eco); ++i) {
            const char c = texto[i];
            m.eco[i] = (c < ' ' || c > '~') ? '?' : c;
        }
        m.eco[i] = '\0';
        return m;
    }
};

// Tudo o que chega à tarefa da ponte vindo das outras tarefas.
struct AvisoPonte {
    enum class Tipo : uint8_t { WifiLigado, WifiPerdido, Gesto };

    Tipo tipo;
    logica::Gesto gesto;

    static AvisoPonte deWifi(bool ligado) {
        return {ligado ? Tipo::WifiLigado : Tipo::WifiPerdido, logica::Gesto::Nenhum};
    }
    static AvisoPonte deGesto(logica::Gesto g) { return {Tipo::Gesto, g}; }
};
