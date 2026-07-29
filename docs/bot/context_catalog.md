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

---

## Autoria assistida por IA (planning 1.4)

Aba **"Assistente de contexto"** em `/admin/configuracoes/bot#assistente`. Service:
`app/services/bot_context_author_service.py`. Restrito a `Role.is_super_admin`.

O operador escreve a regra em português corrido; a IA devolve um **rascunho** no schema de
`BotContextTopic` para revisão humana. **A IA nunca publica sozinha** — publicar é sempre uma
ação explícita do operador, sobre um formulário totalmente editável.

### Fluxo

| Rota | Papel |
|---|---|
| `POST /admin/configuracoes/bot/assistente/gerar` | Texto livre → rascunho + avisos. **Nada é persistido.** |
| `POST /admin/configuracoes/bot/assistente/publicar` | Publica o rascunho **já revisado** |

`gerar` leva no prompt o **catálogo ativo do venue** (slugs, títulos, tópicos e modalidades
conhecidas), para que `dependencies`/`conflicts`/`applies_to` só citem valores que existem.

### Normalizações que o catálogo não faz

Duas armadilhas de round-trip que o `BotContextCatalogService` não trata, e que o author service
corrige **antes** de delegar:

1. **Slug com acento.** A regex do catálogo (`[^a-z0-9_-]+` → `_`) transformaria
   `"Preços do Day Use"` em `pre_os_do_day_use`. O author service translitera para ASCII antes →
   `precos-do-day-use`.
2. **Vírgula dentro de item de lista.** O catálogo serializa listas **juntando por vírgula**, então
   `"cachorro, gato ou pássaro?"` viraria dois itens. Vira ponto e vírgula na normalização.

### Avisos (`analisar_rascunho`)

Informativos — nunca bloqueiam; o humano decide:

| `tipo` | Quando |
|---|---|
| `versao` | O slug já existe → publicar cria uma **nova versão**, não um contexto novo |
| `redundancia` | ≥ 2 tópicos em comum com outro contexto ativo |
| `referencia` | `dependencies`/`conflicts` apontando para slug inexistente |

### Auditoria

`publicar` delega a `BotContextCatalogService.criar` (slug novo) ou `nova_versao` (slug
existente) e registra **`AuditLog`** com `origem: "ia_assistida"` no `new_state`.

> O CRUD **manual** do catálogo (modais da aba "Catálogo de Contextos") **não audita** — gap
> pré-existente. O caminho assistido audita; se você for uniformizar, o lugar é o
> `BotContextCatalogService`.

### Guardrails

Herda do `LLMService` (A6): kill switch `ia.habilitado` e limite de tokens. IA desligada ou sem
chave → `503` com mensagem clara, sem quebrar a tela.

### Pendência conhecida

As permissões `bot_intelligence.[view|test|draft|publish|version]` estão **declaradas** no
catálogo de permissões mas **não são checadas por nenhuma rota** — todo o módulo Bot é gated por
`is_super_admin`. Conectá-las é item à parte; ligar só nas rotas do assistente deixaria uma
meia-porta inconsistente.
