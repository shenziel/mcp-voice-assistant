#include "protocolo.h"

#include <ArduinoJson.h>

#include <cstdio>
#include <cstring>

namespace logica {

namespace {

size_t escrever(const JsonDocument& doc, char* destino, size_t tamanho) {
    // measureJson não conta o '\0'; sem espaço não se escreve nada cortado.
    if (destino == nullptr || measureJson(doc) + 1 > tamanho) {
        return 0;
    }
    return serializeJson(doc, destino, tamanho);
}

void copiar(char* destino, size_t tamanho, const char* origem) {
    snprintf(destino, tamanho, "%s", origem);
}

}  // namespace

MensagemPonte interpretarMensagem(const char* json, size_t tamanho) {
    MensagemPonte m;
    JsonDocument doc;
    if (json == nullptr || deserializeJson(doc, json, tamanho) != DeserializationError::Ok ||
        !doc.is<JsonObject>() || !doc["tipo"].is<const char*>()) {
        return m;
    }

    if (!doc["id"].isNull()) {
        // is<int32_t>() rejeita reais e valores fora do intervalo.
        if (!doc["id"].is<int32_t>() || doc["id"].as<int32_t>() < 0) {
            return m;
        }
        m.id = doc["id"].as<int32_t>();
    }

    const char* tipo = doc["tipo"];
    if (strcmp(tipo, "bem_vindo") == 0) {
        if (!doc["versao"].is<int32_t>()) {
            return m;
        }
        m.versao = doc["versao"].as<int32_t>();
        m.tipo = TipoMensagem::BemVindo;
    } else if (strcmp(tipo, "pong") == 0) {
        m.tipo = TipoMensagem::Pong;
    } else if (strcmp(tipo, "eco") == 0) {
        const char* texto = doc["texto"];
        const size_t bytes = texto == nullptr ? 0 : strlen(texto);
        if (!doc["texto"].is<const char*>() || bytes < 1 || bytes > ECO_MAX_BYTES) {
            return m;
        }
        copiar(m.texto, sizeof(m.texto), texto);
        m.tipo = TipoMensagem::Eco;
    } else if (strcmp(tipo, "erro") == 0) {
        if (!doc["codigo"].is<const char*>()) {
            return m;
        }
        copiar(m.codigo, sizeof(m.codigo), doc["codigo"].as<const char*>());
        m.tipo = TipoMensagem::Erro;
    } else {
        m.tipo = TipoMensagem::Desconhecida;
    }
    return m;
}

size_t construirOla(char* destino, size_t tamanho, const char* token, const char* dispositivo,
                    const char* firmware) {
    if (token == nullptr || dispositivo == nullptr) {
        return 0;
    }
    JsonDocument doc;
    doc["tipo"] = "ola";
    doc["versao"] = VERSAO_PROTOCOLO;
    doc["token"] = token;
    doc["dispositivo"] = dispositivo;
    if (firmware != nullptr) {
        doc["firmware"] = firmware;
    }
    return escrever(doc, destino, tamanho);
}

size_t construirPing(char* destino, size_t tamanho, int32_t id) {
    JsonDocument doc;
    doc["tipo"] = "ping";
    if (id >= 0) {
        doc["id"] = id;
    }
    return escrever(doc, destino, tamanho);
}

size_t construirEco(char* destino, size_t tamanho, const char* texto, int32_t id) {
    const size_t bytes = texto == nullptr ? 0 : strlen(texto);
    if (bytes < 1 || bytes > ECO_MAX_BYTES) {
        return 0;
    }
    JsonDocument doc;
    doc["tipo"] = "eco";
    doc["texto"] = texto;
    if (id >= 0) {
        doc["id"] = id;
    }
    return escrever(doc, destino, tamanho);
}

uint16_t fechoAnunciadoPorErro(const char* codigo) {
    if (codigo == nullptr) {
        return FECHO_DESCONHECIDO;
    }
    if (strcmp(codigo, "token_invalido") == 0) {
        return FECHO_TOKEN_INVALIDO;
    }
    if (strcmp(codigo, "versao_incompativel") == 0) {
        return FECHO_VERSAO_INCOMPATIVEL;
    }
    return FECHO_DESCONHECIDO;
}

bool tokenComTamanhoValido(const char* token) {
    if (token == nullptr) {
        return false;
    }
    const size_t n = strlen(token);
    return n >= TOKEN_MIN_CARACTERES && n <= TOKEN_MAX_CARACTERES;
}

bool formarDispositivo(const uint8_t mac[6], char* destino, size_t tamanho) {
    if (mac == nullptr || destino == nullptr || tamanho < TAMANHO_DISPOSITIVO) {
        return false;
    }
    snprintf(destino, tamanho, "m5s3-%02x%02x%02x", mac[3], mac[4], mac[5]);
    return true;
}

}  // namespace logica
