// Ligação WebSocket à ponte (docs/PROTOCOLO.md; RF-PON-01, RF-CFG-01, RF-CFG-02,
// RF-CFG-04, RF-ERR-02). Única tarefa que usa o cliente WebSocket e o mDNS.
#pragma once

#include "mensagens.h"

// `fila_ponte` recebe AvisoPonte das tarefas Wi-Fi e entrada.
// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaPonte(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte);
