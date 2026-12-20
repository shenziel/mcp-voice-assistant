// Botões e bateria. Única tarefa que chama M5.update() e M5.Power, isto é,
// única dona do barramento I2C interno (PMIC) depois do arranque.
#pragma once

#include "mensagens.h"

// Os gestos dos dois botões vão para a tarefa da ponte, que decide o que fazer:
// o principal grava (RF-DIS-01, RF-DIS-02); no secundário, o toque curto muda
// de página da resposta (RF-DIS-08) e a pressão longa de 2 s reinicia a conversa
// (RF-DIS-11). Também vão para o registo série.
// Devolve false se não houver memória para a tarefa.
bool iniciarTarefaEntrada(QueueHandle_t fila_ecra, QueueHandle_t fila_ponte);
