# Bot API — Documentação Completa

## Visão Geral

A **Bot API** é um conjunto de endpoints HTTP exclusivo para AI Bots (OpenAI/GPT via n8n),
agentes externos e integrações automatizadas. Todos os endpoints ficam sob o prefixo
`/api/v1/bot/` e exigem autenticação via header `X-Bot-Api-Key`.

**Blueprint:** `app/blueprints/bot_api/routes.py`  
**Registro:** `/api/v1/bot` (vide `app/__init__.py`)  
**Autenticação:** Header `X-Bot-Api-Key: <BOT_API_KEY>` (variável de ambiente)

---

## Autenticação

Todos os endpoints desta API exigem o header:

```
X-Bot-Api-Key: <valor_de_BOT_API_KEY>
```

| Condição | HTTP Status | Resposta |
|---|---|---|
| Header ausente ou incorreto | `401` | `{"status": "error", "message": "Não autorizado."}` |
| `BOT_API_KEY` não configurada no servidor | `503` | `{"status": "error", "message": "Serviço não configurado."}` |

---

## Endpoints de Sistema / Pipeline

### `GET /api/v1/bot/status`

Retorna o estado operacional do bot em uma chamada mínima, sem contexto completo.

Usado pelo n8n no início do pipeline para decidir se deve prosseguir antes de qualquer
chamada cara (OpenAI, Redis, Sistur context).

**Query:** informar `inbox_id` ou `source_id`.

**Resposta (200):**
```json
{"bot_ativo": true, "source_id": 1}
```

---

### `GET /api/v1/bot/now`

Retorna data e hora atual de Brasília (GMT-3) pronta para injeção no system prompt.

Chamado pelo n8n antes do agente IA. O campo `system_prompt_line` deve ser inserido
como primeira linha do system prompt do agente para garantir que o GPT use a data
real e não a data do treinamento.

**Resposta (200):**
```json
{
  "date": "2026-05-18",
  "time": "11:30",
  "weekday": "segunda-feira",
  "iso": "2026-05-18T11:30:00",
  "system_prompt_line": "[SISTEMA] Data e hora atual: segunda-feira, 18 de maio de 2026, 11:30 (fuso de Brasília, GMT-3). Use esta data como referência absoluta para qualquer cálculo de datas. NUNCA use sua memória de treinamento para inferir a data de hoje."
}
```

---

### `GET /api/v1/bot/categories`

Retorna a lista de slugs de categorias de bot ativas no Sistur.

Consumido pelo n8n para eliminar o array hardcoded de categorias válidas. O n8n
armazena o resultado no Redis (`sistur:bot:valid_categories`) e o lê a cada mensagem
para validar a categoria classificada pelo LLM. A lista é isolada por local.

**Query:** informar `inbox_id` ou `source_id`. Sem filtro, o endpoint mantém o
comportamento legado e retorna a união dos slugs.

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "categories": ["geral", "gastronomia", "reserva", "vinhedo"],
    "count": 4,
    "source_id": 1
  }
}
```

**Erros:**

| Status | Situação |
|---|---|
| `500` | Erro interno |

---

### `GET /api/v1/bot/agent-routing`

Retorna a tabela de roteamento de agentes/times configurada no Bot Intelligence.

Consumido pelo n8n antes de escalar uma conversa para um operador humano. Cada regra
mapeia um tipo de intenção para um agente ou time do Chatwoot com palavras-chave que
ajudam o AI Agent a identificar o tipo correto.

**Query obrigatória:** informar `inbox_id` ou `source_id`.

**Resposta (200):**
```json
{
  "status": "success",
  "source_id": 1,
  "data": [
    {
      "tipo": "financeiro",
      "label": "Financeiro / Pagamentos",
      "agente_id": 5,
      "agente_nome": "Jordan",
      "team_id": null,
      "team_nome": "",
      "keywords": ["pix", "pagamento", "boleto"]
    },
    {
      "tipo": "reservas",
      "label": "Reservas / Atendimento",
      "agente_id": null,
      "agente_nome": "",
      "team_id": 3,
      "team_nome": "Time de Reservas",
      "keywords": ["reserva", "cancelamento"]
    }
  ]
}
```

Retorna lista vazia (`data: []`) se nenhuma regra estiver configurada.

---

## Endpoints de Leitura (Read)

### `GET /api/v1/bot/context`

Retorna contexto completo (estático + tempo real) para o AI Bot baseado em categoria.

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `category` | string | ✅ | Slug da categoria (ex: `reserva`, `gastronomia`, `geral`) |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "category": "reserva",
    "bot_identity": {
      "name": "Sistur Bot",
      "tone": "amigável e profissional"
    },
    "rules": "Texto livre de regras de negócio configuradas pelo operador.",
    "live_info": {
      "sources": [],
      "categories": [],
      "items": []
    }
  }
}
```

**Erros:**

| Status | Situação |
|---|---|
| `400` | Parâmetro `category` ausente |
| `404` | Categoria não configurada no painel Bot Intelligence |
| `500` | Erro interno |

---

### `GET /api/v1/bot/items`

Retorna catálogo leve de itens de reserva para Function Calling da OpenAI (GPT).

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `source_id` | int | ❌ | Filtra por venue. Omitir = todos os venues ativos. |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "sources": [
      {"id": 1, "name": "Cachoeira", "categories": [{"id": 2, "name": "Day Use"}]}
    ],
    "items": [
      {
        "id": 3,
        "name": "Day Use Inteira",
        "category": "Day Use",
        "source": "Cachoeira",
        "source_id": 1,
        "category_id": 2,
        "group_id": 8,
        "group_name": "Churrasqueiras pequenas (A)",
        "group_path": "Churrasqueiras > ÁREA A > Churrasqueiras pequenas (A)",
        "uses_physical_resource": true,
        "base_price": 120.0,
        "price_weekday": 100.0,
        "price_weekend": 120.0,
        "price_holiday": 150.0,
        "billing_type": "FIXED",
        "requires_deposit": false
      }
    ]
  }
}
```

**Erros:**

| Status | Situação |
|---|---|
| `400` | `source_id` não é inteiro válido |
| `500` | Erro interno |

---

### `GET /api/v1/bot/resources/availability`

Retorna os recursos físicos disponíveis no mesmo agrupamento (`group_id`) de um
item comercial. Este endpoint formaliza a regra interna de reservas: quando
`ReservaItem.group_id == ReservaResource.group_id`, o item/tarifa pode ser
vinculado a qualquer recurso físico disponível daquele agrupamento.

Uso principal: churrasqueiras. O bot consulta o item “Churrasqueira Pequena (A)”,
envia o `item_id` e a data, e recebe recursos como “Churrasqueira A2” e
“Churrasqueira A3” com seus respectivos `resource_id`.

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `item_id` | int | ✅ | ID do item comercial (`ReservaItem.id`) |
| `check_in_date` | string | ✅ | Data de início em `YYYY-MM-DD` |
| `check_out_date` | string | ❌ | Data final em `YYYY-MM-DD`; se ausente, usa `check_in + 1 dia` |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "item": {
      "id": 10,
      "name": "Churrasqueira Pequena (A)",
      "category_name": "Day Use",
      "source_name": "Cachoeira",
      "group_id": 8,
      "group_name": "Churrasqueiras pequenas (A)",
      "group_path": "Churrasqueiras > ÁREA A > Churrasqueiras pequenas (A)",
      "uses_physical_resource": true
    },
    "check_in_date": "2026-06-10",
    "check_out_date": "2026-06-11",
    "resources": [
      {
        "resource_id": 21,
        "name": "Churrasqueira A2",
        "stock_quantity": 1,
        "consumed": 0,
        "available": 1,
        "is_available": true,
        "group_id": 8,
        "group_name": "Churrasqueiras pequenas (A)",
        "group_path": "Churrasqueiras > ÁREA A > Churrasqueiras pequenas (A)"
      }
    ],
    "available_count": 1
  }
}
```

**Regra para criação:**

- Se o bot salvar `items[].resource_id` no rascunho, o Sistur vincula exatamente
  esse recurso físico.
- Se `resource_id` for omitido e o item tiver `group_id`, o Sistur autoaloca um
  recurso disponível do mesmo agrupamento no momento de criar a reserva.

---

### `POST /api/v1/bot/conversations/draft/upsert`

Cria ou atualiza o rascunho estruturado de reserva da conversa.

Para o nome da reserva, o Sistur separa o contato do WhatsApp do responsável pela
reserva. `customer_name` pode guardar o nome/nickname do contato, mas não é mais a
fonte de verdade para criar a reserva. Após cotar e antes de criar, pergunte
explicitamente: "Poderia me fornecer o nome completo de quem será o responsável pela
reserva?". Envie esse nome em `booking_name` com nome e sobrenome e marque
`booking_name_confirmed: true`. `reservation_name` também é aceito como alias de
`booking_name`.

Para entradas, o Sistur é a autoridade de validação:

- `people_count` representa a quantidade total de pessoas.
- `entry_counts.full` representa entradas inteiras e não exige idade explícita.
- `entry_counts.half` representa meia-entrada e exige idade em `entry_age_details.half`.
- `entry_counts.exempt` representa isentos e exige idade em `entry_age_details.exempt`.
- `entry_counts_confirmed` deve ser `true` somente depois que o cliente confirmar a
  distribuição de inteiras, meias e isentos.
- O Sistur bloqueia cotação/criação se a idade não justificar a categoria declarada
  ou se `full + half + exempt` não bater com `people_count`.

Exemplo de rascunho válido para cotação:

```json
{
  "conversation_id": "730",
  "draft_patch": {
    "source_name": "Cachoeira",
    "category_name": "Day use",
    "customer_name": "Maria Souza",
    "customer_name_source": "whatsapp_nickname",
    "booking_name": "Ana Pereira",
    "booking_name_confirmed": true,
    "check_in_date": "2026-06-04",
    "people_count": 5,
    "entry_counts": {"full": 3, "exempt": 2},
    "entry_age_details": {"exempt": [4, 5]},
    "entry_counts_confirmed": true,
    "children_checked": true,
    "children_count": 2,
    "children_ages": [4, 5]
  }
}
```

Enquanto a confirmação não existir, `draft_summary.ready_to_quote` permanece `false`
e `draft_summary.entry_confirmation.confirmation_text` traz o texto-base para o bot
confirmar com o cliente.

---

### `GET /api/v1/bot/availability`

Verifica disponibilidade e calcula preço real para um item em uma data específica.

Usa `ReservaPricingService.calculate()` com tiered pricing completo:
feriado → fim de semana → dia útil. Retorna `available: true` sempre (a
indisponibilidade de recursos físicos é verificada apenas ao criar a reserva).

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `item_id` | int | ✅ | ID do `ReservaItem` |
| `date` | string (YYYY-MM-DD) | ✅ | Data de check-in |
| `checkout` | string (YYYY-MM-DD) | ❌ | Data de checkout. Default: `date + 1 dia` |
| `qty` | int | ❌ | Quantidade. Default: `1` |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "available": true,
    "item_id": 3,
    "item_name": "Day Use Inteira",
    "source": "Cachoeira",
    "category": "Day Use",
    "check_in": "2026-06-14",
    "check_out": "2026-06-15",
    "qty": 2,
    "price_on_date": 240.00,
    "unit_price": 120.00,
    "billing_type": "FIXED",
    "day_type": "weekend",
    "pricing_detail": {
      "subtotal": 240.00,
      "discount_amount": 0.0,
      "discount_details": {},
      "service_fee": 0.0,
      "total": 240.00
    }
  }
}
```

**Valores possíveis de `day_type`:**

| Valor | Condição |
|---|---|
| `holiday` | `check_in` é feriado cadastrado em `GlobalEvent` com `afeta_precificacao=True` |
| `weekend` | `check_in` cai em sábado (5) ou domingo (6) |
| `weekday` | `check_in` cai em segunda a sexta |

**Erros:**

| Status | Situação |
|---|---|
| `400` | `item_id` ou `date` ausentes; datas inválidas; `checkout` < `date` |
| `404` | `item_id` não encontrado ou deletado |
| `500` | Erro interno |

---

### `GET /api/v1/bot/locations`

Retorna lista leve de todos os venues (`ReservaSource`) ativos.

**Resposta (200):**
```json
{
  "status": "success",
  "data": [
    {
      "id": 1,
      "name": "Cachoeira",
      "display_name": "Parque Cachoeira",
      "slug": "Cachoeira"
    }
  ]
}
```

---

### `GET /api/v1/bot/slugs`

Retorna dicionário completo de slugs internos de itens de reserva.

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `source_id` | int | ❌ | Filtra por venue. Omitir = todos. |

**Resposta (200):**
```json
{
  "status": "success",
  "data": [
    {
      "slug": "day-use-inteira",
      "name": "Day Use Inteira",
      "category": "Day Use",
      "source": "Cachoeira",
      "source_id": 1,
      "item_id": 3
    }
  ]
}
```

---

### `GET /api/v1/bot/reservations/search`

Busca reservas existentes por múltiplos filtros combináveis.

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `cpf` | string | ❌ | CPF ou CNPJ do cliente (aceita com ou sem formatação) |
| `reservation_id` | int | ❌ | ID exato da reserva |
| `date` | string (YYYY-MM-DD) | ❌ | Retorna reservas em que `check_in ≤ date ≤ check_out` |
| `q` | string | ❌ | Busca livre: nome do cliente, CPF/CNPJ ou telefone |
| `source_id` | int | ❌ | Filtra pelo venue (ReservaSource.id) |
| `status` | string | ❌ | `PENDING` \| `PARTIALLY_PAID` \| `PAID` \| `CANCELED` \| `COMPLETED` |
| `check_in_from` | string (YYYY-MM-DD) | ❌ | Início do intervalo de check-in |
| `check_in_to` | string (YYYY-MM-DD) | ❌ | Fim do intervalo de check-in |
| `page` | int | ❌ | Página (default: 1) |
| `per_page` | int | ❌ | Itens por página (default: 10, máx: 50) |

**Comportamento padrão:** quando nenhum filtro de data for informado, retorna apenas
reservas com `check_in_date >= hoje`. Para buscar reservas passadas use `check_in_from`.

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "reservations": [
      {
        "id": 42,
        "status": "PAID",
        "check_in_date": "2026-06-14",
        "check_out_date": "2026-06-15",
        "customer_name": "João Silva",
        "source": "Cachoeira",
        "total_amount": 240.00,
        "items": [
          {"name": "Day Use Inteira", "quantity": 2, "resource": null}
        ]
      }
    ],
    "total": 1,
    "page": 1,
    "per_page": 10,
    "total_pages": 1
  }
}
```

> **Nota de segurança:** CPF nunca é retornado na resposta. `ARCHIVED_VERSION` e
> reservas soft-deletadas são sempre excluídas.

**Erros:**

| Status | Situação |
|---|---|
| `400` | Parâmetro inválido (status desconhecido, formato de data, etc.) |
| `500` | Erro interno |

---

### `GET /api/v1/bot/tools-definition`

Retorna o schema de Function Calling (tools) da OpenAI (GPT) para toda esta API.

**Resposta (200):**
```json
{
  "status": "success",
  "tools": [
    {
      "name": "get_items_catalog",
      "description": "...",
      "parameters": {}
    }
  ],
  "usage_note": "Injete 'tools' no campo tools[] da requisição ao modelo OpenAI."
}
```

---

## Endpoints de Escrita (Write)

### `POST /api/v1/bot/reservations/quote`

Calcula um orçamento detalhado sem criar a reserva. Usa o mesmo `ReservaPricingService`
do `/create`, garantindo que o valor apresentado ao cliente é o que será cobrado.

**Request Body (JSON):**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `source_name` | string | ✅ | Nome do venue (ex: `"Cachoeira"`) |
| `category_name` | string | ✅ | Nome da categoria (ex: `"Day Use"`) |
| `check_in_date` | string (YYYY-MM-DD) | ✅ | Data de check-in |
| `check_out_date` | string (YYYY-MM-DD) | ❌ | Data de check-out. Default: `check_in + 1 dia` |
| `items` | array | ✅ | `[{item_id (int), quantity (int, padrão 1)}]` |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "subtotal": 240.00,
    "discount_amount": 0.0,
    "discount_details": {},
    "service_fee": 0.0,
    "total": 240.00,
    "day_type": "weekend",
    "items_breakdown": [
      {
        "item_id": 3,
        "item_name": "Day Use Inteira",
        "quantity": 2,
        "unit_price": 120.0,
        "item_total": 240.0
      }
    ]
  }
}
```

**Erros:**

| Status | Situação |
|---|---|
| `400` | Campo obrigatório ausente, venue/categoria não encontrados, item de outra categoria |
| `500` | Erro interno |

---

### `POST /api/v1/bot/reservations/create`

Cria uma pré-reserva com status `PENDING` via AI Bot.

Executa o **fluxo exato do painel do operador**:
1. Valida venue e categoria por nome
2. Verifica que todos os `item_id` pertencem à categoria solicitada
3. Calcula preço server-side via `ReservaPricingService.calculate()`
4. Verifica disponibilidade de recursos físicos com pessimistic lock
5. Cria a reserva via `ReservaService.criar()` com anti-fraud price double-check
6. Registra `AuditLog`

---

#### Request Body (JSON)

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `source_name` | string | ✅ | Nome do venue (ex: `"Cachoeira"`). Usar `GET /locations` para listar. |
| `category_name` | string | ✅ | Nome da categoria (ex: `"Day Use"`) |
| `customer_name` | string | ✅ | Nome completo do cliente |
| `customer_document` | string | ❌ | CPF (11 dígitos, com ou sem formatação). Validado se presente. |
| `customer_phone` | string | ❌ | Telefone do cliente. Gravado em `metadata_info.telefone`. |
| `check_in_date` | string (YYYY-MM-DD) | ✅ | Data de check-in |
| `check_out_date` | string (YYYY-MM-DD) | ❌ | Data de check-out. Default: `check_in + 1 dia` para categorias de estadia. Categorias marcadas como dia único ignoram checkout e gravam reserva sem saída. |
| `items` | array | ✅ | Lista de itens (ver abaixo) |
| `metadata_info` | object | ❌ | Metadados extras livres |

**Cada objeto em `items`:**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `item_id` | int | ✅ | ID do `ReservaItem` (tarifa). Deve pertencer à `category_name` informada. |
| `quantity` | int | ❌ | Quantidade. Default: `1`. Deve ser ≥ 1. |
| `resource_id` | int | ❌ | ID de `ReservaResource` específico. Omitir ativa smart assignment. |

**Exemplo de request:**
```json
{
  "source_name": "Cachoeira",
  "category_name": "Day Use",
  "customer_name": "João Silva",
  "customer_document": "123.456.789-09",
  "customer_phone": "11999999999",
  "check_in_date": "2026-06-14",
  "items": [{"item_id": 3, "quantity": 2}]
}
```

---

#### Resposta de Sucesso (201)

```json
{
  "status": "success",
  "data": {
    "id": 42,
    "group_id": "550e8400-e29b-41d4-a716-446655440000",
    "version": 1,
    "customer_name": "João Silva",
    "customer_document": "12345678909",
    "status": "PENDING",
    "origin": "WEB",
    "check_in_date": "2026-06-14",
    "check_out_date": "2026-06-15",
    "day_type": "weekend",
    "expires_at": "2026-06-14T00:15:00+00:00",
    "pricing": {
      "subtotal": 240.00,
      "discount": 0.0,
      "service_fee": 0.0,
      "total": 240.00
    },
    "items": [
      {
        "item_id": 3,
        "item_name": "Day Use Inteira",
        "quantity": 2,
        "locked_price": 240.00,
        "unit_price": 120.00,
        "item_total": 240.00
      }
    ]
  }
}
```

**Campo âncora para pagamento:** use `data.id` como `reserva_id` nas chamadas a
`/payments/generate-pix` e `/payments/generate-card-link`.

---

#### Resposta de Erro — Overbooking (409)

```json
{
  "status": "error",
  "error_code": "OVERBOOKING",
  "message": "Recurso 'Churrasqueira A1' já reservado para este período.",
  "detail": {
    "resource_name": "Churrasqueira A1",
    "conflicting_reservations": [
      {
        "reserva_id": 10,
        "customer_name": "Maria Souza",
        "check_in": "14/06/2026",
        "check_out": "15/06/2026",
        "status": "PAID"
      }
    ]
  }
}
```

---

#### Demais Erros

| Status | Situação |
|---|---|
| `400` | Campo obrigatório ausente, CPF inválido, datas inválidas, item de outra categoria |
| `401` | Header `X-Bot-Api-Key` ausente ou incorreto |
| `409` | Recurso físico indisponível (overbooking) |
| `500` | Erro interno |

---

## Endpoints de Pagamento

### `POST /api/v1/bot/payments/generate-pix`

Gera cobrança PIX via Mercado Pago para uma reserva e retorna o QR Code.

Reutiliza automaticamente PIX válido criado há menos de 10 minutos para a mesma
reserva (o PIX expira em 12 min; a margem de 10 min garante tempo útil ao cliente).

**PRÉ-REQUISITO:** a reserva deve existir (criada via `/reservations/create` ou
buscada via `/reservations/search`) e estar em status `PENDING` ou `PARTIALLY_PAID`.

**Request Body (JSON):**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `reserva_id` | int | ✅ | ID da reserva (`data.id` retornado por `/reservations/create`) |
| `nome` | string | ❌ | Nome do pagador para o campo payer do MP. Default: nome do cliente na reserva. |
| `email` | string | ❌ | Email do pagador. Default: placeholder genérico. |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "transaction_id": 7,
    "mp_payment_id": "123456789",
    "amount": 240.00,
    "qr_code": "00020126580014br.gov.bcb.pix...",
    "qr_code_base64": "iVBORw0KGgoAAAANSUhEUgAA...",
    "ticket_url": "https://www.mercadopago.com.br/payments/...",
    "expires_in_minutes": 12,
    "reused": false
  }
}
```

| Campo | Descrição |
|---|---|
| `qr_code` | String PIX Copia e Cola (texto longo) |
| `qr_code_base64` | Imagem PNG do QR Code em Base64 |
| `ticket_url` | Link da página de pagamento do Mercado Pago |
| `expires_in_minutes` | Minutos restantes até o PIX expirar (`reused=true` mostra tempo restante real) |
| `reused` | `true` quando um PIX válido existente foi retornado sem gerar novo |

**Erros:**

| Status | Situação |
|---|---|
| `400` | `reserva_id` ausente, inválido, reserva já paga ou cancelada |
| `404` | Reserva não encontrada — mensagem inclui instrução para chamar CriarReservaDoRascunho primeiro |
| `502` | PIX gerado pelo MP mas QR Code ausente na resposta |
| `503` | `MP_ACCESS_TOKEN` não configurado no servidor |
| `500` | Erro interno |

---

### `POST /api/v1/bot/payments/generate-card-link`

Gera link de pagamento por cartão via Mercado Pago Preferences para uma reserva.

Reutiliza automaticamente link válido criado há menos de 20 horas para a mesma
reserva (a Preference expira em 24h; a margem de 4h evita links quase vencidos).

**PRÉ-REQUISITO:** a reserva deve existir e estar em status `PENDING` ou `PARTIALLY_PAID`.

**Request Body (JSON):**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `reserva_id` | int | ✅ | ID da reserva (`data.id` retornado por `/reservations/create`) |
| `email` | string | ❌ | Email do pagador. Default: placeholder genérico. |

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "checkout_url": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=...",
    "amount": 240.00,
    "expires_at": "2026-06-15T00:00:00.000Z",
    "reused": false
  }
}
```

| Campo | Descrição |
|---|---|
| `checkout_url` | URL do checkout do Mercado Pago para enviar ao cliente |
| `expires_at` | Timestamp de expiração da Preference (ISO 8601) |
| `reused` | `true` quando um link válido existente foi retornado sem gerar novo |

**Erros:**

| Status | Situação |
|---|---|
| `400` | `reserva_id` ausente, inválido, reserva já paga ou cancelada |
| `404` | Reserva não encontrada — mensagem inclui instrução para chamar CriarReservaDoRascunho primeiro |
| `503` | `MP_ACCESS_TOKEN` não configurado no servidor |
| `500` | Erro interno |

---

## Sync & Observabilidade

### `POST /api/v1/bot/sync-all`

Agrega todos os dados ativos (contextos, slugs, locations) e envia bulk payload
para o webhook n8n. Usado para inicialização de cache ou recuperação após downtime.

**Resposta (200):**
```json
{
  "status": "success",
  "message": "Sincronização enviada com sucesso.",
  "totals": {"contexts": 3, "slugs": 12, "locations": 2}
}
```

**Erros:**

| Status | Situação |
|---|---|
| `502` | Webhook n8n não respondeu com sucesso |
| `503` | `N8N_SYNC_WEBHOOK` não configurada no servidor |
| `500` | Erro interno ao agregar dados |

---

### `POST /api/v1/bot/transcriptions/log`

Registra métricas de uma transcrição Whisper para análise de qualidade futura.

Chamado automaticamente pelo n8n após cada transcrição de áudio. Armazena latência,
confiança e metadados no modelo `BotTranscriptionLog` para otimização do modelo.

**Request Body (JSON):**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `text_length` | int | ❌ | Número de caracteres transcritos |
| `language` | string | ❌ | Idioma detectado (ISO 639-1, ex: `"pt"`) |
| `duration_seconds` | float | ❌ | Duração do áudio em segundos |
| `avg_logprob` | float \| null | ❌ | Log-probabilidade média Whisper (proxy de confiança) |
| `transcription_preview` | string | ❌ | Primeiros 100 chars da transcrição |

**Resposta (200):**
```json
{
  "status": "success",
  "id": 123,
  "confidence_pct": 87.5
}
```

**Erros:**

| Status | Situação |
|---|---|
| `500` | Erro ao persistir no banco |

---

## Variáveis de Ambiente Necessárias

| Variável | Obrigatória | Descrição |
|---|---|---|
| `BOT_API_KEY` | ✅ | Chave de autenticação da Bot API |
| `MP_ACCESS_TOKEN` | ✅ (para pagamentos) | Token de acesso do Mercado Pago |
| `N8N_SYNC_WEBHOOK` | ❌ | URL do webhook n8n para sync-all |

---

## Fluxo Recomendado para o Bot (Reserva + Pagamento)

```
1. GET  /api/v1/bot/now                          → injeta data atual no system prompt
2. GET  /api/v1/bot/status                        → verifica se bot está ativo
3. GET  /api/v1/bot/context?category=reserva      → carrega regras e inventário live
4. POST /api/v1/bot/reservations/quote            → calcula preço; apresenta ao cliente
5. [aguarda confirmação explícita do cliente]
6. POST /api/v1/bot/reservations/create           → cria reserva; guarda data.id
7. [pergunta ao cliente: PIX ou cartão?]
8a. POST /api/v1/bot/payments/generate-pix        → usa data.id do passo 6
8b. POST /api/v1/bot/payments/generate-card-link  → usa data.id do passo 6
```

**Sequência obrigatória:** `/payments/generate-pix` e `/payments/generate-card-link`
**NÃO podem** ser chamados sem um `reserva_id` válido retornado por `/reservations/create`
(ou encontrado via `/reservations/search` para reservas pré-existentes).

---

## Rotas existentes sem schema completo neste arquivo (auditoria 2026-07)

O blueprint cresceu além do que este README documenta em detalhe. As famílias abaixo existem
em `app/blueprints/bot_api/routes.py` — resumo de propósito aqui, schema completo ainda por
escrever (regra do `.claude/skills/architecture.md`: mudança de payload é bloqueante para este
módulo até documentar).

| Rota | Propósito |
|---|---|
| `POST /conversations/upsert-state`, `GET /conversations/state` | Estado da conversa persistido entre turnos do bot (separado do rascunho de reserva) |
| `GET /conversations/draft`, `DELETE /conversations/draft` | Leitura/descarte do rascunho de reserva por `conversation_id` — complementa `POST /conversations/draft/upsert`, já documentado acima |
| `GET /contexts/resolve`, `POST /contexts/select`, `GET /contexts/list`, `POST /contexts/expire`, `POST /contexts/feedback` | Ciclo de vida dos contextos do Bot Intelligence (o mesmo conceito por trás de `GET /context`) — seleção, expiração manual e feedback de qualidade |
| `POST /escalations/*` | Escalonamento de conversa para atendimento humano (Chatwoot), complementar a `/agent-routing`. **Bug conhecido:** `escalation_log_create` tenta resolver `source_id` via `ReservaSource.query.filter_by(chatwoot_inbox_id=...)` — essa coluna não existe (`ReservaSource` só tem `inbox_id`). Levanta `AttributeError`, engolido por um `except Exception: pass` — `source_id` simplesmente fica `None` em silêncio, sem quebrar a escalação. Ver `docs/chatwoot/README.md` |
| `POST /harness/cleanup`, `/harness/clock`, `/harness/run` | Infraestrutura de teste/harness do pipeline do bot — não é consumida pelo n8n em produção |

Se for expandir alguma dessas famílias, documente o schema completo aqui antes do próximo push.

---

## Trilha de Auditoria

| Endpoint | Gera AuditLog |
|---|---|
| `POST /reservations/create` | ✅ `action=create, module=reservas` |
| Demais endpoints | ❌ somente leitura ou observabilidade |

---

## Notas de Segurança

1. **Pricing anti-fraud:** `/reservations/create` calcula o preço server-side e valida
   a consistência antes de persistir. O bot nunca envia `price_override` — o preço é
   sempre calculado pelo servidor.

2. **Pessimistic lock:** `_verificar_estoque()` usa `SELECT ... FOR UPDATE` para
   serializar transações concorrentes no mesmo recurso físico, eliminando race conditions.

3. **Semantic guards nos pagamentos:** `/payments/generate-pix` e
   `/payments/generate-card-link` verificam se a reserva existe e está em status
   pagável antes de chamar o Mercado Pago. Reservas `PAID`, `CANCELED` ou inexistentes
   retornam erro com instrução de autocorreção para o bot.

4. **CPF nunca retornado:** `/reservations/search` omite `customer_document` da resposta.

5. **Autenticação isolada:** a `BOT_API_KEY` é independente das credenciais de sessão
   do portal. Rotacione-a sem impactar usuários humanos.
