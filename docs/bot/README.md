# Bot Intelligence API — Documentação Técnica

> **Módulo:** `app/blueprints/bot_api/routes.py`
> **Prefixo:** `/api/v1/bot`
> **Autenticação:** Header `X-Bot-Api-Key: <BOT_API_KEY>` (variável de ambiente na VPS)
> **Consumidor principal:** Workflow n8n + OpenAI (GPT) Function Calling
> **Catálogo resumido:** [`docs/api_catalog.md`](../api_catalog.md) — seção *Bot Intelligence*
> **Registro de mudanças recentes:** [`ALTERACOES_SISTUR_BOT_RESERVAS_2026-05-25.md`](ALTERACOES_SISTUR_BOT_RESERVAS_2026-05-25.md)
> **Máquina de estados do rascunho:** [`state_machine.md`](state_machine.md) — ciclo de vida completo, flags, transições, limitações conhecidas
> **Isolamento por local:** [`venue_isolation.md`](venue_isolation.md) — configurações e categorias por `ReservaSource`

---

## Índice

1. [Autenticação](#1-autenticação)
2. [GET /context](#2-get-context)
   - [Catálogo multilabel de contextos](context_catalog.md)
3. [GET /items](#3-get-items)
4. [GET /availability](#4-get-availability)
5. [GET /locations](#5-get-locations)
6. [GET /slugs](#6-get-slugs)
7. [GET /reservations/search](#7-get-reservationssearch)
8. [POST /reservations/create](#8-post-reservationscreate)
9. [POST /sync-all](#9-post-sync-all)
10. [GET /tools-definition](#10-get-tools-definition)
11. [Regras de negócio transversais](#11-regras-de-negócio-transversais)
12. [Guia de integração n8n](#12-guia-de-integração-n8n)

> **Ciclo de vida do rascunho de reserva:** este documento cobre os endpoints de consulta e criação.
> O ciclo de vida completo — estados `workflow_state`, flags, transições, limitações e recuperação
> operacional — está em **[`state_machine.md`](state_machine.md)**.

---

## 1. Autenticação

Todas as rotas exigem o header `X-Bot-Api-Key` com o valor configurado na variável de
ambiente `BOT_API_KEY` da VPS. Não há cookies nem JWT.

```
X-Bot-Api-Key: 2330700357dd8c4f3ae66be9e523ab19d3f14e017a092f49bf2074463214614f
```

**Respostas de erro de autenticação:**

| Status | Body | Situação |
|--------|------|----------|
| `401` | `{"status":"error","message":"Não autorizado."}` | Chave ausente ou incorreta |
| `503` | `{"status":"error","message":"Serviço não configurado."}` | `BOT_API_KEY` não definida no servidor |

---

## 2. GET /context

Retorna o contexto completo de uma categoria: identidade do bot, regras de negócio
configuradas pelo operador e dados em tempo real do banco.

### Parâmetros

| Param | Tipo | Obrig. | Descrição |
|-------|------|--------|-----------|
| `category` | string | ✅ | Slug da categoria: `reserva`, `gastronomia`, `vinhedo`, `geral` |

### Resposta 200

```json
{
  "status": "success",
  "data": {
    "category": "vinhedo",
    "bot_identity": {
      "name": "Aurora",
      "persona": "Anfitriã virtual da Vinícola Cachoeira do Girassol",
      "tone": "Cordial, solar e sofisticada",
      "language": "pt-BR",
      "style_guide": "Use termos que remetam ao bem-estar e à natureza."
    },
    "rules": "Horário de visitas: Seg a Sex, 10h às 17h. Idade mínima: 18 anos para degustação.",
    "live_info": {
      "tours_available": [
        {"id": 3, "name": "Tour Vinhedo", "price": 120.0, "billing_type": "FIXED"}
      ],
      "wine_stock": [
        {"produto_id": 7, "nome": "Syrah Reserva", "stock_status": "active", "quantidade": 48}
      ]
    }
  }
}
```

### Erros

| Status | Situação |
|--------|----------|
| `400` | Parâmetro `category` ausente |
| `404` | Nenhum `BotIntelligence` configurado para a categoria informada |
| `500` | Erro interno inesperado |

### Dados `live_info` por categoria

| Categoria | Fonte dos dados |
|-----------|----------------|
| `reserva` | `sistur_reserva_sources` + `sistur_reserva_items` |
| `vinhedo` | `sistur_reserva_items` (slug vinho/tour) + `sistur_lotes_estoque` |
| `gastronomia` | `sistur_receitas` + `sistur_ingredientes_receita` + `sistur_produtos` |
| `geral` | `sistur_system_settings` (branding) + contagem de colaboradores ativos |

---

## 3. GET /items

Catálogo leve de itens de reserva otimizado para Function Calling — retorna apenas
os campos necessários para o bot citar preços e nomes sem carregar dados de estoque.

### Parâmetros

| Param | Tipo | Obrig. | Descrição |
|-------|------|--------|-----------|
| `source_id` | integer | ❌ | Filtra por venue. Omitir retorna todos. |

### Resposta 200

```json
{
  "status": "success",
  "data": {
    "sources": [
      {
        "id": 1,
        "name": "Cachoeira",
        "categories": [
          {"id": 2, "name": "Day Use"},
          {"id": 4, "name": "Camping"}
        ]
      }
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
      },
      {
        "id": 5,
        "name": "Site de Camping",
        "category": "Camping",
        "source": "Cachoeira",
        "source_id": 1,
        "category_id": 4,
        "base_price": 80.0,
        "price_weekday": 70.0,
        "price_weekend": 80.0,
        "price_holiday": 100.0,
        "billing_type": "PER_DAY",
        "requires_deposit": true
      }
    ]
  }
}
```

### Campos dos itens

| Campo | Tipo | Descrição |
|-------|------|-----------|
| `id` | integer | `ReservaItem.id` — usar em `/availability` e `/reservations/create` |
| `base_price` | float \| null | Preço-base de tabela (sem regras de dia) |
| `price_weekday` | float \| null | Tarifa dia útil (seg–sex) |
| `price_weekend` | float \| null | Tarifa fim de semana (sáb–dom) |
| `price_holiday` | float \| null | Tarifa feriado |
| `billing_type` | string | `FIXED` · `PER_DAY` · `PER_HOUR` |
| `requires_deposit` | boolean | Se o item exige caução |

### Erros

| Status | Situação |
|--------|----------|
| `400` | `source_id` não é um inteiro válido |
| `500` | Erro interno inesperado |

---

## 4. GET /availability

Verifica disponibilidade e calcula o **preço real** para um item em uma data,
aplicando toda a lógica de precificação: tarifa por tipo de dia, desconto por
antecedência (*early-bird*) e taxa de serviço.

> **Nota:** Este endpoint não verifica lotação de recursos físicos (churrasqueiras,
> sites de camping). Ele calcula o preço correto para a data — a verificação de
> estoque ocorre ao criar a reserva via `/reservations/create`.

### Parâmetros

| Param | Tipo | Obrig. | Descrição |
|-------|------|--------|-----------|
| `item_id` | integer | ✅ | ID do `ReservaItem` (obter via `/items`) |
| `date` | string | ✅ | Data de check-in (YYYY-MM-DD) |
| `checkout` | string | ❌ | Data de check-out (YYYY-MM-DD). Padrão: `date + 1 dia` |
| `qty` | integer | ❌ | Quantidade de unidades/pessoas. Padrão: `1` |

### Resposta 200

```json
{
  "status": "success",
  "data": {
    "available": true,
    "item_id": 3,
    "item_name": "Day Use Inteira",
    "source": "Cachoeira",
    "category": "Day Use",
    "check_in": "2026-12-25",
    "check_out": "2026-12-26",
    "qty": 2,
    "price_on_date": 300.00,
    "unit_price": 150.00,
    "billing_type": "FIXED",
    "day_type": "holiday",
    "pricing_detail": {
      "subtotal": 300.00,
      "discount_amount": 30.0,
      "discount_details": {
        "early_bird": {"name": "Early Bird", "percent": 10, "days_in_advance": 168, "required_days": 30}
      },
      "service_fee": 21.87,
      "total": 291.87
    }
  }
}
```

### Campo `day_type`

| Valor | Condição |
|-------|----------|
| `holiday` | `check_in` é feriado nacional ou municipal (via `CalendarService`) |
| `weekend` | `check_in` é sábado (5) ou domingo (6) |
| `weekday` | Qualquer outro dia |

### Campo `unit_price`

Para itens `PER_DAY`, `unit_price` pode ser `null` quando o preço varia por dia
ao longo do período (ex: check-in sábado, check-out terça — mistura de tarifas).
Nesse caso, use `pricing_detail.subtotal / qty` como estimativa.

### Erros

| Status | Situação |
|--------|----------|
| `400` | `item_id` ou `date` ausentes, checkout ≤ date, qty < 1 |
| `404` | `item_id` não encontrado ou deletado |
| `500` | Erro interno inesperado |

---

## 5. GET /locations

Lista leve de venues (`ReservaSource`) ativos registrados no sistema.
Use para obter o `source_id` e o `source_name` correto antes de filtrar itens
ou criar reservas.

### Parâmetros

Nenhum.

### Resposta 200

```json
{
  "status": "success",
  "data": [
    {
      "id": 1,
      "name": "Cachoeira",
      "display_name": "Parque Cachoeira do Girassol",
      "slug": "Cachoeira"
    },
    {
      "id": 2,
      "name": "Vinhedo",
      "display_name": "Vinhedo & Restaurante",
      "slug": "Vinhedo"
    }
  ]
}
```

### Campos

| Campo | Tipo | Descrição |
|-------|------|-----------|
| `id` | integer | Chave primária — usar em `source_id` de outros endpoints |
| `name` | string | Identificador imutável de sistema (usar em `source_name` de `/reservations/create`) |
| `display_name` | string | Nome de exibição editável pelo operador |
| `slug` | string | Alias de `name` — idêntico ao campo `name` |

### Erros

| Status | Situação |
|--------|----------|
| `500` | Erro interno inesperado |

---

## 6. GET /slugs

Dicionário de `internal_slug` → `{name, category, source, item_id}` para
mapeamento de linguagem natural para `item_id`. Retorna apenas itens com
`internal_slug` preenchido.

### Parâmetros

| Param | Tipo | Obrig. | Descrição |
|-------|------|--------|-----------|
| `source_id` | integer | ❌ | Filtra por venue. Omitir retorna todos. |

### Resposta 200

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
    },
    {
      "slug": "day-use-meia",
      "name": "Day Use Meia",
      "category": "Day Use",
      "source": "Cachoeira",
      "source_id": 1,
      "item_id": 4
    }
  ]
}
```

### Erros

| Status | Situação |
|--------|----------|
| `400` | `source_id` não é um inteiro válido |
| `500` | Erro interno inesperado |

---

## 7. GET /reservations/search

Busca paginada de reservas com filtros opcionais. Permite ao bot consultar
reservas existentes de um cliente ou listar reservas por período e status.

> **Registros excluídos:** `ARCHIVED_VERSION` (versões antigas de edições) e
> registros com `deleted_at IS NOT NULL` (soft-deletados) são sempre omitidos.

### Parâmetros

| Param | Tipo | Obrig. | Default | Descrição |
|-------|------|--------|---------|-----------|
| `q` | string | ❌ | — | Busca livre: nome do cliente, CPF/CNPJ ou telefone (`metadata_info.telefone`) |
| `source_id` | integer | ❌ | — | Filtra por venue |
| `status` | string | ❌ | — | `PENDING` · `PAID` · `CANCELED` · `COMPLETED` |
| `check_in_from` | string | ❌ | — | Início do intervalo de check-in (YYYY-MM-DD) |
| `check_in_to` | string | ❌ | — | Fim do intervalo de check-in (YYYY-MM-DD) |
| `page` | integer | ❌ | `1` | Número da página |
| `per_page` | integer | ❌ | `10` | Itens por página (máximo: 50) |

### Resposta 200

```json
{
  "status": "success",
  "data": {
    "reservations": [
      {
        "id": 42,
        "group_id": "550e8400-e29b-41d4-a716-446655440000",
        "version": 1,
        "customer_name": "João Silva",
        "customer_document": "123.456.789-00",
        "status": "PENDING",
        "origin": "WEB",
        "check_in_date": "2026-07-15",
        "check_out_date": "2026-07-16",
        "total_amount": 240.00,
        "subtotal_amount": 240.00,
        "expires_at": "2026-07-10T15:30:00+00:00",
        "criado_em": "2026-07-10T15:15:00+00:00",
        "items": [
          {
            "item_id": 3,
            "item_name": "Day Use Inteira",
            "quantity": 2,
            "locked_price": 240.00
          }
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

### Campos da reserva

| Campo | Tipo | Descrição |
|-------|------|-----------|
| `id` | integer | ID da versão atual da reserva |
| `group_id` | string (UUID) | ID do grupo — agrupa todas as versões de edições da mesma reserva |
| `version` | integer | Número da versão (começa em 1, incrementa a cada edição) |
| `status` | string | `PENDING` · `PAID` · `CANCELED` · `COMPLETED` · ou status customizado |
| `origin` | string | `WEB` · `BALCAO` |
| `expires_at` | ISO 8601 \| null | Soft-lock expira em 15 min. Após expiração, `PENDING` libera o slot. |
| `total_amount` | float \| null | Total calculado pelo servidor (subtotal − desconto + taxa) |

### Erros

| Status | Situação |
|--------|----------|
| `400` | `status` não reconhecido — valores aceitos listados na mensagem de erro |
| `400` | `check_in_from` ou `check_in_to` com formato inválido (não YYYY-MM-DD) |
| `400` | `source_id`, `page` ou `per_page` não são inteiros válidos |
| `500` | Erro interno inesperado |

### Exemplos de uso

**Buscar reservas de um cliente por nome:**
```
GET /api/v1/bot/reservations/search?q=João+Silva
```

**Reservas pagas para o mês de julho:**
```
GET /api/v1/bot/reservations/search?status=PAID&check_in_from=2026-07-01&check_in_to=2026-07-31
```

**Reservas pendentes de um venue específico:**
```
GET /api/v1/bot/reservations/search?source_id=1&status=PENDING&per_page=20
```

---

## 8. POST /reservations/create

Cria uma nova reserva em nome do cliente via bot. O servidor calcula o preço
automaticamente — o bot envia apenas `item_id` e `quantity`, sem valores monetários.

### Fluxo interno

```
Bot → POST /reservations/create
         │
         ├─ 1. Valida campos obrigatórios e formatos de data
         ├─ 2. Resolve ReservaSource pelo source_name
         ├─ 3. Resolve ReservaCategory pelo category_name dentro da fonte
         ├─ 4. Chama ReservaPricingService.calculate() com os itens
         │       └─ Aplica tarifas (feriado / fim de semana / dia útil)
         │       └─ Aplica early-bird se aplicável
         │       └─ Calcula taxa de serviço
         ├─ 5. Injeta price_override calculado em cada item (anti-fraude)
         ├─ 6. Chama ReservaService.criar()
         │       └─ Verifica estoque (WITH FOR UPDATE — lock pessimista)
         │       └─ Lança OverbookingError se indisponível → HTTP 409
         │       └─ Registra AuditLog com ator_id = NULL
         └─ 7. Retorna reserva criada com pricing detalhado
```

### Body JSON

```json
{
  "source_name": "Cachoeira",
  "category_name": "Day Use",
  "customer_name": "João Silva",
  "customer_document": "123.456.789-00",
  "check_in_date": "2026-07-15",
  "check_out_date": "2026-07-16",
  "items": [
    {"item_id": 3, "quantity": 2}
  ],
  "metadata_info": {
    "telefone": "+55 41 99999-9999",
    "canal": "whatsapp"
  }
}
```

### Campos do body

| Campo | Tipo | Obrig. | Restrições | Descrição |
|-------|------|--------|------------|-----------|
| `source_name` | string | ✅ | Deve existir como `ReservaSource` ativo | Nome do venue (obter via `/locations`) |
| `category_name` | string | ✅ | Deve existir em `source_name` | Nome da categoria |
| `customer_name` | string | ✅ | Não vazio | Nome completo do cliente |
| `customer_document` | string | ❌ | — | CPF ou CNPJ (com ou sem formatação) |
| `check_in_date` | string | ✅ | YYYY-MM-DD | Data de check-in |
| `check_out_date` | string | ❌ | YYYY-MM-DD; > check_in | Data de check-out. Padrão: check_in + 1 dia |
| `items` | array | ✅ | Lista não vazia | `[{"item_id": int, "quantity": int}]` |
| `items[].item_id` | integer | ✅ | Deve existir e não estar deletado | ID do `ReservaItem` |
| `items[].quantity` | integer | ❌ | >= 1; padrão 1 | Quantidade de unidades |
| `metadata_info` | object | ❌ | JSON livre | Campos extras (telefone, canal, origem) |

### Resposta 201

```json
{
  "status": "success",
  "data": {
    "id": 42,
    "group_id": "550e8400-e29b-41d4-a716-446655440000",
    "version": 1,
    "customer_name": "João Silva",
    "customer_document": "123.456.789-00",
    "status": "PENDING",
    "origin": "WEB",
    "check_in_date": "2026-07-15",
    "check_out_date": "2026-07-16",
    "expires_at": "2026-07-10T15:30:00+00:00",
    "pricing": {
      "subtotal": 240.00,
      "discount": 24.00,
      "service_fee": 17.47,
      "total": 233.47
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

### Resposta 409 — Overbooking

Retornado quando um recurso físico (`ReservaResource`) com `stock_quantity` definido
já está inteiramente consumido por reservas em status bloqueante (tipicamente `PAID`)
para o período solicitado.

```json
{
  "status": "error",
  "error_code": "OVERBOOKING",
  "message": "Recurso 'Churrasqueira A1' já reservado para este período. Disponível: 0, solicitado: 1.",
  "detail": {
    "resource_name": "Churrasqueira A1",
    "conflicting_reservations": [
      {
        "reserva_id": 38,
        "customer_name": "Maria Santos",
        "check_in": "15/07/2026",
        "check_out": "16/07/2026",
        "status": "PAID"
      }
    ]
  }
}
```

**Campos do 409:**

| Campo | Tipo | Descrição |
|-------|------|-----------|
| `error_code` | string | Sempre `"OVERBOOKING"` para conflitos de estoque |
| `detail.resource_name` | string | Nome do recurso físico em conflito |
| `detail.conflicting_reservations` | array | Reservas que ocupam o slot. Exibir ao cliente para explicar a indisponibilidade. |

### Todos os erros

| Status | Código de erro | Situação |
|--------|---------------|----------|
| `400` | — | Campo obrigatório ausente ou em branco |
| `400` | — | Body JSON ausente ou malformado |
| `400` | — | `check_in_date` ou `check_out_date` com formato inválido |
| `400` | — | `check_out_date` ≤ `check_in_date` |
| `400` | — | `items` vazio ou não é uma lista |
| `400` | — | `item_id` não é inteiro |
| `400` | — | `quantity` < 1 |
| `400` | — | `source_name` não encontrado ou inativo |
| `400` | — | `item_id` não encontrado ou deletado |
| `409` | `OVERBOOKING` | Recurso físico indisponível no período |
| `500` | — | Erro interno inesperado |

### Regras de negócio

| Regra | Detalhe |
|-------|---------|
| **source_name obrigatório** | Deve existir como `ReservaSource` com `deleted_at IS NULL` e `is_active=True`. Usar `/locations` para listar venues válidos. |
| **Preço calculado server-side** | O bot nunca envia `price_override`. O servidor calcula via `ReservaPricingService` e injeta internamente. Isso garante que a verificação anti-fraude do `ReservaService.criar()` seja satisfeita. |
| **Verificação de estoque** | Usa `SELECT ... FOR UPDATE` (lock pessimista). Em alta concorrência, a primeira requisição que fizer commit bloqueia as demais para o mesmo recurso físico. |
| **Statuses bloqueantes** | Configuráveis via `ReservaStatusConfig.blocks_resource`. Instalações novas usam `PAID` como fallback. |
| **origin = WEB** | Todas as reservas criadas pelo bot recebem `origin="WEB"`. |
| **expires_at** | `criado_em + 15 minutos` (soft-lock padrão sem template). Após expiração, o slot `PENDING` é liberado para outras reservas. |
| **Auditoria** | `AuditService.log_create("reservas", entity_id=reserva.id, ator_id=None)` registrada automaticamente. |
| **Reserva de categoria nova** | Se `category_name` não existir em `source_name`, a categoria é criada automaticamente com lookup-or-create (`IntegrityError` → retry). |

---

## 9. POST /sync-all

Agrega todos os contextos de `BotIntelligence`, slugs com `internal_slug` preenchido
e locations ativas, e envia um payload bulk para o webhook configurado em
`N8N_SYNC_WEBHOOK`. Útil para inicializar o cache do n8n após deploy ou downtime.

### Body

Vazio. Nenhum parâmetro necessário.

### Resposta 200

```json
{
  "status": "success",
  "message": "Sincronização enviada com sucesso.",
  "totals": {
    "contexts": 3,
    "slugs": 12,
    "locations": 2
  }
}
```

### Erros

| Status | Situação |
|--------|----------|
| `500` | Erro ao agregar dados do banco |
| `502` | Webhook n8n não respondeu com status 2xx |
| `503` | `N8N_SYNC_WEBHOOK` não configurada no servidor |

---

## 10. GET /tools-definition

Schema de Function Calling (tools) compatível com a API da OpenAI (GPT)
para todas as 7 funções do bot. O n8n injeta o array `tools` no campo `tools[]`
da requisição ao modelo OpenAI, ensinando o modelo quais funções pode chamar.

### Funções declaradas

| `name` | Endpoint mapeado | Propósito |
|--------|-----------------|-----------|
| `get_items_catalog` | `GET /items` | Listar itens e preços |
| `check_availability_and_price` | `GET /availability` | Verificar preço real na data |
| `get_bot_context` | `GET /context` | Carregar contexto da conversa |
| `get_locations` | `GET /locations` | Listar venues |
| `get_slug_dictionary` | `GET /slugs` | Mapear linguagem natural → item_id |
| `search_reservations` | `GET /reservations/search` | Buscar reservas existentes |
| `create_reservation` | `POST /reservations/create` | Criar nova reserva |

---

## 11. Regras de negócio transversais

### Precificação (ReservaPricingService)

A lógica de preço é hierárquica: feriado > fim de semana > dia útil.
Para itens `PER_DAY`, o preço por dia é calculado individualmente e somado.

```
Para cada dia entre check_in e check_out:
  se CalendarService.eh_feriado(dia):  usa price_holiday
  elif dia.weekday() in (5, 6):        usa price_weekend
  else:                                 usa price_weekday
Subtotal = soma dos dias × qty

Se early_bird ativo e dias_antecedência >= limiar:
  desconto = subtotal × percent
Taxa de serviço = (subtotal − desconto) × taxa%
Total = subtotal − desconto + taxa
```

### Verificação de estoque (OverbookingError)

O sistema usa lock pessimista (`SELECT ... FOR UPDATE`) para serializar
transações concorrentes no mesmo recurso físico. O fluxo de detecção é:

1. Lock do `ReservaResource` na transação atual
2. Consulta `ReservaItemLink` filtrando `resource_id = X` em reservas com status
   bloqueante que se sobrepõem ao período
3. Se `consumido + solicitado > stock_quantity` → `OverbookingError`
4. O chamador captura `OverbookingError` e retorna HTTP 409 com `conflitos`

### Soft-delete e versionamento

Reservas nunca são apagadas do banco. O padrão de versionamento garante que:
- Cada edição gera uma nova linha com `version = N+1`, mesmo `group_id`
- A versão anterior recebe `status = ARCHIVED_VERSION`
- O endpoint `/reservations/search` filtra `status != ARCHIVED_VERSION` automaticamente
- O endpoint `/reservations/create` sempre cria versão 1 com novo `group_id`

---

## 12. Guia de integração n8n

### Sequência recomendada para responder perguntas de preço

```
1. GET /slugs           → Mapeia texto livre → item_id
2. GET /availability    → Calcula preço real com tarifas corretas
3. Responde ao cliente com o preço e a disponibilidade
```

### Sequência para criar reserva via bot

```
1. GET /locations       → Obtém source_name correto
2. GET /slugs           → Obtém item_id correto
3. GET /availability    → Confirma preço e informa ao cliente
4. (Confirmar com cliente: nome completo, data, item)
5. POST /reservations/create → Cria a reserva
   → 201: confirmar ao cliente com ID e expires_at
   → 409: informar indisponibilidade e sugerir outra data
```

### Sequência para consultar reserva do cliente

```
1. GET /reservations/search?q=<nome ou CPF>
   → Listar reservas encontradas ao cliente
   → Se nenhuma: informar que não há reserva no nome informado
```

### Configuração do n8n HTTP Request node

```
URL:    https://<vps>/api/v1/bot/<endpoint>
Method: GET ou POST conforme o endpoint
Headers:
  X-Bot-Api-Key: {{ $env.SISTUR_BOT_API_KEY }}
  Content-Type: application/json   (apenas para POST)
```

### Tratamento de erro 409 pelo bot

Quando `/reservations/create` retornar 409, o bot deve:

1. Ler `detail.resource_name` — nome do recurso em conflito
2. Ler `detail.conflicting_reservations` — datas e cliente que bloqueia
3. Informar ao cliente com linguagem natural, ex:
   > *"Infelizmente a Churrasqueira A1 já está reservada para o dia 15/07 por outro cliente.
   > Posso verificar disponibilidade para outro dia ou outro recurso?"*
4. Sugerir datas alternativas chamando `/availability` com datas próximas
