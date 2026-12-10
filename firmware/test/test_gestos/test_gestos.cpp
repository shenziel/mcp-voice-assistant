#include <gestos.h>
#include <unity.h>

using logica::DetetorGestos;
using logica::Gesto;

void setUp() {}
void tearDown() {}

static void confirmar(Gesto esperado, Gesto obtido) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperado), static_cast<uint8_t>(obtido));
}

void test_principal_carregado_e_largado_uma_so_vez() {
    DetetorGestos d;
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 0).principal);
    confirmar(Gesto::PrincipalCarregado, d.atualizar(true, false, 10).principal);
    confirmar(Gesto::Nenhum, d.atualizar(true, false, 5000).principal);
    confirmar(Gesto::PrincipalLargado, d.atualizar(false, false, 5010).principal);
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 5020).principal);
}

void test_secundario_curto_so_ao_largar() {
    DetetorGestos d;
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 100).secundario);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 400).secundario);
    confirmar(Gesto::SecundarioCurto, d.atualizar(false, false, 500).secundario);
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 510).secundario);
}

void test_largar_a_1999_ms_e_curto() {
    DetetorGestos d;
    d.atualizar(false, true, 100);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 2098).secundario);
    confirmar(Gesto::SecundarioCurto, d.atualizar(false, false, 2099).secundario);
}

void test_longo_exatamente_aos_2000_ms() {
    DetetorGestos d;
    d.atualizar(false, true, 100);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 2099).secundario);
    confirmar(Gesto::SecundarioLongo, d.atualizar(false, true, 2100).secundario);
}

void test_longo_uma_so_vez_e_sem_curto() {
    DetetorGestos d;
    d.atualizar(false, true, 0);
    confirmar(Gesto::SecundarioLongo, d.atualizar(false, true, 2000).secundario);
    for (uint32_t t = 2010; t <= 10000; t += 10) {
        confirmar(Gesto::Nenhum, d.atualizar(false, true, t).secundario);
    }
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 10010).secundario);
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 10020).secundario);
}

void test_limite_entre_leituras_conta_como_um_longo() {
    DetetorGestos d;
    d.atualizar(false, true, 0);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 1995).secundario);
    confirmar(Gesto::SecundarioLongo, d.atualizar(false, false, 2005).secundario);
    confirmar(Gesto::Nenhum, d.atualizar(false, false, 2015).secundario);
}

void test_curto_depois_de_longo_funciona() {
    DetetorGestos d;
    d.atualizar(false, true, 0);
    d.atualizar(false, true, 2000);
    d.atualizar(false, false, 2100);
    d.atualizar(false, true, 3000);
    confirmar(Gesto::SecundarioCurto, d.atualizar(false, false, 3200).secundario);
}

void test_botoes_independentes() {
    DetetorGestos d;
    auto g = d.atualizar(true, true, 0);
    confirmar(Gesto::PrincipalCarregado, g.principal);
    confirmar(Gesto::Nenhum, g.secundario);
    // Largar o principal a meio não mexe na contagem do secundário.
    g = d.atualizar(false, true, 1000);
    confirmar(Gesto::PrincipalLargado, g.principal);
    confirmar(Gesto::Nenhum, g.secundario);
    // Dois gestos na mesma leitura.
    g = d.atualizar(true, true, 2000);
    confirmar(Gesto::PrincipalCarregado, g.principal);
    confirmar(Gesto::SecundarioLongo, g.secundario);
}

void test_volta_a_zero_do_contador() {
    const uint32_t inicio = UINT32_MAX - 999;  // faltam 1000 ms para a volta
    DetetorGestos d;
    d.atualizar(false, true, inicio);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 0).secundario);
    confirmar(Gesto::Nenhum, d.atualizar(false, true, 999).secundario);
    confirmar(Gesto::SecundarioLongo, d.atualizar(false, true, 1000).secundario);

    DetetorGestos curto;
    curto.atualizar(false, true, inicio);
    confirmar(Gesto::SecundarioCurto, curto.atualizar(false, false, 999).secundario);
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_principal_carregado_e_largado_uma_so_vez);
    RUN_TEST(test_secundario_curto_so_ao_largar);
    RUN_TEST(test_largar_a_1999_ms_e_curto);
    RUN_TEST(test_longo_exatamente_aos_2000_ms);
    RUN_TEST(test_longo_uma_so_vez_e_sem_curto);
    RUN_TEST(test_limite_entre_leituras_conta_como_um_longo);
    RUN_TEST(test_curto_depois_de_longo_funciona);
    RUN_TEST(test_botoes_independentes);
    RUN_TEST(test_volta_a_zero_do_contador);
    return UNITY_END();
}
