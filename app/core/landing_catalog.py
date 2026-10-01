# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Catálogo de apresentação do Landing CMS — rótulos e widgets dos blocos.

`LandingPageService.BLOCK_SCHEMAS` diz o que é **válido**. Este módulo diz como
aquilo se **mostra** a quem edita: o nome do campo em português, que tipo de
controle usar e o texto de ajuda.

Separado do serviço de propósito. O schema é contrato — mexer nele exige mexer
no Zod e no `switch` do React (ver `tests/test_landing_block_contract.py`).
Rótulo é texto de tela, muda sozinho. Misturar os dois faria toda correção de
vírgula parecer uma mudança de contrato.

O formulário é gerado a partir do schema, não escrito à mão. Um bloco novo
ganha tela assim que entra em BLOCK_SCHEMAS; sem rótulo aqui, aparece com o
nome técnico da prop — feio, mas funcional. Uma tela escrita à mão por tipo
simplesmente não existiria até alguém lembrar de criá-la.
"""

from __future__ import annotations

# Nome de cada tipo de bloco na tela, e para que serve.
BLOCOS: dict[str, dict[str, str]] = {
    "hero": {
        "label": "Destaque principal",
        "ajuda": "Faixa do topo, com título grande e botão. Use uma vez por página.",
    },
    "feature_grid": {
        "label": "Cartões",
        "ajuda": "Grade de cartões. Com imagem vira mosaico; sem imagem, lista de texto.",
    },
    "gallery": {
        "label": "Galeria de fotos",
        "ajuda": (
            "Mostra as fotos da biblioteca de mídia que têm a etiqueta informada, "
            "da mais nova para a mais antiga. Para mudar a galeria, suba ou apague "
            "fotos com essa etiqueta — não é preciso editar a página."
        ),
    },
    "rich_text": {
        "label": "Texto corrido",
        "ajuda": "Um ou mais parágrafos. Uma linha em branco separa parágrafos.",
    },
    "cta_banner": {
        "label": "Faixa de chamada",
        "ajuda": "Faixa colorida com um botão. Boa para fechar a página.",
    },
    "faq": {
        "label": "Regras e avisos",
        "ajuda": (
            "Painel de regras curtas, cada uma com um ícone — é o 'Para o seu "
            "bem-estar' da home. Para dúvidas que se abrem e fecham, use "
            "'Perguntas frequentes'."
        ),
    },
    "perguntas_frequentes": {
        "label": "Perguntas frequentes",
        "ajuda": (
            "Lista de dúvidas em sanfona: a resposta aparece ao clicar na "
            "pergunta. Boa para o fim da página."
        ),
    },
    "experience_selector": {
        "label": "Seletor de experiência",
        "ajuda": (
            "Mostra as experiências disponíveis e leva ao formulário de reserva. "
            "As opções vêm das categorias do Reservas que têm slug — não se "
            "cadastram aqui."
        ),
    },
    "google_reviews": {
        "label": "Avaliações do Google",
        "ajuda": (
            "Nota, total e trechos de avaliações de 4 e 5 estrelas, lidos do "
            "Google na hora de exibir. Aqui só se escolhe o título."
        ),
    },
    "plan_visit": {
        "label": "Planeje sua visita",
        "ajuda": (
            "Mapa, endereço e botões de rota (fixos do site) ao lado das regras "
            "da casa, que você cadastra aqui com um ícone cada."
        ),
    },
    "attractions": {
        "label": "O que você encontra aqui",
        "ajuda": (
            "Cartões com foto ou ícone e um selo curto com a condição de cada "
            "item — por exemplo 'Incluso no ingresso' ou 'Pago à parte'."
        ),
    },
    "price_table": {
        "label": "Tabela de valores",
        "ajuda": (
            "Os valores NÃO são digitados aqui: você escolhe o item e a faixa de "
            "dia, e o preço vem do Reservas na hora de exibir. Assim o site nunca "
            "anuncia um valor diferente do que o sistema cobra."
        ),
    },
}

# Rótulo de cada prop. Chaves iguais em blocos diferentes significam a mesma
# coisa, então uma tabela só é suficiente.
PROPS: dict[str, str] = {
    "title": "Título",
    "subtitle": "Subtítulo",
    "description": "Descrição",
    "image": "Imagem (URL)",
    "icon": "Ícone",
    "cta_label": "Texto do botão",
    "cta_href": "Link do botão",
    "paragraphs": "Parágrafos",
    "items": "Itens",
    "rows": "Linhas",
    "question": "Pergunta",
    "answer": "Resposta",
    "tag": "Etiqueta da biblioteca de mídia",
    "slug": "Item do Reservas",
    "label": "Rótulo exibido",
    "dia": "Faixa de dia",
    "prefixo": "Prefixo",
    "nota": "Observação",
    "aviso": "Aviso de funcionamento",
    "selo": "Selo",
    "rules_title": "Título das regras",
}

# Controle a usar quando o tipo Python sozinho não basta.
#   texto    — <input type=text> (padrão para str)
#   area     — <textarea> para textos longos
#   linhas   — <textarea> em que cada linha vira um item da lista
#   url      — <input type=url>, validado como protocolo pelo serviço
#   numero   — <input type=number>
#   item     — <select> de itens do catálogo de Reservas
#   dia      — <select> das faixas semana/fds/feriado
#   icone    — <select> dos ícones lineares que o site desenha
WIDGETS: dict[str, str] = {
    "description": "area",
    "answer": "area",
    "subtitle": "area",
    "nota": "area",
    "paragraphs": "linhas",
    "image": "url",
    "cta_href": "url",
    "slug": "item",
    "dia": "dia",
    "icon": "icone",
}

# Texto de ajuda por prop, onde a escolha não é óbvia.
AJUDA_PROP: dict[str, str] = {
    "cta_href": "Caminho interno (/reservar/) ou endereço completo (https://…).",
    "image": "Endereço completo da imagem. Sem javascript: ou data:.",
    "slug": "Identificador do item no Reservas. O preço vem dele.",
    "dia": "Qual tarifa mostrar: dia de semana, fim de semana ou data especial.",
    "prefixo": 'Texto antes do valor, por exemplo "a partir de".',
    "paragraphs": "Um parágrafo por linha.",
    "selo": "Condição curta, como 'Incluso no ingresso' ou 'Pago à parte · só aos domingos'.",
    "rules_title": "Aparece acima das regras, por exemplo 'Para o seu bem-estar'.",
    "aviso": "Uma linha curta abaixo do botão, como 'Fechado às quartas-feiras'.",
    "tag": "A mesma etiqueta usada ao subir as fotos, por exemplo 'galeria-home'.",
    "icon": "Desenho de traço fino, na cor do site. Deixe em branco para não usar ícone.",
}

# Rótulo de cada ícone no <select>. As chaves são as de ICONES_VALIDOS.
ICONES: list[tuple[str, str]] = [
    ("agua", "Água / piscina"),
    ("gastronomia", "Restaurante / comida"),
    ("camping", "Barraca / camping"),
    ("wifi", "Wi-Fi"),
    ("trilha", "Natureza / trilha"),
    ("sol", "Sol / dia"),
    ("som", "Som / música"),
    ("silencio", "Silêncio / noite"),
    ("pet", "Animais de estimação"),
    ("vidro", "Vidro / copo"),
    ("calendario", "Dias / funcionamento"),
    ("horario", "Horário"),
    ("familia", "Família / crianças"),
    ("seguranca", "Segurança"),
    ("info", "Informação geral"),
]

FAIXAS_DIA: list[tuple[str, str]] = [
    ("semana", "Dia de semana"),
    ("fds", "Fim de semana"),
    ("feriado", "Data especial / feriado"),
]


def label_bloco(tipo: str) -> str:
    """Retorna o nome de exibição de um tipo de bloco.

    Args:
        tipo: Slug do bloco (ex.: ``price_table``).

    Returns:
        Rótulo legível; fallback para o próprio slug.
    """
    return BLOCOS.get(tipo, {}).get("label", tipo)


def ajuda_bloco(tipo: str) -> str:
    """Retorna o texto explicativo de um tipo de bloco.

    Args:
        tipo: Slug do bloco.

    Returns:
        Texto de ajuda, ou string vazia se não houver.
    """
    return BLOCOS.get(tipo, {}).get("ajuda", "")


def label_prop(prop: str) -> str:
    """Retorna o rótulo de um campo de bloco.

    Args:
        prop: Nome da prop (ex.: ``cta_href``).

    Returns:
        Rótulo legível; fallback para o próprio nome da prop.
    """
    return PROPS.get(prop, prop)


def widget_prop(prop: str, tipo_py: type) -> str:
    """Decide qual controle de formulário renderiza uma prop.

    Args:
        prop: Nome da prop.
        tipo_py: Tipo Python declarado no schema do bloco.

    Returns:
        Slug do widget (``texto``, ``area``, ``linhas``, ``url``, ``numero``,
        ``item``, ``dia``).
    """
    if prop in WIDGETS:
        return WIDGETS[prop]
    if tipo_py is int:
        return "numero"
    return "texto"
