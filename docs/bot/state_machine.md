# Máquina de Estados do Bot — BotConversationState

> **Implementação:** `app/services/bot_conversation_state_service.py`
> `BotConversationStateService.summarize_workflow_state()`
> **Modelo:** `app/models/bot_conversation_state.py` — tabela `sistur_bot_conversation_states`

---

## 1. Visão geral

O Sistur mantém um `BotConversationState` por conversa do Chatwoot. Esse registro é a única
fonte de verdade que o n8n/Gemini consulta para saber o que fazer a seguir.

**O estado NÃO é uma coluna de enum no banco.** Ele é calculado a cada chamada de API a partir
de 4 flags booleanas e 3 campos JSON. O campo `current_step` é uma etiqueta textual persistida
para diagnóstico, mas o bot NUNCA deve tomar decisões com base nele — usa sempre `workflow_state`
retornado por `summarize_workflow_state()`.

---

## 2. Campos que controlam o estado

| Campo | Tipo | Papel na máquina |
|---|---|---|
| `completed_at` | DateTime \| null | Preenchido → estado terminal. Verificado PRIMEIRO. |
| `handoff_required` | bool | True → estado terminal para o bot (operador assume). |
| `last_reservation_id` | int \| null | ID da reserva criada nesta conversa. |
| `awaiting_payment_method` | bool | True → bot aguarda/processa pagamento. |
| `awaiting_confirmation` | bool | True → bot aguarda confirmação do cliente antes de criar reserva. |
| `draft_json` | JSON \| null | Rascunho em edição. Null = sem rascunho. |
| `last_quote_json` | JSON \| null | Última cotação retornada pelo Sistur. |

A prioridade de avaliação é exatamente a ordem das condições em `summarize_workflow_state()`.

---

## 3. Os estados e suas ações permitidas

### `completed` — TERMINAL
**Condição:** `state.completed_at IS NOT NULL`
**Ações:** nenhuma
**Instrução ao bot:** "Reserva concluída e paga. Não há mais ações pendentes nesta conversa."

Significa que o pagamento foi confirmado e o ciclo desta conversa encerrou.
O rascunho (`draft_json`) é preservado para histórico — não é apagado.

---

### `handoff_required` — TERMINAL PARA O BOT
**Condição:** `state.handoff_required == True`
**Ações:** `[handoff]`
**Instrução ao bot:** não responde ao cliente, aguarda operador humano.

Definido via `upsert_state` com `handoff_required: true`. Não é limpo automaticamente.

---

### `waiting_payment_method`
**Condição:** `last_reservation_id IS NOT NULL AND awaiting_payment_method == True`
**Ações:** `[ask_payment_method, generate_pix, generate_card_link]`

Estado central do fluxo de pagamento. A reserva já existe no banco;
o bot deve obter o método de pagamento e gerar o link/PIX.

**Transição de saída:** `marcar_concluido()` → `completed`.
Disparado automaticamente quando `payment_service._recalcular_saldo()` detecta PAID via webhook MP.

---

### `reservation_created`
**Condição:** `last_reservation_id IS NOT NULL AND awaiting_payment_method == False`
**Ações:** `[ask_payment_method]`

⚠️ **Estado praticamente inacessível no fluxo normal.**
`store_reservation_created()` sempre seta `awaiting_payment_method=True` antes de commitar,
então na prática a conversa vai direto para `waiting_payment_method`. Este estado só
apareceria se `awaiting_payment_method` fosse alterado manualmente para False depois da
criação — o que não ocorre por nenhum caminho de código atual.

---

### `quoted_waiting_create_data`
**Condição:** `awaiting_confirmation == True AND last_quote_json IS NOT NULL AND missing_for_create não vazio`
**Ações:** `[ask_missing_field, update_draft]`

A cotação foi feita mas ainda faltam campos obrigatórios para criar a reserva
(tipicamente `booking_name` ou `booking_name_confirmed`).

---

### `quoted_waiting_confirmation`
**Condição:** `awaiting_confirmation == True AND last_quote_json IS NOT NULL AND missing_for_create vazio`
**Ações:** `[ask_confirmation, create_reservation_from_draft, update_draft]`

Rascunho completo, cotação calculada. Bot aguarda confirmação explícita do cliente antes de criar.

---

### `ready_to_quote`
**Condição:** `draft_summary.ready_to_quote == True`
**Ações:** `[quote_draft, update_draft]`

Todos os campos necessários para cotação estão presentes e válidos.
Bot deve chamar `CotarRascunhoReserva` antes de responder preço.

---

### `collecting_reservation_data`
**Condição:** `draft_json IS NOT NULL AND NOT ready_to_quote`
**Ações:** `[update_draft, ask_missing_field]`

Rascunho existe mas incompleto. `next_required_field` e `next_question` indicam
exatamente o que perguntar.

---

### `message_received`
**Condição:** padrão (draft_json IS NULL)
**Ações:** `[answer, update_draft, search_reservations, handoff]`

Sem rascunho ativo. Bot responde livremente ou inicia coleta de dados.

---

## 4. Diagrama de transições

```
  CLIENTE ENVIA MENSAGEM
          │
          ▼
  [message_received]
          │
          │  upsert_draft() — bot atualiza campos do rascunho
          ▼
  [collecting_reservation_data]
          │
          │  todos os campos de cotação preenchidos
          ▼
  [ready_to_quote]
          │
          │  store_quote() — bot executa CotarRascunhoReserva
          ├──── faltam campos de criação ──────► [quoted_waiting_create_data]
          │                                               │
          ▼                                               │ upsert_draft()
  [quoted_waiting_confirmation] ◄─────────────────────────┘
          │
          │  store_reservation_created() — bot chama CriarReservaDoRascunho
          ▼
  [waiting_payment_method]
          │
          │  marcar_concluido() — webhook MP confirma pagamento
          ▼
  [completed]  ◄── TERMINAL

  Em qualquer estado:
    upsert_state(handoff_required=true) ──► [handoff_required]  ◄── TERMINAL (para o bot)

  Se o draft muda após cotação/reserva (cliente muda de ideia):
    upsert_draft() detecta mudança → zera last_reservation_id, awaiting_*, last_quote_json
    → volta para [collecting_reservation_data]
```

---

## 5. Métodos de transição

| Método | Quem chama | O que altera |
|---|---|---|
| `upsert_draft()` | Bot API `/draft/upsert` | `draft_json`; se draft mudou: zera `last_reservation_id`, `awaiting_confirmation`, `awaiting_payment_method`, `last_quote_json` |
| `store_quote()` | Bot API `/draft/quote` | `last_quote_json`, `awaiting_confirmation=True`, `awaiting_payment_method=False` |
| `store_reservation_created()` | Bot API `/draft/create-reservation` | `last_reservation_id`, `awaiting_payment_method=True`, `awaiting_confirmation=False` |
| `marcar_concluido(reserva_id)` | `payment_service._recalcular_saldo()` (webhook MP) | `completed_at`, `completion_reason`, `awaiting_payment_method=False`, `current_step="completed"` |
| `upsert_state()` | Bot API `/conversations/upsert-state` | `handoff_required`, `current_step` e outros campos brutos |
| `clear_draft()` / `clear_draft_admin()` | Admin panel | Zera `draft_json`, `last_quote_json`, `awaiting_*` |

---

## 6. Fluxo de conclusão automática (pagamento MP)

```
WhatsApp → Chatwoot → n8n → bot cria reserva → Sistur retorna reserva.id
                                                          │
                                           store_reservation_created(reserva.id)
                                           awaiting_payment_method = True
                                                          │
Bot envia link de pagamento ao cliente
                                                          │
Cliente paga → Mercado Pago → webhook POST /api/mp/webhook
                                                          │
                                         payment_service.processar_webhook()
                                                          │
                                         _recalcular_saldo(reserva)
                                         detecta status == PAID
                                                          │
                                  BotConversationStateService.marcar_concluido(reserva.id)
                                                          │
                             busca state por last_reservation_id = reserva.id
                             (fallback: busca por group_id se ARCHIVED_VERSION)
                                                          │
                                         completed_at = now()
                                         awaiting_payment_method = False
                                         last_reservation_id = reserva.id (atualizado)
                                                          │
                                     summarize_workflow_state() → "completed"
                                     allowed_actions = []
                                     Bot não responde mais
```

### Fallback do group_id

Quando o operador edita uma reserva após o bot criá-la, o Sistur gera uma nova versão
(v2, v3...) e arquiva a original como `ARCHIVED_VERSION`. O `last_reservation_id` continua
apontando para a v1 arquivada.

`marcar_concluido(reserva_id)` resolve isso:
1. Tenta encontrar o state por `last_reservation_id = reserva_id` (caminho normal)
2. Se não encontrar: carrega a reserva, obtém seu `group_id`, lista todos os IDs irmãos,
   busca o state que aponta para qualquer um deles
3. Ao marcar concluído, atualiza `last_reservation_id` para o ID da versão paga

---

## 7. Análise crítica — limitações conhecidas

### 7.1 `reservation_created` é saída defensiva

`store_reservation_created()` sempre seta `awaiting_payment_method=True`, então a
condição `has_reservation AND NOT awaiting_payment_method` que gera `reservation_created`
nunca é satisfeita no fluxo normal. O estado existe no código como fallback defensivo
para dados inconsistentes, mas não deve aparecer em conversas criadas pelo bot.

**Risco:** nenhum funcional. O diagnóstico agora usa `current_step="waiting_payment_method"`
após criar a reserva, alinhado ao `workflow_state` normal.

---

### 7.2 Dualidade `current_step` vs `workflow_state`

Há dois campos que tentam representar o estado:

| Campo | Persistido? | Fonte de verdade? | Usado pelo bot? |
|---|---|---|---|
| `current_step` | ✅ salvo no DB | ❌ não | ❌ não |
| `workflow_state` | ❌ calculado na hora | ✅ sim | ✅ sim |

`current_step` pode divergir de `workflow_state` se for usado como etiqueta livre por
ferramentas externas. O webhook inicial do n8n não deve rebaixar uma conversa ativa
para `message_received`; o serviço preserva o `current_step` existente nesses casos.
Após `store_reservation_created()`, `current_step` passa a ser `"waiting_payment_method"`,
alinhado ao `workflow_state` calculado no fluxo normal.

**Risco:** baixo funcionalmente (bot usa `workflow_state`), médio para diagnóstico se
integrações externas gravarem etiquetas manuais.

---

### 7.3 Sem timeout em `waiting_payment_method`

Uma conversa em `waiting_payment_method` fica nesse estado indefinidamente se o webhook
do MP não disparar (falha de rede, IP não-autorizado no Mercado Pago, etc.). O cleanup
automático de rascunhos ignora essas conversas por padrão (`keep_payment_pending=True`).

**Consequência real:** 15 conversas acumuladas em produção antes da criação do botão
"Verificar Pagamentos" (2026-06-05).

**Mitigação atual:** botão "Verificar Pagamentos" em `/admin/configuracoes/bot#rascunhos`
percorre os estados pendentes, consulta o MP e chama `marcar_concluido()` manualmente.

**Mitigação implementada em 2026-06-08:** o APScheduler executa
`bot_verificar_pagamentos_pendentes` a cada 1h. O job chama
`BotConversationStateService.verify_pending_payments(min_age_hours=2)` para reconciliar
conversas antigas em `waiting_payment_method` sem depender do operador.

---

### 7.4 `upsert_draft` silenciosamente desfaz a reserva

Se o bot chamar `upsert_draft()` depois que a reserva já foi criada, e o conteúdo do
draft for diferente do salvo, o serviço zera `last_reservation_id`, `awaiting_payment_method`
e `last_quote_json`. A reserva continua existindo no banco de reservas, mas a conversa
"esquece" que ela existe — o bot acha que ainda está coletando dados.

**Gatilho provável:** Gemini extrai novos dados da mensagem e chama `AtualizarRascunho`
sem perceber que a reserva já foi criada.

**Mitigação implementada em 2026-06-08:** `upsert_draft()` agora bloqueia alterações
quando `last_reservation_id` ou `awaiting_payment_method` estão preenchidos, a menos
que a chamada envie `force_after_reservation=true`. Sem esse override, o vínculo da
reserva e o estado de pagamento são preservados.

**Risco residual:** o override deve ser reservado para operação/admin auditada; se usado
por automação comum, volta a existir risco de esquecer a reserva.

---

### 7.5 Combinações de flags inválidas são possíveis

Não há validação das combinações. As situações inconsistentes possíveis:

| Flags | Estado calculado | Problema |
|---|---|---|
| `awaiting_confirmation=True` + `last_reservation_id=5` | `waiting_payment_method` | `awaiting_confirmation` é ignorado silenciosamente |
| `handoff_required=True` + `completed_at IS NOT NULL` | `completed` | `handoff_required` ignorado |
| `awaiting_payment_method=True` + `last_reservation_id=NULL` | `message_received` ou `collecting_*` | flag sem efeito |

**Mitigação parcial implementada em 2026-06-08:** `upsert_state()` aplica invariants
antes do commit:
- se `last_reservation_id` está vazio, `awaiting_payment_method` é normalizado para False;
- se `last_reservation_id` está preenchido, `awaiting_confirmation` é normalizado para False.

Ainda é possível haver combinações semanticamente confusas que não quebram o fluxo
funcional, como `handoff_required=True` junto de `completed_at`, porque `completed`
continua tendo precedência.

### 7.6 Ferramentas legadas do n8n contornavam a máquina

O workflow PROD `qstYJlpRJuh5X6ID` tinha ferramentas antigas `Cotar Reserva` e
`Criar Reserva` conectadas ao AI Agent. Elas chamavam os endpoints diretos de reserva,
sem passar por `store_quote()` / `store_reservation_created()`.

**Risco:** reserva criada sem `last_reservation_id` no estado da conversa; pagamento e
conclusão automática poderiam ficar sem vínculo.

**Mitigação implementada em 2026-06-08:** as conexões `ai_tool` das ferramentas legadas
foram removidas do workflow PROD. O prompt operacional agora instrui o fluxo estruturado:
`AtualizarRascunhoReserva → CotarRascunhoReserva → CriarReservaDoRascunho → pagamento`.

### 7.7 Pagamento sem vínculo de conversa

`GerarPix` e `GerarLinkCartao` aceitavam apenas `reserva_id`. Se o agente usasse ID
errado, a API geraria pagamento para uma reserva que não era a reserva aguardada pela
conversa.

**Mitigação implementada em 2026-06-08:** os endpoints de pagamento aceitam
`conversation_id` e `provider`. Quando esses campos são enviados, a API exige que a
conversa esteja em `waiting_payment_method` e que a reserva pertença ao
`last_reservation_id` da conversa (incluindo versões irmãs por `group_id`). O workflow
PROD agora envia `conversation_id` nas ferramentas de PIX/cartão.

### 7.8 Handoff dependia só do Chatwoot

A ferramenta `EscalarParaHumano` atribuía time/agente no Chatwoot, mas não persistia
`handoff_required=true` no Sistur.

**Risco:** se a atribuição falhasse ou a conversa fosse reinjetada sem assignee/team, a
máquina de estados não teria uma trava própria.

**Mitigação implementada em 2026-06-08:** `EscalarParaHumano` agora chama
`/api/v1/bot/conversations/upsert-state` com `handoff_required=true` e
`current_step="handoff_required"`.

---

### 7.9 `summarize_draft` faz queries a cada chamada

`summarize_workflow_state()` → `summarize_draft()` → `_merge_entry_counts_as_tickets()`
→ queries em `ReservaCategory`, `ReservaItem` para resolver os tickets de entrada.
Isso ocorre em toda chamada de contexto do n8n (que chama `/api/v1/bot/context` por mensagem).

**Impacto atual:** baixo (volume pequeno). Em escala, cache de categoria/item por
`(source_name, category_name)` com TTL de sessão reduziria a carga.

---

## 8. Tabela de decisão completa

| `completed_at` | `handoff_required` | `last_reservation_id` | `awaiting_payment_method` | `awaiting_confirmation` | `has_quote` | `ready_to_quote` | `has_draft` | → `workflow_state` |
|---|---|---|---|---|---|---|---|---|
| ✅ | qualquer | qualquer | qualquer | qualquer | qualquer | qualquer | qualquer | `completed` |
| null | ✅ | qualquer | qualquer | qualquer | qualquer | qualquer | qualquer | `handoff_required` |
| null | ❌ | ✅ | ✅ | qualquer | qualquer | qualquer | qualquer | `waiting_payment_method` |
| null | ❌ | ✅ | ❌ | qualquer | qualquer | qualquer | qualquer | `reservation_created` ⚠️ inacessível |
| null | ❌ | null | qualquer | ✅ | ✅ | qualquer | qualquer | `quoted_waiting_create_data` ou `quoted_waiting_confirmation` |
| null | ❌ | null | qualquer | ❌ | qualquer | ✅ | qualquer | `ready_to_quote` |
| null | ❌ | null | qualquer | ❌ | qualquer | ❌ | ✅ | `collecting_reservation_data` |
| null | ❌ | null | qualquer | ❌ | qualquer | ❌ | ❌ | `message_received` |

---

## 9. Recuperação operacional

### Pagamento confirmado mas estado não concluído
**Causa:** webhook MP não disparou, ou `marcar_concluido` falhou (ex: antes do deploy da feature).
**Solução:** botão "Verificar Pagamentos" em `/admin/configuracoes/bot#rascunhos`.
Chama `POST /admin/configuracoes/bot/rascunhos/verificar-pagamentos`.

### Conversa presa em estado incorreto
**Causa:** flags inconsistentes, bot chamou `upsert_draft` depois de criar a reserva.
**Solução:** painel admin em `/admin/configuracoes/bot#rascunhos` → "Limpar rascunho"
para a conversa específica. O operador assume a conversa no Chatwoot.

### Reserva arquivada (ARCHIVED_VERSION) não encontrada pelo bot
**Causa:** operador editou a reserva, criando nova versão; `last_reservation_id` aponta para v1.
**Solução:** `marcar_concluido` faz fallback por `group_id` desde 2026-06-05.
Para conversas anteriores, o botão "Verificar Pagamentos" cobre o caso.

---

## 10. Referências

| Arquivo | Conteúdo |
|---|---|
| `app/models/bot_conversation_state.py` | Definição do modelo e campos |
| `app/services/bot_conversation_state_service.py` | Toda a lógica da máquina de estados |
| `app/services/payment_service.py` | Hook `_recalcular_saldo` → `marcar_concluido` |
| `app/blueprints/bot_api/routes.py` | Endpoints consumidos pelo n8n |
| `app/blueprints/configuracoes/routes.py` | Rota `bot_rascunhos_verificar_pagamentos` |
| `docs/bot/README.md` | API do bot (context, items, availability, create) |
| `docs/bot_api/README.md` | Endpoints internos usados pelo n8n |
| `docs/api_catalog.md` | Catálogo completo de endpoints |
