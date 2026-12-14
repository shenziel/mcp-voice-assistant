// Configuração da ponte na NVS, namespace `ponte` (docs/PROTOCOLO.md, secção 1;
// RF-CFG-02, RF-CFG-04, RF-CFG-08).
#pragma once

#include <cstdint>

#include <maquina_ponte.h>
#include <protocolo.h>

constexpr uint16_t PORTA_PONTE_POR_OMISSAO = 8765;

struct ConfigPonte {
    char host[logica::TAMANHO_ENDERECO];  // "" se não houver
    uint16_t porta;
    char token[logica::TOKEN_MAX_CARACTERES + 1];  // nunca vai para o registo
};

// Copia para a NVS os valores de secrets.h que forem diferentes e devolve o
// que ficou na NVS. Chamar uma vez, no arranque da tarefa da ponte.
ConfigPonte carregarConfigPonte();
