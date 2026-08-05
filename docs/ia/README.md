# IA Interna do Sistur

> Assistente administrativo nativo do Sistur. Não usa n8n nem Bot API HTTP:
> roda dentro do Flask, chama `LLMService` e despacha tools in-process.

## Escopo Atual

- Acesso restrito a `super_admin`.
- Chat administrativo em `/admin/ia/`.
- Cofre de segredos em `/admin/ia/segredos`.
- Tools read-only de Reservas e RH via `AIToolsService`.
- Segredos sensíveis via `SecretService`, com valor criptografado e máscara.

## Tools Internas

As tools rodam in-process, sem Bot API HTTP e sem n8n. Todas recebem `ActorContext`
do operador logado e aplicam RBAC/policies antes de devolver dados ao modelo.

### Reservas

| Tool | Descrição | Observação de permissão |
|---|---|---|
| `buscar_reservas` | Busca reservas visíveis ao operador. Filtra por `q`, `source_id`, `status`, `check_in_de`/`check_in_ate` (período de check-in, ISO YYYY-MM-DD) e `item_nome` (nome de item/tarifa, ex: "Meia"). Cada reserva retornada inclui `item_names` (nomes dos itens ativos, sem preço). | Redige contato, financeiro e pagamento conforme RBAC. |
| `detalhar_reserva` | Detalha uma reserva visível. | Revalida acesso à venue e redige campos sensíveis. |
| `listar_itens_reserva` | Lista catálogo por venue/categoria. | Preços só aparecem com `reservas.view_financial`. |
| `consultar_disponibilidade` | Consulta disponibilidade operacional por categoria/período. | Não retorna preços. |
| `cotar_reserva` | Calcula cotação read-only pela precificação oficial. | Exige `reservas.view_financial` na venue. |

### RH

| Tool | Descrição | Observação de permissão |
|---|---|---|
| `listar_funcionarios_ativos` | Lista funcionários ativos com filtros leves. | Exige `funcionarios.view`; não retorna CPF, email, telefone, QR code nem documentos trabalhistas. |
| `saldo_banco_horas` | Consulta saldo atual de banco de horas de um funcionário. | Exige `funcionarios.view`; resolve por `funcionario_id` ou nome quando houver match único. |
| `folha_ponto_resumo` | Resume folha de ponto mensal com totais, saldo e dias de revisão. | Exige `folha_ponto.view`; retorna apenas horários operacionais e totais do mês. |
| `funcionarios_de_folga` | Lista quem está de folga (ausência aprovada, escala ou jornada) em uma data. | Exige `funcionarios.view`. |
| `escala_do_dia` | Lista quem está escalado numa data, cruzando escala com ponto (presente/atrasado/ausente/a revisar). | Exige `funcionarios.view`. |

## Rotas

### `GET /admin/ia/`

Renderiza o chat interno da IA.

**Auth:** sessão de funcionário + role `is_super_admin=True`.

Mostra aviso quando:

- `openai.api_key`/`SISTUR_OPENAI_API_KEY` não está configurada;
- `ia.habilitado=false`.

### `POST /admin/ia/perguntar`

Executa uma rodada do assistente.

**Auth:** sessão de funcionário + role `is_super_admin=True`.

**Content-Type:** `application/json`

Payload:

```json
{
  "mensagem": "Quais reservas pendentes temos?",
  "historico": [
    {"role": "user", "content": "mensagem anterior"},
    {"role": "assistant", "content": "resposta anterior"}
  ]
}
```

Resposta:

```json
{
  "ok": true,
  "resposta": "Texto final do modelo",
  "tool_calls": [{"nome": "buscar_reservas", "argumentos": {"q": "joao"}}],
  "tool_trace": [
    {
      "nome": "buscar_reservas",
      "status": "success",
      "filters": {"q": "joao", "page": 1, "per_page": 10},
      "limit": 10,
      "returned_count": 1,
      "total_count": 1,
      "redactions": ["financial", "payments"],
      "permission_blocks": []
    }
  ],
  "fontes": [
    {
      "type": "reserva",
      "title": "Reserva #123",
      "subtitle": "Maria · PENDING · 2026-07-01",
      "url": "/reservas/123"
    }
  ],
  "rounds": 2
}
```

`fontes` contém links ou referências estruturadas extraídas das tools. Para poucos
registros, o backend retorna links diretos para reservas, funcionários, banco de
horas ou folha de ponto; para consultas amplas, retorna link para a busca filtrada
quando aplicável.

`tool_trace` contém metadados operacionais não sensíveis das tools chamadas:
filtros efetivos, limites, volume retornado/considerado, grupos de campos
redigidos e bloqueios por permissão. Não inclui dados brutos sensíveis.

Erros esperados:

| Status | Condição |
|---|---|
| `400` | Mensagem vazia |
| `401` | Sessão expirada |
| `403` | Operador não é super admin |
| `503` | IA desabilitada ou indisponível |

## Cofre de Segredos

### `GET /admin/ia/segredos`

Lista segredos configuráveis, exibindo apenas status e máscara.

### `POST /admin/ia/segredos/salvar`

Salva/atualiza segredo permitido pelo catálogo.

Form fields:

| Campo | Obrigatório | Descrição |
|---|---|---|
| `key` | Sim | Chave do segredo, ex. `openai.api_key` ou `mercadopago.access_token` |
| `value` | Sim | Valor bruto a criptografar |

O valor bruto nunca é renderizado de volta.

Segredos atualmente no catálogo:

- `openai.api_key` — chave própria da IA interna.
- `mercadopago.access_token` — token privado para PIX, links de cartão e webhooks; lido antes do fallback legado em Configurações.

### `POST /admin/ia/segredos/<key>/remover`

Desativa um segredo permitido pelo catálogo.

## Observabilidade e Configuração

### `GET /admin/ia/logs`

Painel somente-leitura sobre `IAUsageLog` — tokens, latência e sucesso/erro de cada
chamada, paginado e filtrável por módulo, status (`sucesso`/`erro`) e período
(`data_inicio`/`data_fim`, `YYYY-MM-DD`). Service: `IAUsageService.listar()`.

### `POST /admin/configuracoes/ia/toggle`

Kill switch da IA — inverte `ia.habilitado`. Efeito imediato, sem deploy: com a IA
desligada, `/admin/ia/perguntar` responde `503` sem chamar a OpenAI. Exposto na aba
"Assistente IA" de `/admin/configuracoes/` (antes só editável via SQL direto).

### `POST /admin/configuracoes/ia/modelo`

Salva `ia.modelo` (ex.: `gpt-4o-mini`). Campo vazio remove a configuração e volta ao
padrão do sistema (env `SISTUR_OPENAI_MODEL` ou o hardcoded em `LLMService`).

## Segurança

- A IA usa `ActorContext` do operador logado.
- Tools aplicam policies/RBAC antes de retornar dados.
- O modelo recebe apenas dados já filtrados/redigidos.
- O histórico enviado ao modelo é limitado no backend.
- Segredos são auditados sem valor bruto e sem ciphertext.

## Testes

Cobertura principal:

- `tests/blueprints/test_ia_routes.py`
- `tests/services/test_llm_service.py`
- `tests/services/test_ai_tools_service.py`
- `tests/services/test_secret_service.py`
