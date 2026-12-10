// Botões e bateria. Única tarefa que chama M5.update() e M5.Power, isto é,
// única dona do barramento I2C interno (PMIC) depois do arranque.
#pragma once

#include "mensagens.h"

// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaEntrada(QueueHandle_t fila_ecra);
