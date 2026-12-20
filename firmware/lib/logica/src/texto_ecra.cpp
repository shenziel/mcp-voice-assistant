#include "texto_ecra.h"

#include <cstring>

namespace logica {

namespace {

constexpr uint32_t INVALIDO = 0xFFFFFFFF;

// U+0100 a U+017F (Latin Extended-A): a letra base de cada carácter, por ordem.
constexpr char LATIM_A[] =
    "AaAaAaCcCcCcCcDd"
    "DdEeEeEeEeEeGgGg"
    "GgGgHhHhIiIiIiIi"
    "IiIiJjKkkLlLlLlL"
    "lLlNnNnNnnNnOoOo"
    "OoOoRrRrRrSsSsSs"
    "SsTtTtTtUuUuUuUu"
    "UuUuWwYyYZzZzZzs";
static_assert(sizeof(LATIM_A) == 0x80 + 1, "uma letra por carácter de U+0100 a U+017F");

// U+00C0 a U+00FF (Latin-1): as letras simples; '\0' marca os casos à parte.
constexpr char LATIM_1[] =
    "AAAAAA\0CEEEEIIII"
    "DNOOOOOxOUUUUY\0\0"
    "aaaaaa\0ceeeeiiii"
    "dnooooo/ouuuuy\0y";
static_assert(sizeof(LATIM_1) == 0x40 + 1, "um carácter por posição de U+00C0 a U+00FF");

// Lê um carácter UTF-8 em `texto[i..bytes)`. Rejeita formas longas, surrogates,
// acima de U+10FFFF e sequências cortadas. Em caso de erro devolve INVALIDO e
// avança um byte.
uint32_t lerUtf8(const unsigned char* texto, size_t bytes, size_t& i) {
    const unsigned char c = texto[i];
    if (c < 0x80) {
        ++i;
        return c;
    }
    size_t extra;
    uint32_t cp;
    unsigned char min2 = 0x80;
    unsigned char max2 = 0xBF;
    if (c >= 0xC2 && c <= 0xDF) {
        extra = 1;
        cp = c & 0x1F;
    } else if (c >= 0xE0 && c <= 0xEF) {
        extra = 2;
        cp = c & 0x0F;
        if (c == 0xE0) {
            min2 = 0xA0;  // sem formas longas
        } else if (c == 0xED) {
            max2 = 0x9F;  // sem surrogates
        }
    } else if (c >= 0xF0 && c <= 0xF4) {
        extra = 3;
        cp = c & 0x07;
        if (c == 0xF0) {
            min2 = 0x90;
        } else if (c == 0xF4) {
            max2 = 0x8F;  // até U+10FFFF
        }
    } else {
        ++i;  // continuação solta, 0xC0, 0xC1 ou 0xF5 a 0xFF
        return INVALIDO;
    }
    if (bytes - i <= extra) {
        ++i;  // sequência cortada no fim
        return INVALIDO;
    }
    for (size_t k = 1; k <= extra; ++k) {
        const unsigned char seguinte = texto[i + k];
        const unsigned char minimo = k == 1 ? min2 : 0x80;
        const unsigned char maximo = k == 1 ? max2 : 0xBF;
        if (seguinte < minimo || seguinte > maximo) {
            ++i;
            return INVALIDO;
        }
        cp = (cp << 6) | (seguinte & 0x3F);
    }
    i += extra + 1;
    return cp;
}

// Texto ASCII que substitui `cp` ("" para os acentos soltos). `um` guarda os
// casos de um só carácter.
const char* paraAscii(uint32_t cp, char um[2]) {
    um[1] = '\0';
    if (cp == INVALIDO) {
        um[0] = '?';
        return um;
    }
    if (cp < 0x20 || cp == 0x7F || (cp >= 0x80 && cp < 0xA0)) {
        um[0] = ' ';  // controlo
        return um;
    }
    if (cp < 0x7F) {
        um[0] = static_cast<char>(cp);
        return um;
    }
    if (cp >= 0x300 && cp <= 0x36F) {
        return "";  // acento combinado com a letra anterior
    }
    if (cp >= 0xC0 && cp <= 0xFF) {
        switch (cp) {
            case 0xC6: return "AE";
            case 0xDE: return "TH";
            case 0xDF: return "ss";
            case 0xE6: return "ae";
            case 0xFE: return "th";
            default:
                um[0] = LATIM_1[cp - 0xC0];
                return um;
        }
    }
    if (cp >= 0x100 && cp <= 0x17F) {
        switch (cp) {
            case 0x132: return "IJ";
            case 0x133: return "ij";
            case 0x152: return "OE";
            case 0x153: return "oe";
            default:
                um[0] = LATIM_A[cp - 0x100];
                return um;
        }
    }
    switch (cp) {
        case 0xA0: um[0] = ' '; return um;   // espaço sem quebra
        case 0xA1: um[0] = '!'; return um;
        case 0xAA: um[0] = 'a'; return um;   // ª
        case 0xAB:                           // «
        case 0xBB: um[0] = '"'; return um;   // »
        case 0xB4: um[0] = '\''; return um;  // ´
        case 0xB7: um[0] = '.'; return um;
        case 0xB0:                           // °
        case 0xBA: um[0] = 'o'; return um;   // º
        case 0xBF: um[0] = '?'; return um;   // ¿
        case 0x2010: case 0x2011: case 0x2012: case 0x2013: case 0x2014: case 0x2015:
            um[0] = '-';
            return um;
        case 0x2018: case 0x2019: case 0x201A: case 0x201B: case 0x2039: case 0x203A:
            um[0] = '\'';
            return um;
        case 0x201C: case 0x201D: case 0x201E: case 0x201F:
            um[0] = '"';
            return um;
        case 0x2022: um[0] = '*'; return um;
        case 0x2026: return "...";
        case 0x20AC: return "EUR";
        default:
            um[0] = '?';
            return um;
    }
}

bool espaco(char c) { return c == ' '; }

}  // namespace

size_t transliterar(const char* texto, size_t bytes, char* destino, size_t tamanho) {
    if (destino == nullptr || tamanho == 0) {
        return 0;
    }
    size_t escritos = 0;
    destino[0] = '\0';
    if (texto == nullptr) {
        return 0;
    }
    const auto* origem = reinterpret_cast<const unsigned char*>(texto);
    size_t i = 0;
    while (i < bytes) {
        char um[2];
        const char* ascii = paraAscii(lerUtf8(origem, bytes, i), um);
        const size_t n = strlen(ascii);
        if (escritos + n + 1 > tamanho) {
            break;  // não cabe: corta antes, nunca a meio
        }
        memcpy(destino + escritos, ascii, n);
        escritos += n;
    }
    destino[escritos] = '\0';
    return escritos;
}

namespace {

// A linha que começa em `pos` (depois de saltar os espaços): o maior prefixo que
// cabe em `largura_max`, cortado no último espaço; uma palavra mais larga do que
// a linha é partida à força. Avança `pos` para o início da seguinte. Devolve
// false se já não houver texto.
bool proximaLinha(const char* texto, size_t n, size_t& pos, int32_t largura_max, MedirLargura medir,
                  void* contexto, LinhaTexto& linha) {
    while (pos < n && espaco(texto[pos])) {
        ++pos;
    }
    if (pos >= n) {
        return false;
    }
    size_t fim = pos;
    while (fim < n && medir(texto + pos, fim + 1 - pos, contexto) <= largura_max) {
        ++fim;
    }
    size_t proximo;
    if (fim == n || espaco(texto[fim])) {
        proximo = fim;
    } else {
        size_t corte = fim;
        while (corte > pos && !espaco(texto[corte - 1])) {
            --corte;
        }
        if (corte > pos) {
            fim = corte;  // quebra no último espaço
        } else if (fim == pos) {
            fim = pos + 1;  // nem um carácter cabe: põe um, para avançar
        }
        proximo = fim;
    }
    while (fim > pos && espaco(texto[fim - 1])) {
        --fim;
    }
    linha = {pos, fim - pos};
    pos = proximo;
    return true;
}

// Largura fixa: cada carácter conta 1.
int32_t contarCaracteres(const char*, size_t n, void*) { return static_cast<int32_t>(n); }

}  // namespace

QuebraLinhas quebrarLinhas(const char* texto, int32_t largura_max, MedirLargura medir,
                           void* contexto, LinhaTexto* destino, size_t max_linhas) {
    QuebraLinhas r{0, false};
    if (texto == nullptr || medir == nullptr || (destino == nullptr && max_linhas > 0)) {
        return r;
    }
    const size_t n = strlen(texto);
    size_t pos = 0;
    LinhaTexto linha;
    while (proximaLinha(texto, n, pos, largura_max, medir, contexto, linha)) {
        if (r.linhas == max_linhas) {
            r.cortado = true;
            break;
        }
        destino[r.linhas++] = linha;
    }

    if (r.cortado && r.linhas > 0) {
        LinhaTexto& ultima = destino[r.linhas - 1];
        const int32_t reticencias = medir("...", 3, contexto);
        while (ultima.tamanho > 0 &&
               (medir(texto + ultima.inicio, ultima.tamanho, contexto) + reticencias > largura_max ||
                espaco(texto[ultima.inicio + ultima.tamanho - 1]))) {
            --ultima.tamanho;
        }
    }
    return r;
}

PaginaTexto paginar(const char* texto, size_t colunas, size_t linhas_pagina, size_t pagina,
                    LinhaTexto* destino) {
    PaginaTexto r{0, 0, 1};
    if (texto == nullptr || colunas == 0 || linhas_pagina == 0) {
        return r;
    }
    const size_t n = strlen(texto);
    const auto largura = static_cast<int32_t>(colunas);

    // 1.ª passagem: conta as linhas (no máximo 2000 caracteres, por isso é barato
    // repetir em vez de guardar todas as linhas).
    size_t total = 0;
    size_t pos = 0;
    LinhaTexto linha;
    while (proximaLinha(texto, n, pos, largura, contarCaracteres, nullptr, linha)) {
        ++total;
    }
    r.paginas = total == 0 ? 1 : (total + linhas_pagina - 1) / linhas_pagina;
    r.pagina = pagina % r.paginas;
    if (destino == nullptr) {
        return r;
    }

    // 2.ª passagem: só as linhas da página pedida.
    const size_t primeira = r.pagina * linhas_pagina;
    size_t indice = 0;
    pos = 0;
    while (r.linhas < linhas_pagina &&
           proximaLinha(texto, n, pos, largura, contarCaracteres, nullptr, linha)) {
        if (indice++ >= primeira) {
            destino[r.linhas++] = linha;
        }
    }
    return r;
}

}  // namespace logica
