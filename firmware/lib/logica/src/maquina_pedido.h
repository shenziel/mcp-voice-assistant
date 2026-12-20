// Máquina de estados de um pedido de áudio e da conversa (docs/PROTOCOLO.md,
// secções 8 e 9; RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-DIS-08, RF-DIS-11, RF-ERR-03,
// RF-ERR-04, RF-ERR-08). C++ puro, no estilo de MaquinaPonte: recebe os gestos dos
// botões, os blocos gravados (só a contagem de amostras), as mensagens da ponte e
// o tempo, e diz à tarefa o que fazer.
//
// Fases do pedido:
//
//   Livre --carregar (ponte ligada)--> PreBuffer --8000 amostras--> AGravar
//   PreBuffer --largar + fim da captura--> Livre (sem mensagem, nada enviado)
//   AGravar --largar + fim da captura, ou 480 000 amostras--> AEsperar
//   AEsperar --transcricao--> APensar
//   AEsperar, APensar --resposta / erro do pedido--> Livre
//   AEsperar --130 s--> Livre (audio_cancelar);  APensar --70 s--> Livre (audio_cancelar)
//   PreBuffer, AGravar, AEsperar, APensar --ligação perdida, falha de envio, fila cheia--> Livre
//
// Reinício da conversa (secção 9.1), só com o pedido Livre:
//
//   pressão longa no secundário --> conversa_reiniciar(id) --conversa_reiniciada(id)--> "Conversa nova"
//                                                          --5 s, erro ou ligação perdida--> "Erro: repete"
//
// Com um pedido por terminar (ou um reinício por responder), o principal e a
// pressão longa no secundário não enviam nada: mostram "Ocupado" durante 2 s por
// cima do ecrã do pedido, que volta depois (secção 9.3, regra 4).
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
// Regra 10 de 8.3: depois de audio_fim, sem transcricao nem mensagem terminal.
constexpr uint32_t PEDIDO_LIMITE_TERMINAL_MS = 130000;
// Regra 10 de 8.3: depois de transcricao, sem mensagem terminal (a ponte desiste aos 60 s).
constexpr uint32_t PEDIDO_LIMITE_RESPOSTA_MS = 70000;
constexpr uint32_t PEDIDO_LIMITE_REINICIO_MS = 5000;  // secção 9.4
constexpr uint32_t PEDIDO_OCUPADO_MS = 2000;          // secção 9.3, regra 4
constexpr int32_t PEDIDO_MAXIMO = 2147483647;                     // 2^31-1 (regra 4)
// Blocos guardados no pré-buffer. Com blocos de 100 ms bastam 5; blocos com
// menos de 8000 / 8 = 1000 amostras não são suportados (o pedido falha).
constexpr size_t PEDIDO_PENDENTES_MAX = 8;
constexpr size_t PEDIDO_ACOES_MAX = PEDIDO_PENDENTES_MAX + 3;
// O maior texto do ecrã: "PT: " + transcrição, ou a resposta, transliterados
// (nunca maiores do que os bytes UTF-8), + '\0'.
constexpr size_t PEDIDO_TEXTO_ECRA =
    (4 + TRANSCRICAO_MAX_BYTES > RESPOSTA_MAX_BYTES ? 4 + TRANSCRICAO_MAX_BYTES : RESPOSTA_MAX_BYTES) + 1;

struct AcaoPedido {
    enum class Tipo : uint8_t {
        IniciarCaptura,  // começar a gravar a captura `captura`
        PararCaptura,    // parar; a tarefa de áudio responde com capturaTerminada()
        EnviarInicio,    // audio_inicio de `pedido`
        EnviarBloco,     // binário: `amostras` do bloco `indice` desta captura
        EnviarFim,       // audio_fim de `pedido`, com `motivo`
        EnviarCancelar,  // audio_cancelar de `pedido`
        EnviarReiniciar, // conversa_reiniciar com `id` (secção 9.1)
    };

    Tipo tipo;
    int32_t pedido = SEM_PEDIDO;
    uint32_t captura = 0;
    uint32_t indice = 0;    // EnviarBloco: 0, 1, 2… desde o início da captura
    uint32_t amostras = 0;  // EnviarBloco: pode ser menos do que o bloco (limite de 30 s)
    MotivoFim motivo = MotivoFim::Nenhum;
    int32_t id = SEM_ID;    // EnviarReiniciar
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

// O que a área do pedido mostra (só ASCII).
struct EcraPedido {
    char texto[PEDIDO_TEXTO_ECRA] = {};
    bool a_pensar = false;  // "A pensar" por baixo do texto (transcrição, secção 9.4)
    bool resposta = false;  // `texto` é uma resposta, a mostrar paginada
    uint16_t pagina = 0;    // resposta: página atual, de 0 a paginas-1
    uint16_t paginas = 1;   // resposta: total de páginas (o ecrã mostra p/n se > 1)
};

class MaquinaPedido {
public:
    // Tamanho de uma página da resposta, em caracteres de largura fixa (o ecrã é
    // que sabe). Sem configurar (0), a resposta tem sempre uma página.
    void configurarPaginas(size_t colunas, size_t linhas);

    // Botão principal. Sem ponte ligada não faz nada (regra 13); com um pedido
    // por terminar ou um reinício por responder mostra "Ocupado" (regra 3, 9.3.4).
    AcoesPedido carregar(bool ponte_ligada, uint32_t agora_ms);
    AcoesPedido largar(uint32_t agora_ms);

    // Botão secundário (secção 9.4). Toque curto: página seguinte da resposta
    // (circular); sem resposta no ecrã não faz nada. Devolve true se mudou de página.
    bool secundarioCurto(uint32_t agora_ms);
    // Pressão longa: conversa_reiniciar, se a ponte estiver ligada e não houver
    // pedido; com pedido, "Ocupado"; sem ponte, nada.
    AcoesPedido secundarioLongo(bool ponte_ligada, uint32_t agora_ms);

    // Bloco de `amostras` gravado na captura `captura`. A tarefa guarda os dados
    // no lugar proximoIndice() % PEDIDO_PENDENTES_MAX antes de chamar.
    AcoesPedido bloco(uint32_t captura, uint32_t amostras, uint32_t agora_ms);
    // A tarefa de áudio parou a captura (depois de PararCaptura) e já entregou
    // todos os blocos dela, incluindo o que estava a gravar ao largar.
    AcoesPedido capturaTerminada(uint32_t captura, uint32_t agora_ms);
    // A fila local de áudio encheu (regra 12).
    AcoesPedido filaCheia(uint32_t captura, uint32_t agora_ms);
    // Um envio à ponte falhou (regra 12): o pedido ou o reinício acabam.
    AcoesPedido envioFalhou(uint32_t agora_ms);
    // A ligação à ponte caiu (regra 11, RF-ERR-03).
    AcoesPedido ligacaoPerdida(uint32_t agora_ms);

    // Mensagens da ponte já interpretadas. Só contam as do pedido em curso e a
    // resposta ao reinício em curso; as outras ignoram-se.
    AcoesPedido mensagem(const MensagemPonte& m, uint32_t agora_ms);

    // Chamar periodicamente: tempos limite (130 s, 70 s, 5 s) e fim do "Ocupado".
    AcoesPedido avancar(uint32_t agora_ms);

    // O que o ecrã deve mostrar agora (com o "Ocupado" por cima, se estiver
    // ativo) e um contador que muda sempre que isso muda.
    void copiarEcra(EcraPedido& destino) const;
    const char* textoEcra() const { return ocupado_ ? "Ocupado" : ecra_.texto; }
    bool aPensarNoEcra() const { return !ocupado_ && ecra_.a_pensar; }
    bool respostaNoEcra() const { return !ocupado_ && ecra_.resposta; }
    uint16_t pagina() const { return ecra_.pagina; }
    uint16_t paginas() const { return ecra_.paginas; }
    uint32_t versaoEcra() const { return versao_ecra_; }

    // Índice que o próximo bloco desta captura vai ter.
    uint32_t proximoIndice() const { return blocos_; }
    uint32_t captura() const { return captura_; }
    int32_t pedido() const { return pedido_; }
    uint32_t amostras() const { return amostras_; }
    // A gravar: entre carregar e o fim da captura (antes ou depois de enviar o início).
    bool aGravar() const { return fase_ == Fase::PreBuffer || fase_ == Fase::AGravar; }
    // Depois de audio_fim, à espera da mensagem terminal (antes ou depois da transcricao).
    bool aEsperar() const { return fase_ == Fase::AEsperar || fase_ == Fase::APensar; }
    // Já chegou a transcricao; falta a resposta do opencode.
    bool aPensar() const { return fase_ == Fase::APensar; }
    // Já enviou audio_inicio e ainda não terminou: pedido() é o número dele.
    bool pedidoAtivo() const { return fase_ == Fase::AGravar || aEsperar(); }
    bool livre() const { return fase_ == Fase::Livre; }
    // Enviou conversa_reiniciar e ainda não teve resposta.
    bool reinicioPendente() const { return reinicio_pendente_; }
    bool ocupadoNoEcra() const { return ocupado_; }

    // Para os testes: o último `pedido` usado (o próximo é este + 1, ou 1).
    void definirUltimoPedido(int32_t pedido) { pedido_ = pedido; }

private:
    enum class Fase : uint8_t { Livre, PreBuffer, AGravar, AEsperar, APensar };

    void mudou() { ++versao_ecra_; }
    void mostrar(const char* texto, bool a_pensar = false);
    void mostrarResposta(const char* utf8);
    void mostrarSegundos();
    void mostrarOcupado(uint32_t agora_ms);
    void acabarReinicio(const char* texto);
    // Termina o pedido: para a captura se ainda corre, envia audio_cancelar se
    // `cancelar` e mostra `texto` (nullptr: o ecrã fica como está).
    AcoesPedido terminar(const char* texto, bool cancelar);
    void enviarAte(AcoesPedido& acoes, uint32_t indice, uint32_t amostras);

    Fase fase_ = Fase::Livre;
    bool captura_ativa_ = false;  // pedimos IniciarCaptura e ainda não PararCaptura
    uint32_t captura_ = 0;
    uint32_t blocos_ = 0;
    uint32_t amostras_ = 0;
    uint32_t pendentes_[PEDIDO_PENDENTES_MAX] = {};  // amostras de cada bloco do pré-buffer
    int32_t pedido_ = 0;  // o último usado; 0 antes do primeiro
    uint32_t inicio_espera_ms_ = 0;  // audio_fim (AEsperar) ou transcricao (APensar)

    bool reinicio_pendente_ = false;
    int32_t reinicio_id_ = 0;  // o último usado
    uint32_t inicio_reinicio_ms_ = 0;

    bool ocupado_ = false;
    uint32_t inicio_ocupado_ms_ = 0;

    size_t colunas_ = 0;
    size_t linhas_ = 0;

    uint32_t versao_ecra_ = 0;
    EcraPedido ecra_;
    EcraPedido anterior_;  // para voltar depois de um toque curto no principal
};

// Texto do ecrã para um código de erro de um pedido (secções 8.4 e 9.4).
const char* textoErroPedido(const char* codigo);

}  // namespace logica
