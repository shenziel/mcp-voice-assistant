#include <protocolo.h>
#include <unity.h>

#include <cstring>
#include <string>

using logica::MensagemPonte;
using logica::TipoMensagem;

void setUp() {}
void tearDown() {}

static MensagemPonte ler(const char* json) { return logica::interpretarMensagem(json, strlen(json)); }

static void confirmar(TipoMensagem esperado, const MensagemPonte& m) {
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(esperado), static_cast<uint8_t>(m.tipo));
}

static const char TOKEN[] = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

void test_ola_com_os_campos_exatos() {
    char buf[256];
    const size_t n = logica::construirOla(buf, sizeof(buf), TOKEN, "m5s3-a1b2c3", "0.2.0");
    const std::string esperado = std::string("{\"tipo\":\"ola\",\"versao\":1,\"token\":\"") + TOKEN +
                                 "\",\"dispositivo\":\"m5s3-a1b2c3\",\"firmware\":\"0.2.0\"}";
    TEST_ASSERT_EQUAL_STRING(esperado.c_str(), buf);
    TEST_ASSERT_EQUAL_size_t(esperado.size(), n);
}

void test_ola_sem_firmware_e_sem_espaco() {
    char buf[256];
    logica::construirOla(buf, sizeof(buf), "t", "m5s3-000000", nullptr);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"ola\",\"versao\":1,\"token\":\"t\",\"dispositivo\":\"m5s3-000000\"}",
                             buf);
    char pequeno[20];
    TEST_ASSERT_EQUAL_size_t(0, logica::construirOla(pequeno, sizeof(pequeno), TOKEN, "m5s3-a1b2c3", nullptr));
}

void test_ping_e_eco() {
    char buf[300];
    logica::construirPing(buf, sizeof(buf));
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"ping\"}", buf);
    logica::construirPing(buf, sizeof(buf), 3);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"ping\",\"id\":3}", buf);
    logica::construirEco(buf, sizeof(buf), "ola");
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"eco\",\"texto\":\"ola\"}", buf);
    logica::construirEco(buf, sizeof(buf), "teste 7", 7);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"eco\",\"texto\":\"teste 7\",\"id\":7}", buf);
}

void test_eco_recusa_texto_vazio_ou_longo() {
    char buf[600];
    TEST_ASSERT_EQUAL_size_t(0, logica::construirEco(buf, sizeof(buf), ""));
    TEST_ASSERT_EQUAL_size_t(0, logica::construirEco(buf, sizeof(buf), nullptr));
    const std::string max(256, 'a');
    TEST_ASSERT_NOT_EQUAL(0, logica::construirEco(buf, sizeof(buf), max.c_str()));
    const std::string longo(257, 'a');
    TEST_ASSERT_EQUAL_size_t(0, logica::construirEco(buf, sizeof(buf), longo.c_str()));
}

void test_interpreta_mensagens_da_ponte() {
    MensagemPonte m = ler("{\"tipo\":\"bem_vindo\",\"versao\":1,\"ponte\":\"0.2.0\"}");
    confirmar(TipoMensagem::BemVindo, m);
    TEST_ASSERT_EQUAL_INT32(1, m.versao);

    m = ler("{\"tipo\":\"pong\",\"id\":4}");
    confirmar(TipoMensagem::Pong, m);
    TEST_ASSERT_EQUAL_INT32(4, m.id);

    m = ler("{\"tipo\":\"eco\",\"texto\":\"teste 1\",\"id\":1}");
    confirmar(TipoMensagem::Eco, m);
    TEST_ASSERT_EQUAL_STRING("teste 1", m.texto);
    TEST_ASSERT_EQUAL_INT32(1, m.id);

    m = ler("{\"tipo\":\"erro\",\"codigo\":\"token_invalido\",\"mensagem\":\"x\"}");
    confirmar(TipoMensagem::Erro, m);
    TEST_ASSERT_EQUAL_STRING("token_invalido", m.codigo);
    TEST_ASSERT_EQUAL_INT32(logica::SEM_ID, m.id);
}

void test_aceita_campos_extra_e_tipo_desconhecido() {
    MensagemPonte m = ler("{\"novo\":[1,2],\"tipo\":\"pong\",\"outro\":{\"a\":true}}");
    confirmar(TipoMensagem::Pong, m);
    confirmar(TipoMensagem::Desconhecida, ler("{\"tipo\":\"resposta\",\"texto\":\"x\"}"));
}

void test_rejeita_mensagens_invalidas() {
    confirmar(TipoMensagem::Invalida, ler("{\"versao\":1}"));                 // sem tipo
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":3}"));                   // tipo não é texto
    confirmar(TipoMensagem::Invalida, ler("nao e json"));
    confirmar(TipoMensagem::Invalida, ler("[\"tipo\",\"pong\"]"));            // não é objeto
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"bem_vindo\"}"));       // sem versao
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"eco\",\"texto\":\"\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"erro\"}"));            // sem codigo
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"pong\",\"id\":-1}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"pong\",\"id\":2147483648}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"pong\",\"id\":1.5}"));
    confirmar(TipoMensagem::Invalida, logica::interpretarMensagem(nullptr, 0));
}

void test_fecho_anunciado_por_erro() {
    TEST_ASSERT_EQUAL_UINT16(4001, logica::fechoAnunciadoPorErro("token_invalido"));
    TEST_ASSERT_EQUAL_UINT16(4002, logica::fechoAnunciadoPorErro("versao_incompativel"));
    TEST_ASSERT_EQUAL_UINT16(0, logica::fechoAnunciadoPorErro("campo_invalido"));
    TEST_ASSERT_EQUAL_UINT16(0, logica::fechoAnunciadoPorErro(nullptr));
}

void test_tamanho_do_token() {
    TEST_ASSERT_FALSE(logica::tokenComTamanhoValido(nullptr));
    TEST_ASSERT_FALSE(logica::tokenComTamanhoValido(""));
    TEST_ASSERT_FALSE(logica::tokenComTamanhoValido(std::string(31, 'a').c_str()));
    TEST_ASSERT_TRUE(logica::tokenComTamanhoValido(std::string(32, 'a').c_str()));
    TEST_ASSERT_TRUE(logica::tokenComTamanhoValido(TOKEN));
    TEST_ASSERT_FALSE(logica::tokenComTamanhoValido(std::string(65, 'a').c_str()));
}

void test_identificador_do_dispositivo() {
    const uint8_t mac[6] = {0x10, 0x20, 0x30, 0xA1, 0xB2, 0x0C};
    char id[logica::TAMANHO_DISPOSITIVO];
    TEST_ASSERT_TRUE(logica::formarDispositivo(mac, id, sizeof(id)));
    TEST_ASSERT_EQUAL_STRING("m5s3-a1b20c", id);
    char pequeno[8];
    TEST_ASSERT_FALSE(logica::formarDispositivo(mac, pequeno, sizeof(pequeno)));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_ola_com_os_campos_exatos);
    RUN_TEST(test_ola_sem_firmware_e_sem_espaco);
    RUN_TEST(test_ping_e_eco);
    RUN_TEST(test_eco_recusa_texto_vazio_ou_longo);
    RUN_TEST(test_interpreta_mensagens_da_ponte);
    RUN_TEST(test_aceita_campos_extra_e_tipo_desconhecido);
    RUN_TEST(test_rejeita_mensagens_invalidas);
    RUN_TEST(test_fecho_anunciado_por_erro);
    RUN_TEST(test_tamanho_do_token);
    RUN_TEST(test_identificador_do_dispositivo);
    return UNITY_END();
}
