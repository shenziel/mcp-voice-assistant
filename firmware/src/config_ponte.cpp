#include "config_ponte.h"

#include <Preferences.h>

#include <cstdio>
#include <cstring>

// Fonte dos valores até haver o portal de RF-CFG-03: secrets.h (RF-CFG-08).
#if __has_include("secrets.h")
#include "secrets.h"
#endif

// secrets.h é a única fonte: cada chave em falta conta como "" e, no arranque,
// APAGA da NVS o valor que lá estivesse (o host e o token). A porta volta a 8765.
#if !defined(PONTE_HOST) || !defined(PONTE_PORTA) || !defined(PONTE_TOKEN)
#warning "PONTE_HOST, PONTE_PORTA ou PONTE_TOKEN em falta em secrets.h: os valores da NVS serao apagados no arranque e a ponte fica indisponivel (ver secrets.example.h)"
#endif
#ifndef PONTE_HOST
#define PONTE_HOST ""
#endif
#ifndef PONTE_PORTA
#define PONTE_PORTA 8765
#endif
#ifndef PONTE_TOKEN
#define PONTE_TOKEN ""
#endif

static_assert(sizeof(PONTE_HOST) <= logica::TAMANHO_ENDERECO, "PONTE_HOST tem mais de 63 caracteres");
static_assert(sizeof(PONTE_TOKEN) <= logica::TOKEN_MAX_CARACTERES + 1, "PONTE_TOKEN tem mais de 64 caracteres");
static_assert(PONTE_PORTA > 0 && PONTE_PORTA <= 65535, "PONTE_PORTA fora de 1 a 65535");

namespace {

constexpr char NAMESPACE[] = "ponte";
constexpr char CHAVE_HOST[] = "host";
constexpr char CHAVE_PORTA[] = "porta";
constexpr char CHAVE_TOKEN[] = "token";

// Lê uma string da NVS; "" se a chave não existir.
void lerTexto(Preferences& nvs, const char* chave, char* destino, size_t tamanho) {
    destino[0] = '\0';
    if (nvs.isKey(chave)) {
        nvs.getString(chave, destino, tamanho);
    }
}

// Só escreve se mudar, para não gastar a flash em cada arranque. Um valor vazio
// apaga a chave: secrets.h é a única fonte. Devolve true se mudou.
bool sincronizarTexto(Preferences& nvs, const char* chave, const char* valor) {
    char atual[logica::TOKEN_MAX_CARACTERES + 1];  // cabe o host e o token
    lerTexto(nvs, chave, atual, sizeof(atual));
    if (strcmp(atual, valor) == 0) {
        return false;
    }
    if (valor[0] == '\0') {
        nvs.remove(chave);
    } else {
        nvs.putString(chave, valor);
    }
    return true;
}

}  // namespace

ConfigPonte carregarConfigPonte() {
    ConfigPonte config{};
    Preferences nvs;
    if (!nvs.begin(NAMESPACE, false)) {
        log_e("NVS: nao abriu o namespace '%s'", NAMESPACE);
        config.porta = PORTA_PONTE_POR_OMISSAO;
        return config;
    }

    if (sincronizarTexto(nvs, CHAVE_HOST, PONTE_HOST)) {
        log_i("NVS: host atualizado a partir de secrets.h");
    }
    const uint16_t porta = PONTE_PORTA;
    if (!nvs.isKey(CHAVE_PORTA) || nvs.getUShort(CHAVE_PORTA) != porta) {
        nvs.putUShort(CHAVE_PORTA, porta);
        log_i("NVS: porta atualizada a partir de secrets.h");
    }
    if (sincronizarTexto(nvs, CHAVE_TOKEN, PONTE_TOKEN)) {
        log_i("NVS: token atualizado a partir de secrets.h");  // nunca o valor
    }

    // A partir daqui só conta o que está na NVS.
    lerTexto(nvs, CHAVE_HOST, config.host, sizeof(config.host));
    lerTexto(nvs, CHAVE_TOKEN, config.token, sizeof(config.token));
    config.porta = nvs.getUShort(CHAVE_PORTA, PORTA_PONTE_POR_OMISSAO);
    if (config.porta == 0) {
        config.porta = PORTA_PONTE_POR_OMISSAO;
    }
    nvs.end();
    return config;
}
