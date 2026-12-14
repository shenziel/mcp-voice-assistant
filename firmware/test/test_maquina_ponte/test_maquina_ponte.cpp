#include <maquina_ponte.h>
#include <unity.h>

#include <initializer_list>

using logica::AcaoPonte;
using logica::EstadoPonte;
using logica::EventoPonte;
using logica::MaquinaPonte;
using logica::OrigemEndereco;
using logica::TipoMensagem;
using Acao = AcaoPonte::Tipo;
using Evento = EventoPonte::Tipo;

void setUp() {}
void tearDown() {}

static void confirmar(Acao esperada, const AcaoPonte& obtida) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperada), static_cast<uint8_t>(obtida.tipo));
}

static void confirmar(EstadoPonte esperado, const MaquinaPonte& m) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperado), static_cast<uint8_t>(m.estado()));
}

static AcaoPonte evento(MaquinaPonte& m, Evento e, uint32_t t) { return m.tratarEvento(EventoPonte::de(e), t); }

static AcaoPonte mensagem(MaquinaPonte& m, TipoMensagem tipo, uint32_t t) {
    return m.tratarEvento(EventoPonte::mensagemRecebida(tipo), t);
}

static AcaoPonte fechada(MaquinaPonte& m, uint16_t codigo, uint32_t t) {
    return m.tratarEvento(EventoPonte::fechada(codigo), t);
}

// Da resolução do mDNS (em `t`) até bem_vindo, sem passar tempo.
static void ligarPorMdns(MaquinaPonte& m, uint32_t t) {
    confirmar(Acao::Ligar, m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), t));
    confirmar(Acao::EnviarOla, evento(m, Evento::Aberta, t));
    confirmar(Acao::Nenhuma, mensagem(m, TipoMensagem::BemVindo, t));
}

static MaquinaPonte maquinaLigada(uint32_t t) {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    confirmar(Acao::ResolverMdns, evento(m, Evento::WifiLigado, t));
    ligarPorMdns(m, t);
    confirmar(EstadoPonte::Ligada, m);
    return m;
}

// A máquina acabou de falhar no instante `t`: confirma que espera `espera_ms`
// certos e que depois resolve o mDNS de novo. Devolve o instante da tentativa.
static uint32_t confirmarEspera(MaquinaPonte& m, uint32_t t, uint32_t espera_ms) {
    TEST_ASSERT_TRUE(m.aEsperar());
    TEST_ASSERT_EQUAL_UINT32(espera_ms, m.esperaMs());
    confirmar(Acao::Nenhuma, m.avancar(t + espera_ms - 1));
    confirmar(Acao::ResolverMdns, m.avancar(t + espera_ms));
    return t + espera_ms;
}

void test_escolher_endereco() {
    auto e = logica::escolherEndereco("192.168.1.20", "192.168.1.10");
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(OrigemEndereco::Mdns), static_cast<uint8_t>(e.origem));
    TEST_ASSERT_EQUAL_STRING("192.168.1.20", e.endereco);
    e = logica::escolherEndereco(nullptr, "192.168.1.10");
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(OrigemEndereco::Nvs), static_cast<uint8_t>(e.origem));
    TEST_ASSERT_EQUAL_STRING("192.168.1.10", e.endereco);
    e = logica::escolherEndereco("", "");
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(OrigemEndereco::Nenhuma), static_cast<uint8_t>(e.origem));
    TEST_ASSERT_NULL(e.endereco);
}

void test_sem_wifi_nao_ha_acao() {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    confirmar(EstadoPonte::SemWifi, m);
    confirmar(Acao::Nenhuma, m.avancar(100000));
    confirmar(Acao::Nenhuma, m.tratarEvento(EventoPonte::mdnsResolvido("1.2.3.4"), 1));
    confirmar(Acao::Nenhuma, evento(m, Evento::Aberta, 2));
    confirmar(Acao::Nenhuma, mensagem(m, TipoMensagem::BemVindo, 3));
    confirmar(Acao::Nenhuma, fechada(m, 4001, 4));
    confirmar(Acao::Nenhuma, evento(m, Evento::WifiPerdido, 5));
    confirmar(EstadoPonte::SemWifi, m);
    TEST_ASSERT_FALSE(m.socketAtivo());
}

void test_mdns_resolvido_liga_ao_ip_do_mdns() {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    confirmar(Acao::ResolverMdns, evento(m, Evento::WifiLigado, 0));
    confirmar(EstadoPonte::ALigar, m);
    const AcaoPonte a = m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), 2000);
    confirmar(Acao::Ligar, a);
    TEST_ASSERT_EQUAL_STRING("192.168.1.20", a.endereco);
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(OrigemEndereco::Mdns), static_cast<uint8_t>(a.origem));
    TEST_ASSERT_TRUE(m.socketAtivo());
    confirmar(Acao::EnviarOla, evento(m, Evento::Aberta, 2100));
    confirmar(EstadoPonte::ALigar, m);
    confirmar(Acao::Nenhuma, mensagem(m, TipoMensagem::BemVindo, 2200));
    confirmar(EstadoPonte::Ligada, m);
    TEST_ASSERT_TRUE(m.ligada());
}

void test_mdns_falhou_usa_a_nvs() {
    MaquinaPonte m;
    m.configurar(true, "ponte-casa");
    evento(m, Evento::WifiLigado, 0);
    const AcaoPonte a = evento(m, Evento::MdnsFalhou, 2000);
    confirmar(Acao::Ligar, a);
    TEST_ASSERT_EQUAL_STRING("ponte-casa", a.endereco);
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(OrigemEndereco::Nvs), static_cast<uint8_t>(a.origem));
}

void test_mdns_falhou_sem_nvs_e_indisponivel() {
    MaquinaPonte m;
    m.configurar(true, "");
    evento(m, Evento::WifiLigado, 0);
    confirmar(Acao::Nenhuma, evento(m, Evento::MdnsFalhou, 2000));
    confirmar(EstadoPonte::Indisponivel, m);
    TEST_ASSERT_FALSE(m.socketAtivo());
    confirmarEspera(m, 2000, 1000);
}

void test_sem_token_fica_indisponivel() {
    MaquinaPonte m;
    m.configurar(false, "192.168.1.10");
    confirmar(Acao::Nenhuma, evento(m, Evento::WifiLigado, 0));
    confirmar(EstadoPonte::Indisponivel, m);
    confirmar(Acao::Nenhuma, m.avancar(1000000));
    confirmar(EstadoPonte::Indisponivel, m);
    confirmar(Acao::Nenhuma, evento(m, Evento::WifiPerdido, 1000001));
    confirmar(EstadoPonte::SemWifi, m);
}

void test_falhas_seguidas_e_reposicao() {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    evento(m, Evento::WifiLigado, 0);
    uint32_t t = 0;
    for (uint32_t espera : {1000u, 2000u, 4000u, 8000u, 16000u, 30000u, 30000u}) {
        m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), t);
        confirmar(Acao::Nenhuma, fechada(m, 1000, t + 50));  // p. ex. HTTP 403
        confirmar(EstadoPonte::Indisponivel, m);
        t = confirmarEspera(m, t + 50, espera);
    }
    // bem_vindo repõe a espera em 1 s.
    ligarPorMdns(m, t);
    confirmar(Acao::Nenhuma, fechada(m, 4006, t + 100));
    confirmarEspera(m, t + 100, 1000);
}

void test_token_invalido_espera_30_s() {
    MaquinaPonte m;
    m.configurar(true, "");
    evento(m, Evento::WifiLigado, 0);
    m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), 0);
    evento(m, Evento::Aberta, 10);
    confirmar(Acao::Nenhuma, fechada(m, 4001, 20));
    confirmar(EstadoPonte::TokenInvalido, m);
    const uint32_t t = confirmarEspera(m, 20, 30000);
    // Volta a falhar sem código: continua nos 30 s, não recomeça em 1 s.
    m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), t);
    fechada(m, 1000, t);
    confirmar(EstadoPonte::Indisponivel, m);
    confirmarEspera(m, t, 30000);
}

void test_versao_incompativel_espera_30_s() {
    MaquinaPonte m = maquinaLigada(0);
    fechada(m, 1000, 100);
    const uint32_t t = confirmarEspera(m, 100, 1000);
    m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), t);
    evento(m, Evento::Aberta, t);
    confirmar(Acao::Nenhuma, fechada(m, 4002, t + 5));
    confirmar(EstadoPonte::VersaoIncompativel, m);
    confirmarEspera(m, t + 5, 30000);
}

void test_sem_bem_vindo_em_10_s_falha() {
    MaquinaPonte m;
    m.configurar(true, "");
    evento(m, Evento::WifiLigado, 0);
    m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), 2000);  // o prazo começa aqui
    evento(m, Evento::Aberta, 3000);
    confirmar(Acao::Nenhuma, m.avancar(11999));
    confirmar(Acao::Fechar, m.avancar(12000));
    confirmar(EstadoPonte::Indisponivel, m);
    // O fecho que nós pedimos chega depois e é ignorado.
    confirmar(Acao::Nenhuma, fechada(m, 1000, 12001));
    confirmarEspera(m, 12000, 1000);
}

void test_ligacao_tcp_sem_resposta_esgota_aos_10_s() {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    evento(m, Evento::WifiLigado, 0);
    evento(m, Evento::MdnsFalhou, 2000);
    confirmar(Acao::Nenhuma, m.avancar(11999));
    confirmar(Acao::Fechar, m.avancar(12000));
}

void test_ping_a_cada_15_s_e_pong() {
    MaquinaPonte m = maquinaLigada(1000);
    confirmar(Acao::Nenhuma, m.avancar(15999));
    confirmar(Acao::EnviarPing, m.avancar(16000));
    confirmar(Acao::Nenhuma, m.avancar(16001));  // não repete enquanto espera
    mensagem(m, TipoMensagem::Pong, 17000);
    confirmar(Acao::Nenhuma, m.avancar(30999));
    confirmar(Acao::EnviarPing, m.avancar(31000));
    confirmar(EstadoPonte::Ligada, m);
}

void test_sem_pong_em_10_s_fecha() {
    MaquinaPonte m = maquinaLigada(0);
    confirmar(Acao::EnviarPing, m.avancar(15000));
    confirmar(Acao::Nenhuma, m.avancar(24999));
    confirmar(Acao::Fechar, m.avancar(25000));
    confirmar(EstadoPonte::Indisponivel, m);
    TEST_ASSERT_FALSE(m.socketAtivo());
    // Um pong tardio não muda nada; a tentativa seguinte resolve o mDNS outra vez.
    confirmar(Acao::Nenhuma, mensagem(m, TipoMensagem::Pong, 25001));
    confirmarEspera(m, 25000, 1000);
}

void test_volta_a_zero_do_contador() {
    const uint32_t inicio = 0xFFFFFFFFu - 5000;  // falta 5 s para dar a volta
    MaquinaPonte m = maquinaLigada(inicio);
    const uint32_t ping = inicio + 15000;  // já deu a volta
    TEST_ASSERT_TRUE(ping < inicio);
    confirmar(Acao::Nenhuma, m.avancar(ping - 1));
    confirmar(Acao::EnviarPing, m.avancar(ping));
    confirmar(Acao::Nenhuma, m.avancar(ping + 9999));
    confirmar(Acao::Fechar, m.avancar(ping + 10000));
    confirmarEspera(m, ping + 10000, 1000);

    // Tempo limite da tentativa a atravessar o zero.
    MaquinaPonte n;
    n.configurar(true, "192.168.1.10");
    evento(n, Evento::WifiLigado, inicio);
    evento(n, Evento::MdnsFalhou, inicio);
    confirmar(Acao::Nenhuma, n.avancar(inicio + 9999));
    confirmar(Acao::Fechar, n.avancar(inicio + 10000));
}

void test_wifi_perdido_com_ligacao_fecha_e_para() {
    MaquinaPonte m = maquinaLigada(0);
    confirmar(Acao::Fechar, evento(m, Evento::WifiPerdido, 5000));
    confirmar(EstadoPonte::SemWifi, m);
    TEST_ASSERT_FALSE(m.socketAtivo());
    confirmar(Acao::Nenhuma, m.avancar(1000000));  // parada: nem pings nem tentativas
    confirmar(Acao::Nenhuma, fechada(m, 1000, 1000001));
    confirmar(EstadoPonte::SemWifi, m);
    // O Wi-Fi volta: primeira tentativa de novo, com "a ligar".
    confirmar(Acao::ResolverMdns, evento(m, Evento::WifiLigado, 1000002));
    confirmar(EstadoPonte::ALigar, m);
}

void test_wifi_perdido_a_esperar_nao_fecha() {
    MaquinaPonte m = maquinaLigada(0);
    fechada(m, 1000, 10);
    confirmar(Acao::Nenhuma, evento(m, Evento::WifiPerdido, 20));
    confirmar(EstadoPonte::SemWifi, m);
    confirmar(Acao::Nenhuma, m.avancar(100000));
}

void test_eventos_fora_de_fase_sao_ignorados() {
    MaquinaPonte m = maquinaLigada(0);
    confirmar(Acao::Nenhuma, evento(m, Evento::WifiLigado, 1));        // repetido
    confirmar(Acao::Nenhuma, evento(m, Evento::Aberta, 2));            // tardio
    confirmar(Acao::Nenhuma, evento(m, Evento::MdnsFalhou, 3));
    confirmar(Acao::Nenhuma, mensagem(m, TipoMensagem::BemVindo, 4));  // repetido
    confirmar(EstadoPonte::Ligada, m);
}

// RF-ERR-02: uma ligação TCP que não abre conta logo como falha da tentativa,
// e as esperas crescem 1, 2, 4… s sem os 10 s de cada tentativa pelo meio.
void test_tcp_falhou_falha_logo_e_as_esperas_crescem() {
    MaquinaPonte m;
    m.configurar(true, "192.168.1.10");
    evento(m, Evento::WifiLigado, 0);
    uint32_t t = 0;
    for (uint32_t espera : {1000u, 2000u, 4000u, 8000u, 16000u, 30000u, 30000u}) {
        evento(m, Evento::MdnsFalhou, t + 2000);  // liga ao host da NVS
        TEST_ASSERT_TRUE(m.socketAtivo());
        confirmar(Acao::Nenhuma, evento(m, Evento::TcpFalhou, t + 5000));
        TEST_ASSERT_FALSE(m.socketAtivo());  // a tarefa deixa de chamar ws.loop()
        confirmar(EstadoPonte::Indisponivel, m);
        t = confirmarEspera(m, t + 5000, espera);
    }
}

void test_tcp_falhou_fora_de_fase_e_ignorado() {
    MaquinaPonte m = maquinaLigada(0);
    confirmar(Acao::Nenhuma, evento(m, Evento::TcpFalhou, 10));
    TEST_ASSERT_TRUE(m.ligada());
    // A autenticar (TCP já aberto) também não conta.
    fechada(m, 1000, 20);
    const uint32_t t = confirmarEspera(m, 20, 1000);
    m.tratarEvento(EventoPonte::mdnsResolvido("192.168.1.20"), t);
    evento(m, Evento::Aberta, t);
    confirmar(Acao::Nenhuma, evento(m, Evento::TcpFalhou, t + 1));
    TEST_ASSERT_TRUE(m.socketAtivo());
    // A esperar, também não: não encurta nem reinicia a espera.
    fechada(m, 1000, t + 2);
    confirmar(Acao::Nenhuma, evento(m, Evento::TcpFalhou, t + 3));
    confirmarEspera(m, t + 2, 2000);
}

// A 1.ª ligação sai já, mesmo pouco depois do arranque (millis() pequeno).
void test_biblioteca_liga_ja_depois_de_armada() {
    const uint32_t r = logica::PONTE_RELIGACAO_BIBLIOTECA_MS;
    // Sem armar, begin() deixa a última falha a 0: aos 3 s não ligaria.
    TEST_ASSERT_FALSE(logica::bibliotecaLiga(3000, 0, r));
    for (uint32_t agora : {0u, 1u, 3000u, r - 1, r, 0x7FFFFFFFu, 0xFFFFFFFFu}) {
        TEST_ASSERT_TRUE(logica::bibliotecaLiga(agora, logica::ultimaFalhaParaLigarJa(agora, r), r));
    }
}

// Depois de uma falha TCP, a biblioteca não volta a ligar durante a tentativa.
void test_biblioteca_nao_religa_na_mesma_tentativa() {
    const uint32_t r = logica::PONTE_RELIGACAO_BIBLIOTECA_MS;
    for (uint32_t falha : {5000u, 0xFFFFF000u}) {  // o 2.º atravessa a volta do contador
        TEST_ASSERT_FALSE(logica::bibliotecaLiga(falha, falha, r));
        TEST_ASSERT_FALSE(logica::bibliotecaLiga(falha + logica::PONTE_LIMITE_TENTATIVA_MS, falha, r));
        TEST_ASSERT_TRUE(logica::bibliotecaLiga(falha + r, falha, r));
    }
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_escolher_endereco);
    RUN_TEST(test_sem_wifi_nao_ha_acao);
    RUN_TEST(test_mdns_resolvido_liga_ao_ip_do_mdns);
    RUN_TEST(test_mdns_falhou_usa_a_nvs);
    RUN_TEST(test_mdns_falhou_sem_nvs_e_indisponivel);
    RUN_TEST(test_sem_token_fica_indisponivel);
    RUN_TEST(test_falhas_seguidas_e_reposicao);
    RUN_TEST(test_token_invalido_espera_30_s);
    RUN_TEST(test_versao_incompativel_espera_30_s);
    RUN_TEST(test_sem_bem_vindo_em_10_s_falha);
    RUN_TEST(test_ligacao_tcp_sem_resposta_esgota_aos_10_s);
    RUN_TEST(test_ping_a_cada_15_s_e_pong);
    RUN_TEST(test_sem_pong_em_10_s_fecha);
    RUN_TEST(test_volta_a_zero_do_contador);
    RUN_TEST(test_wifi_perdido_com_ligacao_fecha_e_para);
    RUN_TEST(test_wifi_perdido_a_esperar_nao_fecha);
    RUN_TEST(test_eventos_fora_de_fase_sao_ignorados);
    RUN_TEST(test_tcp_falhou_falha_logo_e_as_esperas_crescem);
    RUN_TEST(test_tcp_falhou_fora_de_fase_e_ignorado);
    RUN_TEST(test_biblioteca_liga_ja_depois_de_armada);
    RUN_TEST(test_biblioteca_nao_religa_na_mesma_tentativa);
    return UNITY_END();
}
