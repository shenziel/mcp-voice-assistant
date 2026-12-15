#include "maquina_pedido.h"

#include <cstdio>
#include <cstring>

#include "texto_ecra.h"

namespace logica {

namespace {

constexpr char TEXTO_REPETE[] = "Repete o pedido";
constexpr char TEXTO_ERRO[] = "Erro: repete";

AcaoPedido acao(AcaoPedido::Tipo tipo) {
    AcaoPedido a;
    a.tipo = tipo;
    return a;
}

AcoesPedido uma(const AcaoPedido& a) {
    AcoesPedido acoes;
    acoes.juntar(a);
    return acoes;
}

}  // namespace

const char* textoErroPedido(const char* codigo) {
    if (codigo != nullptr) {
        if (strcmp(codigo, "nao_percebi") == 0) {
            return "Nao percebi";
        }
        if (strcmp(codigo, "ocupado") == 0) {
            return "Ocupado";
        }
        if (strcmp(codigo, "audio_curto") == 0) {
            return "Curto demais";
        }
    }
    // audio_longo, audio_invalido, tempo_esgotado, stt_falhou e os desconhecidos.
    return TEXTO_ERRO;
}

void MaquinaPedido::mostrar(const char* texto) {
    if (strcmp(texto_, texto) != 0) {
        snprintf(texto_, sizeof(texto_), "%s", texto);
        ++versao_ecra_;
    }
}

void MaquinaPedido::mostrarSegundos() {
    char texto[24];
    snprintf(texto, sizeof(texto), "A ouvir %lus", static_cast<unsigned long>(amostras_ / AUDIO_TAXA));
    mostrar(texto);
}

AcoesPedido MaquinaPedido::carregar(bool ponte_ligada, uint32_t) {
    // Regra 13: sem ponte não grava. Regra 3: nunca dois pedidos ao mesmo tempo.
    if (!ponte_ligada || fase_ != Fase::Livre) {
        return {};
    }
    memcpy(texto_anterior_, texto_, sizeof(texto_));
    fase_ = Fase::PreBuffer;
    captura_ = captura_ == UINT32_MAX ? 1 : captura_ + 1;
    captura_ativa_ = true;
    blocos_ = 0;
    amostras_ = 0;
    mostrarSegundos();
    AcaoPedido a = acao(AcaoPedido::Tipo::IniciarCaptura);
    a.captura = captura_;
    return uma(a);
}

AcoesPedido MaquinaPedido::largar(uint32_t) {
    // Depois do máximo, de um erro ou da ligação perdida a captura já parou:
    // largar só liberta o botão para o pedido seguinte.
    if (!aGravar() || !captura_ativa_) {
        return {};
    }
    captura_ativa_ = false;
    AcaoPedido a = acao(AcaoPedido::Tipo::PararCaptura);
    a.captura = captura_;
    return uma(a);
}

void MaquinaPedido::enviarAte(AcoesPedido& acoes, uint32_t indice, uint32_t amostras) {
    AcaoPedido a = acao(AcaoPedido::Tipo::EnviarBloco);
    a.pedido = pedido_;
    a.captura = captura_;
    a.indice = indice;
    a.amostras = amostras;
    acoes.juntar(a);
}

AcoesPedido MaquinaPedido::bloco(uint32_t captura, uint32_t amostras, uint32_t agora_ms) {
    // Blocos que já estavam na fila quando a captura acabou não contam.
    if (!aGravar() || captura != captura_ || amostras == 0) {
        return {};
    }
    const uint32_t indice = blocos_++;
    AcoesPedido acoes;

    if (fase_ == Fase::PreBuffer) {
        if (indice >= PEDIDO_PENDENTES_MAX) {
            return terminar(TEXTO_REPETE, false);  // blocos pequenos demais
        }
        pendentes_[indice] = amostras;
        amostras_ += amostras;
        mostrarSegundos();
        if (amostras_ < PEDIDO_PRE_BUFFER_AMOSTRAS) {
            return {};  // regra 1: nada sai antes de 0,5 s
        }
        pedido_ = (pedido_ < 1 || pedido_ >= PEDIDO_MAXIMO) ? 1 : pedido_ + 1;  // regra 4
        fase_ = Fase::AGravar;
        AcaoPedido inicio = acao(AcaoPedido::Tipo::EnviarInicio);
        inicio.pedido = pedido_;
        acoes.juntar(inicio);
        for (uint32_t k = 0; k <= indice; ++k) {
            enviarAte(acoes, k, pendentes_[k]);
        }
        return acoes;  // 0,5 s nunca chega ao máximo
    }

    // AGravar: o último bloco é cortado para não passar de 30 s (regra 2).
    const uint32_t cabe = PEDIDO_MAX_AMOSTRAS - amostras_;
    const uint32_t enviar = amostras < cabe ? amostras : cabe;
    amostras_ += enviar;
    enviarAte(acoes, indice, enviar);
    mostrarSegundos();
    if (amostras_ >= PEDIDO_MAX_AMOSTRAS) {
        AcaoPedido fim = acao(AcaoPedido::Tipo::EnviarFim);
        fim.pedido = pedido_;
        fim.motivo = MotivoFim::Maximo;
        acoes.juntar(fim);
        if (captura_ativa_) {
            captura_ativa_ = false;
            AcaoPedido parar = acao(AcaoPedido::Tipo::PararCaptura);
            parar.captura = captura_;
            acoes.juntar(parar);
        }
        fase_ = Fase::AEsperar;
        inicio_espera_ms_ = agora_ms;
    }
    return acoes;
}

AcoesPedido MaquinaPedido::capturaTerminada(uint32_t captura, uint32_t agora_ms) {
    if (!aGravar() || captura != captura_) {
        return {};
    }
    captura_ativa_ = false;
    if (fase_ == Fase::PreBuffer) {
        // Regra 1: menos de 0,5 s. Nada foi enviado; volta ao ecrã anterior.
        fase_ = Fase::Livre;
        mostrar(texto_anterior_);
        return {};
    }
    AcaoPedido fim = acao(AcaoPedido::Tipo::EnviarFim);
    fim.pedido = pedido_;
    fim.motivo = MotivoFim::Largado;
    fase_ = Fase::AEsperar;
    inicio_espera_ms_ = agora_ms;
    return uma(fim);
}

AcoesPedido MaquinaPedido::filaCheia(uint32_t captura, uint32_t) {
    if (!aGravar() || captura != captura_) {
        return {};
    }
    return terminar(TEXTO_REPETE, fase_ == Fase::AGravar);
}

AcoesPedido MaquinaPedido::envioFalhou(uint32_t) {
    if (fase_ != Fase::AGravar && fase_ != Fase::AEsperar) {
        return {};
    }
    return terminar(TEXTO_REPETE, true);
}

AcoesPedido MaquinaPedido::ligacaoPerdida(uint32_t) {
    if (fase_ == Fase::Livre) {
        return {};
    }
    // Regra 11: sem envios (a ligação já não existe).
    return terminar(TEXTO_REPETE, false);
}

AcoesPedido MaquinaPedido::mensagem(const MensagemPonte& m, uint32_t) {
    // Só o pedido em curso, e só depois de audio_inicio (antes disso não tem número).
    if ((fase_ != Fase::AGravar && fase_ != Fase::AEsperar) || m.pedido == SEM_PEDIDO ||
        m.pedido != pedido_) {
        return {};
    }
    switch (m.tipo) {
        case TipoMensagem::Estado:
            if (fase_ == Fase::AEsperar) {
                mostrar("A transcrever");
            }
            return {};
        case TipoMensagem::Transcricao: {
            char texto[PEDIDO_TEXTO_ECRA];
            const char* etiqueta = m.lingua == Lingua::En ? "EN: " : "PT: ";
            const size_t n = strlen(etiqueta);
            memcpy(texto, etiqueta, n);
            transliterar(m.texto, strlen(m.texto), texto + n, sizeof(texto) - n);
            return terminar(texto, false);
        }
        case TipoMensagem::Erro:
            // Mensagem terminal (regra 6); pedido_invalido do pedido em curso
            // também acaba com ele, em vez de esperar 130 s.
            return terminar(textoErroPedido(m.codigo), false);
        default:
            return {};
    }
}

AcoesPedido MaquinaPedido::avancar(uint32_t agora_ms) {
    // Subtração sem sinal: dá certo mesmo que o contador volte a zero.
    if (fase_ == Fase::AEsperar && agora_ms - inicio_espera_ms_ >= PEDIDO_LIMITE_TERMINAL_MS) {
        return terminar(TEXTO_ERRO, false);  // regra 10, sem audio_cancelar
    }
    return {};
}

AcoesPedido MaquinaPedido::terminar(const char* texto, bool cancelar) {
    AcoesPedido acoes;
    if (captura_ativa_) {
        captura_ativa_ = false;
        AcaoPedido parar = acao(AcaoPedido::Tipo::PararCaptura);
        parar.captura = captura_;
        acoes.juntar(parar);
    }
    if (cancelar && (fase_ == Fase::AGravar || fase_ == Fase::AEsperar)) {
        AcaoPedido c = acao(AcaoPedido::Tipo::EnviarCancelar);
        c.pedido = pedido_;
        acoes.juntar(c);
    }
    fase_ = Fase::Livre;
    mostrar(texto != nullptr ? texto : texto_anterior_);
    return acoes;
}

}  // namespace logica
