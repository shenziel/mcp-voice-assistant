#include "maquina_ponte.h"

#include <cstdio>

namespace logica {

namespace {

bool vazio(const char* texto) { return texto == nullptr || texto[0] == '\0'; }

}  // namespace

EscolhaEndereco escolherEndereco(const char* mdns, const char* nvs) {
    if (!vazio(mdns)) {
        return {OrigemEndereco::Mdns, mdns};
    }
    if (!vazio(nvs)) {
        return {OrigemEndereco::Nvs, nvs};
    }
    return {OrigemEndereco::Nenhuma, nullptr};
}

bool bibliotecaLiga(uint32_t agora_ms, uint32_t ultima_falha_ms, uint32_t intervalo_ms) {
    return agora_ms - ultima_falha_ms >= intervalo_ms;
}

uint32_t ultimaFalhaParaLigarJa(uint32_t agora_ms, uint32_t intervalo_ms) {
    return agora_ms - intervalo_ms;  // pode dar a volta: a subtração na biblioteca desfaz
}

void MaquinaPonte::configurar(bool tem_token, const char* host_nvs) {
    tem_token_ = tem_token;
    snprintf(host_nvs_, sizeof(host_nvs_), "%s", vazio(host_nvs) ? "" : host_nvs);
}

bool MaquinaPonte::socketAtivo() const {
    return fase_ == Fase::ALigar || fase_ == Fase::AAutenticar || fase_ == Fase::Ligada;
}

AcaoPonte MaquinaPonte::tratarEvento(const EventoPonte& evento, uint32_t agora_ms) {
    using Tipo = EventoPonte::Tipo;

    if (evento.tipo == Tipo::WifiLigado) {
        if (fase_ != Fase::Parada) {
            return {};
        }
        espera_ms_ = PONTE_ESPERA_INICIAL_MS;
        if (!tem_token_) {
            fase_ = Fase::SemConfiguracao;
            estado_ = EstadoPonte::Indisponivel;
            return {};
        }
        estado_ = EstadoPonte::ALigar;  // só nesta primeira tentativa
        return tentar(agora_ms);
    }
    if (evento.tipo == Tipo::WifiPerdido) {
        const bool fechar = socketAtivo();
        fase_ = Fase::Parada;
        estado_ = EstadoPonte::SemWifi;
        return fechar ? AcaoPonte{AcaoPonte::Tipo::Fechar} : AcaoPonte{};
    }

    // Os restantes eventos só contam na fase a que pertencem; fora dela são
    // tardios (de uma tentativa anterior) e ignoram-se.
    switch (evento.tipo) {
        case Tipo::MdnsResolvido:
            return fase_ == Fase::AResolver ? escolher(evento.endereco, agora_ms) : AcaoPonte{};
        case Tipo::MdnsFalhou:
            return fase_ == Fase::AResolver ? escolher(nullptr, agora_ms) : AcaoPonte{};
        case Tipo::TcpFalhou:
            // Não espera pelos 10 s: a espera seguinte começa já (secção 6).
            if (fase_ == Fase::ALigar) {
                falhar(agora_ms, FECHO_DESCONHECIDO);
            }
            return {};
        case Tipo::Aberta:
            if (fase_ != Fase::ALigar) {
                return {};
            }
            fase_ = Fase::AAutenticar;
            return {AcaoPonte::Tipo::EnviarOla};
        case Tipo::MensagemRecebida:
            if (fase_ == Fase::AAutenticar && evento.mensagem == TipoMensagem::BemVindo) {
                fase_ = Fase::Ligada;
                estado_ = EstadoPonte::Ligada;
                espera_ms_ = PONTE_ESPERA_INICIAL_MS;
                ultimo_ping_ms_ = agora_ms;
                a_espera_pong_ = false;
            } else if (fase_ == Fase::Ligada && evento.mensagem == TipoMensagem::Pong) {
                a_espera_pong_ = false;
            }
            return {};
        case Tipo::Fechada:
            // A biblioteca já fechou: não há nada a pedir.
            if (socketAtivo()) {
                falhar(agora_ms, evento.codigo);
            }
            return {};
        default:
            return {};
    }
}

AcaoPonte MaquinaPonte::avancar(uint32_t agora_ms) {
    // Subtrações sem sinal: dão certo mesmo que o contador volte a zero.
    switch (fase_) {
        case Fase::ALigar:
        case Fase::AAutenticar:
            if (agora_ms - inicio_fase_ms_ >= PONTE_LIMITE_TENTATIVA_MS) {
                falhar(agora_ms, FECHO_DESCONHECIDO);
                return {AcaoPonte::Tipo::Fechar};
            }
            break;
        case Fase::Ligada:
            if (a_espera_pong_) {
                if (agora_ms - ultimo_ping_ms_ >= PONTE_LIMITE_PONG_MS) {
                    falhar(agora_ms, FECHO_NORMAL);
                    return {AcaoPonte::Tipo::Fechar};
                }
            } else if (agora_ms - ultimo_ping_ms_ >= PONTE_PERIODO_PING_MS) {
                ultimo_ping_ms_ = agora_ms;
                a_espera_pong_ = true;
                return {AcaoPonte::Tipo::EnviarPing};
            }
            break;
        case Fase::AEsperar:
            if (agora_ms - inicio_fase_ms_ >= espera_ms_) {
                // A próxima espera, se esta tentativa falhar, é o dobro.
                espera_ms_ = espera_ms_ >= PONTE_ESPERA_MAXIMA_MS / 2 ? PONTE_ESPERA_MAXIMA_MS
                                                                      : espera_ms_ * 2;
                return tentar(agora_ms);
            }
            break;
        default:
            break;
    }
    return {};
}

AcaoPonte MaquinaPonte::tentar(uint32_t agora_ms) {
    // Sem cache: cada tentativa resolve o mDNS de novo (secção 1).
    fase_ = Fase::AResolver;
    inicio_fase_ms_ = agora_ms;
    return {AcaoPonte::Tipo::ResolverMdns};
}

AcaoPonte MaquinaPonte::escolher(const char* ip_mdns, uint32_t agora_ms) {
    const EscolhaEndereco escolha = escolherEndereco(ip_mdns, host_nvs_);
    if (escolha.origem == OrigemEndereco::Nenhuma) {
        falhar(agora_ms, FECHO_DESCONHECIDO);
        return {};
    }
    snprintf(endereco_, sizeof(endereco_), "%s", escolha.endereco);
    fase_ = Fase::ALigar;
    inicio_fase_ms_ = agora_ms;  // o tempo limite conta a partir do TCP
    return {AcaoPonte::Tipo::Ligar, endereco_, escolha.origem};
}

void MaquinaPonte::falhar(uint32_t agora_ms, uint16_t codigo) {
    fase_ = Fase::AEsperar;
    inicio_fase_ms_ = agora_ms;
    if (codigo == FECHO_TOKEN_INVALIDO) {
        estado_ = EstadoPonte::TokenInvalido;
        espera_ms_ = PONTE_ESPERA_MAXIMA_MS;
    } else if (codigo == FECHO_VERSAO_INCOMPATIVEL) {
        estado_ = EstadoPonte::VersaoIncompativel;
        espera_ms_ = PONTE_ESPERA_MAXIMA_MS;
    } else {
        estado_ = EstadoPonte::Indisponivel;
    }
}

}  // namespace logica
