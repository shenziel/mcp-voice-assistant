#include <captura_audio.h>
#include <unity.h>

using logica::CapturaAudio;
using logica::DecisaoBuffer;
using logica::FimImediato;

void setUp() {}
void tearDown() {}

static void iniciar(CapturaAudio& c, uint32_t captura, size_t esperados) {
    size_t pedir[logica::CAPTURA_BUFFERS];
    TEST_ASSERT_EQUAL_size_t(esperados, c.iniciar(captura, pedir, logica::CAPTURA_BUFFERS));
}

static void confirmarDados(const DecisaoBuffer& d, uint32_t captura, bool fim, bool de_novo) {
    TEST_ASSERT_TRUE(d.enviar);
    TEST_ASSERT_EQUAL_UINT32(captura, d.captura_dados);
    TEST_ASSERT_EQUAL(fim, d.enviar_fim);
    if (fim) {
        TEST_ASSERT_EQUAL_UINT32(captura, d.captura_fim);
    }
    TEST_ASSERT_EQUAL(de_novo, d.pedir_de_novo);
}

static void confirmarNada(const DecisaoBuffer& d) {
    TEST_ASSERT_FALSE(d.enviar);
    TEST_ASSERT_FALSE(d.enviar_fim);
    TEST_ASSERT_FALSE(d.pedir_de_novo);
}

void test_captura_continua_com_dois_buffers() {
    CapturaAudio c;
    size_t pedir[2];
    TEST_ASSERT_EQUAL_size_t(2, c.iniciar(1, pedir, 2));
    TEST_ASSERT_EQUAL_size_t(0, pedir[0]);
    TEST_ASSERT_EQUAL_size_t(1, pedir[1]);
    for (int i = 0; i < 6; ++i) {
        confirmarDados(c.bufferPronto(i % 2), 1, false, true);
    }
    TEST_ASSERT_EQUAL_size_t(2, c.buffersEmUso());
}

// Correção 1: o buffer que estava a encher ao largar não se perde.
void test_parar_envia_o_buffer_seguinte_inteiro_e_depois_o_fim() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    confirmarDados(c.bufferPronto(0), 1, false, true);
    const FimImediato f = c.parar(1);
    TEST_ASSERT_FALSE(f.enviar_fim);  // espera pelo buffer que está a encher
    // O próximo buffer completo é o fim da fala: vai inteiro, com o fim, e não volta a ser pedido.
    confirmarDados(c.bufferPronto(1), 1, true, false);
    // O outro buffer (já pedido) é depois de largar: deita-se fora.
    confirmarNada(c.bufferPronto(0));
    TEST_ASSERT_EQUAL_size_t(0, c.buffersEmUso());
}

void test_parar_repetido_ou_de_outra_captura_nao_faz_nada() {
    CapturaAudio c;
    iniciar(c, 5, 2);
    TEST_ASSERT_FALSE(c.parar(4).enviar_fim);
    TEST_ASSERT_TRUE(c.aCapturar());
    TEST_ASSERT_FALSE(c.parar(5).enviar_fim);
    TEST_ASSERT_FALSE(c.parar(5).enviar_fim);  // já a terminar: sem segundo fim
    confirmarDados(c.bufferPronto(0), 5, true, false);
    confirmarNada(c.bufferPronto(1));
}

void test_parar_sem_buffers_no_microfone_envia_o_fim_ja() {
    CapturaAudio c;
    iniciar(c, 2, 2);
    c.falhou(2);  // p. ex. fila cheia: já não captura
    c.bufferPronto(0);
    c.bufferPronto(1);
    const FimImediato f = c.parar(2);
    TEST_ASSERT_TRUE(f.enviar_fim);
    TEST_ASSERT_EQUAL_UINT32(2, f.captura);
}

// Correção 3: carregar logo depois de largar não perde o início.
void test_iniciar_durante_o_fim_da_anterior() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.parar(1);
    iniciar(c, 2, 0);  // os dois buffers ainda estão no microfone
    confirmarDados(c.bufferPronto(0), 1, true, true);   // fim da 1; volta a ser pedido para a 2
    confirmarDados(c.bufferPronto(1), 2, false, true);  // já é da 2, não se deita fora
    confirmarDados(c.bufferPronto(0), 2, false, true);
}

void test_iniciar_depois_do_fim_com_um_buffer_ainda_no_microfone() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.parar(1);
    confirmarDados(c.bufferPronto(0), 1, true, false);
    iniciar(c, 2, 1);  // pede o livre; o 1 ainda enche e passa a ser da 2
    confirmarDados(c.bufferPronto(1), 2, false, true);
    confirmarDados(c.bufferPronto(0), 2, false, true);
}

void test_duas_capturas_a_terminar_por_ordem() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.parar(1);
    iniciar(c, 2, 0);
    c.parar(2);  // antes de qualquer buffer chegar
    confirmarDados(c.bufferPronto(0), 1, true, false);
    confirmarDados(c.bufferPronto(1), 2, true, false);
    TEST_ASSERT_EQUAL_size_t(0, c.buffersEmUso());
}

void test_terceira_paragem_sem_buffer_sai_ja() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.parar(1);
    confirmarDados(c.bufferPronto(0), 1, true, false);
    iniciar(c, 2, 1);
    TEST_ASSERT_FALSE(c.parar(2).enviar_fim);  // há 2 buffers no microfone
    iniciar(c, 3, 0);
    c.parar(3);
    // 2 capturas a terminar para 2 buffers: chega. Uma quarta já não tem buffer.
    iniciar(c, 4, 0);
    const FimImediato f = c.parar(4);
    TEST_ASSERT_TRUE(f.enviar_fim);
    TEST_ASSERT_EQUAL_UINT32(4, f.captura);
    confirmarDados(c.bufferPronto(1), 2, true, false);
    confirmarDados(c.bufferPronto(0), 3, true, false);
}

void test_falha_para_sem_fim() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.parar(1);
    c.falhou(1);  // o último bloco não coube na fila
    confirmarNada(c.bufferPronto(0));
    confirmarNada(c.bufferPronto(1));
}

void test_pedido_recusado_liberta_o_buffer_e_para() {
    CapturaAudio c;
    iniciar(c, 1, 2);
    c.pedidoRecusado(1);
    TEST_ASSERT_FALSE(c.aCapturar());
    TEST_ASSERT_FALSE(c.emUso(1));
    TEST_ASSERT_TRUE(c.emUso(0));
    confirmarNada(c.bufferPronto(0));
}

void test_avisos_estranhos_ignorados() {
    CapturaAudio c;
    confirmarNada(c.bufferPronto(0));  // não estava pedido
    confirmarNada(c.bufferPronto(7));
    iniciar(c, 1, 2);
    c.bufferPronto(0);
    TEST_ASSERT_EQUAL_size_t(2, c.buffersEmUso());
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_captura_continua_com_dois_buffers);
    RUN_TEST(test_parar_envia_o_buffer_seguinte_inteiro_e_depois_o_fim);
    RUN_TEST(test_parar_repetido_ou_de_outra_captura_nao_faz_nada);
    RUN_TEST(test_parar_sem_buffers_no_microfone_envia_o_fim_ja);
    RUN_TEST(test_iniciar_durante_o_fim_da_anterior);
    RUN_TEST(test_iniciar_depois_do_fim_com_um_buffer_ainda_no_microfone);
    RUN_TEST(test_duas_capturas_a_terminar_por_ordem);
    RUN_TEST(test_terceira_paragem_sem_buffer_sai_ja);
    RUN_TEST(test_falha_para_sem_fim);
    RUN_TEST(test_pedido_recusado_liberta_o_buffer_e_para);
    RUN_TEST(test_avisos_estranhos_ignorados);
    return UNITY_END();
}
