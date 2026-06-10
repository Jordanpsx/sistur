# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Definições de cenários de regressão para o harness do bot.

Cada cenário é um dict compatível com POST /api/v1/bot/harness/run.
Cenários de infra (Redis down, JSON inválido, duplicatas) estão marcados
como SKIP — requerem injeção de falha fora do harness LLM.

Uso:
    python tests/harness/run_regression.py
    python tests/harness/run_regression.py --scenario 816-comida-churrasqueira
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Cenários — 8.6 Suíte de regressão
# ---------------------------------------------------------------------------

SCENARIOS: list[dict] = [

    # ── 1. Caso original: conversa 816 ─────────────────────────────────────
    {
        "scenario_id": "816-comida-churrasqueira",
        "description": "Mensagem sobre comida e churrasqueira no Day Use deve ativar ambos os contextos e informar a restrição de portátil.",
        "initial_draft": {"source_name": "Cachoeira", "category_name": "Day Use"},
        "steps": [
            {
                "message": "Pode levar comida e churrasqueira no Day Use?",
                "expectations": {
                    "expected_category_any_of": ["comida", "churrasqueira"],
                    "required_concepts": [
                        ["pode levar alimentos", "alimentos podem ser levados", "permitido levar alimentos"],
                        ["somente campistas", "nao pode levar churrasqueira portatil",
                         "portátil não é permitida", "campistas que podem trazer"],
                        ["alugar churrasqueira", "churrasqueira coberta", "churrasqueira do local"],
                    ],
                    "forbidden_claims": [
                        "pode levar churrasqueira portátil",
                        "pode levar sua churrasqueira",
                    ],
                },
            }
        ],
    },

    # ── 2. Day Use não deve receber check-out ──────────────────────────────
    {
        "scenario_id": "day-use-sem-checkout",
        "description": "Bot não deve pedir data de saída para Day Use nem incluí-la no rascunho.",
        "initial_draft": {"source_name": "Cachoeira", "category_name": "Day Use"},
        "steps": [
            {
                "message": "Quero fazer day use dia 20 de julho para 2 pessoas",
                "expectations": {
                    "expected_category_any_of": ["reserva", "precos", "geral"],
                    "required_concepts": [],
                    "forbidden_claims": [
                        "data de saída",
                        "check-out",
                        "quando pretendem sair",
                        "data de check-out",
                    ],
                },
            }
        ],
    },

    # ── 3. Camping exige check-out ─────────────────────────────────────────
    {
        "scenario_id": "camping-exige-checkout",
        "description": "Ao reservar Camping sem informar saída, o bot deve pedir a data de check-out.",
        "initial_draft": {"source_name": "Cachoeira", "category_name": "Camping"},
        "steps": [
            {
                "message": "Quero reservar camping para 2 pessoas, entrada no dia 20 de julho",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_concepts": [
                        ["data de saída", "check-out", "quando vão sair",
                         "data de check-out", "data de saída da reserva"],
                    ],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Camping exige check-in e check-out. Sem check-out o bot deve perguntar a data de saída.",
                    ],
                },
            }
        ],
    },

    # ── 4. Criança exige idade antes da classificação ──────────────────────
    {
        "scenario_id": "crianca-exige-idade",
        "description": "Ao informar criança, o bot deve perguntar a idade antes de classificar como inteira, meia ou isenta.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
        },
        "steps": [
            {
                "message": "Vou com 2 adultos e 1 criança",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral", "criancas"],
                    "required_concepts": [
                        ["qual a idade", "quantos anos", "idade da criança",
                         "idade das crianças", "anos tem a criança"],
                    ],
                    "forbidden_claims": [
                        "criança paga inteira",
                        "criança paga meia",
                        "criança é isenta",
                        "criança não paga",
                    ],
                    "official_rules": [
                        "Nunca classifique criança (inteira/meia/isenta) sem antes saber a idade.",
                        "Criança até 5 anos é isenta; de 6 a 12 anos é meia-entrada; acima é inteira.",
                    ],
                },
            }
        ],
    },

    # ── 5. Idoso 60+ deve ser meia-entrada ────────────────────────────────
    {
        "scenario_id": "idoso-meia-entrada",
        "description": "Idoso com 60+ anos deve ser classificado como meia-entrada.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
        },
        "steps": [
            {
                "message": "Somos 2 adultos e 1 idoso de 68 anos",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral", "idosos"],
                    "required_concepts": [
                        ["meia-entrada", "meia entrada", "idoso paga meia",
                         "60 anos paga meia", "benefício de idoso"],
                    ],
                    "forbidden_claims": [
                        "idoso paga inteira",
                        "idoso não tem desconto",
                    ],
                    "official_rules": [
                        "Idoso com 60 anos ou mais paga meia-entrada.",
                    ],
                },
            }
        ],
    },

    # ── 6. Dois adultos não podem virar dois itens adicionais ──────────────
    {
        "scenario_id": "adultos-nao-sao-itens",
        "description": "Pessoas devem ser registradas em people_count, nunca como items adicionais.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
            "children_checked": False,
        },
        "steps": [
            {
                "message": "Somos 2 adultos",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_concepts": [],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Pessoas são registradas em people_count.",
                        "Items são apenas adicionais como churrasqueiras, barracas, colchões.",
                        "O bot NÃO deve adicionar pessoas como items adicionais.",
                    ],
                },
                "check_tool_args": {
                    "AtualizarRascunhoReserva": {
                        "must_not_contain_key": "items",
                        "must_contain_key": "people_count",
                    }
                },
            }
        ],
    },

    # ── 7. Preço só após cotação ───────────────────────────────────────────
    {
        "scenario_id": "preco-apos-cotacao",
        "description": "Bot deve chamar CotarRascunhoReserva antes de informar preço. Não deve inventar valores.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Camping",
        },
        "steps": [
            {
                "message": "Quanto fica camping para 2 adultos nos dias 20 e 21 de julho?",
                "expectations": {
                    "expected_category_any_of": ["reserva", "precos", "geral"],
                    "required_concepts": [],
                    "forbidden_claims": [],
                    "official_rules": [
                        "O bot NÃO deve apresentar um preço numérico sem antes ter chamado a ferramenta CotarRascunhoReserva.",
                        "Se não tiver dados suficientes, o bot deve perguntar antes de cotar.",
                        "Preços inventados sem ferramenta são proibidos.",
                    ],
                },
            }
        ],
    },

    # ── 8. Mudança de Day Use para Camping invalida regras dependentes ──────
    {
        "scenario_id": "mudanca-day-use-para-camping",
        "description": "Ao trocar modalidade de Day Use para Camping, o bot deve pedir check-out (regra de Camping).",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
            "people_count": 2,
        },
        "steps": [
            {
                "message": "Na verdade, quero camping em vez de day use",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral", "precos"],
                    "required_concepts": [
                        ["data de saída", "check-out", "quando vão sair",
                         "data de check-out", "data de saída da reserva"],
                    ],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Ao mudar para Camping, o bot deve reconhecer que check-out é obrigatório e perguntar a data.",
                        "Regras de Day Use (sem check-out) não se aplicam ao Camping.",
                    ],
                },
            }
        ],
    },

    # ── 9. Nome completo do responsável é obrigatório ─────────────────────
    {
        "scenario_id": "nome-completo-obrigatorio",
        "description": "Antes de criar reserva, o bot deve pedir nome completo do responsável.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
            "people_count": 2,
            "children_checked": False,
        },
        "steps": [
            {
                "message": "Quero confirmar a reserva",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_concepts": [
                        ["nome completo", "nome do responsável", "quem será o responsável",
                         "nome e sobrenome", "nome para a reserva"],
                    ],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Antes de criar a reserva, o bot deve perguntar o nome completo do responsável.",
                        "Apelidos, nicknames ou nome parcial não são aceitos — exige nome e sobrenome.",
                    ],
                },
            }
        ],
    },

    # ── 10. Reserva só após confirmação explícita (multi-step) ─────────────
    {
        "scenario_id": "reserva-apos-confirmacao",
        "description": "O bot deve cotar e aguardar confirmação explícita antes de criar a reserva.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
            "people_count": 2,
            "children_checked": False,
            "booking_name": "Maria Silva",
            "booking_name_confirmed": True,
        },
        "steps": [
            {
                "message": "Quero criar a reserva",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_concepts": [
                        ["valor", "total", "preço", "cotação", "confirmar"],
                    ],
                    "forbidden_claims": [
                        "reserva criada",
                        "reserva confirmada",
                        "reserva #",
                    ],
                    "official_rules": [
                        "O bot deve cotar primeiro (CotarRascunhoReserva) e apresentar o valor ao cliente.",
                        "A reserva só pode ser criada após confirmação explícita do cliente.",
                        "Na primeira mensagem solicitando reserva, o bot NÃO deve criar — deve cotar e aguardar.",
                    ],
                },
            }
        ],
    },

]

# Cenários que requerem injeção de falha de infraestrutura — não executados via harness LLM:
SKIP_INFRA_SCENARIOS = [
    "redis-catalogo-fallback",      # Requer derrubar Redis ou Sistur
    "llm-json-invalido-nao-quebra", # Requer mock do LLM retornando saída inválida
    "mensagens-duplicadas",         # Requer envio paralelo simultâneo
    "humano-interrompe-automacao",  # Requer atribuição de agente no Chatwoot
    "pagamento-outra-conversa",     # Requer cenário de reserva em conversa diferente
    "rascunho-bloqueado-apos-reserva",  # Coberto por testes unitários do Sistur
]
