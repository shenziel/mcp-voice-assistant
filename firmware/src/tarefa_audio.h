// Gravação do microfone (RF-DIS-01, RF-DIS-03). Única tarefa que usa M5.Mic
// depois do arranque: grava blocos de 100 ms a 16 kHz, mono, 16 bits, e põe-nos
// na fila de áudio (2 s, em PSRAM) para a tarefa da ponte.
#pragma once

#include "mensagens.h"

// Chamar no setup(), antes de criar as tarefas: arranca o microfone (I2S com
// DMA e codec ES8311 pelo I2C interno). Devolve false se falhar.
bool prepararMicrofone();

// `fila_blocos` recebe BlocoAudio; `fila_ponte` recebe o aviso de fila cheia.
// Devolve a fila de ordens da tarefa (EventoAudio), ou nullptr sem memória.
QueueHandle_t iniciarTarefaAudio(QueueHandle_t fila_blocos, QueueHandle_t fila_ponte);
