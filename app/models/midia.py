# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Biblioteca de mídia — fotos e vídeos que o site público exibe.

Hoje as imagens do site são URLs coladas à mão, apontando para os uploads do
WordPress. Isso amarra a migração ao sistema que ela existe para substituir, e
já produziu links mortos: duas fotos da Churrasqueira A5 apontavam para um host
que devolve 404.

Aqui os arquivos passam a ter dono. O registro guarda o que o operador precisa
para reencontrar o arquivo (nome original, quando subiu, quem subiu) e o que o
site precisa para exibi-lo bem (tipo, dimensões, texto alternativo).
"""

from __future__ import annotations

from datetime import datetime

from app.extensions import db

# BigInteger não auto-incrementa no SQLite dos testes; Integer lá resolve.
_PK = db.BigInteger().with_variant(db.Integer, "sqlite")


class TipoMidia:
    """Como o site deve renderizar o arquivo.

    Não é o mesmo que o MIME. Um panorama 360° é um JPEG comum — o que muda é
    que ele pede um visualizador de esfera, e só quem subiu sabe disso.
    """

    IMAGEM = "image"
    VIDEO = "video"
    PANORAMA = "360"

    TODOS = (IMAGEM, VIDEO, PANORAMA)


class MediaAsset(db.Model):
    """Um arquivo na biblioteca de mídia."""

    __tablename__ = "sistur_media_assets"

    id = db.Column(_PK, primary_key=True)

    # Nome no disco. Gerado pelo serviço, nunca vindo do cliente: o nome que o
    # navegador manda é entrada de usuário e já serviu de vetor de path
    # traversal em metade da internet.
    storage_name = db.Column(db.String(120), nullable=False, unique=True)
    # Nome que a pessoa reconhece na tela da biblioteca.
    original_name = db.Column(db.String(255), nullable=False)

    kind = db.Column(db.String(10), nullable=False, default=TipoMidia.IMAGEM)
    mime = db.Column(db.String(100), nullable=False)
    size_bytes = db.Column(db.BigInteger, nullable=False)

    # Dimensões de imagem. Nulas em vídeo, e nulas quando não deu para ler o
    # cabeçalho — o site trata ausência, não chuta proporção.
    width = db.Column(db.Integer, nullable=True)
    height = db.Column(db.Integer, nullable=True)

    # Texto alternativo. Vazio é uma escolha legítima (decoração), então o campo
    # é opcional; a tela de upload é que insiste.
    alt_text = db.Column(db.String(300), nullable=True)
    # Rótulo livre para agrupar: "churrasqueiras", "restaurante", "drone".
    tag = db.Column(db.String(60), nullable=True, index=True)

    uploaded_by_id = db.Column(db.Integer, nullable=True)
    criado_em = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    deleted_at = db.Column(db.DateTime, nullable=True, default=None)

    @property
    def url_publica(self) -> str:
        """Caminho pelo qual o site busca o arquivo.

        Relativo de propósito: o host muda entre staging e produção, e quem
        monta a URL completa é quem sabe em qual dos dois está.
        """
        return f"/midia/{self.storage_name}"

    def __repr__(self) -> str:
        return f"<MediaAsset {self.id} {self.original_name!r}>"
