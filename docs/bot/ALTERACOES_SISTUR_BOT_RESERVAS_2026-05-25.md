# Alteracoes no Sistur para Bot de Reservas - 2026-05-25

Este documento registra as alteracoes feitas no Sistur durante a sessao de
polimento do bot de reservas. Ele cobre apenas mudancas dentro do projeto
Sistur. Mudancas externas em n8n, Chatwoot, Evolution API ou infraestrutura
devem ser documentadas separadamente.

## Objetivo

Reduzir alucinacoes e decisoes incorretas do LLM no fluxo de reservas,
movendo regras criticas para o Sistur:

- persistir estado e rascunho estruturado da conversa;
- cotar e criar reservas a partir do rascunho;
- resolver local e tickets de entrada no backend;
- limitar o catalogo visivel ao bot;
- devolver mensagens de confirmacao estruturadas e prontas para envio.

## Commits Relacionados

| Commit | Descricao |
|---|---|
| `d3cf2c1` | Adiciona estado estruturado e rascunhos de conversa do bot |
| `675a055` | Adiciona cotacao/criacao de reserva a partir do rascunho |
| `e7f50c3` | Adiciona estado operacional do fluxo de reserva |
| `225da39` | Infere o local da reserva a partir do inbox do Chatwoot |
| `5cf5aad` | Adiciona confirmacoes estruturadas para cotacao/criacao |
| `5bea51b` | Resolve quantidade de pessoas para tickets de entrada |
| `fdec1bd` | Inclui `is_entry_ticket` no catalogo enviado ao bot |
| `e33cd51` | Adiciona `visible_to_bot` e `bot_description` aos itens |
| `6d26c54` | Adiciona migracao de `visible_to_bot` e `bot_description` |
| `aa3b910` | Mostra check-in e check-out na mensagem de reserva quando aplicavel |

## Banco e Modelos

### Estado da conversa do bot

Foi criado o model `BotConversationState`:

- arquivo: `app/models/bot_conversation_state.py`;
- tabela: `sistur_bot_conversation_states`;
- migracao: `migrations/versions/a6b7c8d9e0f1_add_bot_conversation_states.py`;
- registro do model em `app/__init__.py`.

Campos principais:

- `provider`;
- `conversation_id`;
- `inbox_id`;
- `contact_id`;
- `customer_phone`;
- `customer_name`;
- `customer_document`;
- `current_intent`;
- `current_step`;
- `draft_json`;
- `last_quote_json`;
- `metadata_json`;
- `last_reservation_id`;
- `awaiting_confirmation`;
- `awaiting_payment_method`;
- `handoff_required`.

### Itens de reserva visiveis ao bot

O model `ReservaItem` recebeu dois campos:

- `visible_to_bot`: booleano, padrao `True`;
- `bot_description`: texto opcional com ate 300 caracteres.

Arquivos:

- `app/models/reservas.py`;
- `migrations/versions/bec65ee5179c_add_visible_to_bot_and_bot_description_.py`.

Uso:

- `visible_to_bot=False` oculta itens internos do catalogo consultado pelo bot;
- `bot_description` fornece uma descricao controlada pelo operador, evitando que
  o LLM invente descricoes comerciais.

## Painel Admin de Itens

O formulario administrativo de itens/tarifas foi expandido.

Arquivos:

- `app/templates/reservas/admin/item_form.html`;
- `app/blueprints/reservas/routes.py`.

Campos adicionados ao formulario:

- checkbox `Visivel para o bot`;
- textarea `Descricao para o Bot`.

As rotas de criacao e edicao de item passaram a ler e gravar:

- `visible_to_bot`;
- `bot_description`.

## Bot Conversation State Service

Arquivo principal:

- `app/services/bot_conversation_state_service.py`.

### Normalizacao de estado

O service normaliza:

- provider;
- IDs inteiros;
- booleanos;
- telefone e CPF para digitos;
- JSONs estruturados;
- datas no formato `YYYY-MM-DD`.

### Rascunho estruturado de reserva

O `draft_json` passou a aceitar:

- `source_name`;
- `category_name`;
- `customer_name`;
- `customer_document`;
- `customer_phone`;
- `check_in_date`;
- `check_out_date`;
- `people_count`;
- `items`;
- `notes`.

### `people_count`

Foi criado um campo proprio para quantidade de pessoas. Antes, o LLM podia
interpretar "2 pessoas" como `items[].quantity`, o que causava confusao com
itens como churrasqueira.

Regra atual:

- `people_count` representa quantidade de pessoas/entradas;
- o Sistur resolve internamente para um `ReservaItem` da categoria atual com
  `is_entry_ticket=True`;
- se houver mais de um ticket de entrada, o Sistur prefere o item cujo nome
  contem `Inteira`;
- tickets de entrada antigos no rascunho sao substituidos pelo ticket correto;
- adicionais como churrasqueira, barraca, colchao e lenha sao preservados.

Exemplo real validado:

```json
{
  "source_name": "Cachoeira",
  "category_name": "Camping",
  "check_in_date": "2026-06-04",
  "people_count": 2,
  "items": [
    {"item_id": 18, "quantity": 2}
  ]
}
```

Nesse caso, `item_id=18` corresponde a `Inteira` da categoria `Camping`.

### Invalidacao de cotacao antiga

Quando o rascunho muda, o service limpa:

- `last_quote_json`;
- `awaiting_confirmation`;
- `awaiting_payment_method`;
- `last_reservation_id`.

Isso evita que uma cotacao ou reserva anterior contamine uma nova tentativa de
reserva na mesma conversa.

## Estado Operacional do Fluxo

Foi adicionada uma camada de estado operacional derivada do estado persistido.

Estados principais:

- `message_received`;
- `collecting_reservation_data`;
- `ready_to_quote`;
- `quoted_waiting_confirmation`;
- `reservation_created`;
- `waiting_payment_method`;
- `handoff_required`.

O payload serializado passou a incluir:

- `draft_summary`;
- `workflow`;
- `workflow_state`;
- `allowed_actions`;
- `missing_fields`;
- `next_required_field`;
- `instruction`.

Objetivo: orientar o agente externo sem deixar o LLM decidir sozinho se deve
cotar, criar reserva, pedir pagamento ou atualizar rascunho.

## Endpoints Adicionados ou Alterados

Todos ficam no blueprint `app/blueprints/bot_api/routes.py` sob o prefixo
`/api/v1/bot`.

### Estado da conversa

#### `POST /conversations/upsert-state`

Cria ou atualiza o estado estruturado da conversa.

Uso esperado:

- chamado no inicio do workflow externo;
- persiste dados do Chatwoot como conversa, inbox, contato, telefone e metadados.

#### `GET /conversations/state`

Consulta o estado basico de uma conversa.

#### `GET /conversations/draft`

Consulta o rascunho estruturado com resumo e estado operacional.

#### `POST /conversations/draft/upsert`

Cria ou atualiza o rascunho de reserva.

Responsabilidades importantes:

- aceita atualizacoes parciais;
- normaliza campos;
- infere `source_name` pelo `inbox_id` quando possivel;
- resolve `people_count` para ticket de entrada;
- invalida cotacao/reserva pendente se o draft mudou.

#### `DELETE /conversations/draft`

Limpa rascunho, ultima cotacao e flags de confirmacao/pagamento.

### Acoes baseadas no rascunho

#### `POST /conversations/draft/quote`

Cota a reserva usando o rascunho persistido.

Internamente delega para:

- `POST /api/v1/bot/reservations/quote`.

Retorna:

- `quote`;
- `state`;
- `customer_summary`;
- `customer_message`.

#### `POST /conversations/draft/create-reservation`

Cria a reserva usando o rascunho persistido e uma cotacao anterior.

Regras:

- exige `confirmed=true`;
- exige `last_quote_json` existente;
- delega internamente para `POST /api/v1/bot/reservations/create`;
- atualiza `last_reservation_id`;
- marca `awaiting_payment_method=True`.

Retorna:

- `reservation`;
- `state`;
- `customer_summary`;
- `customer_message`.

### Catalogo de itens para o bot

#### `GET /items`

Foi alterado para funcionar como catalogo sob demanda para o bot.

Filtros:

- `source_id`;
- `source_name`;
- `category_name`;
- `include_hidden=true`.

Comportamento:

- por padrao retorna apenas `visible_to_bot=True`;
- com `include_hidden=true`, inclui itens ocultos;
- retorna metadados para o bot diferenciar entradas de adicionais.

Campos relevantes retornados por item:

- `id`;
- `name`;
- `category`;
- `source`;
- `source_id`;
- `category_id`;
- `base_price`;
- `price_weekday`;
- `price_weekend`;
- `price_holiday`;
- `billing_type`;
- `requires_deposit`;
- `is_entry_ticket`;
- `visible_to_bot`;
- `bot_description`.

## Contexto Dinamico do Bot

Arquivo:

- `app/services/bot_context_service.py`.

### Remocao do catalogo completo do contexto

O metodo `_live_reserva()` deixou de injetar todos os itens de reserva no
contexto de toda mensagem.

Antes:

- o contexto carregava fontes, categorias e itens completos;
- isso aumentava tokens e facilitava confusoes como "2 pessoas" virar
  "2 churrasqueiras";
- o LLM podia inventar descricoes para itens.

Agora:

- `_live_reserva()` retorna fontes ativas e categorias;
- itens devem ser consultados sob demanda via `GET /api/v1/bot/items`.

### `is_entry_ticket` no catalogo

O catalogo enviado ao bot passou a expor `is_entry_ticket`. Esse campo diferencia:

- tickets de entrada/pessoas (`true`);
- recursos, adicionais e servicos (`false`).

## Mensagens Estruturadas para o Cliente

Arquivo:

- `app/blueprints/bot_api/routes.py`.

Foi criado um resumo orientado ao cliente para cotacao e reserva.

Campos estruturados:

- nome;
- CPF;
- telefone;
- local;
- tipo de reserva;
- data ou check-in/check-out;
- itens de reserva;
- churrasqueiras;
- subtotal;
- desconto;
- valor total;
- numero da reserva, quando ja criada.

### Data vs Check-in/Check-out

Regra atual:

- se `check_out_date` existe e difere de `check_in_date`, a mensagem mostra:
  - `Check-in: DD/MM/YYYY`;
  - `Check-out: DD/MM/YYYY`;
- se for reserva de um dia, a mensagem mostra:
  - `Data: DD/MM/YYYY`.

Isso corrige a confirmacao de Camping, onde apenas uma data era ambigua.

## Inferencia de Local pelo Inbox

O Sistur passou a inferir `source_name` pelo `ReservaSource.inbox_id`.

Arquivos:

- `app/services/bot_conversation_state_service.py`;
- `app/blueprints/bot_api/routes.py`.

Comportamento:

- se o estado da conversa tem `inbox_id`;
- e existe `ReservaSource` ativo vinculado a esse inbox;
- o rascunho usa esse `source_name` automaticamente.

Objetivo: o bot nao deve perguntar ao cliente qual e o local quando a conversa ja
veio de um canal Chatwoot vinculado a um local.

## Testes

Arquivo principal:

- `tests/blueprints/test_bot_conversation_state.py`.

Coberturas adicionadas:

- criacao e atualizacao do estado de conversa;
- normalizacao de telefone/CPF;
- upsert parcial de rascunho;
- campos faltantes do rascunho;
- inferencia de `source_name` pelo inbox;
- cotacao a partir do rascunho;
- criacao de reserva a partir do rascunho;
- mensagens estruturadas de cotacao e reserva;
- `people_count` resolvendo para ticket de entrada da categoria atual;
- substituicao de ticket de entrada errado por ticket correto;
- preservacao de adicionais;
- invalidacao de cotacao anterior quando o rascunho muda.

Testes executados durante a sessao:

```bash
python -m pytest tests/blueprints/test_bot_conversation_state.py
python -m pytest tests/blueprints/test_bot_api_reservations.py tests/blueprints/test_bot_api_discount_pricing.py
```

Resultados observados:

- `17 passed` em `test_bot_conversation_state.py`;
- `42 passed` em testes de reserva/preco.

## Arquivos Alterados

Principais arquivos do Sistur impactados:

- `app/__init__.py`;
- `app/models/bot_conversation_state.py`;
- `app/models/reservas.py`;
- `app/services/bot_conversation_state_service.py`;
- `app/services/bot_context_service.py`;
- `app/blueprints/bot_api/routes.py`;
- `app/blueprints/reservas/routes.py`;
- `app/templates/reservas/admin/item_form.html`;
- `tests/blueprints/test_bot_conversation_state.py`;
- `migrations/versions/a6b7c8d9e0f1_add_bot_conversation_states.py`;
- `migrations/versions/bec65ee5179c_add_visible_to_bot_and_bot_description_.py`.

## Pendencias Operacionais no Sistur

Para melhorar a assertividade do bot, ainda e necessario configurar o catalogo:

- preencher `bot_description` nos itens que o bot pode oferecer;
- desmarcar `visible_to_bot` em itens internos ou operacionais;
- garantir que todos os tickets de entrada estejam com `is_entry_ticket=True`;
- garantir que adicionais como churrasqueiras, barracas, colchao, lenha e
  atividades estejam com `is_entry_ticket=False`;
- revisar nomes de categorias e itens para evitar duplicidades ambiguas.

## Fora do Escopo Deste Documento

As seguintes mudancas foram feitas ou planejadas fora do Sistur e devem ser
documentadas separadamente:

- alteracoes no workflow n8n;
- criacao ou ajuste de ferramentas do AI Agent;
- publicacao de versoes do workflow;
- filtros de grupos do WhatsApp/Chatwoot;
- variaveis e credenciais do n8n;
- Evolution API;
- servico de transcricao de audio.
