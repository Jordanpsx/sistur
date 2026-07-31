# Módulo Tarefas — quadro kanban, tarefas pessoais e hierarquia de visibilidade

Prefixo: `/tarefas` · Blueprint: `app/blueprints/tarefas/routes.py` · Service:
`app/services/tarefa_service.py` · Models: `app/models/tarefa.py`

Planning: **2.10** (base + evoluções a–f) e **2.13** (tempo, pessoais, hierarquia a–d).
Catálogo resumido de rotas: `docs/api_catalog.md`.

---

## Princípio de projeto — anti-engessamento

Os vínculos de uma tarefa (**módulo, venue, área, equipe, responsáveis, periodicidade**) são
todos **opcionais e combináveis**, nunca obrigatórios. Uma tarefa pode ser solta, de um módulo,
de um venue, de uma área, de uma equipe ou de responsáveis específicos — **sem ramificar o schema
por "tipo de tarefa"**. Qualquer feature nova deve preservar isso: se a solução exige uma coluna
`tipo` ou uma tabela por variante, provavelmente há um desenho melhor.

---

## Modelos

| Tabela | Papel | Migration |
|---|---|---|
| `sistur_tarefas` | Tarefa: status, prioridade, prazo, vínculos, periodicidade, `pessoal` | `0e21cb1d31aa`, `337b5fe75e92` |
| `sistur_tarefa_responsaveis` | N:N Tarefa ↔ Funcionario | `0e21cb1d31aa` |
| `sistur_tarefa_comentarios` | Comentários com threads (`parent_id`) e soft-delete | `85ed228309bb`, `939b2641c2b6` |
| `sistur_tarefa_checklist_itens` | Subitens marcáveis | `939b2641c2b6` |
| `sistur_tarefa_supervisao` | Árvore de supervisão pessoa-a-pessoa (2.13c) | `538f465d2a01` |
| `sistur_tarefa_nivel` | Nível hierárquico por pessoa (2.13c) | `32755cb40c76` |

### Enums

| Enum | Valores | Nota |
|---|---|---|
| `StatusTarefa` | `ABERTA` · `EM_ANDAMENTO` · `CONCLUIDA` · `CANCELADA` | As três primeiras são as colunas do kanban |
| `PrioridadeTarefa` | `BAIXA` · `NORMAL` · `ALTA` · `URGENTE` | Borda colorida no card; `URGENTE` ganha 🔥 |
| `PeriodoTarefa` | `DIA` · `SEMANA` · `MES` | **Não é recorrência** — ver 2.13a abaixo |
| `NivelTarefa` | `FUNCIONARIO` · `SUPERVISOR` · `GERENTE` · `SOCIO` | Ausência de linha em `sistur_tarefa_nivel` = `FUNCIONARIO` |

---

## Permissões (RBAC)

Grupo `tarefas` em `app/core/permission_catalog.py`:

| Permissão | Uso |
|---|---|
| `tarefas.view` | Acessar o quadro — **escopado** (ver 2.10a) |
| `tarefas.view_all` | Ver o quadro completo, de todas as equipes |
| `tarefas.create` | Criar tarefa |
| `tarefas.edit` | Editar tarefa **e moderar comentários de terceiros** |
| `tarefas.atribuir` | Adicionar/remover responsáveis |
| `tarefas.concluir` | Mudar status (inclui o arrastar-e-soltar do kanban) |
| `tarefas.delete` | Excluir (soft-delete) |

> **`tarefas.view_all` é bypass de escopo de EQUIPE, nunca de privacidade pessoal.**
> Ver "Firewall de tarefas pessoais" abaixo — essa distinção é o eixo do 2.13.

A **árvore de supervisão** (2.13c) fica deliberadamente **fora** deste RBAC: é governada por
`Role.is_super_admin` direto, para não virar mais um item a gerir em Roles.

---

## 2.10a — Isolamento de visibilidade do quadro

Com `tarefas.view` (sem `view_all`), o usuário vê apenas:

1. tarefas de **equipes em que é membro** (`EquipeMembro`);
2. tarefas em que é **responsável** (mesmo de outra equipe);
3. tarefas que ele **criou**.

A policy vive no service (`TarefaService.listar(visor_id=...)` e `visivel_para`), não no
blueprint — o blueprint só decide *se* passa o `visor_id`, conforme o RBAC. `visivel_para` é o
guard de IDOR das mutações: **tarefa fora do escopo responde "não encontrada"**, nunca 403 (não
revela existência).

---

## 2.10b/c — Comentários, threads e checklist

- **Threads estilo Reddit:** `TarefaComentario.parent_id` permite N respostas por comentário.
  `arvore_comentarios()` monta a árvore com **poda**: comentário removido **com respostas
  visíveis** vira placeholder (preserva a ramificação); removido sem respostas some.
- **Moderação:** o autor exclui o próprio comentário; terceiros precisam de `tarefas.edit`.
- **Checklist:** `TarefaChecklistItem` com barra de progresso no modal e chip `n/m` no card.

---

## 2.10f — Menções (`@pessoa`, `#tarefa`, `#i<item>`)

`TarefaService.resolver_mencoes` é a **fonte única** consumida pela notificação **e** pela
renderização — destaque e aviso não podem discordar.

| Sintaxe | Casa | Efeito |
|---|---|---|
| `@nome` | Nome **mais longo** possível (até 5 palavras), senão primeiro **ou** último nome. Sem acento/caixa. | Aviso ao mencionado |
| `#<id>` | Tarefa existente e não deletada | Aviso a responsáveis + criador **da tarefa citada** |
| `#i<id>` | Item de checklist | Link que abre a tarefa dona, ancorada no item |

**Por que "nome mais longo":** nome brasileiro tem partícula. `@Alice Rodrigues de Araujo` casa
inteiro; `@Alice falou que sim` casa só `@Alice` e o resto segue texto comum. A primeira versão
parava em duas palavras e o picker inseria um nome que o render não sabia destacar.

**Segurança e desempenho:**
- O service devolve **segmentos**, nunca HTML — quem escapa é o Jinja, por segmento.
- `arvore_comentarios` monta o índice de nomes **uma vez por thread** (não por comentário).
  Há teste de regressão que falha se o N+1 voltar.
- `arvore_comentarios(tarefa_id, visor_id=...)` **apaga o nome** da tarefa citada quando o leitor
  não pode vê-la — senão uma citação vazaria títulos de quadros de outras equipes.

**Notificação com link âncora:** avisos de menção/resposta gravam
`referencia_tipo='tarefa_comentario'` com o **id do comentário** (não da tarefa). O módulo de
Avisos resolve isso em `/tarefas/?tarefa=<id>&comentario=<id>`; o quadro abre o modal e rola até
o comentário, que pisca. Referência órfã não vira link.

---

## 2.13a — Eixo temporal (dia / semana / mês)

`periodo_tipo` + `periodo_referencia` existiam desde o 2.10 mas nenhuma tela os consumia, e o
form os chamava de "Recorrência". **Não existe motor de recorrência** — nada é gerado
automaticamente. É um **rótulo de balde** ("esta tarefa é da semana de X"), e a UI passou a
chamá-lo de **Periodicidade**.

**Filtro por união, três ramos (2.14g):** a tarefa entra na janela se `periodo_referencia`
**ou** `prazo` cair nela, **ou** se ela **não tiver nenhum dos dois campos**. Só os dois
primeiros ramos esconderiam metade das tarefas — a rotulada como "da semana" mas sem prazo, ou a
que vence na semana mas sem rótulo. O terceiro ramo existe porque uma tarefa sem período **e**
sem prazo não cai em janela nenhuma por definição — sem ele, aplicar qualquer recorte de período
a faz desaparecer do quadro sem ter para onde ir. Medido contra dados reais do staging antes de
corrigir: **3 das 7 tarefas ativas não tinham nenhum dos dois campos** — o bug não era hipotético.

O recorte de período **continua opcional** — só se aplica quando `periodo` é passado na
querystring (via o navegador ‹Semana/Mês› ou por escolha explícita do usuário). Por decisão
explícita, o quadro **não** passou a filtrar por período por padrão ao abrir — isso mudaria o que
todo operador vê ao logar, e ficou fora do escopo desta correção.

Helpers: `TarefaService.janela_periodo(tipo, ref)` → `(inicio, fim, rotulo)` e
`periodo_adjacente(tipo, ref, passo)`. A navegação de mês anda pelas **bordas** do mês, então
avançar a partir do dia 31 não cai em data inválida.

`MES` não exigiu migration: a coluna é `Enum(native_enum=False)` sem CHECK constraint no
Postgres — VARCHAR puro.

---

## 2.13b — Tarefas pessoais

`Tarefa.pessoal` (Boolean, **imutável após criação**).

- `pessoal=True` ⇒ `equipe_id` obrigatoriamente NULL — validado em `criar` **e** em `atualizar`.
  Sem o segundo check, um POST forjado na edição reintroduziria a equipe por baixo do capô.
- *Descartada a derivação* ("sem equipe + só eu como responsável"): bastaria alguém me adicionar
  como responsável para a tarefa virar pública em silêncio.
- **Separação real de superfícies:** o quadro de equipe sempre passa `pessoal=False`; o picker de
  menções `#` idem, **mesmo para quem tem `view_all`**.

**`GET /tarefas/minhas`** renderiza o **mesmo `quadro.html`** com `modo_pessoal=True` — kanban,
arrastar-e-soltar, navegador de período e modal idênticos. Duplicar o quadro faria as duas telas
divergirem na primeira mudança de UI. Os filtros de área/equipe/responsável somem (a tela é de uma
pessoa só); o de período fica. Tarefas de equipe onde o ator é responsável aparecem numa faixa
**abaixo** do kanban — não são dele para arrastar.

---

## 2.14b — Motor de recorrência (`TarefaMolde`)

Service: `app/services/tarefa_molde_service.py` · Tabelas `sistur_tarefa_moldes` e
`sistur_tarefa_molde_checklist_itens` (migration `6fc3807848eb`, que também acrescenta
`Tarefa.molde_id`).

**Molde ≠ ocorrência.** O molde é a receita (editável, pausável); cada `Tarefa` gerada é o
registro daquele período, congelado com seu checklist marcado e seus comentários. É isso que
atende de uma vez "quero uma tarefa nova toda semana" e "quero saber como foi feita a semana
passada" — sem nenhum mecanismo de snapshot: a ocorrência antiga simplesmente continua
existindo.

> **A alternativa descartada** era a tarefa se auto-clonar ao ser concluída. Quebra no caso que
> mais importa: se ninguém conclui a tarefa da semana, a próxima nunca nasce — a recorrência
> morre exatamente quando a equipe está sobrecarregada.

| Decisão | O que o código faz |
|---|---|
| **D30** | Ocorrência cujo período fechou sem conclusão vira `StatusTarefa.EXPIRADA`. Sai do quadro **de graça**, porque `listar()` filtra status por whitelist (`ABERTA`, `EM_ANDAMENTO`), não por blacklist. Continua consultável para o relatório dizer "falhou na semana X". **Só alcança tarefa com `molde_id`** — expirar tarefa avulsa vencida faria trabalho sumir sem ninguém pedir |
| **D31** | Job `tarefas_recorrentes`, cron 00h20. Gera o período **corrente**, não agenda o futuro: auto-curativo (pular uma noite se resolve sozinho na seguinte) e nada aparece antes da semana a que pertence |
| **D32** | `sincronizar_do_ocorrencia(tarefa_id)` sobe os campos de receita da ocorrência para o molde. `prazo`, `status` e checklist marcado **não** sobem — são estado da ocorrência |
| **D33** | `data_fim` opcional (NULL = sem fim) **+** `ativo` como interruptor manual, independente da data: encerrar hoje não deve exigir inventar uma data |
| **D34** | O molde **não tem coluna de responsável**. A ocorrência nasce com `equipe_id` e zero responsáveis; a atribuição individual acontece na tarefa viva |
| **D35** | `pessoal` e `criado_por_id` são herdados, então o firewall do 2.13c vale sem código extra — `pode_ver` resolve tarefa pessoal por `criado_por_id`. Rotina pessoal mantém a invariante `pessoal ⇒ equipe_id NULL` |

**Idempotência é garantia de banco, não de query:** `UniqueConstraint(molde_id,
periodo_referencia)` sobrevive a misfire do APScheduler e a dois workers do Gunicorn (provado
contra o Postgres real, não só SQLite). A constraint alcança de propósito também ocorrência
soft-deletada — regenerar de madrugada uma tarefa que alguém apagou seria desfazer uma decisão
humana em silêncio.

`StatusTarefa.EXPIRADA` **não precisou de migration**: a coluna é `Enum(native_enum=False)` e o
Postgres real não tem CHECK constraint em `sistur_tarefas` (verificado em `pg_constraint`) —
mesmo precedente do `PeriodoTarefa.MES` no 2.13a.

### Mudança de payload em `POST /tarefas/<id>/editar`

Campo novo, opcional: **`update_molde`** (`"1"`/`"true"`/`"on"`). Sem ele, a edição fica só na
ocorrência (caminho 1 do D32). Com ele, e se a tarefa tiver `molde_id`, os campos de receita
sobem para o molde e valem para as próximas ocorrências (caminho 2). Em tarefa avulsa a flag é
ignorada em silêncio — o formulário é o mesmo nos dois casos.

### Guards de regressão

`tests/services/test_tarefa_molde_service.py` (34) e
`TestEdicaoComPropagacaoParaMolde` em `tests/blueprints/test_tarefas_routes.py` (3). Os que
protegem regra de negócio, não implementação: `test_nao_expira_tarefa_avulsa_vencida`,
`test_idempotente_no_mesmo_periodo`, `test_auto_curativo_apos_noite_perdida`,
`test_ocorrencia_antiga_preserva_checklist_e_comentarios`,
`test_ocorrencia_nasce_sem_responsaveis_com_equipe`,
`test_supervisor_ve_ocorrencia_pessoal_do_subordinado`.

### UI da rotina

**Criação é unificada com a de tarefa (2.14d):** não existe tela de "criar rotina". O usuário
abre `+ Nova Tarefa` e marca **“🔁 Repetir esta tarefa”**; o `POST /tarefas/nova` desvia para
`_criar_via_rotina`, que cria o `TarefaMolde` e já materializa a primeira ocorrência. O molde é
detalhe de implementação e não aparece na tela de criação. Ter duas portas obrigava o usuário a
decidir "tarefa ou rotina?" antes de saber o que queria.

Consequências no formulário:

- **A "Periodicidade" manual (2.13a) some quando "repetir" está ligado.** Para tarefa recorrente
  ela é derivada da recorrência; deixar os dois controles na tela seria oferecer o mesmo campo
  duas vezes com nomes diferentes.
- **O toggle só aparece** para quem tem `tarefas.gerenciar_rotinas` **ou** quando a tarefa está
  marcada como pessoal. `_criar_via_rotina` revalida no servidor — esconder é conveniência, não
  segurança.
- **Responsáveis vão para a primeira ocorrência**, não para o molde (D34: a receita nunca congela
  pessoas). Descartar em silêncio o que o usuário digitou seria pior; o texto de ajuda diz que
  valem só para a primeira.
- **Aviso de prazo curto:** rotina semanal criada num sábado faz a primeira ocorrência vencer no
  dia seguinte. Se o período fecha em ≤2 dias, um flash avisa — sem bloquear.
- **Data de início no futuro:** a rotina é criada mas **nenhuma tarefa nasce**. O flash diz isso
  explicitamente em vez de dizer "tarefa criada", que seria mentira — ela não está em quadro nenhum.

| Rota | Permissão | Papel |
|---|---|---|
| `GET /tarefas/rotinas` | `tarefas.view` | **Painel de gestão** do que já existe — não cria |
| `GET+POST /tarefas/rotinas/<id>/editar` | `tarefas.edit` (+ `gerenciar_rotinas` se de equipe) | Edita a receita + mostra o histórico de ocorrências |
| `POST /tarefas/rotinas/<id>/alternar` | `tarefas.edit` (idem) | Encerra/retoma a recorrência (D33) |
| `POST /tarefas/rotinas/<id>/gerar` | `tarefas.edit` | Materializa a ocorrência do período corrente sem esperar o job |

**Permissão nova — `tarefas.gerenciar_rotinas`:** exigida só para rotina de **equipe**. Criar uma
rotina de equipe gera trabalho para outras pessoas toda semana, indefinidamente — ato maior que
criar uma tarefa. Rotina **pessoal** não passa por esse guard e exige apenas `tarefas.create`:
gatear autogerenciamento atrás de uma permissão de coordenação faria o D35 nascer travado para o
funcionário-base. Guardado por `test_cria_rotina_pessoal_sem_gerenciar_rotinas` e
`test_rotina_de_equipe_bloqueada_sem_permissao`.

**Escopo da lista** (`_molde_no_escopo`): rotina pessoal é do dono e de mais ninguém — **nem para
quem tem `tarefas.view_all`**. Mesma lógica do 2.13c estendida à receita: se a ocorrência é
privada, a receita que a gera também é. Rotina de equipe segue o escopo do 2.10a.

**Campos imutáveis após a criação:** `periodo_tipo` (mudar reinterpretaria a janela de todo o
histórico já gerado — uma referência de segunda-feira deixaria de significar "aquela semana") e
`pessoal` (mudaria a regra de privacidade de ocorrências já criadas). A tela os mostra
desabilitados, com a razão escrita.

**Diálogo do D32** aparece no formulário de edição de tarefa **só** quando ela tem `molde_id`:
dois rádios, "Só esta ocorrência" (padrão) e "Esta e as próximas". Sem essa escolha, ou toda
correção vaza para as próximas semanas, ou nenhuma vaza — e os dois padrões estão errados
metade das vezes.

### 2.14e — Streak no painel de rotinas

`TarefaMoldeService.desempenho(molde_ids, limite=8)` devolve as últimas ocorrências de cada
rotina; o painel renderiza `✔ ✔ ✘ ✔`. Transforma o histórico de arquivo em sinal: a pergunta do
gestor não é "o que aconteceu na semana X", é "isto está degradando?".

- **Ordem cronológica crescente** — esquerda é o passado, direita é agora. Lê como linha do tempo.
- **A taxa só conta ocorrências decididas** (concluída ou expirada). Uma ocorrência ainda aberta
  não é falha: o período dela não fechou, e contá-la como erro puniria a rotina por existir.
  `taxa=None` enquanto nada foi decidido — o template omite o percentual em vez de mostrar 0%.
- **Molde sem ocorrência devolve entrada vazia, não ausente.** O template faz
  `desempenho.get(m.id)`; faltar a chave apagaria o bloco inteiro em vez de mostrar "nenhuma
  ocorrência ainda".
- **Uma query para todas as rotinas da tela**, com `selectinload(checklist_itens)` — sem o eager
  load, montar o `n/m` de cada quadradinho dispararia uma query por ocorrência, que é o N+1 de
  volta um nível abaixo. Guardado por `test_sem_n_mais_1_com_varias_rotinas` (≤3 queries para 6
  rotinas).

**Armadilha do checklist-modelo:** o textarea junta os itens com `join('\n')`. Se o Jinja
emitisse a barra-n literal, reabrir e salvar a rotina colapsaria o checklist num item só — falha
que só apareceria na *segunda* edição. Guardado por
`test_checklist_modelo_faz_round_trip_pela_tela`.

---

## 2.14f — Acerto de contas (triagem não-bloqueante)

`TarefaService.pendencias_acerto_de_contas(visor_id, pessoal, dias_rotina=14)` alimenta uma
faixa expansível (`<details class="ac-faixa">`) no topo do quadro — **nunca um modal**. A equipe
abre o dia mesmo com pendência acumulada; a faixa informa, não bloqueia.

Duas categorias, tratadas diferente por decisão explícita do usuário:

| Categoria | Origem | Ação |
|---|---|---|
| **Avulsas vencidas** (`molde_id IS NULL`, prazo no passado, ainda aberta) | Nunca teve receita — não há job que resolva sozinho | **Estender** (novo prazo) ou **Descartar** (motivo obrigatório) |
| **Rotinas que falharam recentemente** (`EXPIRADA`, `molde_id` presente) | O job já resolveu (D30/D31) — a próxima ocorrência já nasceu | Só informa. Oferecer estender/descartar numa ocorrência que a rotina já substituiu confundiria sobre qual tarefa está valendo |

**"Recente" para rotinas** usa `Tarefa.atualizado_em` (não uma coluna de "quando expirou", que
não existe) comparado a `hoje - dias_rotina`. Sem essa janela o painel viraria um segundo
histórico — esse já existe no streak do painel de rotinas (2.14e).

**`estender_prazo`** e **`descartar`** recusam tarefa com `molde_id` (`ValueError`): mexer no
prazo de uma ocorrência que a rotina já substituiu não a devolve ao quadro ativo, porque quem
está lá é a ocorrência nova. `descartar` marca `CANCELADA` (não deleta — fica no histórico e nos
relatórios) e grava a justificativa como comentário via `TarefaService.comentar` — "por que isto
não vai ser feito" é informação, não deve desaparecer.

**Escopo:** cada superfície passa seu próprio contexto — `quadro()` chama com
`pessoal=False` e o `visor_id` do 2.10a; `minhas_tarefas()` chama **sempre** com o próprio
`ator_id` e `pessoal=True`, nunca `_visor_id()` (que pode ser `None` com `view_all`) — acerto de
contas pessoal é do dono, não um bypass de privacidade (D28/D29).

**Guard de regressão que capturou um caso real:** um teste pré-existente do recorte de período
(2.13a) assumia que uma tarefa fora da janela "não aparece na tela" — mas ela deveria continuar
aparecendo na faixa de acerto de contas, que **não usa** o filtro de período (vencida é vencida,
não importa que semana o navegador está mostrando). O teste foi reescrito para checar
especificamente o card do kanban (`<p class="kb-titulo">`), não a página inteira.

---

## 2.10e — Seletor proeminente de quadro por equipe

No quadro de equipe (`modo_pessoal=False`), o filtro de equipe deixou de ser o `<select>`
discreto ao lado de área/responsável e virou uma barra de abas roláveis (`kb-equipes-nav`) logo
abaixo do cabeçalho — a equipe atual fica visível sem precisar abrir um dropdown. Persiste na
URL via `equipe_id`, como antes; os links preservam `area_id`/`responsavel_id`/`periodo`/`ref`
ativos. A lista de abas é a mesma `equipes` já escopada pelo backend (só as equipes do usuário,
a menos que ele tenha `tarefas.view_all`) — nenhuma mudança de escopo, só de apresentação.

Como a equipe saiu do `<form>` de filtros, um `<input type="hidden" name="equipe_id">` carrega o
valor ativo quando o usuário troca área/responsável/período pelo form, para não perder o filtro
de equipe ao submeter. Em "Minhas Tarefas" a barra não aparece — equipe não é filtro ali.

---

## 2.13c — Hierarquia de visibilidade (árvore de supervisão)

> **Exclusiva de Tarefas.** Não é RBAC, não toca `Role`/`RolePermission`, e não substitui o escopo
> por equipe do 2.10a. Governa **apenas** a visibilidade de tarefas pessoais.

**Por que não `Role.nivel`:** `Role` é compartilhado — duas pessoas com o mesmo cargo mas áreas
diferentes ficariam presas ao mesmo escopo, e qualquer coisa pendurada em `RolePermission` toca o
RBAC que os outros módulos leem.

**Aresta** (`sistur_tarefa_supervisao`, `funcionario_id` único). Validada em
`TarefaService.definir_supervisor`:

- `supervisor_id != funcionario_id`; ambos ativos;
- funcionário **não** pode ter nível `SOCIO` (Sócio não reporta a ninguém);
- `nivel(supervisor)` **estritamente maior** que `nivel(funcionario)`;
- **mesma área só quando o subordinado é `FUNCIONARIO`** — Supervisor↔Gerente e Gerente↔Sócio não
  exigem área igual, porque Gerência acompanha várias áreas por natureza do cargo. É esta checagem
  — não a ordem de nível — que isola a árvore por área **na base**;
- sem ciclo (sobe a cadeia a partir do novo supervisor).

Reatribuir substitui (audita como `update`), não duplica. Promover alguém a `SOCIO` **remove
automaticamente** a aresta que ele tivesse.

### Firewall de tarefas pessoais (D28/D29)

`TarefaService.pode_ver_tarefas_pessoais(observador_id, alvo_id)` é a fonte única:

```
vejo as tarefas pessoais de F  ⟺
      F == eu
   ou meu nível == SOCIO                    (bypass por nível, não por aresta)
   ou F está no meu SUBGRUPO na árvore       (descendente, transitivo)
```

> **`is_super_admin` propositalmente NÃO entra nesta regra.** Acesso de sistema não confere acesso
> a conteúdo pessoal ou estratégico. Um super_admin sem nível `SOCIO` vê exatamente o que um
> funcionário comum veria. Validado ao vivo no staging contra a conta super_admin real.

Dois guards distintos no service, consumidos pelo blueprint:

| Função | Responde |
|---|---|
| `pode_ver(tarefa_id, funcionario_id, visor_id)` | Compõe escopo de equipe (2.10a) + firewall pessoal |
| `pode_gerenciar(tarefa_id, funcionario_id)` | **Só o dono** gerencia tarefa pessoal (D25) |

| Ação sobre tarefa pessoal | Dono | Acima na árvore | `SOCIO` | Outros |
|---|---|---|---|---|
| Ver (`/detalhe`), comentar | ✅ | ✅ | ✅ | ❌ |
| Criar / editar / status / excluir / checklist | ✅ | ❌ | ❌ | ❌ |

**Desempenho:** `mapa_supervisao()` e `mapa_niveis()` carregam tudo em 1 query cada;
`supervisiona()` sobe a cadeia em Python — sem CTE recursiva, sem N+1 por verificação.

### Administração da árvore

`GET /tarefas/supervisao` (+ `POST .../nivel`, `.../definir`, `.../<id>/remover`) — restrito a
`Role.is_super_admin`. Quem **configura** a estrutura é distinto de quem **lê** o conteúdo que ela
protege: o super_admin monta o organograma mas continua bloqueado do conteúdo pessoal.

---

## 2.13d — Histórico por colaborador

Vive no `RelatorioService` (ver `docs/relatorios/README.md`), não neste módulo — reaproveita
preview, PDF, auditoria de export e análise por IA da Central de Relatórios.

---

## Testes

| Arquivo | Cobre |
|---|---|
| `tests/services/test_tarefa_service.py` | CRUD, responsáveis, status, comentários/threads, menções, checklist, período, árvore de supervisão, níveis, `pode_ver`/`pode_gerenciar` |
| `tests/blueprints/test_tarefas_routes.py` | Escopo do quadro, guards de IDOR, modal, menções no HTML, tela de supervisão, superfícies separadas, paridade do kanban pessoal |
| `tests/blueprints/test_avisos_link.py` | Link do aviso de menção para o comentário exato |

Guards de regressão que valem conhecer antes de mexer:

- `test_custo_em_queries_nao_cresce_com_o_numero_de_comentarios` — falha se o N+1 das menções voltar.
- `test_superadmin_sem_nivel_socio_nao_tem_bypass` — falha se alguém "consertar" o firewall
  adicionando `is_super_admin` à regra.
- `test_view_all_nao_bypassa_pessoal_alheia` — falha se `view_all` passar a furar privacidade.
