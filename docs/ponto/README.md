# Módulo: Ponto Eletrônico

## Visão Geral

O módulo **Ponto Eletrônico** registra, armazena e calcula o saldo diário de horas dos colaboradores do Portal do Colaborador. Ele implementa as regras de negócio definidas em `CLAUDE.md` e respeita as diretrizes de `.claude/skills/architecture.md`.

---

## Modelos ORM (`app/models/ponto.py`)

### `TimeEntry` → `sistur_time_entries`

Registro individual de cada batida de ponto.

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `id` | Integer PK | ✓ | |
| `funcionario_id` | FK `sistur_funcionarios.id` | ✓ | Colaborador |
| `punch_time` | DateTime (UTC) | ✓ | Timestamp exato da batida |
| `shift_date` | Date | ✓ | Data do turno (pode diferir de `punch_time.date()` em viragens de meia-noite) |
| `punch_type` | Enum | ✓ | `clock_in`, `lunch_start`, `lunch_end`, `clock_out`, `extra` |
| `source` | Enum | ✓ | `employee`, `admin`, `KIOSK`, `QR` |
| `processing_status` | Enum | ✓ | `PENDENTE` → `PROCESSADO` após `processar_dia()` |
| `admin_change_reason` | Text | — | Obrigatório quando `source = admin` (Rule #3) |
| `changed_by_user_id` | Integer | — | ID do admin que editou |
| `criado_em` | DateTime | ✓ | Timestamp de criação |

### `TimeDay` → `sistur_time_days`

Agregado diário por colaborador. Recalculado por `PontoService.processar_dia()`.

| Campo | Tipo | Descrição |
|---|---|---|
| `id` | Integer PK | |
| `funcionario_id` | FK | |
| `shift_date` | Date | `UNIQUE` por `(funcionario_id, shift_date)` |
| `minutos_trabalhados` | Integer | Soma bruta dos pares de batidas |
| `saldo_calculado_minutos` | Integer | Após tolerância de 10 min (Rule #4) |
| `saldo_final_minutos` | Integer | Após deduções manuais de banco de horas |
| `needs_review` | Boolean | `True` quando batidas ímpares no dia (Rule #5) |
| `expected_minutes_snapshot` | Integer | Jornada esperada no dia (imutável) |
| `criado_em` / `atualizado_em` | DateTime | |

---

## Service (`app/services/ponto_service.py`)

Todos os métodos são **estáticos** e **sem imports do Flask** (arquitetura em camadas).

### Métodos de Cálculo Puro (sem banco)

#### `calculate_daily_balance(punch_list, expected_minutes, almoco_minutes=60) → dict`

Calcula o saldo diário a partir de uma lista ordenada de batidas.

- **Rule #5**: número ímpar de batidas → retorna `needs_review=True`, saldo congelado em `0`.
- **Rule #4**: aplica tolerância de 10 min via `_apply_tolerance()`.
- **Almoço excluído implicitamente pelos pares**: com 4 batidas CLT (entrada, saída-almoço, retorno-almoço, saída), o intervalo de almoço fica entre os pares (0,1) e (2,3) e **nunca** é somado. Não há subtração adicional de `almoco_minutes`.

> ⚠️ **Bug histórico (corrigido em 2026-02-26):** versões anteriores subtraíam `almoco_minutes` fixos após somarem os pares, causando duplo desconto. Ex: 11:25→11:34 + 12:56→14:02 = 75 min, mas o código retornava 15 min.

#### `_apply_tolerance(saldo_bruto, tolerance) → int`

- `saldo_bruto >= 0` → retorna sem alteração (horas extras não são penalizadas).
- `abs(saldo_bruto) <= tolerance` → retorna `0` (atraso perdoado).
- Atraso acima da tolerância → penaliza apenas o excesso.

### Métodos de Mutação (com banco + AuditService)

#### `registrar_batida(funcionario_id, punch_time, source, ator_id) → TimeEntry`

- Valida colaborador ativo.
- Rejeita batidas duplicadas em janela de 5 segundos (anti-duplicata do legado).
- Infere `punch_type` automaticamente pela sequência do dia.
- Cria `TimeEntry`, registra `AuditLog(action=create, module='ponto')`.
- Chama `processar_dia()` para atualizar `TimeDay`.

#### `processar_dia(funcionario_id, shift_date) → TimeDay`

- Busca todas as `TimeEntry` do dia ordenadas por `punch_time`.
- Chama `calculate_daily_balance()`.
- Faz **upsert** de `TimeDay` (cria se não existe, atualiza se já existe).
- Marca todas as entradas do dia como `PROCESSADO`.

#### `editar_batida_admin(time_entry_id, novo_horario, motivo, ator_id) → dict`

- `motivo` não vazio é obrigatório (Rule #3).
- Seta `source = admin`, `admin_change_reason`, `changed_by_user_id`.
- Registra `AuditLog(action=update)` com snapshots antes/depois (Rule #1).
- Chama `processar_dia()` para recalcular o dia afetado.

#### `deletar_batida_admin(time_entry_id, motivo, ator_id) → dict`

Mesmas exigências de `editar_batida_admin` (Rule #3), mas remove a `TimeEntry` e reprocessa o
dia — pode fazer o número de batidas ficar ímpar e disparar `needs_review`.

#### `recalcular_banco_global(funcionario_id, ator_id=None) → int`

Refaz o saldo acumulado do zero: soma `TimeDay.saldo_final_minutos` de **todos** os dias do
funcionário, subtrai `TimeBankDeduction.minutos_abatidos`, sobrescreve
`Funcionario.banco_horas_acumulado`. Usado para reparo de inconsistência — ver
`RHService.divergencias_banco_horas` em `docs/rh/README.md`. **Este é o motor real do banco de
horas**, não `BancoDeHorasService` (ver `docs/banco_horas/README.md`).

#### `registrar_abatimento_horas(funcionario_id, deduction_type, minutos, data_registro, observacao, ator_id, pagamento_valor=None) → TimeBankDeduction`

Registra pagamento/desconto manual de banco de horas: cria `TimeBankDeduction` e subtrai
`minutos` de `Funcionario.banco_horas_acumulado` diretamente (cache, não recalcula os dias).

---

## Regras de Negócio

| Rule | Descrição |
|---|---|
| **#3** | Edições administrativas exigem `admin_change_reason` não vazio |
| **#4** | Tolerância de 10 min: atrasos ≤ 10 min são perdoados; apenas o excesso é penalizado |
| **#5** | Número ímpar de batidas no dia → `needs_review = True`, saldo congelado |

---

## Regra #2 — Geofencing por GPS (não por IP)

`registrar_batida` recebe `current_lat`/`current_lng` opcionais (enviados pelo JS via
`navigator.geolocation`). `PontoService._esta_dentro_do_geofence(lat, lng)` compara contra
`sistur_authorized_locations` usando `_haversine_metros` — fórmula de grande círculo, não
bounding box. Fora do raio autorizado → `GeofenceViolationError` (subclasse de `ValueError`,
capturada separadamente na rota para mensagem específica).

**Bloqueio por IP é proibido** (CLAUDE.md Rule #2) — falsos positivos por VPN/rede móvel do
colaborador. Coordenadas ausentes (permissão negada no navegador) não bloqueiam o registro;
apenas pulam a checagem de geofence.

---

## Ajuste de Ponto (self-service) — `AjustePontoService`

`app/services/ajuste_ponto_service.py`. Fluxo para quando o colaborador esquece de bater ponto
ou bate no horário errado, sem depender de um admin editar `TimeEntry` diretamente.

| Método | Papel |
|---|---|
| `criar_solicitacao(funcionario_id, data_solicitada, horario_solicitado, tipo_ponto, motivo, time_entry_id=None)` | Cria `AjustePontoRequest`; `motivo` exige ≥10 caracteres; notifica via `AvisoService` todos com `ajuste_ponto.aprovar`. `time_entry_id=None` → pedido de inserção; presente → pedido de correção |
| `listar_pendentes()` | Fila de aprovação |
| `listar_por_funcionario(funcionario_id, limit=30)` | Histórico do colaborador |
| `contar_pendentes()` | Badge de contagem |
| `aprovar(ajuste_id, supervisor_id)` | Aplica o ajuste na `TimeEntry`/cria nova, reprocessa o dia |
| `rejeitar(ajuste_id, supervisor_id, motivo_rejeicao)` | Recusa com justificativa |

**Aprovação/rejeição são rotas do blueprint `avisos`**, não deste blueprint — ver
`docs/avisos/README.md` (`POST /avisos/ajuste/<id>/aprovar` e `/rejeitar`).

---

## Rotas (`app/blueprints/ponto/routes.py`)

| Método | URL | Permissão | Descrição |
|---|---|---|---|
| `GET` | `/ponto/` | `ponto.view` | Histórico mensal de batidas |
| `POST` | `/ponto/registrar` | `ponto.create` | Registrar nova batida (com geofence GPS) |
| `GET` | `/ponto/analise` | `ponto.view` | Análise detalhada: gráficos (Chart.js), tabela CLT expandida, cards de resumo |
| `POST` | `/ponto/solicitar-ajuste` | `ponto.view` | Abre uma solicitação de ajuste self-service (ver acima) |

Todas bloqueadas por `before_request` se `modulo.ponto` estiver desligado nas configurações
globais — exceto para `is_super_admin` (evita lockout).

### GET `/ponto/`

Query params opcionais: `mes` (1–12), `ano`. Padrão: mês e ano correntes.

Renderiza `ponto/index.html` com:
- `days` → lista de `TimeDay` do mês
- `entries_by_day` → dict `{date: [TimeEntry]}` agrupado por dia

### POST `/ponto/registrar`

Form fields: `punch_time` (ISO datetime, opcional — usa o servidor se ausente), `lat`/`lng`
(GPS, opcionais). `GeofenceViolationError` e `ValueError` viram flash de erro separadamente.

Redireciona para `/ponto/` com mensagem flash de sucesso ou erro.

### GET `/ponto/analise`

Query params: `mes`, `ano`. Monta séries para dois gráficos (horas trabalhadas/dia, saldo
acumulado no mês), tabela em layout CLT (entrada/saída-almoço/volta-almoço/saída por linha) e
cards agregados (dias OK, dias a revisar, maior crédito, maior débito).

### POST `/ponto/solicitar-ajuste`

Form fields: `data_solicitada` (YYYY-MM-DD), `horario_solicitado` (HH:MM), `tipo_ponto`,
`motivo`, `time_entry_id` (opcional). Delega toda validação de negócio para
`AjustePontoService.criar_solicitacao`.

---

## Templates

- `app/templates/ponto/index.html` — tabela mensal com navegação de mês, botão de bater ponto, badge de status (OK/Revisar), saldo colorido por sinal.
- `app/templates/ponto/analise.html` — gráficos Chart.js, tabela expandida, cards de resumo (ver `GET /ponto/analise`).

---

## Auditoria

Toda mutação registra exatamente **um** `AuditLog`:

| Operação | `action` | `previous_state` | `new_state` |
|---|---|---|---|
| Nova batida | `create` | `null` | `{funcionario_id, punch_time, punch_type, source}` |
| Edição admin | `update` | horário e source anteriores | horário e source novos + motivo |

---

## Testes

```bash
# Apenas o módulo
pytest tests/services/test_ponto_service.py tests/services/test_ajuste_ponto_service.py \
       tests/blueprints/test_ponto_routes.py -v

# Suíte completa
pytest --tb=short
```

`tests/services/test_ajuste_ponto_service.py` cobre `AjustePontoService` isoladamente
(criação, aprovação, rejeição, notificação de supervisores).

### Cobertura

| Classe de teste | Escopo |
|---|---|
| `TestApplyTolerance` | `_apply_tolerance` — 6 casos |
| `TestCalculateDailyBalance` | `calculate_daily_balance` — 9 casos |
| `TestRegistrarBatida` | mutação com DB — 5 casos |
| `TestProcessarDia` | agregação diária — 2 casos |
| `TestEditarBatidaAdmin` | edição admin — 4 casos |
| `TestHistoricoRoute` | GET /ponto/ — 3 casos |
| `TestRegistrarRoute` | POST /ponto/registrar — 3 casos |
