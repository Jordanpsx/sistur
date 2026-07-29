# Módulo: restaurante

Prefixo: `/restaurante` · Blueprint: `app/blueprints/restaurante/routes.py` · Service:
`app/services/receita_service.py` (`ReceitaService`) · Model: `Receita`, `Produto`, `Unidade`
em `app/models/estoque.py` — **não existe `app/models/restaurante.py`**, o schema é
compartilhado com o módulo Estoque.

> **Estado real: entrega só a "Ficha Técnica" (custo de receita/CMV teórico).** O dashboard
> (`GET /`) é um stub — conta produtos `MANUFACTURED` ativos e nada mais. Percentuais de CMV,
> gráficos e DRE estão descritos como trabalho futuro no docstring da rota, não implementados.

---

## Modelo — o schema mora em `app/models/estoque.py`

`Produto.tipo=MANUFACTURED` é o "prato"/item produzido; cada ingrediente dele é uma linha
`Receita`. Ver `docs/estoque/README.md` para o schema completo de `Produto`/`Unidade`.

**`Receita`** (tabela `sistur_receitas`) — a linha da ficha técnica:

| Coluna | Papel |
|---|---|
| `produto_pai_id` | FK → `Produto` (CASCADE) — o prato |
| `produto_filho_id` | FK → `Produto` (RESTRICT) — o ingrediente; não pode ser apagado enquanto usado numa receita |
| `quantidade_liquida` | Quantidade desejada **no prato pronto** (pós-cocção) |
| `fator_rendimento` | Razão peso final/inicial. **>1 ganha volume** (ex.: arroz cru → cozido, 2.5); **<1 perde** (ex.: carne crua → cozida, 0.8) |
| `quantidade_bruta` | `quantidade_liquida / fator_rendimento` — o que de fato é **debitado do estoque** antes do preparo (conceitualmente — ver nota abaixo) |
| `unidade_id`, `observacoes` | — |

`UniqueConstraint(produto_pai_id, produto_filho_id)` — um ingrediente não pode aparecer duas
vezes na mesma receita.

**Sem soft-delete.** Ao contrário de quase todo o resto do sistema (`ativo` ou `deleted_at`),
remover um item de receita é **hard delete** — só o `AuditLog` (tirado como snapshot antes do
delete) preserva o histórico.

---

## `ReceitaService`

| Método | Papel |
|---|---|
| `criar_item(produto_pai_id, produto_filho_id, quantidade_liquida, *, fator_rendimento=1.0, unidade_id=None, observacoes=None, ator_id=None)` | Valida `quantidade_liquida > 0` e `fator_rendimento > 0`; valida os dois produtos existem e estão ativos; rejeita par (pai, filho) duplicado. Calcula `quantidade_bruta` |
| `atualizar_item(receita_id, dados, ator_id=None)` | `dados` aceita `quantidade_liquida`, `fator_rendimento`, `unidade_id`, `observacoes` — parcial. Recalcula `quantidade_bruta` se algum dos dois primeiros mudar |
| `remover_item(receita_id, ator_id=None)` | **Hard delete**, audita antes de apagar |
| `listar_por_produto(produto_pai_id)` | Lista ingredientes da receita, ordenada por nome |
| `calcular_custo_receita(produto_pai_id)` | `Σ(quantidade_bruta × ingrediente.custo_medio)` — leitura, sem auditoria |

Todas as mutações auditam em `module="restaurante"` / `area_slug="restaurante"`, **mesmo o
modelo `Receita` vivendo fisicamente em `app/models/estoque.py`** — quem procurar auditoria de
receita no módulo Estoque não vai achar.

**Custo é sempre o `custo_medio` corrente do ingrediente**, não um snapshot do momento em que a
receita foi montada — se o ingrediente nunca teve entrada de estoque, `custo_medio=0` e o item
contribui silenciosamente `0` ao total (sem erro/aviso).

**Nenhuma dedução real de estoque acontece aqui.** `calcular_custo_receita` é só teórico — não
existe, neste módulo nem em nenhum outro, código que debite `LoteEstoque` quando um prato
`MANUFACTURED` é vendido. CMV real (baseado em consumo de fato) não está implementado.

---

## Rotas

`before_request` aborta `403` se `modulo.restaurante` estiver desligado (exceto super_admin).

| Rota | Permissão | Propósito |
|---|---|---|
| `GET /` | `restaurante.view` | Dashboard stub — só contagem de produtos `MANUFACTURED` ativos |
| `GET /receitas` | `cmv.view` | Lista produtos `MANUFACTURED` com receita; filtro `q` |
| `GET /receitas/<produto_id>` | `cmv.view` | Detalhe: ingredientes, quantidades líquida/bruta, rendimento, custo total |
| `POST /receitas/<produto_id>/item` | `cmv.gerenciar_receitas` | Adiciona ingrediente |
| `POST /receitas/item/<receita_id>/editar` | `cmv.gerenciar_receitas` | Edita quantidade/rendimento |
| `POST /receitas/item/<receita_id>/remover` | `cmv.gerenciar_receitas` | Remove (hard delete) |

Grupo de permissão usado nas rotas de receita é **`cmv`**, não `restaurante` — só o dashboard
stub usa `restaurante.view`. `restaurante.create/edit/delete` estão declarados no catálogo de
permissões mas **nenhuma rota atual os usa** — reservados para o dashboard completo que ainda
não existe.

**Desvio de arquitetura conhecido:** `detalhe_receita` faz query direta ao banco dentro do
blueprint (lista de ingredientes disponíveis e de unidades), em vez de delegar a um service —
contraria a regra de camadas do `.claude/skills/architecture.md` §1. Vale corrigir numa próxima
passada, não é bloqueante.

Sem teste de rota (`tests/blueprints/` não tem `test_restaurante_routes.py`) — gap conhecido.

---

## Permissões

`restaurante: ["view", "create", "edit", "delete"]` (só `view` em uso hoje) ·
`cmv: ["view", "gerenciar_receitas"]` (as duas em uso). Meta-permissão `manage_restaurante`
para delegação — ver `docs/configuracoes/README.md`.

---

## Migration ausente — mesma situação do Estoque

O schema de `Receita`/`Produto` vem da mesma migration ausente descrita em
`docs/estoque/README.md` ("Migration ausente"). As tabelas existem no Postgres do staging, mas
não há `CREATE TABLE` rastreado em `migrations/versions/` — risco de schema drift num ambiente
novo. Ver detalhes lá, não duplicados aqui.

---

## Integração cruzada (e uma que está quebrada)

- **Estoque**: `Produto`, `Unidade`, `TipoProduto` são modelos compartilhados;
  `Produto.custo_medio` (mantido por `EstoqueService`, não por este módulo) alimenta
  `calcular_custo_receita`.
- **Configurações**: master switch `modulo.restaurante` (bool, default `True`) gate o blueprint
  inteiro.
- **Bot / IA — integração quebrada.** `bot_context_service._live_gastronomia()` tenta montar um
  contexto de "cardápio" pro bot WhatsApp a partir de `Receita`, mas referencia atributos que não
  existem no modelo real (`Receita.ativo`, `receita.ingredientes`, `receita.nome`,
  `receita.custo_total`) — levanta `AttributeError` se chamada. Ver detalhe completo em
  "Integração cruzada" de `docs/estoque/README.md`. Não é uma feature em produção, é código morto
  a corrigir ou remover.
- **PDV / Reservas**: nenhuma integração. Não existe conceito de mesa/comanda neste módulo —
  isso não foi construído ainda.

---

## Testes

`tests/services/test_estoque_service.py::TestReceitaService` — `criar_item` (happy path, audit,
ingrediente duplicado, quantidade/rendimento zero), `calcular_custo_receita` com fator de
rendimento. **Sem teste** para `atualizar_item`, `remover_item`, `listar_por_produto` — gap de
cobertura frente à regra de "toda mutação precisa de teste" do
`.claude/skills/architecture.md` §3.
