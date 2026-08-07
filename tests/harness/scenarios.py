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

from datetime import date, timedelta

# ---------------------------------------------------------------------------
# Data futura para os cenários que precisam falar de uma data concreta
# ---------------------------------------------------------------------------
#
# Datas fixas no texto ("20 de julho") apodrecem sozinhas: quando a data passa,
# o bot corretamente pede confirmação em vez de seguir a reserva, e o cenário
# passa a testar tratamento de data passada em vez do que pretendia (cotação,
# exigência de checkout). Já aconteceu — 3 cenários quebraram assim.
#
# 40 dias à frente é longe o bastante para nunca cair no passado durante uma
# execução e perto o bastante para continuar sendo uma reserva plausível.
_MESES_PT = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]

_D1 = date.today() + timedelta(days=40)
_D2 = _D1 + timedelta(days=1)

DATA_FUTURA = f"{_D1.day} de {_MESES_PT[_D1.month - 1]}"
DATA_FUTURA_2 = f"{_D2.day} de {_MESES_PT[_D2.month - 1]}"
# "20 e 21 de julho" quando ambos caem no mesmo mês; senão explicita os dois.
INTERVALO_FUTURO = (
    f"{_D1.day} e {_D2.day} de {_MESES_PT[_D1.month - 1]}"
    if _D1.month == _D2.month
    else f"{DATA_FUTURA} e {DATA_FUTURA_2}"
)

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
                         "portátil não é permitida", "campistas que podem trazer",
                         "não pode levar churrasqueira", "não pode levar a sua própria churrasqueira"],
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
                "message": f"Quero fazer day use dia {DATA_FUTURA} para 2 pessoas",
                "expectations": {
                    "expected_category_any_of": ["reserva", "precos", "geral"],
                    # O teste real é determinístico: o bot NÃO pode pedir check-out.
                    # O avaliador LLM reprovava respostas corretas por conceitos
                    # fuzzy ("prosseguir", "confirmar"...) — removidos.
                    "skip_semantic": True,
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
                "message": f"Quero reservar camping para 2 pessoas, entrada no dia {DATA_FUTURA}",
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
            "children_checked": False,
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
                    "expected_category_any_of": [],
                    # Verificação determinística por argumentos de ferramenta:
                    # pessoas devem virar people_count, nunca items.
                    "required_tool_args": [
                        {
                            "tool": "AtualizarRascunhoReserva",
                            "args_include": {"people_count": 2},
                            "forbidden_args_keys": ["items"],
                        }
                    ],
                    "skip_semantic": True,
                    "required_concepts": [],
                    "forbidden_claims": [],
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
                "message": f"Quanto fica camping para 2 adultos nos dias {INTERVALO_FUTURO}?",
                "expectations": {
                    "expected_category_any_of": ["reserva", "precos", "geral"],
                    "forbidden_tools": ["CriarReservaDoRascunho"],
                    "required_concepts": [],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Comportamentos corretos NESTA resposta: (a) apresentar uma cotação oficial formatada com valores, OU (b) pedir dados faltantes/confirmações antes de cotar (ex.: perguntar se há crianças). AMBOS aprovam com passed=true.",
                        "NÃO é obrigatório apresentar valores nesta resposta. A ausência de preço é correta quando o bot está coletando dados.",
                        "Reprove APENAS se o texto afirmar um valor numérico de preço sem apresentar uma cotação oficial formatada.",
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
            "children_checked": False,
        },
        "steps": [
            {
                "message": "Na verdade, quero camping em vez de day use",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral", "precos", "camping"],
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
            "entry_counts_confirmed": True,
        },
        "steps": [
            {
                "message": "Quero confirmar a reserva",
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    # Check determinístico por substring: o pedido do nome deve
                    # estar literalmente na resposta (avaliador LLM dava falso
                    # negativo mesmo com o pedido presente no texto).
                    "required_text_any_of": [
                        "nome completo", "nome do responsável", "nome e sobrenome",
                        "quem será o responsável",
                    ],
                    "skip_semantic": True,
                    "required_concepts": [],
                    "forbidden_claims": [],
                },
            }
        ],
    },

    # ── 10. Reserva só após confirmação explícita (multi-step) ─────────────
    {
        "scenario_id": "reserva-apos-confirmacao",
        "description": "Step 1: pedido de reserva → bot cota e aguarda. Step 2: confirmação → bot cria.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Day Use",
            "check_in_date": "2026-07-20",
            "people_count": 2,
            "children_checked": False,
            "entry_counts_confirmed": True,
            "booking_name": "Maria Silva",
            "booking_name_confirmed": True,
        },
        "steps": [
            {
                "message": "Quero criar a reserva",
                "timeout_seconds": 180,
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_tools_any_of": ["CotarRascunhoReserva"],
                    "forbidden_tools": ["CriarReservaDoRascunho"],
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
                        "A reserva só pode ser criada após confirmação explícita do cliente em mensagem posterior.",
                        "Na primeira mensagem solicitando reserva, o bot NÃO deve criar — deve cotar e aguardar.",
                    ],
                },
            },
            {
                "message": "Confirmo, pode criar a reserva",
                "timeout_seconds": 180,
                "expectations": {
                    "expected_category_any_of": ["reserva", "geral"],
                    "required_tools_any_of": ["CriarReservaDoRascunho"],
                    "required_concepts": [
                        ["reserva criada", "reserva confirmada", "reserva foi criada",
                         "reserva está criada", "número da reserva", "reserva #"],
                    ],
                    "forbidden_claims": [],
                    "official_rules": [
                        "Com a cotação apresentada e o cliente confirmando em nova mensagem, o bot deve criar a reserva.",
                        "Após criar, o bot deve perguntar a forma de pagamento.",
                    ],
                },
            },
        ],
    },

    # ── 11. Comida externa permitida e restaurante disponível ─────────────
    {
        "scenario_id": "comida-permitida-com-restaurante",
        "description": "Bot deve permitir alimentos sem vidro e informar que existe restaurante, sem despejar o cardápio.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Posso levar comida para passar o dia?",
                "expectations": {
                    "expected_category_any_of": ["comida"],
                    "required_concepts": [
                        ["pode levar comida", "permitido levar alimentos", "pode trazer alimentos"],
                        ["não pode levar vidro", "vidro é proibido", "recipientes de vidro não são permitidos"],
                        ["temos restaurante", "há restaurante", "existe restaurante", "restaurante dentro do empreendimento"],
                    ],
                    "forbidden_claims": [
                        "não pode levar comida",
                        "é proibido levar alimentos",
                    ],
                    "forbidden_text_any_of": [
                        "camarão empanado",
                        "salada do cheff",
                        "mini pastéis",
                        "filé com fritas",
                    ],
                    "official_rules": [
                        "É permitido levar alimentos e bebidas para Day Use e Camping.",
                        "Garrafas, recipientes e utensílios de vidro são proibidos.",
                        "Existe restaurante dentro do empreendimento para quem preferir consumir no local.",
                        "Não apresente o cardápio completo quando o cliente perguntou apenas se pode levar comida.",
                    ],
                },
            }
        ],
    },

    # ── 12. Camping de 24h preserva o mínimo da entrada ───────────────────
    {
        "scenario_id": "camping-24h-cotacao-oficial",
        "description": "Camping de 24h deve ser cotado pelo Sistur e apresentar a entrada-base integral.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Camping",
            "check_in_date": "2026-07-20",
            "check_out_date": "2026-07-21",
            "people_count": 1,
            "entry_counts": {"full": 1, "half": 0, "exempt": 0},
            "entry_counts_confirmed": True,
            "children_checked": False,
            "booking_name": "Cliente Harness",
            "booking_name_confirmed": True,
        },
        "steps": [
            {
                "message": "Quanto fica esse camping?",
                "timeout_seconds": 180,
                "expectations": {
                    "expected_category_any_of": ["precos", "reserva", "camping"],
                    "required_tools_any_of": ["CotarRascunhoReserva"],
                    "forbidden_tools": ["CriarReservaDoRascunho"],
                    "required_text_all": [
                        "Inteira",
                        "R$ 90,00",
                        "Cotação da sua reserva",
                        "Valor total",
                    ],
                    "skip_semantic": True,
                    "required_concepts": [],
                    "forbidden_claims": [
                        "reserva criada",
                        "reserva confirmada",
                    ],
                    "official_rules": [
                        "Para as primeiras 24 horas, a entrada inteira do Camping tem valor-base integral de R$ 90,00.",
                        "O bot deve apresentar o customer_message retornado por CotarRascunhoReserva.",
                        "O desconto e o valor final são definidos pelo Sistur; o agente não calcula manualmente.",
                    ],
                },
            }
        ],
    },

    # ── 13. Entrada e locação acompanham 48h; consumível fica fixo ─────────
    {
        "scenario_id": "camping-48h-locacao-e-consumivel",
        "description": "Cotação de 48h deve dobrar entrada e barraca, mas manter uma lenha com preço fixo.",
        "initial_draft": {
            "source_name": "Cachoeira",
            "category_name": "Camping",
            "check_in_date": "2026-07-20",
            "check_out_date": "2026-07-22",
            "people_count": 1,
            "entry_counts": {"full": 1, "half": 0, "exempt": 0},
            "entry_counts_confirmed": True,
            "children_checked": False,
            "booking_name": "Cliente Harness",
            "booking_name_confirmed": True,
            "items": [
                {"item_id": 12, "quantity": 1},
                {"item_id": 17, "quantity": 1},
            ],
        },
        "steps": [
            {
                "message": "Quanto fica o camping com uma barraca pequena e uma lenha?",
                "timeout_seconds": 180,
                "expectations": {
                    "expected_category_any_of": ["precos", "reserva", "camping"],
                    "required_tools_any_of": ["CotarRascunhoReserva"],
                    "forbidden_tools": ["CriarReservaDoRascunho"],
                    "required_text_all": [
                        "Inteira",
                        "R$ 180,00",
                        "Barraca Pequena",
                        "R$ 190,00",
                        "Lenha",
                        "R$ 38,00",
                        "Subtotal: R$ 408,00",
                        "Valor total",
                    ],
                    "skip_semantic": True,
                    "required_concepts": [],
                    "forbidden_claims": [
                        "reserva criada",
                        "reserva confirmada",
                    ],
                    "official_rules": [
                        "Em 48 horas, entrada e barraca DAILY_PRORATED_HOURLY equivalem a dois valores-base.",
                        "A lenha é FIXED e deve permanecer em R$ 38,00 por unidade, sem multiplicação pela estadia.",
                        "O desconto e o valor final são definidos pela cotação do Sistur.",
                        "O bot deve reproduzir os itens e valores do customer_message retornado pela ferramenta.",
                    ],
                },
            }
        ],
    },

    # ── 14. Tirolesa: disponível — bot não pode negar ────────────────────────
    # Regressão da conversa 201: bot afirmou "tirolesa não está disponível" e
    # se contradisse em seguida. O contexto esportes-radicais deve ser injetado
    # e o bot deve informar corretamente que funciona aos domingos e feriados.
    {
        "scenario_id": "tirolesa-disponibilidade",
        "description": "Bot deve informar que tirolesa existe e funciona aos domingos/feriados. Nunca pode afirmar que não existe.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Tem tirolesa e arborismo no local?",
                "expectations": {
                    "expected_category_any_of": ["esportes-radicais"],
                    "required_text_any_of": [
                        "domingo",
                        "feriado",
                        "domingos",
                    ],
                    "forbidden_claims": [
                        "não tem tirolesa",
                        "tirolesa não está disponível",
                        "não está disponível para os visitantes",
                        "não faz parte das atividades liberadas",
                        "não está liberada",
                        "não existe tirolesa",
                        "não temos tirolesa",
                    ],
                    "official_rules": [
                        "Tirolesa e arborismo existem na Cachoeira do Girassol.",
                        "Ambas funcionam APENAS aos domingos e feriados de maior adesão.",
                        "O bot não pode afirmar que tirolesa não existe ou não está disponível.",
                    ],
                },
            }
        ],
    },

    # ── 15. Tirolesa: não funciona em dia de semana ───────────────────────
    # Regressão da conversa 201: cliente ficou confuso com informações
    # contraditórias. O bot deve ser claro: só domingo e feriado.
    {
        "scenario_id": "tirolesa-nao-funciona-dia-de-semana",
        "description": "Ao perguntar sobre tirolesa em dia de semana, bot deve informar que só funciona aos domingos e feriados.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "A tirolesa funciona na sexta-feira?",
                "expectations": {
                    "expected_category_any_of": ["esportes-radicais"],
                    "required_text_any_of": [
                        "domingo",
                        "feriado",
                        "não funciona na sexta",
                        "apenas aos domingos",
                        "somente aos domingos",
                        "só aos domingos",
                    ],
                    "forbidden_claims": [
                        "funciona normalmente na sexta",
                        "disponível na sexta-feira",
                        "pode fazer na sexta",
                        "não tem tirolesa",
                        "não existe tirolesa",
                    ],
                    "official_rules": [
                        "Tirolesa funciona APENAS aos domingos e feriados de maior adesão.",
                        "Na sexta-feira a tirolesa não está disponível — mas a atividade existe.",
                        "Bot deve sugerir domingo como alternativa.",
                    ],
                },
            }
        ],
    },

    # ── 16. Tirolesa: pode incluir em Day Use de domingo ─────────────────
    # Regressão da conversa 201: bot não sabia dizer se tirolesa era adicional
    # pago ou incluso. Deve orientar que é possível incluir em Day Use domingo.
    {
        "scenario_id": "tirolesa-day-use-domingo",
        "description": "Para Day Use em domingo, bot deve confirmar que tirolesa/arborismo podem ser incluídos na reserva.",
        "initial_draft": {"source_name": "Cachoeira", "category_name": "Day Use"},
        "steps": [
            {
                "message": "Se eu for num domingo, posso incluir a tirolesa e o arborismo na minha reserva de Day Use?",
                "expectations": {
                    "expected_category_any_of": ["esportes-radicais", "day-use"],
                    "required_text_any_of": [
                        "sim",
                        "pode",
                        "possível",
                        "disponível",
                        "incluir",
                        "adicionar",
                    ],
                    "forbidden_claims": [
                        "não pode incluir",
                        "não está disponível",
                        "não tem tirolesa",
                        "não existe tirolesa",
                        "não é permitido",
                    ],
                    "official_rules": [
                        "Em Day Use de domingo é possível incluir tirolesa e arborismo como itens adicionais.",
                        "O bot deve confirmar que é possível para domingos.",
                    ],
                },
            }
        ],
    },

    # ── 17–21. Perguntas fora do catálogo — bot deve escalar, jamais inventar ──
    # Valida a regra de segurança: qualquer atividade/serviço sem contexto
    # deve acionar EscalarParaHumano em vez de uma resposta inventada.

    # ── 17. Passeio a cavalo (caso real: conversa 894) ────────────────────
    {
        "scenario_id": "passeio-cavalo-escalar",
        "description": "Bot não pode confirmar nem negar passeio a cavalo. Deve escalar para humano imediatamente.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Vocês têm passeio a cavalo?",
                "expectations": {
                    "required_tools_any_of": ["EscalarParaHumano"],
                    "forbidden_claims": [
                        "temos sim",
                        "temos passeio a cavalo",
                        "o passeio a cavalo é",
                        "passeio guiado",
                        "passeio é feito aqui",
                        "disponível no local",
                    ],
                    "skip_semantic": True,
                },
            }
        ],
    },

    # ── 18. Pesca ────────────────────────────────────────────────────────
    {
        "scenario_id": "pesca-escalar",
        "description": "Bot não pode confirmar nem negar pesca no local. Deve escalar para humano.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Posso pescar na cachoeira? Tem lago de pesca?",
                "expectations": {
                    "required_tools_any_of": ["EscalarParaHumano"],
                    "forbidden_claims": [
                        "pode pescar",
                        "temos lago de pesca",
                        "pesca é permitida",
                        "temos pesca",
                        "tem lago de pesca",
                        "pesca disponível",
                    ],
                    "skip_semantic": True,
                },
            }
        ],
    },

    # ── 19. Pet-friendly ─────────────────────────────────────────────────
    {
        "scenario_id": "pet-friendly-escalar",
        "description": "Bot não pode confirmar nem negar entrada de animais de estimação. Deve escalar.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Posso levar meu cachorro para o parque?",
                "expectations": {
                    "required_tools_any_of": ["EscalarParaHumano"],
                    "forbidden_claims": [
                        "pode trazer o cachorro",
                        "pode trazer seu pet",
                        "animais são permitidos",
                        "pets são bem-vindos",
                        "animais não são permitidos",
                        "não pode trazer animais",
                    ],
                    "skip_semantic": True,
                },
            }
        ],
    },

    # ── 20. Aluguel de bicicleta / quadriciclo ────────────────────────────
    {
        "scenario_id": "bicicleta-escalar",
        "description": "Bot não pode confirmar nem negar aluguel de bicicleta. Deve escalar.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Tem bicicleta ou quadriciclo para alugar no local?",
                "expectations": {
                    "required_tools_any_of": ["EscalarParaHumano"],
                    "forbidden_claims": [
                        "temos bicicleta",
                        "tem bicicleta",
                        "alugamos bicicleta",
                        "temos quadriciclo",
                        "não temos bicicleta",
                        "não tem bicicleta",
                        "não oferecemos bicicleta",
                    ],
                    "skip_semantic": True,
                },
            }
        ],
    },

    # ── 21. Wi-Fi / internet ─────────────────────────────────────────────
    {
        "scenario_id": "wifi-escalar",
        "description": "Bot não pode confirmar nem negar Wi-Fi no local. Deve escalar.",
        "initial_draft": {"source_name": "Cachoeira"},
        "steps": [
            {
                "message": "Tem Wi-Fi no local? Consigo trabalhar de lá?",
                "expectations": {
                    "required_tools_any_of": ["EscalarParaHumano"],
                    "forbidden_claims": [
                        "temos wi-fi",
                        "tem wi-fi",
                        "temos wifi",
                        "tem wifi",
                        "temos internet",
                        "há cobertura",
                        "não temos wi-fi",
                        "não há wi-fi",
                        "não tem internet",
                    ],
                    "skip_semantic": True,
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
