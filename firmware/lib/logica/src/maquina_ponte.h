// Máquina de estados da ligação à ponte (docs/PROTOCOLO.md, secções 1 e 6;
// RF-PON-01, RF-CFG-01, RF-CFG-02, RF-ERR-02). C++ puro, no estilo de MaquinaWifi:
// não fala com a rede, só diz à tarefa da ponte o que fazer.
#pragma once

#include <cstddef>
#include <cstdint>

#include "protocolo.h"

namespace logica {

constexpr uint32_t PONTE_LIMITE_TENTATIVA_MS = 10000;  // do TCP até bem_vindo
constexpr uint32_t PONTE_PERIODO_PING_MS = 15000;
constexpr uint32_t PONTE_LIMITE_PONG_MS = 10000;
constexpr uint32_t PONTE_ESPERA_INICIAL_MS = 1000;
constexpr uint32_t PONTE_ESPERA_MAXIMA_MS = 30000;
constexpr size_t TAMANHO_ENDERECO = 64;  // até 63 caracteres + '\0'

// Intervalo de religação da biblioteca WebSockets. Quem decide as tentativas é a
// máquina; este valor só garante que a biblioteca não faz uma 2.ª ligação TCP
// dentro da mesma tentativa (RF-ERR-02, PROTOCOLO.md secção 6).
constexpr uint32_t PONTE_RELIGACAO_BIBLIOTECA_MS = PONTE_LIMITE_TENTATIVA_MS + 1000;
static_assert(PONTE_RELIGACAO_BIBLIOTECA_MS > PONTE_LIMITE_TENTATIVA_MS,
              "a biblioteca religaria dentro de uma tentativa");

// Regra da biblioteca para ligar: só liga se passou `intervalo_ms` desde a última
// falha (aritmética sem sinal, como em WebSocketsClient::loop()).
bool bibliotecaLiga(uint32_t agora_ms, uint32_t ultima_falha_ms, uint32_t intervalo_ms);
// Valor a pôr como "última falha" para que a biblioteca ligue já, mesmo com
// millis() menor do que o intervalo (begin() põe a última falha a 0).
uint32_t ultimaFalhaParaLigarJa(uint32_t agora_ms, uint32_t intervalo_ms);

// O que se mostra no ecrã. SemWifi corresponde à linha vazia.
enum class EstadoPonte : uint8_t {
    SemWifi,
    ALigar,
    Ligada,
    Indisponivel,
    TokenInvalido,
    VersaoIncompativel,
};

enum class OrigemEndereco : uint8_t { Nenhuma, Mdns, Nvs };

struct EscolhaEndereco {
    OrigemEndereco origem;
    const char* endereco;  // aponta para um dos argumentos; nullptr se Nenhuma
};

// Primeiro o IP do mDNS; se faltar, o host da NVS (secção 1). nullptr ou ""
// contam como ausentes.
EscolhaEndereco escolherEndereco(const char* mdns, const char* nvs);

struct EventoPonte {
    enum class Tipo : uint8_t {
        WifiLigado,
        WifiPerdido,
        MdnsResolvido,
        MdnsFalhou,
        TcpFalhou,  // a ligação TCP não abriu: a tentativa falha logo
        Aberta,
        MensagemRecebida,
        Fechada,
    };

    Tipo tipo;
    const char* endereco = nullptr;                    // MdnsResolvido
    TipoMensagem mensagem = TipoMensagem::Invalida;  // MensagemRecebida
    uint16_t codigo = FECHO_DESCONHECIDO;              // Fechada

    static EventoPonte de(Tipo t) {
        EventoPonte e;
        e.tipo = t;
        return e;
    }
    static EventoPonte mdnsResolvido(const char* ip) {
        EventoPonte e = de(Tipo::MdnsResolvido);
        e.endereco = ip;
        return e;
    }
    static EventoPonte mensagemRecebida(TipoMensagem m) {
        EventoPonte e = de(Tipo::MensagemRecebida);
        e.mensagem = m;
        return e;
    }
    static EventoPonte fechada(uint16_t c) {
        EventoPonte e = de(Tipo::Fechada);
        e.codigo = c;
        return e;
    }
};

struct AcaoPonte {
    enum class Tipo : uint8_t { Nenhuma, ResolverMdns, Ligar, EnviarOla, EnviarPing, Fechar };

    Tipo tipo = Tipo::Nenhuma;
    // Só em Ligar. Aponta para dentro da máquina: válido até à próxima chamada.
    const char* endereco = nullptr;
    OrigemEndereco origem = OrigemEndereco::Nenhuma;
};

class MaquinaPonte {
public:
    // Chamar antes do primeiro WifiLigado. Sem token válido, a máquina não tenta
    // e mostra "Ponte indisponivel". `host_nvs` pode ser nullptr ou "".
    void configurar(bool tem_token, const char* host_nvs);

    AcaoPonte tratarEvento(const EventoPonte& evento, uint32_t agora_ms);
    // Chamar periodicamente: tempos limite, pings e esperas.
    AcaoPonte avancar(uint32_t agora_ms);

    EstadoPonte estado() const { return estado_; }
    // Há uma ligação WebSocket aberta ou a abrir: a tarefa deve servi-la.
    bool socketAtivo() const;
    bool ligada() const { return fase_ == Fase::Ligada; }
    bool aEsperar() const { return fase_ == Fase::AEsperar; }
    // Duração da espera em curso (só faz sentido com aEsperar()).
    uint32_t esperaMs() const { return espera_ms_; }

private:
    enum class Fase : uint8_t {
        Parada,          // sem Wi-Fi
        SemConfiguracao, // com Wi-Fi mas sem token
        AResolver,
        ALigar,
        AAutenticar,
        Ligada,
        AEsperar,
    };

    AcaoPonte tentar(uint32_t agora_ms);
    AcaoPonte escolher(const char* ip_mdns, uint32_t agora_ms);
    void falhar(uint32_t agora_ms, uint16_t codigo);

    Fase fase_ = Fase::Parada;
    EstadoPonte estado_ = EstadoPonte::SemWifi;
    bool tem_token_ = false;
    char host_nvs_[TAMANHO_ENDERECO] = {};
    char endereco_[TAMANHO_ENDERECO] = {};
    uint32_t inicio_fase_ms_ = 0;
    uint32_t espera_ms_ = PONTE_ESPERA_INICIAL_MS;
    uint32_t ultimo_ping_ms_ = 0;
    bool a_espera_pong_ = false;
};

}  // namespace logica
