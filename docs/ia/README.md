# IA Interna do Sistur

> Assistente administrativo nativo do Sistur. Não usa n8n nem Bot API HTTP:
> roda dentro do Flask, chama `LLMService` e despacha tools in-process.

## Escopo Atual

- **Usar o assistente:** permissão RBAC `ia.usar` (não é mais exclusivo de
  super_admin). **Administrar a IA** (segredos, logs, multiplicadores e cota
  por função): `is_super_admin`.
- Chat administrativo em `/admin/ia/`, mais um widget flutuante disponível em
  todos os módulos (`_ia_chat_toggle.html` + `_ia_chat_widget.html`).
- Modelos liberados e cota diária de tokens configuráveis **por função** em
  `/admin/ia/config`, com seletor de modelo no chat.
- Histórico de conversas persistente em `/admin/ia/chats` — sobrevive a
  reload de página (ver seção própria abaixo).
- Cofre de segredos em `/admin/ia/segredos`.
- Painel de observabilidade em `/admin/ia/logs` (`IAUsageLog`).
- Tools read-only de Reservas e RH via `AIToolsService`.
- Segredos sensíveis via `SecretService`, com valor criptografado e máscara.

## Frontend — Fonte Única de UI

`app/static/js/ia_chat.js` é a única implementação da lógica de chat
(renderização rich-text, fontes, ferramentas usadas, envio/erro, e a barra
lateral de histórico). Tanto a página cheia (`admin/ia/chat.html`) quanto o
widget flutuante (`_ia_chat_widget.html`) chamam `IAChatUI.mount()` com os
próprios elementos DOM e nomes de classe CSS — nenhuma lógica duplicada entre
os dois. `IAChatUI.mountHistory()` monta a barra lateral/dropdown de
conversas salvas sobre a mesma instância.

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
| `consultar_regras_negocio` | Regras oficiais por categoria (horários, cancelamento, restrições) a partir de `sistur_bot_intelligence`. Sem `categoria`, devolve o índice de categorias. | Respeita o escopo de venues do operador. |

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

**Auth:** sessão de funcionário + permissão `ia.usar`.

Mostra aviso quando:

- `openai.api_key`/`SISTUR_OPENAI_API_KEY` não está configurada;
- `ia.habilitado=false`.

### `POST /admin/ia/perguntar`

Executa uma rodada do assistente.

**Auth:** sessão de funcionário + permissão `ia.usar`.

**Content-Type:** `application/json`

Payload:

```json
{
  "mensagem": "Quais reservas pendentes temos?",
  "historico": [
    {"role": "user", "content": "mensagem anterior"},
    {"role": "assistant", "content": "resposta anterior"}
  ],
  "modelo": "gpt-4o"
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
| `403` | Sem `ia.usar`, ou modelo pedido fora da lista da função |
| `429` | Cota diária de tokens esgotada |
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

### `GET /admin/ia/config` — multiplicadores e cota por função

Painel exclusivo de super admin com duas tabelas:

**Multiplicador por modelo** (`IAModelMultiplier`) — quantos tokens de cota
cada token real consome. O modelo base vale 1,00; um modelo ~30x mais caro
vale 30,00. É uma **razão entre modelos**, não um preço: só muda quando a
OpenAI altera a relação de preços entre eles, o que é bem mais estável que o
valor absoluto em reais — e dispensa manter tabela de câmbio.

**Modelos e cota por função** (`IARoleConfig`) — quais modelos cada função
pode escolher no chat (o primeiro é o padrão dela) e a cota diária em tokens
ponderados.

Rotas de escrita: `POST /admin/ia/config/multiplicador`,
`POST /admin/ia/config/multiplicador/remover`, `POST /admin/ia/config/funcao`.

#### Por que cota única com multiplicador, e não teto por modelo

Um teto separado por modelo seria **burlável**: bastaria esgotar a cota do
modelo barato e trocar para o caro para ganhar orçamento novo. Com cota única
e multiplicador por modelo, trocar de modelo nunca devolve crédito já gasto —
só muda a velocidade com que o saldo restante queima. Coberto por
`test_trocar_de_modelo_nao_recupera_cota_gasta`.

#### Regras de cota e modelo

| Regra | Comportamento |
|---|---|
| Consumo | `total_tokens × multiplicador do modelo`, congelado na gravação (`IAUsageLog.tokens_ponderados`). Multiplicador muda; o histórico precisa continuar dizendo o que a chamada consumiu quando aconteceu. |
| Resolução de modelo | modelo escolhido no chat (validado) > 1º modelo permitido da função > `SystemSetting ia.modelo` > env > padrão do `LLMService` |
| Validação do modelo | **sempre no servidor** (`IAConfigService.validar_modelo`). O seletor do chat manda a escolha do cliente; confiar nela deixaria qualquer operador pedir o modelo mais caro por requisição forjada. Fora da lista → `403`, sem chamar a API. |
| Cota | **por pessoa**, não por função somada — duas pessoas na mesma função têm cada uma seu orçamento. |
| Janela | dia em UTC, verificada **antes** da chamada: uma chamada que já nasceria acima da cota não é feita. Retorna `429`. |
| Modelo sem multiplicador | não bloqueia — consome de face (1,00). A tela sinaliza os que faltam. Travar o assistente por uma linha de configuração ausente seria pior que medir de menos. |
| Operação de sistema | `ator_id=None` nunca é limitado — jobs internos não têm função nem cota. |

#### Seletor de modelo no chat

Quando a função do operador tem modelos liberados, o chat (página cheia e
widget) mostra um seletor. Sem modelos liberados, não há seletor e vale o
padrão global. O valor escolhido vai no payload de `/perguntar` e é
**revalidado no servidor** — o select é conveniência de UI, nunca a fonte de
autorização.

## Recuperação por chave, não semântica

`consultar_regras_negocio` lê `sistur_bot_intelligence` por filtro exato
(`UNIQUE(source_id, category)`), sem embeddings. A decisão foi deliberada:

- O corpus inteiro tem ~14 mil caracteres (~3,5k tokens) — **cabe num único
  prompt**, então busca vetorial seria complexidade sem retorno.
- O conteúdo **já tem chave estruturada**. Filtro por chave é exato; busca por
  embedding é probabilística. Não se troca precisão por complexidade quando já
  existe índice único.
- Como tool (em vez de injetado no system prompt), não custa token nenhum nas
  perguntas que não são sobre regras — o que importa porque o teto de gasto
  acima é medido em dinheiro real.

pgvector fica reservado para conteúdo genuinamente não-estruturado e grande
(manuais, políticas de RH), onde não há chave e a busca semântica é o único
caminho. Ainda não implementado.

## Histórico de Conversas

Diferente do restante da IA (que roda 100% stateless no servidor — o cliente
reenvia o `historico` a cada `/perguntar`), a persistência do histórico é
opcional e explícita: o frontend salva a conversa via `POST /admin/ia/chats`
após cada rodada bem-sucedida (`onExchange` em `IAChatUI.mount()`).

**Model:** `IAChatSession` (`app/models/ia_chat_session.py`), tabela
`sistur_ia_chat_sessions`. Diferente de `IAUsageLog`, tem FK real
(`funcionario_id`, `ondelete=CASCADE`) — histórico de chat é dado pessoal do
operador, não telemetria de sistema best-effort.

**Service:** `IAChatSessionService` (`app/services/ia_chat_session_service.py`).

**Regras de retenção (invariantes de negócio, não preferência de UI):**

| Regra | Limite | Comportamento ao exceder |
|---|---|---|
| A — Recentes | 10 conversas não-favoritas por operador | A mais antiga (por `atualizado_em`) é descartada automaticamente ao criar/atualizar |
| B — Favoritos | 5 conversas favoritas por operador | `ValueError("Limite de favoritos atingido.")` → `400` na rota. Desfavoritar nunca é bloqueado. |
| Mensagens por sessão | 60 mensagens (~30 trocas) | Truncado nas mais recentes na gravação |
| Caracteres por mensagem | 4000 | Truncado |

**Rotas:** `GET /admin/ia/chats`, `POST /admin/ia/chats`,
`POST /admin/ia/chats/<id>/favorite`, `PATCH /admin/ia/chats/<id>/titulo`
(renomear, sem tocar no histórico) — ver `docs/api_catalog.md` para o
contrato completo. Nenhuma delas usa os decorators de página
(`@_login_required`/`@_super_admin_required`): são endpoints `fetch()`-only,
igual a `/perguntar` — erros de auth voltam como JSON, nunca redirect/abort HTML.

**IDOR:** toda operação numa sessão específica (atualizar, favoritar, renomear)
verifica `funcionario_id` do dono antes de agir. Fora do escopo do ator responde a
mesma mensagem de "não encontrada" que um ID inexistente — não vaza a
existência de conversas de outro operador.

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
