// Máquina de estados de um pedido de áudio (docs/PROTOCOLO.md, secção 8;
// RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-ERR-03). C++ puro, no estilo de MaquinaPonte:
// recebe os gestos do botão principal, os blocos gravados (só a contagem de
// amostras), as mensagens da ponte e o tempo, e diz à tarefa o que fazer.
//
// Fases:
//
//   Livre --carregar (ponte ligada)--> PreBuffer --8000 amostras--> AGravar
//   PreBuffer --largar + fim da captura--> Livre (sem mensagem, nada enviado)
//   AGravar --largar + fim da captura, ou 480 000 amostras--> AEsperar
//   AEsperar --transcricao / erro do pedido / 130 s--> Livre
//   PreBuffer, AGravar, AEsperar --ligação perdida, falha de envio, fila cheia--> Livre
//
// A captura do microfone é identificada por um número (`captura`): blocos e
// avisos de uma captura que já não é a atual ignoram-se.
#pragma once

#include <cstddef>
#include <cstdint>

#include "protocolo.h"

namespace logica {

constexpr uint32_t PEDIDO_PRE_BUFFER_AMOSTRAS = AUDIO_TAXA / 2;   // 0,5 s (regra 1)
constexpr uint32_t PEDIDO_MAX_AMOSTRAS = AUDIO_TAXA * 30;         // 30 s (regra 2)
constexpr uint32_t PEDIDO_LIMITE_TERMINAL_MS = 130000;            // regra 10
constexpr int32_t PEDIDO_MAXIMO = 2147483647;                     // 2^31-1 (regra 4)
// Blocos guardados no pré-buffer. Com blocos de 100 ms bastam 5; blocos com
// menos de 8000 / 8 = 1000 amostras não são suportados (o pedido falha).
constexpr size_t PEDIDO_PENDENTES_MAX = 8;
constexpr size_t PEDIDO_ACOES_MAX = PEDIDO_PENDENTES_MAX + 3;
// "PT: " + transcrição transliterada (nunca maior do que os bytes UTF-8) + '\0'.
constexpr size_t PEDIDO_TEXTO_ECRA = 4 + TRANSCRICAO_MAX_BYTES + 1;

struct AcaoPedido {
    enum class Tipo : uint8_t {
        IniciarCaptura,  // começar a gravar a captura `captura`
        PararCaptura,    // parar; a tarefa de áudio responde com capturaTerminada()
        EnviarInicio,    // audio_inicio de `pedido`
        EnviarBloco,     // binário: `amostras` do bloco `indice` desta captura
        EnviarFim,       // audio_fim de `pedido`, com `motivo`
        EnviarCancelar,  // audio_cancelar de `pedido`
    };

    Tipo tipo;
    int32_t pedido = SEM_PEDIDO;
    uint32_t captura = 0;
    uint32_t indice = 0;    // EnviarBloco: 0, 1, 2… desde o início da captura
    uint32_t amostras = 0;  // EnviarBloco: pode ser menos do que o bloco (limite de 30 s)
    MotivoFim motivo = MotivoFim::Nenhum;
};

// Lista de ações, a executar por ordem. Se um envio falhar, a tarefa para de
// executar a lista e chama envioFalhou().
struct AcoesPedido {
    AcaoPedido itens[PEDIDO_ACOES_MAX];
    size_t n = 0;

    void juntar(const AcaoPedido& a) {
        if (n < PEDIDO_ACOES_MAX) {
            itens[n++] = a;
        }
    }
};

class MaquinaPedido {
public:
    // Botão principal. Sem ponte ligada, ou com um pedido por terminar, não faz nada (regras 3 e 13).
    AcoesPedido carregar(bool ponte_ligada, uint32_t agora_ms);
    AcoesPedido largar(uint32_t agora_ms);

    // Bloco de `amostras` gravado na captura `captura`. A tarefa guarda os dados
    // no lugar proximoIndice() % PEDIDO_PENDENTES_MAX antes de chamar.
    AcoesPedido bloco(uint32_t captura, uint32_t amostras, uint32_t agora_ms);
    // A tarefa de áudio parou a captura (depois de PararCaptura) e já entregou
    // todos os blocos dela, incluindo o que estava a gravar ao largar.
    AcoesPedido capturaTerminada(uint32_t captura, uint32_t agora_ms);
    // A fila local de áudio encheu (regra 12).
    AcoesPedido filaCheia(uint32_t captura, uint32_t agora_ms);
    // Um envio à ponte falhou (regra 12).
    AcoesPedido envioFalhou(uint32_t agora_ms);
    // A ligação à ponte caiu (regra 11, RF-ERR-03).
    AcoesPedido ligacaoPerdida(uint32_t agora_ms);

    // Mensagens da ponte já interpretadas. Só contam as do pedido em curso;
    // as de um pedido que já terminou ignoram-se.
    AcoesPedido mensagem(const MensagemPonte& m, uint32_t agora_ms);

    // Chamar periodicamente: tempo limite de 130 s (regra 10).
    AcoesPedido avancar(uint32_t agora_ms);

    // Texto da área do pedido no ecrã (só ASCII) e um contador que muda
    // sempre que o texto muda.
    const char* textoEcra() const { return texto_; }
    uint32_t versaoEcra() const { return versao_ecra_; }

    // Índice que o próximo bloco desta captura vai ter.
    uint32_t proximoIndice() const { return blocos_; }
    uint32_t captura() const { return captura_; }
    int32_t pedido() const { return pedido_; }
    uint32_t amostras() const { return amostras_; }
    // A gravar: entre carregar e o fim da captura (antes ou depois de enviar o início).
    bool aGravar() const { return fase_ == Fase::PreBuffer || fase_ == Fase::AGravar; }
    bool aEsperar() const { return fase_ == Fase::AEsperar; }
    // Já enviou audio_inicio e ainda não terminou: pedido() é o número dele.
    bool pedidoAtivo() const { return fase_ == Fase::AGravar || fase_ == Fase::AEsperar; }
    bool livre() const { return fase_ == Fase::Livre; }

    // Para os testes: o último `pedido` usado (o próximo é este + 1, ou 1).
    void definirUltimoPedido(int32_t pedido) { pedido_ = pedido; }

private:
    enum class Fase : uint8_t { Livre, PreBuffer, AGravar, AEsperar };

    void mostrar(const char* texto);
    void mostrarSegundos();
    // Termina o pedido: para a captura se ainda corre, envia audio_cancelar se
    // `cancelar` e mostra `texto` (nullptr: volta ao ecrã anterior).
    AcoesPedido terminar(const char* texto, bool cancelar);
    void enviarAte(AcoesPedido& acoes, uint32_t indice, uint32_t amostras);

    Fase fase_ = Fase::Livre;
    bool captura_ativa_ = false;  // pedimos IniciarCaptura e ainda não PararCaptura
    uint32_t captura_ = 0;
    uint32_t blocos_ = 0;
    uint32_t amostras_ = 0;
    uint32_t pendentes_[PEDIDO_PENDENTES_MAX] = {};  // amostras de cada bloco do pré-buffer
    int32_t pedido_ = 0;  // o último usado; 0 antes do primeiro
    uint32_t inicio_espera_ms_ = 0;
    uint32_t versao_ecra_ = 0;
    char texto_[PEDIDO_TEXTO_ECRA] = {};
    char texto_anterior_[PEDIDO_TEXTO_ECRA] = {};
};

// Texto do ecrã para um código de erro de um pedido (secção 8.4).
const char* textoErroPedido(const char* codigo);

}  // namespace logica
