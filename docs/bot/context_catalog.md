# Catálogo versionado de contextos do bot

> **Modelo:** `app/models/bot_context_topic.py`  
> **Serviço:** `app/services/bot_context_catalog_service.py`  
> **Rotas:** `app/blueprints/bot_api/routes.py`  
> **Migrations:** `c4d5e6f7g8h9_add_bot_context_topics.py` e
> `d5e6f7g8h9i0_version_bot_context_topics.py`

## Objetivo

O catálogo permite que o n8n selecione mais de um bloco de conhecimento para
uma mensagem. O seletor recebe apenas metadados compactos e recupera o conteúdo
completo depois de escolher os IDs ou slugs.

Fluxo previsto:

```text
GET /context-catalog?inbox_id=<id>
    -> seletor multilabel
    -> POST /contexts/resolve com inbox_id
    -> prompt do agente
```

Nesta etapa não há persistência por conversa. O serviço apenas resolve a seleção
da requisição atual.

## Modelo de dados

A tabela `sistur_bot_context_topics` armazena:

| Campo | Finalidade |
|---|---|
| `source_id` | Local proprietário do bloco |
| `slug`, `title` | Referência lógica e nome de exibição |
| `selector_summary` | Resumo curto enviado ao seletor |
| `content` | Texto completo injetado no prompt |
| `topics_json` | Assuntos cobertos |
| `negative_topics_json` | Assuntos que não pertencem ao bloco |
| `sample_questions_json` | Exemplos positivos para seleção |
| `applies_to_json` | Modalidades compatíveis, como `day_use` |
| `dependencies_json` | Contextos incluídos automaticamente |
| `conflicts_json` | Contextos que não podem coexistir |
| `priority` | `critical`, `operational` ou `informational` |
| `version` | Versão imutável registrada junto da resposta |
| `valid_from`, `valid_until` | Vigência opcional |
| `is_active` | Habilita ou desabilita seleção |
| `source_category` | Referência lógica à categoria legada |

Os campos `*_json` são arrays JSON armazenados como texto. Valores inválidos são
tratados como listas vazias na leitura.

Cada versão ocupa uma linha, com unicidade em `(source_id, slug, version)`. Se mais de uma
versão estiver ativa durante uma transição, a leitura escolhe a versão de maior
número. A futura rotina administrativa deverá desativar a anterior ao publicar
a nova versão.

## Regras de resolução

1. IDs e slugs são deduplicados.
2. O contexto `geral` é incluído por padrão, se existir.
3. Dependências são resolvidas recursivamente.
4. Dependência ausente, conflito ou modalidade incompatível rejeita a seleção.
5. No máximo oito contextos podem compor uma resposta.
6. A resposta registra `id`, `slug`, `version` e `source`.
7. O texto combinado identifica cada bloco como `slug@versão`.

## Compatibilidade

Enquanto a tabela nova estiver vazia, o serviço deriva o catálogo dos registros
de `sistur_bot_intelligence`:

- `category` vira `slug`;
- `business_rules_text` vira `content`;
- o resumo é derivado das primeiras 280 posições das regras;
- a origem é marcada como `legacy_bot_intelligence`.

O fallback permite integrar o n8n antes de migrar todos os textos. Ele não
substitui o seed definitivo porque não possui tópicos, exemplos, dependências ou
conflitos especializados.

## Implantação

1. Executar `flask db upgrade` no ambiente de teste.
2. Cadastrar ou semear os contextos novos.
3. Integrar o workflow de teste em modo sombra.
4. Comparar seleção antiga e multilabel no harness.
5. Só depois promover o contrato para produção.

Não executar `flask db migrate`; a migration já foi escrita manualmente.
