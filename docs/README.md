# Documentação do SISTUR

Índice da pasta `docs/`. **Ao adicionar ou mudar uma rota**, o skill
`.claude/skills/architecture.md` exige dois passos:

1. entrada resumida em **`api_catalog.md`** (contrato de todos os endpoints, num arquivo só);
2. schema completo no **`docs/<módulo>/README.md`** correspondente.

O passo 2 foi ficando para trás durante o desenvolvimento — se você entregar um módulo novo,
crie o README dele e acrescente uma linha aqui.

**Módulos com implementação parcial — o README já deixa isso explícito, releia antes de supor
que a feature existe:** `estoque` (só entrada de estoque; saída/perda/ajuste são schema sem
código), `restaurante` (só ficha técnica/custo teórico; dashboard de CMV é stub), `admin` e
`pagamentos` (sem teste de rota), `chatwoot` (sem teste nenhum, e duplica lógica com
`reservas/routes.py`).

---

## Contrato de API

| Arquivo | Conteúdo |
|---|---|
| [`api_catalog.md`](api_catalog.md) | **Catálogo completo de endpoints** de todos os módulos — auth, params, respostas, erros |

---

## Módulos

### Portal interno / RH

| Módulo | Doc | Planning |
|---|---|---|
| RH (dashboard, folha de ponto, integridade do banco de horas) | [`rh/`](rh/README.md) | 2.7–2.9 |
| Funcionários (CRUD cadastral) | [`funcionarios/`](funcionarios/README.md) | 2.7 |
| Ponto Eletrônico | [`ponto/`](ponto/README.md) | — |
| Banco de Horas | [`banco_horas/`](banco_horas/README.md) | — |
| Organização (áreas, funções, equipes, timeline) | [`organizacao/`](organizacao/README.md) | 2.1, 2.1b |
| Escala (grade mensal, presença) | [`escala/`](escala/README.md) | 2.3 |
| Avisos (notificações, jobs de presença) | [`avisos/`](avisos/README.md) | — |
| Tarefas (kanban, pessoais, hierarquia) | [`tarefas/`](tarefas/README.md) | 2.10, 2.13 |
| Relatórios (Central, PDF, análise por IA) | [`relatorios/`](relatorios/README.md) | 2.6, 2.13d |
| Autenticação e sessão | [`auth/`](auth/README.md) | — |

### Reservas e vendas

| Módulo | Doc |
|---|---|
| Reservas (core, 3-tier, versionamento) | [`reservas/`](reservas/README.md) |
| PDV (balcão, turno, offline) | [`pdv/`](pdv/README.md) |
| Estoque (só entrada; saída/perda são schema sem código) | [`estoque/`](estoque/README.md) |
| Restaurante (ficha técnica/CMV teórico) | [`restaurante/`](restaurante/README.md) |
| Pagamentos (Mercado Pago — webhook, PIX manual, Defesa Ativa) | [`pagamentos/`](pagamentos/README.md) |

### Bot WhatsApp e IA

| Módulo | Doc |
|---|---|
| Bot — API consumida pelo n8n | [`bot/README.md`](bot/README.md) |
| Bot — catálogo de contextos + autoria assistida (1.4) | [`bot/context_catalog.md`](bot/context_catalog.md) |
| Bot — máquina de estados | [`bot/state_machine.md`](bot/state_machine.md) |
| Bot — isolamento por venue | [`bot/venue_isolation.md`](bot/venue_isolation.md) |
| Bot API (endpoints internos) | [`bot_api/`](bot_api/README.md) |
| Assistente de IA administrativo | [`ia/`](ia/README.md) |
| Chatwoot (painel embutido, comprovante de pagamento) | [`chatwoot/`](chatwoot/README.md) |

### Infraestrutura e administração

| Assunto | Doc |
|---|---|
| Logs de integração | [`logs/`](logs/README.md) |
| Autenticação do QR scanner | [`QR_SERVICE_TOKEN_AUTH.md`](QR_SERVICE_TOKEN_AUTH.md) |
| Configurações (módulos, branding, roles, geofence, calendário, Bot Intelligence, informativos) | [`configuracoes/`](configuracoes/README.md) |
| Admin (auditoria, logs de integração, consumo de itens) | [`admin/`](admin/README.md) |

---

## Onde mais procurar

| Assunto | Lugar |
|---|---|
| Roadmap, decisões (D1–D29) e histórico de entregas | `/root/apps/planning.md` (fora do repo) |
| Arquitetura em camadas, auditoria, testes, UI | `.claude/skills/architecture.md` |
| Protocolo de migration (Docker, sem bind mount) | `.claude/skills/migration.md` |
| Visão geral do stack e módulos | `CLAUDE.md` na raiz |
