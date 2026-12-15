// Texto para o ecrã: os tipos de letra atuais só têm ASCII (docs/PROTOCOLO.md,
// secção 8.4; RF-DIS-07). C++ puro, testa-se no computador.
#pragma once

#include <cstddef>
#include <cstdint>

namespace logica {

// Translitera `bytes` de UTF-8 para ASCII visível e escreve em `destino` (com '\0').
// - Letras acentuadas perdem o acento (á→a, Ç→C, ß→ss); aspas e travessões
//   tipográficos passam a ' " -; '…' passa a "...".
// - Controlo (tab, mudança de linha…) passa a espaço; acentos soltos
//   (U+0300 a U+036F, de texto decomposto) desaparecem.
// - Outro carácter, ou UTF-8 inválido, passa a '?' (um por byte inválido).
// Nunca lê além de `bytes` nem escreve além de `tamanho`; corta se não couber,
// sem deixar meia transliteração. O resultado nunca é maior do que `bytes`.
// Devolve o comprimento escrito.
size_t transliterar(const char* texto, size_t bytes, char* destino, size_t tamanho);

// Largura em píxeis dos `n` primeiros caracteres de `texto` (que pode não ter '\0').
using MedirLargura = int32_t (*)(const char* texto, size_t n, void* contexto);

struct LinhaTexto {
    size_t inicio;   // posição no texto original
    size_t tamanho;  // em bytes, sem espaços no fim
};

struct QuebraLinhas {
    size_t linhas;  // linhas preenchidas em `destino`
    bool cortado;   // sobrou texto: a última linha foi encurtada para caber "..."
};

// Parte `texto` (ASCII, terminado em '\0') em linhas que caibam em `largura_max`:
// quebra nos espaços; uma palavra mais larga do que a linha é partida à força.
// Os espaços no início de cada linha saltam-se. Se faltarem linhas, a última é
// encurtada para caber "..." a seguir e `cortado` fica a true.
QuebraLinhas quebrarLinhas(const char* texto, int32_t largura_max, MedirLargura medir,
                           void* contexto, LinhaTexto* destino, size_t max_linhas);

}  // namespace logica
