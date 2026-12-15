// Ecrã. Única tarefa que usa M5.Display (RF-DIS-12, RF-ERR-01, RF-ERR-02, RF-DIS-07).
#pragma once

#include "mensagens.h"

// `caixa_pedido` é uma fila de 1 TextoPedido, escrita com xQueueOverwrite: só
// interessa o texto mais recente. Quem a escreve envia depois
// MensagemEcra::dePedido() pela `fila_ecra`.
// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaEcra(QueueHandle_t fila_ecra, QueueHandle_t caixa_pedido);
