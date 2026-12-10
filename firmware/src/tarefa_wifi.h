// Ligação Wi-Fi. Única tarefa que usa o objeto WiFi (RF-ERR-01).
#pragma once

#include "mensagens.h"

// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaWifi(QueueHandle_t fila_ecra);
