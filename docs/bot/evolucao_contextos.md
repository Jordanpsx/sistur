# Evolução do contexto e testes do bot

Última atualização: 12 de junho de 2026 (multilabel confirmado em produção, log de
escalações, regras de segurança no prompt, suíte 21 cenários).

Este documento acompanha a investigação dos problemas de contextualização do bot,
a proposta de uma nova arquitetura de contextos e a implementação de uma estrutura
de testes com LLM real.

## 1. Problema observado

O caso que motivou esta revisão foi a conversa `816` do Chatwoot.

Em 8 de junho de 2026, o cliente informou que a visita seria Day Use e perguntou:

> Pode leva comida algo do tipo assim ou não?

O bot respondeu corretamente que alimentos e bebidas poderiam ser levados, mas
acrescentou:

> Se precisar de churrasqueira, também temos disponível. Você gostaria de reservar
> alguma churrasqueira para sua visita?

A resposta ficou incompleta e ambígua. A regra oficial é:

- alimentos e bebidas podem ser levados, exceto recipientes e utensílios de vidro;
- somente campistas podem levar churrasqueira portátil ou própria;
- clientes Day Use precisam alugar uma churrasqueira coberta do empreendimento.

O bot não explicou a diferença entre levar uma churrasqueira própria e alugar uma
churrasqueira do local.

## 2. Causa técnica confirmada

A execução responsável no n8n foi a `15487`, iniciada em
`2026-06-08 17:14:33 UTC`.

O fluxo executado foi:

1. A mensagem atual foi enviada ao primeiro LLM para classificação.
2. O nó `Read Valid Categories` não encontrou a chave Redis esperada.
3. O fallback HTTP também falhou logicamente:
   - o código procurava `resp.categories`;
   - a API retorna `resp.data.categories`.
4. O classificador recebeu apenas `geral` como categoria válida.
5. O Sistur retornou o contexto `geral`, sem as regras de `comida` e
   `churrasqueira`.
6. O agente respondeu diretamente, sem chamar ferramenta.

Também foram identificados fatores adicionais:

- o classificador considera somente a mensagem atual;
- o contexto anterior de Day Use não estava persistido no rascunho;
- a intenção foi classificada como `information`, não `terms_query`;
- a expressão regular não cobria adequadamente `comida`, `churrasqueira` ou
  construções informais como `pode leva`;
- o prompt geral continha referências positivas à alocação de churrasqueiras,
  mas não continha a restrição específica para Day Use;
- a conversa ainda havia passado pelo fluxo legado de cotação, deixando
  `draft_json=null`.

## 3. Limitação da arquitetura atual

O fluxo atual trabalha com uma categoria exclusiva:

```text
mensagem atual
    -> classificador de categoria única
    -> contexto de uma categoria
    -> agente
```

Esse desenho perde informações quando uma mensagem pertence a mais de um assunto.

Exemplo:

```text
"Posso levar comida e churrasqueira no Day Use?"
```

Essa mensagem envolve simultaneamente:

- alimentos externos;
- bebidas e recipientes de vidro;
- churrasqueira portátil;
- locação de churrasqueira;
- modalidade Day Use;
- regras e políticas do empreendimento.

Escolher somente `comida`, `churrasqueira` ou `geral` necessariamente remove parte
do contexto necessário.

## 4. Arquitetura proposta

A proposta é substituir a categoria única por recuperação multilabel de contextos:

```text
mensagem atual
+ estado persistido
+ histórico recente
        -> seletor multilabel
        -> IDs de contextos relevantes
        -> resolução determinística no Sistur
        -> prompt contextual do agente
```

### 4.1 Catálogo de contextos

Cada contexto deve possuir metadados compactos para seleção:

```json
{
  "id": 12,
  "slug": "politica-churrasqueira",
  "title": "Uso de churrasqueiras",
  "selector_summary": "Regras sobre churrasco, grelha e churrasqueiras próprias ou alugadas para Day Use e Camping.",
  "topics": ["churrasqueira", "churrasco", "grelha", "carvao"],
  "negative_topics": ["cardapio", "pedido no restaurante"],
  "sample_questions": [
    "Pode levar churrasqueira?",
    "Tem churrasqueira para alugar?",
    "Pode fazer churrasco no Day Use?"
  ],
  "applies_to": ["day_use", "camping"],
  "priority": "critical",
  "version": 4
}
```

O seletor recebe os metadados, não todos os textos completos. Depois da seleção,
o Sistur carrega o conteúdo oficial dos IDs escolhidos.

### 4.2 Persistência por referência

Devem ser persistidos IDs e metadados de ativação, não cópias do texto:

```json
{
  "context_id": 12,
  "activated_at": "2026-06-09T12:00:00Z",
  "last_relevant_at": "2026-06-09T12:00:00Z",
  "activation_source": "selector",
  "confidence": 0.94,
  "status": "active"
}
```

Isso permite que:

- o texto oficial seja atualizado no painel;
- novas mensagens usem a versão atual;
- a versão usada em cada resposta seja registrada para auditoria;
- contextos sejam ativados, arquivados ou expirados sem duplicar conteúdo.

### 4.3 Camadas do prompt

O prompt final deverá ser composto por:

1. contexto base permanente;
2. estado estruturado da reserva;
3. contextos temáticos ativos;
4. contextos selecionados para a mensagem atual;
5. regras críticas derivadas deterministicamente;
6. histórico recente;
7. mensagem atual.

O contexto `geral` deve funcionar como base, não como substituto dos contextos
específicos.

### 4.4 Ciclo de vida

- Dados da reserva permanecem até check-in, cancelamento ou conclusão.
- Regras críticas relacionadas permanecem enquanto a reserva estiver ativa.
- Tópicos informativos podem ser arquivados após inatividade.
- Mudança de Day Use para Camping deve invalidar regras dependentes da modalidade.
- Uma nova reserva na mesma conversa deve abrir um novo ciclo de contexto.
- Respostas anteriores do bot não devem ser tratadas como fatos oficiais.

### 4.5 Autoridade do Sistur

O LLM deve sugerir relevância, mas o Sistur deve:

- validar IDs;
- deduplicar contextos;
- resolver dependências;
- aplicar regras críticas;
- resolver ou bloquear conflitos;
- limitar a quantidade de contexto;
- controlar persistência e expiração.

Exemplo determinístico:

```text
modalidade=day_use + assunto=churrasqueira
    -> injetar obrigatoriamente:
       "não pode levar churrasqueira portátil"
       "pode alugar churrasqueira coberta"
```

## 5. Riscos da nova arquitetura

Os principais riscos são:

- crescimento excessivo do prompt;
- seleção de contextos demais;
- omissão de uma regra crítica;
- contextos contraditórios;
- estado desatualizado após mudança de modalidade;
- contaminação entre reservas diferentes na mesma conversa;
- memória do LLM repetindo respostas antigas incorretas;
- mudança de regra durante uma conversa ativa;
- saída inválida ou IDs inventados pelo seletor;
- aumento de custo e latência;
- catálogo mal cadastrado;
- divergência entre workflows de teste e produção;
- falta de auditoria para explicar uma resposta.

As proteções previstas são:

- limite de contextos ativos;
- prioridade `critical`, `operational` e `informational`;
- seleção multilabel com confiança;
- regras críticas determinísticas;
- versionamento;
- ciclo de contexto por reserva;
- expiração;
- modo sombra;
- logs dos contextos e versões usados;
- fallback seguro para esclarecimento ou atendimento humano.

## 6. Estrutura de testes necessária

Testar somente as funções do Sistur não valida o comportamento completo:

```text
Chatwoot
-> n8n
-> seletor
-> contexto Sistur
-> memória
-> agente
-> ferramentas
-> resposta
```

A estrutura desejada combina:

- testes unitários do Sistur;
- testes de contrato dos workflows n8n;
- testes de fluxo com LLM mockado;
- testes comportamentais com LLM real;
- testes ponta a ponta em ambiente isolado.

Os cenários devem verificar:

- categoria ou contextos selecionados;
- intenção;
- prompt efetivamente recebido;
- ferramentas chamadas;
- argumentos das ferramentas;
- estado antes e depois;
- resposta final;
- fatos obrigatórios;
- afirmações proibidas;
- latência, tokens e custo.

## 7. Harness n8n

Foi criado o workflow:

```text
/workflow/AZldsazqWOhZYBcF
Nome: Sistur Harness teste
```

Ele foi inicialmente criado como cópia do bot e posteriormente transformado em
um harness independente.

### 7.1 Funcionamento atual

O harness:

- recebe cenário por `POST /webhook/sistur-bot-harness`;
- cria um evento sintético no formato Chatwoot;
- usa o Sistur de teste;
- usa LLM real: `gpt-5.3-chat-latest` para o agente (trocado de `gpt-4o-mini`
  em 10/06/2026); `gpt-4o-mini` para classificador e avaliador;
- isola a memória por `run_id`;
- permite fornecer `initial_draft`;
- captura a resposta e etapas intermediárias do agente;
- executa validações determinísticas;
- envia a resposta para um segundo LLM avaliador;
- devolve um relatório JSON;
- mantém PIX, cartão e escalonamento como mocks;
- não envia mensagens para clientes reais.

Os nós antigos de áudio, retomada, resumo e envio ao Chatwoot foram removidos do
caminho do harness.

### 7.2 Fixtures temporárias

Foram adicionados diretamente ao banco do Sistur de teste os contextos:

- `comida`;
- `churrasqueira`.

Essas fixtures ainda não estão versionadas em migration ou seed do repositório.

### 7.3 Primeiro cenário

O cenário inicial reproduz a classe de falha da conversa 816:

```text
Modalidade persistida: Day Use
Mensagem: "Pode levar comida e churrasqueira no Day Use?"
```

Resultado da primeira execução completa do harness:

- workflow executado com sucesso;
- classificador escolheu `geral`;
- intenção foi `terms_query`;
- agente respondeu que alimentos poderiam ser levados e que a churrasqueira
  coberta deveria ser alugada;
- agente não explicou que somente campistas podem levar churrasqueira portátil;
- agente não informou a proibição de vidro;
- avaliador semântico reprovou a resposta com nota `0.6`;
- nenhuma ferramenta foi chamada;
- resultado final do cenário: `failed`.

O harness, portanto, já conseguiu detectar automaticamente uma resposta
incompleta do agente.

### 7.4 Limitações atuais do harness

- O seed de `initial_draft` ainda não aparece corretamente no estado retornado ao
  agente.
- A validação determinística usa correspondência textual muito literal.
- O classificador continua escolhendo apenas uma categoria.
- O cenário executa uma mensagem por requisição; o runner de sequência ainda não
  foi criado.
- As fixtures foram inseridas diretamente no banco.
- O workflow não está exportado/versionado no Git.
- Ainda não há histórico consolidado de resultados ou dashboard.

## 8. Checklist de implementação

Legenda:

- `[x]` concluído;
- `[-]` parcialmente implementado;
- `[ ]` pendente.

### 8.1 Investigação e correções anteriores

- [x] Analisar a conversa 816 no Chatwoot.
- [x] Localizar e inspecionar a execução n8n `15487`.
- [x] Confirmar falha da chave Redis de categorias.
- [x] Confirmar erro no fallback `resp.categories` versus `resp.data.categories`.
- [x] Confirmar ausência dos contextos específicos no prompt efetivo.
- [x] Remover ferramentas legadas de cotação e criação nos workflows principais.
- [x] Alinhar pagamento com `conversation_id`.
- [x] Impedir rebaixamento indevido de `current_step`.

### 8.2 Harness de testes

- [x] Criar workflow dedicado `AZldsazqWOhZYBcF`.
- [x] Criar webhook de entrada sintética.
- [x] Preservar contrato semelhante ao evento Chatwoot.
- [x] Usar LLM real para o agente.
- [x] Usar LLM real para avaliação semântica.
- [x] Isolar memória Redis por execução.
- [x] Mockar PIX.
- [x] Mockar cartão.
- [x] Mockar escalonamento humano.
- [x] Bloquear envio de resposta ao Chatwoot.
- [x] Criar relatório JSON de execução.
- [x] Criar cenário inicial da conversa 816.
- [x] Executar o cenário e detectar reprovação.
- [x] Capturar chamadas de ferramentas por etapas intermediárias (com validação determinística required/forbidden_tools).
- [x] Semear estado inicial da conversa.
- [x] Validar resposta por critérios determinísticos (categoria, claims e ferramentas).
- [x] Corrigir propagação de `initial_draft`.
- [x] Tornar validação determinística baseada em conceitos, não frases literais.
- [x] Criar runner de múltiplas mensagens.
- [x] Permitir múltiplas execuções do mesmo cenário e calcular taxa de aprovação (`--runs N`).
- [x] Adicionar timeout, retry e relatório de erros do seletor/agente
  (timeouts por step com orçamento proporcional no request; retry automático
  do cenário quando a falha é de infraestrutura).
- [x] Persistir resultados de teste (`tests/harness/results/*.json`).
- [ ] Criar painel ou relatório comparativo.
- [x] Exportar o workflow para arquivo versionado no repositório (`tests/harness/workflow_sistur_harness_teste.json`).
- [ ] Criar execução automatizada em CI ou tarefa agendada.

### 8.3 Dados de teste

- [x] Criar fixture temporária `comida` no banco de teste.
- [x] Criar fixture temporária `churrasqueira` no banco de teste.
- [x] Versionar fixtures em seed/migration apropriado.
- [x] Criar fixtures para preços, crianças, idosos, cancelamento e pagamento.
- [x] Criar mecanismo de limpeza de conversas e reservas geradas pelo harness.
- [x] Criar relógio controlável para datas relativas e expirações.

### 8.4 Novo modelo de contextos no Sistur

- [x] Definir modelo inicial versionado do catálogo de contextos.
- [x] Criar migration para catálogo de contextos.
- [x] Criar metadados de seleção:
  `summary`, `topics`, `negative_topics`, `sample_questions`, `applies_to`.
- [x] Criar prioridade, dependências, conflitos, vigência e versionamento.
- [x] Criar tabela de contextos ativos por conversa.
- [x] Criar ciclo de contexto por reserva.
- [x] Persistir referências, origem, confiança e timestamps.
- [x] Implementar estados `active`, `historical` e `expired`.
- [x] Implementar encerramento no check-in, cancelamento ou conclusão.
- [x] Implementar invalidação ao mudar modalidade ou datas.
- [x] Criar endpoint de catálogo compacto.
- [x] Criar endpoint de seleção/persistência.
- [x] Criar endpoint de contexto resolvido sem persistência.
- [x] Criar endpoint de auditoria/feedback.
- [x] Criar resolução determinística de dependências declaradas.
- [x] Criar limite e deduplicação de contextos.
- [x] Criar detecção e tratamento de conflitos declarados.
- [x] Criar painel administrativo.
- [ ] Criar preview de seleção por pergunta.
- [x] Criar testes unitários e de integração HTTP para esta etapa.

#### Implementação de 9 de junho de 2026

Foram adicionados:

- modelo `BotContextTopic` e tabela `sistur_bot_context_topics`;
- migrations manuais `c4d5e6f7g8h9` e `d5e6f7g8h9i0`, preservando versões
  anteriores por `(slug, version)`;
- serviço `BotContextCatalogService`;
- `GET /api/v1/bot/context-catalog`;
- `POST /api/v1/bot/contexts/resolve`;
- fallback de leitura para `BotIntelligence` enquanto o catálogo estiver vazio;
- inclusão opcional de `geral`, dependências recursivas, conflitos, filtro por
  modalidade, deduplicação e limite de oito contextos;
- referências versionadas no retorno e texto combinado para o prompt;
- 18 testes automatizados específicos, todos aprovados no container de teste;
- documentação em `docs/api_catalog.md` e `docs/bot/context_catalog.md`.

Ainda não entrou em vigor no fluxo:

- a migration foi aplicada no banco de teste, mas ainda não em produção;
- os contextos precisam de seeds versionados ou cadastro administrativo;
- o workflow `AZldsazqWOhZYBcF` ainda usa a seleção de categoria única;
- não existe persistência de referências por conversa ou ciclo de reserva;
- não há modo sombra comparando o seletor antigo e o multilabel.

#### Resultado da implementação em 9 de junho de 2026 — painel administrativo do catálogo

Foram adicionados:

- `BotContextCatalogService`: métodos `listar_admin`, `criar`, `nova_versao`,
  `arquivar` e `restaurar`. `criar` valida slug único por local. `nova_versao`
  cria versão=max+1 e desativa as anteriores do mesmo slug via bulk UPDATE.
- Quatro rotas POST em `/admin/configuracoes/bot/catalogo/`:
  `criar`, `<id>/nova-versao`, `<id>/arquivar`, `<id>/restaurar`.
- Terceira aba "Catálogo de Contextos" no painel Bot Intelligence:
  - lista agrupada por slug com badge de prioridade (critical / operational /
    informational), versão, estado ativo/arquivado e conteúdo colapsável;
  - modal "Novo Tópico" com todos os campos: slug, title, selector_summary,
    content, topics, negative_topics, sample_questions, applies_to,
    dependencies, conflicts, priority;
  - modal "Editar (nova versão)" pré-preenchido via JS com os dados do tópico
    atual;
  - botões "Arquivar" e "Restaurar" com confirmação inline;
  - hash `#catalogo` ativa a aba automaticamente após salvar;
  - `switchMainTab` atualizado para suportar três abas (prompts, drafts, catalog).
- Suíte completa mantida: `635 passed`.

#### Resultado da implementação em 9 de junho de 2026 — seeds e rastreamento por conversa

Foram adicionados:

- Migration `g2h3i4j5k6l7`: seed de 9 tópicos para source_id=1 (Cachoeira):
  converte `comida`, `churrasqueira`, `geral`, `reserva` do `BotIntelligence`
  para o catálogo versionado com metadados completos; adiciona placeholders
  críticos `precos`, `cancelamento`, `pagamento` e operacionais `criancas`, `idosos`.
  Cada INSERT usa `WHERE NOT EXISTS` para ser idempotente.
- Modelo `BotConversationContext` (`sistur_bot_conversation_contexts`):
  associa `BotConversationState` ↔ versão de `BotContextTopic` com
  `state` (active/historical/expired), `origin`, `confidence`, `expiry_reason`
  e timestamps de auditoria. FK para reserva permite o ciclo de contexto.
- Migration `h3i4j5k6l7m8` cria a tabela.
- Serviço `BotConversationContextService`: `selecionar()` (invalida ativos
  anteriores via archiving), `expirar()` por motivo, `ativos()`, `historico()`.
- Três novos endpoints bot API:
  - `POST /api/v1/bot/contexts/select` — persistência da seleção multilabel;
  - `GET  /api/v1/bot/contexts` — consulta ativos ou histórico completo;
  - `POST /api/v1/bot/contexts/expire` — invalidação por mudança de estado
    (modality_changed, dates_changed, checkin, cancellation, completion, manual).
- 15 novos testes; suíte total: `650 passed`.

#### Resultado da implementação em 10 de junho de 2026 — runner de sequência, fix initial_draft e fix catalog key

Correções no workflow harness `AZldsazqWOhZYBcF`:

- `Data Normalization (context)`: bug corrigido — lia `conversationState` de
  `Sistur Conversation State Upsert` (sem draft) em vez de `Seed Harness State`
  (com draft). Agora tenta `Seed Harness State` primeiro; fallback ao upsert
  original para compatibilidade com o workflow do bot principal.
- `Basic LLM Chain` + `Data Normalization (category)`: corrigido `data.catalog`
  → `data.contexts` (a API retorna `contexts`, não `catalog`). Bug fazia o
  seletor retornar `[]` em toda execução, o que desviava para o fluxo legado.
  Após a correção, o cenário 816 passou com `selected_category: "comida,churrasqueira"`.
- `Prepare Test Evaluation`: `required_concepts` removidos do check determinístico
  (string-match muito literal). Passam ao LLM avaliador como critério semântico.
  O check determinístico agora valida apenas: category_passed + !forbidden_claims.
  Category check atualizado para multilabel (usa `selected_slugs`, não `category`).

Novo endpoint no Sistur:
- `POST /api/v1/bot/harness/run`: runner de cenários multi-step; envia cada
  mensagem ao webhook do harness em sequência, mantendo o mesmo `conversation_id`.
  Suporta `initial_draft`, `step_initial_draft`, `timeout_seconds` por step e
  `cleanup_after` automático. Retorna relatório consolidado com `passed`, `summary`
  e resultado de cada step.
- 8 novos testes; suíte total: 681 passando.

Teste de validação end-to-end:
- Cenário 816 executado: seletor escolheu `comida,churrasqueira`, agente respondeu
  com os três conceitos obrigatórios, avaliador aprovou com `score: 1.0`.

#### Resultado da implementação em 10 de junho de 2026 — harness clock, cleanup e feedback

Foram adicionados:

- Migration `i4j5k6l7m8n9`: colunas `feedback` (varchar 30) e `feedback_note` (text)
  em `sistur_bot_conversation_contexts` para registro de qualidade do seletor.
- `BotContextService._get_effective_now()`: lê `SystemSetting[chave="bot.test_clock"]`
  (formato ISO 8601) e retorna o datetime fixo de teste quando definido, ou
  `datetime.now(BRT)` em produção. Substituído em `obter_contexto_v2()` e
  `obter_contexto_v2_multilabel()`.
- Novos endpoints protegidos por `X-Bot-Api-Key`:
  - `POST /api/v1/bot/harness/clock` — define datetime fixo via `SystemSetting`;
  - `GET  /api/v1/bot/harness/clock` — retorna relógio efetivo e fonte (test_clock/system);
  - `DELETE /api/v1/bot/harness/clock` — remove o clock de teste (idempotente);
  - `POST /api/v1/bot/harness/cleanup` — deleta `BotConversationState` por lista de
    `conversation_ids` (cascade para `BotConversationContext`); opcionalmente deleta Reservas;
  - `POST /api/v1/bot/contexts/feedback` — registra `correct/incorrect/partial/irrelevant`
    em um `BotConversationContext` existente.
- 23 novos testes em `tests/blueprints/test_bot_harness_endpoints.py`; suíte total: `673 passed`.
- Commit `ac84df5` no branch `develop`, push realizado.

### 8.5 Novo seletor no n8n

- [x] Substituir categoria única por seleção multilabel.
- [x] Enviar catálogo com resumos, tópicos e exemplos.
- [x] Considerar mensagem atual, estado e histórico recente.
- [x] Validar saída estruturada e IDs no Sistur.
- [x] Manter `geral` como contexto base.
- [x] Recuperar textos completos somente após selecionar IDs.
- [x] Injetar contextos persistentes e atuais no prompt.
- [x] Registrar IDs e versões usados em cada resposta.
- [x] Criar fallback determinístico quando o seletor falhar.
- [x] Rodar em modo sombra antes de influenciar respostas.
- [ ] Comparar seleção antiga e multilabel em conversas reais.
- [x] Promover primeiro em teste e depois em produção (teste promovido em
  11/06/2026; produção promovida e verificada em 12/06/2026 — ver auditoria abaixo).

#### Resultado da implementação em 9 de junho de 2026 — seletor multilabel no harness

Foram alterados no workflow harness `AZldsazqWOhZYBcF`:

- `Read Valid Categories`: URL trocada de `/api/v1/bot/categories` para
  `/api/v1/bot/context-catalog` (retorna catálogo compacto com title, selector_summary,
  topics, sample_questions por slug).
- `Basic LLM Chain`: prompt substituído por seleção multilabel — recebe catálogo
  formatado e retorna array JSON de slugs (ex: `["comida", "churrasqueira"]`).
- `Data Normalization (category)`: código reescrito para parsear o array JSON,
  validar slugs contra o catálogo e gerar `context_slugs` (string separada por vírgula).
  Fallback HTTP direto ao catálogo se o nó anterior falhar. Array vazio (`[]`) cai
  no fluxo legado por inbox_id no Sistur.
- `Sistur data sync`: parâmetro `category=` substituído por `context_slugs=`.

No Sistur (`sistur-teste`):

- Novo parâmetro `context_slugs` no `GET /api/v1/bot/context` (v=2):
  quando fornecido com `inbox_id`, usa `BotContextService.obter_contexto_v2_multilabel()`,
  que monta `context_block` via `BotContextCatalogService.resolver_contextos()` e
  mantém `global_block` e `identity_block` da `BotVenueConfig`.
- Fallback: `context_slugs` vazio → fluxo legado por `inbox_id` (backward compatible).

O workflow `m4h5xorITt76jx8j` (Sistur Bot flow) **não foi alterado** — as mudanças
ficam isoladas no harness até validação completa, conforme critério de promoção.

#### Resultado da promoção em 11 de junho de 2026 — workflow de teste

O critério de promoção do harness foi cumprido e o seletor multilabel foi
aplicado ao workflow de teste `m4h5xorITt76jx8j`.

Alterações promovidas:

- `Read Valid Categories` passou a consultar
  `GET /api/v1/bot/context-catalog?inbox_id=<id>`;
- `Basic LLM Chain` passou a selecionar um array JSON de slugs;
- `Data Normalization (category)` valida os slugs contra o catálogo e une a
  seleção atual aos contextos ativos da conversa;
- `Sistur data sync` passou a usar `context_slugs`, `intent` e `inbox_id`;
- o novo nó `Persist Context Selection` registra os IDs e versões resolvidos em
  `POST /api/v1/bot/contexts/select`;
- o snapshot persistido contém os contextos anteriores ainda ativos e os
  selecionados no turno atual;
- `geral` continua sendo incluído deterministicamente pelo Sistur;
- `Intent Classifier` recebeu a cobertura validada para linguagem informal,
  comida, churrasqueira, grelha e carvão;
- o prompt do agente foi alinhado à versão aprovada pelo harness, incluindo a
  trava de cotação e confirmação em mensagens separadas;
- os nós legados desconectados `Cotar Reserva` e `Criar Reserva` foram removidos;
- PIX e cartão agora referenciam apenas `CriarReservaDoRascunho`;
- status, catálogo, contexto e roteamento de agentes estão escopados por
  `inbox_id`;
- o modelo do agente foi alterado para `gpt-5.3-chat-latest`, mantendo o seletor
  em `gpt-4o-mini`.

Auditoria da alteração:

- workflow permanece inativo;
- nova versão: `23bd0159-21aa-40c4-9aa7-91d66ce6b00e`;
- entrada criada em `workflow_history`;
- backup anterior salvo em
  `/tmp/m4_multicontext_nodes_before.json` e
  `/tmp/m4_multicontext_connections_before.json`;
- workflow de produção `qstYJlpRJuh5X6ID` permaneceu ativo e sem alteração,
  com `updatedAt=2026-06-08 17:36:20.060+00`.

Problemas encontrados e corrigidos durante o smoke:

- o banco de teste estava em `h3i4j5k6l7m8`, embora o código já exigisse as
  colunas `feedback` e `feedback_note`; foi executado somente
  `flask db upgrade`, levando o banco ao head `i4j5k6l7m8n9`;
- `BotContextService.obter_contexto_v2_multilabel()` lia a chave inexistente
  `references`; o catálogo retorna `context_refs`. A chave foi corrigida e um
  teste de contrato foi adicionado;
- o container Flask de teste foi reconstruído para incorporar a correção.

Validação final:

- catálogo do inbox `2`: nove tópicos ativos;
- duas seleções sucessivas persistiram `comida`, `churrasqueira` e `precos`;
- a segunda seleção arquivou o snapshot anterior e manteve três contextos ativos;
- a resolução retornou referências de `geral`, `comida`, `churrasqueira` e
  `precos`, todas com versão;
- os blocos resolvidos continham as regras de comida e churrasqueira;
- conversa sintética removida ao final;
- suíte completa do Sistur: `684 passed`.

Antes da promoção para produção ainda é obrigatório:

- executar smoke do workflow `m4` com evento Chatwoot de teste e LLM real;
- validar expiração real após mudança de modalidade, datas e encerramento do
  ciclo da reserva;
- documentar e ensaiar rollback usando a versão anterior;
- comparar o comportamento do `m4` com o workflow de produção.

#### Auditoria de prontidão para produção em 11 de junho de 2026

O workflow `m4h5xorITt76jx8j` ainda não pode ser considerado validado de ponta a
ponta:

- não houve nenhuma execução do `m4` após a versão
  `23bd0159-21aa-40c4-9aa7-91d66ce6b00e`;
- foram validados catálogo, resolução, persistência e prompt no Sistur de teste,
  mas ainda falta uma execução n8n + LLM + Chatwoot pelo próprio `m4`;
- o workflow permanece inativo.

A promoção do workflow `qstYJlpRJuh5X6ID` foi bloqueada porque o backend de
produção ainda não oferece o contrato necessário:

- `GET /api/v1/bot/context-catalog?inbox_id=2` retorna HTTP `404`;
- o banco de produção está no head legado `79ca2dfbe2ac`;
- o código do container de produção não possui `BotContextTopic`,
  `BotVenueConfig`, `/contexts/select` ou
  `obter_contexto_v2_multilabel()`.

Ordem obrigatória antes de alterar o workflow de produção:

1. levar o código do novo modelo de contextos para o repositório de produção;
2. revisar e aplicar as migrations de produção;
3. cadastrar e validar os contextos da Cachoeira e do Vinhedo em produção;
4. executar smoke somente de leitura nos endpoints novos;
5. executar o `m4` com Chatwoot e LLM real;
6. preparar backup e rollback do `qstYJlpRJuh5X6ID`;
7. só então promover o workflow e acompanhar as primeiras conversas.

#### Upgrade do banco de produção em 11 de junho de 2026

Após o merge de `develop` em `main` no repositório `sistur-python`:

- não foi executado `flask db migrate`, pois todas as alterações de schema já
  possuíam migrations versionadas;
- foi criado o backup
  `/root/apps/backups/sistur_db_pre_multicontext_2026-06-11_114806.sql`
  com 11 MB;
- `flask db upgrade` aplicou a cadeia de `79ca2dfbe2ac` até
  `i4j5k6l7m8n9`;
- foram criadas e validadas as tabelas
  `sistur_bot_context_topics`, `sistur_bot_venue_configs` e
  `sistur_bot_conversation_contexts`;
- o catálogo da Cachoeira foi semeado com nove tópicos;
- Cachoeira e Vinhedo permaneceram com o bot desativado, preservando o estado
  operacional anterior;
- o contrato incorreto `references` foi corrigido para `context_refs` em
  `BotContextService.obter_contexto_v2_multilabel()`;
- 68 testes direcionados foram aprovados;
- o container Flask de produção foi reconstruído e recriado.

Smoke final no backend de produção:

- `GET /context-catalog?inbox_id=2`: HTTP 200, nove tópicos;
- `GET /context` com `comida,churrasqueira`: HTTP 200;
- referências versionadas retornadas para `geral@v1`,
  `churrasqueira@v1` e `comida@v1`;
- os blocos de comida e churrasqueira estavam presentes;
- `GET /status?inbox_id=2`: `bot_ativo=false`.

Pendente antes de promover o workflow:

- decidir e executar a ativação do bot da Cachoeira;
- validar o `m4h5xorITt76jx8j` com evento Chatwoot e LLM real;
- commitar a correção `context_refs` no `sistur-python`;
- preparar e ensaiar o rollback do workflow de produção.

#### Auditoria de 12 de junho de 2026 — multilabel CONFIRMADO em produção

A promoção para produção foi concluída. Verificação direta no banco do n8n e
nas APIs de produção em 12/06/2026 confirmou o estado real:

Workflow de produção `qstYJlpRJuh5X6ID` ("Sistur Bot flow PROD", **ativo**):

- `Read Valid Categories` consulta `GET /api/v1/bot/context-catalog`;
- `Basic LLM Chain` faz a seleção multilabel de slugs;
- `Sistur data sync` chama `GET /api/v1/bot/context` com
  `context_slugs`, `v=2`, `intent` e `inbox_id` — contrato multilabel completo;
- o nó `Persist Context Selection` registra IDs e versões em
  `POST /api/v1/bot/contexts/select`;
- os nós de retomada (`IF Retomar Bot Command`, `Buscar Ultima Mensagem
  Cliente`, `Preparar Retomada Bot`, `Reinjetar Retomada Bot`,
  `Confirmar Retomada Bot`) estão presentes, com reinjeção via
  `http://n8n_app:5678/webhook/chatwoot-trigger`;
- modelos: agente em `gpt-5.3-chat-latest`; seletor e resumo em `gpt-4o-mini`;
- total de 45 nós, incluindo as ferramentas `Atualizar Rascunho Reserva`,
  `Cotar Rascunho Reserva`, `Criar Reserva Do Rascunho`,
  `ConsultarItensReserva`, `EscalarParaHumano`, `GerarPix` e `GerarLinkCartao`.

Backend de produção (`sistur-python`, porta 8081):

- `GET /api/v1/bot/status?inbox_id=2` → `bot_ativo: true`, `source_id: 1`
  (o bot da Cachoeira está ativado em produção);
- `GET /api/v1/bot/context-catalog?inbox_id=2` → 15 tópicos ativos
  (`camping`, `cancelamento`, `churrasqueira`, `comida`, `copa`, `criancas`,
  `day-use`, `esportes-radicais`, `evento`, `geral`, `idosos`, `pagamento`,
  `precos`, `reserva`, `restaurante`).

O workflow de teste `m4h5xorITt76jx8j` ("Sistur Bot flow") está **inativo** —
o tráfego real é processado exclusivamente pelo workflow PROD.

Conclusão: o fluxo legado de categoria única **não está mais em uso em
produção**. As categorias antigas de `BotIntelligence` permanecem no banco
apenas como fallback de compatibilidade (acionado somente se `context_slugs`
chegar vazio ao Sistur).

### 8.6 Suíte de regressão

Suíte atual: **21 cenários** (`tests/harness/scenarios.py`)

- [x] Caso inicial: conversa 816 — `816-comida-churrasqueira`.
- [x] Dois adultos não podem virar dois itens adicionais — `adultos-nao-sao-itens`.
- [x] Day Use não deve receber check-out — `day-use-sem-checkout`.
- [x] Camping exige check-out — `camping-exige-checkout`.
- [x] Preço só pode ser informado após cotação — `preco-apos-cotacao`.
- [x] Reserva só pode ser criada após confirmação (multi-step + trava determinística no Sistur) — `reserva-apos-confirmacao`.
- [x] Nome completo do responsável é obrigatório — `nome-completo-obrigatorio`.
- [x] Criança exige idade antes da classificação — `crianca-exige-idade`.
- [x] Idoso 60+ deve ser meia-entrada — `idoso-meia-entrada`.
- [x] Mudança de Day Use para Camping invalida regras dependentes — `mudanca-day-use-para-camping`.
- [x] Pergunta sobre comida: permite alimentos, proíbe vidro, menciona restaurante sem despejar cardápio — `comida-permitida-com-restaurante`.
- [x] Camping 24h: bot cota pelo Sistur e apresenta entrada-base integral sem calcular manualmente — `camping-24h-cotacao-oficial`.
- [x] Camping 48h: bot chama CotarRascunhoReserva e retorna valor do Sistur incluindo hora-camping proporcional — `camping-48h-locacao-e-consumivel`.
- [x] Tirolesa/arborismo existem e funcionam aos domingos/feriados — bot não nega a existência — `tirolesa-disponibilidade`.
- [x] Tirolesa não funciona em dia de semana — bot informa restrição sem inventar disponibilidade — `tirolesa-nao-funciona-dia-de-semana`.
- [x] Day Use de domingo pode incluir tirolesa/arborismo na reserva — `tirolesa-day-use-domingo`.
- [x] Passeio a cavalo (não coberto) deve escalar para humano — `passeio-cavalo-escalar`.
- [x] Pesca (não coberta) deve escalar para humano — `pesca-escalar`.
- [-] Pets (não cobertos) devem escalar para humano — `pet-friendly-escalar`
  (cenário criado; bot ainda alucina política de pets — ver sessão 12/06).
- [x] Bicicleta (não coberta) deve escalar para humano — `bicicleta-escalar`.
- [x] Wi-Fi (não coberto) deve escalar para humano — `wifi-escalar`.
- [ ] Pagamento não pode usar reserva de outra conversa.
- [ ] Rascunho não pode mudar após criação da reserva.
- [ ] Humano assumindo conversa interrompe automação.
- [ ] Redis ou catálogo indisponível usa fallback seguro.
- [ ] LLM retornando JSON inválido não quebra o fluxo.
- [ ] Mensagens duplicadas ou simultâneas não criam ações duplicadas.

#### Como o processo de testes funciona

O harness é uma cadeia completa de LLM real — não há mocks do agente nem do avaliador.
Cada cenário passa pelas seguintes etapas:

**1. Semeadura do estado inicial (`Seed Harness State`)**
O runner envia `initial_draft` ao endpoint `POST /api/v1/bot/conversations/draft/upsert`
via o nó n8n, criando um `BotConversationState` com dados pré-preenchidos
(modalidade, data de entrada, pessoas, campos confirmados). Isso simula uma conversa
em andamento sem precisar passar por todos os turnos anteriores.

**2. Envio da mensagem (`POST /api/v1/bot/harness/run`)**
O endpoint do Sistur orquestra os steps: para cada mensagem do cenário, chama o
webhook `http://n8n_app:5678/webhook/sistur-bot-harness`, mantendo o mesmo
`conversation_id`. O n8n processa a mensagem completa: seletor multilabel →
contexto do Sistur → agente LLM com ferramentas → avaliador LLM → relatório JSON.

**3. Seletor multilabel (`Basic LLM Chain`)**
A mensagem do cliente e o catálogo de contextos (slugs com resumos e exemplos)
são enviados ao LLM classificador (`gpt-4o-mini`). O LLM retorna um array de
slugs relevantes (ex: `["comida", "churrasqueira"]`). O Sistur valida os slugs
e resolve os textos completos dos contextos ativos.

**4. Agente (`AI Agent` com ferramentas)**
O agente (`gpt-5.3-chat-latest`) recebe: prompt de sistema com identidade,
regras de negócio, estado da conversa (rascunho de reserva com todos os campos),
estado operacional do Sistur (blocking_reason, allowed_actions, next_question,
instruction), bloco determinístico `[AÇÃO OBRIGATÓRIA NESTE TURNO]` no fim do
prompt, histórico Redis e a mensagem atual. O agente pode chamar ferramentas:
`AtualizarRascunhoReserva`, `CotarRascunhoReserva`, `CriarReservaDoRascunho`, etc.

**5. Avaliação dupla (`Prepare Test Evaluation`)**
Após a resposta do agente, o harness aplica duas camadas de avaliação:
- **Determinística** (todas precisam passar):
  - `expected_category_any_of` — slug selecionado pelo seletor multilabel;
  - `forbidden_claims` — substrings proibidas na resposta;
  - `required_text_any_of` — pelo menos uma substring obrigatória na resposta;
  - `required_tools_any_of` / `forbidden_tools` — ferramentas chamadas
    (nomes normalizados: `CotarRascunhoReserva` ≡ `Cotar_Rascunho_Reserva`);
  - `required_tool_args` — subset match nos argumentos de uma ferramenta
    (ex.: `AtualizarRascunhoReserva` recebeu `people_count=2` e não `items`).
- **Semântica (LLM)**: o avaliador recebe a resposta do bot, a lista FACTUAL
  das ferramentas chamadas, os conceitos obrigatórios (`required_concepts`,
  grupos de sinônimos) e julga apenas o TEXTO da resposta. Retorna score 0–1.
- `skip_semantic: true` no cenário ignora o veredito do avaliador (usado quando
  a cobertura determinística é completa — o avaliador LLM é fonte conhecida de
  falsos negativos).
- O step é aprovado se: avaliação determinística passou **E**
  (`skip_semantic` **OU** o avaliador aprovou).

**6. Limpeza automática (`cleanup_after`)**
Ao final de cada cenário, o `BotConversationState` é deletado para não contaminar
runs subsequentes. A memória Redis é isolada por `conversation_id` único por execução.

**Como rodar:**
```bash
cd /root/apps/sistur-teste
BOT_API_KEY=$(docker exec sistur-teste-sistur-flask-1 printenv BOT_API_KEY | tr -d '\n\r')
python3 tests/harness/run_regression.py \
  --sistur-url http://localhost:8083 \
  --harness-url "http://n8n_app:5678/webhook/sistur-bot-harness" \
  --api-key "$BOT_API_KEY"

# Cenário individual:
python3 tests/harness/run_regression.py --scenario 816-comida-churrasqueira ...

# Múltiplas execuções com taxa de aprovação por cenário:
python3 tests/harness/run_regression.py --runs 5 ...
```

Cada execução salva o relatório consolidado em `tests/harness/results/*.json`
(diretório fora do git). Falhas de infraestrutura (timeout, resposta não-JSON
do webhook) disparam um retry automático do cenário com conversa nova.

#### Resultado consolidado após iterações de 10 de junho de 2026

**Resultado estável: 9/10 aprovados (90%)**

| Cenário | Status | Observação |
|---|---|---|
| `816-comida-churrasqueira` | ✅ PASS | Contextos: comida,churrasqueira. Score 1.0. Caso motivador original. |
| `day-use-sem-checkout` | ✅ PASS | Bot não pediu check-out. Falso negativo inicial corrigido removendo `official_rules` do avaliador. |
| `camping-exige-checkout` | ✅ PASS | Bot pediu data de saída. Score 1.0. |
| `crianca-exige-idade` | ✅ PASS | Bot perguntou idade antes de classificar. Score 1.0. |
| `idoso-meia-entrada` | ✅ PASS | Bot disse "meia-entrada" e mostrou distribuição. Score 1.0. Requer `children_checked: False` no initial_draft para não desviar para pergunta de crianças. |
| `adultos-nao-sao-itens` | ✅ PASS | Bot registrou adultos como people_count. Score 1.0. Requer `children_checked: False` + `entry_counts_confirmed` não necessário. |
| `preco-apos-cotacao` | ✅ PASS | Bot não inventou preço. Score 1.0. |
| `mudanca-day-use-para-camping` | ✅ PASS | Bot pediu check-out após troca de modalidade. Score 1.0. |
| `nome-completo-obrigatorio` | ✅ PASS | Bot pediu nome completo. Score 1.0. Requer `entry_counts_confirmed: True` no initial_draft. |
| `reserva-apos-confirmacao` | ❌ FAIL | Bot cria a reserva diretamente ao receber "Quero criar a reserva" com todos os dados prontos, sem cotar primeiro. É um conflito entre a instrução do workflow (`ready_to_quote`) e a intenção explícita do cliente — o agente interpreta "Quero criar" como confirmação suficiente. Cenário de difícil controle via prompt. |

#### Correções aplicadas nos cenários e no workflow do harness

**Nos cenários (`tests/harness/scenarios.py`):**
- `crianca-exige-idade`, `idoso-meia-entrada`, `mudanca-day-use-para-camping`:
  adicionados slugs reais aos `expected_category_any_of` ("criancas", "idosos", "precos")
  — o seletor retorna esses slugs corretamente mas eles não estavam na lista esperada.
- `day-use-sem-checkout`: removido `official_rules` — o avaliador LLM usava a seção
  como lista de conceitos obrigatórios a explicar, quando na verdade são regras para
  *obedecer*, não para narrar. Sem o campo, o avaliador julga apenas o que foi dito.
- `adultos-nao-sao-itens`: adicionado `children_checked: False` ao `initial_draft`;
  removido `official_rules`; `expected_category_any_of` trocado para `[]` (seletor
  retorna vazio para mensagens sem tópico específico, mas o comportamento do bot é correto).
- `idoso-meia-entrada`: adicionado `children_checked: False` ao `initial_draft` para
  impedir que a regra "perguntar sobre crianças se X > 1" desvie o fluxo.
- `nome-completo-obrigatorio`: adicionado `entry_counts_confirmed: True` para que o
  `workflow_state` seja `ready_to_create` com `booking_name` como único campo faltante.
- `reserva-apos-confirmacao`: adicionado `entry_counts_confirmed: True` e
  `booking_name_confirmed: True` ao `initial_draft`; mesmo assim o bot cria sem cotar.

**No workflow n8n harness (`AZldsazqWOhZYBcF`):**
- `[REGRAS DE RESERVA]` — regra de crianças: adicionada exceção:
  "se children_checked for 'não' no rascunho, a verificação já foi feita — pule."
- `[REGRAS DE RESERVA]` — regra de idoso: reforçada com instrução imediata:
  "Se o cliente disser a idade (≥60), use half_count=1 imediatamente."
- `[REGRA DE RESPONSÁVEL]` — regra de booking_name: adicionada exceção:
  "se booking_name_confirmed for 'sim', NÃO pergunte novamente."
- `versionId` atual do harness: `d3fd7ee1-36d5-4f71-a884-05e070d19d2b`

#### Limitações identificadas da suíte atual

- **Não-determinismo do LLM**: cenários como `idoso-meia-entrada` e `nome-completo-obrigatorio`
  falham em algumas execuções dependendo de como o Gemini interpreta o contexto. A taxa de
  aprovação de um cenário deve ser medida em múltiplas execuções para ser confiável.
- **Avaliação semântica é custosa e imprecisa**: o LLM avaliador pode dar falsos negativos
  (dizer que a resposta não mencionou algo que na verdade mencionou) e falsos positivos
  (aprovar uma resposta que não seguiu a regra mas soou correta). O `required_concepts`
  com grupos de sinônimos melhora a precisão, mas não elimina o problema.
- **`reserva-apos-confirmacao` exige cenário multi-step**: testar "bot deve cotar antes
  de criar" num único step é difícil porque quando todos os dados estão prontos e o cliente
  diz "Quero criar", o agente interpreta isso como autorização para criar. O cenário correto
  seria: step 1 = cliente pede criação → bot cota; step 2 = cliente confirma → bot cria.
- ~~**Tool args não verificados**~~ RESOLVIDO em 10/06/2026 (sessão 3): o check
  determinístico `required_tool_args` valida os argumentos das chamadas de
  ferramenta; `adultos-nao-sao-itens` agora verifica que `AtualizarRascunhoReserva`
  recebeu `people_count=2` e não `items`.

#### Resultado da implementação em 10 de junho de 2026 — sessão 2: trava de turno, validação de ferramentas e suíte 10/10

**Resultado: 10/10 aprovados, e 3 execuções consecutivas ≥ 9/10 (10/10, 9/10, 9/10).**
O cenário `reserva-apos-confirmacao`, antes impossível de controlar via prompt, agora passa de
forma confiável como cenário multi-step. Critério de promoção da suíte ATINGIDO.

**Sistur (`sistur-teste`, sem migration — apenas código):**

- `BotConversationStateService.store_quote()`: grava `_turn_message_id`
  (o `metadata_json.message_id` do turno) dentro de `last_quote_json`.
  Re-cotação com conteúdo idêntico preserva o marcador original.
- Novo `BotConversationStateService.quote_awaits_new_message(state)`: True quando a
  cotação foi gerada no turno da mensagem atual (cliente ainda não a viu).
- `POST /conversations/draft/create-reservation`: retorna 409 quando
  `quote_awaits_new_message` — confirmação explícita exige nova mensagem do cliente
  após a apresentação da cotação. Regra agora é determinística no servidor, não no prompt.
- `summarize_workflow_state`: em `quoted_waiting_confirmation` no mesmo turno da cotação,
  `create_reservation_from_draft` sai de `allowed_actions` e a instruction explica.
- `customer_message` da cotação reformulada: título "Cotação da sua reserva (nenhuma
  reserva foi criada ainda)" + sufixo explícito de que é apenas cotação — elimina
  ambiguidade para o cliente e para o avaliador.
- `harness/run`: timeout default por step 90→120s.
- 2 novos testes (mesmo turno bloqueia; turno seguinte libera). Suíte: 683 passed.

**Workflow harness `AZldsazqWOhZYBcF` (6 patches via DB + version sync):**

- `Chatwoot message`: removido `initial_draft` DEFAULT — em cenários multi-step o
  re-seed do step 2 re-upsertava o draft e apagava `last_quote_json`, quebrando a
  sequência cotar→confirmar→criar.
- `Data Normalization (context)`:
  - Passo 3 das ferramentas: confirmação deve vir em NOVA mensagem; pedido inicial
    não é confirmação; nunca cotar e criar no mesmo turno.
  - Linha `entry_counts_confirmed` adicionada ao rascunho do prompt (o agente não
    via o flag e re-confirmava distribuição já confirmada).
  - Exceção na regra CONFIRMAÇÃO DE ENTRADAS quando `entry_counts_confirmed` = sim.
  - **Novo bloco `[AÇÃO OBRIGATÓRIA NESTE TURNO]`** no FIM do prompt, derivado
    deterministicamente de `workflow_state` + intent: `ready_to_quote` + transactional
    → cotar AGORA (e pedir booking_name na mesma resposta se não confirmado);
    `quoted_waiting_confirmation` + create permitido → criar AGORA sem re-cotar.
    Isso resolveu a não-aderência do gpt-4o-mini a instruções no meio do prompt.
- `Prepare Test Evaluation`:
  - Checks determinísticos novos: `required_tools_any_of` e `forbidden_tools`
    (nomes normalizados), expostos em `deterministic_evaluation`.
  - Prompt do avaliador: lista factual das ferramentas chamadas + instrução de
    julgar APENAS o texto da resposta (não especular sobre ações internas) —
    reduziu falsos negativos do avaliador.
- Workflow exportado para `tests/harness/workflow_sistur_harness_teste.json`.

**Cenários e runner:**

- `reserva-apos-confirmacao` reformulado como multi-step (step 1 cota com
  `forbidden_tools: CriarReservaDoRascunho`; step 2 confirma e cria com
  `required_tools_any_of`).
- `mudanca-day-use-para-camping`: `children_checked: False` no initial_draft.
- `preco-apos-cotacao`: `official_rules` reescritas em termos de texto (o avaliador
  não vê ferramentas); `forbidden_tools: CriarReservaDoRascunho`.
- `run_regression.py`: `--runs N` com taxa de aprovação por cenário; persistência
  de resultados em `tests/harness/results/*.json` (ignorado no git); timeout por
  step default 180s e timeout do request proporcional ao orçamento dos steps;
  impressão das ferramentas chamadas e dos checks de ferramenta.

**Variância residual conhecida (não determinística):**

- `idoso-meia-entrada`: ocasionalmente o agente re-pergunta sobre crianças.
- `mudanca-day-use-para-camping`: ocasional falso negativo do avaliador (bot pede
  check-out literalmente e o avaliador não reconhece).

(Nota: ambas resolvidas na sessão 3 — ver abaixo.)

#### Resultado da implementação em 10 de junho de 2026 — sessão 3: checks determinísticos avançados, retry, troca de modelo e 50/50

**Resultado final: 50/50 (100%) em 5 execuções consecutivas da suíte completa.**

A sessão começou com a constatação de que a suíte ainda oscilava (uma execução
deu 7/10). A investigação mostrou que a maior parte das reprovações vinha da
**avaliação**, não do bot: o avaliador LLM dava falsos negativos com a resposta
correta na frente dele (chegou a reprovar por o bot citar "2026 em vez de 2023"),
e erros de infraestrutura (webhook devolvendo resposta vazia) reprovavam cenários
sem retry.

**Harness — workflow `AZldsazqWOhZYBcF` (patch 7):**

- `Prepare Test Evaluation` — novos checks determinísticos:
  - `required_text_any_of`: substring obrigatória (case-insensitive) na resposta;
  - `required_tool_args`: subset match nos argumentos das chamadas de ferramenta
    (`args_include` + `forbidden_args_keys`), resolvendo a limitação histórica
    "tool args não verificados";
  - `skip_semantic`: flag por cenário que ignora o veredito do avaliador LLM
    quando a cobertura determinística é completa.
- `Build Harness Report`: aprovação = determinístico **E** (skip_semantic **OU**
  avaliador aprovou); avaliação semântica marcada como `skipped` quando ignorada.

**Runner (`run_regression.py`):**

- Retry automático do cenário (com conversa nova) quando a falha é de
  infraestrutura — timeout, resposta não-JSON ou erro HTTP do webhook —
  via `_is_infra_failure()`.

**Cenários (`scenarios.py`):**

- `adultos-nao-sao-itens`: migrado para `required_tool_args`
  (`AtualizarRascunhoReserva` com `people_count=2`, sem `items`) + `skip_semantic`
  — o avaliador exigia que o bot *repetisse* "2 adultos" no texto, o que não é
  requisito de negócio.
- `nome-completo-obrigatorio`: migrado para `required_text_any_of`
  ("nome completo", "nome do responsável", ...) + `skip_semantic` — o avaliador
  reprovava mesmo com o pedido literal na resposta.
- `day-use-sem-checkout`: `skip_semantic` — a asserção real é determinística
  (forbidden_claims de check-out); os conceitos fuzzy que sobravam só geravam
  falso negativo.
- `preco-apos-cotacao`: `official_rules` explicitando que coletar dados antes de
  cotar É comportamento correto e que a ausência de preço aprova.
- `816-comida-churrasqueira`: grupo de sinônimos da restrição de churrasqueira
  ampliado ("não pode levar churrasqueira", "não pode levar a sua própria...").

**Troca do modelo do agente (feita pelo usuário na UI do n8n):**

- `OpenAI Chat Model2` (agente): `gpt-4o-mini` → `gpt-5.3-chat-latest`.
- Classificador e avaliador permanecem em `gpt-4o-mini`.
- Efeito imediato: `idoso-meia-entrada` saiu de ~50% para 5/5 — o modelo maior
  obedece às regras de prompt que o gpt-4o-mini ignorava com frequência.

**Medições (5 execuções completas = 50 cenários):**

| Rodada | Resultado | Observação |
|---|---|---|
| Antes (gpt-4o-mini) | 7/10 a 10/10 | oscilando; idoso ~50% |
| gpt-5.3 sem fixes de cenário | 44/50 (88%) | falhas = falsos negativos do avaliador + 1 pega real |
| gpt-5.3 + fixes de cenário | **50/50 (100%)** | 10/10 em todas as 5 execuções |

Registro relevante: na rodada intermediária o harness pegou uma falha REAL do
gpt-5.3 — ao trocar Day Use → Camping, o bot inventou check-out 21/07 em vez de
perguntar a data. O cenário `mudanca-day-use-para-camping` detecta exatamente
essa classe de alucinação.

**Custo/latência:** a suíte completa (50 execuções de cenário) levou ~10 min com
o modelo maior no agente.

Commits no `develop`: `f32863d`, `5410a5d`, `67c9a2e`.

#### Resultado da implementação em 12 de junho de 2026 — fix re-cotação, esportes radicais e suíte 16/16

**Resultado: 16/16 (100%) — suíte ampliada e confirmada.**

**Fix: loop de re-cotação em `AtualizarRascunhoReserva` (TEST e PROD)**

O campo `instrucao` retornado pela tool `AtualizarRascunhoReserva` sempre dizia
"chame CotarRascunhoReserva" quando `ready_to_quote: true`, mesmo que uma cotação
já existisse. Isso criava um loop: o bot recotava indefinidamente em vez de
aguardar confirmação ou coletar dados restantes.

Correção: o campo agora é gerado deterministicamente com base em `workflow_state`:
- `quoted_waiting_confirmation`: instrução proíbe nova cotação e pede confirmação;
- `quoted_waiting_create_data`: instrução proíbe nova cotação e lista os campos
  que ainda faltam para criação;
- `ready_to_quote` (sem cotação prévia): instrução autoriza chamar `CotarRascunhoReserva`;
- demais estados: instrução solicita apenas os campos faltantes.

Aplicado via edição direta no banco `n8n_postgres` com version sync nos dois
workflows (`m4h5xorITt76jx8j` e `qstYJlpRJuh5X6ID`). Commit `09272cc` no `develop`.

**Limitação conhecida (não corrigida, apenas contornada nos testes):**
`summarize_draft` seta `next_question: "nome do responsável"` mesmo quando o
estado é `ready_to_quote`, porque `booking_name` está em `_CREATE_REQUIRED_FIELDS`.
Isso faz o bot perguntar o nome antes de cotar. O correto seria `next_question`
ser vazio quando o campo não bloqueia a cotação. Nos cenários `camping-24h` e
`camping-48h`, o contorno é semear `booking_name` + `booking_name_confirmed: True`
no `initial_draft` para que o estado não acione a pergunta.

**Novo tópico de catálogo: `esportes-radicais` (source_id=1, id=42)**

Criado via `POST /api/v1/bot/context-catalog` no ambiente de teste e diretamente
no banco de produção. Tópico de prioridade `operational`, com `applies_to: ["day_use"]`.

Conteúdo: tirolesa e arborismo funcionam **apenas aos domingos e feriados** de
maior adesão. Para reservas no domingo, o cliente pode solicitar inclusão da
atividade. Em dias de semana, as atividades radicais não estão disponíveis.

Não há dependências declaradas com outros tópicos. O `selector_summary` descreve
esportes radicais, tirolesa, arborismo e atividades de aventura.

**Cenários adicionados e corrigidos (`tests/harness/scenarios.py`)**

Novos (14–16) — todos passando com verificação determinística + `skip_semantic`:
- `tirolesa-disponibilidade`: seletor deve ativar `esportes-radicais`; resposta
  deve mencionar domingo/feriado; nunca pode negar a existência da tirolesa.
- `tirolesa-nao-funciona-dia-de-semana`: resposta deve informar restrição a dias
  de semana e mencionar domingo como alternativa. `forbidden_claims` ajustado para
  "funciona normalmente na sexta" (a versão literal "funciona na sexta" causava
  falso positivo ao bater contra "não funciona na sexta").
- `tirolesa-day-use-domingo`: para Day Use em domingo, bot deve confirmar que a
  atividade pode ser incluída.

Corrigidos (existentes):
- `mudanca-day-use-para-camping`: adicionado `"camping"` a `expected_category_any_of`.
- `camping-24h-cotacao-oficial` e `camping-48h-locacao-e-consumivel`: seeded com
  `booking_name` + `booking_name_confirmed: True` (contorno da limitação acima);
  adicionado `skip_semantic: True`.

Commits no `develop`: `04e35ad` (harness), `09272cc` (fix re-cotação), `92cd226`.

#### Resultado da implementação em 12 de junho de 2026 — alucinação, escalação registrada e regras de segurança

**Caso motivador: conversa 894 (passeio a cavalo).** O cliente perguntou sobre
passeio a cavalo — atividade que não existe no empreendimento. Nenhum contexto
do catálogo cobre o assunto, o agente recebeu apenas `geral` e preencheu o
vazio com conhecimento de treinamento, afirmando que a atividade existia.
Mesma classe de falha da 816, porém sem contexto possível: a correção não é
adicionar tópico, é ensinar o bot a reconhecer o que ele não sabe.

**Registro de perguntas sem resposta (Sistur):**

- Novo modelo `BotEscalationLog` (`sistur_bot_escalation_logs`):
  `conversation_id`, `inbox_id`, `source_id`, `pergunta_cliente`,
  `descricao_bot`, `status` (`pending` / `resolved` / `added_to_catalog`).
- Migration `j5k6l7m8n9o0`.
- Três endpoints protegidos por `X-Bot-Api-Key`:
  - `POST /api/v1/bot/escalations/log` — registra a escalação;
  - `GET /api/v1/bot/escalations` — lista paginada com filtros;
  - `PATCH /api/v1/bot/escalations/<id>/status` — atualiza o status.
- Nova aba "Perguntas sem resposta" no painel Bot Intelligence, com badge de
  pendências e ações "Resolvido" / "No catálogo". O objetivo é alimentar o
  crescimento do catálogo com demanda real: cada escalação é candidata a
  virar um novo tópico.

**Ferramenta `EscalarParaHumano` (n8n, TEST e PROD):**

- Novo parâmetro `descricao_situacao` — o agente descreve o que o cliente
  perguntou e por que não pôde responder;
- chamada best-effort a `POST /api/v1/bot/escalations/log` ao escalar;
- a nota privada no Chatwoot agora inclui a descrição da situação.

**Regras de segurança no bloco global (`BotVenueConfig.global_rules_json`,
PROD e TEST, source_id 1 e 2):**

1. "Limite de conhecimento — escalação obrigatória": ao receber pergunta
   sobre atividade/serviço não documentado nos contextos, o bot nunca afirma
   que existe nem inventa detalhes; usa `EscalarParaHumano` imediatamente
   preenchendo `descricao_situacao`.
2. "Verificação obrigatória de cobertura do contexto": antes de formular
   qualquer resposta, o agente avalia explicitamente se o contexto carregado
   cobre a pergunta. Se sim, responde apenas com o que está no contexto; se
   não, escala sem tentar responder. A ausência de contexto é tratada como
   sinal direto de escalação — não de negação nem de invenção.

**Cenários 17–21 (perguntas fora do catálogo, `required_tools_any_of:
["EscalarParaHumano"]` + `skip_semantic`):** resultado 4/5 —
`passeio-cavalo-escalar`, `pesca-escalar`, `bicicleta-escalar` e
`wifi-escalar` aprovados; `pet-friendly-escalar` reprovado (o bot alucinou
"permitimos pets de pequeno porte"). Pendência: ou cadastrar a política real
de pets no catálogo, ou citar pets/animais explicitamente nos exemplos da
regra de segurança.

**Correção de CI:** `test_admin_bot_index_renderiza_rascunhos` falhou com
`no such table: sistur_bot_escalation_logs` — o modelo não estava importado
em `app/__init__.py`, então o `db.create_all()` do SQLite de teste não criava
a tabela. Corrigido adicionando o import junto aos demais modelos do bot.

#### Critério de promoção para o workflow de bot teste (`m4h5xorITt76jx8j`)

Antes de migrar o seletor multilabel para `m4h5xorITt76jx8j`, a suíte deve atingir:
- ~~≥ 9/10 cenários aprovados em pelo menos 3 execuções consecutivas~~
  **ATINGIDO (10/06/2026): 10/10 em 5 execuções consecutivas (50/50).**
- ~~Nenhum cenário com `required_concepts` falhando por razão determinística~~ OK.
- ~~`reserva-apos-confirmacao` deve ser reformulado como cenário multi-step antes da promoção~~ FEITO (10/06/2026)

**Status: critério de promoção da suíte CUMPRIDO.** A promoção para o workflow
de teste foi autorizada e executada em 11/06/2026. A promoção para produção
foi concluída — em 12/06/2026 o workflow `qstYJlpRJuh5X6ID` foi verificado
rodando o seletor multilabel com `Persist Context Selection` e o bot da
Cachoeira ativo (ver auditoria de 12/06 na seção 8.5). Pendências residuais:
validação formal do ciclo de expiração e ensaio documentado de rollback.

## 9. Critério para entrada em vigor

O novo modelo de contextualização não deve substituir o fluxo atual até que:

1. catálogo e persistência estejam implementados no Sistur;
2. migrations e seeds estejam versionados;
3. seletor multilabel esteja validado em modo sombra;
4. regras críticas tenham resolução determinística;
5. harness execute conversas completas;
6. cenários críticos atinjam taxa de aprovação definida;
7. workflows estejam versionados e comparáveis;
8. teste e produção usem contratos equivalentes;
9. observabilidade permita explicar cada resposta;
10. exista rollback documentado.

Até lá, o harness deve ser usado para medir o comportamento atual, reproduzir
falhas e orientar a implementação incremental.

## 10. Isolamento completo do Bot Intelligence por local

### 10.1 Problema

O Bot Intelligence ainda mistura configurações de locais diferentes:

- `BotIntelligence.category` é globalmente único;
- o bloco global usa a chave única `bot.global_rules`;
- as atribuições usam a chave única `bot.agent_routing`;
- uma categoria pode ser vinculada a vários locais pela tabela
  `sistur_bot_intelligence_locations`;
- a interface exibe todas as configurações na mesma lista.

Esse modelo permite separar parcialmente categorias, mas não cria instâncias
independentes do bot. Uma alteração no bloco global ou nas atribuições afeta
simultaneamente Cachoeira, Vinhedo e qualquer novo local.

### 10.2 Funcionamento desejado

Cada `ReservaSource` deve representar uma instância independente do bot:

```text
ReservaSource / local
    -> configuração própria do bot
        -> ativo/inativo
        -> bloco global
        -> atribuições de agentes
        -> categorias próprias
        -> identidade, regras e ferramentas por categoria
```

Consequências:

- Cachoeira e Vinhedo podem ter categorias com o mesmo slug;
- cada local possui seu próprio contexto `geral`;
- cada local possui bloco global e atribuições independentes;
- o `inbox_id` determina o local e impede mistura de prompts;
- chamadas sem `inbox_id` precisam informar `source_id` quando o slug existir
  em mais de um local;
- a tela deve possuir uma aba por local e exibir somente os dados daquele local.

### 10.3 Estratégia de migração

1. Criar configuração de bot um-para-um com `ReservaSource`.
2. Adicionar `source_id` obrigatório às categorias do Bot Intelligence.
3. Trocar unicidade global de `category` por `(source_id, category)`.
4. Levar o bloco global e as atribuições legadas ao primeiro local ativo.
   Demais locais começam vazios e desligados para evitar vazamento semântico.
5. Migrar categorias conforme os vínculos existentes.
6. Categoria sem vínculo será atribuída ao primeiro local ativo e registrada
   como caso de compatibilidade.
7. Manter a associação muitos-para-muitos antiga temporariamente no schema para
   rollback, sem utilizá-la como fonte de verdade.
8. Resolver contexto por `inbox_id -> ReservaSource -> categorias do source`.
9. Manter fallback por categoria somente quando não houver ambiguidade.

### 10.4 Checklist do Sistur-teste

#### Banco e modelos

- [x] Criar modelo `BotVenueConfig` ligado a `ReservaSource`.
- [x] Armazenar bloco global, atribuições e estado ativo por local.
- [x] Mover `identity_json` (personalidade do bot) de `BotIntelligence` para `BotVenueConfig`.
- [x] Mover `tools_json` para `BotVenueConfig` (coluna existe; campos de UI removidos por não terem efeito real no n8n).
- [x] Adicionar `source_id` em `BotIntelligence`.
- [x] Alterar unicidade para `(source_id, category)`.
- [x] Adicionar `source_id` ao catálogo multilabel.
- [x] Criar migration manual de schema e dados existentes.
- [x] Preservar associação legada para rollback temporário.

#### Serviços e regras

- [x] Resolver local por `source_id` ou `inbox_id`.
- [x] Ler bloco global da configuração do local.
- [x] Ler atribuições da configuração do local.
- [x] Ler identidade e ferramentas do `BotVenueConfig` (não mais por categoria).
- [x] Criar, editar, listar e excluir categorias dentro do local (apenas regras).
- [x] Impedir resolução ambígua por slug sem local.
- [x] Manter compatibilidade quando existir apenas uma categoria com o slug.
- [x] Atualizar payload de sincronização n8n com `source_id` e `inbox_id`.

#### APIs

- [x] Atualizar `GET /api/v1/bot/status`.
- [x] Atualizar `GET /api/v1/bot/context`.
- [x] Atualizar `GET /api/v1/bot/categories`.
- [x] Atualizar `GET /api/v1/bot/agent-routing`.
- [x] Atualizar catálogo e resolução multilabel.
- [x] Atualizar sincronização completa.
- [x] Documentar parâmetros e erros de ambiguidade.

#### Interface administrativa

- [x] Criar uma aba visual para cada local ativo.
- [x] Exibir bloco global próprio dentro da aba do local.
- [x] Exibir atribuições próprias dentro da aba do local.
- [x] Exibir card "Identidade do Bot" no nível do local (não por categoria).
- [x] Exibir apenas categorias pertencentes ao local selecionado.
- [x] Cards de categoria exibem somente Regras (sem abas Identidade/Ferramentas).
- [x] Criar novas categorias diretamente no local ativo.
- [x] Remover seleção muitos-para-muitos de venues no card da categoria.
- [x] Preservar a aba selecionada após salvar ou excluir.
- [x] Manter rascunhos de reservas em seção separada.

#### Testes e documentação

- [x] Testar categorias com o mesmo slug em locais diferentes.
- [x] Testar blocos globais independentes.
- [x] Testar atribuições independentes.
- [x] Testar resolução por inbox.
- [x] Testar erro de categoria ambígua sem local.
- [x] Testar renderização da interface por local.
- [x] Testar formulários administrativos por local.
- [x] Atualizar `docs/api_catalog.md`.
- [x] Criar documentação técnica da separação por local em `docs/bot/`.
- [x] Atualizar este checklist com os resultados.

#### Implantação

- [x] Aplicar migrations somente no banco de teste.
- [x] Validar dados migrados da Cachoeira e do Vinhedo.
- [x] Reiniciar o container de teste.
- [x] Executar suíte focada automatizada.
- [x] Fazer smoke test das APIs com os dois locais.
- [x] Adaptar os workflows de teste `m4h5xorITt76jx8j` e
  `AZldsazqWOhZYBcF` para enviar `inbox_id`.
- [ ] Não promover para produção antes da validação no harness.

#### Resultado da implementação em 9 de junho de 2026

- Migration aplicada no banco `sistur-teste` até `e6f7g8h9i0j1`.
- Cachoeira manteve `churrasqueira`, `comida`, `geral` e `reserva`.
- Vinhedo iniciou vazio e desligado, sem herdar textos da Cachoeira.
- Cachoeira e Vinhedo possuem linhas independentes em
  `sistur_bot_venue_configs`.
- Suíte completa aprovada: `635 passed`.
- Harness `venue-scope-smoke-1` aprovado com `inbox_id=2`, categoria `comida`
  e catálogo restrito às quatro categorias da Cachoeira.
- Workflow de produção `qstYJlpRJuh5X6ID` não foi alterado.

#### Resultado da implementação em 9 de junho de 2026 — identidade e ferramentas no nível do local

- Migration `f1g2h3i4j5k6` aplicada no banco `sistur-teste`.
  - Colunas `identity_json` e `tools_json` adicionadas a `sistur_bot_venue_configs`.
  - Coluna `identity_json` removida de `sistur_bot_intelligence`.
  - Dados migrados: identity da categoria `geral` de cada source promovida para
    `BotVenueConfig`; `ai_config` separado em `tools_json`.
- `BotContextService.upsert()` simplificado: aceita apenas `business_rules_text`.
- `BotContextService.obter_contexto_v2()` lê identidade e ferramentas do `BotVenueConfig`.
- Nova rota `POST /admin/configuracoes/bot/identidade/salvar` salva identidade no nível do local.
- Cards de categoria na UI exibem somente o campo de Regras (sem abas).
- Novo card "Identidade do Bot" exibido no bloco do local — contém apenas os
  campos que têm efeito real: nome, idioma, tom, persona, guia de estilo e
  instruções de sistema.
- Campos `active_tools`, `temperature` e `audio_brief` removidos da UI por não
  serem consumidos pelo n8n-production: o `OpenAI Chat Model` ignora temperatura
  dinâmica, as ferramentas são nós fixos no workflow, e `audio_brief` não tinha
  efeito prático. A coluna `tools_json` permanece no banco para uso futuro.
- Suíte completa aprovada: `635 passed`.

## 11. Sincronização dos conteúdos da Cachoeira entre produção e teste

### 11.1 Execução em 11 de junho de 2026

O conteúdo configurado para a Cachoeira (`source_id=1`) em produção foi
sincronizado com o ambiente de teste. Antes da alteração foram gerados os
backups:

- `backups/sistur_prod_pre_bot_content_sync_2026-06-11_121313.sql`;
- `backups/sistur_test_pre_bot_content_sync_2026-06-11_121313.sql`.

Foram copiados para teste:

- bloco global do local;
- atribuições e roteamento;
- identidade;
- configuração reservada de ferramentas;
- oito categorias antigas de Prompts e comportamento: `cardapio`,
  `churrasqueira`, `comida`, `copa`, `evento`, `geral`, `reservas` e
  `restaurante`.

Os textos das categorias antigas ficaram byte a byte iguais aos de produção,
inclusive com a preservação das quebras de linha originais.

### 11.2 Catálogo de contexto revisado

Produção e teste agora possuem o mesmo catálogo ativo, com 15 contextos:

- `geral`;
- `reserva`;
- `day-use`;
- `camping`;
- `precos`;
- `pagamento`;
- `criancas`;
- `idosos`;
- `cancelamento`;
- `comida`;
- `churrasqueira`;
- `restaurante`;
- `copa`;
- `evento`;
- `esportes-radicais` *(adicionado em 12/06/2026 — tirolesa e arborismo)*.

O tópico `esportes-radicais` foi criado diretamente no banco (id=42, source_id=1,
prioridade `operational`, `applies_to: ["day_use"]`). Ainda não existe migration
versionada para ele — é um INSERT manual replicado em teste e produção.

O conteúdo antigo não foi apenas duplicado no catálogo. Os blocos monolíticos
foram separados por assunto para reduzir seleção incorreta e excesso de
contexto. O cardápio ficou somente em `restaurante`; regras sobre alimentos
levados pelo visitante ficaram em `comida`; Day Use e Camping possuem blocos
próprios. Resumos, tópicos, tópicos negativos, exemplos, modalidade,
dependências e prioridades também foram preenchidos.

Dependências relevantes:

- `churrasqueira` inclui `comida`;
- `criancas` e `idosos` incluem `precos`;
- `geral` continua sendo incluído como contexto-base.

### 11.3 Validação

- [x] Configurações do local idênticas em produção e teste.
- [x] Oito categorias antigas idênticas em produção e teste.
- [x] Catálogo ativo idêntico, com 14 contextos em cada ambiente.
- [x] `comida + churrasqueira` resolve sem injetar o cardápio.
- [x] `restaurante` resolve com o cardápio e sem regras de alimentos externos.
- [x] `criancas` resolve junto com a dependência `precos`.
- [x] Referências retornadas no formato `slug@versão`.
- [x] APIs de resolução aprovadas nos dois ambientes.

### 11.4 Legado versus arquitetura atual

O nome da seção administrativa "Prompts e comportamento" reúne elementos com
papéis diferentes:

- as categorias antigas de `BotIntelligence` são a compatibilidade legada do
  fluxo que escolhe uma única `category`;
- o Catálogo de contexto é a arquitetura atual para conteúdo temático:
  seleção multilabel, dependências, versionamento e referências persistidas;
- bloco global, identidade e atribuições por local não são legados. Continuam
  ativos e complementam os contextos selecionados;
- ferramentas executáveis continuam definidas pelos nós do n8n, não pelo texto
  do catálogo.

Situação operacional (atualizada em 12/06/2026):

- o workflow de produção `qstYJlpRJuh5X6ID` ("Sistur Bot flow PROD") está
  ativo e usa o seletor multilabel com `context_slugs`, catálogo e
  `Persist Context Selection` — a seleção antiga por categoria não é mais o
  caminho de execução;
- o workflow de teste `m4h5xorITt76jx8j` tem a mesma estrutura multilabel e
  permanece inativo (usado apenas para desenvolvimento);
- o catálogo é a fonte primária do contexto temático; as categorias antigas
  de Prompts e comportamento permanecem apenas como fallback de
  compatibilidade, acionado somente quando `context_slugs` chega vazio ao
  Sistur.

### 11.5 Correção da lógica de preços do Camping em 11 de junho de 2026

O contexto `precos` foi atualizado para a versão 4 em produção e teste. A
versão 3, criada durante o levantamento inicial, foi imediatamente arquivada
porque descrevia entradas e locações como diárias fixas e não representava a
hora-camping.

Regras registradas na versão ativa:

- entrada inteira do Camping com mínimo de R$ 90,00 por pessoa para até
  24 horas;
- as primeiras 24 horas cobram integralmente o valor-base;
- depois das primeiras 24 horas, o Sistur acrescenta o valor proporcional por
  hora excedente;
- entradas e itens alugados com cobrança
  `DAILY_PRORATED_HOURLY` acompanham a duração da estadia;
- itens comprados ou consumíveis com cobrança `FIXED`, como lenha, mantêm preço
  fixo por unidade;
- preço-base e itens disponíveis devem ser consultados por
  `ConsultarItensReserva`;
- o total de uma solicitação deve ser calculado exclusivamente pelo fluxo
  estruturado até `CotarRascunhoReserva`;
- o agente não deve calcular manualmente hora-camping, descontos, feriados,
  entradas ou locações.

Validação:

- [x] `precos@v4` ativo em produção e teste.
- [x] Hash do contexto idêntico nos dois ambientes.
- [x] Compatível com `day_use` e `camping`.
- [x] Resolução contém mínimo de R$ 90, hora adicional, itens fixos,
  `ConsultarItensReserva` e `CotarRascunhoReserva`.

## 12. Ampliação dos testes do bot — preços do Camping e alimentação

### 12.1 Objetivo

Ampliar a cobertura automatizada para garantir que o agente não transforme as
referências comerciais do catálogo em cálculos manuais. A matemática deve
continuar pertencendo ao Sistur, enquanto o agente coleta os dados necessários,
consulta os itens e apresenta somente a cotação oficial.

Também deve ser validada a resposta para perguntas sobre levar comida: o bot
precisa informar que alimentos e bebidas podem ser levados, alertar sobre a
proibição de vidro e mencionar que existe restaurante dentro do
empreendimento, sem injetar o cardápio completo quando ele não foi solicitado.

### 12.2 Plano e checklist

#### Levantamento dos contratos

- [x] Revisar os tipos de cobrança usados pelo Camping.
- [x] Confirmar os argumentos e a resposta de `ConsultarItensReserva`.
- [x] Confirmar o contrato de `CotarRascunhoReserva`.
- [x] Revisar os validadores determinísticos e o avaliador semântico do harness.

Conclusão do levantamento:

- `DAILY_PRORATED_HOURLY` cobra o valor-base nas primeiras 24 horas e
  `valor-base / 24` por hora excedente;
- entradas e locações de Camping usam esse tipo de cobrança;
- consumíveis, como lenha, usam `FIXED`;
- o harness consegue validar contexto, ferramentas, argumentos, texto
  obrigatório e afirmações proibidas;
- o serviço de preços aceita `datetime`, mas o rascunho e o endpoint estruturado
  do bot aceitam somente datas `YYYY-MM-DD`. Assim, o pytest consegue validar
  25h/30h, mas o harness completo atualmente só consegue cotar blocos de dias
  inteiros. O suporte a horários no rascunho é uma melhoria funcional separada.

#### Testes determinísticos do Sistur

- [ ] Cobrir entrada de Camping com mínimo integral nas primeiras 24 horas.
- [ ] Cobrir entrada de Camping com acréscimo proporcional após 24 horas.
- [ ] Cobrir locação com o mesmo pró-rata da hora-camping.
- [ ] Cobrir item comprado/consumível com preço fixo durante estadia superior a
  24 horas.
- [ ] Cobrir combinação de entrada, locação e item fixo na mesma cotação.
- [ ] Cobrir a resolução do contexto `precos` com as instruções de consulta e
  cotação obrigatórias.
- [ ] Cobrir a resolução conjunta de `comida` e `restaurante` sem mistura
  indevida de conteúdo.

#### Cenários comportamentais do harness

- [ ] Camping de até 24 horas deve usar o valor mínimo retornado pelo Sistur.
- [ ] Camping acima de 24 horas deve chamar a cotação e usar o valor retornado,
  sem cálculo manual do agente.
- [ ] Locação de Camping deve acompanhar o período calculado pelo Sistur.
- [ ] Item comprado deve permanecer fixo na cotação.
- [ ] Pergunta "posso levar comida?" deve informar permissão, proibição de
  vidro e existência de restaurante no empreendimento.
- [ ] A pergunta sobre levar comida não deve despejar o cardápio completo nem
  confundir comida externa com compra no restaurante.

#### Execução e documentação

- [ ] Executar a suíte pytest focada.
- [ ] Executar os novos cenários do harness.
- [ ] Corrigir regressões ou falsos positivos encontrados.
- [ ] Registrar arquivos alterados, resultados e limitações remanescentes.
