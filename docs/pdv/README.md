# Módulo PDV (Ponto de Venda) — Fase 1: Backend & API

Prefixo: `/api/v1/pdv` · Blueprint: `app/blueprints/pdv/routes.py` · Service: `app/services/pdv_service.py` · Models: `app/models/pdv.py`

Plano completo do projeto (3 fases): `PDV_PROJECT_PLAN.md` na raiz do repositório.

---

## Arquitetura — invariantes não-negociáveis

1. **Nenhum caminho paralelo de estoque.** Toda venda avulsa resolve para
   `ReservaService.criar(origin=BALCAO)` e toda comanda para
   `ReservaService.atualizar()` — herdando o lock pessimista
   (`SELECT ... FOR UPDATE`) de `_verificar_estoque()`. O PDV **nunca** toca
   `ReservaResource`/`ReservaItemLink` diretamente.
2. **Idempotência por `client_sale_uuid`.** UUID v4 gerado no cliente no
   fechamento do carrinho. Reenvio (fila offline, retry de rede) retorna a
   venda original com HTTP 200 e `duplicate: true` — nunca duplica.
3. **Status inicial derivado do método de pagamento** (divergência deliberada
   do fluxo online PENDING→webhook):
   - `CASH` / `EXTERNAL_CARD_TERMINAL` → Reserva nasce **PAID** (dinheiro já
     coletado no balcão; não há razão para o maquinário de compensação do
     Active Defense construído para pagamento assíncrono).
   - `MP_PIX` / `MP_CARD` → Reserva nasce **PENDING**; a cobrança usa os
     endpoints existentes de `/api/v1/payments` (PIX manual / link de cartão)
     e o webhook Mercado Pago confirma — herda Active Defense normalmente.
   - `COMANDA` (só em `anexar_comanda`) → sem pagamento no ato; itens entram
     na conta da reserva do hóspede, cobrados no check-out.

**Atenção futura:** engenheiros mexendo em `ReservaStatusConfig` ou no Active
Defense (`payment_service.py`) não devem assumir que toda `Reserva` passa por
`PENDING` — vendas PDV em dinheiro nascem `PAID`.

---

## Permissões (RBAC)

Grupo `pdv` em `app/core/permission_catalog.py`:

| Permissão | Uso |
|---|---|
| `pdv.operate` | Operar o caixa: catálogo, cotação, vendas, comanda, carrinhos suspensos, lookup |
| `pdv.manage_shift` | Abrir/fechar turno |
| `pdv.view_reports` | Relatório de vendas do turno |

Todas as rotas exigem sessão ativa (`@login_required`).

---

## Modelos

| Tabela | Papel |
|---|---|
| `sistur_pdv_shifts` | Turno de caixa: fundo de troco, conferência de gaveta no fechamento |
| `sistur_pdv_sales` | Como a venda foi paga + chave de idempotência; 1:1 com a Reserva/versão criada |
| `sistur_pdv_held_carts` | Espelho servidor (best-effort) de carrinhos suspensos — o primário é localStorage |
| `sistur_pdv_offline_sync_log` | Trilha de cada tentativa de sync offline (ACCEPTED / REJECTED_*) |

Migration: `9794af438eb5`.

---

## Endpoints

### `POST /api/v1/pdv/shifts/open` — permissão `pdv.manage_shift`

Abre turno para o operador em sessão.

Request: `{"source_id": 1, "opening_float_amount": 100.0}`
Response 201: `{"shift_id": 42, "status": "OPEN", "opened_at": "..."}`
Erros 400: venue inexistente · fundo negativo · turno já aberto para este operador/venue.

### `POST /api/v1/pdv/shifts/<id>/close` — permissão `pdv.manage_shift`

Fecha o turno. `closing_expected_amount = fundo + Σ vendas CASH` (maquininha/PIX/comanda não passam pela gaveta).

Request: `{"closing_counted_amount": 480.0}`
Response 200: `{"shift_id", "status": "CLOSED", "closing_expected_amount", "closing_counted_amount", "difference"}`

### `GET /api/v1/pdv/shifts/<id>/report` — permissão `pdv.view_reports`

Response 200: `{"shift": {...}, "totals_by_method": [{"method", "count", "total"}], "grand_total", "sales_count"}`
404 se turno não encontrado.

### `GET /api/v1/pdv/catalog?source_id=<id>` — permissão `pdv.operate`

Catálogo do venue (formato de `ReservaService.catalogo()`) com o campo extra
por item **`pdv_offline_allowed`**:

- `true` (🟢): item sem grupo de recursos físicos, ou grupo com ao menos um
  recurso ilimitado (`stock_quantity IS NULL`) — consumível (lenha, gastronomia).
- `false` (🔴): grupo só com recursos finitos (Day Use, churrasqueiras,
  camping) — a SPA bloqueia a venda offline destes itens.

Cache: resposta traz `ETag`; envie `If-None-Match` para receber `304` sem payload.

Response 200: `{"source": {..., "categories": [...]}, "generated_at": "..."}`

### `POST /api/v1/pdv/quote` — permissão `pdv.operate`

Cotação autoritativa server-side (`ReservaPricingService.calculate`). A SPA
usa como confirmação de baixa frequência — o preview por tecla é local.

Request: `{"source_id": 1, "items": [{"item_id": 7, "quantity": 2}], "manual_discount_percent": 0, "check_in": "2026-07-06T10:00:00"?, "check_out": "..."?, "category_id": 2?}`
(check_in/check_out default: agora — venda de balcão imediata)
Response 200: formato completo de `ReservaPricingService.calculate` (items_breakdown, subtotal, discount, service_fee, total).

### `POST /api/v1/pdv/sale` — permissão `pdv.operate`

Venda avulsa. **Idempotente por `client_sale_uuid`.**

Request:
```json
{
  "client_sale_uuid": "uuid-v4",
  "shift_id": 42,
  "source_name": "Cachoeira",
  "category_name": "Loja",
  "items": [{"item_id": 7, "quantity": 2, "resource_id": null}],
  "payment_method": "CASH",
  "customer_name": "Maria Souza",
  "customer_document": "52998224725",
  "amount_tendered": 100.0,
  "manual_discount_percent": 0,
  "force_overbooking": false,
  "synced_offline": false,
  "device_id": "terminal-01"
}
```

- `customer_name` omitido → walk-in "Balcão N" (mesmo padrão do form balcão).
- `amount_tendered` (CASH): servidor valida ≥ total e grava o troco.
- `synced_offline: true` + `device_id`: marca a venda como vinda da fila
  offline e registra a tentativa em `sistur_pdv_offline_sync_log`.
- `force_overbooking`: override gerencial — sujeito à re-checagem do lock.

Responses:
- **201**: `{"sale": {...}, "reserva_id": 123, "pricing": {...}, "duplicate": false}`
- **200**: duplicata idempotente (`"duplicate": true`, `pricing: null`)
- **400**: validação (turno fechado, item inexistente, troco insuficiente, método inválido)
- **409**: `OverbookingError` — `{"erro", "conflito": {"resource_name", "conflitos"}}`.
  A SPA mostra banner inline na linha do item; nunca reenvia o formulário todo.

### `POST /api/v1/pdv/sale/comanda-append` — permissão `pdv.operate`

Anexa itens à comanda de uma reserva ativa. Cria **nova versão** da Reserva
(`ReservaService.atualizar`); se estava PAID e o total mudou, o próprio
atualizar rebaixa para PENDING (hóspede deve a diferença no check-out).

Request: `{"client_sale_uuid", "shift_id", "reserva_id", "items": [{"item_id", "quantity"}]}`
Response 201: `{"sale": {...}, "reserva_id": <NOVA versão>, "duplicate": false}` — o cliente deve atualizar o id da reserva.
200 duplicata · 400 validação · 409 conflito de estoque.

`PdvSale.amount_total` da comanda = total novo − total anterior (valor anexado).

### `GET /api/v1/pdv/customer-lookup?q=<termo>&source_id=<id>?` — permissão `pdv.operate`

Busca reservas ativas (não arquivadas/canceladas/deletadas) por CPF/CNPJ
(dígitos) ou fragmento de nome (mín. 3 chars). Máx. 20 resultados.

Response 200: `{"results": [{"reserva_id", "group_id", "customer_name", "customer_document", "status", "check_in_date", "total_amount"}]}`

### Carrinhos suspensos — permissão `pdv.operate`

Espelho servidor best-effort (o hold primário é localStorage na SPA):

- `GET /held-carts?shift_id=` → `{"held_carts": [{"id", "label", "cart_json", "held_at"}]}` (pendentes, mais antigos primeiro)
- `POST /held-carts` com `{"shift_id", "cart_json", "label"?}` → 201 `{"held_cart_id"}`
- `POST /held-carts/<id>/resolve` → 200 (retomado ou descartado) · 404

---

## Fila offline — contrato Fase 3 (referência)

A SPA (Fase 2/3) drena a fila IndexedDB em FIFO, um POST por vez, sempre com
`synced_offline: true` + `device_id`. Resultados possíveis já suportados pelo
backend nesta fase:

| Outcome (`sistur_pdv_offline_sync_log`) | Significado |
|---|---|
| `ACCEPTED` | Venda criada normalmente |
| `REJECTED_DUPLICATE` | Retry de venda já registrada — cliente remove da fila |
| `REJECTED_STOCK` | Conflito de estoque descoberto no sync — vira alerta gerencial (dinheiro já coletado) |
| `REJECTED_VALIDATION` | Payload inválido (ex.: item deletado desde o cache) |

---

## Testes

`tests/services/test_pdv_service.py` — 32 testes: happy paths, AuditLog,
idempotência, PAID imediato p/ CASH, troco, PENDING p/ MP_PIX, walk-in
"Balcão N", OverbookingError em recurso finito, trilha de sync, flags
offline do catálogo, conferência de gaveta.

```bash
docker exec sistur-teste-sistur-flask-1 python -m pytest tests/services/test_pdv_service.py -q
```
