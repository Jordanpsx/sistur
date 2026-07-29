# Módulo Relatórios — Central de Relatórios do RH

Prefixo: `/rh/relatorios` · Blueprint: `app/blueprints/relatorios/routes.py` · Services:
`app/services/relatorio_service.py` (dados) e `app/services/relatorio_ia_service.py` (análise) ·
Templates: `app/templates/rh/relatorios/`

Planning: **2.6** (Caminho A — PDF estruturado; Caminho B — enriquecido por IA) e **2.13d**
(histórico por colaborador). Catálogo resumido: `docs/api_catalog.md`.

---

## Arquitetura

**Somente leitura, sem migration.** `RelatorioService` não muta nada e não recalcula regra de
negócio: cada builder **reaproveita os services existentes** (`RHService`, `EscalaService`,
`OrganizacaoService`, `TarefaService`) e devolve um dict pronto para o template.

**Preview e PDF renderizam o mesmo template.** O que aparece na tela é exatamente o que sai no
PDF — não há dois caminhos de renderização para divergirem. Os templates são autocontidos
(CSS inline, sem fontes externas, sem JS, sem rede), exigência do WeasyPrint.

> Os templates de PDF são a **exceção** à regra de `var(--primary)` do design system: usam hex
> fixos porque são documentos impressos, não UI viva. Mesmo padrão do `folha_ponto_pdf.html`.

---

## Permissões (RBAC)

Grupo `relatorios`:

| Permissão | Uso |
|---|---|
| `relatorios.view` | Central + preview em tela |
| `relatorios.view_all` | Remove a restrição de escopo por área/equipe |
| `relatorios.imprimir` | Baixar o PDF (distinto de só pré-visualizar) |

**Escopo:** sem `view_all`, `area_id` fica restrito à própria área do ator e `equipe_id` às
equipes das quais ele é membro (`EquipeMembro`). Fora do escopo → `404`.

---

## Rotas

| Rota | Auth | Papel |
|---|---|---|
| `GET /rh/relatorios/` | `view` | Central: tipo + filtros + período → preview ou PDF |
| `GET /rh/relatorios/preview` | `view` | Renderiza em HTML (não audita — é só visualização) |
| `GET /rh/relatorios/pdf` | `imprimir` | Gera o PDF via WeasyPrint; audita `AuditAction.export` |

`tipo` inválido → `400`. Período inválido (fim antes do início, ou acima de **62 dias**) → flash +
redirect. O teto de 62 dias evita relatório gigante travando o WeasyPrint ou virando exportação
disfarçada.

---

## Tipos de relatório

| Tipo | Conteúdo | Params extras |
|---|---|---|
| `funcionarios_ativos` | Roster do dia: ativo / de folga / escalado | `data`, `area_id` |
| `folgas` | Folgas dia a dia no período | `data_inicio`, `data_fim`, `area_id` |
| `escala` | Escala publicada, agrupada por dia | `data_inicio`, `data_fim`, `area_id`, `equipe_id` |
| `equipe` | **Flagship:** agenda, composição, custo de diaristas, tarefas concluídas, observações | `equipe_id`, `data_inicio`, `data_fim` |
| `colaborador` | Histórico de uma pessoa (2.13d) | `funcionario_id`, `data_inicio`, `data_fim` |

### `equipe` — nota sobre o custo de diaristas

Calcula por **membros da equipe** (dias `NORMAL` na escala × `valor_diaria`), que é um eixo de
partição diferente do `CustoOperacionalService` (por **área**, 2.5). Por isso é lógica própria
aqui, não reúso — as duas respondem perguntas distintas. Diarista sem `valor_diaria` cadastrado
aparece numa lista à parte, fora do total, em vez de ser silenciosamente somado como zero.

### `colaborador` (2.13d) — duas camadas de permissão

Fecha a metade que faltava do D23: o supervisor já **via** as tarefas pessoais do subordinado
(2.13c), mas não tinha onde ver *o que ele fez*.

1. **Sobre quem posso relatar** (`_colaborador_no_escopo`, no blueprint): eu mesmo,
   `relatorios.view_all`, minha própria área, ou alguém do meu **subgrupo** na árvore de
   supervisão — que pode ser de outra área, quando sou Gerente. Fora disso → `404`.
2. **Se as tarefas pessoais dele entram** (no service, via
   `TarefaService.pode_ver_tarefas_pessoais`). **Passar no guard 1 não implica ver conteúdo
   pessoal.**

> **Omissão é declarada, não silenciosa.** Quando as pessoais não entram, o dict traz
> `pode_ver_pessoais=False` e o documento exibe um **aviso destacado**. Sem isso, o leitor
> concluiria que a pessoa não tem tarefas pessoais nenhuma — leitura errada e injusta com ela.
> O resumidor da IA recebe o mesmo flag, pelo mesmo motivo.

Tarefas de **equipe** entram sempre: são operacionais e já visíveis no quadro para quem alcança o
relatório.

---

## Caminho B — Análise por IA (opcional)

Query param `ia=1` em `preview`/`pdf` acrescenta a seção **"Análise (Gerada por IA)"** ao final do
mesmo documento — sem rota separada.

`RelatorioIAService.gerar_analise(tipo, dados, ator_id=...)` resume o **mesmo dict** que o
Caminho A já calculou (nomes em vez de objetos SQLAlchemy) e chama `LLMService.completar` com
`modulo="relatorios_ia"` no log de uso.

**A IA só interpreta números prontos — nunca recalcula nem inventa.** O prompt-sistema é explícito
sobre isso, e o contexto leva os agregados já fechados.

**Guardrails herdados do `LLMService` (A6):** kill switch `ia.habilitado`, timeout e limite de
tokens não são reimplementados aqui. Se a IA estiver desligada ou sem chave, **o relatório é
servido normalmente** (`200`), apenas sem a seção, com uma mensagem curta no lugar — uma falha de
IA não pode derrubar o documento.

**Sem permissão nova:** a análise só narra dados que já passaram pelo guard de
`relatorios.view`/`view_all`. O PDF grava `com_analise_ia` (bool) no `new_state` do
`AuditAction.export`.

---

## Testes

| Arquivo | Cobre |
|---|---|
| `tests/services/test_relatorio_service.py` | Os cinco builders: happy path, validação de período, escopo por área/equipe, custo de diaristas, e as duas camadas do `colaborador` |
| `tests/services/test_relatorio_ia_service.py` | Resumidores, kill switch, ausência de chave, happy path com o cliente OpenAI mockado |
| `tests/blueprints/test_relatorios_routes.py` | Gate de permissão, content-type do PDF, audit de export, guards de escopo, `?ia=1` |
