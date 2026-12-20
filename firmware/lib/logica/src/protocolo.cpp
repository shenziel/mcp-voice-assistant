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

bool pedidoValido(int32_t pedido) { return pedido >= 1; }  // int32_t já limita a 2^31-1

// `pedido` de uma mensagem recebida: inteiro de 1 a 2^31-1. Devolve false se
// estiver presente e for inválido, ou se faltar e for obrigatório.
bool lerPedido(JsonVariantConst campo, bool obrigatorio, int32_t& pedido) {
    if (campo.isNull()) {
        return !obrigatorio;
    }
    // is<int32_t>() rejeita reais e valores fora do intervalo.
    if (!campo.is<int32_t>() || !pedidoValido(campo.as<int32_t>())) {
        return false;
    }
    pedido = campo.as<int32_t>();
    return true;
}

// Texto UTF-8 com 1 a `maximo` bytes.
bool lerTexto(JsonVariantConst campo, size_t maximo, char* destino, size_t tamanho) {
    if (!campo.is<const char*>()) {
        return false;
    }
    const char* texto = campo.as<const char*>();
    const size_t bytes = strlen(texto);
    if (bytes < 1 || bytes > maximo || bytes >= tamanho) {
        return false;
    }
    memcpy(destino, texto, bytes + 1);
    return true;
}

Lingua lerLingua(JsonVariantConst campo) {
    if (!campo.is<const char*>()) {
        return Lingua::Nenhuma;
    }
    const char* lingua = campo.as<const char*>();
    if (strcmp(lingua, "pt") == 0) {
        return Lingua::Pt;
    }
    if (strcmp(lingua, "en") == 0) {
        return Lingua::En;
    }
    return Lingua::Nenhuma;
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
        if (!lerTexto(doc["texto"], ECO_MAX_BYTES, m.texto, sizeof(m.texto))) {
            return m;
        }
        m.tipo = TipoMensagem::Eco;
    } else if (strcmp(tipo, "erro") == 0) {
        // `pedido` é opcional: só os erros de um pedido o levam (secção 5).
        if (!doc["codigo"].is<const char*>() || !lerPedido(doc["pedido"], false, m.pedido)) {
            return m;
        }
        copiar(m.codigo, sizeof(m.codigo), doc["codigo"].as<const char*>());
        m.tipo = TipoMensagem::Erro;
    } else if (strcmp(tipo, "estado") == 0) {
        if (!lerPedido(doc["pedido"], true, m.pedido) || !doc["estado"].is<const char*>()) {
            return m;
        }
        // Um estado novo, de uma versão futura, ignora-se sem erro.
        m.tipo = strcmp(doc["estado"].as<const char*>(), "a_transcrever") == 0
                     ? TipoMensagem::Estado
                     : TipoMensagem::Desconhecida;
    } else if (strcmp(tipo, "transcricao") == 0) {
        m.lingua = lerLingua(doc["lingua"]);
        if (!lerPedido(doc["pedido"], true, m.pedido) || m.lingua == Lingua::Nenhuma ||
            !lerTexto(doc["texto"], TRANSCRICAO_MAX_BYTES, m.texto, sizeof(m.texto))) {
            m.pedido = SEM_PEDIDO;
            m.lingua = Lingua::Nenhuma;
            return m;
        }
        m.tipo = TipoMensagem::Transcricao;
    } else if (strcmp(tipo, "resposta") == 0) {
        if (!lerPedido(doc["pedido"], true, m.pedido) ||
            !lerTexto(doc["texto"], RESPOSTA_MAX_BYTES, m.texto, sizeof(m.texto))) {
            m.pedido = SEM_PEDIDO;
            return m;
        }
        m.tipo = TipoMensagem::Resposta;
    } else if (strcmp(tipo, "conversa_reiniciada") == 0) {
        m.tipo = TipoMensagem::ConversaReiniciada;  // só `id`, já lido acima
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

size_t construirAudioInicio(char* destino, size_t tamanho, int32_t pedido) {
    if (!pedidoValido(pedido)) {
        return 0;
    }
    JsonDocument doc;
    doc["tipo"] = "audio_inicio";
    doc["pedido"] = pedido;
    doc["formato"] = AUDIO_FORMATO;
    doc["taxa"] = AUDIO_TAXA;
    doc["canais"] = AUDIO_CANAIS;
    return escrever(doc, destino, tamanho);
}

size_t construirAudioFim(char* destino, size_t tamanho, int32_t pedido, MotivoFim motivo) {
    if (!pedidoValido(pedido)) {
        return 0;
    }
    JsonDocument doc;
    doc["tipo"] = "audio_fim";
    doc["pedido"] = pedido;
    if (motivo == MotivoFim::Largado) {
        doc["motivo"] = "largado";
    } else if (motivo == MotivoFim::Maximo) {
        doc["motivo"] = "maximo";
    }
    return escrever(doc, destino, tamanho);
}

size_t construirAudioCancelar(char* destino, size_t tamanho, int32_t pedido) {
    if (!pedidoValido(pedido)) {
        return 0;
    }
    JsonDocument doc;
    doc["tipo"] = "audio_cancelar";
    doc["pedido"] = pedido;
    return escrever(doc, destino, tamanho);
}

size_t construirConversaReiniciar(char* destino, size_t tamanho, int32_t id) {
    JsonDocument doc;
    doc["tipo"] = "conversa_reiniciar";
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
