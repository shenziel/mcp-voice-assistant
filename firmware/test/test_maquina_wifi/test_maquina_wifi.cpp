#include <maquina_wifi.h>
#include <unity.h>

#include <initializer_list>

using logica::AcaoWifi;
using logica::EstadoWifi;
using logica::EventoWifi;
using logica::MaquinaWifi;

void setUp() {}
void tearDown() {}

static void confirmar(AcaoWifi esperada, AcaoWifi obtida) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperada), static_cast<uint8_t>(obtida));
}

static void confirmar(EstadoWifi esperado, const MaquinaWifi& m) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperado), static_cast<uint8_t>(m.estado()));
}

// A máquina acabou de falhar no instante `t`: confirma que espera `espera_ms`
// certos, sempre em SemRede, e que depois tenta. Devolve o instante da tentativa.
static uint32_t confirmarEspera(MaquinaWifi& m, uint32_t t, uint32_t espera_ms) {
    confirmar(EstadoWifi::SemRede, m);
    confirmar(AcaoWifi::Nenhuma, m.avancar(t + espera_ms - 1));
    confirmar(AcaoWifi::Ligar, m.avancar(t + espera_ms));
    confirmar(EstadoWifi::SemRede, m);
    return t + espera_ms;
}

static MaquinaWifi maquinaLigada(uint32_t t) {
    MaquinaWifi m;
    m.iniciar(true, t);
    m.tratarEvento(EventoWifi::IpObtido, t);
    return m;
}

void test_primeira_ligacao() {
    MaquinaWifi m;
    confirmar(AcaoWifi::Ligar, m.iniciar(true, 0));
    confirmar(EstadoWifi::ALigar, m);
    confirmar(AcaoWifi::Nenhuma, m.avancar(5000));
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpObtido, 5001));
    confirmar(EstadoWifi::Ligado, m);
    // Ligada não tem tempo limite.
    confirmar(AcaoWifi::Nenhuma, m.avancar(1000000));
    confirmar(EstadoWifi::Ligado, m);
}

void test_sem_credenciais_fica_sem_rede() {
    MaquinaWifi m;
    confirmar(AcaoWifi::Nenhuma, m.iniciar(false, 0));
    confirmar(AcaoWifi::Nenhuma, m.avancar(1000000));
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpObtido, 1000000));
    confirmar(EstadoWifi::SemRede, m);
}

void test_tentativa_esgota_aos_15_s() {
    MaquinaWifi m;
    m.iniciar(true, 100);
    confirmar(AcaoWifi::Nenhuma, m.avancar(15099));
    confirmar(EstadoWifi::ALigar, m);
    confirmar(AcaoWifi::Desligar, m.avancar(15100));
    confirmarEspera(m, 15100, 1000);
}

void test_falha_imediata_nao_volta_a_mostrar_a_ligar() {
    MaquinaWifi m;
    m.iniciar(true, 0);
    confirmar(AcaoWifi::Desligar, m.tratarEvento(EventoWifi::LigacaoPerdida, 300));
    confirmarEspera(m, 300, 1000);
}

void test_queda_e_religacao() {
    MaquinaWifi m = maquinaLigada(0);
    confirmar(AcaoWifi::Desligar, m.tratarEvento(EventoWifi::LigacaoPerdida, 60000));
    const uint32_t t = confirmarEspera(m, 60000, 1000);
    m.tratarEvento(EventoWifi::IpObtido, t + 2000);
    confirmar(EstadoWifi::Ligado, m);
}

void test_sequencia_de_esperas_e_limite() {
    const uint32_t esperas[] = {1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000};
    MaquinaWifi m;
    m.iniciar(true, 0);
    uint32_t t = 0;
    for (uint32_t espera : esperas) {
        t += logica::LIMITE_TENTATIVA_MS;
        confirmar(AcaoWifi::Desligar, m.avancar(t));
        t = confirmarEspera(m, t, espera);
    }
}

void test_nunca_desiste() {
    MaquinaWifi m;
    m.iniciar(true, 0);
    uint32_t t = 0;
    for (int i = 0; i < 1000; i++) {
        confirmar(AcaoWifi::Desligar, m.tratarEvento(EventoWifi::LigacaoPerdida, t));
        t += logica::ESPERA_MAXIMA_MS;
        confirmar(AcaoWifi::Ligar, m.avancar(t));
    }
}

void test_ligar_repoe_as_esperas() {
    MaquinaWifi m;
    m.iniciar(true, 0);
    uint32_t t = 0;
    for (uint32_t espera : {1000u, 2000u, 4000u}) {
        m.tratarEvento(EventoWifi::LigacaoPerdida, t);
        t = confirmarEspera(m, t, espera);
    }
    m.tratarEvento(EventoWifi::IpObtido, t);
    m.tratarEvento(EventoWifi::LigacaoPerdida, t + 10);
    t = confirmarEspera(m, t + 10, 1000);
    m.tratarEvento(EventoWifi::LigacaoPerdida, t);
    confirmarEspera(m, t, 2000);
}

void test_queda_repetida_nao_prolonga_a_espera() {
    MaquinaWifi m = maquinaLigada(0);
    m.tratarEvento(EventoWifi::LigacaoPerdida, 1000);
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::LigacaoPerdida, 1500));
    confirmarEspera(m, 1000, 1000);
}

void test_ip_tardio_durante_a_espera_e_ignorado() {
    MaquinaWifi m;
    m.iniciar(true, 0);
    m.avancar(15000);
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpObtido, 15200));
    confirmarEspera(m, 15000, 1000);
}

void test_ip_perdido_a_tentar_e_ignorado() {
    MaquinaWifi m = maquinaLigada(0);
    m.tratarEvento(EventoWifi::LigacaoPerdida, 1000);
    const uint32_t t = confirmarEspera(m, 1000, 1000);
    // Aviso antigo a meio da nova tentativa: não a aborta nem lhe muda o limite.
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpPerdido, t + 100));
    confirmar(AcaoWifi::Nenhuma, m.avancar(t + logica::LIMITE_TENTATIVA_MS - 1));
    confirmar(AcaoWifi::Desligar, m.avancar(t + logica::LIMITE_TENTATIVA_MS));
}

void test_ip_perdido_a_esperar_e_ignorado() {
    MaquinaWifi m = maquinaLigada(0);
    m.tratarEvento(EventoWifi::LigacaoPerdida, 1000);
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpPerdido, 1500));
    confirmarEspera(m, 1000, 1000);
}

void test_ip_perdido_com_ligacao_e_uma_queda() {
    MaquinaWifi m = maquinaLigada(0);
    confirmar(AcaoWifi::Desligar, m.tratarEvento(EventoWifi::IpPerdido, 60000));
    const uint32_t t = confirmarEspera(m, 60000, 1000);
    m.tratarEvento(EventoWifi::IpObtido, t + 2000);
    confirmar(EstadoWifi::Ligado, m);
}

void test_ip_repetido_nao_muda_nada() {
    MaquinaWifi m = maquinaLigada(0);
    confirmar(AcaoWifi::Nenhuma, m.tratarEvento(EventoWifi::IpObtido, 500));
    confirmar(EstadoWifi::Ligado, m);
}

void test_iniciar_repetido_e_ignorado() {
    MaquinaWifi m = maquinaLigada(0);
    confirmar(AcaoWifi::Nenhuma, m.iniciar(true, 500));
    confirmar(EstadoWifi::Ligado, m);
}

void test_volta_a_zero_do_contador() {
    const uint32_t inicio = UINT32_MAX - 4999;  // faltam 5 s para a volta
    MaquinaWifi m;
    m.iniciar(true, inicio);
    confirmar(AcaoWifi::Nenhuma, m.avancar(9999));
    confirmar(AcaoWifi::Desligar, m.avancar(10000));

    MaquinaWifi espera;
    espera.iniciar(true, UINT32_MAX - 499);
    espera.tratarEvento(EventoWifi::LigacaoPerdida, UINT32_MAX - 499);
    confirmar(AcaoWifi::Nenhuma, espera.avancar(499));
    confirmar(AcaoWifi::Ligar, espera.avancar(500));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_primeira_ligacao);
    RUN_TEST(test_sem_credenciais_fica_sem_rede);
    RUN_TEST(test_tentativa_esgota_aos_15_s);
    RUN_TEST(test_falha_imediata_nao_volta_a_mostrar_a_ligar);
    RUN_TEST(test_queda_e_religacao);
    RUN_TEST(test_sequencia_de_esperas_e_limite);
    RUN_TEST(test_nunca_desiste);
    RUN_TEST(test_ligar_repoe_as_esperas);
    RUN_TEST(test_queda_repetida_nao_prolonga_a_espera);
    RUN_TEST(test_ip_tardio_durante_a_espera_e_ignorado);
    RUN_TEST(test_ip_perdido_a_tentar_e_ignorado);
    RUN_TEST(test_ip_perdido_a_esperar_e_ignorado);
    RUN_TEST(test_ip_perdido_com_ligacao_e_uma_queda);
    RUN_TEST(test_ip_repetido_nao_muda_nada);
    RUN_TEST(test_iniciar_repetido_e_ignorado);
    RUN_TEST(test_volta_a_zero_do_contador);
    return UNITY_END();
}
