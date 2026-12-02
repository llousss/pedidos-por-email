"""Proteção dos testes: o app nunca abre o banco local de verdade (prog_carga.db) nem grava no ERP,
qualquer que seja a ordem em que os testes importam o app."""
import os
import tempfile

_PASTA = tempfile.mkdtemp(prefix='prog_carga_testes_')
os.environ['BANCO_LOCAL'] = os.path.join(_PASTA, 'testes.db')
os.environ['MODO_SIMULACAO'] = '1'


import sys  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _cache_do_mapa_vazio():
    """O cache curto do mapa (app.CACHE_*) é do módulo: cada teste começa e termina com ele vazio."""
    def limpar():
        app = sys.modules.get('app')
        for nome in ('CACHE_COLETAS', 'CACHE_RASTRO', 'CACHE_ROTAS'):
            cache = getattr(app, nome, None) if app else None
            if cache is not None:
                cache.invalidar()
    limpar()
    yield
    limpar()
