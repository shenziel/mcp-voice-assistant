// Modelo das credenciais (RF-CFG-08). Copia para `include/secrets.h`, que o git
// ignora, e preenche lá. Nunca escrevas dados reais neste ficheiro.
#pragma once

#define WIFI_SSID "NOME_DA_REDE"
#define WIFI_PASSWORD "PALAVRA_PASSE"

// Ponte de voz (docs/PROTOCOLO.md, secção 1). Em cada arranque, estes valores
// são copiados para a NVS se forem diferentes (RF-CFG-02, RF-CFG-04).
// Endereço alternativo, usado se o mDNS (ponte.local) falhar: IP ou nome, até
// 63 caracteres. Fica "" (só mDNS) até escreveres aqui o IP da ponte no teu
// secrets.h, por exemplo o que `ip -4 addr` mostra no computador da ponte.
#define PONTE_HOST ""
#define PONTE_PORTA 8765
// Igual ao PONTE_TOKEN do .env da ponte (32 a 64 caracteres). O marcador abaixo
// tem menos de 32: se não o trocares, a placa não tenta ligar ("Ponte indisponivel").
// Gera-se com: openssl rand -hex 32
#define PONTE_TOKEN "COLA_AQUI_O_TOKEN_DA_PONTE"
