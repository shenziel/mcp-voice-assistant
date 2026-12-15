// Dispositivo simulado para os testes de integração (tests/test_integracao_fase*.py).
//
// Compila o código real do firmware (firmware/lib/logica/src: protocolo.cpp,
// maquina_pedido.cpp e texto_ecra.cpp, com o ArduinoJson do env native) para o
// teste em Python gerar exatamente as mensagens que a placa envia e interpretar as
// respostas da ponte como a placa (docs/PROTOCOLO.md v2; RF-PON-01, RF-CFG-04,
// RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-ERR-03).
//
// Uso (uma operação por invocação, resultado no stdout):
//   ola <token> <mac 12 hex> [firmware]   -> JSON do ola
//   ping <id|-1>                         -> JSON do ping
//   eco <id|-1> <texto>                  -> JSON do eco ("" se o firmware recusar)
//   inicio <pedido>                      -> JSON do audio_inicio ("" se recusar)
//   fim <pedido> <largado|maximo|->      -> JSON do audio_fim
//   cancelar <pedido>                    -> JSON do audio_cancelar
//   ler <json>                           -> tipo\tid\tversao\tcodigo\tfecho\tpedido\tlingua\ttexto
//   constantes                           -> NOME=valor, uma por linha
//   sessao                               -> MaquinaPedido real, comandos no stdin (ver abaixo)
//   audio                                -> CapturaAudio real + modelo do microfone (ver audio())
//
// Sessão: uma linha por comando, resposta com as ações por ordem e "OK" no fim.
//   carregar <0|1> | largar | bloco <captura> <amostras> | terminada <captura> |
//   fila_cheia <captura> | envio_falhou | perdida | avancar <ms> | msg <json> | ultimo <n>
//   Ações: CAPTURA <c> | PARAR <c> | ENVIAR <json> | BLOCO <indice> <amostras> |
//          e no fim ECRA <texto>, FASE <livre|gravar|esperar> e OK.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <iostream>

#include "captura_audio.h"
#include "maquina_pedido.h"
#include "maquina_ponte.h"
#include "protocolo.h"

using namespace logica;

namespace {

const char* nomeTipo(TipoMensagem t) {
    switch (t) {
        case TipoMensagem::Invalida: return "Invalida";
        case TipoMensagem::Desconhecida: return "Desconhecida";
        case TipoMensagem::BemVindo: return "BemVindo";
        case TipoMensagem::Pong: return "Pong";
        case TipoMensagem::Eco: return "Eco";
        case TipoMensagem::Erro: return "Erro";
        case TipoMensagem::Estado: return "Estado";
        case TipoMensagem::Transcricao: return "Transcricao";
    }
    return "?";
}

const char* nomeLingua(Lingua l) {
    switch (l) {
        case Lingua::Pt: return "pt";
        case Lingua::En: return "en";
        case Lingua::Nenhuma: break;
    }
    return "-";
}

bool lerMac(const char* hex, uint8_t mac[6]) {
    if (strlen(hex) != 12) return false;
    for (int i = 0; i < 6; ++i) {
        char par[3] = {hex[2 * i], hex[2 * i + 1], '\0'};
        char* fim = nullptr;
        mac[i] = static_cast<uint8_t>(strtoul(par, &fim, 16));
        if (fim != par + 2) return false;
    }
    return true;
}

MotivoFim lerMotivo(const char* s) {
    if (strcmp(s, "largado") == 0) return MotivoFim::Largado;
    if (strcmp(s, "maximo") == 0) return MotivoFim::Maximo;
    return MotivoFim::Nenhum;
}

// Imprime as ações como a tarefa da ponte as executaria (tarefa_ponte.cpp).
void imprimir(const AcoesPedido& acoes) {
    char json[384];  // TAMANHO_ENVIO da tarefa da ponte
    for (size_t i = 0; i < acoes.n; ++i) {
        const AcaoPedido& a = acoes.itens[i];
        switch (a.tipo) {
            case AcaoPedido::Tipo::IniciarCaptura:
                printf("CAPTURA %lu\n", static_cast<unsigned long>(a.captura));
                break;
            case AcaoPedido::Tipo::PararCaptura:
                printf("PARAR %lu\n", static_cast<unsigned long>(a.captura));
                break;
            case AcaoPedido::Tipo::EnviarInicio:
                construirAudioInicio(json, sizeof(json), a.pedido);
                printf("ENVIAR %s\n", json);
                break;
            case AcaoPedido::Tipo::EnviarBloco:
                printf("BLOCO %lu %lu\n", static_cast<unsigned long>(a.indice),
                       static_cast<unsigned long>(a.amostras));
                break;
            case AcaoPedido::Tipo::EnviarFim:
                construirAudioFim(json, sizeof(json), a.pedido, a.motivo);
                printf("ENVIAR %s\n", json);
                break;
            case AcaoPedido::Tipo::EnviarCancelar:
                construirAudioCancelar(json, sizeof(json), a.pedido);
                printf("ENVIAR %s\n", json);
                break;
        }
    }
}

int sessao() {
    MaquinaPedido m;
    uint32_t agora = 0;
    std::string linha;
    while (std::getline(std::cin, linha)) {
        const size_t esp = linha.find(' ');
        const std::string cmd = linha.substr(0, esp);
        const std::string resto = esp == std::string::npos ? "" : linha.substr(esp + 1);
        AcoesPedido acoes;
        if (cmd == "carregar") {
            acoes = m.carregar(resto == "1", agora);
        } else if (cmd == "largar") {
            acoes = m.largar(agora);
        } else if (cmd == "bloco") {
            unsigned long c = 0, n = 0;
            sscanf(resto.c_str(), "%lu %lu", &c, &n);
            acoes = m.bloco(static_cast<uint32_t>(c), static_cast<uint32_t>(n), agora);
        } else if (cmd == "terminada") {
            acoes = m.capturaTerminada(static_cast<uint32_t>(strtoul(resto.c_str(), nullptr, 10)), agora);
        } else if (cmd == "fila_cheia") {
            acoes = m.filaCheia(static_cast<uint32_t>(strtoul(resto.c_str(), nullptr, 10)), agora);
        } else if (cmd == "envio_falhou") {
            acoes = m.envioFalhou(agora);
        } else if (cmd == "perdida") {
            acoes = m.ligacaoPerdida(agora);
        } else if (cmd == "avancar") {
            agora += static_cast<uint32_t>(strtoul(resto.c_str(), nullptr, 10));
            acoes = m.avancar(agora);
        } else if (cmd == "msg") {
            static MensagemPonte msg;
            msg = interpretarMensagem(resto.c_str(), resto.size());
            acoes = m.mensagem(msg, agora);
        } else if (cmd == "ultimo") {
            m.definirUltimoPedido(static_cast<int32_t>(strtol(resto.c_str(), nullptr, 10)));
        }
        imprimir(acoes);
        printf("ECRA %s\n", m.textoEcra());
        printf("FASE %s\n", m.livre() ? "livre" : (m.aGravar() ? "gravar" : "esperar"));
        printf("OK\n");
        fflush(stdout);
    }
    return 0;
}

// Réplica de src/tarefa_audio.cpp (bufferPronto, tratarOrdem, pedir) sobre a
// CapturaAudio real e um modelo do M5.Mic: dois lugares, enchidos por ordem,
// com áudio contínuo enquanto houver um pedido na fila; sem pedido, o tempo
// passa e as amostras perdem-se. Cada amostra tem o "instante" como valor, por
// isso os testes veem lacunas, repetições e a ordem.
//   iniciar <c> | parar <c> | tick (o buffer da frente fica completo) |
//   meio (passa meio bloco sem completar nada) | cheia <0|1> | recusa <0|1>
//   Saída: BLOCO <c> <inicio> | FIM <c> | AVISO <c> | PERDIDO <inicio> <n>, e OK.
int audio() {
    CapturaAudio cap;
    size_t mic[CAPTURA_BUFFERS];
    size_t n_mic = 0;
    uint64_t t = 0;              // instante (em amostras) do início do buffer da frente
    uint64_t inicio_frente = 0;  // quando o buffer da frente começou a encher
    bool fila_cheia = false;
    bool recusar = false;
    const uint32_t amostras = 1600;

    auto avisar = [](uint32_t c) { printf("AVISO %lu\n", static_cast<unsigned long>(c)); };
    auto pedir = [&](size_t i) {
        if (recusar || n_mic >= CAPTURA_BUFFERS) {
            const uint32_t c = cap.capturaAtual();
            cap.pedidoRecusado(i);
            avisar(c);
            return;
        }
        if (n_mic == 0) {
            inicio_frente = t;  // começa a encher agora
        }
        mic[n_mic++] = i;
    };
    auto enviarFim = [&](uint32_t c) {
        if (fila_cheia) {
            avisar(c);
        } else {
            printf("FIM %lu\n", static_cast<unsigned long>(c));
        }
    };
    auto bufferPronto = [&](size_t indice, uint64_t inicio) {
        const DecisaoBuffer d = cap.bufferPronto(indice);
        bool enviado = true;
        if (d.enviar) {
            if (fila_cheia) {
                enviado = false;
                cap.falhou(d.captura_dados);
                avisar(d.captura_dados);
            } else {
                printf("BLOCO %lu %llu\n", static_cast<unsigned long>(d.captura_dados),
                       static_cast<unsigned long long>(inicio));
            }
        }
        if (d.enviar_fim && enviado) {
            enviarFim(d.captura_fim);
        }
        if (d.pedir_de_novo && cap.emUso(indice)) {
            pedir(indice);
        }
    };

    std::string linha;
    while (std::getline(std::cin, linha)) {
        const size_t esp = linha.find(' ');
        const std::string cmd = linha.substr(0, esp);
        const std::string resto = esp == std::string::npos ? "" : linha.substr(esp + 1);
        const uint32_t arg = static_cast<uint32_t>(strtoul(resto.c_str(), nullptr, 10));
        if (cmd == "iniciar") {
            size_t livres[CAPTURA_BUFFERS];
            const size_t n = cap.iniciar(arg, livres, CAPTURA_BUFFERS);
            for (size_t k = 0; k < n; ++k) {
                if (cap.aCapturar()) {
                    pedir(livres[k]);
                } else {
                    cap.pedidoRecusado(livres[k]);
                }
            }
        } else if (cmd == "parar") {
            const FimImediato f = cap.parar(arg);
            if (f.enviar_fim) {
                enviarFim(f.captura);
            }
        } else if (cmd == "tick" || cmd == "meio") {
            const uint64_t passo = cmd == "tick" ? amostras : amostras / 2;
            if (n_mic == 0) {
                printf("PERDIDO %llu %llu\n", static_cast<unsigned long long>(t),
                       static_cast<unsigned long long>(passo));
                t += passo;
            } else if (t + passo >= inicio_frente + amostras) {
                // O buffer da frente fica completo; o seguinte começa logo (contínuo).
                const size_t i = mic[0];
                const uint64_t inicio = inicio_frente;
                for (size_t k = 1; k < n_mic; ++k) mic[k - 1] = mic[k];
                --n_mic;
                t = inicio + amostras;
                inicio_frente = t;
                bufferPronto(i, inicio);
            } else {
                t += passo;
            }
        } else if (cmd == "cheia") {
            fila_cheia = resto == "1";
        } else if (cmd == "recusa") {
            recusar = resto == "1";
        }
        printf("T %llu\nOK\n", static_cast<unsigned long long>(t));
        fflush(stdout);
    }
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    char buf[4096];
    const char* op = argv[1];

    if (strcmp(op, "ola") == 0 && argc >= 4) {
        uint8_t mac[6];
        char dispositivo[TAMANHO_DISPOSITIVO];
        if (!lerMac(argv[3], mac) || !formarDispositivo(mac, dispositivo, sizeof(dispositivo))) return 3;
        const char* firmware = argc >= 5 ? argv[4] : "0.3.0";
        if (construirOla(buf, sizeof(buf), argv[2], dispositivo, firmware) == 0) return 4;
        fputs(buf, stdout);
        return 0;
    }
    if (strcmp(op, "ping") == 0 && argc >= 3) {
        if (construirPing(buf, sizeof(buf), static_cast<int32_t>(atol(argv[2]))) == 0) return 4;
        fputs(buf, stdout);
        return 0;
    }
    if (strcmp(op, "eco") == 0 && argc >= 4) {
        char envio[384];
        if (construirEco(envio, sizeof(envio), argv[3], static_cast<int32_t>(atol(argv[2]))) == 0) {
            return 0;  // recusado: stdout vazio
        }
        fputs(envio, stdout);
        return 0;
    }
    if (strcmp(op, "inicio") == 0 && argc >= 3) {
        if (construirAudioInicio(buf, sizeof(buf), static_cast<int32_t>(atol(argv[2]))) != 0) fputs(buf, stdout);
        return 0;
    }
    if (strcmp(op, "fim") == 0 && argc >= 4) {
        if (construirAudioFim(buf, sizeof(buf), static_cast<int32_t>(atol(argv[2])), lerMotivo(argv[3])) != 0) {
            fputs(buf, stdout);
        }
        return 0;
    }
    if (strcmp(op, "cancelar") == 0 && argc >= 3) {
        if (construirAudioCancelar(buf, sizeof(buf), static_cast<int32_t>(atol(argv[2]))) != 0) fputs(buf, stdout);
        return 0;
    }
    if (strcmp(op, "ler") == 0 && argc >= 3) {
        const MensagemPonte m = interpretarMensagem(argv[2], strlen(argv[2]));
        printf("%s\t%ld\t%ld\t%s\t%u\t%ld\t%s\t%s", nomeTipo(m.tipo), static_cast<long>(m.id),
               static_cast<long>(m.versao), m.codigo, fechoAnunciadoPorErro(m.codigo),
               static_cast<long>(m.pedido), nomeLingua(m.lingua), m.texto);
        return 0;
    }
    if (strcmp(op, "sessao") == 0) {
        return sessao();
    }
    if (strcmp(op, "audio") == 0) {
        return audio();
    }
    if (strcmp(op, "constantes") == 0) {
        printf("VERSAO_PROTOCOLO=%ld\n", static_cast<long>(VERSAO_PROTOCOLO));
        printf("ECO_MAX_BYTES=%zu\n", ECO_MAX_BYTES);
        printf("TRANSCRICAO_MAX_BYTES=%zu\n", TRANSCRICAO_MAX_BYTES);
        printf("TOKEN_MIN_CARACTERES=%zu\n", TOKEN_MIN_CARACTERES);
        printf("TOKEN_MAX_CARACTERES=%zu\n", TOKEN_MAX_CARACTERES);
        printf("TAMANHO_DISPOSITIVO=%zu\n", TAMANHO_DISPOSITIVO);
        printf("FECHO_NORMAL=%u\n", FECHO_NORMAL);
        printf("FECHO_TOKEN_INVALIDO=%u\n", FECHO_TOKEN_INVALIDO);
        printf("FECHO_VERSAO_INCOMPATIVEL=%u\n", FECHO_VERSAO_INCOMPATIVEL);
        printf("AUDIO_TAXA=%lu\n", static_cast<unsigned long>(AUDIO_TAXA));
        printf("AUDIO_CANAIS=%lu\n", static_cast<unsigned long>(AUDIO_CANAIS));
        printf("AUDIO_BYTES_AMOSTRA=%lu\n", static_cast<unsigned long>(AUDIO_BYTES_AMOSTRA));
        printf("PEDIDO_PRE_BUFFER_AMOSTRAS=%lu\n", static_cast<unsigned long>(PEDIDO_PRE_BUFFER_AMOSTRAS));
        printf("PEDIDO_MAX_AMOSTRAS=%lu\n", static_cast<unsigned long>(PEDIDO_MAX_AMOSTRAS));
        printf("PEDIDO_LIMITE_TERMINAL_MS=%lu\n", static_cast<unsigned long>(PEDIDO_LIMITE_TERMINAL_MS));
        printf("PEDIDO_MAXIMO=%ld\n", static_cast<long>(PEDIDO_MAXIMO));
        printf("PEDIDO_PENDENTES_MAX=%zu\n", PEDIDO_PENDENTES_MAX);
        printf("PONTE_LIMITE_TENTATIVA_MS=%lu\n", static_cast<unsigned long>(PONTE_LIMITE_TENTATIVA_MS));
        printf("PONTE_PERIODO_PING_MS=%lu\n", static_cast<unsigned long>(PONTE_PERIODO_PING_MS));
        printf("PONTE_LIMITE_PONG_MS=%lu\n", static_cast<unsigned long>(PONTE_LIMITE_PONG_MS));
        printf("PONTE_ESPERA_INICIAL_MS=%lu\n", static_cast<unsigned long>(PONTE_ESPERA_INICIAL_MS));
        printf("PONTE_ESPERA_MAXIMA_MS=%lu\n", static_cast<unsigned long>(PONTE_ESPERA_MAXIMA_MS));
        printf("TAMANHO_ENDERECO=%zu\n", TAMANHO_ENDERECO);
        printf("PONTE_RELIGACAO_BIBLIOTECA_MS=%lu\n", static_cast<unsigned long>(PONTE_RELIGACAO_BIBLIOTECA_MS));
        return 0;
    }
    return 2;
}
