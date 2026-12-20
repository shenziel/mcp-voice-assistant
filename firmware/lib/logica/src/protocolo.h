// Mensagens JSON do protocolo dispositivo <-> ponte, versão 3 (docs/PROTOCOLO.md,
// secções 5, 8 e 9; RF-PON-01, RF-DIS-02, RF-DIS-03, RF-DIS-07, RF-DIS-08, RF-DIS-11,
// RF-ERR-04, RF-ERR-08). C++ puro: só constrói e interpreta texto, por isso testa-se
// no computador.
#pragma once

#include <cstddef>
#include <cstdint>

namespace logica {

constexpr int32_t VERSAO_PROTOCOLO = 3;
constexpr int32_t SEM_ID = -1;  // `id` é opcional (0 a 2^31-1)
constexpr int32_t SEM_PEDIDO = 0;  // `pedido` vai de 1 a 2^31-1 (secção 5)
constexpr size_t ECO_MAX_BYTES = 256;
constexpr size_t TRANSCRICAO_MAX_BYTES = 1024;
constexpr size_t RESPOSTA_MAX_BYTES = 2000;  // secção 9.3, regra 3
constexpr size_t TEXTO_MAX_BYTES = RESPOSTA_MAX_BYTES;  // o maior texto recebido
static_assert(TEXTO_MAX_BYTES >= TRANSCRICAO_MAX_BYTES && TEXTO_MAX_BYTES >= ECO_MAX_BYTES,
              "o texto da mensagem tem de levar qualquer texto recebido");

// Formato do áudio (secção 8.1, RF-DIS-03).
constexpr char AUDIO_FORMATO[] = "pcm_s16le";
constexpr uint32_t AUDIO_TAXA = 16000;
constexpr uint32_t AUDIO_CANAIS = 1;
constexpr uint32_t AUDIO_BYTES_AMOSTRA = 2;
constexpr size_t TAMANHO_CODIGO_ERRO = 32;
constexpr size_t TOKEN_MIN_CARACTERES = 32;
constexpr size_t TOKEN_MAX_CARACTERES = 64;
constexpr size_t TAMANHO_DISPOSITIVO = 12;  // "m5s3-" + 6 hex + '\0'

// Códigos de fecho do WebSocket (secção 7) que mudam a reação do dispositivo.
constexpr uint16_t FECHO_DESCONHECIDO = 0;
constexpr uint16_t FECHO_NORMAL = 1000;
constexpr uint16_t FECHO_TOKEN_INVALIDO = 4001;
constexpr uint16_t FECHO_VERSAO_INCOMPATIVEL = 4002;

// Invalida: não é JSON, não é um objeto, falta `tipo` ou um campo obrigatório
// está errado. Desconhecida: `tipo` válido mas que esta versão não conhece.
// Um `estado` com um valor que esta versão não conhece também é Desconhecida.
enum class TipoMensagem : uint8_t {
    Invalida,
    Desconhecida,
    BemVindo,
    Pong,
    Eco,
    Erro,
    Estado,       // estado "a_transcrever" de um pedido
    Transcricao,         // na versão 3 não é terminal (secção 8.3, regra 6)
    Resposta,            // mensagem terminal do pedido (secção 9)
    ConversaReiniciada,  // resposta a conversa_reiniciar (secção 9.1)
};

enum class Lingua : uint8_t { Nenhuma, Pt, En };

// Motivo opcional do audio_fim (só para o log da ponte).
enum class MotivoFim : uint8_t { Nenhum, Largado, Maximo };

// Mensagem recebida da ponte. Os campos que o tipo não usa ficam vazios.
struct MensagemPonte {
    TipoMensagem tipo = TipoMensagem::Invalida;
    int32_t id = SEM_ID;
    int32_t versao = 0;                     // bem_vindo
    int32_t pedido = SEM_PEDIDO;            // estado, transcricao, resposta e erro (opcional)
    Lingua lingua = Lingua::Nenhuma;        // transcricao
    char texto[TEXTO_MAX_BYTES + 1] = {};   // eco, transcricao e resposta (UTF-8, como veio)
    char codigo[TAMANHO_CODIGO_ERRO] = {};  // erro (cortado se for maior)
};

// Campos desconhecidos são ignorados (secção 5).
MensagemPonte interpretarMensagem(const char* json, size_t tamanho);

// Escrevem o JSON em `destino` (com '\0') e devolvem o comprimento,
// ou 0 se não couber ou se os dados forem inválidos.
size_t construirOla(char* destino, size_t tamanho, const char* token, const char* dispositivo,
                    const char* firmware);
size_t construirPing(char* destino, size_t tamanho, int32_t id = SEM_ID);
size_t construirEco(char* destino, size_t tamanho, const char* texto, int32_t id = SEM_ID);
// Pedidos de áudio (secção 8). `pedido` tem de estar entre 1 e 2^31-1.
// audio_inicio leva sempre o formato fixo: pcm_s16le, 16000 Hz, 1 canal.
size_t construirAudioInicio(char* destino, size_t tamanho, int32_t pedido);
size_t construirAudioFim(char* destino, size_t tamanho, int32_t pedido,
                         MotivoFim motivo = MotivoFim::Nenhum);
size_t construirAudioCancelar(char* destino, size_t tamanho, int32_t pedido);
// Reinício da conversa (secção 9.1, RF-DIS-11). `id` é opcional (SEM_ID: sem campo).
size_t construirConversaReiniciar(char* destino, size_t tamanho, int32_t id = SEM_ID);

// A biblioteca WebSocket não entrega o código de fecho, mas a ponte envia sempre
// `erro` antes de fechar com 4001 ou 4002 (secção 7). Devolve o fecho que esse
// `erro` anuncia, ou FECHO_DESCONHECIDO.
uint16_t fechoAnunciadoPorErro(const char* codigo);

// O token tem de ter de 32 a 64 caracteres (secção 1, RF-CFG-04).
bool tokenComTamanhoValido(const char* token);

// "m5s3-" + 3 últimos bytes do MAC em hexadecimal minúsculo (secção 5).
bool formarDispositivo(const uint8_t mac[6], char* destino, size_t tamanho);

}  // namespace logica
