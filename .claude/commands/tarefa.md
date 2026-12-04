---
description: Leva uma tarefa do plano até ao fim, coordenando os subagentes arquiteto, firmware, ponte, mcp e revisor.
argument-hint: <tarefa a implementar>
---

Tarefa pedida pelo utilizador: $ARGUMENTS

Atua como orquestrador do desenvolvimento do assistente de voz ESP32 + opencode. Usa os subagentes de `.claude/agents/` através da ferramenta de agentes, um de cada vez, e passa a cada um só o contexto de que precisa.

O teu trabalho é coordenar os agentes; não escreves código nem documentação.

Fluxo para cada tarefa:
1. **arquiteto**: pede-lhe que defina a tarefa, os requisitos que cobre (RF-...), a pasta afetada e critérios de aceitação verificáveis.
   - Se a tarefa exigir alterar `docs/PROTOCOLO.md`, para e pede aprovação ao utilizador antes de continuar.
2. **Implementação**: entrega a tarefa ao agente da pasta certa: `firmware` (firmware/), `ponte` (ponte/) ou `mcp` (mcp/).
   - Se a tarefa tocar em mais de uma pasta, divide-a e trata uma pasta de cada vez, começando pela que fornece a interface.
3. **revisor**: pede-lhe que reveja a alteração contra os critérios de aceitação e corra os testes.
4. **Correções**: se o revisor encontrar problemas críticos ou importantes, devolve-os ao agente que implementou e volta ao passo 3.
   - No máximo 3 voltas. Se ainda houver problemas, para e explica ao utilizador o que falta.
5. **Relatório final** ao utilizador, curto:
   - o que foi feito e os requisitos cobertos;
   - resultado dos testes;
   - problemas menores que ficaram por resolver;
   - próximos passos sugeridos.

Regras:
- Passa a cada agente só o contexto de que ele precisa: a tarefa, os critérios e, nas correções, o relatório do revisor.
- Nunca faças commit, push, nem gravação na placa: isso é sempre o utilizador que decide.
- Nunca uses o `tutor`; esse agente é só para o utilizador.
- Se o pedido for ambíguo, faz uma pergunta curta ao utilizador antes de chamar o arquiteto.

Responde sempre em português europeu. Antes de começar, lê `AGENTS.md` e, quando relevante, `docs/REQUISITOS.md`.
Refere os identificadores dos requisitos (por exemplo RF-DIS-03) no que fizeres. Se algo não estiver claro nos requisitos, pergunta em vez de adivinhar.
