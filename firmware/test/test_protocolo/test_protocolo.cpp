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
    const size_t n = logica::construirOla(buf, sizeof(buf), TOKEN, "m5s3-a1b2c3", "0.3.0");
    const std::string esperado = std::string("{\"tipo\":\"ola\",\"versao\":3,\"token\":\"") + TOKEN +
                                 "\",\"dispositivo\":\"m5s3-a1b2c3\",\"firmware\":\"0.3.0\"}";
    TEST_ASSERT_EQUAL_STRING(esperado.c_str(), buf);
    TEST_ASSERT_EQUAL_size_t(esperado.size(), n);
}

void test_ola_sem_firmware_e_sem_espaco() {
    char buf[256];
    logica::construirOla(buf, sizeof(buf), "t", "m5s3-000000", nullptr);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"ola\",\"versao\":3,\"token\":\"t\",\"dispositivo\":\"m5s3-000000\"}",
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
    MensagemPonte m = ler("{\"tipo\":\"bem_vindo\",\"versao\":3,\"ponte\":\"0.4.0\"}");
    confirmar(TipoMensagem::BemVindo, m);
    TEST_ASSERT_EQUAL_INT32(3, m.versao);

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
    // Um tipo de uma versão futura (na v3, `resposta` já é conhecida).
    confirmar(TipoMensagem::Desconhecida, ler("{\"tipo\":\"tipo_futuro\",\"texto\":\"x\"}"));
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


// Exemplos de docs/PROTOCOLO.md, secção 5 (critério 8).
void test_audio_inicio_fim_e_cancelar_como_no_protocolo() {
    char buf[200];
    TEST_ASSERT_EQUAL_size_t(
        strlen("{\"tipo\":\"audio_inicio\",\"pedido\":12,\"formato\":\"pcm_s16le\",\"taxa\":16000,\"canais\":1}"),
        logica::construirAudioInicio(buf, sizeof(buf), 12));
    TEST_ASSERT_EQUAL_STRING(
        "{\"tipo\":\"audio_inicio\",\"pedido\":12,\"formato\":\"pcm_s16le\",\"taxa\":16000,\"canais\":1}", buf);
    logica::construirAudioFim(buf, sizeof(buf), 12, logica::MotivoFim::Largado);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"audio_fim\",\"pedido\":12,\"motivo\":\"largado\"}", buf);
    logica::construirAudioFim(buf, sizeof(buf), 12, logica::MotivoFim::Maximo);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"audio_fim\",\"pedido\":12,\"motivo\":\"maximo\"}", buf);
    logica::construirAudioFim(buf, sizeof(buf), 12);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"audio_fim\",\"pedido\":12}", buf);
    logica::construirAudioCancelar(buf, sizeof(buf), 2147483647);
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"audio_cancelar\",\"pedido\":2147483647}", buf);
}

void test_audio_recusa_pedido_invalido_ou_sem_espaco() {
    char buf[200];
    TEST_ASSERT_EQUAL_size_t(0, logica::construirAudioInicio(buf, sizeof(buf), 0));
    TEST_ASSERT_EQUAL_size_t(0, logica::construirAudioFim(buf, sizeof(buf), -3));
    TEST_ASSERT_EQUAL_size_t(0, logica::construirAudioCancelar(buf, sizeof(buf), 0));
    char pequeno[30];
    TEST_ASSERT_EQUAL_size_t(0, logica::construirAudioInicio(pequeno, sizeof(pequeno), 1));
}

void test_interpreta_estado_transcricao_e_erro_de_pedido() {
    MensagemPonte m = ler("{\"tipo\":\"estado\",\"pedido\":12,\"estado\":\"a_transcrever\"}");
    confirmar(TipoMensagem::Estado, m);
    TEST_ASSERT_EQUAL_INT32(12, m.pedido);

    m = ler("{\"tipo\":\"transcricao\",\"pedido\":12,\"texto\":\"Que horas s\xc3\xa3o?\",\"lingua\":\"pt\"}");
    confirmar(TipoMensagem::Transcricao, m);
    TEST_ASSERT_EQUAL_INT32(12, m.pedido);
    TEST_ASSERT_EQUAL_STRING("Que horas s\xc3\xa3o?", m.texto);
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(logica::Lingua::Pt), static_cast<uint8_t>(m.lingua));

    m = ler("{\"tipo\":\"transcricao\",\"pedido\":3,\"texto\":\"What time is it?\",\"lingua\":\"en\"}");
    TEST_ASSERT_EQUAL_UINT8(static_cast<uint8_t>(logica::Lingua::En), static_cast<uint8_t>(m.lingua));

    m = ler("{\"tipo\":\"erro\",\"pedido\":12,\"codigo\":\"nao_percebi\"}");
    confirmar(TipoMensagem::Erro, m);
    TEST_ASSERT_EQUAL_INT32(12, m.pedido);
    TEST_ASSERT_EQUAL_STRING("nao_percebi", m.codigo);

    // Erro da ligação: sem `pedido`.
    m = ler("{\"tipo\":\"erro\",\"codigo\":\"campo_invalido\",\"mensagem\":\"x\"}");
    confirmar(TipoMensagem::Erro, m);
    TEST_ASSERT_EQUAL_INT32(logica::SEM_PEDIDO, m.pedido);
}

void test_transcricao_com_1024_bytes_cabe() {
    const std::string texto(1024, 'a');
    const std::string json = "{\"tipo\":\"transcricao\",\"pedido\":1,\"texto\":\"" + texto + "\",\"lingua\":\"pt\"}";
    MensagemPonte m = ler(json.c_str());
    confirmar(TipoMensagem::Transcricao, m);
    TEST_ASSERT_EQUAL_size_t(1024, strlen(m.texto));
    const std::string longo = "{\"tipo\":\"transcricao\",\"pedido\":1,\"texto\":\"" + std::string(1025, 'a') +
                              "\",\"lingua\":\"pt\"}";
    confirmar(TipoMensagem::Invalida, ler(longo.c_str()));
}

void test_rejeita_mensagens_de_pedido_invalidas() {
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"estado\",\"estado\":\"a_transcrever\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"estado\",\"pedido\":0,\"estado\":\"a_transcrever\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"estado\",\"pedido\":1}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"transcricao\",\"pedido\":1,\"texto\":\"\",\"lingua\":\"pt\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"transcricao\",\"pedido\":1,\"texto\":\"x\",\"lingua\":\"sv\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"transcricao\",\"pedido\":1,\"texto\":\"x\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"transcricao\",\"pedido\":2147483648,\"texto\":\"x\",\"lingua\":\"pt\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"erro\",\"codigo\":\"ocupado\",\"pedido\":-1}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"erro\",\"codigo\":\"ocupado\",\"pedido\":1.5}"));
    // Um estado que esta versão não conhece ignora-se.
    confirmar(TipoMensagem::Desconhecida, ler("{\"tipo\":\"estado\",\"pedido\":1,\"estado\":\"a_pensar\"}"));
}

// Versão 3 (secção 9; RF-DIS-08, RF-DIS-11, RF-ERR-04, RF-ERR-08).
void test_ola_leva_a_versao_3() {
    TEST_ASSERT_EQUAL_INT32(3, logica::VERSAO_PROTOCOLO);
}

void test_interpreta_resposta() {
    MensagemPonte m = ler("{\"tipo\":\"resposta\",\"pedido\":12,\"texto\":\"S\xc3\xa3o 10 e meia.\"}");
    confirmar(TipoMensagem::Resposta, m);
    TEST_ASSERT_EQUAL_INT32(12, m.pedido);
    TEST_ASSERT_EQUAL_STRING("S\xc3\xa3o 10 e meia.", m.texto);  // UTF-8 como veio

    // 2000 bytes cabem (a ponte corta a esse limite); 2001 já não.
    const std::string max = "{\"tipo\":\"resposta\",\"pedido\":1,\"texto\":\"" + std::string(2000, 'a') + "\"}";
    m = ler(max.c_str());
    confirmar(TipoMensagem::Resposta, m);
    TEST_ASSERT_EQUAL_size_t(2000, strlen(m.texto));
    const std::string longo = "{\"tipo\":\"resposta\",\"pedido\":1,\"texto\":\"" + std::string(2001, 'a') + "\"}";
    confirmar(TipoMensagem::Invalida, ler(longo.c_str()));

    // 2000 bytes de "ã" (1000 caracteres de 2 bytes) também cabem.
    std::string acentos;
    for (int i = 0; i < 1000; ++i) {
        acentos += "\xc3\xa3";
    }
    m = ler(("{\"tipo\":\"resposta\",\"pedido\":1,\"texto\":\"" + acentos + "\"}").c_str());
    confirmar(TipoMensagem::Resposta, m);
    TEST_ASSERT_EQUAL_size_t(2000, strlen(m.texto));

    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"resposta\",\"texto\":\"x\"}"));             // sem pedido
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"resposta\",\"pedido\":0,\"texto\":\"x\"}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"resposta\",\"pedido\":1,\"texto\":\"\"}"));  // vazia
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"resposta\",\"pedido\":1}"));
    confirmar(TipoMensagem::Invalida, ler("{\"tipo\":\"resposta\",\"pedido\":1,\"texto\":3}"));
}

void test_interpreta_conversa_reiniciada_e_erros_novos() {
    MensagemPonte m = ler("{\"tipo\":\"conversa_reiniciada\",\"id\":5}");
    confirmar(TipoMensagem::ConversaReiniciada, m);
    TEST_ASSERT_EQUAL_INT32(5, m.id);
    m = ler("{\"tipo\":\"conversa_reiniciada\"}");
    confirmar(TipoMensagem::ConversaReiniciada, m);
    TEST_ASSERT_EQUAL_INT32(logica::SEM_ID, m.id);

    m = ler("{\"tipo\":\"erro\",\"pedido\":12,\"codigo\":\"opencode_tempo_esgotado\"}");
    confirmar(TipoMensagem::Erro, m);
    TEST_ASSERT_EQUAL_STRING("opencode_tempo_esgotado", m.codigo);
    m = ler("{\"tipo\":\"erro\",\"pedido\":12,\"codigo\":\"opencode_falhou\",\"mensagem\":\"x\"}");
    TEST_ASSERT_EQUAL_STRING("opencode_falhou", m.codigo);

    // `ocupado` em resposta a conversa_reiniciar: com o `id` e sem `pedido` (secção 5).
    m = ler("{\"tipo\":\"erro\",\"codigo\":\"ocupado\",\"id\":5}");
    confirmar(TipoMensagem::Erro, m);
    TEST_ASSERT_EQUAL_INT32(5, m.id);
    TEST_ASSERT_EQUAL_INT32(logica::SEM_PEDIDO, m.pedido);
}

void test_constroi_conversa_reiniciar() {
    char buf[64];
    TEST_ASSERT_NOT_EQUAL(0, logica::construirConversaReiniciar(buf, sizeof(buf), 5));
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"conversa_reiniciar\",\"id\":5}", buf);
    logica::construirConversaReiniciar(buf, sizeof(buf));
    TEST_ASSERT_EQUAL_STRING("{\"tipo\":\"conversa_reiniciar\"}", buf);
    char pequeno[20];
    TEST_ASSERT_EQUAL_size_t(0, logica::construirConversaReiniciar(pequeno, sizeof(pequeno), 5));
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
    RUN_TEST(test_audio_inicio_fim_e_cancelar_como_no_protocolo);
    RUN_TEST(test_audio_recusa_pedido_invalido_ou_sem_espaco);
    RUN_TEST(test_interpreta_estado_transcricao_e_erro_de_pedido);
    RUN_TEST(test_transcricao_com_1024_bytes_cabe);
    RUN_TEST(test_rejeita_mensagens_de_pedido_invalidas);
    RUN_TEST(test_ola_leva_a_versao_3);
    RUN_TEST(test_interpreta_resposta);
    RUN_TEST(test_interpreta_conversa_reiniciada_e_erros_novos);
    RUN_TEST(test_constroi_conversa_reiniciar);
    return UNITY_END();
}
