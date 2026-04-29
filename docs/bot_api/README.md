# Bot API — Documentação Completa

## Visão Geral

A **Bot API** é um conjunto de endpoints HTTP exclusivo para AI Bots (Gemini via n8n),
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

Retorna catálogo leve de itens de reserva para Function Calling do Gemini.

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

Busca reservas existentes pelo CPF do cliente, ID da reserva ou intervalo de datas.

**Query Params:**

| Param | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `cpf` | string | ❌ | CPF do cliente (normalizado: aceita com ou sem formatação) |
| `reservation_id` | int | ❌ | ID exato da reserva |
| `date_from` | string (YYYY-MM-DD) | ❌ | Início do intervalo de busca |
| `date_to` | string (YYYY-MM-DD) | ❌ | Fim do intervalo de busca |
| `status` | string | ❌ | Filtro por status (ex: `PENDING`, `PAID`) |
| `page` | int | ❌ | Página (default: 1) |
| `per_page` | int | ❌ | Itens por página (default: 20, max: 100) |

**Resposta (200):**
```json
{
  "status": "success",
  "data": [
    {
      "reservation_id": 42,
      "customer_name": "João Silva",
      "status": "PAID",
      "check_in": "2026-06-14",
      "check_out": "2026-06-15",
      "source": "Cachoeira",
      "total_amount": 240.00,
      "items": [
        {"name": "Day Use Inteira", "quantity": 2, "resource": null}
      ]
    }
  ],
  "pagination": {"page": 1, "per_page": 20, "total": 1}
}
```

---

### `GET /api/v1/bot/tools-definition`

Retorna o schema de Function Calling do Gemini 1.5 para toda esta API.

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
  "usage_note": "Injete 'tools' no campo tools[] da requisição ao Gemini 1.5."
}
```

---

## Endpoints de Escrita (Write)

### `POST /api/v1/bot/reservations/quote`

Calcula um orçamento detalhado sem criar a reserva.

**Request Body (JSON):** mesmo schema de `/reservations/create` (ver abaixo), exceto que nenhum dado é persistido.

**Resposta (200):**
```json
{
  "status": "success",
  "data": {
    "total_price": 240.00,
    "day_type": "weekend",
    "pricing_detail": {
      "subtotal": 240.00,
      "discount_amount": 0.0,
      "service_fee": 0.0,
      "total": 240.00
    }
  }
}
```

---

### `POST /api/v1/bot/reservations/create`

Cria uma pré-reserva com status `PENDING` via AI Bot.

Executa o **fluxo exato do painel do operador**:
1. Calcula preço server-side via `ReservaPricingService.calculate()` (tiered pricing completo)
2. Valida disponibilidade de recursos físicos via `_verificar_estoque()` com pessimistic lock
3. Cria a reserva via `ReservaService.criar()` com anti-fraud price double-check
4. Registra `AuditLog` (Antigravity Rule #1)

**Compatibilidade multi-item:** aceita lista de itens com `resource_id` opcional por item.
Smart assignment automático quando o item pertence a um grupo e `resource_id` é omitido.

---

#### Request Body (JSON)

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `customer_name` | string | ✅ | Nome completo do cliente |
| `customer_cpf` | string | ✅ | CPF somente dígitos (exatamente 11 chars) |
| `customer_phone` | string | ✅ | Telefone do cliente (formato livre) |
| `items` | array | ✅ | Lista de itens a reservar (ver abaixo) |
| `check_in` | string (YYYY-MM-DD) | ✅ | Data de check-in |
| `check_out` | string (YYYY-MM-DD) | ❌ | Data de check-out. Default: `check_in + 1 dia` |

**Cada objeto em `items`:**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `item_id` | int | ✅ | ID do `ReservaItem` (tarifa) |
| `quantity` | int | ❌ | Quantidade. Default: `1`. Deve ser ≥ 1 |
| `resource_id` | int | ❌ | ID do `ReservaResource` específico. Omitir ativa smart assignment se o item tiver grupo |

**Exemplo de request:**
```json
{
  "customer_name": "João Silva",
  "customer_cpf": "12345678901",
  "customer_phone": "11999999999",
  "items": [
    {"item_id": 3, "quantity": 2}
  ],
  "check_in": "2026-06-14",
  "check_out": "2026-06-15"
}
```

---

#### Resposta de Sucesso (201)

```json
{
  "status": "success",
  "data": {
    "reservation_id": 42,
    "group_id": "550e8400-e29b-41d4-a716-446655440000",
    "total_price": 240.00,
    "day_type": "weekend",
    "expires_at": "2026-06-10T15:15:00+00:00",
    "status": "PENDING",
    "pricing_detail": {
      "subtotal": 240.00,
      "discount_amount": 0.0,
      "service_fee": 0.0,
      "total": 240.00
    }
  }
}
```

**Campos da resposta:**

| Campo | Tipo | Descrição |
|---|---|---|
| `reservation_id` | int | ID da `Reserva` criada |
| `group_id` | string (UUID) | UUID do grupo de versões (imutável entre edições) |
| `total_price` | float | Total calculado pelo servidor em R$ |
| `day_type` | string | Tipo do dia de check-in: `weekday`, `weekend` ou `holiday` |
| `expires_at` | string (ISO 8601) | Timestamp de expiração do soft-lock (UTC). `null` se sem expiração |
| `status` | string | Sempre `"PENDING"` na criação |
| `pricing_detail.subtotal` | float | Soma dos itens antes de descontos |
| `pricing_detail.discount_amount` | float | Total de descontos aplicados |
| `pricing_detail.service_fee` | float | Taxa de serviço aplicada |
| `pricing_detail.total` | float | Total final = subtotal - desconto + taxa |

---

#### Resposta de Erro — Overbooking (409)

```json
{
  "status": "error",
  "conflict_type": "overbooking",
  "message": "Recurso 'Churrasqueira A1' já reservado para este período. Disponível: 0, solicitado: 1.",
  "resource_name": "Churrasqueira A1",
  "conflitos": [
    {
      "reserva_id": 10,
      "customer_name": "Maria Souza",
      "check_in": "14/06/2026",
      "check_out": "15/06/2026",
      "status": "PAID"
    }
  ]
}
```

---

#### Demais Erros

| Status | `status` | Situação |
|---|---|---|
| `400` | `error` | Campo obrigatório ausente, CPF inválido, datas inválidas, etc. |
| `401` | `error` | Header `X-Bot-Api-Key` ausente ou incorreto |
| `404` | `error` | `item_id` não encontrado ou deletado |
| `409` | `error` | Recurso físico indisponível (overbooking) |
| `500` | `error` | Erro interno inesperado |
| `503` | `error` | `BOT_API_KEY` não configurada no servidor |

---

#### Fluxo Recomendado para o Bot

```
1. GET /api/v1/bot/slugs                     → descobre item_id pelo slug
2. GET /api/v1/bot/availability?item_id=X    → calcula preço e day_type
3. [bot apresenta preço ao usuário e coleta confirmação]
4. POST /api/v1/bot/reservations/create      → cria a pré-reserva
5. [operador ou pagamento confirma → status PAID]
```

---

## Sync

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

## Variáveis de Ambiente Necessárias

| Variável | Obrigatória | Descrição |
|---|---|---|
| `BOT_API_KEY` | ✅ | Chave de autenticação da Bot API |
| `N8N_SYNC_WEBHOOK` | ❌ | URL do webhook n8n para sync-all |

---

## Trilha de Auditoria

O endpoint `POST /api/v1/bot/reservations/create` gera automaticamente um
`AuditLog` com `action=create`, `module=reservas` e `entity_id=reserva.id`.
Os demais endpoints são somente leitura e não geram entradas de auditoria.

---

## Notas de Segurança

1. **Pricing anti-fraud:** O endpoint de criação calcula o preço server-side e
   valida a consistência antes de persistir. Não há como o bot enviar um preço
   manipulado — o preço é sempre calculado pelo servidor.

2. **Pessimistic lock:** `_verificar_estoque()` usa `SELECT ... FOR UPDATE` para
   serializar transações concorrentes no mesmo recurso físico, eliminando
   race conditions de overbooking.

3. **Autenticação isolada:** A `BOT_API_KEY` é independente das credenciais de
   sessão do portal. Rotacione-a sem impactar usuários humanos.
