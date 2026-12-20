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
        if (strcmp(codigo, "opencode_tempo_esgotado") == 0) {
            return "Nao consegui responder";  // secção 9.4, RF-ERR-04
        }
        if (strcmp(codigo, "opencode_falhou") == 0) {
            return "Erro: opencode";
        }
    }
    // audio_longo, audio_invalido, tempo_esgotado, stt_falhou e os desconhecidos.
    return TEXTO_ERRO;
}

void MaquinaPedido::configurarPaginas(size_t colunas, size_t linhas) {
    colunas_ = colunas;
    linhas_ = linhas;
}

void MaquinaPedido::mostrar(const char* texto, bool a_pensar) {
    if (ecra_.resposta || ecra_.a_pensar != a_pensar || strcmp(ecra_.texto, texto) != 0) {
        snprintf(ecra_.texto, sizeof(ecra_.texto), "%s", texto);
        ecra_.a_pensar = a_pensar;
        ecra_.resposta = false;
        ecra_.pagina = 0;
        ecra_.paginas = 1;
        mudou();
    }
}

// Secção 9.4 (RF-DIS-08): transliterada para ASCII e paginada; começa na 1.ª página.
void MaquinaPedido::mostrarResposta(const char* utf8) {
    transliterar(utf8, strlen(utf8), ecra_.texto, sizeof(ecra_.texto));
    ecra_.a_pensar = false;
    ecra_.resposta = true;
    ecra_.pagina = 0;
    ecra_.paginas = static_cast<uint16_t>(paginar(ecra_.texto, colunas_, linhas_, 0, nullptr).paginas);
    mudou();
}

void MaquinaPedido::mostrarOcupado(uint32_t agora_ms) {
    // Um novo toque recomeça os 2 s.
    inicio_ocupado_ms_ = agora_ms;
    if (!ocupado_) {
        ocupado_ = true;
        mudou();
    }
}

void MaquinaPedido::acabarReinicio(const char* texto) {
    reinicio_pendente_ = false;
    mostrar(texto);
}

void MaquinaPedido::copiarEcra(EcraPedido& destino) const {
    if (ocupado_) {
        // Campo a campo, sem um EcraPedido temporário de 2 KB na pilha.
        snprintf(destino.texto, sizeof(destino.texto), "%s", "Ocupado");
        destino.a_pensar = false;
        destino.resposta = false;
        destino.pagina = 0;
        destino.paginas = 1;
    } else {
        destino = ecra_;
    }
}

bool MaquinaPedido::secundarioCurto(uint32_t) {
    if (!respostaNoEcra() || ecra_.paginas <= 1) {
        return false;
    }
    ecra_.pagina = static_cast<uint16_t>((ecra_.pagina + 1) % ecra_.paginas);  // circular
    mudou();
    return true;
}

AcoesPedido MaquinaPedido::secundarioLongo(bool ponte_ligada, uint32_t agora_ms) {
    if (!ponte_ligada) {
        return {};
    }
    // Regra 4 de 9.3: com pedido (ou com um reinício por responder) não envia nada.
    if (fase_ != Fase::Livre || reinicio_pendente_) {
        mostrarOcupado(agora_ms);
        return {};
    }
    if (ocupado_) {
        ocupado_ = false;
        mudou();
    }
    reinicio_id_ = reinicio_id_ >= PEDIDO_MAXIMO ? 0 : reinicio_id_ + 1;
    reinicio_pendente_ = true;
    inicio_reinicio_ms_ = agora_ms;
    AcaoPedido a = acao(AcaoPedido::Tipo::EnviarReiniciar);
    a.id = reinicio_id_;
    return uma(a);
}

void MaquinaPedido::mostrarSegundos() {
    char texto[24];
    snprintf(texto, sizeof(texto), "A ouvir %lus", static_cast<unsigned long>(amostras_ / AUDIO_TAXA));
    mostrar(texto);
}

AcoesPedido MaquinaPedido::carregar(bool ponte_ligada, uint32_t agora_ms) {
    // Regra 13: sem ponte não grava.
    if (!ponte_ligada) {
        return {};
    }
    // Regra 3 e 9.3.4: nunca dois pedidos ao mesmo tempo, nem um pedido a meio
    // de um reinício. Mostra "Ocupado" e não grava.
    if (fase_ != Fase::Livre || reinicio_pendente_) {
        mostrarOcupado(agora_ms);
        return {};
    }
    ocupado_ = false;  // um pedido novo tira o "Ocupado" que ainda estivesse
    anterior_ = ecra_;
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
        ecra_ = anterior_;
        mudou();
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
    if (reinicio_pendente_) {
        // O reinício só começa com o pedido Livre, por isso a falha é dele.
        acabarReinicio(TEXTO_ERRO);
        return {};
    }
    if (!pedidoAtivo()) {
        return {};
    }
    return terminar(TEXTO_REPETE, true);
}

AcoesPedido MaquinaPedido::ligacaoPerdida(uint32_t) {
    if (reinicio_pendente_) {
        acabarReinicio(TEXTO_ERRO);  // a resposta já não vem nesta ligação
    }
    if (fase_ == Fase::Livre) {
        return {};
    }
    // Regra 11: sem envios (a ligação já não existe).
    return terminar(TEXTO_REPETE, false);
}

AcoesPedido MaquinaPedido::mensagem(const MensagemPonte& m, uint32_t agora_ms) {
    // Resposta ao reinício em curso: conversa_reiniciada ou erro com o mesmo `id`
    // e sem `pedido` (a ponte responde `ocupado` se tiver um pedido ativo, 9.1).
    if (reinicio_pendente_ && m.id == reinicio_id_ && m.pedido == SEM_PEDIDO) {
        if (m.tipo == TipoMensagem::ConversaReiniciada) {
            acabarReinicio("Conversa nova");
        } else if (m.tipo == TipoMensagem::Erro) {
            if (strcmp(m.codigo, "ocupado") == 0) {
                reinicio_pendente_ = false;
                mostrarOcupado(agora_ms);
            } else {
                acabarReinicio(TEXTO_ERRO);
            }
        }
        return {};
    }

    // Só o pedido em curso, e só depois de audio_inicio (antes disso não tem número).
    if (!pedidoAtivo() || m.pedido == SEM_PEDIDO || m.pedido != pedido_) {
        return {};
    }
    switch (m.tipo) {
        case TipoMensagem::Estado:
            if (fase_ == Fase::AEsperar) {
                mostrar("A transcrever");
            }
            return {};
        case TipoMensagem::Transcricao: {
            // Na versão 3 não é terminal: o pedido continua até à resposta (8.3.3).
            if (fase_ != Fase::AEsperar) {
                return {};  // a gravar ainda não pode vir; repetida ignora-se
            }
            char texto[PEDIDO_TEXTO_ECRA];
            const char* etiqueta = m.lingua == Lingua::En ? "EN: " : "PT: ";
            const size_t n = strlen(etiqueta);
            memcpy(texto, etiqueta, n);
            transliterar(m.texto, strlen(m.texto), texto + n, sizeof(texto) - n);
            fase_ = Fase::APensar;
            inicio_espera_ms_ = agora_ms;  // começam os 70 s (regra 10)
            mostrar(texto, true);
            return {};
        }
        case TipoMensagem::Resposta: {
            AcoesPedido acoes = terminar(nullptr, false);
            mostrarResposta(m.texto);
            return acoes;
        }
        case TipoMensagem::Erro:
            // Mensagem terminal (regra 6); pedido_invalido do pedido em curso
            // também acaba com ele, em vez de esperar pelo tempo limite.
            return terminar(textoErroPedido(m.codigo), false);
        default:
            return {};
    }
}

AcoesPedido MaquinaPedido::avancar(uint32_t agora_ms) {
    // Subtrações sem sinal: dão certo mesmo que o contador volte a zero.
    if (ocupado_ && agora_ms - inicio_ocupado_ms_ >= PEDIDO_OCUPADO_MS) {
        ocupado_ = false;
        mudou();  // volta o ecrã que estava por baixo
    }
    if (reinicio_pendente_ && agora_ms - inicio_reinicio_ms_ >= PEDIDO_LIMITE_REINICIO_MS) {
        acabarReinicio(TEXTO_ERRO);
    }
    // Regra 10: audio_cancelar, descarta e "Erro: repete".
    if (fase_ == Fase::AEsperar && agora_ms - inicio_espera_ms_ >= PEDIDO_LIMITE_TERMINAL_MS) {
        return terminar(TEXTO_ERRO, true);
    }
    if (fase_ == Fase::APensar && agora_ms - inicio_espera_ms_ >= PEDIDO_LIMITE_RESPOSTA_MS) {
        return terminar(TEXTO_ERRO, true);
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
    if (cancelar && pedidoAtivo()) {
        AcaoPedido c = acao(AcaoPedido::Tipo::EnviarCancelar);
        c.pedido = pedido_;
        acoes.juntar(c);
    }
    fase_ = Fase::Livre;
    if (texto != nullptr) {
        mostrar(texto);
    }
    return acoes;
}

}  // namespace logica
