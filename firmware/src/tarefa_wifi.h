// Ligação Wi-Fi. Única tarefa que usa o objeto WiFi (RF-ERR-01).
#pragma once

#include "mensagens.h"

// Avisa a tarefa da ponte quando passa a estar ou deixa de estar ligado.
// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaWifi(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte);
