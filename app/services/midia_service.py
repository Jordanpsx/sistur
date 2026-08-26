# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Biblioteca de mídia — gravar, listar e apagar arquivos do site público.

Upload é a superfície onde um sistema web costuma ser aberto, então as decisões
aqui são deliberadas e vale dizer por quê:

* **O nome do arquivo é gerado, nunca recebido.** O nome que o navegador manda é
  entrada de usuário. `../../etc/cron.d/algo` é um nome de arquivo válido, e
  `secure_filename` sozinho já falhou o suficiente para não ser a única defesa.
  Guardamos um UUID mais a extensão que a gente decidiu, e o nome original vira
  só um rótulo no banco.
* **A extensão sai do conteúdo, não do nome.** Um `.jpg` que começa com
  `<?php` é um `.jpg` para quem confia no sufixo. Lemos os primeiros bytes e
  comparamos com assinaturas conhecidas.
* **A lista é fechada.** Formatos permitidos são os que o site sabe exibir. SVG
  fica de fora de propósito: é XML, executa script, e não há caso de uso aqui
  que justifique o risco.
* **O diretório serve arquivo, não executa.** Nada dentro dele é interpretado —
  o Flask entrega bytes com um Content-Type que a gente escolhe, e não o que o
  arquivo alega ser.
"""

from __future__ import annotations

import os
import re
import struct
import uuid
from datetime import datetime
from typing import BinaryIO

from app.core.audit import AuditAction, AuditService
from app.extensions import db
from app.models.midia import MediaAsset, TipoMidia
from app.services.base import BaseService


class MidiaService(BaseService):
    """Regras da biblioteca de mídia."""

    #: Onde os arquivos vivem dentro do container. Montado de fora — ver o
    #: docker-compose. Sem o mount, um rebuild levaria a biblioteca junto.
    DIRETORIO = os.environ.get("MIDIA_DIR", "/app/midia")

    #: Assinatura → (extensão, mime, tipo). A assinatura manda; a extensão do
    #: arquivo enviado é ignorada.
    _ASSINATURAS: tuple[tuple[bytes, int, str, str, str], ...] = (
        (b"\xff\xd8\xff", 0, "jpg", "image/jpeg", TipoMidia.IMAGEM),
        (b"\x89PNG\r\n\x1a\n", 0, "png", "image/png", TipoMidia.IMAGEM),
        (b"GIF87a", 0, "gif", "image/gif", TipoMidia.IMAGEM),
        (b"GIF89a", 0, "gif", "image/gif", TipoMidia.IMAGEM),
        (b"RIFF", 0, "webp", "image/webp", TipoMidia.IMAGEM),   # confirmado abaixo
        (b"ftyp", 4, "mp4", "video/mp4", TipoMidia.VIDEO),
        (b"\x1a\x45\xdf\xa3", 0, "webm", "video/webm", TipoMidia.VIDEO),
    )

    #: 80 MB. Um vídeo de drone de trinta segundos bem comprimido cabe; um
    #: arquivo de câmera direto da câmera não cabe, e não deve mesmo — subir
    #: 2 GB por um formulário web é pedir timeout.
    TAMANHO_MAXIMO = 80 * 1024 * 1024

    @classmethod
    def _identificar(cls, cabecalho: bytes) -> tuple[str, str, str] | None:
        """Descobre extensão, MIME e tipo pelos primeiros bytes.

        Args:
            cabecalho: Ao menos 16 bytes do início do arquivo.

        Returns:
            Tupla ``(extensao, mime, tipo)``, ou None se não reconhecer.
        """
        for assinatura, deslocamento, ext, mime, tipo in cls._ASSINATURAS:
            trecho = cabecalho[deslocamento : deslocamento + len(assinatura)]
            if trecho != assinatura:
                continue
            # RIFF sozinho também é WAV e AVI; WebP tem o marcador no byte 8.
            if ext == "webp" and cabecalho[8:12] != b"WEBP":
                continue
            return ext, mime, tipo
        return None

    @staticmethod
    def _dimensoes_png(dados: bytes) -> tuple[int, int] | None:
        if len(dados) < 24:
            return None
        largura, altura = struct.unpack(">II", dados[16:24])
        return largura, altura

    @staticmethod
    def _dimensoes_jpeg(dados: bytes) -> tuple[int, int] | None:
        i = 2
        while i + 9 < len(dados):
            if dados[i] != 0xFF:
                i += 1
                continue
            marcador = dados[i + 1]
            # SOF0..SOF3 e SOF5..SOF7 carregam as dimensões; os demais, não.
            if marcador in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7):
                altura, largura = struct.unpack(">HH", dados[i + 5 : i + 9])
                return largura, altura
            if marcador in (0xD8, 0x01) or 0xD0 <= marcador <= 0xD7:
                i += 2
                continue
            (tamanho,) = struct.unpack(">H", dados[i + 2 : i + 4])
            i += 2 + tamanho
        return None

    @classmethod
    def _dimensoes(cls, ext: str, dados: bytes) -> tuple[int | None, int | None]:
        """Largura e altura, quando dá para ler sem dependência externa.

        Falha em silêncio de propósito: dimensão ausente faz o site tratar o
        caso, e recusar um upload bom por causa de um cabeçalho exótico seria
        pior do que não saber a proporção.
        """
        try:
            par = cls._dimensoes_png(dados) if ext == "png" else (
                cls._dimensoes_jpeg(dados) if ext == "jpg" else None
            )
        except Exception:
            return None, None
        return par if par else (None, None)

    @classmethod
    def salvar(
        cls,
        arquivo: BinaryIO,
        *,
        original_name: str,
        alt_text: str | None = None,
        tag: str | None = None,
        eh_panorama: bool = False,
        ator_id: int | None = None,
    ) -> MediaAsset:
        """Grava um arquivo na biblioteca.

        Args:
            arquivo: Stream binário aberto para leitura.
            original_name: Nome que a pessoa enviou. Vira rótulo, não caminho.
            alt_text: Texto alternativo para leitores de tela.
            tag: Rótulo livre de agrupamento.
            eh_panorama: Marca uma imagem como 360°, o que muda como o site a
                exibe. É informação que só quem fotografou tem — nenhum byte do
                arquivo diz que ele é equirretangular.
            ator_id: Quem está subindo, para auditoria.

        Returns:
            O ``MediaAsset`` persistido.

        Raises:
            ValueError: Arquivo vazio, grande demais, ou de formato não aceito.
        """
        dados = arquivo.read(cls.TAMANHO_MAXIMO + 1)
        if not dados:
            raise ValueError("Arquivo vazio.")
        if len(dados) > cls.TAMANHO_MAXIMO:
            limite = cls.TAMANHO_MAXIMO // (1024 * 1024)
            raise ValueError(f"Arquivo acima do limite de {limite} MB.")

        identificado = cls._identificar(dados[:32])
        if identificado is None:
            raise ValueError(
                "Formato não aceito. Use JPG, PNG, GIF, WebP, MP4 ou WebM."
            )
        ext, mime, tipo = identificado

        if eh_panorama:
            if tipo != TipoMidia.IMAGEM:
                raise ValueError("Só uma imagem pode ser marcada como 360°.")
            tipo = TipoMidia.PANORAMA

        largura, altura = cls._dimensoes(ext, dados)

        # Nome gerado: sem nada do que veio do cliente no caminho.
        storage_name = f"{uuid.uuid4().hex}.{ext}"
        os.makedirs(cls.DIRETORIO, exist_ok=True)
        caminho = os.path.join(cls.DIRETORIO, storage_name)
        with open(caminho, "wb") as destino:
            destino.write(dados)

        asset = MediaAsset(
            storage_name=storage_name,
            original_name=(original_name or "sem-nome")[:255],
            kind=tipo,
            mime=mime,
            size_bytes=len(dados),
            width=largura,
            height=altura,
            alt_text=(alt_text or None),
            tag=(tag or None),
            uploaded_by_id=ator_id,
        )
        db.session.add(asset)
        db.session.commit()

        AuditService.log(
            AuditAction.create,
            "midia",
            entity_id=asset.id,
            previous_state=None,
            new_state={
                "storage_name": storage_name,
                "original_name": asset.original_name,
                "kind": tipo,
                "size_bytes": asset.size_bytes,
            },
            actor_id=ator_id,
        )
        return asset

    @classmethod
    def listar(cls, *, tag: str | None = None, kind: str | None = None) -> list[MediaAsset]:
        """Biblioteca ativa, da mais recente para a mais antiga."""
        q = db.session.query(MediaAsset).filter(MediaAsset.deleted_at.is_(None))
        if tag:
            q = q.filter(MediaAsset.tag == tag)
        if kind:
            q = q.filter(MediaAsset.kind == kind)
        return q.order_by(MediaAsset.criado_em.desc()).all()

    @classmethod
    def deletar(cls, asset_id: int, *, ator_id: int | None = None) -> None:
        """Tira o arquivo da biblioteca.

        Soft delete, e o arquivo **fica no disco**. Uma página publicada pode
        estar apontando para ele; apagar os bytes trocaria um item some da
        biblioteca por uma imagem quebrada no site, que é pior. Limpar o disco
        é uma varredura à parte, que cruza com o que as páginas usam.

        Raises:
            ValueError: Se o arquivo não existir ou já tiver sido removido.
        """
        asset = db.session.get(MediaAsset, asset_id)
        if asset is None or asset.deleted_at is not None:
            raise ValueError("Arquivo não encontrado.")

        antes = {"storage_name": asset.storage_name, "original_name": asset.original_name}
        asset.deleted_at = datetime.utcnow()
        db.session.commit()

        AuditService.log(
            AuditAction.delete,
            "midia",
            entity_id=asset.id,
            previous_state=antes,
            new_state=None,
            actor_id=ator_id,
        )

    @staticmethod
    def nome_seguro(nome: str) -> bool:
        """Se um `storage_name` pode virar caminho sem sair do diretório.

        Última linha de defesa na hora de servir: o nome vem da URL, e a URL vem
        de quem estiver do outro lado.
        """
        return bool(re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]{2,5}", nome))
