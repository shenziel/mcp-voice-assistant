// Mensagens que circulam nas filas FreeRTOS (copiadas por valor).
#pragma once

#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>

#include <gestos.h>
#include <maquina_pedido.h>
#include <maquina_ponte.h>
#include <maquina_wifi.h>

#include <cstddef>

constexpr int8_t BATERIA_DESCONHECIDA = -1;

// Tudo o que chega à tarefa do ecrã. O texto do pedido (até 2 KB, com a
// resposta) não vai aqui: fica na caixa do pedido (ver iniciarTarefaEcra) e esta
// mensagem só avisa que mudou.
struct MensagemEcra {
    enum class Tipo : uint8_t { Bateria, Wifi, Ponte, Pedido };

    Tipo tipo;
    union {
        int8_t bateria;  // 0 a 100, ou BATERIA_DESCONHECIDA
        logica::EstadoWifi wifi;
        logica::EstadoPonte ponte;
    };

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
    static MensagemEcra dePedido() {
        MensagemEcra m;
        m.tipo = Tipo::Pedido;
        m.bateria = 0;
        return m;
    }
};

// Conteúdo da área do pedido (só ASCII, com a página da resposta), na caixa do
// pedido: fila de 1 logica::EcraPedido, escrita com xQueueOverwrite.
using TextoPedido = logica::EcraPedido;

// Página da resposta no ecrã (PROTOCOLO.md secção 9.4, RF-DIS-08): tipo de letra
// de largura fixa AsciiFont8x16 (8 x 16 px) no ecrã de 240 x 135, com uma linha
// de estado em cima. As contas estão em tarefa_ecra.cpp, que confirma estes
// valores com as medidas reais do ecrã no arranque.
constexpr size_t RESPOSTA_COLUNAS = 29;  // (240 - 2 x 4 px de margem) / 8 px
constexpr size_t RESPOSTA_LINHAS = 7;    // (135 - 19 px da linha de estado) / 16 px

// Tudo o que chega à tarefa da ponte vindo das outras tarefas.
struct AvisoPonte {
    enum class Tipo : uint8_t { WifiLigado, WifiPerdido, Gesto, FilaAudioCheia };

    Tipo tipo;
    logica::Gesto gesto;  // Gesto: dos dois botões
    uint32_t captura;     // FilaAudioCheia

    static AvisoPonte deWifi(bool ligado) {
        return {ligado ? Tipo::WifiLigado : Tipo::WifiPerdido, logica::Gesto::Nenhum, 0};
    }
    static AvisoPonte deGesto(logica::Gesto g) { return {Tipo::Gesto, g, 0}; }
    static AvisoPonte deFilaCheia(uint32_t captura) {
        return {Tipo::FilaAudioCheia, logica::Gesto::Nenhum, captura};
    }
};

// Áudio: 16 kHz, mono, 16 bits (RF-DIS-03), em blocos de 100 ms.
constexpr size_t AMOSTRAS_BLOCO = logica::AUDIO_TAXA / 10;  // 1600 amostras, 3200 bytes
constexpr size_t BLOCOS_FILA_AUDIO = 20;                     // 2 s (regra 12)

// Bloco gravado, da tarefa de áudio para a da ponte (fila em PSRAM). O último
// de cada captura é um marcador Fim, sem dados.
struct BlocoAudio {
    enum class Tipo : uint8_t { Dados, Fim };

    Tipo tipo;
    uint16_t amostras;  // Dados: quantas de `dados` valem
    uint16_t pico;      // Dados: maior valor absoluto, para o registo
    uint32_t captura;
    int16_t dados[AMOSTRAS_BLOCO];  // PCM s16le (o ESP32-S3 é little-endian)
};

// Ordens da ponte para a tarefa de áudio. Os buffers que o microfone enche
// chegam por outra fila, só deles (ver tarefa_audio.cpp).
struct EventoAudio {
    enum class Tipo : uint8_t { Iniciar, Parar };

    Tipo tipo;
    uint32_t captura;

    static EventoAudio iniciar(uint32_t captura) { return {Tipo::Iniciar, captura}; }
    static EventoAudio parar(uint32_t captura) { return {Tipo::Parar, captura}; }
};
