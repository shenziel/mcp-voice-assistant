// Dispositivo simulado para os testes de integração (tests/test_integracao_fase2.py).
//
// Compila o código real do firmware (firmware/lib/logica/src/protocolo.cpp, com o
// ArduinoJson do env native) para o teste em Python gerar exatamente as mensagens
// que a placa envia e interpretar as respostas da ponte como a placa as interpreta
// (docs/PROTOCOLO.md v1; RF-PON-01, RF-CFG-04).
//
// Uso (uma operação por invocação, resultado no stdout):
//   ola <token> <mac 12 hex> [firmware]   -> JSON do ola (dispositivo formado a partir do MAC)
//   ping <id|-1>                         -> JSON do ping
//   eco <id|-1> <texto>                  -> JSON do eco ("" se o firmware recusar)
//   ler <json>                           -> tipo\tid\tversao\tcodigo\tfecho\ttexto
//   constantes                           -> NOME=valor, uma por linha
#include <cstdio>
#include <cstdlib>
#include <cstring>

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
    }
    return "?";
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

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    char buf[4096];
    const char* op = argv[1];

    if (strcmp(op, "ola") == 0 && argc >= 4) {
        uint8_t mac[6];
        char dispositivo[TAMANHO_DISPOSITIVO];
        if (!lerMac(argv[3], mac) || !formarDispositivo(mac, dispositivo, sizeof(dispositivo))) return 3;
        const char* firmware = argc >= 5 ? argv[4] : "0.2.0";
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
        // O firmware usa um buffer de 384 bytes (TAMANHO_ENVIO em tarefa_ponte.cpp).
        char envio[384];
        if (construirEco(envio, sizeof(envio), argv[3], static_cast<int32_t>(atol(argv[2]))) == 0) {
            return 0;  // recusado: stdout vazio
        }
        fputs(envio, stdout);
        return 0;
    }
    if (strcmp(op, "ler") == 0 && argc >= 3) {
        const MensagemPonte m = interpretarMensagem(argv[2], strlen(argv[2]));
        printf("%s\t%ld\t%ld\t%s\t%u\t%s", nomeTipo(m.tipo), static_cast<long>(m.id),
               static_cast<long>(m.versao), m.codigo, fechoAnunciadoPorErro(m.codigo), m.texto);
        return 0;
    }
    if (strcmp(op, "constantes") == 0) {
        printf("VERSAO_PROTOCOLO=%ld\n", static_cast<long>(VERSAO_PROTOCOLO));
        printf("ECO_MAX_BYTES=%zu\n", ECO_MAX_BYTES);
        printf("TOKEN_MIN_CARACTERES=%zu\n", TOKEN_MIN_CARACTERES);
        printf("TOKEN_MAX_CARACTERES=%zu\n", TOKEN_MAX_CARACTERES);
        printf("TAMANHO_DISPOSITIVO=%zu\n", TAMANHO_DISPOSITIVO);
        printf("FECHO_NORMAL=%u\n", FECHO_NORMAL);
        printf("FECHO_TOKEN_INVALIDO=%u\n", FECHO_TOKEN_INVALIDO);
        printf("FECHO_VERSAO_INCOMPATIVEL=%u\n", FECHO_VERSAO_INCOMPATIVEL);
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
