#include <texto_ecra.h>
#include <unity.h>

#include <cstring>
#include <string>

using logica::LinhaTexto;
using logica::QuebraLinhas;

void setUp() {}
void tearDown() {}

static std::string ascii(const std::string& utf8, size_t tamanho = 256) {
    char buf[1100];
    const size_t n = logica::transliterar(utf8.data(), utf8.size(), buf, tamanho);
    TEST_ASSERT_EQUAL_size_t(strlen(buf), n);
    return buf;
}

// Tipo de letra fixo de teste: cada carácter tem 1 px.
static int32_t larguraFixa(const char*, size_t n, void*) { return static_cast<int32_t>(n); }

// "i" e "l" estreitos (1 px), o resto 2 px, como num tipo de letra proporcional.
static int32_t larguraProporcional(const char* texto, size_t n, void*) {
    int32_t total = 0;
    for (size_t i = 0; i < n; ++i) {
        total += (texto[i] == 'i' || texto[i] == 'l') ? 1 : 2;
    }
    return total;
}

static std::string linha(const char* texto, const LinhaTexto& l) { return std::string(texto + l.inicio, l.tamanho); }

void test_exemplo_do_criterio() {
    TEST_ASSERT_EQUAL_STRING("Que horas sao? C", ascii("Que horas s\xc3\xa3o? \xc3\x87").c_str());
}

void test_acentos_portugueses() {
    TEST_ASSERT_EQUAL_STRING("aaaaa AAAAA eee EEE iii ooooo OOO uuu Uc C",
                             ascii("\xc3\xa1\xc3\xa0\xc3\xa2\xc3\xa3\xc3\xa4 \xc3\x81\xc3\x80\xc3\x82\xc3\x83\xc3\x84 "
                                   "\xc3\xa9\xc3\xa8\xc3\xaa \xc3\x89\xc3\x88\xc3\x8a \xc3\xad\xc3\xac\xc3\xae "
                                   "\xc3\xb3\xc3\xb2\xc3\xb4\xc3\xb5\xc3\xb6 \xc3\x93\xc3\x94\xc3\x95 "
                                   "\xc3\xba\xc3\xb9\xc3\xbc \xc3\x9a\xc3\xa7 \xc3\x87")
                                 .c_str());
}

void test_outros_caracteres() {
    TEST_ASSERT_EQUAL_STRING("strasse AEsir oeuvre", ascii("stra\xc3\x9f" "e \xc3\x86sir \xc5\x93uvre").c_str());
    TEST_ASSERT_EQUAL_STRING("'ola' \"sim\" - ... 5 EUR 1o 2a",
                             ascii("\xe2\x80\x98ola\xe2\x80\x99 \xe2\x80\x9csim\xe2\x80\x9d \xe2\x80\x94 "
                                   "\xe2\x80\xa6 5 \xe2\x82\xac 1\xc2\xba 2\xc2\xaa")
                                 .c_str());
    TEST_ASSERT_EQUAL_STRING("Lodz Sao", ascii("\xc5\x81\xc3\xb3" "d\xc5\xba S\xc3\xa3o").c_str());
    // Acento combinado (texto decomposto): desaparece.
    TEST_ASSERT_EQUAL_STRING("sao", ascii("sa\xcc\x83o").c_str());
    // Controlo passa a espaço; fora do latim passa a '?'.
    TEST_ASSERT_EQUAL_STRING("a b c", ascii("a\tb\nc").c_str());
    TEST_ASSERT_EQUAL_STRING("? ?", ascii("\xe4\xbd\xa0 \xf0\x9f\x98\x80").c_str());
}

void test_utf8_invalido_nao_rebenta() {
    TEST_ASSERT_EQUAL_STRING("a?b", ascii("a\x80" "b").c_str());           // continuação solta
    TEST_ASSERT_EQUAL_STRING("??", ascii("\xc0\xaf").c_str());              // forma longa
    TEST_ASSERT_EQUAL_STRING("???", ascii("\xed\xa0\x80").c_str());         // surrogate
    TEST_ASSERT_EQUAL_STRING("????", ascii("\xf4\x90\x80\x80").c_str());    // acima de U+10FFFF
    TEST_ASSERT_EQUAL_STRING("x?", ascii("x\xc3").c_str());                 // cortado no fim
    TEST_ASSERT_EQUAL_STRING("??", ascii("\xe2\x82").c_str());
    TEST_ASSERT_EQUAL_STRING("?a", ascii("\xc3" "a").c_str());              // falta a continuação
    TEST_ASSERT_EQUAL_STRING("??", ascii("\xff\xfe").c_str());
    // Todos os valores de byte, em qualquer posição: nunca escreve a mais.
    std::string tudo;
    for (int i = 255; i >= 0; --i) {
        tudo.push_back(static_cast<char>(i));
    }
    char buf[300];
    const size_t n = logica::transliterar(tudo.data(), tudo.size(), buf, sizeof(buf));
    TEST_ASSERT_TRUE(n <= tudo.size());
    for (size_t i = 0; i < n; ++i) {
        TEST_ASSERT_TRUE(buf[i] >= ' ' && buf[i] <= '~');
    }
}

void test_transliterar_corta_sem_passar_o_tamanho() {
    char buf[6];
    TEST_ASSERT_EQUAL_size_t(5, logica::transliterar("abcdefgh", 8, buf, sizeof(buf)));
    TEST_ASSERT_EQUAL_STRING("abcde", buf);
    // Não deixa meia transliteração: "..." não cabe inteiro depois de "abc".
    TEST_ASSERT_EQUAL_size_t(3, logica::transliterar("abc\xe2\x80\xa6", 6, buf, sizeof(buf)));
    TEST_ASSERT_EQUAL_STRING("abc", buf);
    // Só lê `bytes`, mesmo sem '\0'.
    const char sem_fim[3] = {'x', 'y', 'z'};
    TEST_ASSERT_EQUAL_size_t(2, logica::transliterar(sem_fim, 2, buf, sizeof(buf)));
    TEST_ASSERT_EQUAL_STRING("xy", buf);
    TEST_ASSERT_EQUAL_size_t(0, logica::transliterar(nullptr, 3, buf, sizeof(buf)));
    TEST_ASSERT_EQUAL_STRING("", buf);
    TEST_ASSERT_EQUAL_size_t(0, logica::transliterar("abc", 3, buf, 0));
}

void test_quebra_nos_espacos_e_respeita_a_largura() {
    const char* texto = "Que horas sao agora em Lisboa?";
    LinhaTexto l[5];
    const QuebraLinhas q = logica::quebrarLinhas(texto, 10, larguraFixa, nullptr, l, 5);
    TEST_ASSERT_EQUAL_size_t(3, q.linhas);
    TEST_ASSERT_FALSE(q.cortado);
    TEST_ASSERT_EQUAL_STRING("Que horas", linha(texto, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("sao agora", linha(texto, l[1]).c_str());
    TEST_ASSERT_EQUAL_STRING("em Lisboa?", linha(texto, l[2]).c_str());
    for (size_t i = 0; i < q.linhas; ++i) {
        TEST_ASSERT_TRUE(larguraFixa(texto + l[i].inicio, l[i].tamanho, nullptr) <= 10);
    }
}

void test_palavra_longa_parte_a_forca() {
    const char* texto = "abcdefghijkl xy";
    LinhaTexto l[4];
    const QuebraLinhas q = logica::quebrarLinhas(texto, 5, larguraFixa, nullptr, l, 4);
    TEST_ASSERT_EQUAL_size_t(3, q.linhas);
    TEST_ASSERT_EQUAL_STRING("abcde", linha(texto, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("fghij", linha(texto, l[1]).c_str());
    TEST_ASSERT_EQUAL_STRING("kl xy", linha(texto, l[2]).c_str());
}

void test_largura_proporcional() {
    const char* texto = "mil ilhas";  // m=2 i=1 l=1 ' '=2 ...
    LinhaTexto l[3];
    const QuebraLinhas q = logica::quebrarLinhas(texto, 8, larguraProporcional, nullptr, l, 3);
    TEST_ASSERT_EQUAL_size_t(2, q.linhas);
    TEST_ASSERT_EQUAL_STRING("mil", linha(texto, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("ilhas", linha(texto, l[1]).c_str());
    for (size_t i = 0; i < q.linhas; ++i) {
        TEST_ASSERT_TRUE(larguraProporcional(texto + l[i].inicio, l[i].tamanho, nullptr) <= 8);
    }
}

void test_corta_com_reticencias_quando_faltam_linhas() {
    const char* texto = "um dois tres quatro cinco seis";
    LinhaTexto l[2];
    const QuebraLinhas q = logica::quebrarLinhas(texto, 10, larguraFixa, nullptr, l, 2);
    TEST_ASSERT_EQUAL_size_t(2, q.linhas);
    TEST_ASSERT_TRUE(q.cortado);
    TEST_ASSERT_EQUAL_STRING("um dois", linha(texto, l[0]).c_str());
    // "tres" + "..." cabe em 10; sem espaços antes das reticências.
    const std::string ultima = linha(texto, l[1]);
    TEST_ASSERT_TRUE(ultima.size() + 3 <= 10);
    TEST_ASSERT_EQUAL_STRING("tres", ultima.c_str());
}

void test_casos_limite_da_quebra() {
    LinhaTexto l[3];
    QuebraLinhas q = logica::quebrarLinhas("", 10, larguraFixa, nullptr, l, 3);
    TEST_ASSERT_EQUAL_size_t(0, q.linhas);
    TEST_ASSERT_FALSE(q.cortado);
    q = logica::quebrarLinhas("    ", 10, larguraFixa, nullptr, l, 3);
    TEST_ASSERT_EQUAL_size_t(0, q.linhas);
    // Largura menor do que um carácter: avança um a um, sem ciclo infinito.
    const char* texto = "abc";
    q = logica::quebrarLinhas(texto, 0, larguraFixa, nullptr, l, 3);
    TEST_ASSERT_EQUAL_size_t(3, q.linhas);
    TEST_ASSERT_EQUAL_STRING("a", linha(texto, l[0]).c_str());
    q = logica::quebrarLinhas("abc", 10, larguraFixa, nullptr, nullptr, 0);
    TEST_ASSERT_EQUAL_size_t(0, q.linhas);
    TEST_ASSERT_TRUE(q.cortado);
    q = logica::quebrarLinhas(nullptr, 10, larguraFixa, nullptr, l, 3);
    TEST_ASSERT_EQUAL_size_t(0, q.linhas);
}

// Paginação da resposta (secção 9.4, RF-DIS-08).
using logica::PaginaTexto;

void test_paginar_uma_pagina() {
    LinhaTexto l[3];
    const char* t = "Sao 10 e meia.";
    PaginaTexto p = logica::paginar(t, 10, 3, 0, l);
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    TEST_ASSERT_EQUAL_size_t(0, p.pagina);
    TEST_ASSERT_EQUAL_size_t(2, p.linhas);
    TEST_ASSERT_EQUAL_STRING("Sao 10 e", linha(t, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("meia.", linha(t, l[1]).c_str());
    // Circular: qualquer página dá a única que há.
    p = logica::paginar(t, 10, 3, 7, l);
    TEST_ASSERT_EQUAL_size_t(0, p.pagina);
    TEST_ASSERT_EQUAL_size_t(2, p.linhas);
}

void test_paginar_cinco_paginas_circulares() {
    // 10 palavras de 4 letras em linhas de 4 colunas: 10 linhas, 2 por página.
    const char* t = "aaaa bbbb cccc dddd eeee ffff gggg hhhh iiii jjjj";
    LinhaTexto l[2];
    PaginaTexto p = logica::paginar(t, 4, 2, 0, nullptr);  // só contar
    TEST_ASSERT_EQUAL_size_t(5, p.paginas);
    TEST_ASSERT_EQUAL_size_t(0, p.linhas);
    p = logica::paginar(t, 4, 2, 2, l);
    TEST_ASSERT_EQUAL_size_t(2, p.pagina);
    TEST_ASSERT_EQUAL_size_t(2, p.linhas);
    TEST_ASSERT_EQUAL_STRING("eeee", linha(t, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("ffff", linha(t, l[1]).c_str());
    p = logica::paginar(t, 4, 2, 4, l);
    TEST_ASSERT_EQUAL_STRING("iiii", linha(t, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("jjjj", linha(t, l[1]).c_str());
    p = logica::paginar(t, 4, 2, 5, l);  // depois da última volta à primeira
    TEST_ASSERT_EQUAL_size_t(0, p.pagina);
    TEST_ASSERT_EQUAL_STRING("aaaa", linha(t, l[0]).c_str());
}

void test_paginar_ultima_pagina_incompleta() {
    const char* t = "um dois tres";
    LinhaTexto l[2];
    PaginaTexto p = logica::paginar(t, 4, 2, 1, l);
    TEST_ASSERT_EQUAL_size_t(2, p.paginas);
    TEST_ASSERT_EQUAL_size_t(1, p.linhas);
    TEST_ASSERT_EQUAL_STRING("tres", linha(t, l[0]).c_str());
}

void test_paginar_palavra_maior_do_que_a_linha() {
    const char* t = "ab abcdefghij c";
    LinhaTexto l[5];
    PaginaTexto p = logica::paginar(t, 4, 5, 0, l);
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    TEST_ASSERT_EQUAL_size_t(4, p.linhas);
    TEST_ASSERT_EQUAL_STRING("ab", linha(t, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("abcd", linha(t, l[1]).c_str());
    TEST_ASSERT_EQUAL_STRING("efgh", linha(t, l[2]).c_str());
    TEST_ASSERT_EQUAL_STRING("ij c", linha(t, l[3]).c_str());
}

void test_paginar_texto_transliterado_com_acentos() {
    // A resposta chega em UTF-8: primeiro translitera, depois pagina por caracteres
    // ASCII (cada letra acentuada passa a ocupar uma coluna, não dois bytes).
    const std::string utf8 = "Ol\xc3\xa1, est\xc3\xa1 tudo bem? S\xc3\xa3o 10\xe2\x80\xa6";
    char t[64];
    logica::transliterar(utf8.data(), utf8.size(), t, sizeof(t));
    TEST_ASSERT_EQUAL_STRING("Ola, esta tudo bem? Sao 10...", t);
    LinhaTexto l[2];
    PaginaTexto p = logica::paginar(t, 10, 2, 0, l);
    TEST_ASSERT_EQUAL_size_t(2, p.paginas);
    TEST_ASSERT_EQUAL_STRING("Ola, esta", linha(t, l[0]).c_str());
    TEST_ASSERT_EQUAL_STRING("tudo bem?", linha(t, l[1]).c_str());
    p = logica::paginar(t, 10, 2, 1, l);
    TEST_ASSERT_EQUAL_size_t(1, p.linhas);
    TEST_ASSERT_EQUAL_STRING("Sao 10...", linha(t, l[0]).c_str());
}

void test_paginar_casos_limite() {
    LinhaTexto l[2];
    PaginaTexto p = logica::paginar("", 10, 2, 0, l);
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    TEST_ASSERT_EQUAL_size_t(0, p.linhas);
    p = logica::paginar("   ", 10, 2, 3, l);
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    TEST_ASSERT_EQUAL_size_t(0, p.pagina);
    p = logica::paginar("abc", 0, 2, 0, l);  // sem configurar
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    p = logica::paginar(nullptr, 10, 2, 0, l);
    TEST_ASSERT_EQUAL_size_t(1, p.paginas);
    TEST_ASSERT_EQUAL_size_t(0, p.linhas);
    // A maior resposta (2000 bytes) com as dimensões da placa (29 colunas x 7 linhas).
    const std::string longo(2000, 'x');
    p = logica::paginar(longo.c_str(), 29, 7, 0, nullptr);
    TEST_ASSERT_EQUAL_size_t(10, p.paginas);  // 69 linhas de até 29 -> 10 páginas de 7
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_exemplo_do_criterio);
    RUN_TEST(test_acentos_portugueses);
    RUN_TEST(test_outros_caracteres);
    RUN_TEST(test_utf8_invalido_nao_rebenta);
    RUN_TEST(test_transliterar_corta_sem_passar_o_tamanho);
    RUN_TEST(test_quebra_nos_espacos_e_respeita_a_largura);
    RUN_TEST(test_palavra_longa_parte_a_forca);
    RUN_TEST(test_largura_proporcional);
    RUN_TEST(test_corta_com_reticencias_quando_faltam_linhas);
    RUN_TEST(test_casos_limite_da_quebra);
    RUN_TEST(test_paginar_uma_pagina);
    RUN_TEST(test_paginar_cinco_paginas_circulares);
    RUN_TEST(test_paginar_ultima_pagina_incompleta);
    RUN_TEST(test_paginar_palavra_maior_do_que_a_linha);
    RUN_TEST(test_paginar_texto_transliterado_com_acentos);
    RUN_TEST(test_paginar_casos_limite);
    return UNITY_END();
}
