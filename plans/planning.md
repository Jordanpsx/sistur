# Plano de Ação — Evolução do SISTUR

> Documento de planejamento. Registra os dois objetivos macro, decompõe cada
> demanda em mudanças concretas de arquitetura (models / services / blueprints /
> migrations / UI) e propõe um faseamento.
>
> **Escopo:** todo desenvolvimento ocorre em `sistur-teste` (branch `develop`).
> `sistur-python` é produção — não tocar. (ver [[feedback_sistur_workflow]])
>
> **Regras inegociáveis que todo item abaixo deve respeitar** (`.claude/skills/`):
> - **Auditoria** — toda mutação chama `AuditService` (`architecture.md`).
> - **Camadas** — lógica de negócio só em `app/services/` (sem imports Flask); blueprints só fazem HTTP.
> - **Testes** — todo método novo de service tem teste pytest (happy path + audit + erro) (`test-service.md`).
> - **Migrations** — container sem mount: rebuild → `flask db migrate` → `docker cp` o arquivo → `upgrade` → commit (`migration.md`).
> - **UI** — templates mobile-first (375px), `var(--primary)`, touch targets ≥ 44px (`ui-review.md`).
> - **Docstrings** — Google-style pt-BR em métodos públicos de service e rotas.
> - **API** — todo endpoint documentado em `docs/api_catalog.md` + `docs/<modulo>/README.md`.

> **Segurança de credenciais sensíveis:** tokens/API keys não devem ser adicionados como
> `SystemSetting` comum em texto puro. A partir desta fase, credenciais como OpenAI, Mercado Pago,
> Chatwoot, SMTP e webhooks devem migrar para um cofre interno (`SecretService`) com valor
> criptografado no banco, chave mestra fora do banco (`SISTUR_SECRETS_KEY`), UI mascarada,
> permissão específica e auditoria sem registrar valores brutos.

---

## Objetivo 1 — Integração de IA dentro do SISTUR

Hoje a IA vive **fora** do Sistur (workflow n8n + **OpenAI/GPT** consumindo a Bot API —
nós `lmChatOpenAi` no workflow `m4h5xorITt76jx8j`; a doc legada que cita "Gemini" está desatualizada).
A meta aqui é trazer um assistente de IA **para dentro** do Sistur, usado pelo
operador no painel — começando por leitura e culminando no CRUD assistido do Bot Intelligence.

> ### ⚠️ Princípio arquitetural (inegociável): IA **nativa**, NÃO um fluxo n8n
>
> Esta IA **não** é um workflow no n8n e **não** depende de orquestrador externo, webhook ou da Bot API
> HTTP. Ela roda **dentro do próprio processo Flask do Sistur**, como código Python (`LLMService` em
> `app/services/`), chamando a OpenAI diretamente e invocando os *services* internos **no mesmo processo**
> (chamada de função Python, não chamada HTTP).
>
> | | Bot WhatsApp (já existe) | IA do Sistur (este plano) |
> |---|---|---|
> | Onde roda | n8n (processo externo) | **Dentro do Flask do Sistur** |
> | Orquestração | Workflow visual n8n | **Código Python** (services) |
> | Acesso aos dados | Via Bot API HTTP | **Chamada direta aos services** (in-process) |
> | Gatilho | Mensagem do WhatsApp | **Operador no painel do Sistur** |
> | Chave OpenAI | Do bot | **Chave própria do Sistur** (D1) |
>
> O n8n continua dono do canal WhatsApp; a IA do Sistur é uma capacidade interna do ERP, independente.

### 1.1 — Adicionar a API do GPT no Sistur (camada base) — ✅ CONCLUÍDO (jun/2026)

> **Status:** implementado e integrado na `develop` (commit `59ce46c`, publicado em `origin/develop`).
> Entregue: `app/services/llm_service.py` (`LLMService` com `completar()`, `chamar_com_ferramentas()`
> com despacho **in-process**, `gerar_embedding()`); exceções `LLMDesabilitadoError`/`LLMIndisponivelError`;
> guardrails (kill switch `ia.habilitado`, timeout, limite de tokens); model `IAUsageLog`
> (`sistur_ia_usage_log`) + migration `fca5b8a12020` (renomeada de `k6l7m8n9o0p1` — corrigida
> colisão de revision id com `add_customer_name_to_integration_logs`); config `SISTUR_OPENAI_API_KEY`/`MODEL`;
> dep `openai>=1.40,<2`; **8 testes** com cliente mockado (suíte completa: **713 passed**).
> **Falta para ativar em ambiente:** `flask db upgrade` na VPS, dependências instaladas e
> `SISTUR_OPENAI_API_KEY` no `.env`.

**Objetivo:** uma camada única e reaproveitável para chamar o LLM, isolada do resto do código.

- **Nova dependência:** `openai>=1.x` em `requirements.txt`.
- **Novo service:** `app/services/llm_service.py` — `LLMService`
  - Métodos: `completar(mensagens, tools=None, ...)`, `chamar_com_ferramentas(...)` (function calling).
  - Sem imports Flask (Rule #2). Recebe a chave por parâmetro/config, nunca lê `request`.
  - Tratamento de timeout, retry e erro de quota → exceções Python próprias (`LLMIndisponivelError`).
- **Execução in-process (ver princípio acima):** quando o modelo pede uma tool, o despacho é uma
  **chamada de função Python direta** ao service correspondente (`RHService`, `ReservaService`, …) —
  **nunca** um HTTP de volta à Bot API nem um hop pelo n8n. O `LLMService` recebe um *registro de tools*
  (nome → callable Python) e executa no mesmo processo, dentro da mesma sessão/transação e do RBAC do
  operador logado.
- **Configuração:** **chave própria do Sistur** — `SISTUR_OPENAI_API_KEY` via `.env`, **separada da
  chave do bot WhatsApp** (n8n). Motivo: rastrear o gasto real por aplicação (bot vs. ERP interno) no
  painel de billing da OpenAI, sem misturar consumo. Modelo configurável via `SystemSetting`
  (`ia.modelo`, `ia.habilitado`) para liga/desliga sem deploy, no padrão do módulo Configurações.
  Nunca commitar a chave (Rule #3).
- **Custo/observabilidade:** registrar cada chamada (tokens, modelo, latência, módulo origem) numa
  tabela `sistur_ia_usage_log` para controle de gasto interno. Reaproveitar o padrão de `integration_log`.
  A chave separada dá a visão macro (billing OpenAI) e a tabela dá o detalhe por módulo.
- **Testes:** mockar o cliente OpenAI (sem rede em teste).

> **Decisão D1 (fechada):** o bot do WhatsApp **já usa OpenAI/GPT** (nós `lmChatOpenAi` — `gpt-4o-mini`
> nas chains e `gpt-5.3-chat-latest` no agente). Stack consolidada em OpenAI, mas a IA interna do Sistur
> usa uma **chave de API própria, separada da do bot**, para medir o gasto real por aplicação.
> `LLMService` escrito com provider plugável por higiene; default OpenAI.

### 1.2a — Fundação de autorização para IA/tools (RBAC, escopo e redação) — ✅ BASE CONCLUÍDA (jun/2026)

> **Status:** implementado na `develop`. Entregue: `ActorContext`, `ReservaAccessPolicy`,
> permissões granulares de Reservas (`view_contact`, `view_financial`, `view_payments`, `export`),
> `RolePermission.source_id` para permissões escopadas por venue, UI de administração em
> Configurações > Roles > Permissões, delegação por domínio/venue para supervisores e testes focados.
> As listagens, detalhes e API de Reservas aplicam filtro por venue e redação de campos sensíveis.

**Objetivo:** antes de ampliar as tools, garantir que a IA opere sempre com permissões **iguais ou
menores** que as do operador logado. A IA não tem permissão própria privilegiada e nunca acessa dados
como "superusuário". Ela é apenas uma interface conversacional para ações que o operador já poderia
executar no painel.

> **Princípio:** prompt não é controle de acesso. A limitação precisa estar nos services/policies, não
> na instrução dada ao modelo.

- **Actor context obrigatório:** toda tool recebe um contexto do operador (`ator_id`, permissões,
  papéis, áreas/fontes/equipes visíveis) e repassa esse contexto ao service/policy correspondente.
- **Matriz de permissões por domínio:** documentar e implementar permissões finas antes das tools
  amplas. Reservas: ver reserva, dados de contato, valores, pagamentos/descontos, exportação. RH:
  funcionário, ponto, banco de horas, ausências, salário/diária, dados pessoais. Bot Intelligence:
  ver, testar, rascunhar, publicar, versionar.
- **Permissão de ação:** checar se o operador pode executar a leitura pedida (`reservas.view`,
  `reservas.financeiro.view`, `rh.view`, `folha_ponto.view`, etc.).
- **Escopo de visibilidade:** filtrar registros por fonte/unidade/área/equipe/subordinação antes de
  devolver ao modelo. A IA nunca recebe registros fora do escopo do operador.
- **Sensibilidade de campo:** além de filtrar linhas, remover/mascarar campos conforme permissão:
  CPF, telefone, e-mail, valores, descontos, forma de pagamento, salário, diária, atestado e motivos de
  ausência.
- **Helpers reutilizáveis:** criar ou consolidar policies como `can_view_reservation(user, reserva)`,
  `filter_reservations_for_user(query, user)`, `redact_reservation_fields(user, reserva)`, e equivalentes
  para RH antes de expor tools sensíveis.
- **Limites anti-exportação:** limitar quantidade de resultados e exigir filtros mínimos para buscas
  amplas, evitando que uma pergunta genérica vire exportação indireta de dados.
- **Links clicáveis:** a resposta pode apontar para registros, mas o endpoint/tela de destino também
  precisa revalidar permissão. Para poucos registros, preferir links diretos; para muitos registros,
  preferir link para uma busca filtrada/relatório no Sistur.

**Resultado esperado:** as tools passam a ser wrappers finos sobre services já protegidos. Se o operador
não veria algo manualmente, a IA também não vê.

### 1.2 — Ações de leitura no módulo de Reservas (via IA) — ✅ CONCLUÍDO (jul/2026)

> **Status parcial:** `app/services/ai_tools_service.py` criado com tools read-only in-process:
> `buscar_reservas`, `detalhar_reserva`, `listar_itens_reserva`, `consultar_disponibilidade` e
> `cotar_reserva`. Todas recebem `ActorContext`, aplicam RBAC/escopo por venue, limitam paginação e
> redigem campos sensíveis antes de devolver dados ao modelo. Preços de catálogo e cotação só aparecem
> com `reservas.view_financial`. Cobertura inicial: `tests/services/test_ai_tools_service.py`.
>
> **Grounding inicial implementado:** `/admin/ia/perguntar` retorna `fontes` estruturadas a partir do
> rastro das tools. Poucos resultados viram links diretos para reservas; consultas amplas podem apontar
> para a busca filtrada em Reservas. Os chats renderizam fontes clicáveis e Markdown leve seguro.
>
> **Trace inicial implementado:** as tools de Reservas retornam `trace` operacional não sensível
> (filtros efetivos, limites, volume retornado/considerado, redactions e bloqueios por permissão), e
> `/admin/ia/perguntar` expõe isso como `tool_trace`.
>
> **Concluído (jul/2026):** tools read-only de RH entregues em 1.3, fechando esta fase. Persistir
> traces agregados em log dedicado fica como melhoria futura, se auditoria/evals exigir.

### 1.2b — Cofre de segredos para integrações sensíveis

> **Status:** implementado parcialmente na `develop`. Entregue: model/migration `sistur_secrets`,
> `SecretService`, UI em `/admin/ia/segredos`, catálogo inicial com `openai.api_key` e
> `mercadopago.access_token`, auditoria sem valor bruto/ciphertext, `LLMService` lendo OpenAI pelo
> cofre antes do `.env` e `MercadoPagoService` lendo o access token pelo cofre antes do
> `SystemSetting` legado/`MP_ACCESS_TOKEN`.
>
> **Ainda falta:** migrar Chatwoot, SMTP e webhooks; decidir se a configuração legada de Access Token
> do Mercado Pago em Configurações deve ser removida ou mantida apenas como fallback operacional.

**Objetivo:** criar uma camada segura para armazenar credenciais sensíveis sem usar `SystemSetting`
comum/texto puro.

- **Novo model:** `Secret` (`sistur_secrets`) com `key`, `provider`, `label`, `value_encrypted`,
  `last4`, `ativo`, timestamps e `updated_by_id`.
- **Novo service:** `app/services/secret_service.py`:
  - `set(key, value, ator_id=None, provider=None, label=None)`
  - `get(key, default=None)`
  - `exists(key)`
  - `masked(key)`
  - `delete(key, ator_id=None)`
- **Criptografia:** `cryptography.fernet` com chave mestra em `SISTUR_SECRETS_KEY`, fora do banco.
- **Auditoria:** toda criação/alteração/remoção chama `AuditService`; snapshots nunca incluem o valor
  bruto nem o ciphertext completo.
- **Fallback:** services continuam podendo usar `.env` para bootstrap/recuperação.
- **Migração gradual:** OpenAI e Mercado Pago já leem pelo `SecretService` primeiro, mantendo fallback
  legado durante transição.
- **UI:** `/admin/ia/segredos` exibe apenas valor mascarado e status de configuração.

**Objetivo:** o assistente interno consulta reservas em linguagem natural.

- **Reaproveitar** os métodos read-only de `ReservaService` / `reserva_pricing_service` — os **mesmos**
  que alimentam a Bot API (`/items`, `/availability`, `/reservations/search`), mas chamados **direto, em
  processo**, sem passar pelo HTTP da Bot API.
- **Novo:** `app/services/ai_tools_service.py` — registra essas leituras como *tools* do `LLMService`.
  Cada tool é um wrapper fino que **invoca o service existente por chamada Python** e devolve o resultado
  ao modelo. Ex.: `buscar_reservas`, `consultar_disponibilidade`, `listar_itens_e_precos`.
- **Contrato compartilhado, execução separada (ver A4):** a *descrição* das tools (schema de função)
  pode ser a mesma fonte do `/tools-definition` já existente — evita catálogos divergentes — mas a Bot
  API as executa via HTTP (para o n8n) e a IA do Sistur as executa **in-process** (para o painel).
- **Sem mutação nesta fase** → sem migration, sem audit de escrita (apenas `AuditAction.view` opcional).
- **Permissão:** depende de **1.2a**. As tools respeitam RBAC, escopo por fonte/unidade/área e redação
  de campos sensíveis. A IA recebe apenas dados que o operador logado poderia visualizar no painel.

### 1.3 — Ações de leitura no módulo de RH (via IA) — ✅ CONCLUÍDO (jul/2026)

> **Status:** implementado na `develop` (commit `35b0b28`). Tools `listar_funcionarios_ativos`,
> `saldo_banco_horas`, `folha_ponto_resumo` expostas no assistente in-process com `ActorContext`,
> permissões `funcionarios.view`/`folha_ponto.view`, redaction de dados pessoais/documentos e
> `tool_trace`/fontes clicáveis. **Escopo por área fechado (D17):** nova permissão
> `funcionarios.view_all` (padrão `audit.view/view_all`); sem ela, o operador só vê/consulta
> funcionários da própria área — aplicado às três tools e a `RHService.listar_com_filtros`
> (`/rh/funcionarios` e dashboard). `funcionario_id` fora do escopo responde "não encontrado"
> (IDOR-safe, não vaza existência). **Duas tools novas** (desbloqueadas por 2.1–2.4 estarem
> prontos): `funcionarios_de_folga(data, area_id?)` e `escala_do_dia(data, area_id?)`, mesmo
> padrão de escopo. 17 testes em `test_ai_tools_service.py`.

**Objetivo:** "quem está ativo hoje?", "qual o saldo de banco de horas do João?", "quem está de folga sábado?".

- Adicionar tools read-only sobre `RHService` / `PontoService` / `BancoHorasService`:
  - `listar_funcionarios_ativos(data)`, `saldo_banco_horas(funcionario)`, `folha_ponto_resumo(funcionario, mes)`,
    `funcionarios_de_folga(data)` (este último depende de **2.4**), `escala_do_dia(data)` (depende de **2.1**).
- **Cuidado de privacidade:** depende de **1.2a** e exige política mais restritiva que Reservas. Dados
  de RH são sensíveis: checar permissão por ação e por registro (`folha_ponto.view`, `rh.*`, escopo de
  área/equipe/subordinados), e nunca vazar CPF, salário, diária, justificativa médica ou dados pessoais
  sem permissão explícita.
- **Sem migration** (somente leitura).

### 1.4 — CRUD assistido no Bot Intelligence (a peça central) — ✅ CONCLUÍDO (jul/2026)

**Entregue:** `BotContextAuthorService` (`app/services/bot_context_author_service.py`) com
`gerar_rascunho(texto, source_id, ator_id)` → dict no schema de `BotContextTopic`,
`analisar_rascunho(rascunho, source_id)` → avisos, e `publicar(rascunho, source_id, ator_id)` →
delega ao `BotContextCatalogService` (`criar` para slug novo, `nova_versao` para slug existente).
Nova aba **"Assistente de contexto"** (`#assistente`) no painel do Bot: texto livre → rascunho
pré-preenchido em formulário **totalmente editável** + avisos → "Publicar no catálogo".

- **Prompt com catálogo:** o contexto do prompt leva slugs, títulos, tópicos e modalidades já
  existentes do venue, para que `dependencies`/`conflicts`/`applies_to` só citem valores reais.
- **Detecção de redundância** (versão simples, como previsto): ≥ 2 tópicos em comum com outro
  contexto ativo → aviso. Mais: slug já existente → aviso de que publicar cria **nova versão**;
  dependência/conflito apontando para slug inexistente → aviso. Nenhum bloqueia — o humano decide.
- **Normalização que o catálogo não faz:** slug transliterado para ASCII (`"Preços do Day Use"` →
  `precos-do-day-use`, em vez do `pre_os_...` que a regex do catálogo produziria) e vírgula dentro
  de item de lista → ponto e vírgula (o catálogo serializa listas juntando por vírgula, então uma
  vírgula interna viraria dois itens).
- **Audit:** o `BotContextCatalogService` **não audita** (gap pré-existente do CRUD manual). O
  caminho assistido registra `AuditLog` (`create`/`update`, módulo `bot_intelligence`) com
  `origem: "ia_assistida"` no `new_state` — sem migration, como previsto.
- **Guardrails:** herda kill switch `ia.habilitado` e limite de tokens do `LLMService`; rota
  devolve `503` com mensagem clara quando a IA está desligada/sem chave.
- **RBAC:** mantido `_super_admin_required`, igual a todas as rotas irmãs do Bot. As permissões
  `bot_intelligence.draft/publish/version` seguem **declaradas mas não conectadas** em nenhuma rota
  (gap pré-existente) — conectá-las é um item à parte, para não deixar meia-porta aberta.
- **Testes:** 29 novos (19 de service + 10 de rota), suíte completa em **1268** passando. Validado
  também ao vivo contra a chave OpenAI real e o catálogo de 40 contextos do venue 1: a geração
  preservou os fatos sem inventar horários/preços, e os três tipos de aviso dispararam corretamente.

**Remanescente (não bloqueia):** evoluir a redundância para embeddings (hoje é sobreposição de
tópicos), e conectar de fato as permissões finas de `bot_intelligence`.

---

<details>
<summary>Spec original do 1.4 (histórico)</summary>

**Problema real:** a estrutura de contexto (`bot_context_topic`) é poderosa mas hostil para
quem não é de TI — campos como `topics_json`, `negative_topics_json`, `dependencies_json`,
`conflicts_json`, `applies_to_json`, `priority`, `selector_summary`. A Alice/operador não deveria
"escrever para um robô ler".

**Solução:** um **assistente de autoria de contexto** dentro do painel do Bot Intelligence.

Fluxo proposto:
```
Operador escreve em linguagem natural ("Visitas ao vinhedo são de seg a sex, 10h-17h,
  idade mínima 18 anos para degustação")
   └─ LLMService (pré-instruído com o schema de BotContextTopic e exemplos)
        ├─ gera rascunho estruturado: slug, title, selector_summary, content,
        │   topics_json, negative_topics_json, sample_questions_json, applies_to_json,
        │   dependencies/conflicts sugeridos, priority sugerida
        ├─ compara com os contextos existentes do mesmo source →
        │   aponta REDUNDÂNCIA (assunto já coberto) e CONFLITO (regras divergentes)
        └─ devolve para o operador REVISAR e aprovar (humano no loop)
   └─ Ao confirmar → cria/versiona BotContextTopic via service (com AuditLog)
```

- **Service novo:** `app/services/bot_context_author_service.py`
  - `gerar_rascunho(texto, source_id)` → dict estruturado (usa `LLMService` + prompt-sistema com o catálogo de tags).
  - `detectar_redundancia(rascunho, source_id)` → compara `topics_json`/embeddings com contextos ativos.
  - `publicar(rascunho, ator_id)` → delega ao `bot_context_catalog_service` existente (versionamento + audit).
- **Detecção de redundância:** começar simples (sobreposição de `topics_json` + similaridade textual);
  evoluir para embeddings se necessário.
- **UI:** nova aba/tela no admin do Bot Intelligence — caixa de texto livre + preview do rascunho
  estruturado + avisos de redundância/conflito + botão "Publicar". Mobile-first.
- **Migration:** provavelmente nenhuma nova coluna (a tabela `sistur_bot_context_topics` já tem o schema);
  confirmar se falta campo de "origem = ia_assistida" para auditoria.
- **Princípio:** humano sempre aprova antes de publicar — a IA propõe, não publica sozinha.

</details>

---

## Objetivo 2 — Melhorar o módulo de RH

Aqui há mudança estrutural de dados. A ordem natural é: **tipos de contrato → funções/equipes →
escala → presença → folgas → relatórios/custos**, porque cada item depende do anterior.

> ### 📌 Status de implementação — atualizado 25/jun/2026
>
> Boa parte da Fase B–C já está na `develop`, em alguns casos com desenho **diferente** do previsto
> abaixo. Resumo do que existe **no código** hoje (a descrição de cada item segue como spec histórica):
>
> | Item | Status | Observação |
> |---|---|---|
> | 2.1 Funções/Equipes | ✅ feito | Módulo `organizacao` (models `Funcao`/`Equipe`/`EquipeMembro`, `organizacao_service`, blueprint, UI com modal de confirmação HTML e busca de membros). CRUD de Áreas com UI entregue (jul/2026). **Evolução aprovada (brainstorming jul/2026):** equipes dinâmicas agendadas por período + timeline visual — ver **2.1b**. |
> | 2.2 Tipo de contrato | ✅ feito | `Funcionario.tipo_contrato`/`valor_diaria` no model + **curto-circuito de diarista** em `AvisoService.verificar_atrasos` (diarista não recebe débito/aviso de atraso automático). |
> | 2.3 Escala | ✅ feito | Grade visual + **geração automática a partir da `jornada_semanal`** entregues. **Modelo divergente** (ver nota). Presença do dia (`EscalaService.presenca_dia` + card no dashboard), `_get_expected_minutes` com **D7 (escala override) + D18 (feriado→0)**, fator 2× de feriado em `processar_dia` e **publicar→notificar via `AvisoService`** (commit `c5d10bd`: aviso por célula alterada; resumo único por funcionário na geração mensal/lote) — todos entregues em jul/2026. |
> | 2.3b Fuso na folha-ponto | ✅ feito | `c82feec` + `TimezoneService` (`parse_datetime_local`/`local_date`) usado em adicionar/editar batida; `shift_date` deriva da data local. |
> | 2.4 Folgas | ✅ feito | `RHService.funcionarios_de_folga(data)` combina escala FOLGA + ausência aprovada + jornada inativa (escala NORMAL sobrepõe) + **painel "Folgas de hoje"** na Visão Geral do dashboard. |
> | 2.5 Custo diaristas | ✅ feito | `CustoOperacionalService` + UI, com seção de pendência para "diarista sem diária cadastrada". |
> | 2.7a Reativar funcionário | ✅ feito | `FuncionarioService.reativar` + rota + UI + testes. |
> | 2.8 P1 Rede de regressão | ✅ feito | timezone, `deletar_batida`, dedução, `definir_senha`, `regenerar_token_qr`, `reativar`, `buscar_por_cpf` cobertos. (P2/P3 do 2.8 ainda valem.) |
>
> **⚠️ Divergência de modelo da Escala (2.3).** O previsto era `Escala` (cabeçalho com status) + `EscalaTurno`
> (com `hora_inicio`/`hora_fim`). O implementado é mais enxuto: **`EscalaEntrada` — uma linha por
> funcionário×dia** com `tipo` (NORMAL/FOLGA) + `labels` (rótulos de turno **multivalor**: Manhã/Tarde/
> Noite/Plantão). A geração (`EscalaService.gerar_a_partir_do_padrao`) lê a jornada de cada CLT e escala o
> mês sozinha: dia ativo→NORMAL com o rótulo derivado do `horario_entrada_padrao`; dia inativo→FOLGA.
> **Não há** `hora_inicio/hora_fim` nem status "publicada". A meta de presença e o publicar→notificar
> continuam válidas, mas serão construídas **sobre este modelo enxuto**, não sobre `Escala`/`EscalaTurno`.
>
> **🖼️ Gap restante:**
> - **`EscalaService.resumo_mes`** — utilitário sem consumo em tela (menor).
>
> **✅ Fase C concluída (jul/2026).** Entregues: presença do dia (`presenca_dia` + card),
> `_get_expected_minutes` com D7 (escala override) + D18 (feriado→0), fator 2× de feriado no
> `processar_dia`, publicar→notificar via `AvisoService`, e a rede de testes P2 do `RHService`
> (`tests/services/test_rh_service.py`, 37 testes). O **teto semanal** do D18 permanece como caminho
> aberto (sem spec fechada de implementação — o saldo diário com expected correto já cobre o essencial).
>
> **Próxima frente:** Fase E — equipes dinâmicas/timeline (2.1b) e produtividade (2.10), ou Fase D
> (relatórios 2.6).

### 2.1 — Funções e Equipes (fundação organizacional)

Hoje só existe `Area` (departamento) e `Role` (RBAC de permissões). Falta a camada **operacional**:
"função" que a pessoa exerce num turno e "equipe" que agrupa pessoas.

- **Novo model `Funcao`** — `app/models/organizacao.py` (ou estender `funcionario.py`)
  - `id`, `nome` (ex: "Recepção", "Bar", "Limpeza", "Salva-vidas"), `area_id` (FK opcional), `is_active`.
  - **Distinta de `Role`** (Role = permissões de sistema; Funcao = papel operacional na escala).
- **Novo model `Equipe`**
  - `id`, `nome`, `area_id`, `is_active`.
  - Associação N:N `Equipe ↔ Funcionario` (`sistur_equipe_membros`), com `funcao_id` opcional por membro.
- **Service:** `app/services/organizacao_service.py` — CRUD de Funcao/Equipe + atribuição de membros (com audit).
- **UI:** tela de montagem de equipe com boa UX (arrastar membros, atribuir função). Mobile-first.
- **Migration:** novas tabelas `sistur_funcoes`, `sistur_equipes`, `sistur_equipe_membros`.
- **Permissões RBAC novas:** grupo `equipes: [view, create, edit, delete]`.

> #### 🔴 Saneamento obrigatório antes de mexer em Áreas — referências órfãs (achado da migração Postgres)
>
> A migração MySQL→Postgres (jun/2026) **expôs uma inconsistência latente em produção**: a tabela
> `sistur_areas` está **vazia (0 linhas)**, mas **4 funcionários** referenciam áreas inexistentes
> (`area_id` = 2 e 5; outros 7 estão com `area_id = NULL`). O InnoDB tinha a FK
> `sistur_funcionarios_area_id_fkey`, mas os dados a violam — provavelmente as áreas foram apagadas com
> `FOREIGN_KEY_CHECKS=0` em algum momento. O MySQL tolerou; o Postgres recusa recriar a FK.
>
> **Ações ao implementar 2.1:**
> 1. **Limpar os órfãos** — `UPDATE sistur_funcionarios SET area_id = NULL WHERE area_id NOT IN
>    (SELECT id FROM sistur_areas)`. A FK é `ON DELETE SET NULL` e `area_id` é nullable, então NULL é
>    válido. (As áreas 2 e 5 não existem mais — impossível ressuscitá-las.)
> 2. **Investigar a causa raiz** — descobrir *por que* produção ficou sem áreas. Pode indicar um bug no
>    fluxo de exclusão de Área (exclusão sem checar/cascatear funcionários vinculados). Corrigir esse
>    fluxo no novo `organizacao_service.py` para nunca mais gerar órfãos.
> 3. **Repovoar** — como o módulo de RH passará a depender de Áreas/Funções/Equipes, cadastrar as áreas
>    reais da operação (a tabela está vazia hoje).
> 4. Este saneamento **também é pré-requisito do cutover de dados de produção** para Postgres — sem ele,
>    o `pgloader` falha ao recriar a FK de área (ver D12).

### 2.1b — Equipes dinâmicas: vigência temporal + timeline visual (evolução do 2.1) — ✅ ENTREGUE (jul/2026)

> **Status:** implementado na `develop` (commit `86a6004`, migration `67d6053ca1f9`). Entregue:
> `EquipeAgendamento` + `agendar/atualizar/cancelar` (auditados, bloqueio de sobreposição por equipe,
> membros notificados via Aviso), `listar_agendamentos`, `composicao_no_periodo` (disponibilidade
> membro×dia, teto de 62 dias), página `/rh/organizacao/equipes/timeline` (visões Dia/Semana/Mês,
> barras na cor da área, marcador "hoje", breakdown clicável ✓/✗ com motivo, form inline de
> agendamento, cancelamento com modal), 30 testes e rotas documentadas no `api_catalog.md`.
> **Ainda não feito:** clonar período/templates (D19), edição de agendamento pela UI (service
> `atualizar_agendamento` pronto, sem rota/form), seletor de membros ordenado por disponibilidade.

> **Origem:** brainstorming do módulo de Gestão de Equipes de RH (jul/2026). O 2.1 entregou o protótipo
> **funcional/textual** (CRUD de funções/equipes/membros); esta evolução resolve o conflito do modelo
> estático **em favor do dinâmico**: equipe deixa de ser só um agrupamento permanente e passa a ser
> **agendada por período**. Resolve **D3**.

**Objetivo:** o operador monta equipes para períodos específicos (dia, semana, mês ou intervalo custom)
e enxerga numa **linha do tempo linear** quais equipes estão ativas em cada data — com disponibilidade
real de cada membro cruzada automaticamente com folgas e escala.

- **Modelo (aditivo, não destrutivo):** `Equipe`/`EquipeMembro` (2.1) permanecem como o agrupamento
  nomeado; a camada temporal entra por cima:
  - **Novo model `EquipeAgendamento`** (`sistur_equipe_agendamentos`): `equipe_id` (FK), `data_inicio`,
    `data_fim`, `observacao` (Text, opcional), `criado_por_id` (FK `Funcionario`), timestamps,
    soft-delete. Um agendamento = "esta equipe opera neste período".
  - Sem `hora_inicio`/`hora_fim` — a granularidade é o **dia**; turno/horário continua sendo assunto da
    Escala (2.3). A timeline **cruza** as duas camadas, não as duplica.
- **Timeline linear (UI):** visão **Diária / Semanal / Mensal** selecionável; barras por equipe agendada
  sobre o eixo de datas; **clicar num intervalo abre o detalhamento** da equipe naquele range (membros,
  funções, disponibilidade por dia, tarefas do período — 2.10). Mobile-first: no celular a timeline vira
  lista agrupada por dia.
- **Cruzamento com folgas/escala (leave awareness):** ao exibir a composição da equipe num período,
  cruzar cada membro×dia com `RHService.funcionarios_de_folga(data)` (2.4 — já existe) e `EscalaEntrada`
  (2.3): membro com folga/ausência aprovada em dias do período aparece como **"na equipe, mas
  indisponível nos dias X e Y"** — reconhecimento automático, sem conferência manual do operador.
  - **Service:** `OrganizacaoService.composicao_no_periodo(equipe_id, data_inicio, data_fim)` → por
    membro, dias disponível/indisponível + motivo (FOLGA/ATESTADO/FERIAS/escala FOLGA). Read-only,
    reaproveita services existentes — sem nova fonte de verdade.
- **Refatoração de rotas/backend:** as rotas atuais de equipes (`/rh/organizacao/equipes*`) foram
  desenhadas para o protótipo funcional; adaptar para servir a UI dinâmica — endpoints JSON para a
  timeline (`GET /rh/organizacao/equipes/timeline?inicio=&fim=&visao=`), detalhamento por range e CRUD
  de agendamento. Documentar em `docs/api_catalog.md` (Regra de API).
- **Clonar período / templates de equipe (maior alavanca de produtividade):** a operação de turismo é
  cíclica — fim de semana repete fim de semana. "Copiar agendamento anterior" e salvar composições como
  template reduz o trabalho recorrente a ajustes pontuais (mesma filosofia do "clonar semana" da escala,
  seção B). Ver **D19** (clonar resolve o MVP; recorrência nativa só se o uso pedir).
- **Seletor de membros ordenado por disponibilidade:** ao montar/editar a equipe de um período, quem
  está disponível aparece primeiro; indisponível aparece **no fim com badge do motivo** (folga/férias/
  outra equipe), em vez de sumir da lista — o operador decide com contexto.
- **Notificação ao escalar:** ao incluir um membro num agendamento (ou publicar a equipe do período),
  disparar `Aviso` via `AvisoService` (módulo pronto) — o funcionário vê "minha equipe" no portal sem
  precisar perguntar ao supervisor. Antecipa para equipes o padrão "publicar → notificar" da escala.
- **Migration:** `sistur_equipe_agendamentos`.
- **Permissões:** reusa o grupo `equipes` (`view/create/edit/delete`); agendar/cancelar = `equipes.edit`.
- **Auditoria:** criar/alterar/cancelar agendamento chama `AuditService` com snapshots (padrão).

### 2.2 — Tipo de contrato e Diaristas (arquitetura)

Diaristas seguem outra estrutura (sem jornada fixa, pagos por diária). Precisam ser classificados
e precificados para os relatórios.

- **Estender `Funcionario`:**
  - `tipo_contrato` (Enum: `CLT`, `DIARISTA`) — default `CLT` para não quebrar dados existentes.
  - `valor_diaria` (Numeric 10,2, nullable) — usado só para diaristas.
- **Implicações de regra:**
  - Diarista **não** tem `jornada_semanal` obrigatória nem débito automático de banco de horas
    (`AvisoService.verificar_atrasos` deve ignorar `tipo_contrato=DIARISTA`).
  - Diarista entra na escala (2.3) pontualmente, sem expectativa de comparecimento recorrente.
- **Migration:** `add_column tipo_contrato` + `valor_diaria` em `sistur_funcionarios`.
- **Cuidado:** revisar `BancoHorasService` e `AvisoService` para curto-circuitar diaristas.

### 2.3 — Gerar Escala de Funcionários (visual + confirmação por ponto)

A Alice já monta escala manualmente; trazer para o sistema, visual e fácil de construir.
A escala define quem deve comparecer; o **ponto confirma a presença**.

- **Novos models:**
  - `Escala` — período (ex: semana/mês), `area_id`/`equipe_id` opcional, status (rascunho/publicada).
  - `EscalaTurno` — uma alocação: `funcionario_id`, `data`, `hora_inicio`, `hora_fim`,
    `funcao_id` (2.1), `equipe_id` (2.1), `tipo_contrato_snapshot`. Serve para CLT e diarista.
- **Integração com Ponto (presença):**
  - Para cada `EscalaTurno`, comparar com `TimeDay`/`TimeEntry` do dia → status derivado:
    `presente` / `ausente` / `atrasado` / `pendente`.
  - Reaproveitar a lógica de `AvisoService.verificar_atrasos` — escalados que não bateram ponto
    geram alerta ao supervisor.
- **Service:** `app/services/escala_service.py` — criar escala, alocar turno, publicar, calcular presença.
- **Alterações temporárias de escala:** permitir exceções pontuais sem alterar o padrão recorrente.
  Exemplo: um funcionário que normalmente folgaria terça pode folgar quinta apenas nesta semana ou na
  próxima. A arquitetura deve distinguir:
  - **Escala/template recorrente** — padrão usado para gerar semanas futuras.
  - **Override pontual** — alteração com data específica, motivo opcional, ator e auditoria.
  - **Validade curta** — uma semana, um dia ou período explícito; nunca deve reescrever a regra base
    silenciosamente.
  - **Impacto no ponto/banco de horas** — o override publicado deve alimentar a expectativa do dia
    (`expected_minutes_snapshot`) e os alertas de presença, evitando falta/atraso falso.
  - **UI esperada** — ação rápida na grade ("trocar folga", "mover turno", "substituir funcionário"),
    deixando claro visualmente que aquele dia possui exceção.
- **UI:** grade visual (calendário/semana × funcionário), montagem por arrastar, código de cores por
  função/equipe e por status de presença. Mobile-first (vira lista/cards no celular).
- **Migration:** `sistur_escalas`, `sistur_escala_turnos`.
- **Permissões:** grupo `escala: [view, create, edit, publicar]`.

### 2.3b — Bug prioritário: fuso horário em `/rh/folha-ponto`

Ao adicionar ou editar entradas diretamente em `/rh/folha-ponto`, o sistema tem perdido o fuso horário.
Isso desloca horários e gera impacto em folha, banco de horas e auditoria do ponto.

- **Objetivo:** preservar o fuso configurado do sistema (`system.timezone`, padrão `America/Sao_Paulo`)
  em toda criação/edição manual de `TimeEntry`.
- **Regra:** entrada digitada pelo operador deve ser interpretada no fuso local configurado e persistida
  de forma consistente (preferencialmente UTC no banco + conversão explícita na UI).
- **Revisar fluxos:** criação manual, edição manual, reprocessamento do dia, exibição em tela e PDF.
- **Testes obrigatórios:** criar/editar entrada em horário local e validar que:
  - o horário exibido após salvar é o mesmo digitado;
  - o cálculo do dia usa o instante correto;
  - não há deslocamento ao reprocessar ou exportar PDF.
- **Prioridade:** corrigir antes de ampliar escala/presença, porque a escala dependerá da folha de ponto
  como fonte confiável de presença real.

### 2.4 — Mostrar funcionários de folga

"De folga" = quem **não** está escalado/esperado num dia. Combinar três fontes (já existentes em parte):

1. `jornada_semanal` com `ativo: false` para o dia da semana (CLT).
2. `AusenciaJustificada` aprovada (FOLGA/ATESTADO/FERIAS) — já existe.
3. **Não alocado** em nenhum `EscalaTurno` daquele dia (depende de 2.3).

- **Service:** `RHService.funcionarios_de_folga(data)` (read-only, sem migration).
- **UI:** painel "Folgas do dia" no dashboard de RH + alimenta a tool de IA (1.3).

### 2.5 — Custo operacional com diaristas

- **Service:** `RHService.custo_diaristas(data_inicio, data_fim, area_id=None)`
  - Soma `valor_diaria` por dia efetivamente trabalhado (cruzando `EscalaTurno`/ponto de diaristas).
  - Retorna total, por área, por equipe e por diarista.
- **Visualização:** montar equipe com diaristas e ver o custo projetado/realizado em tempo real (UX).
- **Sem migration** (usa `valor_diaria` de 2.2 + escala de 2.3). Read-only.

### 2.6 — Sistema de relatórios em dois caminhos: PDF estruturado + enriquecido por IA

Hoje só a Folha de Ponto gera PDF (WeasyPrint). Generalizar para um **serviço de relatórios** com dois
caminhos complementares sobre a mesma base de dados (brainstorming jul/2026).

**Caminho A — ✅ concluído (2026-07-28).** `RelatorioService` (4 builders: `funcionarios_ativos_dia`,
`folgas_periodo`, `escala_periodo`, `relatorio_equipe`) + blueprint `relatorios` em `/rh/relatorios`
(`central` seletor único, `preview` HTML, `pdf` via WeasyPrint reaproveitando o mesmo template) +
4 templates autocontidos em `app/templates/rh/relatorios/` + permissão `relatorios: [view, view_all,
imprimir]` (mesmo padrão `view_all` de `audit`/`tarefas`: sem ela, escopo cai para a própria
área/equipes das quais o ator é membro — `404` fora do escopo) + card no dashboard do portal + 22
testes novos (`test_relatorio_service.py`, `test_relatorios_routes.py`), suíte completa em 1228
passando. Download em PDF audita `AuditAction.export` no módulo `relatorios`. Sem migration (somente
leitura). Pendente apenas o Caminho B (abaixo).

**Caminho A — Relatórios PDF estáticos (estruturados):**

- **Service:** `app/services/relatorio_service.py` — monta o contexto de cada relatório (read-only).
- **Padrão:** templates Jinja2 dedicados em `app/templates/rh/relatorios/*_pdf.html` (CSS puro, sem JS,
  sem fontes externas — como a folha de ponto já faz), renderizados por WeasyPrint.
- **Periodicidade:** geração **Diária, Semanal ou Mensal** — sob demanda e, depois, agendada via
  APScheduler (ver "Central de Relatórios" na seção B).
- **Relatórios alvo (incrementais):**
  - Funcionários ativos num dia (2.4).
  - Escala do período / por equipe (2.3).
  - Composição e custo de equipes, incluindo diaristas (2.1 + 2.5).
  - Folgas do dia (2.4).
  - **Relatório de equipe (diário/semanal/mensal):** agenda da equipe no período (2.1b), local/venue,
    pessoal alocado (com indisponibilidades do período destacadas), tarefas concluídas e **observações
    intrínsecas do coordenador** (2.10) — compilados num documento limpo e estruturado.
- **Audit:** geração de PDF pode registrar `AuditAction.export`.
- **Sem migration** (somente leitura/render). Respeitar permissão `*.imprimir`.

**Caminho B — ✅ concluído (2026-07-28).** `RelatorioIAService.gerar_analise(tipo, dados,
ator_id=...)` (`app/services/relatorio_ia_service.py`): resume o mesmo dict que o Caminho A já
calculou (nomes em vez de objetos SQLAlchemy, sem recálculo) e chama `LLMService.completar(...)`
(módulo `relatorios_ia` no log de uso). Ativado via `?ia=1` em `preview`/`pdf` — mesmo template,
seção "Análise (Gerada por IA)" ao final do documento, claramente rotulada. Sem permissão nova:
a análise só narra dados que já passaram pelo guard de escopo de `relatorios.view`/`view_all`.
Herda kill switch `ia.habilitado` e limite de tokens do `LLMService` (A6) — IA desligada/sem
chave não quebra o relatório, só omite a seção com uma mensagem curta no lugar. `pdf` grava
`com_analise_ia` no `AuditAction.export`. 12 testes novos (`test_relatorio_ia_service.py` +
extensão de `test_relatorios_routes.py`), suíte completa em 1239 passando. Testado também
contra a chave OpenAI real de staging (não só mockado) — a análise renderizou texto coerente
sobre dados reais do dashboard.

**Caminho B — Relatórios enriquecidos por IA (depende da Fase A):**

- **Service:** `app/services/relatorio_ia_service.py` (ou método no próprio `RelatorioService`) —
  estrutura os dados brutos de agenda/escala/produtividade (os **mesmos agregados do Caminho A**,
  calculados pelos services) num **contexto de prompt** e chama o `LLMService` (1.1) para gerar
  insights enriquecidos, tendências/previsões de desempenho e recomendações estratégicas.
- **Princípio:** a IA **interpreta números já calculados** — nunca calcula nem inventa valores. O
  contexto do prompt leva os agregados prontos; a saída é texto analítico anexado ao relatório.
- **Guardrails:** herda A6 (kill switch `ia.habilitado`, timeout, limite de tokens), registra em
  `sistur_ia_usage_log` e respeita o RBAC do operador (1.2a) — o relatório enriquecido só consome
  dados que o operador poderia ver no painel.
- **Saída:** seção "Análise (IA)" no mesmo PDF/preview, claramente rotulada como gerada por IA.

### 2.7 — Robustez do CRUD de funcionários e permissões finas de RH

> **Origem:** achados da revisão de integridade do módulo de RH (jun/2026). São correções/refinamentos
> do módulo **existente** (não features novas), por isso não dependem de 2.1–2.6 e podem ser feitos a
> qualquer momento. Complementa a matriz de permissões de **A7 / 1.2a**.

#### 2.7a — Reativar funcionário (lacuna de CRUD)

Hoje existe apenas `desativar` (soft-delete `ativo=False`). `editar_funcionario` bloqueia inativos
(`if not f or not f.ativo`) e não há rota de reativação — uma vez desativado, o funcionário só volta
via acesso direto ao banco. É um beco sem saída na UI.

- **Service:** `FuncionarioService.reativar(funcionario_id, ator_id)` — espelho de `desativar`:
  valida que o funcionário existe e está inativo, seta `ativo=True`, registra `AuditLog` com snapshot
  before/after (auditoria obrigatória).
- **Blueprint:** `POST /rh/funcionarios/<id>/reativar`, com `@require_permission("funcionarios", "desativar")`
  (mesma permissão que governa o ciclo ativo/inativo — ver nota de granularidade em 2.7b).
- **UI:** na listagem com `status=inativo`/`todos`, exibir botão "Reativar" nos cards de inativos
  (hoje eles não têm ação). Confirmar com modal. Mobile-first.
- **Testes:** happy path (inativo→ativo), `ValueError` se já ativo, `ValueError` se não encontrado,
  `AuditLog` criado.
- **Sem migration** (a coluna `ativo` já existe).
- **Documentar** o endpoint em `docs/api_catalog.md` e `docs/rh/README.md`.

#### 2.7b — Granularidade das permissões do módulo de RH

O catálogo atual de RH (`permission_catalog.py`) tem: `funcionarios: [view, create, edit, desativar]`,
`rh: [view, edit]`, `folha_ponto: [view, edit, deducao, imprimir]`. A revisão expôs dois pontos:

1. **Permissão específica para QR code de ponto.** ✅ **JÁ IMPLEMENTADO** (verificado 29/jul/2026 —
   o texto abaixo é a spec histórica). O grupo `qrcode: [view, regenerar]` existe no
   `permission_catalog.py`; `qrcode_png` checa `qrcode.view` para terceiros (self-serve liberado) e
   `regenerar_qrcode` usa `@require_permission("qrcode", "regenerar")`. *Spec original:* hoje
   `qrcode_png` (servir a imagem) exige `rh.view` para ver QR de terceiros, enquanto a listagem de
   funcionários usa `funcionarios.view` — inconsistência: quem tem `funcionarios.view` sem `rh.view`
   vê a lista mas não os QR codes. Além disso, regenerar QR usa `rh.edit`. O QR é credencial de ponto
   (vinculado a `token_qr` + assinatura); merece controle próprio, separado do CRUD cadastral.
   - **Proposta:** novo grupo/ações `qrcode: [view, regenerar]` (ou `funcionarios.view_qrcode` /
     `funcionarios.regenerar_qrcode`, mantendo coesão com o módulo). Decidir o namespace ao implementar.
   - `qrcode.view` — ver/baixar a imagem do QR de qualquer funcionário (a visualização do **próprio**
     QR pelo colaborador continua liberada, sem exigir permissão administrativa).
   - `qrcode.regenerar` — invalidar o token atual e emitir novo (ação sensível: revoga o QR físico).
   - Atualizar `qrcode_png` e `regenerar_qrcode` para checar a nova permissão de forma consistente.
2. **Separar reativar de desativar?** Atualmente o ciclo ativo/inativo é governado só por
   `funcionarios.desativar`. Avaliar se reativação deve ter ação própria (`funcionarios.reativar`)
   para conceder a operadores que possam readmitir sem poder desligar — ou manter unificado. *(Recomendação:
   manter unificado no MVP; separar só se houver demanda real de segregação de função.)*

- **Sem migration** (permissões são linhas em `sistur_role_permissions` + entradas no catálogo).
- **UI:** as novas ações aparecem automaticamente na tela Configurações > Roles > Permissões (1.2a),
  que lê o catálogo dinamicamente.
- **Integra com A7/1.2a:** estas permissões finas de RH entram na mesma matriz por domínio que a IA
  e os relatórios consomem; a tool de RH (1.3) deve respeitar `qrcode.view` antes de expor QR via IA.

### 2.8 — Cobertura de testes do módulo de RH (rede de regressão)

> **Origem:** revisão de integridade do módulo de RH (jun/2026). O módulo concentra cálculo de folha,
> banco de horas e mutações de ponto — exatamente o tipo de lógica onde regressão silenciosa custa caro
> (ver classe #4 da retrospectiva Postgres). Hoje a cobertura é **parcial e desequilibrada**: o CRUD
> cadastral está bem coberto, mas **toda a agregação de RH e toda a família folha-ponto não têm teste**.
> Padrões de teste em `.claude/skills/test-service.md`.

#### Estado atual da cobertura

| Camada | Coberto ✅ | Sem teste ❌ |
|---|---|---|
| `FuncionarioService` | `criar`, `atualizar`, `desativar`, `definir_senha`, `regenerar_token_qr`, `reativar`, `buscar_por_cpf` (P1 ✅) | — |
| `RHService` | ✅ **P2 completo (jul/2026)** — `resumo_mensal`, `alertas_revisao`, `listar_com_filtros`, `folha_ponto_mes`, `matriz_batidas_mes`, `funcionarios_de_folga` (37 testes em `test_rh_service.py`) | — |
| Rotas RH | ✅ **P3 completo (31/jul/2026)** — dashboard, listar, novo, editar, desativar, timezone da folha-ponto (2.3b), família folha-ponto (dedução, PDF, deletar batida), `reprocessar_ponto`, `banco_horas_funcionario`, `qrcode_png`, `regenerar_qrcode` (`test_rh_ponto_admin_routes.py`) | 4 casos de borda menores — ver checklist abaixo |

#### 🔴 Prioridade 1 — Regressão crítica (mutações + cálculo financeiro)

Estes protegem dinheiro/conformidade e devem ser escritos **antes** de mexer em qualquer cálculo:

1. **Fuso horário na folha-ponto (liga 2.3b).** Para `folha_ponto_adicionar_batida` e
   `folha_ponto_editar_batida`: bater um horário local (ex.: 14:00 America/Sao_Paulo) e asseverar que
   o instante persistido e o reexibido são os mesmos digitados — **teste que falha hoje** (o código
   carimba `tzinfo=utc` sobre horário local). É o guard de regressão do bug 2.3b.
2. **`definir_senha`** — happy path (hash gerado, senha verificável), `ValueError` se vazia,
   `AuditLog` criado **sem o valor da senha** no snapshot (asserir que `previous_state`/`new_state` não
   contêm a senha em texto puro).
3. **`regenerar_token_qr`** — token muda, token antigo deixa de validar, `AuditLog` criado,
   `ValueError` se não encontrado.
4. **`folha_ponto_deducao`** — dedução abate o saldo correto do banco de horas, `AuditLog` criado,
   `ValueError` em tipo/minutos inválidos. (Mexe em saldo → regressão financeira.)
5. **`folha_ponto_deletar_batida`** — exige `motivo` não vazio, audita snapshot completo antes de
   excluir, recalcula o dia.

#### 🟡 Prioridade 2 — Agregações do `RHService` (read-only, mas lógica densa)

Sem mutação (isentas de audit-test), mas a lógica de montagem é complexa e regride fácil. Testar
**correção do cálculo** e os **edge cases**:

- **`folha_ponto_mes`** — montagem das 10 colunas CLT: dia com batidas completas, dia ímpar de batidas
  (`needs_review=True`), dia sem batida, totais (`total_minutos`/`saldo`/`expected`), virada de mês
  (dez→jan), `ValueError` se funcionário não encontrado.
- **`matriz_batidas_mes`** — contagem por funcionário × dia, identificação de fins de semana, funcionário
  sem batida (dict vazio), fronteira do último dia do mês.
- **`resumo_mensal`** — somas com `coalesce` em mês vazio (retorna zeros, não `None`), contagem de
  `needs_review`, contagem de ativos.
- **`alertas_revisao`** — só retorna `needs_review` dentro da janela, só funcionários ativos, ordenação
  por data desc.
- **`listar_com_filtros`** — cada filtro isolado e combinados: `status` ativo/inativo/todos, `area_id`,
  busca por nome e por CPF (case-insensitive), ordenação por nome.

#### 🟢 Prioridade 3 — Rotas restantes (smoke + permissão)

Garantir contrato HTTP e RBAC, sem reimplementar a lógica já coberta no service:

- `reprocessar_ponto` — datas válidas reprocessam; datas inválidas/ausentes dão flash de erro; respeita
  `funcionarios.edit`.
- `banco_horas_funcionario` — 200 com funcionário válido; redireciona se inexistente; respeita `view`.
- `folha_ponto_pdf` — retorna `application/pdf` com `Content-Disposition` correto; respeita
  `folha_ponto.imprimir`.
- `qrcode_png` / `regenerar_qrcode` — self-serve liberado vs. terceiros exigindo permissão; 404 se
  inexistente; gera token na primeira visualização. (Atualizar quando 2.7b criar `qrcode.view`.)
- Cada rota: o par padrão **sem sessão → redireciona** e **sem permissão → 403**.

#### Convenções

- SQLite in-memory, fixture `db` autouse; nada toca o banco real.
- Toda mutação testada assere **exatamente um** `AuditLog` com `action`/`entity_id` corretos.
- Testes de timezone devem fixar o `system.timezone` esperado e não depender do fuso da máquina de CI.
- Meta incremental: subir `RHService` de **0%** para cobertura dos 5 métodos antes de iniciar a Escala
  (2.3), que vai **reescrever** a fonte de `expected_minutes_snapshot` — sem rede de teste, a regressão
  no banco de horas passa despercebida.

#### Checklist completo de cobertura (rastreável)

> Cada item é um caso de teste a escrever. Marcar `[x]` ao implementar. Os já cobertos hoje aparecem
> marcados para dar a foto completa do módulo. Arquivos-alvo entre parênteses.

> **Reauditado 31/jul/2026** contra os arquivos de teste reais (não só o checklist, que estava
> desatualizado — vários itens marcados `[ ]` já tinham teste desde sessões anteriores). Corrigido
> abaixo; only os itens realmente sem teste continuam `[ ]`.

**`FuncionarioService` (`tests/services/test_funcionario_service.py`)**
- [x] `criar` — happy path, CPF formatado, nome com espaços, defaults de jornada
- [x] `criar` — `AuditLog(create)` criado + `user_id` do ator
- [x] `criar` — `ValueError` em CPF duplicado, CPF inválido, nome vazio
- [x] `atualizar` — altera campos, captura estado anterior no audit, ignora campos não permitidos
- [x] `atualizar` — `ValueError` se não encontrado
- [x] `desativar` — soft-delete, `AuditLog`, `ValueError` se já inativo / não encontrado
- [x] `definir_senha` — hash gerado e verificável (happy path)
- [x] `definir_senha` — `ValueError` se senha vazia
- [x] `definir_senha` — `AuditLog` criado **sem** a senha em `previous_state`/`new_state`
- [x] `regenerar_token_qr` — token muda e o antigo deixa de validar
- [x] `regenerar_token_qr` — `AuditLog` criado; `ValueError` se não encontrado
- [x] `reativar` — inativo→ativo, `AuditLog`, `ValueError` se já ativo / não encontrado
- [ ] `buscar_por_cpf` — retorna ativo por CPF válido; `None` se CPF inválido ou inativo **(único
      gap real do service)**

**`RHService` (`tests/services/test_rh_service.py`)** — ✅ **49 testes, completo.**
- [x] `resumo_mensal`, `alertas_revisao`, `listar_com_filtros`, `folha_ponto_mes`,
      `matriz_batidas_mes`, `funcionarios_de_folga` — todos os casos do checklist original cobertos.

**Helpers do blueprint (`tests/blueprints/test_rh_routes.py`)** — ✅ **completo**
(`TestParseJornada`, `TestAplicarSenha`, `TestAplicarRole`).

**Rotas RH (`tests/blueprints/test_rh_routes.py` + `test_rh_folha_ponto_timezone.py` +
`test_rh_ponto_admin_routes.py`)**
- [x] dashboard, listar, novo, editar, desativar — fluxos e validações **base**
- [x] `folha_ponto` (view), `folha_ponto_deletar_batida`, `folha_ponto_deducao` (válida + tipo
      inválido + minutos inválidos), `folha_ponto_pdf`, `reprocessar_ponto` — classes de teste
      próprias existem para cada um
- [x] **timezone da folha-ponto (guard do 2.3b)** — arquivo dedicado `test_rh_folha_ponto_timezone.py`
- [x] `banco_horas_funcionario`, `qrcode_png`, `regenerar_qrcode` — cobertos em
      `test_rh_ponto_admin_routes.py` (2.8 P3, entregue nesta sessão)
- [ ] dashboard — `mes`/`ano` inválidos no querystring caem no mês atual (ramo `except`) — não
      verificado explicitamente
- [ ] dashboard — cálculo de mês anterior/próximo na virada de ano (jan→dez, dez→jan)
- [ ] `folha_ponto_pdf` — CPF nulo → filename `sem_cpf` (caso específico, não confirmado)
- [ ] `editar_funcionario` — editar **inativo** redireciona por ramo `not f.ativo` (distinto de
      "não encontrado") — não confirmado como caso isolado

**Decisão resolvida (ver D17):**
- [x] Escopo por área na listagem de RH — ✅ implementado jul/2026 (commit `35b0b28`):
  `escopo_area_id` em `RHService.listar_com_filtros`, coberto por `funcionarios.view_all`.

**Definition of done da rede de regressão de RH:** ✅ **essencialmente atingido.** Resta só
`buscar_por_cpf` (service) e os 4 casos de borda de rota listados acima — nenhum deles é
regressão crítica (P1); são refinamento de cobertura, não dívida de risco.

### 2.9 — Dívida técnica e UX do módulo de RH atual

> **Origem:** revisão de integridade do módulo de RH (jun/2026). Melhorias no código **já existente**,
> independentes das features novas (2.1–2.6). Sem migration salvo onde indicado. Os itens de performance
> são de baixo risco e alto retorno — devem vir antes da Escala (2.3), que multiplica o volume de leitura.

#### Performance / código

- **2.9a — N+1 de queries na listagem.** ✅ **JÁ ESTAVA FEITO** (verificado 28/jul/2026 por medição de
  queries): `listar_com_filtros` já aplica `joinedload(Funcionario.area, Funcionario.role)` — a
  listagem inteira custa **2 queries**.
- **2.9b — Paginação na listagem e na matriz.** ✅ **JÁ ESTAVA FEITO** (idem): `listar_com_filtros` e
  `matriz_batidas_mes` já usam `.paginate(error_out=False)`; a matriz agrega com um único `GROUP BY`
  escopado à página → **3 queries**.
- **2.9a′ — N+1 real: folgas dia-a-dia (achado da medição, 28/jul/2026).** ✅ **FEITO.** A medição que
  descartou 2.9a/2.9b revelou o N+1 que de fato existia, introduzido pelo próprio 2.6/2.1b:
  `funcionarios_de_folga(dia)` custa 3 queries e era chamado **uma vez por dia** dentro de laços.
  Novo `RHService.folgas_no_periodo(inicio, fim)` — mesma regra de negócio, **3 queries para todo o
  intervalo**. Aplicado em `RelatorioService.folgas_periodo` (**90 → 3 queries** em 30 dias) e em
  `OrganizacaoService.composicao_no_periodo`; o custo de diaristas do relatório de equipe virou um
  único `GROUP BY` em vez de um `COUNT` por membro (**94 → 7 queries**). Equivalência provada contra
  os dados reais do staging: 61 dias, 121 folgas, **zero divergências** (inclusive na ordem).
  5 testes novos. Sem migration.
- **2.9c — Integridade do `banco_horas_acumulado` (coluna denormalizada).** ✅ **FEITO.** Achado ao
  implementar: a metade **corretiva** já existia (`PontoService.recalcular_banco_global`, que recalcula
  do zero e audita) — o que faltava era a **detecção**, sem a qual o corretor só é usado por quem já
  desconfia. Novo `RHService.divergencias_banco_horas(apenas_ativos=True)`: verifica o invariante
  `banco_horas_acumulado == Σ TimeDay.saldo_final_minutos − Σ TimeBankDeduction.minutos_abatidos`
  em **3 queries no total**, independentemente do nº de funcionários, e devolve só quem divergiu,
  ordenado pela maior diferença absoluta. 7 testes novos (incluindo a integração com o corretor).
  Rodado contra o staging: **nenhuma divergência — invariante intacto**. Read-only, sem migration.
- **2.9c′ — Ciclo detectar → avisar → corrigir fechado.** ✅ **FEITO (28/jul/2026).** O detector
  sozinho não bastava: ninguém rodaria o corretor sem saber que precisa. Entregues:
  - **Job diário** `integridade_banco_horas` no APScheduler (cron 03h30, ao lado de
    `verificar_atrasos`/`finalizar_ausencias`) → `AvisoService.verificar_integridade_banco_horas()`.
    Notifica supervisores da área do afetado (mesma regra `avisos.receber_alertas` dos alertas de
    atraso) **+ super admins** via novo `_buscar_super_admins()` — drift é problema financeiro
    transversal, e `_buscar_supervisores` (escopado por área) deixaria de fora quem pode agir.
  - **Anti-spam:** não recria aviso se o destinatário já tem um **não lido** sobre o mesmo
    funcionário; o alerta some sozinho quando a divergência é corrigida. O próprio afetado nunca
    é notificado (não é ele quem corrige).
  - **Painel** no dashboard de RH (`#integridade-banco`), visível só com `folha_ponto.view`, que
    **só aparece quando há divergência** — condição de exceção, não métrica de rotina.
  - **Rota de correção** `POST /rh/funcionarios/<id>/recalcular-banco` (`ponto.edit_admin`,
    mais restritiva que o `funcionarios.edit` do `reprocessar_ponto`, por mexer em dado
    financeiro), delegando ao `PontoService.recalcular_banco_global` já existente e auditado.
  - 12 testes novos (6 de service + 6 de rota/painel); suíte completa em **1292** passando.
- **2.9d — Consistência de `cpf` na fronteira.** Confirmar que não há caminho de inserção/atualização que
  escape de `validar_cpf` (hoje garantido pelo service). Teste de guarda + revisão de qualquer escrita
  direta ao model.

#### UX/UI (mobile-first, `var(--primary)`)

- **2.9e — Export tabular da lista (CSV/XLSX).** Demanda clássica de RH (levar para planilha). Distinto do
  PDF do `RelatorioService` (2.6) — é o dump da listagem filtrada. Respeitar as mesmas permissões da
  listagem e registrar `AuditAction.export`.
- **2.9f — Busca com debounce + empty state rico.** Debounce no campo de busca; estado vazio claro quando
  filtros combinados (q + área + status) não retornam nada, com ação de limpar filtros.
- **2.9g — Avatar com iniciais nos cards.** Gerar avatar a partir das iniciais do nome (sem depender de
  upload de foto) para escaneabilidade rápida da lista no celular. Cor derivada de `var(--primary)`.
- **2.9h — Confirmação de ações destrutivas.** Modal de confirmação para desativar funcionário e,
  sobretudo, regenerar QR code — esta última **invalida o crachá físico** e merece aviso explícito do
  impacto antes de confirmar.

#### UX de Organização (Áreas/Funções/Equipes) — quick wins sobre o módulo existente (jul/2026)

> Melhorias de baixo custo (só template + consumo de services já existentes, sem migration) que atacam
> o atrito diário do operador **antes** do 2.1b chegar. Podem ser feitas a qualquer momento.

- **2.9j — Hub "Organização" com abas.** ✅ **FEITO (jul/2026, commit `dd6b7ff`).** Partial
  `organizacao/_tabs.html` (cabeçalho "Organização" + nav de abas Funções | Equipes | Áreas, mesmo
  idioma visual das abas do dashboard RH) incluído nas três listagens; cada aba só aparece com a
  permissão de view correspondente; links "Gerenciar áreas →" removidos (redundantes).
- **2.9k — Card "Equipes de hoje" no dashboard RH.** ✅ **FEITO (jul/2026, commit `c81a209`).**
  `OrganizacaoService.equipes_do_dia(data, folgas=None)` cruza membros de cada equipe ativa com
  `funcionarios_de_folga`; card entre "Presença de hoje" e a Planilha de Batidas mostra, por equipe,
  contador disponíveis/total colorido por cobertura e chips por membro — quem está de folga aparece
  riscado com o motivo (não some da lista). Read-only, sem migration; 6 testes novos.
- **2.9l — Validação de disponibilidade ao montar equipe.** ✅ **FEITO (jul/2026, commit `b5f8d62`).**
  `OrganizacaoService.alertas_disponibilidade(data, equipe_id=None)` consolida três checagens:
  folga/ausência na data (`funcionarios_de_folga`), já alocado em outra equipe ativa (exclui a própria
  em edição) e diarista sem `valor_diaria`. O picker de membros do `editar_equipe` exibe chips âmbar
  de aviso sob cada nome sinalizado. Read-only, sem migration; 6 testes novos.
- **2.9m — Cor estável por área (linguagem visual transversal).** ✅ **FEITO (jul/2026, commits
  `4d67dd0` + `0fac92e`).** Paleta categórica de 8 tons no `_design_system.html` (variantes
  light/dark), componentes `.area-chip`/`.area-dot`. **Cor editável pelo operador:** `Area.color_index`
  (0-7, nullable; migration `969bbd4eb078`) com seletor de swatches no form da área; NULL = cor
  automática derivada do id (`cor_indice` property). Aplicado em: lista de funções, cards de equipes,
  lista de áreas (dot), card "Equipes de hoje" e tabelas de colaboradores. A escala e a timeline
  (2.1b) adotam a mesma classe quando chegarem lá.
  - ✅ *Achado colateral resolvido (commit `5c070a2`):* o drift de nomes de índices em
    `sistur_ia_usage_log` foi reconciliado **no model** (índices declarados em `__table_args__` com os
    nomes `ix_ia_usage_*` que a migration `fca5b8a12020` criou no banco) — sem migration nova e sem
    tocar o banco; `flask db migrate` agora reporta "No changes in schema detected".
- **2.9n — Contadores + avatares empilhados nos cards de equipe.** Complementa 2.9g: no card da equipe,
  avatares de iniciais empilhados (`AB` `CD` `+3`) em vez de lista de nomes, mais contadores de nº de
  membros, funções cobertas e próximo agendamento — o operador decide se precisa abrir o card sem abrir.
- **2.9o — "Desfazer" em vez de só confirmar.** Como Áreas/Funções/Equipes usam soft-delete, complementar
  o modal de confirmação com um flash "Desativada. **Desfazer**" por alguns segundos — mais rápido e
  igualmente seguro para ações reversíveis (o modal continua para as irreversíveis, ex.: regenerar QR).
- **2.9p — Slug como detalhe técnico.** O slug de Área é imutável e serve a integrações (identificador
  estável) — é informação de TI, não do operador. Tirar da linha principal da listagem (deixar em
  tooltip ou só no form de edição) reduz ruído para quem usa a tela todo dia.

#### Segurança

- **2.9i — Escopo por área na listagem.** ✅ **FEITO (jul/2026, commit `35b0b28`)** — ver **D17**.

### 2.10 — Organização de Tarefas (genérica por módulo, local/venue e responsável) — ✅ ENTREGUE (jul/2026)

> **Status:** implementado na `develop` (commit `8f6dd98`, migration `0e21cb1d31aa`). Entregue:
> models `Tarefa`/`TarefaResponsavel`, `TarefaService` (CRUD auditado, status com notificação de
> conclusão ao criador, responsáveis N:N notificados via Aviso com `referencia_tipo='tarefa'`,
> observações do coordenador acumuladas com data, listagem ordenada por prioridade→prazo, soft
> delete), grupo RBAC `tarefas`, quadro kanban em `/tarefas` (3 colunas, chips de prioridade, badge
> de atraso, cor por área, ações rápidas, filtros) e form com seletor de responsáveis + histórico
> de observações. 26 testes; rotas no `api_catalog.md`.
> **Ainda não feito:** visão em quadrantes (D20 — segunda visualização), mini-painel embutido por
> módulo/timeline, integração com Aprovações (usa a base do 2.11 quando o fluxo existir), sugestão
> de tarefas por IA (C1).

#### 2.10a–2.10e — Evolução do Kanban (gap analysis do módulo Ágil/RH, jul/2026)

> **Origem:** gap analysis técnico (jul/2026) cruzando o codebase com os requisitos do "Agile & HR
> Management Module". Conclusão: ~70% já entregue nas Fases B–E; o gap real são cinco entregas
> incrementais, sem refatoração estrutural. Ordem de execução = ordem abaixo (backend → UI).

- **2.10a — Isolamento de visibilidade do quadro.** ✅ **FEITO (jul/2026, commit `e928039`).**
  `tarefas.view` agora é escopado: membro da equipe + responsável + criador; nova ação
  `tarefas.view_all` dá o quadro completo (padrão `audit.view/view_all`). Policy no service
  (`listar(visor_id=...)` + `visivel_para()` como **guard de IDOR** em editar/status/deletar —
  tarefa fora do escopo responde "não encontrada"); filtro de equipes lista só as do usuário.
  Sem migration; 15 testes novos (8 service + 7 smoke, incluindo o par IDOR). O padrão de policy
  aqui serve de referência para o **D17** (escopo do RH).
- **2.10b — Comentários + @menções.** ✅ **FEITO (jul/2026, commit `8989135`, migration
  `85ed228309bb`).** `TarefaComentario` (soft-delete) + `comentar`/`deletar_comentario` (autor exclui
  o próprio; terceiro exige moderação via `tarefas.edit`). Parser de `@nome` casa primeiro/último nome
  de ativos sem acento/caixa → Aviso com `referencia_tipo='tarefa'`; autor não é notificado; token
  desconhecido é ignorado. Rotas atrás de `tarefas.view` + escopo 2.10a (inclusive via a tarefa do
  comentário). UI provisória: seção de comentários na tela de edição + contador 💬 no card
  (selectinload, sem N+1) — migra para o modal no 2.10d. 13 testes + smoke HTTP.
- **2.10c — Checklist de subitens + Threads de comentários.** ✅ **FEITO (jul/2026, commit
  `5589d4f`, migration `939b2641c2b6`).** Checklist: `TarefaChecklistItem` +
  adicionar/alternar/remover (auditados; remoção preserva conteúdo no snapshot), seção no modal com
  barra de progresso e input rápido, chip `n/m` no card (verde quando completo). **Threads (pedido
  jul/2026, estilo Reddit):** `parent_id` em `TarefaComentario` — N respostas por comentário em
  ramificações; autor do pai recebe Aviso de resposta (sem auto-aviso, sem duplicar com menção);
  árvore com poda (`arvore_comentarios`): removido com respostas vira placeholder, folha removida
  some; render recursivo no modal com trilho indentado (profundidade visual limitada a 5) e composer
  "Responder" inline. 16 testes + smoke HTTP.
- **2.10d — Modal do card.** ✅ **FEITO (jul/2026, commit `37fd46d`).** Clicar no card abre modal
  (fetch de `GET /tarefas/<id>/detalhe`): status, título, chips, descrição, avatares dos
  responsáveis, observações do coordenador (colapsáveis) e **thread de comentários com composer** —
  comentar agora é acessível direto do quadro. Submits internos via fetch sem reload (fragmento
  recarregado); fecha por ✕/backdrop/Esc; clique guardado contra menu/botões e drag recém-terminado;
  404 para tarefa fora do escopo. A aba **Checklist** entra quando o 2.10c existir.
- **2.10e — Seletor de quadro por equipe.** ✅ **FEITO (jul/2026).** Seletor proeminente
  (`kb-equipes-nav`, abas roláveis) no quadro de equipe, persistido na URL via `equipe_id`, no
  lugar do `<select>` discreto — mesma lista `equipes` já escopada pelo backend, só mudou a
  apresentação. **Escopo reduzido a pedido do usuário:** a seção "Minhas equipes" no portal do
  colaborador do escopo original **não entra** — "Não precisa de uma seção minhas equipes no
  portal do colaborador, mas pode prosseguir com o 2.10e". Só templates, sem migration; 5 testes
  novos em `test_tarefas_routes.py`.
- **2.10f — 🐞 BUG (✅ CORRIGIDO): não dá para marcar pessoas nem tarefas nas threads de comentários.**
  *(Reportado pelo usuário em 28/jul/2026.)*

  **Diagnóstico.** A menção de **pessoas** existe no backend desde o 2.10b (`_mencionados` faz
  regex `@nome` → Aviso), mas é **inutilizável na prática**, por três motivos que se somam:
  1. **Sem UI de seleção.** Não há autocomplete/@-picker em nenhum dos dois composers
     (`_detalhe.html` do modal e `form.html`). O usuário precisa adivinhar e digitar o nome exato
     às cegas — o placeholder é a única pista de que o recurso existe. Pior: `detalhe_tarefa`
     nem passa a lista de funcionários ao template, então o modal não tem dados para sugerir.
  2. **Menção acertada é invisível.** O texto é renderizado escapado e cru
     (`{{ no.c.texto }}`), sem destaque nem link — uma menção que funcionou fica idêntica a
     texto comum, então não há retorno de que deu certo.
  3. **Regex frágil.** `@([A-Za-zÀ-ÖØ-öø-ÿ]+)` casa só letras e apenas primeiro **ou** último
     nome. Falha silenciosamente em nome composto (`@Ana Gonçalves`), hífen, apóstrofo e dígito —
     e nome do meio nunca casa. Boa parte das tentativas reais vira no-op sem aviso nenhum.

  Já a menção de **tarefas** (`#123`) **não existe em lugar nenhum** — sem parser, sem
  notificação, sem render, sem teste.

  **✅ CORRIGIDO (28/jul/2026).** Sem migration — a resolução continua sobre o texto:
  - **`resolver_mencoes` / `segmentos_mencoes`**: fonte única consumida pela notificação **e**
    pela renderização, então destaque e aviso não podem discordar. O service devolve
    *segmentos* (nunca HTML) e o Jinja escapa cada um — sem superfície de XSS.
  - **Nome longo casa inteiro:** casa o nome **mais longo** possível (até 5 palavras), porque
    nome real tem partícula. Achado só no teste contra o staging: `@Alice Rodrigues de Araujo`
    destacava apenas `@Alice` e o resto virava texto solto — o picker inseria um nome que o
    render não sabia destacar. `@Alice falou` continua casando só `@Alice`.
  - **Referência `#<id>`:** vira link navegável (abre o modal da tarefa citada no quadro) e
    notifica responsáveis + criador **da tarefa citada** — o aviso aponta para ela, é o contexto
    dela que mudou. Autorreferência e id inexistente/deletado viram texto comum.
  - **@-picker com autocomplete** nos dois composers, em partial compartilhado
    (`_mencao_picker.html`), por **delegação no document** — o fragmento do modal é substituído
    a cada submit, então listener preso ao textarea morreria junto. Setas/Enter/Tab/Esc,
    `mousedown` para não perder o foco, e a mesma normalização do servidor.
  - **Sem N+1:** `arvore_comentarios` monta o índice de nomes **uma vez** por thread
    (2 queries para 12 comentários com menção) — com teste de regressão que falha se voltar.
  - 20 testes novos (16 service + 5 rota, incl. XSS e o guard de N+1); suíte em **1313**.

  **Complemento pedido pelo usuário (28/jul/2026) — ✅ FEITO.** Notificação confirmada
  funcionando ponta a ponta; o que faltava era torná-la *acionável* e o realce *pessoal*:
  - **Realce de quem lê:** menção ao próprio usuário logado ganha `.mencao-pessoa--eu` (fundo
    sólido) e o comentário inteiro ganha `.comentario--me-citou` (borda + faixa lateral) — achar
    onde fui citado deixa de exigir ler a thread inteira.
  - **Menção a item de checklist (`#i<id>`):** aponta para o subitem, não só para a tarefa. Não
    colide com `#<id>` porque a sintaxe de tarefa exige dígito logo após o `#`.
  - **Autocomplete do `#`:** lista tarefas **e** itens, restrito ao escopo do quadro (2.10a),
    para o picker não virar um índice de tarefas de outras equipes.
  - **Link no aviso:** avisos de menção/resposta passaram a gravar
    `referencia_tipo='tarefa_comentario'` com o **id do comentário** (antes era o da tarefa) —
    sem isso não havia como ancorar. O módulo de Avisos monta
    `/tarefas/?tarefa=<id>&comentario=<id>`; o quadro abre o modal, rola até o comentário e o faz
    piscar. Referência órfã não vira link. Citação `#<id>` segue referenciando a tarefa citada.
  - 11 testes novos (8 service + 3 rota) + arquivo `test_avisos_link.py`; suíte em **1324**.

**Objetivo:** um sistema de tarefas **leve e genérico** para a operação criar, atribuir e acompanhar
tarefas em qualquer área do empreendimento, **sem engessar** o software a um fluxo fixo. Permite tanto
tarefas gerais quanto tarefas específicas de um módulo, de um local/venue ou de uma área — com o mesmo
modelo.

> **Princípio (anti-engessamento):** os vínculos (módulo, venue, área, responsável) são todos
> **opcionais e combináveis**, nunca obrigatórios. Uma tarefa pode ser solta, de um módulo, de um venue,
> de uma área, ou de um responsável — sem ramificar o schema por "tipo de tarefa".

- **Novo model `Tarefa`** (`app/models/tarefa.py`, tabela `sistur_tarefas`):
  - `id`, `titulo`, `descricao` (Text), `status` (Enum `ABERTA`/`EM_ANDAMENTO`/`CONCLUIDA`/`CANCELADA`,
    `native_enum=False` — mapeia o fluxo "Não iniciada → Em andamento → Concluída" do quadro visual),
    `prioridade` (Enum `BAIXA`/`NORMAL`/`ALTA`/`URGENTE`, `native_enum=False` — **atribuída e gerida
    pelo coordenador**), `prazo` (Date/DateTime, nullable).
  - **Vínculo genérico:** `modulo` (String — ex.: `"reservas"`, `"rh"`, `"estoque"`), `source_id`
    (FK opcional → `ReservaSource`, o "local/venue"), `area_id` (FK opcional → `Area`) e `equipe_id`
    (FK opcional → `Equipe`, 2.1/2.1b). Os quatro são **opcionais** → a combinação define o alcance
    da tarefa.
  - **Checklist por período (brainstorming jul/2026):** `periodo_tipo` (Enum `DIA`/`SEMANA`, nullable)
    + `periodo_referencia` (Date, nullable — o dia, ou a segunda-feira da semana) — permite configurar
    tarefas/checklists **por Dia ou por Semana** dentro de uma equipe agendada (2.1b), sem ramificar o
    schema por "tipo de tarefa".
  - **`observacoes_coordenacao`** (Text, nullable) — campo para o coordenador documentar observações
    intrínsecas e detalhadas da tarefa. **Persistido de forma estruturada** justamente para alimentar o
    motor de relatórios (2.6 — Caminhos A e B), não como anotação solta.
  - `criado_por_id` (FK `Funcionario`), `criado_em`/`atualizado_em`, soft-delete (`deleted_at`).
- **Responsáveis (N:N)** `sistur_tarefa_responsaveis` (`tarefa_id`, `funcionario_id`) — uma tarefa pode ter
  um ou mais responsáveis; reaproveita `Funcionario`/`Equipe` (2.1) como destino de atribuição.
- **Service `TarefaService`** — CRUD + atribuir/remover responsável + transição de status, **tudo
  auditado** (`AuditService`, snapshots before/after). Sem imports Flask (Regra #2).
- **Integração com Avisos:** ao atribuir/concluir, notificar o(s) responsável(is) via `AvisoService`
  (módulo já existe). Não reinventar notificação.
- **Integração com Aprovações:** tarefas que exigem aprovação seguem o fluxo de Aprovações e, quando a
  solicitação for multi-destinatário, a **regra de notificação compartilhada (2.11)**.
- **RBAC:** novo grupo `tarefas: [view, create, edit, atribuir, concluir, delete]`, com escopo por
  módulo/venue/área conforme a administração delegada por domínio (A10/D16) — um supervisor cria/gerencia
  tarefas do seu domínio.
- **UI — visualização híbrida de produtividade (brainstorming jul/2026):** quadro **Kanban** por status
  (colunas Não iniciada → Em andamento → Concluída) como visão principal, com chips de prioridade
  visíveis nos cards; **visão alternativa em quadrantes** (adaptação da Matriz de Eisenhower —
  prioridade × prazo) sobre os **mesmos dados**, sem schema separado (ver D20). Filtros por
  módulo/venue/área/equipe/responsável/período, mobile-first (kanban vira lista com filtro de status
  no celular), ação rápida de concluir/atribuir. Cada módulo pode embutir um "mini-painel de tarefas
  do módulo"; o detalhe da equipe na timeline (2.1b) embute o quadro do período.
- **Migration:** `sistur_tarefas`, `sistur_tarefa_responsaveis`.
- **Onde se encaixa (fase):** depende de **2.1** (Funções/Equipes e Áreas como responsáveis/escopo), de
  **2.1b** (vínculo com equipes agendadas e checklists por período) e do conceito multi-venue
  (`ReservaSource`); reaproveita **Avisos** e **Aprovações** (2.11). Boa pedida para uma **Fase E
  (operação)**, depois que a Escala/presença (Fase C) consolidar o uso de pessoas/áreas. Mais adiante, a
  IA (Obj. 1) pode **sugerir/abrir tarefas** automaticamente (ex.: "reserva sem pagamento há 2h" ou
  "função abaixo do mínimo no turno" viram tarefa) — conecta com C1.

### 2.11 — Aprovações compartilhadas: encerrar a notificação para todos ao ser resolvida — ✅ ENTREGUE (jul/2026)

> **Status:** implementado na `develop` (commit `85ab45a`, migration `9678c68120b9` com backfill).
> Entregue: vínculo polimórfico `referencia_tipo`/`referencia_id` em `sistur_avisos` (serve
> ajuste_ponto hoje; troca de turno/tarefas 2.10 amanhã), `AvisoService.encerrar_por_referencia`
> (marca lidos os avisos-irmãos dos demais aprovadores + aviso de desfecho "aprovada/rejeitada por
> Fulano", auditado), integração em `aprovar`/`rejeitar`, e concorrência amigável ("já foi aprovada
> por Fulano" — o primeiro a resolver vence). 7 testes novos.

**Problema:** quando uma solicitação de aprovação é enviada a **vários aprovadores** (ex.: ajuste de ponto,
troca de turno, aprovação de tarefa), todos recebem a notificação. Hoje, ao um deles aprovar/rejeitar, a
notificação **continua aparecendo** para os demais — gerando ação duplicada e confusão ("já foi aprovado?").

**Solução:** quando a solicitação for **resolvida** (aprovada **ou** rejeitada) por qualquer aprovador, a
notificação correspondente deve ser **encerrada para todos os outros destinatários** automaticamente.

- **Comportamento:** ao resolver, o serviço de aprovação encerra (marca como lidas/arquiva) **todas as
  notificações pendentes daquela mesma solicitação** nos demais aprovadores e, opcionalmente, emite um
  aviso de desfecho ("Solicitação X aprovada por Fulano"). Auditado.
- **Modelo:** o `Aviso` de aprovação precisa referenciar a solicitação de origem. Já existe
  `Aviso.ajuste_ponto_request_id`; **generalizar** para um vínculo polimórfico `referencia_tipo` +
  `referencia_id` para servir ajuste de ponto, troca de turno e tarefas (2.10) com o mesmo mecanismo.
- **Service:** método em `AvisoService` (ou no serviço de aprovação) que, na resolução, encerra os avisos
  pendentes irmãos (mesma referência). Reaproveita o padrão de `marcar_lido`/`marcar_todos_lidos`.
- **Concorrência:** tratar a corrida entre dois aprovadores — **o primeiro a resolver vence**; o segundo
  recebe feedback "já resolvido por Fulano" em vez de erro. Reaproveitar checagem de status atual / lock.
- **UI:** o badge do sino e a lista de avisos refletem o encerramento; o contador `ajustes_pendentes_count`
  (já no context processor `inject_avisos`) cai para **todos** quando um resolve.
- **Migration:** **nenhuma** se reaproveitar `ajuste_ponto_request_id`; **uma** se generalizar para
  `referencia_tipo`/`referencia_id` em `sistur_avisos` (recomendado, para servir 2.10 e troca de turno).
- **Onde se encaixa (fase):** é uma **maturação do módulo Avisos/Aprovações já existente** e
  **pré-requisito de qualidade** do fluxo de aprovação de tarefas (2.10) e da troca de turno (B.UI).
  Aplica-se já ao fluxo atual de `ajuste_ponto` (que hoje mostra `ajustes_pendentes_count` a vários
  aprovadores). Recomendado fazer **junto/antes de 2.10**.

### 2.12 — Renomear módulos pela UI (white-label interno) — ✅ ENTREGUE (jul/2026)

> **Status:** implementado na `develop` (commit `78509a7`). Entregue: catálogo
> `NOMES_MODULOS_PADRAO` + `get_nome_modulo`/`get_nomes_modulos` (1 query LIKE), context processor
> `inject_nomes_modulos`, card "Nomes dos Módulos" na aba Módulos de Configurações (input por módulo,
> vazio = volta ao padrão, grava só o que mudou, auditado), e consumo em: cards do dashboard do
> portal, títulos/topbar do quadro de Tarefas e rótulos da tela de Roles. 6 testes + smoke E2E
> (renomear → dashboard → quadro → reset). Sem migration.
> **Pendência menor:** títulos internos (h1) das demais páginas de módulo (RH, Estoque etc.) ainda
> são fixos — adotar `nomes_modulos` gradualmente ao tocar em cada template.

> **Origem:** pedido da diretoria (jul/2026) — o nome de exibição de um módulo precisa poder
> mudar sem deploy (ex.: "Tarefas" → nome escolhido pelo gestor). Prioridade imediata, antes
> dos demais pendentes.

**Objetivo:** o super admin renomeia qualquer módulo em Configurações e o novo nome aparece
em todo o sistema — card do dashboard, título/topbar das páginas, rótulos da tela de
permissões — sem tocar em código.

- **Armazenamento:** `SystemSetting` com chaves `modulo.<chave>.nome` (ex.: `modulo.tarefas.nome`
  = "Times"). **Sem migration** — o key-value de Configurações já existe e já é auditado via
  `ConfiguracaoService.set`.
- **Service:** `ConfiguracaoService.get_nome_modulo(chave, default)` + dict completo
  (`get_nomes_modulos()`) para o context processor.
- **Context processor:** injetar `nomes_modulos` em todos os templates (mesmo padrão do
  `inject_avisos`) — cards e títulos leem `nomes_modulos.get('tarefas', 'Tarefas')`.
- **UI:** Configurações → aba Módulos ganha um campo de nome ao lado de cada master switch
  (mesma tela, mesma permissão `is_super_admin`).
- **Pontos de consumo a atualizar:** cards do dashboard do portal, `topbar_title`/`<title>`
  das páginas de cada módulo, `MODULO_LABELS` do catálogo de permissões (override dinâmico
  na tela de Roles) e cabeçalhos internos (h1) das telas principais.
- **Escopo inicial:** módulos voltados ao operador — `tarefas`, `ponto`, `estoque`,
  `restaurante`, `reservas`, `rh`, `avisos`. A **chave interna não muda** (permissões, rotas
  e auditoria continuam estáveis); só o rótulo de exibição é configurável.
- **Testes:** service (get/set com default e fallback), context processor, e smoke de que o
  dashboard renderiza o nome customizado.

---

## Resumo das mudanças de schema (novas migrations)

| Mudança | Tabela | Origem |
|---|---|---|
| `tipo_contrato`, `valor_diaria` ✅ | `sistur_funcionarios` (alter) | 2.2 |
| `sistur_funcoes`, `sistur_equipes`, `sistur_equipe_membros` ✅ | novas | 2.1 |
| `sistur_escala_entradas` ✅ (migrations `418e3488f25b` + `9e1cd1afe63d`) | nova | 2.3 — **modelo enxuto** (`tipo`+`labels`), não `sistur_escalas`/`sistur_escala_turnos` |
| `sistur_equipe_agendamentos` ✅ (migration `67d6053ca1f9`) | nova | 2.1b |
| `sistur_tarefas` (incl. `equipe_id`, `periodo_tipo`/`periodo_referencia`, `prioridade`, `observacoes_coordenacao`), `sistur_tarefa_responsaveis` ✅ (migration `0e21cb1d31aa`) | novas | 2.10 |
| `sistur_avisos.referencia_tipo`/`referencia_id` ✅ (migration `9678c68120b9`, com backfill) | alter | 2.11 |
| `sistur_ia_usage_log` ✅ (migration `fca5b8a12020`) | nova | 1.1 |
| `sistur_secrets` ✅ (migration `c817d83bd6ee`) | nova | 1.2b |
| `sistur_role_permissions.source_id` ✅ (migration `l6m7n8o9p0q1`) | alter | 1.2a |
| (confirmar) flag "origem ia" em `sistur_bot_context_topics` | alter? | 1.4 |

> Cada migration é gerada com `flask db migrate` no container de staging (ver `.claude/skills/migration.md`) —
> aplicar com `flask db upgrade` e só então commitar o arquivo gerado.


### 2.13 — Tarefas no tempo, tarefas pessoais e hierarquia de visibilidade — ✅ CONCLUÍDO (29/jul/2026)

> **Origem:** brainstorming com o usuário (28/jul/2026), a partir do 2.10 já entregue. Três dores:
> (1) não dá para ver as tarefas **ao longo do tempo** (semana/mês); (2) o colaborador não tem onde
> **se autogerenciar** — tarefas próprias, não relacionadas a mais ninguém; (3) o supervisor precisa
> acompanhar essas tarefas pessoais e o que a pessoa fez, **sem** que colegas de mesmo nível vejam
> as dele.

**Achado que encolhe o trabalho:** três peças já existem no schema e estão subaproveitadas —
`periodo_tipo` (DIA|SEMANA) + `periodo_referencia` nunca foram consumidos por tela nenhuma, e o
escopo do 2.10a **já torna privada** uma tarefa sem `equipe_id` criada e atribuída à mesma pessoa.
Ou seja: tarefa pessoal já funciona por acidente; falta declarar a intenção e separar a superfície.

#### 2.13a — Eixo temporal (dia / semana / mês)

Hoje `periodo_tipo` é apresentado como "Recorrência", mas **não existe motor de recorrência** — é,
na prática, um rótulo de balde ("esta tarefa é da semana de X"). Assumir isso: renomear para
**Periodicidade** na UI e acrescentar `MES`.

- **Navegador de período** no topo do quadro (`◀ Semana de 28/jul ▶`) com seletor Dia | Semana | Mês.
- **Filtro por união:** `periodo_referencia` dentro da janela **OU** `prazo` dentro da janela. A união
  importa: pega tanto a tarefa *rotulada* como daquela semana quanto a que *vence* nela. Só um dos
  dois critérios esconderia metade das tarefas.
- **Sem migration:** o enum é `native_enum=False` e **não gerou CHECK constraint** no Postgres
  (verificado em `pg_constraint`) — é VARCHAR puro, então acrescentar `MES` não altera schema.

✅ **ENTREGUE (28/jul/2026).** `PeriodoTarefa.MES`; `TarefaService.janela_periodo(tipo, ref)` e
`periodo_adjacente(tipo, ref, passo)` (a navegação de mês anda pelas bordas para não estourar em
dia 31); `listar(janela_inicio=, janela_fim=)` com a união `periodo_referencia` OU `prazo`;
navegador `‹ Semana de 27/07 a 02/08 ›` + atalho "Hoje" no quadro, preservando os demais filtros;
form renomeado para **Periodicidade** com a opção "Do mês". 17 testes novos; suíte em **1346**.
Sem migration, como previsto.

#### 2.13b — Tarefas pessoais (autogerenciamento) — ✅ ENTREGUE (29/jul/2026)

- **Campo único:** `Tarefa.pessoal` (Boolean, default False, indexed — migration `337b5fe75e92`,
  aplicada com `server_default='false'` para não quebrar as 3 linhas já existentes no staging;
  o autogenerate do Alembic **não** copia o `default=` do model para `server_default` — é preciso
  adicionar à mão, senão `ADD COLUMN NOT NULL` falha em tabela não vazia. Confirmado no Postgres real
  antes de seguir). *Descartada a derivação* ("sem equipe + só eu como responsável"): é frágil —
  bastaria alguém me adicionar como responsável para a tarefa "virar pública" em silêncio. Intenção
  explícita é mais honesta e mais barata de consultar. **Imutável após criação**, igual `criado_por_id`.
- `pessoal=True` ⇒ `equipe_id` obrigatoriamente NULL — validado tanto em `criar` quanto em
  `atualizar` (defesa em profundidade: sem o segundo check, um POST malicioso na edição
  reintroduziria `equipe_id` numa tarefa já marcada pessoal, por baixo do capô).
- **Separação real das superfícies:** `TarefaService.listar(pessoal=...)` — o quadro de equipe
  sempre passa `pessoal=False`; o picker de menção `#` (2.10f) idem, **mesmo para quem tem
  `tarefas.view_all`** — o autocomplete não pode sugerir tarefas pessoais de terceiros.
- **Minhas Tarefas** (`GET /tarefas/minhas`) = minhas pessoais + tarefas de equipe onde sou
  responsável (faixa "Atribuídas a mim"). A lista de pessoais **nunca** usa `visor_id=None`
  (bypass de `view_all`) — é sempre o próprio id do ator, mesmo que ele tenha `tarefas.view_all`.
  **Correção após feedback (29/jul/2026):** a primeira versão era uma lista simples, sem kanban nem
  navegador de período — o usuário apontou que precisava de "estrutura semelhante às tarefas das
  equipes". Refeito reaproveitando o **próprio `quadro.html`** com `modo_pessoal=True`: mesmas
  colunas, mesmo arrastar-e-soltar, mesmo navegador de período (2.13a), mesmo modal. Duplicar o
  kanban só para trocar a fonte dos dados faria as duas telas divergirem na primeira mudança de UI.
  Os filtros de área/equipe/responsável somem no modo pessoal (a tela é de uma pessoa só); o de
  período fica. `minhas.html` foi removido.
- **`TarefaService.pode_ver`** — guard de IDOR unificado que substitui a chamada direta a
  `visivel_para` no blueprint: tarefa pessoal usa sempre `pode_ver_tarefas_pessoais` (2.13c),
  mesmo com `tarefas.view_all`; tarefa de equipe segue o 2.10a sem nenhuma mudança.
- **`TarefaService.pode_gerenciar`** (D25) — separado de `pode_ver`: tarefa pessoal só o dono
  cria/edita/muda status/exclui; quem está acima na árvore **vê e comenta**, não gerencia. Aplicado
  em `/editar` (GET e POST — sem tela de "só visualizar" ainda, então o não-dono é redirecionado com
  flash explicando), `/status`, `/deletar`, e nas três rotas de checklist.
- **Testado ao vivo no staging** (rollback aplicado): tarefa pessoal criada pelo super_admin real
  não aparecia no quadro de equipe, aparecia em Minhas Tarefas, e outro funcionário real do sistema
  não conseguia abrir `/detalhe` dela.
- 32 testes novos (19 service + 13 rota, incluindo o guard `tarefas.edit`-não-basta e o guard
  `view_all`-não-bypassa); suíte completa em **1426** (1394 → 1426).

#### 2.13c — Hierarquia de visibilidade (fundação — pré-requisito do 2.13b) — ✅ ENTREGUE (29/jul/2026)

> `TarefaSupervisao` (migration `538f465d2a01`, aplicada e confirmada no Postgres real, `\d` mostra
> os índices e FKs exatamente como projetado); `TarefaService.definir_supervisor` /
> `remover_supervisor` / `mapa_supervisao` / `supervisiona`; tela `/tarefas/supervisao` (formulário
> de atribuição + floresta por área), toda restrita a `super_admin` (D26). 27 testes novos (20
> service + 7 rota); suíte completa em **1373**. Smoke ao vivo no staging (rollback aplicado): a
> tela renderiza para o super_admin real; nenhuma área do staging tem hoje 2+ funcionários ativos
> com área definida, então o caminho de dados reais (atribuir e ver na árvore) ficou sem par para
> demonstrar — não é falha, é o estado atual dos dados de RH.
>
> **Revisão do mesmo dia (29/jul/2026, D28/D29).** O usuário corrigiu o desenho ao ler a proposta:
> faltava um sistema de **níveis nomeados** (Funcionário/Supervisor/Gerente/Sócio, cada um com regra
> própria — Gerência precisa cruzar áreas, Sócio precisa de bypass total) e faltava o **firewall
> ético** contra o próprio super_admin. Entregue no mesmo commit da revisão: `NivelTarefa` (enum) +
> `TarefaNivel` (tabela `sistur_tarefa_nivel`, migration `32755cb40c76`, aplicada e confirmada no
> Postgres); `definir_supervisor` revisado (mesma área só quando o subordinado é `FUNCIONARIO`;
> nível do supervisor precisa ser estritamente maior; Sócio nunca é subordinado); nova
> `pode_ver_tarefas_pessoais()` — fonte única para o 2.13b consumir, **sem bypass de
> `is_super_admin`**, validado ao vivo no staging contra o super_admin real (rollback aplicado). Tela
> `/tarefas/supervisao` ganhou formulário de nível, badges por pessoa e agrupamento "Liderança (sem
> área)" para raízes cross-área. +21 testes (17 service + 4 rota, incl. o teste do firewall);
> suíte completa em **1394**.
>

> **Por que hierarquia e não escopo por área.** O primeiro desenho tratava supervisão como escopo
> plano ("supervisor vê a área dele"). **D24 quebra isso:** se o supervisor guarda coisas sensíveis
> nas próprias tarefas pessoais, um supervisor **não pode** ver as de outro supervisor, ainda que
> na mesma área. Escopo plano não expressa isso; uma árvore expressa.

> **Por que árvore própria e não `Role.nivel` (revisado 28/jul/2026).** A primeira versão deste item
> propunha `Role.nivel` + `sistur_role_areas_supervisionadas`. O usuário identificou o furo: `Role`
> é **compartilhado** — duas pessoas com o mesmo cargo mas responsáveis por áreas diferentes
> ficariam presas ao mesmo escopo de supervisão, e qualquer coisa pendurada em `Role`/
> `RolePermission` acaba tocando o RBAC que os demais módulos também leem, contrariando o pedido
> explícito de manter essa hierarquia **exclusiva de Tarefas**. Desenho final: grafo **pessoa a
> pessoa**, numa tabela que Tarefas é dona sozinha.

**`sistur_tarefa_supervisao`** — `funcionario_id` (FK Funcionario, **único**: cada pessoa tem no
máximo um supervisor direto neste módulo), `supervisor_id` (FK Funcionario), `criado_em`.

**Validação na escrita** (service, não constraint de banco — precisa ler dois `Funcionario` e andar
pela árvore):
1. `supervisor_id != funcionario_id` — sem auto-loop.
2. `supervisor.area_id == funcionario.area_id`, **e ambos precisam ter área definida.** É esta
   checagem — não uma comparação de nível — que isola a árvore por área: uma aresta entre pessoas de
   áreas diferentes é estruturalmente impossível, não apenas filtrada depois.
3. Sem ciclo: sobe a cadeia a partir do novo `supervisor_id`; se `funcionario_id` aparecer no
   caminho, rejeita.

**Regra de visibilidade:**

```
vejo as tarefas pessoais de F  ⟺
      F == eu                                  (as minhas, sempre)
   ou sou super_admin                          (tudo)
   ou F está no meu SUBGRUPO na árvore          (descendente meu via supervisor_id, transitivo)
```

Implementação no mesmo padrão já usado no módulo (`indice_mencoes`, `folgas_no_periodo`): uma query
monta o mapa `{funcionario_id: supervisor_id}` da área inteira; `supervisiona(eu_id, alvo_id, mapa)`
sobe a cadeia em Python. Sem CTE recursiva, sem N+1 por verificação.

| Situação | Vê? | Por quê |
|---|---|---|
| Supervisor Cozinha → colaborador que reporta a ele | ✅ | está no subgrupo |
| Supervisor Cozinha → outro supervisor da mesma área | ❌ | não é descendente — são pares |
| Supervisor Cozinha → colaborador de outra área | ❌ | aresta entre áreas diferentes não existe |
| Gerente → colaborador 2 níveis abaixo dele | ✅ | subgrupo é transitivo |

> **Consequência explícita, não esquecimento:** quem está na raiz de sua árvore (sem supervisor
> atribuído) só tem as tarefas pessoais visíveis para o `super_admin`.

**Atribuição (D26):** tela própria dentro do módulo Tarefas, restrita a `super_admin` — não no
cadastro de RH, não no editor de Roles. Mantém a árvore isolada do resto do RBAC.

**Leitura ≠ edição (D25).** O guard do 2.10a hoje responde uma pergunta (`visivel_para`); passa a
responder duas, senão o supervisor herdaria edição junto com a leitura:

| Ação | Dono | Supervisor no subgrupo |
|---|---|---|
| Ver (conteúdo completo — D27) | ✅ | ✅ |
| Comentar | ✅ | ✅ |
| Criar / editar / concluir / excluir | ✅ | ❌ |

#### 2.13d — Histórico por colaborador — ✅ ENTREGUE (29/jul/2026)

"Saber as tarefas pessoais dele **e o que ele fez**" (D23) não é o quadro — é uma visão por pessoa:
entra o colaborador, sai o histórico (pessoais + de equipe, concluídas incluídas, no período), com o
mesmo filtro hierárquico. Caiu no `RelatorioService` (2.6) como mais um relatório da Central, em vez
de virar tela nova — reaproveitando preview, PDF (WeasyPrint), auditoria de `export` e a Análise por
IA (Caminho B) já existentes.

Entregue: `RelatorioService.historico_colaborador(funcionario_id, inicio, fim, observador_id)`;
tipo `colaborador` na Central (`/rh/relatorios`), com seletor de colaborador; template
`rh/relatorios/colaborador.html`; resumidor `_resumir_colaborador` no `RelatorioIAService`.
17 testes novos (9 service + 8 rota); suíte completa em **1451**.

- **Duas camadas de permissão, deliberadamente distintas** — a confusão entre elas seria o erro
  fácil aqui:
  1. *Sobre quem posso relatar* (`_colaborador_no_escopo`, no blueprint): eu mesmo,
     `relatorios.view_all`, minha própria área, ou alguém do meu **subgrupo** na árvore (2.13c) —
     que pode ser de outra área, quando sou Gerente. Fora disso, 404.
  2. *Se as pessoais dele entram no documento* (no service, via `pode_ver_tarefas_pessoais`).
     Passar no guard 1 **não** dá acesso ao conteúdo pessoal.
- **Omissão é declarada, não silenciosa.** Quando as pessoais não entram, o relatório traz
  `pode_ver_pessoais=False` e um aviso destacado no documento. Sem isso, o leitor concluiria que a
  pessoa simplesmente não tem tarefas pessoais — uma leitura errada e potencialmente injusta.
  O resumidor da IA recebe o mesmo flag, pelo mesmo motivo.
- **Tarefas de equipe entram sempre** — são operacionais e já visíveis no quadro para quem tem
  acesso ao relatório; restringi-las aqui seria inconsistente com o 2.10a.
- **Validado ao vivo no staging** (rollback aplicado): com uma tarefa pessoal criada por um
  funcionário real, o **super_admin real** do sistema gerou o relatório dele e recebeu
  `pode_ver_pessoais=False`, lista vazia, aviso de omissão no HTML e **nenhum vazamento do título**
  da tarefa — o firewall do D29 valendo também no relatório, não só no quadro.

#### Ordem de execução

1. **2.13a** — sem migration, não depende de nada, entrega valor sozinho.
2. **2.13c** — fundação hierárquica + UI de nível/áreas no editor de roles.
3. **2.13b** — pessoais, apoiadas na hierarquia (sem ela, "privado" não se sustenta).
4. **2.13d** — histórico, apoiado no 2.6.


---

## Faseamento sugerido

> ✅ **Fase D concluída (28/jul/2026)** — 2.6 Caminho A (`189fbb5`), Caminho B (`91fd212`) e 1.4
> (`bdc2fb4`). Com isso **todas as fases planejadas (0, A, B, C, D, E) estão fechadas**.
>
> **Reauditado 31/jul/2026.** A rede de regressão de RH (**2.8**) está praticamente completa —
> só falta `buscar_por_cpf` e 4 casos de borda menores de rota (não regressão crítica). O que
> genuinamente resta:
> - **1.2b** — cofre de segredos: falta migrar Chatwoot/SMTP/webhooks; decidir o destino da
>   config legada de Mercado Pago.
> - **2.7b item 2** — separar `funcionarios.reativar` de `funcionarios.desativar`? Recomendação
>   é manter unificado (sem demanda real de segregação ainda).
> - **2.9** — restam as melhorias de UX (2.9d export CSV/XLSX, 2.9e busca com debounce, 2.9f
>   avatar de iniciais, 2.9g confirmação de ações destrutivas, 2.9n contadores+avatares em
>   equipe, 2.9o "desfazer", 2.9p slug como detalhe técnico) — nenhuma bloqueante, todas de
>   baixo custo (só template + services já existentes).
> - **D19/D21/D22** — decisões em aberto, com recomendação já escrita, aguardando confirmação
>   do usuário se/quando o caso de uso aparecer (recorrência de agendamento de equipe; escopo do
>   relatório IA; "Projeto" como entidade no kanban).
> - **D20 (matriz de Eisenhower)** — adiada explicitamente pelo usuário, sem data.

**Fase 0 — Migração para PostgreSQL ✅ CONCLUÍDA (17/jun/2026)**
Staging e produção em Postgres + pgvector; código portável em `main`; harness do bot validado.
Destrava o pgvector para a detecção de redundância (1.4). **Fase A concluída — próxima frente: Fase D.**

**Fase A — Fundação de IA (Objetivo 1, base)** ← ✅ *concluída (jul/2026)*
1. ✅ `LLMService` + dependência `openai` + config + `ia_usage_log` (1.1). Integrado na `develop`
   (commit `59ce46c`). Falta apenas ativação de ambiente: `flask db upgrade`, dependências
   instaladas e `SISTUR_OPENAI_API_KEY` no `.env`.
2. ✅ Fundação de autorização para IA/tools (1.2a) — `ActorContext`, policies de Reservas,
   permissões escopadas por venue.
3. ✅ Tools read-only de Reservas (1.2) e RH (1.3), com escopo por área fechando **D17** — entregue
   jul/2026 (commit `35b0b28`). `ai_tools_service.py` despachado in-process pelo `LLMService`.
   ↳ *Remanescente menor:* `1.2b` (cofre de segredos) ainda não migrou Chatwoot/SMTP/webhooks.

**Fase B — Fundação organizacional de RH (Objetivo 2, base)** ← *concluída*
4. ✅ `tipo_contrato`/`valor_diaria` + curto-circuito de diaristas em avisos/atrasos (2.2).
5. ✅ Funções e Equipes + UI de montagem (2.1).

**Fase C — Escala e presença** ← ✅ *concluída (jul/2026)*
6. ✅ Escala visual + geração a partir da jornada (modelo `EscalaEntrada` enxuto) + presença do dia
   (`presenca_dia` + card) + `_get_expected_minutes` com D7/D18 + fator 2× de feriado +
   **publicar→notificar** via `AvisoService` (2.3).
7. ✅ Custo de diaristas (2.5) e **Folgas do dia** (2.4, service + painel).
   ↳ *Remanescente menor:* teto semanal do D18 sem spec fechada; `resumo_mes` sem consumo em tela.

**Fase D — Relatórios e CRUD assistido** ← ✅ *concluída (28/jul/2026)*
8. ✅ `RelatorioService` + PDFs estruturados (2.6 — **Caminho A**) — commit `189fbb5`; Central de
   Relatórios em `/rh/relatorios` com os quatro relatórios, incluindo o de equipe (agenda + pessoal
   + custo de diaristas + tarefas + observações do coordenador).
9. ✅ Relatórios enriquecidos por IA (2.6 — **Caminho B**) — commit `91fd212`; seção "Análise (IA)"
   opcional via `?ia=1`, sobre os mesmos agregados do Caminho A.
10. ✅ CRUD assistido do Bot Intelligence com detecção de redundância (1.4) — commit `bdc2fb4`;
    aba "Assistente de contexto" com revisão humana obrigatória antes de publicar.

**Fase E — Operação, equipes dinâmicas e tarefas** ← ✅ *concluída (jul/2026)*
11. ✅ Aprovações compartilhadas (2.11) — entregue jul/2026 (commit `85ab45a`); referência polimórfica
    em Avisos + encerramento dos avisos-irmãos + desfecho + concorrência amigável.
12. ✅ **Equipes dinâmicas com vigência temporal + timeline visual (2.1b)** — entregue jul/2026
    (commit `86a6004`); cruza automaticamente com folgas (2.4) para a disponibilidade por membro×dia.
    Pendências menores: clonar período (D19), rota de edição de agendamento, ordenação por
    disponibilidade no seletor de membros.
13. ✅ Organização de Tarefas (2.10) — entregue jul/2026 (commit `8f6dd98`); kanban + checklists por
    Dia/Semana + observações do coordenador. Pendências menores: visão em quadrantes (D20),
    mini-painéis embutidos, sugestão por IA (C1).

> A ordem não é rígida (o usuário não exigiu sequência), mas as dependências de dados
> (2.2 → 2.1 → 2.3 → 2.4/2.5; 2.1 → 2.1b → 2.10; 2.11 → 2.10) e de IA (1.1 → 1.2/1.3 → 1.4;
> 2.6-A → 2.6-B) recomendam esse encadeamento.

---

## Decisões em aberto (precisam de definição antes de codar)

- **D1 — Provider de LLM:** ✅ **DECIDIDO** — stack já é **OpenAI/GPT** (o bot WhatsApp usa `lmChatOpenAi`).
  `LLMService` plugável por higiene, default OpenAI, com **chave de API própria do Sistur (separada da do
  bot)** para rastrear gasto por aplicação. Refletido em 1.1.
- **D2 — Funcao vs Cargo:** já existe `Funcionario.cargo` (texto livre). `Funcao` (2.1) é uma entidade
  estruturada para escala. Mantemos os dois (cargo = contratual; função = operacional) ou unificamos?
- **D3 — Equipe é fixa ou por escala?** ✅ **DECIDIDO (jul/2026, brainstorming de equipes)** — as duas
  coisas, em camadas: `Equipe` permanece o agrupamento nomeado (2.1) e a **alocação temporal** entra por
  cima via `EquipeAgendamento` (2.1b) — equipes são **dinâmicas**, agendadas por período
  (dia/semana/mês/custom). A `EscalaEntrada` continua tratando o nível funcionário×dia (turno/folga); a
  timeline de equipes **cruza** as duas camadas para derivar disponibilidade, sem duplicar fonte de
  verdade. O modelo estático do protótipo é superado em favor do dinâmico.
- **D4 — Diarista e banco de horas:** confirmar que diarista fica 100% fora do banco de horas e do
  scheduler de atrasos (impacto em `AvisoService` e `BancoHorasService`).
- **D5 — Redundância no Bot Intelligence:** comparação textual simples basta no MVP, ou já investir em
  embeddings? *Recomendação:* começar textual, medir, evoluir.
- **D6 — Autonomia da IA:** confirmar que o assistente de contexto (1.4) **sempre** exige aprovação
  humana antes de publicar (sem auto-publish).
- **D14 — Permissões da IA:** ✅ **DECIDIDO** — a IA executa com permissões **iguais ou menores** que as
  do operador logado. Não existe "usuário IA" privilegiado. Toda tool recebe `actor_context` e passa por
  RBAC/escopo/redação de campos nos services/policies antes de qualquer dado chegar ao modelo.
- **D15 — Modo teste/sandbox do Sistur:** ✅ **DECIDIDO conceitualmente** — criar um modo controlado para
  testes automatizados, simulações e validação de IA/Bot Intelligence dentro do próprio Sistur. Este modo
  pode existir tanto no ambiente de teste quanto em produção, mas **não pode burlar RBAC, AuditService ou
  regras de negócio**. Em produção, deve ser restrito por configuração, permissão administrativa, banner
  visual claro, auditoria e isolamento/dry-run para evitar efeitos reais indesejados.
- **D16 — Administração delegada por domínio:** ✅ **DECIDIDO conceitualmente** — além do `super_admin`,
  o sistema terá supervisores por domínio/módulo (`supervisor_reservas`, `supervisor_rh`,
  `supervisor_estoque`, etc.) capazes de alterar permissões de pessoas dentro do domínio que administram.
  O supervisor **não** pode editar `super_admin`, não pode editar o próprio role, não pode conceder
  permissões fora do domínio e não pode conceder permissões que ele próprio não possui. Permissões de
  delegação seguem o padrão `roles.manage_<dominio>` e toda mudança continua gerando
  `AuditAction.permission_change`.

---

# Avaliação crítica e melhorias (revisão de arquitetura)

> Esta seção revisa o plano acima, corrige pontos arriscados e adiciona ideias de UI/UX
> e de eficiência. Itens marcados **⚠️** são correções que mudam o desenho; os demais são
> acréscimos.

## A. Ajustes e correções ao plano

- **⚠️ A1 — Escala vs. `jornada_semanal` (fonte de verdade da presença esperada).** Hoje o
  banco de horas calcula minutos esperados a partir de `Funcionario.jornada_semanal` /
  `minutos_esperados_dia` e grava `expected_minutes_snapshot` no `TimeDay`. A Escala (2.3) introduz
  uma **segunda** definição de "o que se espera do funcionário naquele dia". Se as duas coexistirem sem
  hierarquia, o banco de horas terá duas fontes divergentes e gerará `needs_review` falso.
  ✅ **Resolvido por D7 (25/jun/2026):** **jornada = base, escala = override por dia** — quando há
  entrada de escala no dia, ela define o esperado (FOLGA→0; NORMAL→minutos da jornada); sem entrada,
  cai na jornada. Some o `needs_review` falso e dá sentido real à escala. A regra de **hora extra por
  teto semanal + feriado** entra junto (ver **D18**).
- **⚠️ A2 — Como o diarista bate ponto?** Diarista pode não ter login por CPF nem `token_qr`. Definir
  se: (a) ganha cadastro leve + QR temporário, (b) presença confirmada manualmente pelo supervisor no
  painel do dia, ou (c) os dois. Impacta 2.2/2.3. **(D8)**
- **A3 — Embeddings: ✅ RESOLVIDO pela migração Postgres.** A stack agora roda **PostgreSQL com
  `pgvector` habilitado** (staging e produção). A detecção de redundância (1.4) pode usar **coluna
  `vector` + busca por similaridade nativa** (`<=>`) em `sistur_bot_context_topics`, sem a gambiarra de
  cosseno em Python. Os embeddings são **gerados pelo próprio Sistur** (ver D13), não por nó n8n.
- **A4 — Tools: contrato compartilhado, execução separada.** O endpoint `/api/v1/bot/tools-definition`
  já descreve as 7 funções. A IA interna (1.2/1.3) **reusa essas mesmas definições** (schema/contrato
  semântico) como fonte única, evitando catálogos divergentes — e as tools de RH (1.3) ampliam esse mesmo
  registro. **A execução, porém, é diferente por design:** o bot do n8n executa as tools via **HTTP** na
  Bot API; a IA do Sistur executa **in-process**, chamando os services Python direto (ver princípio do
  Objetivo 1). Mesma "lista de habilidades", caminhos de execução distintos.
- **A5 — Overlap de turno não é `UniqueConstraint`.** Impedir duplo-agendamento do mesmo funcionário
  em horários sobrepostos (2.3) exige validação no `EscalaService` (checagem de interseção de
  intervalos), não dá para resolver só com constraint de banco.
- **A6 — Guardrails de custo/latência da IA.** Adicionar ao `LLMService`: limite de tokens por
  chamada, timeout, rate-limit por usuário, e *kill switch* via `ia.habilitado` (SystemSetting) para
  cortar gasto instantaneamente sem deploy. Caching em Redis das read tools e do catálogo de contexto.
- **A7 — Permissões por domínio como fundação do produto.** A maturidade real do projeto depende de
  uma matriz explícita de permissões por domínio, não só roles genéricas. Antes de ampliar IA/tools,
  documentar e implementar permissões finas para Reservas (ver reserva, dados de contato, valores,
  pagamentos/descontos, exportação), RH (funcionário, ponto, banco de horas, ausências, salário/diária,
  dados pessoais, **visualizar/regenerar QR code de ponto**), Relatórios e Bot Intelligence. Essa matriz
  vira contrato único para UI, API, IA e PDF. O detalhamento das permissões finas de RH — incluindo a
  permissão específica de QR code — está em **2.7**.
- **A8 — Respostas da IA com fontes e links clicáveis.** Toda resposta operacional deve retornar
  metadados de grounding: tools usadas, filtros aplicados, total de registros considerados, dados
  omitidos por permissão e fontes clicáveis quando o volume for pequeno. Para muitos resultados, usar
  resumo + link para uma tela filtrada/export controlado, em vez de listar dezenas de links inúteis.
- **A9 — Modo teste/sandbox sem bypass de segurança.** Um modo teste no Sistur é uma boa ideia se for
  tratado como infraestrutura de validação, não como atalho. Deve permitir comportamentos específicos
  para testes automatizados e simulações (ex.: dry-run de publicação de contexto, respostas determinísticas,
  seed/fixtures, desativação de webhooks externos), mas sempre preservando RBAC, auditoria e validações.
  Em produção, só deve funcionar com feature flag explícita, permissão administrativa e trilha de auditoria.
- **A10 — Supervisores de domínio para amadurecer roles.** A arquitetura de permissões deve suportar
  administração delegada: um supervisor de Reservas gerencia permissões de Reservas; um supervisor de RH
  gerencia permissões de RH; e assim por diante. Isso reduz dependência do `super_admin` sem abrir
  escalada de privilégio. Regra de segurança: um supervisor só concede/remove permissões do domínio que
  administra e apenas permissões que ele próprio possui. Permissões como `roles.manage_*`,
  `audit.view_all`, `configuracoes.*` e `is_super_admin` permanecem sob controle de super admin.

## B. Ideias de UI/UX

### Escala (a tela visual — maior ganho percebido)
- **Clonar semana / templates de escala.** "Copiar semana anterior" e salvar modelos recorrentes. A
  Alice monta uma vez e reaplica — reduz o trabalho repetitivo a quase zero.
- **Validação em tempo real ao arrastar:** alerta visual imediato se a pessoa está de folga/férias,
  já alocada em outro turno, excede jornada semanal CLT, ou se uma função ficou abaixo do mínimo de
  pessoas no turno.
- **Mapa de cobertura (heatmap):** por função × faixa de horário, quantas pessoas escaladas vs.
  mínimo exigido → enxergar buracos de operação de relance.
- **Custo ao vivo:** ao incluir diaristas/turnos, mostrar o custo projetado da escala atualizando em
  tempo real (liga 2.5 à montagem). Mostra "estouro de orçamento" antes de publicar.
- **Publicar → notificar:** ao publicar, disparar `Aviso` (módulo já existe) a cada funcionário com
  seus turnos. No portal mobile, cada um vê "Minha escala".
- **Pedido de troca de turno:** funcionário solicita troca; supervisor aprova (integra com Aprovações).
- **Painel do dia (presença ao vivo):** lista os turnos do dia com status presente/atrasado/ausente
  por cor, atualizado pelo ponto. Reaproveita `AvisoService.verificar_atrasos` para destacar faltas.

### Equipes dinâmicas — timeline linear (2.1b)
- **Linha do tempo por equipe:** barras horizontais (uma por equipe agendada) sobre o eixo de datas;
  seletor **Dia / Semana / Mês**; clicar num intervalo abre o breakdown exato daquele range — membros,
  funções, disponibilidade por dia e tarefas do período.
- **Barras na cor da área + linha "hoje":** cada barra usa a cor estável da área (2.9m) e uma linha
  vertical marca o dia atual — orientação imediata sem ler rótulos.
- **Indisponibilidade visível na própria barra:** membro de folga/férias/atestado em dias do agendamento
  aparece com marcação nos dias afetados ("na equipe, indisponível qua–qui") — dados de 2.4/2.3, sem
  conferência manual.
- **Kanban de produtividade embutido:** dentro do detalhe da equipe, o quadro de tarefas do período
  (2.10) com colunas Não iniciada / Em andamento / Concluída e chips de prioridade; visão alternativa
  em quadrantes de prioridade (D20).
- **Observações do coordenador no lugar certo:** campo de texto na própria tarefa, salvo estruturado —
  alimenta o relatório da equipe (2.6) sem retrabalho de compilação.
- **Mobile:** timeline vira lista agrupada por dia; kanban vira lista com filtro de status (regra dos
  375px).

### Central de Relatórios (em vez de PDF espalhado)
- **Uma tela única:** escolher tipo de relatório + filtros + período → preview HTML → baixar PDF
  (e CSV/XLSX para os de custo). Reaproveita o mesmo template do preview.
- **Relatórios agendados:** usar o APScheduler já existente para gerar/enviar automaticamente (ex.:
  presença do dia às 23h, custo semanal de diaristas na segunda).
- **White-label nos PDFs:** logo + `var(--primary)` via branding já existente.

### Bot Intelligence assistido (1.4) — tornar amigável de verdade
- **Autoria em modo conversa:** o operador descreve em linguagem natural e a IA monta o contexto
  incrementalmente, sem nunca expor JSON cru.
- **Preview amigável lado a lado:** "Tópicos cobertos / Não cobre / Exemplos de perguntas" como chips,
  não como `*_json`. O texto natural fica à esquerda, o resultado estruturado à direita.
- **"Testar contexto" (sandbox):** antes de publicar, o operador faz uma pergunta e vê qual(is)
  contexto(s) seriam selecionados e a resposta — fecha o loop de confiança sem mexer em produção. Este
  sandbox deve usar o modo teste do Sistur quando disponível: dry-run, sem publicar versão, com indicação
  visual de ambiente/mode e registro de auditoria próprio.
- **Mapa de cobertura dos contextos:** visão de todos os contextos do *source* com dependências e
  conflitos, destacando buracos e sobreposições (alimenta a detecção de redundância).
- **Diff de versão + semáforo de qualidade:** ao editar, mostrar o que mudou; a IA pontua se o
  contexto está completo (tem exemplos? regras claras? conflito resolvido?).

### Assistente onipresente do Sistur
- **Barra "Pergunte ao Sistur"** no topo (command palette) usando as read tools (1.2/1.3):
  "quantas reservas neste fim de semana?", "quem está de folga amanhã?", "custo de diaristas no mês".
  Ponto único de entrada, respostas com **links clicáveis** para os registros e **streaming** para
  percepção de velocidade.
- **Fontes adaptativas:** quando a resposta envolver poucos registros, cada fonte deve ser clicável
  diretamente. Quando envolver muitos registros, a IA deve apresentar agregados e um link para a busca
  filtrada no Sistur, respeitando permissões e limites anti-exportação.

## C. Ideias de eficiência

- **⭐ C1 — IA gera o rascunho da escala e da equipe (conecta os dois objetivos).** A IA (Obj. 1) lê
  folgas, jornada, função/equipe, feriados (Calendário Global) e custo de diaristas (Obj. 2) e **propõe
  um rascunho de escala** otimizado que a Alice só ajusta e publica. É a maior alavanca de eficiência e
  une as duas frentes. A IA também *explica* a escala e aponta riscos (subcobertura, sobrecusto). O
  mesmo mecanismo vale para **composição de equipes** (2.1b): "monte uma equipe de limpeza para sábado"
  usando as read tools + `composicao_no_periodo` — a IA propõe a composição respeitando disponibilidade
  e custo; o operador aprova.
- **C2 — Escala como fonte do banco de horas (ver A1).** Unificar a expectativa de presença reduz
  `needs_review` manual e torna o banco de horas mais preciso.
- **C3 — Calendário Global em escala e custo.** Feriado/alta temporada já são SSOT; usar para sugerir
  reforço de equipe e refletir adicional de feriado no custo — sem hardcode (regra do projeto).
- **C4 — Reuso máximo de módulos existentes:** Avisos (notificação de turno/falta), Aprovações
  (troca de turno, revisão), Calendário Global (datas), Redis (cache de IA), branding (PDFs),
  scheduler (relatórios automáticos). Não reinventar nenhum desses.
- **C5 — Structured Outputs no context author:** usar saída estruturada por schema (JSON mode /
  function calling) em vez de texto livre → parsing confiável, menos retries, menos custo.
- **C6 — Cache de read tools (Redis):** consultas repetidas da IA (itens, locations, slugs, folgas do
  dia) servidas do cache com TTL curto → menos carga no Postgres e respostas mais rápidas.
- **C7 — Suíte de evals da IA com fixtures controladas.** Criar testes/evals para perguntas esperadas,
  tool esperada, permissões do usuário, dados permitidos e dados proibidos. Rodar em modo teste com dados
  determinísticos e sem chamadas externas reais quando possível. Isso evita regressões de privacidade e
  grounding.
- **C8 — Modo teste como acelerador de QA.** Além dos dois ambientes (`sistur-teste` e produção), o modo
  teste dentro do software permite ativar rotas/flags de validação em qualquer ambiente: dry-run de
  mutações, simulação de contexto do bot, mocks de gateways externos e seeds de automação. Requisito:
  tudo precisa ser visível, auditável e impossível de acionar por usuário comum.
- **C9 — Contexto de prompt estruturado para relatórios de IA (2.6-B).** O enriquecimento por IA não
  manda dados crus ao modelo: os services calculam os agregados (escala, presença, custo, tarefas
  concluídas, observações do coordenador) e o `RelatorioIAService` os serializa num contexto de prompt
  estruturado — o LLM só interpreta e recomenda, nunca calcula. Reusa `LLMService` (1.1), guardrails
  (A6), `ia_usage_log` e Structured Outputs (C5) para as seções da análise.

## Novas decisões em aberto

- **D7 — Fonte de verdade da presença esperada:** ✅ **DECIDIDO (25/jun/2026).** A **jornada é a base**
  (define *quanto* se espera por dia) e a **escala é um override por dia** (define *se/como* aquele dia
  específico muda), preservando a jornada global. O sistema **puxa a jornada para montar a escala**
  (`gerar_a_partir_do_padrao`, já feito); quando o operador altera uma célula, aquilo vira o **override**
  daquele dia. No banco de horas, o `expected_minutes_snapshot` passa a respeitar:
  - dia com **escala FOLGA** → esperado **0 min** (não gera atraso/falta);
  - dia com **escala NORMAL** → esperado = minutos da `jornada_semanal` daquele dia da semana (fallback
    `minutos_esperados_dia`); os `labels` (manhã/tarde) são informativos, não mudam o total;
  - dia **sem escala** → cai na `jornada_semanal` (comportamento atual).
  Como o `EscalaEntrada` não tem status "publicada", "publicado" = "existe entrada para o dia". Ver A1
  e a regra de hora extra em **D18**.
- **D18 — Hora extra: teto semanal + feriado — ✅ DECIDIDO (26/jun/2026).**
  1. **"Horas esperadas da semana"** = soma dos esperados diários de cada dia, com feriados valendo 0 —
     mesmo que o funcionário esteja escalado NORMAL em um feriado, o `expected` daquele dia é 0. Fórmula:
     `esperado_semana = Σ expected_dia para cada dia, onde expected_dia = 0 se CalendarService.eh_feriado(data)`.
  2. **Banco de horas e hora extra são o mesmo saldo, vistos de ângulos diferentes.** O sistema mantém
     um único `banco_horas_acumulado` (crédito/débito). Trabalhou menos → débito; trabalhou mais → crédito.
     Converter crédito em pagamento (acréscimo mínimo de 50% por lei = "hora extra paga") é decisão do
     funcionário + supervisor — o sistema registra o saque, não calcula automaticamente o adicional (processo
     externo/manual ao cálculo do banco).
  3. **Folha de ponto × banco de horas são visões diferentes sobre os mesmos dados:**
     - **Folha de ponto (impressão/contabilidade):** visão mensal/diária; colunas: horas trabalhadas,
       horas esperadas, horas pagas (extra sacada), horas para banco. Sem coluna semanal.
     - **Banco de horas:** lógica semanal pura, sem fronteira mensal. Semana começa na **segunda-feira**
       (padrão CLT brasileiro). Horas extras por teto semanal acumulam dentro de seg–dom, sem "zerar" na
       virada de mês se a semana estiver a cavalo.
  4. **Feriado:** `CalendarService.eh_feriado(data)` é o SSOT — nenhuma data hardcoded. Se o funcionário
     trabalha em feriado, as horas valem o **dobro**; o funcionário pode optar (com supervisor) por colocar
     no banco de horas em vez de receber em dinheiro (essa opção exige um campo/flag a modelar futuramente).
     Para `expected_minutes_snapshot`: feriado → 0, mesmo que escalado NORMAL.
  5. **Escopo:** CLT e contrato fixo. Diaristas já excluídos (2.2).
  Impacta: `PontoService._get_expected_minutes()` (D7 + feriado → 0), `PontoService.processar_dia()`
  (fator 2× em feriado), e a futura lógica de teto semanal (ainda não codada — D18 abre o caminho).
- **D8 — Ponto do diarista:** cadastro leve + QR, confirmação manual pelo supervisor, ou ambos? Ver A2.
- **D9 — Escala sugerida por IA:** entra já no MVP da escala ou como fase posterior (assistência
  opcional)? *(Recomendação: escala manual primeiro, sugestão por IA logo depois — é o maior ganho.)*
- **D10 — Mínimos de operação por função:** vamos cadastrar "headcount mínimo por função/turno" para
  habilitar o mapa de cobertura e os alertas de subcobertura? Onde configurar (por Area? por Funcao?).
- **D11 — Migrar MySQL → PostgreSQL?** ✅ **CONCLUÍDO em 17/jun/2026.** Avaliação histórica: esforço **baixo–moderado** no código (os testes já
  rodam em SQLite, o código já usa `.ilike()` em todo lugar, não há SQL cru, defaults são Python-side,
  e a VPS já opera Postgres em n8n/chatwoot). Atrito real: (1) colunas `db.Enum(...)` nativas — trocar
  por `String` + validação na app (padrão que `ReservaStatus` já adota); (2) baseline limpo de
  migrations; (3) **cutover dos dados de produção** (item mais pesado — ver abaixo). **Upside:**
  `pgvector` resolve nativamente os embeddings da detecção de redundância (A3 / item 1.4) e consolida
  a stack num único engine. *Recomendação:* migrar **staging primeiro** (valida tudo a baixo custo),
  tratar a produção como cutover à parte. Ver "Estratégia de migração de dados" abaixo.
  - **Status (jun/2026): ✅ CONCLUÍDO — staging E produção rodando em PostgreSQL.**
    Código Postgres-ready em `develop`→`main` (psycopg + 21 enums `native_enum=False` + 4 classes de fix
    de portabilidade). Cutover de produção feito (`pgloader`, **paridade total, 0 divergências**, Alembic
    `j5k6l7m8n9o0`, pgvector habilitado, downtime ~3 min). MySQL mantido parado como rollback. Harness do
    bot **passou** no Postgres (avaliação determinística + semântica OK). MariaDB pode ser removido após
    alguns dias de estabilidade.
- **D12 — Saneamento de dados antes do cutover (áreas órfãs).** ✅ **FEITO em produção** (4 órfãos
  anulados, varredura completa de FKs confirmou ser o único caso). A **causa raiz** (por que prod ficou
  sem áreas) ainda deve ser investigada ao implementar 2.1 (ver bloco 🔴).
- **D13 — Geração de embeddings é do Sistur, nunca um nó n8n.** ✅ **DECIDIDO.** O embedding dos
  contextos (para 1.4 / pgvector) é gerado **dentro do Sistur** (on-write, via `LLMService` da Fase A),
  na mesma operação em que o operador cria/edita o contexto — não por um nó n8n descartável. Alinha com
  o princípio "IA nativa" e mantém o vetor sempre em sincronia com o texto. Depende do `LLMService`
  (1.1) existir primeiro → ordem: Fase A → coluna `embedding` + backfill → redundância (1.4).
- **D17 — Escopo por área na listagem de RH.** ✅ **DECIDIDO E IMPLEMENTADO (jul/2026, commit
  `35b0b28`).** Adotada a recomendação: nova permissão `funcionarios.view_all` (padrão
  `audit.view/view_all`); sem ela, supervisor fica restrito à própria área — mesmo padrão do audit
  viewer. Aplicado em `RHService.listar_com_filtros` (`escopo_area_id`), nas rotas
  `/rh/funcionarios` e dashboard, e nas tools de IA de RH (1.3). Teste de escopo pendente do
  checklist **2.8** pode ser marcado como coberto.
- **D19 — Recorrência de agendamento de equipe (2.1b):** o `EquipeAgendamento` precisa de recorrência
  nativa ("toda semana") ou basta clonar períodos (mesmo padrão "copiar semana anterior" da escala)?
  *(Recomendação: MVP sem recorrência — clonar resolve o caso real; recorrência só se o uso pedir.)*
- **D20 — Visualização de produtividade (2.10):** Kanban puro por status ou híbrido com matriz de
  Eisenhower (prioridade × prazo)? ✅ **DECIDIDO (29/jul/2026): Kanban por status é a visão oficial;
  a matriz de Eisenhower fica ADIADA para o futuro**, sem data — decisão explícita do usuário, não
  esquecimento. Continua fazendo sentido como **segunda visualização sobre os mesmos dados** (o
  schema já tem `prioridade` e `prazo`; é só camada de UI, sem migration). Quando for retomada,
  entra como um toggle "Kanban ⇄ Quadrantes" **no `quadro.html`**, servindo de uma vez o quadro de
  equipe e o "Minhas Tarefas" (2.13b) — os dois já compartilham o mesmo template via `modo_pessoal`,
  então o custo é de uma implementação só.
- **D21 — Escopo do relatório enriquecido por IA (2.6-B):** o texto analítico da IA entra no mesmo PDF
  do Caminho A (seção rotulada) ou vira documento separado? E quem pode gerá-lo (custo de tokens por
  relatório)? *(Recomendação: mesma peça, seção "Análise (IA)" claramente rotulada; permissão própria
  `relatorios.gerar_ia` para controlar o gasto.)*
- **D22 — "Projeto" como entidade no kanban?** Quadros por projeto (ex.: "Evento Dia das Crianças")
  podem ser atendidos criando uma **Equipe ad-hoc** para o evento (custo zero, funciona hoje) ou por um
  novo model `Projeto` + `Tarefa.projeto_id`. *(Recomendação: equipe ad-hoc no MVP; criar `Projeto` só
  se eventos com times mistos virarem rotina.)*
- **D23 — Eixo da supervisão de tarefas pessoais (2.13c).** ✅ **DECIDIDO, mecanismo revisado
  (28/jul/2026).** Primeira tentativa (`Role.nivel` + `sistur_role_areas_supervisionadas`) tinha um
  furo: `Role` é **compartilhado** — duas pessoas com o mesmo cargo mas áreas diferentes ficariam
  presas ao mesmo escopo, e qualquer coisa pendurada em `Role`/`RolePermission` toca o RBAC que os
  outros módulos também leem. **Desenho final: árvore pessoa-a-pessoa, exclusiva do módulo Tarefas**
  — tabela `sistur_tarefa_supervisao` (`funcionario_id` único, `supervisor_id`), sem tocar `Role`.
  Aresta só é válida quando `supervisor.area_id == funcionario.area_id` (ambos com área definida) —
  é essa checagem, e não uma comparação de nível, que isola a árvore por área: um supervisor de uma
  área simplesmente não tem como virar nó de alguém de outra. Vê quem está no meu **subgrupo** na
  árvore (descendente via `supervisor_id`, transitivo) — mapa da área montado em 1 query, subida em
  Python, sem CTE recursiva. O colaborador precisa de espaço para **se autogerenciar**, e o
  supervisor precisa acompanhar essas tarefas e o que a pessoa fez.
- **D24 — Tarefa pessoal é privada ou só separada? (2.13b).** ✅ **DECIDIDO (28/jul/2026): privada.**
  O supervisor também guarda atividades sensíveis nas próprias tarefas pessoais, então privacidade
  não é detalhe de UI. **É esta decisão que obriga a hierarquia**: com escopo plano por área, um
  supervisor veria as tarefas de outro supervisor da mesma área. Daí a árvore de D23 — só quem está
  no meu subgrupo é visível, nunca um par.
- **D25 — Supervisor edita a tarefa pessoal? (2.13c).** ✅ **DECIDIDO (28/jul/2026): não.** Só o dono
  cria/edita/conclui/exclui; o supervisor **vê e comenta**. Exige separar `visivel_para` de
  `pode_editar` no service — hoje é um guard só, e sem a separação o supervisor herdaria edição.
- **D26 — Quem atribui o supervisor de cada funcionário? (2.13c).** ✅ **DECIDIDO (28/jul/2026):
  super_admin**, numa tela própria dentro do módulo Tarefas (não no cadastro de RH, não no editor de
  Roles) — mantém a árvore isolada do resto do RBAC, como pedido em D23.
- **D27 — O supervisor vê o conteúdo completo da tarefa pessoal? (2.13c).** ✅ **DECIDIDO
  (28/jul/2026): sim, conteúdo completo** — título, descrição, checklist e comentários. Descartada a
  alternativa "só título e status" (acompanhar carga sem ler conteúdo), porque o pedido é justamente
  saber *o que a pessoa fez*.
- **D28 — Níveis fixos com regras próprias por camada, não só profundidade de árvore (2.13c,
  revisão 29/jul/2026).** ✅ **DECIDIDO.** O usuário trouxe um requisito mais preciso que a árvore
  original cobria só parcialmente: quatro papéis nomeados — `FUNCIONARIO` (só a própria área),
  `SUPERVISOR` (chefia de uma área, sem acesso a áreas vizinhas), `GERENTE` (visão cross-área, várias
  equipes ao mesmo tempo) e `SOCIO` (visibilidade absoluta do módulo). A regra de "mesma área" de
  D23/D24 continua válida, mas só **na base** (Funcionário↔Supervisor) — Gerência precisa poder
  supervisionar Supervisores de áreas diferentes, coisa que a regra original (aresta sempre exige
  mesma área) proibia. Novo: `NivelTarefa` (enum) + `TarefaNivel` (tabela `sistur_tarefa_nivel`,
  migration `32755cb40c76`) — nível por **pessoa**, não por `Role` (mesmo motivo do D23: `Role` é
  compartilhado). Sócio não precisa de aresta — é bypass por nível, porque pode haver vários Sócios
  sem hierarquia entre si.
- **D29 — Firewall ético: super_admin bloqueado de conteúdo pessoal/estratégico (2.13c, revisão
  29/jul/2026).** ✅ **DECIDIDO — princípio central desta revisão.** O usuário (Lead Developer/
  super_admin) apontou que ter acesso irrestrito ao banco não deveria significar poder ler notas
  pessoais ou decisões estratégicas de Sócios antes de serem oficiais — "highly unethical". Nova
  função única `TarefaService.pode_ver_tarefas_pessoais()` **não inclui `is_super_admin`** na regra:
  só a própria pessoa, nível `SOCIO` (bypass), ou estar no subgrupo de quem pergunta. Validado ao
  vivo contra o staging (não só em teste sintético): o super_admin real do sistema, com outra pessoa
  promovida a `SOCIO` só na transação de teste, **não** enxergava as tarefas pessoais dela — rollback
  aplicado, nada persistido. Decisão complementar: quem **configura** a árvore continua sendo
  super_admin (reafirma D26) — administrar estrutura é distinto de ler o conteúdo que ela protege.
  Escopo explicitamente **restrito a tarefas pessoais**: o quadro de equipe (2.10a, `tarefas.view_all`
  + `EquipeMembro`) fica como está, sem reabrir o que já está testado e em produção.

---

## 2.14 — Recorrência de tarefas (molde × ocorrência)

**Origem (30/jul/2026):** o usuário relatou que "tarefa recorrente não repete na semana
seguinte". **Não era bug — o motor nunca existiu.** `periodo_tipo` sempre foi rótulo de balde
temporal, documentado como tal no próprio model e no 2.13a acima. O que existia de errado era a
**UI prometendo** o que o backend não fazia: o modal mostrava `↻ Semanal`, e `↻` é o símbolo
universal de repetição. A expectativa do usuário foi criada pela interface.

#### 2.14a — Correção do rótulo — ✅ ENTREGUE (30/jul/2026)

Bug achado no diagnóstico: `'Diária' if DIA else 'Semanal'` fazia tarefa marcada como **"Do mês"**
aparecer como **"Semanal"** — defasado desde que o 2.13a acrescentou `MES`. Corrigido e o `↻`
trocado por `🗓`, com a mesma linguagem do formulário.

#### 2.14b — Motor de recorrência — ✅ ENTREGUE (30/jul/2026, migration `6fc3807848eb`)

`TarefaMolde` (receita) + `Tarefa.molde_id` (ocorrência). O histórico que o usuário pediu ("o que
foi feito naquela semana: checklist e comentários") **sai de graça** da separação: a ocorrência da
semana passada simplesmente continua existindo, com seu estado congelado — nenhum mecanismo de
snapshot foi necessário.

> **Alternativa descartada:** a tarefa se auto-clonar ao ser concluída. Quebra no caso que mais
> importa — se ninguém conclui a tarefa da semana, a próxima nunca nasce, e a recorrência morre
> exatamente quando a equipe está sobrecarregada.

Detalhes de implementação e guards em `sistur-teste/docs/tarefas/README.md` § 2.14b.
37 testes novos; suíte em **1515**. Validado contra o Postgres real do staging (a
`UniqueConstraint` de fato rejeita INSERT duplicado que dribla a checagem em query; linhas de
teste removidas depois — o service commita internamente, então savepoint não desfaz).

#### 2.14c — UI de rotinas — ✅ ENTREGUE (30/jul/2026)

`/tarefas/rotinas`: lista com selo Ativa/Encerrada, criar/editar com checklist-modelo, histórico
de ocorrências inline (cada uma com `n/m` do checklist e contagem de comentários), encerrar/
retomar e "gerar agora". Diálogo do D32 (dois rádios) no formulário de edição de tarefa, só
quando ela tem `molde_id`.

**Permissão nova — `tarefas.gerenciar_rotinas`**, exigida só para rotina de **equipe**: criar uma
gera trabalho para os outros toda semana, indefinidamente. Rotina **pessoal** não passa por esse
guard (só `tarefas.create`) — gatear autogerenciamento atrás de permissão de coordenação faria o
D35 nascer travado para o funcionário-base. `periodo_tipo` e `pessoal` são imutáveis após a
criação, com a razão escrita na tela. 11 testes de rota; suíte em **1526**.

#### 2.14d — Criação unificada — ✅ ENTREGUE (30/jul/2026)

Não existe mais tela própria de "criar rotina". `+ Nova Tarefa` ganhou o toggle **"🔁 Repetir
esta tarefa"**; `POST /tarefas/nova` desvia para `_criar_via_rotina`, que cria o molde e já
materializa a primeira ocorrência — o molde é detalhe de implementação, nunca aparece na tela.
`/tarefas/rotinas` virou painel de gestão puro (pausar, editar receita, ver histórico).

A "Periodicidade" manual do 2.13a some quando "repetir" está ligado — para tarefa recorrente ela
é derivada, não escolhida; dois controles quase idênticos na mesma tela confundiria mais do que
ajudaria. Toggle só aparece com `tarefas.gerenciar_rotinas` ou tarefa marcada pessoal; responsáveis
digitados valem só para a primeira ocorrência (D34 não congela pessoa); data de início futura
avisa que nenhuma tarefa nasceu ainda em vez de mentir "criada". 7 testes novos; suíte em **1533**.

#### 2.14e — Streak no painel de rotinas — ✅ ENTREGUE (30/jul/2026)

`TarefaMoldeService.desempenho()` mostra `✔ ✔ ✘ ✔` com taxa de conclusão por rotina — transforma
o histórico de arquivo em sinal ("isto está degradando?"). Taxa conta só ocorrências decididas
(ocorrência aberta não é falha, o período dela não fechou). Uma query para todas as rotinas da
tela, com `selectinload` no checklist — sem isso reintroduzia o N+1 que a função existia pra
evitar, um nível abaixo. 8 testes novos; suíte em **1541**.

#### 2.14f — Acerto de contas (painel não-bloqueante) — ✅ ENTREGUE (30/jul/2026)

Faixa expansível no topo do quadro (nunca modal — decisão explícita, substituiu a proposta
original de modal bloqueante). Avulsa vencida exige triagem humana (Estender ou Descartar com
motivo obrigatório, vira `CANCELADA` + comentário, nunca deleta). Ocorrência de rotina que falhou
recentemente é só informativa — o job já resolveu (D30/D31), oferecer ação nela confundiria qual
tarefa está valendo. "Recente" usa `atualizado_em` numa janela de 14 dias, pra não virar um
segundo histórico. 24 testes novos; suíte em **1568**.

#### 2.14g — Terceiro ramo no filtro de período — ✅ ENTREGUE (30/jul/2026)

**Confirmado com o usuário antes de implementar** (a ambiguidade era real): "Myopic Kanban" no
plano original tinha duas leituras — só corrigir o filtro opcional que já existe, ou fazer o
quadro abrir por padrão já recortado na semana atual. Escolhida a primeira (recomendada) — o
filtro de período **continua opcional**, sem mudar o que todo operador vê ao logar amanhã.

`listar(janela_inicio=, janela_fim=)` só tinha 2 ramos (`periodo_referencia` OU `prazo` na
janela) — uma tarefa sem os dois campos não cai em janela nenhuma por definição, então qualquer
recorte de período a fazia sumir do quadro sem ter para onde ir. Medido contra o staging real
antes de corrigir: 3 das 7 tarefas ativas não tinham nenhum dos dois campos — não era hipotético.
Terceiro ramo: `periodo_referencia IS NULL AND prazo IS NULL` sempre casa. Um teste pré-existente
tinha fixado o bug como comportamento esperado (`test_ignora_o_que_esta_fora_da_janela`
verificava que uma tarefa sem data sumia junto com uma de outra semana) — dividido em dois: o
caso "tem data e está fora" continua excluído, o caso "sem data nenhuma" passou a ficar sempre
visível. 10 testes novos; suíte em **1574**.

Com isso, os quatro itens do plano de UI aprovado (criação unificada, streak, acerto de contas,
recorte de período) estão **todos entregues**.

---

## Decisões D30–D35 (recorrência de tarefas, 30/jul/2026)

Todas **decididas pelo usuário** após briefing, e implementadas no 2.14b.

- **D30 — Acúmulo e histórico.** Ocorrência não concluída até o fim do período vira `EXPIRADA`:
  sai do quadro ativo mas permanece no banco, para o relatório poder dizer "falhou na semana X".
  *Restrição adicionada na implementação:* alcança **só** tarefa com `molde_id` — expirar tarefa
  avulsa vencida faria trabalho sumir do quadro sem ninguém ter pedido.
- **D31 — Gatilho.** Job noturno (cron 00h20). *Escolha de implementação:* gera o período
  **corrente**, não agenda o futuro — auto-curativo e nada aparece antes da semana a que pertence.
- **D32 — Retroatividade da edição.** Dois caminhos, via flag `update_molde` no endpoint de
  edição: só esta ocorrência (padrão) ou também o molde, valendo para as futuras. Passado nunca
  muda.
- **D33 — Fim da recorrência.** Infinita por padrão; `data_fim` opcional **+** `ativo` como
  interruptor manual independente da data (encerrar hoje não deve exigir inventar uma data).
- **D34 — Atribuição por equipe, nunca por pessoa.** Papel de funcionário muda com frequência
  demais para congelar na receita. O molde **não tem coluna de responsável**; a ocorrência nasce
  da equipe e a atribuição individual acontece na tarefa viva.
- **D35 — Rotina pessoal.** Suportada, herdando `pessoal` e `criado_por_id` — a privacidade do
  2.13c vale sem código extra, porque `pode_ver` resolve tarefa pessoal por `criado_por_id`.

**Sugestões do briefing ainda não decididas** (ficam para quando o 2.14b estiver em uso real):
recorrência ciente de folga/feriado (a canalização já existe: `RHService.folgas_no_periodo` e
`CalendarService.eh_feriado`), e histórico virando sinal ("5/8 esta semana · média 7/8 nas
últimas 4").

---

## Retrospectiva da migração de dados (MySQL → PostgreSQL) — concluída em 17/jun/2026

**A transição de 100% dos dados de produção foi concluída hoje.** O volume era pequeno (ERP de uma
empresa — milhares de linhas, não milhões), então o cutover com janela curta foi viável. As abordagens
avaliadas foram:

| Abordagem | Como funciona | Quando usar |
|---|---|---|
| **`pgloader` (recomendado)** | Lê o MySQL direto, cria schema no Postgres, copia dados e **converte tipos automaticamente** (charset utf8mb4→UTF8, JSON, booleanos, AUTO_INCREMENT→sequences, enums). Um comando. | Cutover único de produção. |
| **ETL via SQLAlchemy** | Script Python lê do MySQL e grava no Postgres pelos próprios models (reusa validação/defaults). Mais lento. | Se o schema divergir bastante ou precisar transformar dados. |
| **`mysqldump` + conversão + `psql`** | Dump SQL, ajustar dialeto manualmente, importar. Manual e propenso a erro. | Evitar — só como último recurso. |
| **Replicação lógica / CDC** | Bridge com near-zero downtime. Complexo. | Desnecessário neste volume. |

### Pré-condição usada (ordem importou)

O banco foi trocado **no código** (driver, config, models sem `Enum` nativo). Por isso, o cutover de
produção aconteceu **depois** que a versão Postgres-ready foi validada em staging e promovida para
`main`/produção. Sequência usada: staging em PG → testes verdes → merge para `main` → deploy → cutover.

### Roteiro usado no cutover de produção (com `pgloader`)

0. **Saneamento prévio (D12):** limpar referências órfãs no MySQL de produção — no mínimo
   `UPDATE sistur_funcionarios SET area_id = NULL WHERE area_id NOT IN (SELECT id FROM sistur_areas)` —
   e varrer outras FKs em busca do mesmo padrão. Sem isso, o passo 3 falha ao recriar as FKs.
1. Subir um container Postgres de produção e criar o schema vazio (`flask db upgrade` da baseline nova).
2. Entrar em **modo manutenção** (parar escritas no Sistur de produção).
3. Rodar `pgloader mysql://… postgresql://…` (apenas dados, schema já criado pela migration).
4. Ajustar **sequences** (resetar para `MAX(id)+1` por tabela) e dar `flask db stamp <head>` no Postgres.
5. **Verificar:** contagem de linhas por tabela MySQL vs Postgres + conferência pontual dos módulos
   críticos (reservas, ponto, banco de horas, pagamentos).
6. Apontar a app de produção para o Postgres, smoke test, **sair do modo manutenção**.
7. Manter o MySQL antigo parado/isolado por alguns dias como rollback de segurança.

### Pontos de atenção específicos deste projeto

- **Enums:** migrar para `String` **antes** do cutover simplifica muito o `pgloader` (evita criar
  tipos ENUM rígidos no Postgres). Já é o padrão recomendado do projeto.
- **`alembic_version`:** após carregar os dados, **stampar** o Postgres no head correto (não rodar
  todas as migrations sobre dados já presentes).
- **JSON:** mapear para **JSONB** no Postgres (indexável, melhor que o JSON do MySQL).
- **Pagamentos / auditoria:** tabelas imutáveis (snapshots Mercado Pago, `AuditLog`) — conferência de
  contagem obrigatória; nada pode se perder no cutover.

### Incompatibilidades de código MySQL→Postgres encontradas no staging (jun/2026)

> A virada do **staging** para Postgres expôs uma série de incompatibilidades de código que o MySQL
> tolerava e o Postgres não. **Todas já foram corrigidas e estão em `develop`** (compatíveis com MySQL
> também, então não quebram a produção atual). Como o código segue `develop → main → produção`, a
> **produção já chegará Postgres-ready** — mas esta lista precisa ser conhecida para (a) revisar antes do
> cutover e (b) impedir que código novo reintroduza os mesmos padrões.
>
> **⚠️ Natureza do risco:** só a primeira falha em tempo de criação de schema (`create_all`/migration).
> **As outras três falham em *runtime*** — só quando a query específica roda. Por isso não bastam os
> testes automatizados: foi preciso **navegar pelo sistema** (checkout, telas admin) para flushá-las. A
> classe **#4 é a mais perigosa** porque **falha silenciosamente** (sem erro 500 — só resultado errado,
> divergência de preço, dados duplicados).

| # | Classe | Sintoma | Causa | Correção (portável) | Commit |
|---|--------|---------|-------|---------------------|--------|
| 1 | **CHECK booleana** | Falha ao criar a tabela (`create_all`) | `CHECK (col = 1)` com coluna boolean — Postgres não tem operador `boolean = integer` | Usar a coluna booleana direto: `CHECK (col_a OR col_b ...)` | `6a296b6` |
| 2 | **`func.isnull()`** | HTTP 500 na página de ajustes de preço | `isnull()` é função só do MySQL | `coluna.is_(None)` no `ORDER BY` | `1087f07` |
| 3 | **Funções JSON** | HTTP 500 na busca de reserva por telefone | `JSON_EXTRACT`/`JSON_UNQUOTE` são do MySQL (4 sites) | `coluna["chave"].as_string()` (SQLAlchemy traduz por dialeto: `->>` no PG) | `1087f07` |
| 4 | **Case-sensitivity em lookup por nome** | **Silencioso:** divergência de preço no checkout ("O valor calculado foi atualizado"), categoria/fonte duplicada | `Entidade.name == valor` — MySQL casa sem distinção de caixa (collation), Postgres não. "Day Use" ≠ "Day use" → *lookup-or-create* criava categoria nova sem regra de desconto | `func.lower(col) == valor.lower()` em **18 sites** (criar, bot API, estado do bot, checagens de unicidade do admin) | `41ff405`, `8e4444c` |

**Mudanças estruturais de portabilidade já aplicadas (mesma branch):**
- `psycopg[binary]` adicionado ao `requirements.txt` (lado a lado com `mysql-connector` durante a transição).
- **21 colunas `db.Enum` → `db.Enum(..., native_enum=False)`** (VARCHAR no Postgres em vez de tipo ENUM nativo rígido; mantém validação no ORM; armazenamento name-based inalterado, dados MySQL compatíveis). Commit `30848ff`.
- `DATABASE_URL` já dirigido por env → trocar de engine é config, não código.

**Itens verificados como já portáveis (não precisaram de mudança):**
- `.ilike()` já usado em todas as buscas livres (case-insensitive nos dois bancos).
- `func.date/sum/coalesce/count/max/nullif/concat` — existem em ambos.
- `func.date(col)` — no Postgres vira cast `date(x)`, válido.
- `DATEDIFF`/`JSON_UNQUOTE` em `analytics_service` — só em comentário; o cálculo já é feito em Python de propósito.
- Sem SQL cru (`text()`); `with_for_update()` (lock de overbooking) funciona nos dois.
- Lookups por **slug** (`bot_context_catalog`) deixados como `==`: slugs são lowercase por convenção.

**Regras para código novo (evitar reintrodução):**
1. Nunca comparar booleano com inteiro em CHECK/filtro — usar a coluna booleana ou `.is_(True/False)`.
2. Não usar funções de banco específicas (`isnull`, `JSON_EXTRACT`, `DATEDIFF`, `IF`, `DATE_FORMAT`, `GROUP_CONCAT`) — preferir API do SQLAlchemy (`col.is_(None)`, `col["k"].as_string()`, `func.coalesce`, etc.).
3. **Lookup de entidade por nome vindo do usuário** deve ser case-insensitive: `func.lower(col) == valor.lower()` (ou `.ilike()` quando não houver risco de `%`/`_`).
4. Manter a suíte de testes rodando em SQLite **e** smoke test manual no Postgres — runtime bugs não aparecem só nos testes.

> **Conclusão pós-cutover:** o trabalho de **código** foi feito e validado no staging antes da virada.
> O que fica como regra permanente é manter smoke tests de navegação no Postgres cobrindo os caminhos
> críticos (checkout/reserva, ajustes de preço, busca por telefone, telas admin de fonte/categoria/item)
> — exatamente onde as classes #2–#4 se manifestaram.
