#include <maquina_pedido.h>
#include <unity.h>

#include <cstring>
#include <string>

using logica::AcaoPedido;
using logica::AcoesPedido;
using logica::MaquinaPedido;
using logica::MensagemPonte;
using logica::MotivoFim;
using logica::TipoMensagem;
using Acao = AcaoPedido::Tipo;

void setUp() {}
void tearDown() {}

constexpr uint32_t BLOCO = 1600;  // 100 ms, como na placa

static void confirmar(Acao esperada, const AcaoPedido& obtida) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperada), static_cast<uint8_t>(obtida.tipo));
}

static void semAcoes(const AcoesPedido& a) { TEST_ASSERT_EQUAL_size_t(0, a.n); }

static MensagemPonte msgEstado(int32_t pedido) {
    MensagemPonte m;
    m.tipo = TipoMensagem::Estado;
    m.pedido = pedido;
    return m;
}

static MensagemPonte msgTranscricao(int32_t pedido, const char* texto, logica::Lingua lingua) {
    MensagemPonte m;
    m.tipo = TipoMensagem::Transcricao;
    m.pedido = pedido;
    m.lingua = lingua;
    snprintf(m.texto, sizeof(m.texto), "%s", texto);
    return m;
}

static MensagemPonte msgErro(int32_t pedido, const char* codigo) {
    MensagemPonte m;
    m.tipo = TipoMensagem::Erro;
    m.pedido = pedido;
    snprintf(m.codigo, sizeof(m.codigo), "%s", codigo);
    return m;
}

// Carrega com a ponte ligada e confirma o IniciarCaptura. Devolve a captura.
static uint32_t carregar(MaquinaPedido& m, uint32_t t = 0) {
    const AcoesPedido a = m.carregar(true, t);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::IniciarCaptura, a.itens[0]);
    TEST_ASSERT_EQUAL_UINT32(m.captura(), a.itens[0].captura);
    return a.itens[0].captura;
}

// Grava 0,5 s (5 blocos) e confirma o envio do início e dos pendentes. Devolve o pedido.
static int32_t passarPreBuffer(MaquinaPedido& m, uint32_t captura, uint32_t t = 0) {
    for (int i = 0; i < 4; ++i) {
        semAcoes(m.bloco(captura, BLOCO, t));
    }
    const AcoesPedido a = m.bloco(captura, BLOCO, t);
    TEST_ASSERT_EQUAL_size_t(6, a.n);
    confirmar(Acao::EnviarInicio, a.itens[0]);
    return a.itens[0].pedido;
}

// Pedido completo até à espera pela mensagem terminal (fim às `t`).
static int32_t pedidoAteEsperar(MaquinaPedido& m, uint32_t t) {
    const uint32_t c = carregar(m, t);
    const int32_t pedido = passarPreBuffer(m, c, t);
    confirmar(Acao::PararCaptura, m.largar(t).itens[0]);
    const AcoesPedido fim = m.capturaTerminada(c, t);
    TEST_ASSERT_EQUAL_size_t(1, fim.n);
    confirmar(Acao::EnviarFim, fim.itens[0]);
    TEST_ASSERT_TRUE(m.aEsperar());
    return pedido;
}

// Critério 1.
void test_largar_antes_de_0_5_s_nao_envia_nada() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    TEST_ASSERT_EQUAL_STRING("A ouvir 0s", m.textoEcra());
    for (int i = 0; i < 4; ++i) {
        semAcoes(m.bloco(c, BLOCO, 100 * i));  // 6400 amostras
    }
    const AcoesPedido parar = m.largar(450);
    TEST_ASSERT_EQUAL_size_t(1, parar.n);
    confirmar(Acao::PararCaptura, parar.itens[0]);
    semAcoes(m.capturaTerminada(c, 460));
    TEST_ASSERT_TRUE(m.livre());
    // Volta ao ecrã anterior (vazio), sem mensagem.
    TEST_ASSERT_EQUAL_STRING("", m.textoEcra());
    // Blocos atrasados da mesma captura não fazem nada.
    semAcoes(m.bloco(c, BLOCO, 470));
}

void test_toque_curto_volta_a_transcricao_anterior() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 0);
    m.mensagem(msgTranscricao(p, "ola", logica::Lingua::Pt), 10);
    TEST_ASSERT_EQUAL_STRING("PT: ola", m.textoEcra());
    const uint32_t c = carregar(m, 20);
    TEST_ASSERT_EQUAL_STRING("A ouvir 0s", m.textoEcra());
    m.largar(30);
    m.capturaTerminada(c, 40);
    TEST_ASSERT_EQUAL_STRING("PT: ola", m.textoEcra());
}

// Critério 2.
void test_inicio_e_pendentes_por_ordem_as_8000_amostras() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    // Blocos de tamanhos diferentes: 3000 + 3000 + 2000 = 8000.
    semAcoes(m.bloco(c, 3000, 0));
    semAcoes(m.bloco(c, 3000, 0));
    const AcoesPedido a = m.bloco(c, 2000, 0);
    TEST_ASSERT_EQUAL_size_t(4, a.n);
    confirmar(Acao::EnviarInicio, a.itens[0]);
    TEST_ASSERT_EQUAL_INT32(1, a.itens[0].pedido);
    const uint32_t amostras[] = {3000, 3000, 2000};
    for (uint32_t i = 0; i < 3; ++i) {
        confirmar(Acao::EnviarBloco, a.itens[1 + i]);
        TEST_ASSERT_EQUAL_UINT32(i, a.itens[1 + i].indice);
        TEST_ASSERT_EQUAL_UINT32(amostras[i], a.itens[1 + i].amostras);
        TEST_ASSERT_EQUAL_INT32(1, a.itens[1 + i].pedido);
    }
    // Daí em diante, cada bloco sai logo.
    TEST_ASSERT_EQUAL_UINT32(3, m.proximoIndice());
    const AcoesPedido b = m.bloco(c, BLOCO, 0);
    TEST_ASSERT_EQUAL_size_t(1, b.n);
    confirmar(Acao::EnviarBloco, b.itens[0]);
    TEST_ASSERT_EQUAL_UINT32(3, b.itens[0].indice);
    // Largar: para a captura; o fim só sai quando a captura terminar (blocos já na fila primeiro).
    const AcoesPedido parar = m.largar(0);
    confirmar(Acao::PararCaptura, parar.itens[0]);
    const AcoesPedido ultimo = m.bloco(c, BLOCO, 0);
    confirmar(Acao::EnviarBloco, ultimo.itens[0]);
    const AcoesPedido fim = m.capturaTerminada(c, 0);
    TEST_ASSERT_EQUAL_size_t(1, fim.n);
    confirmar(Acao::EnviarFim, fim.itens[0]);
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(MotivoFim::Largado), static_cast<uint8_t>(fim.itens[0].motivo));
    TEST_ASSERT_EQUAL_INT32(1, fim.itens[0].pedido);
}

void test_segundos_no_ecra() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    for (int i = 0; i < 9; ++i) {
        m.bloco(c, BLOCO, 0);
    }
    TEST_ASSERT_EQUAL_STRING("A ouvir 0s", m.textoEcra());
    const uint32_t versao = m.versaoEcra();
    m.bloco(c, BLOCO, 0);  // 16000 amostras
    TEST_ASSERT_EQUAL_STRING("A ouvir 1s", m.textoEcra());
    TEST_ASSERT_NOT_EQUAL(versao, m.versaoEcra());
    const uint32_t depois = m.versaoEcra();
    m.bloco(c, BLOCO, 0);
    TEST_ASSERT_EQUAL_UINT32(depois, m.versaoEcra());  // o texto não mudou
}

// Critério 3.
void test_maximo_de_30_s_envia_fim_e_ignora_ate_largar() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    passarPreBuffer(m, c);
    uint32_t enviadas = 5 * BLOCO;
    // Blocos de 1500 amostras: 8000 + 314 * 1500 = 479 000, por isso o último
    // é cortado para 1000.
    AcoesPedido a;
    while (enviadas + 1500 < logica::PEDIDO_MAX_AMOSTRAS) {
        a = m.bloco(c, 1500, 0);
        TEST_ASSERT_EQUAL_size_t(1, a.n);
        enviadas += a.itens[0].amostras;
    }
    a = m.bloco(c, 1500, 7000);
    TEST_ASSERT_EQUAL_size_t(3, a.n);
    confirmar(Acao::EnviarBloco, a.itens[0]);
    TEST_ASSERT_EQUAL_UINT32(logica::PEDIDO_MAX_AMOSTRAS - enviadas, a.itens[0].amostras);
    confirmar(Acao::EnviarFim, a.itens[1]);
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(MotivoFim::Maximo), static_cast<uint8_t>(a.itens[1].motivo));
    confirmar(Acao::PararCaptura, a.itens[2]);
    TEST_ASSERT_EQUAL_UINT32(logica::PEDIDO_MAX_AMOSTRAS, m.amostras());
    TEST_ASSERT_EQUAL_STRING("A ouvir 30s", m.textoEcra());
    // Mais nada até largar.
    semAcoes(m.bloco(c, 1500, 7100));
    semAcoes(m.capturaTerminada(c, 7100));
    semAcoes(m.largar(9000));
    semAcoes(m.carregar(true, 9100));  // ainda à espera da mensagem terminal
    TEST_ASSERT_TRUE(m.aEsperar());
}

void test_maximo_exato_com_blocos_de_100_ms() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    passarPreBuffer(m, c);
    AcoesPedido a;
    for (int i = 5; i < 299; ++i) {
        a = m.bloco(c, BLOCO, 0);
        TEST_ASSERT_EQUAL_size_t(1, a.n);
    }
    a = m.bloco(c, BLOCO, 0);  // bloco 300: 480 000
    TEST_ASSERT_EQUAL_size_t(3, a.n);
    TEST_ASSERT_EQUAL_UINT32(BLOCO, a.itens[0].amostras);
    confirmar(Acao::EnviarFim, a.itens[1]);
}

// Critério 4.
void test_ligacao_perdida_a_gravar() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    passarPreBuffer(m, c);
    const AcoesPedido a = m.ligacaoPerdida(100);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);  // só para a captura; nada é enviado
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());
    TEST_ASSERT_TRUE(m.livre());
    semAcoes(m.bloco(c, BLOCO, 110));
    semAcoes(m.capturaTerminada(c, 120));
    // A ponte volta mas o botão continua carregado: nada até largar e carregar.
    semAcoes(m.largar(5000));
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());
    carregar(m, 6000);
}

void test_ligacao_perdida_no_pre_buffer_e_a_esperar() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    m.bloco(c, BLOCO, 0);
    const AcoesPedido a = m.ligacaoPerdida(50);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());

    MaquinaPedido e;
    pedidoAteEsperar(e, 0);
    semAcoes(e.ligacaoPerdida(10));
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", e.textoEcra());
    TEST_ASSERT_TRUE(e.livre());
    semAcoes(e.ligacaoPerdida(20));  // sem pedido: nada
}

// Critério 5.
void test_130_s_sem_mensagem_terminal() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 1000);
    m.mensagem(msgEstado(p), 2000);
    TEST_ASSERT_EQUAL_STRING("A transcrever", m.textoEcra());
    semAcoes(m.avancar(1000 + logica::PEDIDO_LIMITE_TERMINAL_MS - 1));
    TEST_ASSERT_TRUE(m.aEsperar());
    semAcoes(m.avancar(1000 + logica::PEDIDO_LIMITE_TERMINAL_MS));  // sem audio_cancelar
    TEST_ASSERT_EQUAL_STRING("Erro: repete", m.textoEcra());
    TEST_ASSERT_TRUE(m.livre());
    // A transcrição atrasada do pedido antigo é ignorada.
    semAcoes(m.mensagem(msgTranscricao(p, "tarde", logica::Lingua::Pt), 200000));
    semAcoes(m.mensagem(msgErro(p, "stt_falhou"), 200000));
    TEST_ASSERT_EQUAL_STRING("Erro: repete", m.textoEcra());
}

void test_tempo_limite_com_volta_do_relogio() {
    MaquinaPedido m;
    pedidoAteEsperar(m, 0xFFFFFF00u);
    semAcoes(m.avancar(0xFFFFFF00u + 1000));
    m.avancar(0xFFFFFF00u + logica::PEDIDO_LIMITE_TERMINAL_MS);
    TEST_ASSERT_EQUAL_STRING("Erro: repete", m.textoEcra());
}

void test_mensagens_de_outro_pedido_ignoradas() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 0);
    semAcoes(m.mensagem(msgEstado(p + 1), 10));
    semAcoes(m.mensagem(msgErro(p - 1, "pedido_invalido"), 10));  // de um pedido já terminado
    semAcoes(m.mensagem(msgErro(logica::SEM_PEDIDO, "campo_invalido"), 10));
    TEST_ASSERT_TRUE(m.aEsperar());
    m.mensagem(msgTranscricao(p, "What time is it?", logica::Lingua::En), 20);
    TEST_ASSERT_EQUAL_STRING("EN: What time is it?", m.textoEcra());
    TEST_ASSERT_TRUE(m.livre());
    // Depois de terminar, um erro atrasado do mesmo pedido também é ignorado.
    semAcoes(m.mensagem(msgErro(p, "pedido_invalido"), 30));
    TEST_ASSERT_EQUAL_STRING("EN: What time is it?", m.textoEcra());
}

void test_no_pre_buffer_mensagens_do_pedido_anterior_ignoradas() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 0);
    m.mensagem(msgErro(p, "nao_percebi"), 10);
    const uint32_t c = carregar(m, 20);
    m.bloco(c, BLOCO, 30);
    semAcoes(m.mensagem(msgErro(p, "pedido_invalido"), 40));
    TEST_ASSERT_TRUE(m.aGravar());
    TEST_ASSERT_FALSE(m.pedidoAtivo());  // ainda sem número no pré-buffer
    TEST_ASSERT_EQUAL_STRING("A ouvir 0s", m.textoEcra());
}

void test_transcricao_transliterada() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 0);
    m.mensagem(msgTranscricao(p, "Que horas s\xc3\xa3o? \xc3\x87", logica::Lingua::Pt), 10);
    TEST_ASSERT_EQUAL_STRING("PT: Que horas sao? C", m.textoEcra());
}

void test_erros_terminais_e_textos() {
    const char* casos[][2] = {
        {"nao_percebi", "Nao percebi"},  {"ocupado", "Ocupado"},
        {"audio_curto", "Curto demais"}, {"audio_longo", "Erro: repete"},
        {"audio_invalido", "Erro: repete"}, {"tempo_esgotado", "Erro: repete"},
        {"stt_falhou", "Erro: repete"},  {"codigo_novo", "Erro: repete"},
    };
    for (const auto& caso : casos) {
        MaquinaPedido m;
        const int32_t p = pedidoAteEsperar(m, 0);
        semAcoes(m.mensagem(msgErro(p, caso[0]), 10));
        TEST_ASSERT_EQUAL_STRING(caso[1], m.textoEcra());
        TEST_ASSERT_TRUE(m.livre());
    }
}

void test_erro_terminal_durante_a_gravacao_para_a_captura() {
    // P. ex. tempo_esgotado na ponte, ou ocupado logo no audio_inicio.
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    const int32_t p = passarPreBuffer(m, c);
    const AcoesPedido a = m.mensagem(msgErro(p, "ocupado"), 100);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);
    TEST_ASSERT_EQUAL_STRING("Ocupado", m.textoEcra());
    semAcoes(m.bloco(c, BLOCO, 110));
    semAcoes(m.capturaTerminada(c, 120));  // não envia audio_fim
    semAcoes(m.largar(130));
}

// Regra 12.
void test_envio_falhado_cancela() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    const int32_t p = passarPreBuffer(m, c);
    const AcoesPedido a = m.envioFalhou(100);
    TEST_ASSERT_EQUAL_size_t(2, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);
    confirmar(Acao::EnviarCancelar, a.itens[1]);
    TEST_ASSERT_EQUAL_INT32(p, a.itens[1].pedido);
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());
    TEST_ASSERT_TRUE(m.livre());
    semAcoes(m.envioFalhou(110));
}

void test_envio_do_fim_falhado_cancela_sem_parar() {
    MaquinaPedido m;
    const int32_t p = pedidoAteEsperar(m, 0);
    const AcoesPedido a = m.envioFalhou(10);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::EnviarCancelar, a.itens[0]);
    TEST_ASSERT_EQUAL_INT32(p, a.itens[0].pedido);
}

void test_fila_cheia() {
    // No pré-buffer nada foi enviado: não há audio_cancelar.
    MaquinaPedido m;
    uint32_t c = carregar(m);
    m.bloco(c, BLOCO, 0);
    AcoesPedido a = m.filaCheia(c, 10);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());
    // Depois do início: cancela.
    m.largar(20);
    c = carregar(m, 30);
    passarPreBuffer(m, c);
    semAcoes(m.filaCheia(c - 1, 40));  // de uma captura antiga
    a = m.filaCheia(c, 40);
    TEST_ASSERT_EQUAL_size_t(2, a.n);
    confirmar(Acao::EnviarCancelar, a.itens[1]);
}

// Critério 6.
void test_pedido_volta_a_1_depois_de_2_31_menos_1() {
    MaquinaPedido m;
    m.definirUltimoPedido(logica::PEDIDO_MAXIMO - 1);
    int32_t p = pedidoAteEsperar(m, 0);
    TEST_ASSERT_EQUAL_INT32(logica::PEDIDO_MAXIMO, p);
    m.mensagem(msgErro(p, "nao_percebi"), 10);
    p = pedidoAteEsperar(m, 20);
    TEST_ASSERT_EQUAL_INT32(1, p);
    m.mensagem(msgErro(p, "nao_percebi"), 30);
    p = pedidoAteEsperar(m, 40);
    TEST_ASSERT_EQUAL_INT32(2, p);
}

void test_toque_curto_nao_gasta_numero_de_pedido() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    m.largar(10);
    m.capturaTerminada(c, 20);
    const int32_t p = pedidoAteEsperar(m, 30);
    TEST_ASSERT_EQUAL_INT32(1, p);
}

void test_sem_ponte_ou_com_pedido_em_curso_nao_grava() {
    MaquinaPedido m;
    semAcoes(m.carregar(false, 0));
    TEST_ASSERT_TRUE(m.livre());
    TEST_ASSERT_EQUAL_STRING("", m.textoEcra());
    semAcoes(m.largar(10));
    // Um pedido de cada vez (regra 3).
    pedidoAteEsperar(m, 20);
    semAcoes(m.carregar(true, 30));
    semAcoes(m.largar(40));
    TEST_ASSERT_TRUE(m.aEsperar());
}

void test_blocos_de_outra_captura_ou_vazios_ignorados() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    semAcoes(m.bloco(c + 1, BLOCO, 0));
    semAcoes(m.bloco(c, 0, 0));
    semAcoes(m.capturaTerminada(c + 1, 0));
    TEST_ASSERT_EQUAL_UINT32(0, m.proximoIndice());
    TEST_ASSERT_TRUE(m.aGravar());
}

void test_blocos_pequenos_demais_para_o_pre_buffer() {
    MaquinaPedido m;
    const uint32_t c = carregar(m);
    for (size_t i = 0; i < logica::PEDIDO_PENDENTES_MAX; ++i) {
        semAcoes(m.bloco(c, 100, 0));
    }
    const AcoesPedido a = m.bloco(c, 100, 0);
    TEST_ASSERT_EQUAL_size_t(1, a.n);
    confirmar(Acao::PararCaptura, a.itens[0]);
    TEST_ASSERT_EQUAL_STRING("Repete o pedido", m.textoEcra());
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_largar_antes_de_0_5_s_nao_envia_nada);
    RUN_TEST(test_toque_curto_volta_a_transcricao_anterior);
    RUN_TEST(test_inicio_e_pendentes_por_ordem_as_8000_amostras);
    RUN_TEST(test_segundos_no_ecra);
    RUN_TEST(test_maximo_de_30_s_envia_fim_e_ignora_ate_largar);
    RUN_TEST(test_maximo_exato_com_blocos_de_100_ms);
    RUN_TEST(test_ligacao_perdida_a_gravar);
    RUN_TEST(test_ligacao_perdida_no_pre_buffer_e_a_esperar);
    RUN_TEST(test_130_s_sem_mensagem_terminal);
    RUN_TEST(test_tempo_limite_com_volta_do_relogio);
    RUN_TEST(test_mensagens_de_outro_pedido_ignoradas);
    RUN_TEST(test_no_pre_buffer_mensagens_do_pedido_anterior_ignoradas);
    RUN_TEST(test_transcricao_transliterada);
    RUN_TEST(test_erros_terminais_e_textos);
    RUN_TEST(test_erro_terminal_durante_a_gravacao_para_a_captura);
    RUN_TEST(test_envio_falhado_cancela);
    RUN_TEST(test_envio_do_fim_falhado_cancela_sem_parar);
    RUN_TEST(test_fila_cheia);
    RUN_TEST(test_pedido_volta_a_1_depois_de_2_31_menos_1);
    RUN_TEST(test_toque_curto_nao_gasta_numero_de_pedido);
    RUN_TEST(test_sem_ponte_ou_com_pedido_em_curso_nao_grava);
    RUN_TEST(test_blocos_de_outra_captura_ou_vazios_ignorados);
    RUN_TEST(test_blocos_pequenos_demais_para_o_pre_buffer);
    return UNITY_END();
}
