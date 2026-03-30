# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

# Módulo: Logs de Integração

> Captura e visualização de erros originados em frontends externos (WordPress, Mercado Pago Bricks, integrações internas) e do próprio Sistur durante operações de pagamento e geração de QR Code PIX.

---

## Visão Geral

O módulo de Logs de Integração existe para dar visibilidade sobre falhas que ocorrem **fora do contexto de sessão do SISTUR** — principalmente durante o fluxo de pagamento do cliente final no WordPress.

Diferente do `AuditLog` (que cobre ações de usuários autenticados), este módulo captura:

- Erros do Mercado Pago Bricks retornados ao browser do cliente
- Falhas no código JavaScript interno do WordPress
- Falhas de sincronização entre WordPress e SISTUR
- **Erros internos do Sistur** ao processar pagamentos ou gerar QR Code PIX (source `SISTUR_QR`)

### Por que `reserva_id` não tem FK?

O campo `reserva_id` é armazenado como inteiro simples, sem restrição de chave estrangeira. Isso é **intencional**:

> Um dos principais cenários de erro é exatamente quando o vínculo reserva → SISTUR está quebrado. Uma FK impediria o log do erro que mais importa registrar.

---

## Modelo de Dados

**`IntegrationLog`** — `app/models/integration_log.py`, tabela `sistur_integration_logs`

```sql
CREATE TABLE sistur_integration_logs (
    id            INTEGER       PRIMARY KEY AUTO_INCREMENT,
    reserva_id    INTEGER       NULL,          -- sem FK intencional
    customer_name VARCHAR(255)  NULL,          -- nome do cliente da reserva (diagnóstico sem JOIN)
    error_source  VARCHAR(50)   NOT NULL,      -- MP_BRICKS | WP_INTERNAL | SISTUR_SYNC | SISTUR_QR
    error_code    VARCHAR(100)  NULL,
    error_message TEXT          NULL,
    raw_payload   JSON          NULL,          -- objeto bruto do erro (apenas dict)
    ip_address    VARCHAR(45)   NULL,          -- IPv4 ou IPv6 (X-Forwarded-For preferido)
    user_agent    VARCHAR(255)  NULL,
    created_at    DATETIME      NOT NULL,
    INDEX ix_sistur_integration_logs_reserva_id (reserva_id),
    INDEX ix_sistur_integration_logs_error_source (error_source),
    INDEX ix_sistur_integration_logs_created_at (created_at)
);
```

### Valores aceitos em `error_source`

| Valor | Origem |
|---|---|
| `MP_BRICKS` | Erro retornado diretamente pelo SDK do Mercado Pago Bricks no browser |
| `WP_INTERNAL` | Erro no código JavaScript interno do plugin WordPress |
| `SISTUR_SYNC` | Falha na sincronização do WordPress com o endpoint do SISTUR |
| `SISTUR_QR` | Erro interno do Sistur ao processar pagamento ou gerar QR Code PIX (registrado automaticamente pelo backend) |

---

## Endpoints

### `POST /api/logs/payment-error`

Persiste um erro de integração de pagamento enviado pelo frontend WordPress.

**Auth required:** Nenhuma — endpoint público.

> **Por que público?** O endpoint é chamado diretamente pelo browser do cliente durante o checkout. Não há como incluir um Bearer token no JavaScript sem expô-lo. O CORS restringe origens aceitas a `cachoeiradogirassol.com.br`. A rota é **write-only** e não expõe nenhum dado existente.

**Blueprint:** `app/blueprints/logs/routes.py`, registrado em `/api/logs`

**Request body (JSON):**

| Campo | Tipo | Obrigatório | Descrição |
|---|---|---|---|
| `error_source` | string | Sim | Um de: `MP_BRICKS`, `WP_INTERNAL`, `SISTUR_SYNC`, `SISTUR_QR` |
| `error_message` | string | Sim | Descrição legível do erro (max 2000 chars) |
| `reservation_id` | int | Não | ID da reserva no SISTUR, se disponível |
| `customer_name` | string | Não | Nome do cliente da reserva para diagnóstico (max 255 chars) |
| `error_code` | string | Não | Código de erro retornado pelo MP ou sistema (max 100 chars) |
| `raw_data` | object | Não | Objeto bruto do erro para diagnóstico. Ignorado se não for dict |

**Exemplo de request:**

```json
{
  "error_source": "MP_BRICKS",
  "error_message": "Payment was rejected: cc_rejected_insufficient_amount",
  "reservation_id": 42,
  "error_code": "cc_rejected_insufficient_amount",
  "raw_data": {
    "status": "rejected",
    "status_detail": "cc_rejected_insufficient_amount",
    "payment_method_id": "visa"
  }
}
```

**Resposta de sucesso (HTTP 201):**

```json
{ "logged": true, "id": 17 }
```

**Erros:**

| Status | Situação |
|---|---|
| 400 | Payload JSON ausente ou inválido |
| 400 | `error_source` não está entre os valores aceitos |
| 400 | `error_message` vazio ou ausente |

---

### `GET /admin/logs`

Interface administrativa para visualizar os logs de integração por período.

**Auth required:** Sessão ativa + (`Role.is_super_admin = True` ou permissão `audit.view_all`)

**Blueprint:** `app/blueprints/admin/routes.py`, registrado em `/admin`

**Template:** `app/templates/admin/integration_logs.html`

**Query parameters:**

| Param | Tipo | Default | Descrição |
|---|---|---|---|
| `data` | string (ISO date) | data de hoje | Data de início do período (`YYYY-MM-DD`) |
| `data_fim` | string (ISO date) | igual a `data` | Data de fim do período (`YYYY-MM-DD`) |
| `source` | string | `` (todos) | Filtrar por `error_source` |
| `page` | int | 1 | Paginação (25 por página) |

**Layout:**

- **Sidebar esquerdo — Calendário interativo:**
  - Exibe um calendário mensal navegável com botões `‹` / `›` para mudar de mês.
  - Dias com erros registrados exibem um **ponto vermelho** na célula.
  - **Seleção de intervalo:** primeiro clique define a data de início, segundo clique define a data de fim. O período fica destacado. Clique em "Aplicar" submete o formulário.
  - O calendário carrega **todos** os dias com erros sem limite de histórico (`dias_com_erros_map: {ISO-date: count}`).
- **Área principal:** Tabela paginada dos logs no período selecionado com colunas: Hora, Fonte (badge), Código, Mensagem (truncada), Reserva ID, IP.
- **Modal de detalhe:** Botão "Ver" abre modal com `error_message` completo + `raw_payload` formatado como JSON + `user_agent`.
- **Filtro de fonte:** Dropdown preserva o período selecionado via campos hidden `data` e `data_fim`.

**Cores dos badges por fonte:**

| Fonte | Cor |
|---|---|
| `MP_BRICKS` | Azul |
| `WP_INTERNAL` | Laranja |
| `SISTUR_SYNC` | Roxo |
| `SISTUR_QR` | Vermelho |

---

## Auto-logging pelo Sistur (SISTUR_QR)

Desde a atualização de 2026-03-30, o próprio backend do Sistur persiste automaticamente `IntegrationLog` ao detectar erros nos endpoints de pagamento.

### Quando é gerado um log `SISTUR_QR`?

| Código do erro | Descrição | Endpoint |
|---|---|---|
| `PAYMENT_VALIDATION_ERROR` | Reserva inválida ou dados inconsistentes | `POST /api/v1/payments/process` |
| `PAYMENT_CONFIG_ERROR` | `MP_ACCESS_TOKEN` não configurado | `POST /api/v1/payments/process` |
| `PAYMENT_UNEXPECTED_ERROR` | Exceção não esperada no processamento | `POST /api/v1/payments/process` |
| `PIX_VALIDATION_ERROR` | Reserva inválida na geração de PIX manual | `POST /api/v1/payments/generate-manual-pix` |
| `PIX_CONFIG_ERROR` | `MP_ACCESS_TOKEN` não configurado | `POST /api/v1/payments/generate-manual-pix` |
| `PIX_UNEXPECTED_ERROR` | Exceção não esperada na geração de PIX | `POST /api/v1/payments/generate-manual-pix` |
| `PIX_NO_QR_CODE` | MP processou mas não retornou QR Code | `POST /api/v1/payments/generate-manual-pix` |

### Dados registrados em cada log `SISTUR_QR`

- **`reserva_id`**: ID da reserva afetada
- **`customer_name`**: Nome do cliente da reserva (extraído automaticamente do banco)
- **`error_message`**: Descrição human-readable incluindo ID e nome do cliente
- **`error_code`**: Código do tipo de erro (tabela acima)
- **`raw_payload`** (quando aplicável): status MP e detalhes do erro bruto

---

## Integração WordPress

O plugin WordPress envia erros via `fetch()` para `POST /api/logs/payment-error` nos seguintes momentos:

1. **Bricks onError callback:** Quando o Mercado Pago Bricks retorna `status = "rejected"` ou `"cancelled"`
2. **Falha de criação de reserva:** Quando o WordPress não consegue criar a reserva no SISTUR antes de abrir o checkout
3. **Timeout de polling:** Quando o webhook de confirmação não chega dentro do prazo esperado

**Exemplo de integração JS:**

```javascript
async function reportPaymentError(errorSource, message, reservationId, errorCode, rawData) {
  try {
    await fetch('/api/logs/payment-error', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        error_source: errorSource,
        error_message: message,
        reservation_id: reservationId,
        error_code: errorCode,
        raw_data: rawData,
      }),
    });
  } catch (_) {
    // Silently fail — logging must never break the payment UI
  }
}
```

---

## Referências

- **Modelo:** `app/models/integration_log.py`
- **Blueprint (public):** `app/blueprints/logs/routes.py` — registrado em `/api/logs`
- **Blueprint (admin):** `app/blueprints/admin/routes.py` — `GET /admin/logs`
- **Template:** `app/templates/admin/integration_logs.html`
- **API Catalog:** `docs/api_catalog.md` — seção "Module: Logs de Integração"
