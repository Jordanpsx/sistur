# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

# Módulo: estoque

Prefixo: `/estoque` · Blueprint: `app/blueprints/estoque/routes.py` · Services:
`app/services/estoque_service.py` (`ProdutoService`, `CategoriaProdutoService`,
`LocalArmazenamentoService`, `EstoqueService`) · Models: `app/models/estoque.py`

> **Estado real do módulo: só entrada de estoque está implementada.** Saída/venda/ajuste/
> transferência (`TipoTransacao.OUT/SALE/LOSS/ADJUST/TRANSFER`) e o modelo `PerdaEstoque` existem
> no schema mas **não têm nenhum service ou rota** — não trate como funcionalidade disponível.

---

## Fonte de verdade do estoque: lotes, não um contador

`Produto` **não tem campo `estoque_atual`**. O saldo disponível é sempre derivado somando
`LoteEstoque.quantidade` onde `status=ativo` — por convenção em cada query, não por constraint
de banco. Ver docstring do módulo em `app/models/estoque.py`.

---

## Migration ausente — schema existe no banco, não tem migration rastreada

**Não existe nenhum arquivo em `migrations/versions/` que crie as tabelas de Estoque**
(`sistur_produtos`, `sistur_receitas`, `sistur_lotes_estoque`, `sistur_transacoes_estoque`,
`sistur_categorias_produto`, `sistur_unidades`, `sistur_conversoes_unidade`,
`sistur_perdas_estoque`). Confirmado por `flask db current` no staging real: revisão atual é
`337b5fe75e92`, e essas tabelas não aparecem em nenhuma migration da cadeia — mas **as tabelas
existem de fato no Postgres do staging** (confirmado via inspeção do schema ao vivo).

**Origem provável:** uma migration (`e6591127a3b9_add_estoque_and_restaurante_models.py`) foi
adicionada e revertida no mesmo dia (commits `c15ee4e` → `dd7d2c5`), mas as tabelas
aparentemente já tinham sido criadas antes do revert (ou via `db.create_all()` em algum
momento) e nunca foram derrubadas do banco.

**Por que isso importa, não é só curiosidade histórica:** não é uma "ghost revision" (não há
nada em `alembic_version` apontando pra arquivo inexistente — `flask db current` funciona
normal). O risco real é **schema drift silencioso**: um ambiente novo (disaster recovery, nova
máquina de dev, CI do zero) que rodar `flask db upgrade` a partir de um banco vazio **não vai
criar essas tabelas**, porque não existe `CREATE TABLE` rastreado pra elas. Antes de confiar
neste módulo em qualquer ambiente novo, gere e aplique a migration que falta.

---

## Modelos

### Enums

`TipoProduto`: `RAW` · `RESALE` · `MANUFACTURED` · `RESOURCE`
`TipoTransacao`: `IN` · `OUT` · `SALE` · `LOSS` · `ADJUST` · `TRANSFER` (só `IN` tem código real)
`StatusLote`: `ativo` · `esgotado` · `vencido` · `bloqueado`
`TipoLocal`: `almoxarifado` · `freezer` · `geladeira` · `prateleira` · `outro`
`TipoUnidade`: `dimensional` · `unitaria`
`MotivoPerdaEstoque`: `vencido` · `erro_producao` · `avariado` · `divergencia_inventario` ·
`outro` (enum sem uso — ver `PerdaEstoque`, abaixo)

### Tabelas

| Tabela | Papel | Observação |
|---|---|---|
| `CategoriaProduto` | Categoria de produto | `nome` unique; **sem campo `ativo`** — não tem soft-delete |
| `Unidade` | Unidade de medida | `simbolo` unique; `is_sistema=True` = protegida (comentário no código, não há nenhum método de deletar `Unidade` que a checagem se aplicaria) |
| `ConversaoUnidade` | Fator de conversão entre unidades | `produto_id` NULL = conversão global. **Sem service** — modelo existe, não é usado |
| `LocalArmazenamento` | Local físico de armazenamento | Hierárquico via `parent_id` (auto-FK). **Sem `atualizar`/`desativar` no service** — só `criar`/`listar`, apesar do modelo ter `ativo` |
| `Produto` | Item de estoque/venda/receita | Ver campos abaixo |
| `LoteEstoque` | **Fonte de verdade do saldo.** Um lote por entrada | FEFO por `data_validade` |
| `TransacaoEstoque` | Ledger append-only | Docstring: "nenhuma linha deve ser editada ou deletada" — convenção, sem trigger de banco que garanta |
| `Receita` | Item de ficha técnica (ingrediente↔produto pai) | Documentado em `docs/restaurante/README.md` — o modelo mora aqui, o service/rotas moram lá |
| `PerdaEstoque` | Registro de perda | **Modelo sem service nem rota** — desenhado, não implementado |

**`Produto`** — colunas relevantes: `nome`, `sku` (unique nullable — vários produtos sem SKU são
permitidos; só SKUs preenchidos entram na checagem de duplicata), `codigo_barras`,
`categoria_id`, `tipo` (default `RESALE`), `unidade_base_id`, `resource_parent_id` (auto-FK,
agrupamento conceitual — ex.: "Arroz" como pai de vários SKUs de arroz; sem lógica de estoque
própria de RESOURCE hoje), `custo_medio` (recalculado a cada entrada, ver abaixo),
`preco_venda`, `estoque_minimo`, `is_perecivel`, `ativo`.

---

## `ProdutoService`

| Método | Papel |
|---|---|
| `criar(nome, tipo, ...)` | Valida `tipo` (converte string→enum, erro lista os valores válidos), rejeita SKU duplicado (só se SKU preenchido) |
| `atualizar(produto_id, dados, ator_id=None)` | Whitelist de campos; rejeita colisão de SKU (exceto o próprio) |
| `desativar(produto_id, ator_id=None)` | Soft-delete (`ativo=False`) |
| `buscar_por_id(produto_id)` | `ValueError` se não achar **ou se inativo** — inativo é tratado como "não encontrado" |
| `listar(apenas_ativos=True, tipo=None, categoria_id=None, q=None)` | `q` faz `ilike` em nome e SKU |

## `CategoriaProdutoService` / `LocalArmazenamentoService`

CRUD simples, auditado. `CategoriaProdutoService` rejeita nome duplicado; sem soft-delete (ver
acima). `LocalArmazenamentoService` só tem `criar`/`listar` — sem editar/desativar apesar do
modelo suportar.

## `EstoqueService`

| Método | Papel |
|---|---|
| `registrar_entrada(produto_id, local_id, quantidade, unidade_id, custo_unitario, ator_id=None, *, codigo_lote=None, ...)` | Valida `quantidade > 0`, produto e local ativos. Gera `codigo_lote` automático (`ENT-{DDMMYYHHMMSS}-{produto_id}`) se omitido. Cria `LoteEstoque` **e** `TransacaoEstoque(tipo=IN)`. Chama `_recalcular_custo_medio`. `chave_nfe` existe no service mas **não é exposto no formulário da rota** |
| `_recalcular_custo_medio(produto)` *(privado)* | Média ponderada **recalculada do zero** a cada entrada, sobre todos os lotes ativos com `quantidade > 0`: `Σ(qtd × custo) / Σqtd`. Sem lotes ativos = no-op silencioso (custo_medio antigo fica) |
| `consultar_estoque_por_produto(produto_id)` | Lotes ativos com saldo, ordem FEFO (`data_validade` asc, nulls last, depois `data_entrada` asc) |
| `consultar_estoque_por_local(local_id)` | Lotes ativos com saldo naquele local, join com produto ativo |

FEFO aqui é **só ordenação de apresentação** — não existe nenhum método de "consumir estoque"
que de fato pegue o lote mais antigo primeiro, porque não há saída implementada ainda.

---

## Rotas

Todas atrás de `before_request` que aborta `403` se `modulo.estoque` estiver desligado
(exceto `is_super_admin`, evita lockout).

| Rota | Permissão | Propósito |
|---|---|---|
| `GET /` | `estoque.view` | Dashboard: contagem de produtos/categorias/locais ativos |
| `GET /produtos` | `estoque.view` | Lista com filtros `q`, `tipo`, `categoria_id` |
| `GET+POST /produtos/novo` | `estoque.create` | Cadastro |
| `GET+POST /produtos/<id>/editar` | `estoque.edit` | Edição |
| `POST /produtos/<id>/desativar` | `estoque.delete` | Soft-delete |
| `GET /categorias` | `estoque.view` | Lista + form inline |
| `POST /categorias/nova` | `estoque.create` | Cria |
| `GET /locais` | `estoque.view` | Lista + form inline |
| `POST /locais/novo` | `estoque.create` | Cria |
| `GET /view` | `estoque.view` | Visão de estoque por `local_id` ou `produto_id` |
| `GET+POST /entrada` | `estoque.registrar_entrada` | Registro de entrada em lote — ação distinta de `create`/`edit`/`delete` no catálogo de permissões |

Sem teste de rota (`tests/blueprints/` não tem `test_estoque_routes.py`) — gap conhecido.

---

## Permissões

`estoque: ["view", "create", "edit", "delete", "registrar_entrada"]`. Meta-permissão de RBAC:
`manage_estoque` (delegação de gerenciamento de permissões do módulo — ver `docs/configuracoes/README.md`).

---

## Integração cruzada (e uma que está quebrada)

- **Restaurante**: `Produto`, `Unidade`, `TipoProduto` (modelo) e `ProdutoService` são
  reaproveitados por `restaurante` para as fichas técnicas de produtos `MANUFACTURED`. Ver
  `docs/restaurante/README.md`.
- **Auditoria**: mutações de `Produto`/`Categoria`/`Local`/`Entrada` auditam em
  `module="estoque"`; mutações de `Receita` (mesmo arquivo de model) auditam em
  `module="restaurante"` — quem procurar auditoria de receita em `estoque` não vai achar.
- **Bot / IA (`bot_context_service._live_gastronomia`) — integração quebrada, não confiar.**
  Essa função consulta `Receita.ativo`, `receita.ingredientes`, `receita.nome`,
  `receita.custo_total` e `LoteEstoque.quantidade_atual` — **nenhum desses atributos existe** nos
  modelos reais (`Receita` não tem `ativo`/`nome`/`ingredientes`/`custo_total`; a coluna real de
  `LoteEstoque` é `quantidade`, não `quantidade_atual`). Se essa função for chamada, levanta
  `AttributeError`. Parece código escrito contra um desenho conceitual anterior (receita como
  item de cardápio, não como linha de ficha técnica) e nunca atualizado. Não documentar isso como
  integração funcionando — é candidato a correção, não a feature ativa.

---

## Testes

`tests/services/test_estoque_service.py` — `ProdutoService` (criar/atualizar/desativar, cada um
com happy path + audit + inválido + não-encontrado), `CategoriaProdutoService` (criar, nome
duplicado), `EstoqueService.registrar_entrada` (cria lote, cria transação, recalcula custo médio,
audita, quantidade zero, produto inexistente). `ReceitaService` também testado aqui (ver
`docs/restaurante/README.md`).

**Gaps conhecidos:** sem teste de rota para nenhum endpoint deste blueprint.
