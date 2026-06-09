# Isolamento do Bot Intelligence por local

## Visão geral

Cada `ReservaSource` ativo possui uma instância independente do Bot
Intelligence. O `inbox_id` do Chatwoot identifica o local e determina quais
configurações podem entrar no prompt.

```text
ReservaSource
    -> BotVenueConfig
        -> is_active
        -> global_rules_json
        -> agent_routing_json
    -> BotIntelligence[]
    -> BotContextTopic[]
```

## Persistência

`sistur_bot_venue_configs` possui relação um-para-um com
`sistur_reserva_sources`. Armazena o bloco global, as atribuições e o estado
ligado/desligado do local.

Cada categoria de `sistur_bot_intelligence` possui `source_id`. A unicidade é
`(source_id, category)`, permitindo que locais diferentes tenham o mesmo slug
com conteúdo próprio.

O catálogo multilabel também possui `source_id`, com versão única por
`(source_id, slug, version)`.

## Resolução

O caminho recomendado é sempre por `inbox_id`:

```text
inbox_id
    -> ReservaSource
    -> BotVenueConfig
    -> categorias e tópicos do mesmo source_id
```

APIs que usam `category` sem `inbox_id` devem receber `source_id`. O fallback
sem local só funciona quando existir uma única ocorrência global do slug.
Categorias ambíguas retornam erro em vez de escolher um local arbitrariamente.

## Interface

`GET /admin/configuracoes/bot` exibe uma aba por local ativo. Cada aba contém
somente o estado, bloco global, atribuições e categorias daquele local. Os
formulários incluem `source_id` e retornam à mesma aba após a mutação.

Os rascunhos de reservas permanecem em uma seção operacional compartilhada.

## Migração

A migration `e6f7g8h9i0j1`:

1. cria `sistur_bot_venue_configs`;
2. leva as configurações legadas ao primeiro local ativo;
3. atribui categorias usando a associação legada;
4. atribui categorias sem vínculo ao primeiro local ativo;
5. adiciona `source_id` aos tópicos multilabel;
6. preserva a tabela muitos-para-muitos antiga para rollback temporário.

No banco de teste, `comida` e `churrasqueira` foram atribuídas à Cachoeira. O
Vinhedo recebeu uma configuração própria vazia e desligada; nenhuma categoria
foi criada automaticamente. Isso evita que regras da Cachoeira sejam usadas no
Vinhedo antes da configuração explícita.

## Integração n8n

O workflow deve enviar `inbox_id` ou `source_id` em:

- `GET /api/v1/bot/status`;
- `GET /api/v1/bot/categories`;
- `GET /api/v1/bot/context`;
- `GET /api/v1/bot/context-catalog`;
- `POST /api/v1/bot/contexts/resolve`;
- `GET /api/v1/bot/agent-routing`.

Não promover para produção enquanto o workflow consultar status, categorias ou
atribuições sem informar o local.
