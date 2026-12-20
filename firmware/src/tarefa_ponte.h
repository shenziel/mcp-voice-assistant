// Ligação WebSocket à ponte, pedidos de áudio, resposta e conversa
// (docs/PROTOCOLO.md v3; RF-PON-01, RF-CFG-01, RF-CFG-02, RF-CFG-04, RF-ERR-02,
// RF-DIS-01 a RF-DIS-05, RF-DIS-07, RF-DIS-08, RF-DIS-11, RF-ERR-03, RF-ERR-04,
// RF-ERR-08). Única tarefa que usa o cliente WebSocket e o mDNS.
#pragma once

#include "mensagens.h"

struct FilasPonte {
    QueueHandle_t ecra;          // MensagemEcra para a tarefa do ecrã
    QueueHandle_t caixa_pedido;  // TextoPedido (1 lugar, xQueueOverwrite)
    QueueHandle_t ponte;         // AvisoPonte das tarefas Wi-Fi, entrada e áudio
    QueueHandle_t blocos;        // BlocoAudio da tarefa de áudio
    QueueHandle_t audio;         // EventoAudio para a tarefa de áudio
};

// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaPonte(const FilasPonte& filas);
