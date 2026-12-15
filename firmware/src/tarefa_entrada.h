// Botões e bateria. Única tarefa que chama M5.update() e M5.Power, isto é,
// única dona do barramento I2C interno (PMIC) depois do arranque.
#pragma once

#include "mensagens.h"

// Os gestos do botão principal (carregar e largar) vão para a tarefa da ponte,
// que decide se grava (RF-DIS-01, RF-DIS-02). Os do botão secundário só vão
// para o registo série: o toque curto fica livre até à Fase 4.
// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaEntrada(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte);
