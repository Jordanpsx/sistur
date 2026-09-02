# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Testes da biblioteca de mídia.

Upload é onde um sistema web costuma ser aberto, então o que estes testes
protegem é sobretudo isso: que o nome vindo do cliente nunca vire caminho, que a
extensão não decida o formato, e que o que sai da lista fechada seja recusado.
"""

import io
import os

import pytest

from app.core.models import AuditAction, AuditLog
from app.extensions import db as _db
from app.models.midia import MediaAsset, TipoMidia
from app.services.midia_service import MidiaService

JPEG = bytes.fromhex("ffd8ffe000104a464946000101") + b"\x00" * 40
PNG = (
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
    + (800).to_bytes(4, "big") + (600).to_bytes(4, "big") + b"\x00" * 20
)
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 40


@pytest.fixture
def guardar(app, db, tmp_path):
    """Salva na biblioteca, com o diretório apontado para o tmp do teste."""
    MidiaService.DIRETORIO = str(tmp_path)

    def _fn(dados: bytes, nome: str = "arquivo.bin", **kw):
        return MidiaService.salvar(io.BytesIO(dados), original_name=nome, **kw)

    return _fn


class TestFormato:
    def test_png_le_dimensoes(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "foto.png")
            assert (a.width, a.height) == (800, 600)
            assert a.kind == TipoMidia.IMAGEM
            assert a.mime == "image/png"

    def test_jpeg_reconhecido(self, app, guardar):
        with app.app_context():
            assert guardar(JPEG, "foto.jpg").mime == "image/jpeg"

    def test_mp4_vira_video(self, app, guardar):
        with app.app_context():
            assert guardar(MP4, "drone.mp4").kind == TipoMidia.VIDEO

    def test_extensao_mentirosa_nao_engana(self, app, guardar):
        """Um PHP chamado .jpg é recusado pelo conteúdo, não pelo nome."""
        with app.app_context():
            with pytest.raises(ValueError, match="não aceito"):
                guardar(b"<?php system($_GET[0]); ?>", "foto.jpg")

    def test_svg_recusado(self, app, guardar):
        """SVG é XML e executa script — fora da lista fechada de propósito."""
        with app.app_context():
            with pytest.raises(ValueError):
                guardar(b'<svg xmlns="http://www.w3.org/2000/svg"/>', "a.svg")

    def test_vazio_recusado(self, app, guardar):
        with app.app_context():
            with pytest.raises(ValueError, match="vazio"):
                guardar(b"", "a.jpg")

    def test_acima_do_limite(self, app, guardar, monkeypatch):
        monkeypatch.setattr(MidiaService, "TAMANHO_MAXIMO", 10)
        with app.app_context():
            with pytest.raises(ValueError, match="limite"):
                guardar(PNG, "a.png")


class TestNomeDeArquivo:
    def test_nome_do_cliente_nunca_vira_caminho(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "../../etc/cron.d/x.png")
            assert "/" not in a.storage_name
            assert ".." not in a.storage_name
            assert MidiaService.nome_seguro(a.storage_name)
            # O nome original sobrevive, mas como rótulo na tela — nunca caminho.
            assert a.original_name == "../../etc/cron.d/x.png"

    @pytest.mark.parametrize(
        "nome",
        [
            "../../etc/passwd",
            "..%2f..%2fetc",
            "a.jpg",
            "",
            "x" * 40 + ".jpg",
            "abcdef.jpg",
            "/etc/passwd",
            "0123456789abcdef0123456789abcdef.jpg/../x",
            "0123456789ABCDEF0123456789abcdef.jpg",  # hex maiúsculo não é o que geramos
        ],
    )
    def test_nome_seguro_recusa_o_que_nao_gerou(self, nome):
        assert MidiaService.nome_seguro(nome) is False

    def test_nome_seguro_aceita_o_que_gerou(self):
        assert MidiaService.nome_seguro("0123456789abcdef0123456789abcdef.jpg")


class TestPanorama:
    def test_marca_360(self, app, guardar):
        with app.app_context():
            assert guardar(PNG, "p.png", eh_panorama=True).kind == TipoMidia.PANORAMA

    def test_video_nao_pode_ser_360(self, app, guardar):
        with app.app_context():
            with pytest.raises(ValueError, match="imagem"):
                guardar(MP4, "v.mp4", eh_panorama=True)


class TestGestao:
    def test_auditoria_no_upload(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "a.png", ator_id=1)
            n = (
                _db.session.query(AuditLog)
                .filter_by(action=AuditAction.create, entity_id=a.id, module="midia")
                .count()
            )
            assert n == 1

    def test_deletar_e_soft_delete_e_mantem_o_arquivo(self, app, guardar, tmp_path):
        with app.app_context():
            a = guardar(PNG, "a.png")
            caminho = os.path.join(str(tmp_path), a.storage_name)
            MidiaService.deletar(a.id, ator_id=1)
            assert _db.session.get(MediaAsset, a.id).deleted_at is not None
            # Os bytes ficam: uma página publicada pode apontar para eles, e
            # trocar "some da biblioteca" por "imagem quebrada no site" é pior.
            assert os.path.exists(caminho)

    def test_deletar_duas_vezes(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "a.png")
            MidiaService.deletar(a.id)
            with pytest.raises(ValueError, match="não encontrado"):
                MidiaService.deletar(a.id)

    def test_listar_filtra_e_esconde_removidos(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "a.png", tag="churrasqueiras")
            guardar(MP4, "b.mp4", tag="drone")
            assert len(MidiaService.listar()) == 2
            assert len(MidiaService.listar(tag="drone")) == 1
            assert len(MidiaService.listar(kind=TipoMidia.VIDEO)) == 1
            MidiaService.deletar(a.id)
            assert len(MidiaService.listar()) == 1

    def test_url_publica(self, app, guardar):
        with app.app_context():
            a = guardar(PNG, "a.png")
            assert a.url_publica == f"/midia/{a.storage_name}"
