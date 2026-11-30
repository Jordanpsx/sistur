# SISTUR

**ERP multi-venue para operações de turismo e lazer** — gestão de pessoas, motor de reservas
headless, ponto de venda offline-first e atendimento automatizado via WhatsApp, numa única
plataforma Python/Flask.

O SISTUR começou como um plugin WordPress/PHP e foi reescrito do zero em Python. O plugin
original (`legacy/`, somente leitura) serviu de especificação funcional; a arquitetura, o modelo
de dados e as regras de negócio foram redesenhados. Hoje o sistema opera em produção num complexo
turístico com vários venues (day use, camping, vinícola) e atende a equipe interna, o site
público, o balcão físico e um bot de WhatsApp com LLM, todos sobre o mesmo backend.

---

## Sumário

- [Em números](#em-números)
- [Arquitetura](#arquitetura)
- [Módulos](#módulos)
- [Destaques de engenharia](#destaques-de-engenharia)
- [Qualidade e testes](#qualidade-e-testes)
- [Infraestrutura e deploy](#infraestrutura-e-deploy)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Executando localmente](#executando-localmente)
- [Documentação](#documentação)
- [Estado atual e limitações conhecidas](#estado-atual-e-limitações-conhecidas)

---

## Em números

| | |
|---|---|
| Rotas HTTP | **371**, em 23 blueprints |
| Camada de serviço | 52 services, sem dependência de Flask |
| Persistência | 30 módulos de modelo SQLAlchemy 2.0 e 101 migrations Alembic |
| Testes automatizados | **2.167** (pytest) em 84 arquivos, executados no CI a cada push |
| Código | ~67 mil linhas de Python na aplicação, ~40 mil em testes e 103 templates Jinja2 |
| Jobs em background | 6, via APScheduler |
| Integrações | Mercado Pago, Chatwoot, n8n, OpenAI, WordPress, Next.js |

---

## Arquitetura

```mermaid
flowchart TB
    PORTAL["Portal do Colaborador<br/>Jinja2 + Tailwind"]
    PDV["PDV<br/>SPA offline-first"]
    SITE["Site<br/>Next.js / WordPress"]
    BOT["Bot WhatsApp<br/>Chatwoot → n8n → OpenAI"]
    KIOSK["Totem QR e<br/>relógio de ponto"]

    subgraph S["SISTUR — Flask"]
        BP["Blueprints<br/>HTTP apenas"] --> SV["Services<br/>regra de negócio"] --> MD["Models<br/>SQLAlchemy"]
        JOBS["APScheduler<br/>6 jobs"] --> SV
    end

    PORTAL & PDV & SITE & BOT & KIOSK --> BP
    SV --> EXT["Mercado Pago · Chatwoot · OpenAI"]
    EXT -. "webhooks" .-> BP
    MD --> DB[("PostgreSQL")]
    DB -. "outbox + LISTEN/NOTIFY" .-> WORKER["revalidation-worker<br/>HMAC → revalidateTag no Next.js"]
```

### Camadas

Três camadas estritas, sem importação de baixo para cima:

| Camada | Responsabilidade | Regras |
|---|---|---|
| **Blueprints** (`app/blueprints/`) | Ler a requisição, chamar o service e responder | Nenhuma regra de negócio, cálculo ou query |
| **Services** (`app/services/`) | Toda a regra de negócio | Zero imports de Flask (`request`, `session`, `current_app`, `g`); recebem o ator explicitamente; erros como `ValueError` em pt-BR. Por ser Python puro, a camada pode ser compilada com Cython para distribuição comercial |
| **Models** (`app/models/`) | Definições SQLAlchemy | Apenas propriedades computadas simples |

### Mecanismos transversais

- **Auditoria obrigatória.** Toda mutação passa por `AuditService` com snapshot do estado
  anterior e do novo, ator, módulo e entidade. Operações em lote (reprocessamento de ponto,
  importação do relógio) geram **um** registro consolidado em vez de centenas.
- **RBAC com escopo e delegação.** O modelo é `Funcionario → Role → RolePermission(módulo, ação,
  venue?)`, alimentado por um catálogo central de permissões. Permissões de Reservas podem valer
  para todos os venues ou só para um. Supervisores de domínio (reservas, RH, estoque…) administram papéis
  dentro do próprio domínio, e uma `RoleDelegationPolicy` com seis regras impede escalada de
  privilégio.
- **Policies com redação de campos.** `ReservaAccessPolicy` filtra queries por venue e remove
  contato, valores e dados de pagamento conforme as permissões granulares. A mesma policy protege
  a UI, a API JSON e as tools da IA.
- **Cofre de segredos.** Credenciais (OpenAI, Mercado Pago) ficam criptografadas com Fernet, com a
  chave mestra fora do banco. A UI só mostra máscaras e a auditoria nunca registra o valor nem o
  ciphertext.
- **Calendário Global como fonte única.** Nenhum módulo tem datas fixas no código. Dois flags
  independentes decidem o efeito de cada evento: `afeta_precificacao` (qualquer tipo, inclusive
  alta temporada) e `afeta_folha` (apenas feriados).
- **White-label.** Cores via CSS variables, nome e logo da empresa configuráveis pelo banco,
  rótulos de módulo customizáveis e chaves liga/desliga por módulo (o super admin sempre mantém
  acesso, para evitar lockout).

---

## Módulos

### Portal do Colaborador e RH

| Módulo | O que entrega |
|---|---|
| **Ponto Eletrônico** | Batidas pelo portal (com geofence GPS), por totem QR e por importação em lote do relógio da portaria; ajuste self-service com fluxo de aprovação |
| **Banco de Horas** | Saldo diário com tolerância CLT, saldo acumulado materializado com verificação diária de integridade e abatimentos auditados |
| **RH / Folha de Ponto** | Dashboard com matriz de batidas, alertas de revisão, folha CLT de 10 colunas e PDF via WeasyPrint |
| **Avisos** | Detecção proativa de atrasos e faltas, débito provisório com reversão automática e central de aprovações |
| **Escala** | Grade mensal de turnos e folgas, geração automática a partir da jornada e presença do dia (presente, atrasado, ausente) |
| **Organização** | Áreas, funções, equipes e agendamento temporal de equipes, com detecção de indisponibilidade |
| **Tarefas** | Kanban por equipe, tarefas pessoais, árvore de supervisão, menções, checklist e motor de recorrência |
| **Relatórios** | Central de relatórios de RH com preview e PDF idênticos e análise opcional por IA |

### Reservas e vendas

| Módulo | O que entrega |
|---|---|
| **Reservas** | API headless multi-venue: inventário em 3 camadas, versionamento imutável, precificação dinâmica, status configuráveis, mapa de ativos, analytics e radar operacional |
| **Pagamentos** | Mercado Pago (PIX, cartão por Payment API e por Preferences API), ledger de transações por reserva, webhook e estorno automático contra overbooking |
| **PDV** | Caixa de balcão offline-first: turnos, vendas idempotentes, comanda do hóspede, sangria e suprimento, conferência de gaveta e reconciliação gerencial |
| **Estoque / Restaurante** | Entrada de estoque por lotes (FEFO) e ficha técnica com custo teórico de receita. Implementação parcial, ver [limitações](#estado-atual-e-limitações-conhecidas) |

### Atendimento e IA

| Módulo | O que entrega |
|---|---|
| **Bot Intelligence API** | Backend do bot de WhatsApp: contexto por venue, rascunho estruturado de reserva, cotação, criação e cobrança, consumidos pelo n8n via function calling |
| **Chatwoot** | Painel de atendimento embutido e envio automático do comprovante quando a reserva é paga |
| **IA interna** | Assistente administrativo com tools read-only de Reservas e RH, cota por pessoa e histórico de conversas |

### Plataforma

| Módulo | O que entrega |
|---|---|
| **Configurações** | Módulos, branding, RBAC, geofences, calendário, fuso horário e administração do bot por venue |
| **Auditoria** | Visualizador com três níveis de acesso: super admin, gerente e supervisor limitado à própria área |
| **Logs de Integração** | Captura de erros de frontends externos (Mercado Pago Bricks, WordPress) e do próprio backend de pagamentos |
| **Landing CMS** | Conteúdo do site público como blocos JSON validados, publicado no Next.js sem rebuild |

---

## Destaques de engenharia

Decisões que exigiram análise de trade-off ou corrigiram falhas reais de produção.

### 1. Estoque consistente sob concorrência multicanal

Site, bot, balcão e PDV disputam o mesmo inventário físico (churrasqueiras, áreas de camping,
capacidade de day use).

- **Um único caminho de escrita.** O PDV não mexe no estoque diretamente: toda venda vira
  `ReservaService.criar(origin=BALCAO)` e herda o lock pessimista (`SELECT … FOR UPDATE`) da
  verificação de estoque.
- **Bloqueio temporário e bloqueio permanente são regras diferentes.** Uma reserva `PENDING`
  segura a vaga por 15 minutos (`expires_at`). Status pagos ou em uso bloqueiam sem prazo, conforme
  configuração. A correção de um bug em que reservas pendentes não seguravam vaga foi desenhada
  contra dados de produção: a solução mais óbvia teria travado para sempre 530 reservas abandonadas
  ou liberado 734 reservas pagas ou em uso.
- **Provado sob disputa real.** Um harness contra PostgreSQL dispara threads simultâneas pelos três
  canais. Com estoque 1 e 8 threads, 1 venda passa e 7 são rejeitadas. Com estoque 3 e 12 threads,
  passam 3 e 9 são rejeitadas.
- **Defesa Ativa.** Depois de cada pagamento aprovado o estoque é verificado de novo. Se houver
  overbooking, o sistema estorna automaticamente (estorno idempotente via `X-Idempotency-Key`),
  cancela a reserva e avisa os administradores. Caso contrário, cancela apenas as pendentes
  concorrentes que de fato estourariam o estoque.

### 2. O servidor é a autoridade do preço

- `ReservaPricingService` escolhe a tarifa por tipo de dia (data especial > fim de semana > dia
  útil, com fallback). A data especial vem do Calendário Global. Por cima entram o desconto por
  antecedência configurado por categoria, o desconto linear e a taxa de serviço com herança
  global → venue.
- **Antifraude.** Na criação, o servidor recalcula o total e compara com o enviado pelo cliente
  (tolerância de R$ 0,01). Se divergir, a requisição é rejeitada. O bot nem envia valores: o preço
  é calculado e injetado no servidor.
- **Snapshots de preço** por reserva e por item (subtotal, desconto, taxa, total, preço unitário)
  servem como trilha para disputas e auditoria financeira.
- Um [guia de integração](docs/reservas/GUIA_FRONTEND.md) registra os 13 erros reais cometidos ao
  integrar o site, para que outros consumidores não os repitam.

### 3. Histórico imutável

- **Reservas versionadas.** Editar uma reserva cria uma nova linha (`group_id`, `version`), e a
  anterior é marcada como `ARCHIVED_VERSION`. Nada é apagado fisicamente (soft delete via
  `deleted_at`). O ledger de pagamentos agrega por `group_id`, que permanece estável entre versões.
- **Status sem migration.** A coluna de status é `VARCHAR` com um `TypeDecorator` que devolve o
  enum nativo ou uma `str` com `.value`. Assim, status criados pelo painel funcionam em toda a UI
  sem migration e sem alterar templates.
- **Jornada congelada por dia.** Cada dia de ponto guarda um snapshot da jornada esperada: mudar o
  contrato hoje não reescreve o saldo do mês passado. O reprocessamento retroativo existe, mas a
  sobrescrita da jornada é opcional e explícita.

### 4. PDV offline-first

- SPA com catálogo em IndexedDB (revalidado por ETag, `304` sem payload), fila de vendas offline e
  service worker que guarda o shell **e** as dependências de runtime. Guardar só o HTML não
  bastava: o Tailwind via CDN gera as classes no navegador.
- **Idempotência por `client_sale_uuid`** gerado no cliente. Retries de rede e drenagem da fila
  devolvem a venda original (`duplicate: true`) e nunca a duplicam.
- **Semáforo de itens.** Consumíveis podem ser vendidos offline. Itens de estoque finito offline
  exigem uma declaração gerencial (CPF e motivo), mas o lock do servidor continua decidindo no
  sync: a rejeição vai para uma inbox de reconciliação, não para o lixo.
- **O status inicial depende de quem processou o pagamento**, não do meio. Dinheiro, maquininha
  própria e PIX direto nascem `PAID`. Cobranças geradas pelo sistema nascem `PENDING` e aguardam o
  webhook.
- O fechamento de caixa confere duas fontes de troco (gaveta física e fundo PIX) e já desconta
  sangrias e suprimentos. Uma quebra de caixa exige justificativa e aprovação de outro gestor.

### 5. Bot de WhatsApp: o LLM conversa, o backend decide

Fluxo: WhatsApp → Chatwoot → n8n → OpenAI (function calling) → Bot API (`/api/v1/bot`, 39
endpoints).

- **Regras críticas saíram do prompt.** O rascunho da reserva é persistido por conversa. Cotação,
  criação, resolução de local e de ingressos acontecem no servidor. A reserva só é criada após
  confirmação explícita, por uma trava determinística.
- **Máquina de estados derivada.** O `workflow_state` é calculado a cada chamada a partir de flags
  e JSON, não é um enum persistido. Junto com ele vêm `allowed_actions` e `next_question`. Se o
  cliente muda o pedido depois da cotação, o estado volta sozinho para a coleta. A conclusão é
  disparada pelo webhook de pagamento.
- **Isolamento por venue** pelo `inbox_id` do Chatwoot. Um slug ambíguo gera erro em vez de cair
  num venue arbitrário.
- **Catálogo de contextos versionado e multilabel**, com dependências, conflitos, modalidades
  compatíveis, prioridade e vigência. Cada resposta registra os blocos usados como `slug@versão`.
- **Regressão com LLM real.** São 21 cenários derivados de conversas reais. A avaliação
  determinística confere ferramentas chamadas, argumentos e termos proibidos ou obrigatórios; uma
  segunda avaliação, semântica, é feita por outro LLM. Execuções repetidas medem a taxa de
  aprovação por cenário.
- **Reconciliação horária.** Quando o webhook falha, pagamentos pendentes são confirmados antes que
  a rotina de expiração cancele a reserva. A ordem é deliberada.

### 6. IA administrativa com guardrails

- **Tools in-process**, executadas com o `ActorContext` do operador. A IA não tem permissão
  própria: todo dado passa pela policy e pela redação antes de chegar ao modelo, e o `tool_trace`
  devolvido não carrega dados sensíveis.
- **Cota diária por pessoa, em tokens ponderados** por um multiplicador de custo de cada modelo.
  Tetos separados por modelo seriam burláveis (esgotar o modelo barato e trocar para o caro); com
  cota única, trocar de modelo nunca devolve crédito. O consumo fica congelado no log da chamada.
- O modelo é sempre validado no servidor. Há kill switch sem deploy e um painel de uso com tokens,
  latência e erros.
- **Busca por chave em vez de embeddings**, por decisão justificada: o corpus de regras cabe num
  prompt (~3,5 mil tokens) e já tem chave única. A busca vetorial fica reservada para conteúdo não
  estruturado.
- Nos relatórios, a IA só interpreta agregados já calculados, e uma falha da IA nunca derruba o
  documento.

### 7. Ponto eletrônico e banco de horas

- **Regras CLT codificadas.** Número ímpar de batidas marca o dia para revisão e congela o saldo.
  A tolerância de 10 minutos vale só para atraso (hora extra nunca é afetada). O geofence usa GPS
  com a fórmula de Haversine; bloqueio por IP foi descartado por gerar falsos positivos. Toda
  edição administrativa exige justificativa e grava snapshot.
- **Integridade do saldo materializado.** O saldo acumulado é atualizado por delta, então uma falha
  no meio de uma transação o desviaria em silêncio. Um job diário verifica o invariante
  `acumulado == Σ saldos − Σ abatimentos` para **todos** os funcionários em 3 queries, e um
  corretor auditado reconstrói o valor. O alerta se resolve sozinho quando a divergência é
  corrigida.
- **Monitoramento proativo.** A cada 5 minutos, quem não bateu ponto recebe débito provisório e os
  supervisores são avisados. O débito é revertido automaticamente quando a batida chega ou quando a
  ausência é aprovada. O job é seguro com múltiplos workers (`coalesce`, `max_instances` e uma
  guarda no código).
- **Importação do relógio de ponto.** O arquivo do relógio é lido por um programa externo, para que
  dados do cadastro nunca saiam do sistema. O servidor deduplica por (funcionário, horário), o que
  torna a reimportação segura. Um dia que passaria de 4 batidas é descartado inteiro com aviso, e
  um vínculo inválido rejeita o lote todo. O recálculo roda uma vez por par funcionário-dia, não
  uma vez por batida.
- A escala sobrepõe a jornada contratual e o feriado aplica fator 2×. O QR code do funcionário é
  criptografado com Fernet.

### 8. Desempenho medido, não presumido

- Cálculo de folgas por período: de **90 para 3 queries** num relatório de 30 dias. A equivalência
  foi provada contra dados reais (61 dias, 121 folgas, zero divergências, inclusive na ordem).
- As listagens principais foram auditadas por contagem de queries (2 a 3 por página). Um teste de
  regressão falha se o N+1 das menções em comentários voltar.
- A árvore de supervisão carrega em 1 query e é percorrida em memória, sem CTE recursiva.

### 9. Privacidade como regra de domínio

- **Firewall de tarefas pessoais.** Só veem as tarefas pessoais de alguém a própria pessoa, sua
  cadeia de supervisão e o nível Sócio. `is_super_admin` fica **deliberadamente** fora da regra
  (acesso de sistema não é acesso a conteúdo), e um teste falha se alguém "consertar" isso.
- Recursos fora do escopo respondem "não encontrado" (nunca `403`), para não revelar que existem.
  Citações a tarefas invisíveis têm o título suprimido.
- **Recorrência com idempotência no banco.** Um `UniqueConstraint(molde, período)` resiste a
  misfire do scheduler e a múltiplos workers. Ocorrências não concluídas expiram mas continuam
  consultáveis, para que o histórico registre "falhou na semana X".

### 10. CMS headless com consistência transacional

- Conteúdo é dado, não código: blocos JSON validados contra um schema estrito. Markup é rejeitado
  em três camadas (service, `CHECK` no banco e escape no React).
- **Outbox transacional + LISTEN/NOTIFY.** Um trigger grava o evento de invalidação na mesma
  transação do conteúdo, o que garante durabilidade; o NOTIFY só reduz a latência. Um worker drena
  a fila com `FOR UPDATE SKIP LOCKED`, agrupa as tags e chama o Next.js com assinatura HMAC-SHA256.
  Publicar não exige rebuild nem restart.
- **O worker roda fora do Gunicorn.** O app usa eventlet, que não instrumenta o socket C da libpq;
  um `LISTEN` bloqueante congelaria o ERP inteiro.
- Um teste de contrato impede que os schemas de blocos em Python e em TypeScript divirjam.

---

## Qualidade e testes

- **2.167 testes** com pytest. Cada teste roda num SQLite em memória com schema recriado e
  hardware (impressora, câmera) mockado. O CI do GitHub Actions executa a suíte a cada push em
  `develop` e `main`.
- **Cobertura mínima por mutação:** caminho feliz, `AuditLog` gerado, entrada inválida e entidade
  inexistente.
- **Testes além da unidade:**
  - harness de concorrência contra PostgreSQL real (`tests/harness/run_concurrency_pdv.py`);
  - harness de regressão do bot com LLM real via n8n (`tests/harness/run_regression.py`);
  - teste de contrato Python ↔ TypeScript do CMS;
  - guardas de regressão com nomes que explicam a regra que protegem (ex.:
    `test_superadmin_sem_nivel_socio_nao_tem_bypass`, `test_dedup_ignora_o_punch_type`).
- **Convenções:** docstrings Google em pt-BR nos services e rotas; todo endpoint registrado em
  [`docs/api_catalog.md`](docs/api_catalog.md); para a API de Reservas, qualquer mudança de payload
  sem documentação bloqueia o merge.

---

## Infraestrutura e deploy

| Peça | Detalhe |
|---|---|
| Runtime | Python 3.11, Flask 3, SQLAlchemy 2.0, Gunicorn + eventlet, Flask-SocketIO (saudação por voz no totem) |
| Banco | PostgreSQL, migrado de MySQL/MariaDB (mantido como rollback); schema versionado com Alembic/Flask-Migrate |
| Container | `python:3.11-slim` com as bibliotecas nativas do WeasyPrint |
| CI/CD | GitHub Actions: testes em todo push; deploy por SSH, `develop` → staging e `main` → produção (`docker compose up -d --build`) |
| Processos auxiliares | `revalidation-worker` (CMS), `qr_service` (daemon OpenCV/pyzbar em perfil `kiosk`), `kiosk/` e `externo/` (totem e importador do relógio de ponto) |

### Jobs agendados

| Job | Frequência | Função |
|---|---|---|
| `verificar_atrasos` | a cada 5 min | Detecta ausência de batida, aplica débito provisório e avisa supervisores |
| `finalizar_ausencias` | diário, 23h00 | Confirma faltas não justificadas |
| `integridade_banco_horas` | diário, 03h30 | Detecta divergência no saldo acumulado de banco de horas |
| `tarefas_recorrentes` | diário, 00h20 | Gera as ocorrências do período corrente e expira as vencidas |
| `bot_verificar_pagamentos_pendentes` | de hora em hora | Reconcilia pagamentos do bot quando o webhook falha |
| `reservas_reconciliar_pendentes` | de hora em hora | Confirma pagamentos pendentes e depois cancela as reservas vencidas |

---

## Estrutura do repositório

```
app/
├── blueprints/     # 23 controllers HTTP, um por módulo
├── services/       # regra de negócio, sem Flask
├── models/         # SQLAlchemy
├── core/           # auditoria, RBAC, catálogo de permissões, access policies
├── workers/        # processos fora do Gunicorn (revalidação do CMS)
├── templates/      # Jinja2, mobile-first (375px como base)
└── static/         # JS compartilhado e service worker do PDV
tests/
├── services/       # testes de regra de negócio
├── blueprints/     # testes de rota, permissão e IDOR
└── harness/        # concorrência (Postgres) e regressão do bot (LLM real)
migrations/         # Alembic
docs/               # documentação técnica por módulo e catálogo de API
qr_service/         # microserviço do leitor de QR (container dedicado)
kiosk/  externo/    # totem de ponto e importador do relógio, para máquinas locais
legacy/             # plugin PHP original, somente referência
```

---

## Executando localmente

Requer **Python 3.11** (o SQLAlchemy 2.0.23 fixado não é compatível com 3.13), PostgreSQL e as
bibliotecas nativas do WeasyPrint (`libpango`, `libcairo`).

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

export FLASK_APP="app:create_app('development')"
export DATABASE_URL="postgresql+psycopg://usuario:senha@localhost/sistur"
export SECRET_KEY="troque-isto"

flask db upgrade     # aplica as migrations
flask setup          # cria o primeiro funcionário
flask seed-roles     # cria os papéis iniciais (super_admin, funcionario)
flask run
```

As integrações são opcionais e configuradas por variáveis de ambiente ou pelo cofre de segredos:
`QR_SERVICE_TOKEN`, `BOT_API_KEY`, `SISTUR_OPENAI_API_KEY`, `MP_ACCESS_TOKEN`,
`CHATWOOT_API_TOKEN`.

Para rodar os testes (não precisam de banco externo):

```bash
pytest --tb=short
```

---

## Documentação

A pasta [`docs/`](docs/README.md) tem um README por módulo com modelo de dados, contrato de cada
endpoint, regras de negócio e lacunas conhecidas. Pontos de entrada:

| Documento | Conteúdo |
|---|---|
| [`docs/api_catalog.md`](docs/api_catalog.md) | Catálogo de endpoints de todos os módulos |
| [`docs/reservas/README.md`](docs/reservas/README.md) | Inventário em 3 camadas, versionamento, soft lock, status dinâmicos |
| [`docs/reservas/GUIA_FRONTEND.md`](docs/reservas/GUIA_FRONTEND.md) | Guia para quem integra a API de Reservas |
| [`docs/pdv/README.md`](docs/pdv/README.md) | Invariantes do PDV, fila offline, fechamento de caixa |
| [`docs/pagamentos/README.md`](docs/pagamentos/README.md) | Mercado Pago, webhook e Defesa Ativa |
| [`docs/bot/state_machine.md`](docs/bot/state_machine.md) | Máquina de estados do bot |
| [`docs/bot/evolucao_contextos.md`](docs/bot/evolucao_contextos.md) | Investigação de falhas do bot e harness de regressão |
| [`docs/ponto/README.md`](docs/ponto/README.md) | Regras do ponto e importação do relógio |
| [`docs/auth/README.md`](docs/auth/README.md) | Autenticação, RBAC, delegação e cofre de segredos |
| [`docs/ia/README.md`](docs/ia/README.md) | Assistente de IA, tools, cotas |
| [`docs/landing_cms/README.md`](docs/landing_cms/README.md) | CMS headless, outbox e revalidação |

---

## Estado atual e limitações conhecidas

As lacunas ficam documentadas em vez de escondidas:

- **Estoque:** só a entrada de estoque está implementada. Saída, perda e ajuste existem no schema,
  mas ainda não têm service nem rota, e as tabelas do módulo ainda não têm migration rastreada.
- **Restaurante:** a ficha técnica e o custo teórico de receita funcionam. O dashboard de CMV é um
  stub e não há baixa de estoque na venda.
- **Cobertura de rotas:** Chatwoot, parte de Configurações (bot, geofence, informativos) e algumas
  rotas de Admin têm testes apenas na camada de serviço, ou nenhum.
- **PDV:** a recuperação offline ainda precisa ser validada em terminal físico e ganhar testes E2E
  de navegador.
- **Landing CMS:** o fluxo de revalidação foi validado contra PostgreSQL; falta a verificação
  cruzada do HMAC no lado Node, quando o frontend Next.js estiver no ar.

---

© 2026 Jordan Barbosa Machado. Software proprietário, todos os direitos reservados. Ver
[`LICENSE`](LICENSE).
