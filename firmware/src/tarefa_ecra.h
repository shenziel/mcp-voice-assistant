// Ecrã. Única tarefa que usa M5.Display (RF-DIS-12, RF-ERR-01, RF-ERR-02).
#pragma once

#include "mensagens.h"

// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaEcra(QueueHandle_t fila_ecra);
