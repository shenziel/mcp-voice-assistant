# Registo de decisões

| Data | Decisão | Motivo |
| --- | --- | --- |
| 2026-12-04 | Fase 0: a ponte chama o whisper.cpp e o Piper como processos externos (binários `whisper-cli` e `piper`), atrás das interfaces `MotorSTT` e `MotorTTS`. | Não exige bindings Python nem compilação; troca de motor só por configuração (RF-PON-10). |
| 2026-12-04 | A configuração da ponte é um ficheiro TOML lido com `tomllib` (biblioteca padrão); segredos vêm de variáveis de ambiente ou `.env`. | Sem dependências extra; separa valores de segredos (RF-CFG-07, RF-CFG-08). |
| 2026-12-04 | Os testes automáticos usam motores e servidor opencode falsos; os testes com motores reais são saltados quando os binários ou o servidor não existem. | Permite testar sem whisper.cpp, Piper nem placa instalados. |
