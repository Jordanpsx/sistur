# Módulo: configuracoes

Prefixo: `/admin/configuracoes` · Blueprint: `app/blueprints/configuracoes/routes.py` ·
Services: `app/services/configuracao_service.py` (`ConfiguracaoService`),
`app/services/calendar_service.py` (`CalendarService`), `app/services/informativo_service.py`
(`InformativoService`)

> `CLAUDE.md` já tem uma seção resumida "Module: Configurações" — este arquivo é a versão
> completa (métodos, chaves, rotas de Bot Intelligence/Geofence/Calendário/Informativos que o
> resumo do CLAUDE.md não cobre) e corrige uma imprecisão dele (ver "Acesso", abaixo).

---

## Acesso — não é 100% super_admin exclusivo

A maioria das rotas exige `@_login_required` + `@_super_admin_required` (403 para qualquer
outro perfil), confirmando o que o `CLAUDE.md` já diz. **Exceção real e testada:**
`GET /roles` e `GET+POST /roles/<id>/permissoes` exigem só `@_login_required` — a autorização
fina é feita por `RoleDelegationPolicy`/`ActorContext` (`app/core/access_policy.py`), permitindo
que **supervisores com delegação de domínio** (não super_admin) vejam/editem um subconjunto
restrito de roles/permissões, inclusive permissões de `reservas` escopadas por venue. Super
admin continua vendo o catálogo completo. Testado em
`tests/blueprints/test_configuracoes_role_delegation.py` (11 testes).

O blueprint **não tem `before_request` de master switch** — ao contrário de `ponto`/`estoque`/
`restaurante`/`reservas`, que se auto-desligam via `ConfiguracaoService.is_module_enabled`.
Configurações em si nunca é desligável (faria sentido travar o próprio painel de configuração?).

---

## Rotas

### Painel principal / módulos / branding / empresa / fuso / Mercado Pago

| Rota | Propósito |
|---|---|
| `GET /` | Painel: módulos, nomes customizados, branding, dados da empresa, MP, fuso, geofence, calendário |
| `POST /modulos/<chave>/toggle` | Liga/desliga módulo (AJAX → JSON `{ativo, chave}`) |
| `POST /modulos/nomes` | Nome de exibição customizado por módulo (white-label interno) |
| `POST /branding` | `branding.empresa_nome` / `branding.empresa_logo` |
| `POST /dados-empresa` | Razão social/CNPJ/endereço — usados no PDF da Folha de Ponto (`docs/rh/README.md`) |
| `POST /mercadopago` | Access Token / Public Key do Mercado Pago |
| `POST /fuso-horario` | `system.timezone`, validado contra `zoneinfo.ZoneInfo` (identificador inválido → flash, sem crash) |

### Roles (RBAC)

| Rota | Propósito |
|---|---|
| `GET /roles` | Lista roles — super_admin vê tudo; supervisor delegado vê subconjunto (403 se nenhum) |
| `POST /roles/criar` | Cria role — só super_admin |
| `GET+POST /roles/<id>/permissoes` | Edita permissões — inclui campos `scoped_reservas_<acao>_<source_id>` para permissão de `reservas` por venue; marcar a permissão global de uma ação remove os grants escopados redundantes dela |
| `POST /roles/<id>/desativar` | Soft-delete — só super_admin; bloqueado para roles com `is_super_admin=True` (em `RoleService.desativar`, não no blueprint) |

### Geofencing (não coberto no `CLAUDE.md`)

| Rota | Propósito |
|---|---|
| `POST /geofence/criar` | Cria `GeofenceLocation` |
| `POST /geofence/<id>/editar` | Edita |
| `POST /geofence/<id>/deletar` | Remove |

Todas auditadas em `module="geofence"`. Consumidas por `PontoService._esta_dentro_do_geofence`
(`docs/ponto/README.md`).

### Calendário Global

Confirma o que `CLAUDE.md` já descreve conceitualmente — as rotas de fato vivem aqui:

| Rota | Propósito |
|---|---|
| `POST /calendario/criar` | `CalendarService.criar` |
| `POST /calendario/<id>/editar` | `CalendarService.atualizar` |
| `POST /calendario/<id>/deletar` | `CalendarService.deletar` |

**Form fields:** `titulo`, `data_evento` (`YYYY-MM-DD`), `data_fim` (opcional — último dia
do intervalo, inclusive; vazio = evento de um dia), `tipo`, `afeta_precificacao`,
`afeta_folha`, `recorrente_anual` (checkboxes com valor `"1"`).

#### Esta tela não é mais a única porta de entrada

O admin do módulo de Reservas também cadastra datas especiais, pelo calendário de
`/reservas/admin/config/ajustes-preco` (permissão `reservas.configurar`). A tabela é a
mesma — `sistur_global_events` continua sendo fonte única — o que muda é a política:

| | Calendário Global (aqui) | Calendário de Reservas |
|---|---|---|
| Quem acessa | `Role.is_super_admin` | `reservas.configurar` |
| Tipos que pode criar | todos, inclusive `MAINTENANCE` | `NATIONAL_HOLIDAY`, `LOCAL_HOLIDAY`, `HIGH_SEASON` |
| `afeta_folha` | livre | sempre `False` na criação |
| `origem` gravada | `global` | `reservas` |
| Pode editar | qualquer evento | só `origem="reservas"` **e** `afeta_folha=False` |

A coluna **Origem** na tabela mostra de onde veio cada evento. Marcar "Afeta folha/ponto"
num evento de origem `reservas` é a **promoção**: o evento vira feriado do sistema
(conta para ponto e banco de horas) e passa a ser gerido exclusivamente aqui — no módulo
de Reservas ele fica somente-leitura, com cadeado.

#### `afeta_precificacao` manda mais que `tipo`

Qualquer evento com `afeta_precificacao=True` faz as reservas usarem a tarifa de **data
especial** do item (coluna `price_holiday`), independentemente do tipo — feriado e alta
temporada valem igual. Antes, só `NATIONAL_HOLIDAY`/`LOCAL_HOLIDAY` tinham efeito e
`HIGH_SEASON` era rótulo sem consequência.

`afeta_folha`, ao contrário, segue restrito a feriado nacional/local:
`CalendarService.eh_feriado()` — que alimenta ponto e banco de horas — ignora
`HIGH_SEASON` de propósito. Alta temporada muda preço, não jornada.

### Bot Intelligence (admin do bot WhatsApp — maior área não documentada até agora)

| Rota | Propósito |
|---|---|
| `GET /bot` | Painel: seletor de venue, contextos, identidade, tools, rascunhos, catálogo, escalações. **Efeito colateral no GET:** roda limpeza automática de rascunhos obsoletos inline se `bot.drafts.cleanup_enabled` e a última execução foi há mais de 1h — GET causando mutação, exceção deliberada à convenção REST do resto do projeto |
| `POST /bot/global-rules/salvar` | `BotVenueConfig.global_rules_json` |
| `POST /bot/atribuicoes/salvar` | Roteamento de agente/time do Chatwoot → `BotVenueConfig.agent_routing_json` |
| `POST /bot/rascunhos/configuracoes` | Política de limpeza de rascunhos (`bot.drafts.*`) |
| `POST /bot/rascunhos/limpeza` | Dry-run/limpeza real de rascunhos obsoletos → JSON |
| `POST /bot/rascunhos/limpar` | Limpa rascunhos selecionados manualmente |
| `POST /bot/rascunhos/verificar-pagamentos` | Reconcilia rascunhos com pagamento pendente contra status real do MP/reserva |
| `POST /bot/toggle-ativo` | Liga/desliga `BotVenueConfig.is_active` por venue (JSON `{source_id}`) — **não** é a mesma coisa que a chave `bot.ativo` (ver "Duas chaves de bot ativo", abaixo) |
| `POST /bot/criar` | Cria categoria de contexto (`BotContextService`) |
| `POST /bot/<categoria>/editar` | Salva regras de negócio da categoria |
| `GET /bot/status` | AJAX: alcançabilidade do n8n + categorias no Redis |
| `POST /bot/sincronizar` | Sync manual em lote para o webhook n8n (`N8N_SYNC_WEBHOOK`) |
| `POST /bot/<categoria>/deletar` | Remove categoria de contexto |
| `POST /bot/catalogo/criar` | Cria tópico de catálogo (v1) |
| `POST /bot/catalogo/<id>/nova-versao` | Nova versão do tópico, desativa a anterior |
| `POST /bot/catalogo/<id>/arquivar` | Arquiva tópico |
| `POST /bot/catalogo/<id>/restaurar` | Restaura tópico arquivado |
| `POST /bot/assistente/gerar` | Geração assistida por IA de rascunho de catálogo (JSON; 400/503 se IA desligada/indisponível) |
| `POST /bot/assistente/publicar` | Publica rascunho gerado por IA no catálogo |
| `POST /bot/escalacoes/<id>/status` | Atualiza `BotEscalationLog.status` |

Sem testes de rota para nenhuma dessas — gap conhecido.

### Informativos (também não coberto antes)

| Rota | Propósito |
|---|---|
| `GET /informativos` | Lista |
| `POST /informativos/criar` | Cria |
| `POST /informativos/<id>/editar` | Edita |
| `POST /informativos/<id>/deletar` | Remove |

`Informativo` (`sistur_informativos`): `title`, `slug` (unique), `content`, `sync_wordpress`,
`sync_bot`. `InformativoService._disparar_sidecars` propaga a mudança para WordPress e/ou bot
conforme as flags de sync. Sem testes de rota — gap conhecido.

---

## Modelos

| Model | Tabela | Papel |
|---|---|---|
| `SystemSetting` | `sistur_system_settings` | Key-value: `chave` (unique), `valor` (Text), `tipo` (bool/string/int) |
| `GlobalEvent` + `TipoEvento` | `sistur_global_events` | Calendário Global — `NATIONAL_HOLIDAY`/`LOCAL_HOLIDAY`/`MAINTENANCE`/`HIGH_SEASON` |
| `GeofenceLocation` | `sistur_geofence_locations` | `latitude`, `longitude`, `radius_meters` (default 200), `is_active` |
| `Informativo` | `sistur_informativos` | Ver acima |

---

## `ConfiguracaoService` — métodos

Todos `@staticmethod`, zero imports Flask.

| Método | Papel |
|---|---|
| `get(chave, default=None)` | Leitura com fallback |
| `get_all()` | Todas as chaves |
| `is_module_enabled(modulo)` | Master switch — desconhecido = `True` |
| `get_nome_modulo(modulo, default=None)` / `get_nomes_modulos()` | Nome de exibição customizado |
| `is_bot_ativo()` | Lê `bot.ativo` — **hoje sem nenhum caller** e sem rota que escreva essa chave (ver nota abaixo) |
| `set(chave, valor, ator_id=None)` | Upsert + audita `module="configuracoes"` |

`MODULOS = ["ponto", "estoque", "restaurante", "financeiro", "reservas"]` — inclui `reservas`,
que o resumo do `CLAUDE.md` não lista.

---

## Inventário de chaves `SystemSetting`

Com metadado registrado (`_METADADOS`, com tipo/default/descrição):

| Chave | Tipo | Default | Escrita por |
|---|---|---|---|
| `modulo.ponto` / `modulo.estoque` / `modulo.restaurante` / `modulo.financeiro` | bool | `True` | `toggle_modulo` |
| `modulo.<nome>.nome` | string | `None` | `salvar_nomes_modulos` — só o **rótulo** muda; a chave interna do módulo é fixa em permissões/rotas/auditoria |
| `branding.empresa_nome` / `branding.empresa_logo` | string | `None` | `salvar_branding` |
| `empresa.razao_social` / `empresa.cnpj` / `empresa.endereco` | string | `None` | `salvar_dados_empresa` |
| `mercadopago.access_token` / `mercadopago.public_key` | string | `None` | `salvar_mercadopago` — campo vazio no submit **remove** a config e cai no fallback (env var) |
| `system.timezone` | string | `America/Sao_Paulo` | `salvar_fuso_horario` |
| `bot.drafts.cleanup_enabled` / `.ttl_hours` / `.reservation_ttl_hours` / `.keep_payment_pending` / `.last_cleanup_at` | vários | ver serviço | `bot_rascunhos_configuracoes_salvar` (+ `bot_index`/`bot_rascunhos_limpeza` escrevem `last_cleanup_at`) |

Chaves usadas **sem** metadado (só o default passado no `get()` importa):

| Chave | Lida em | Default no call site |
|---|---|---|
| `ia.habilitado` | `llm_service.py` | `True` |
| `ia.modelo` / `ia.modelo_embedding` | `llm_service.py` | `None` |

**Achados a corrigir/observar, não fatos a documentar como corretos:**
- `scheduler.timezone` é citado em `docs/api_catalog.md` como lido por `AvisoService`, mas
  **não existe nenhuma ocorrência real no código** (`grep` vazio) — doc desatualizada, não chave
  ativa.
- `bot.ativo` (lido por `is_bot_ativo()`) e `BotVenueConfig.is_active` (alternado por
  `POST /bot/toggle-ativo`) são **dois mecanismos diferentes** de "bot ligado" — um
  `SystemSetting` global aparentemente morto (nenhuma rota escreve nele), outro por-venue no
  banco. Não confundir os dois ao investigar por que um bot está/não está respondendo.
- `CHAVE_BOT_GLOBAL_RULES`/`CHAVE_BOT_AGENT_ROUTING` (constantes) parecem legado — o dado real
  hoje mora em `BotVenueConfig.global_rules_json`/`.agent_routing_json`, por venue.

---

## `CalendarService` — métodos

| Método | Papel |
|---|---|
| `eh_feriado(data)` | Bool |
| `obter_eventos_mes(ano, mes)` | Lista do mês |
| `eh_alta_temporada(inicio, fim)` | Bool |
| `criar` / `atualizar` / `deletar` | Mutações, auditadas em `module="calendario"` |

---

## Testes

| Arquivo | Cobre |
|---|---|
| `tests/services/test_configuracao_service.py` | `get`/`set`, conversão de tipo, defaults, `is_module_enabled`, `get_all`, nomes de módulos |
| `tests/services/test_calendar_service.py` | `eh_feriado`, `obter_eventos_mes`, `eh_alta_temporada`, CRUD |
| `tests/blueprints/test_configuracoes_role_delegation.py` | Delegação de supervisor em `/roles` e `/roles/<id>/permissoes`, inclusive escopo por venue |

**Gaps conhecidos (sem teste de rota):** geofence CRUD, calendário CRUD (nível blueprint),
informativos CRUD, todas as rotas de Bot Intelligence.

---

## Documentação de contrato pendente

`docs/api_catalog.md` está bem desatualizado para este módulo: faltam `mercadopago`,
`fuso-horario`, as 3 rotas de `geofence/*`, as 3 de `calendario/*`, e quase todas as de Bot
Intelligence e Informativos. Ação futura por exigência do `.claude/skills/architecture.md`.
