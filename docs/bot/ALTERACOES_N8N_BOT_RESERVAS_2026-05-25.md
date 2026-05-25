# Alteracoes no n8n para Bot de Reservas - 2026-05-25

Este documento registra as alteracoes feitas diretamente no workflow n8n
`m4h5xorITt76jx8j` ("Sistur Bot flow") durante a sessao de polimento do bot de
reservas. As alteracoes foram aplicadas via SQL direto no banco Postgres do n8n
porque a UI de publicacao nao estava disponivel no momento.

## Contexto

O catalogo completo de itens (fontes, categorias e todos os precos) era injetado
no contexto de toda mensagem. Isso causava:

- aumento desnecessario de tokens;
- confusao entre "2 pessoas" e "2 itens" como churrasqueira;
- alucinacao de descricoes comerciais pelo LLM.

A solucao foi remover o catalogo do contexto estatico e criar uma tool de consulta
sob demanda.

## Nova Tool: `ConsultarItensReserva`

### Parametros da tool

```json
{
  "name": "ConsultarItensReserva",
  "type": "toolCode",
  "parameters": {
    "name": "ConsultarItensReserva",
    "schemaType": "manual",
    "specifyInputSchema": true,
    "description": "Consulta os itens disponíveis para reserva em uma categoria. Use quando o cliente perguntar quais opções existem para uma categoria.",
    "inputSchema": {
      "type": "object",
      "properties": {
        "category_name": {
          "type": "string",
          "description": "Nome da categoria (ex: Day Use, Camping)"
        },
        "source_name": {
          "type": "string",
          "description": "Nome do local/venue (ex: Cachoeira). Opcional."
        }
      },
      "required": ["category_name"]
    }
  }
}
```

### Logica JavaScript da tool

```javascript
const query = $input.first().json;
const apiKey = $credentials.sisturBotApi.apiKey;
const baseUrl = 'http://sistur-flask:5000/api/v1/bot/items';

const parts = [];
if (query.category_name) parts.push('category_name=' + encodeURIComponent(query.category_name));
if (query.source_name)   parts.push('source_name='   + encodeURIComponent(query.source_name));
const qs = parts.length ? '?' + parts.join('&') : '';

const resp = await $http.request({
  method: 'GET',
  url: baseUrl + qs,
  headers: { 'X-Bot-Api-Key': apiKey }
});

const items = (resp.data && resp.data.items) ? resp.data.items : [];

const entry_tickets = items.filter(i => i.is_entry_ticket);
const additional_items = items.filter(i => !i.is_entry_ticket);

return {
  entry_tickets,
  additional_items,
  instrucao: (
    'entry_tickets sao ingressos/pessoas — use people_count para representar ' +
    'quantidade de pessoas, NAO use items[]. ' +
    'additional_items sao recursos fisicos (churrasqueira, barraca, colchao, lenha, ' +
    'atividades) — use items[] para esses.'
  )
};
```

### Conexao com o AI Agent

A tool foi conectada ao no `AI Agent` via conexao do tipo `ai_tool`:

```json
"ConsultarItensReserva": {
  "ai_tool": [[{"node": "AI Agent", "type": "ai_tool", "index": 0}]]
}
```

## Instrucao Adicionada ao Prompt de Normalizacao

O no `Data Normalization (context)` teve seu prompt atualizado para incluir:

```
Quando o cliente perguntar quais opcoes existem para uma categoria (ex: "o que
tem no Camping?"), use ConsultarItensReserva antes de responder. Nunca invente
descricoes ou precos de itens sem consultar a tool primeiro.
```

## Como Aplicar Mudancas Diretas no n8n

Quando a UI de publicacao falha com violacao de FK, o fluxo correto e:

1. Editar o JSON de nodes/connections no Python ou editor de texto.
2. Fazer upload via `docker cp` para o container Postgres.
3. Aplicar com `psql -f update.sql`.
4. Sincronizar versoes:

```sql
INSERT INTO workflow_history (
  "versionId", "workflowId", authors, "createdAt", "updatedAt",
  nodes, connections, name, autosaved
)
SELECT "versionId", id, 'Jordan Machado', NOW(), NOW(),
  nodes::jsonb, connections::jsonb, name, false
FROM workflow_entity
WHERE id = 'm4h5xorITt76jx8j'
ON CONFLICT DO NOTHING;

UPDATE workflow_published_version
SET "publishedVersionId" = (
  SELECT "versionId" FROM workflow_entity WHERE id = 'm4h5xorITt76jx8j'
), "updatedAt" = NOW()
WHERE "workflowId" = 'm4h5xorITt76jx8j';

UPDATE workflow_entity
SET "activeVersionId" = "versionId"
WHERE id = 'm4h5xorITt76jx8j';
```

5. Reiniciar o n8n: `docker compose -f /root/apps/n8n-production/docker-compose.yml restart n8n`
6. Confirmar no log de inicializacao: `Activated workflow "Sistur Bot flow"`.

## Erros Comuns Encontrados

### Tool com espaco no nome

O n8n nao aceita espacos no campo `name` de uma tool. O nome deve ser
alfanumerico sem espacos: `ConsultarItensReserva`, nao `Consultar Itens Reserva`.

### `schemaType` ausente

Sem `"schemaType": "manual"`, o n8n usa schema automatico e o input chega como
`{"some_input": "valor"}` em vez dos campos definidos. Sempre incluir
`"schemaType": "manual"` e `"specifyInputSchema": true` explicitamente.

### `URLSearchParams` nao definido

O runtime JS do n8n nao tem `URLSearchParams`. Montar query string manualmente
com array de partes e `.join('&')`.

### Double-encoding JSON no SQL

Ao usar `json.dumps()` em Python para gerar o SQL, o JSON fica com escapes duplos.
Escrever o JSON em arquivo e usar `pg_read_file()` na query SQL evita o problema.
