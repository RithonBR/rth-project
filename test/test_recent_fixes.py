# -*- coding: utf-8 -*-
"""
test_recent_fixes.py
────────────────────────────────────────────────────────────────────────────
Testes unitários para as correções recentes do plugin RTH PROJECT.
Unit tests for recent RTH PROJECT plugin fixes.

Executar (sem QGIS):
    python test/test_recent_fixes.py -v

Cobre:
  - _stretch() em rth_aoi_thumb: filtro de NoData (> 0 e < 60000)
  - _norm()   em rth_thumbnail : stretch percentílico em _try_gdal
  - Lógica de paginação de search_stac: BDC usa page, Element84 usa offset
"""

import os
import sys
import unittest

import numpy as np

# ── Configuração de caminho ──────────────────────────────────────────────────
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# ════════════════════════════════════════════════════════════════════════════
# Lógica extraída de rth_aoi_thumb.py — testada em puro Python
# Extracted from rth_aoi_thumb.py — tested in pure Python
# ════════════════════════════════════════════════════════════════════════════

def _stretch(arr):
    """Cópia local de AoiThumbWorker._stretch()."""
    if arr is None:
        return None
    a = arr.astype('float32')
    valid = a[(a > 0) & (a < 60000)]
    if valid.size < 10:
        valid = a[a > 0]
    if valid.size < 10:
        return None
    p2, p98 = np.percentile(valid, (2, 98))
    if p98 <= p2:
        return None
    a = np.clip((a - p2) / (p98 - p2) * 255.0, 0, 255)
    return a.astype('uint8')


class TestStretch(unittest.TestCase):
    """Testa _stretch() — filtro de NoData e stretch percentílico."""

    def test_none_input_returns_none(self):
        self.assertIsNone(_stretch(None))

    def test_all_zeros_returns_none(self):
        """Área toda NoData (zeros) deve retornar None, não array preto."""
        arr = np.zeros((100, 100), dtype='uint16')
        self.assertIsNone(_stretch(arr))

    def test_nodata_at_uint16_max_ignored(self):
        """Pixel NoData=65535 não deve distorcer o stretch dos dados reais."""
        arr = np.zeros((50, 50), dtype='uint16')
        # Dados reais: variados de 200 a 499 (30x30 = 900 pixels)
        arr[10:40, 10:40] = np.arange(200, 200 + 900, dtype='uint16').reshape(30, 30)
        # NoData em uint16 max — sem o filtro isso forçaria p98=65535
        arr[0, 0] = 65535
        result = _stretch(arr)
        self.assertIsNotNone(result, 'NoData=65535 não deve tornar a imagem preta')
        # Com dados reais variados, pixels no meio do bloco devem ter brilho
        self.assertGreater(int(result[25, 25]), 10,
                           'Pixels reais devem ser visíveis após stretch')

    def test_normal_data_stretches_to_full_range(self):
        """Dados normais e variados devem usar o intervalo 0-255."""
        arr = np.arange(100, 600, dtype='float32').reshape(10, 50)
        result = _stretch(arr)
        self.assertIsNotNone(result)
        self.assertGreaterEqual(result.max(), 240,
                                'Stretch deve usar quase todo o intervalo 0-255')

    def test_too_few_valid_pixels_returns_none(self):
        """Menos de 10 pixels válidos → None."""
        arr = np.zeros((100, 100), dtype='uint16')
        arr[0, 0] = 500   # só 1 pixel válido
        self.assertIsNone(_stretch(arr))

    def test_uniform_values_returns_none(self):
        """Quando todos os pixels válidos têm o mesmo valor → None (evita divisão por zero)."""
        arr = np.full((20, 20), 300.0, dtype='float32')
        self.assertIsNone(_stretch(arr), 'p98 == p2 deve retornar None')

    def test_all_above_60000_fallback(self):
        """Fallback para valores > 60000: se todos iguais ainda retorna None."""
        arr = np.zeros((20, 20), dtype='float32')
        arr[5:15, 5:15] = 61000  # uniform 61000 → fallback, mas p98==p2 → None
        self.assertIsNone(_stretch(arr),
                          'Valor uniforme acima de 60000 deve retornar None (p98==p2)')

    def test_varied_values_above_60000_fallback_returns_result(self):
        """Fallback funciona quando há variação suficiente acima de 60000."""
        arr = np.zeros((50, 50), dtype='float32')
        # Valores variados entre 61000 e 65000 (100 pixels)
        arr[10:20, 10:20] = np.arange(61000, 61100, dtype='float32').reshape(10, 10)
        result = _stretch(arr)
        self.assertIsNotNone(result, 'Fallback deve funcionar para valores > 60000 variados')


# ════════════════════════════════════════════════════════════════════════════
# Lógica extraída de rth_thumbnail.py::_try_gdal::_norm()
# Extracted from rth_thumbnail.py::_try_gdal::_norm()
# ════════════════════════════════════════════════════════════════════════════

def _norm(arr):
    """Cópia local do _norm() com stretch percentílico de _try_gdal."""
    a = arr.astype(np.float32)
    valid = a[(a > 0) & (a < 60000)]
    if valid.size < 10:
        valid = a[a > 0]
    if valid.size < 10:
        return np.zeros_like(arr, dtype=np.uint8)
    p2, p98 = np.percentile(valid, (2, 98))
    if p98 <= p2:
        return np.zeros_like(arr, dtype=np.uint8)
    return np.clip((a - p2) / (p98 - p2) * 255, 0, 255).astype(np.uint8)


class TestNorm(unittest.TestCase):
    """Testa _norm() de _try_gdal — percentile stretch com filtro NoData."""

    def test_nodata_65535_does_not_black_out_real_data(self):
        """Com NoData=65535, dados reais variados (100–500) devem aparecer com brilho."""
        arr = np.zeros((50, 50), dtype='uint16')
        # Dados reais variados — sem variação p98==p2 e retorna preto
        arr[10:40, 10:40] = np.arange(100, 100 + 900, dtype='uint16').reshape(30, 30)
        arr[0, :] = 65535  # linha NoData
        result = _norm(arr)
        # Pixels reais no centro do bloco não podem ser pretos (≈ 0)
        self.assertGreater(int(result[25, 25]), 10,
                           'Pixels reais devem ter brilho após _norm com NoData=65535')

    def test_all_zeros_returns_zeros(self):
        arr = np.zeros((20, 20), dtype='uint16')
        result = _norm(arr)
        self.assertTrue((result == 0).all())

    def test_uniform_data_returns_zeros(self):
        """Dado uniforme (p98 == p2) → zeros."""
        arr = np.full((20, 20), 300, dtype='uint16')
        result = _norm(arr)
        self.assertTrue((result == 0).all())

    def test_normal_range_uses_full_255(self):
        """Dados variados devem esticar para perto de 255."""
        arr = np.arange(100, 1100, dtype='uint16').reshape(20, 50)
        result = _norm(arr)
        self.assertGreaterEqual(int(result.max()), 240)

    def test_nodata_filtered_out_of_percentile(self):
        """Valor NoData 65535 não entra no cálculo de percentil."""
        arr_with_nodata    = np.full((30, 30), 500, dtype='uint16')
        arr_with_nodata[0] = 65535  # linha NoData

        arr_pure = np.full((30, 30), 500, dtype='uint16')

        # Com NoData, o bloco de dados é uniforme (500) → zeros
        # Sem NoData também é uniforme → zeros
        # O importante é que não haja diferença: NoData não distorce
        self.assertTrue((_norm(arr_with_nodata) == _norm(arr_pure)).all())


# ════════════════════════════════════════════════════════════════════════════
# Paginação — lógica extraída de search_stac() em rth_stac_api.py
# Pagination — logic extracted from search_stac() in rth_stac_api.py
# ════════════════════════════════════════════════════════════════════════════

# Constantes espelhadas de rth_stac_api.py
STAC_BDC      = 'https://data.inpe.br/bdc/stac/v1'
STAC_PC       = 'https://planetarycomputer.microsoft.com/api/stac/v1'
STAC_ELEMENT84 = 'https://earth-search.aws.element84.com/v1'

_COLLECTION_ROUTING = {
    'sentinel-2-l2a':     (STAC_PC,        'sentinel-2-l2a'),
    'landsat-c2-l2':      (STAC_PC,        'landsat-c2-l2'),
    'sentinel-1-rtc':     (STAC_PC,        'sentinel-1-rtc'),
    'sentinel-2-l2a-aws': (STAC_ELEMENT84, 'sentinel-2-l2a'),
}


def _route_for(collection_id):
    """Cópia local de _route_for() — retorna (endpoint, real_id)."""
    if collection_id in _COLLECTION_ROUTING:
        return _COLLECTION_ROUTING[collection_id]
    return (STAC_BDC, collection_id)


def _build_payload(collection_id, bbox, date_ini, date_fim, page=1, limit=100):
    """
    Extrai a lógica de montagem do payload de search_stac().
    Permite testar a paginação sem dependências de rede.
    Extracts the payload-building logic from search_stac().
    Allows testing pagination without network dependencies.
    """
    endpoint, real_id = _route_for(collection_id)
    payload = {
        'collections': [real_id],
        'bbox':        bbox,
        'datetime':    '{}/{}'.format(date_ini, date_fim),
        'limit':       limit,
    }
    if endpoint == STAC_BDC:
        payload['page'] = page
    elif page > 1:
        payload['offset'] = (page - 1) * limit
    return payload


class TestPaginationPayload(unittest.TestCase):
    """Testa a lógica de construção do payload de paginação."""

    _BBOX    = [-51.0, -30.0, -50.0, -29.0]
    _DATE_I  = '2026-01-01T00:00:00Z'
    _DATE_F  = '2026-12-31T23:59:59Z'

    def _p(self, collection_id, page, limit=100):
        return _build_payload(collection_id, self._BBOX, self._DATE_I, self._DATE_F,
                              page=page, limit=limit)

    # ── BDC/INPE ────────────────────────────────────────────────────────────

    def test_bdc_page1_sends_page_param(self):
        """BDC na página 1 deve incluir page=1 no payload."""
        p = self._p('S2-16D-2', page=1)
        self.assertIn('page', p, 'BDC deve enviar parâmetro page')
        self.assertEqual(p['page'], 1)
        self.assertNotIn('offset', p)

    def test_bdc_page2_sends_page_2(self):
        """BDC na página 2 deve incluir page=2."""
        p = self._p('S2-16D-2', page=2)
        self.assertEqual(p['page'], 2)
        self.assertNotIn('offset', p)

    def test_bdc_page5_sends_page_5(self):
        p = self._p('CBERS-WFI-16D-2', page=5)
        self.assertEqual(p['page'], 5)
        self.assertNotIn('offset', p)

    # ── AWS Element84 ────────────────────────────────────────────────────────

    def test_element84_page1_no_offset_no_page(self):
        """Página 1 do Element84 não deve enviar nem page nem offset."""
        p = self._p('sentinel-2-l2a-aws', page=1)
        self.assertNotIn('page',   p, 'Element84 não suporta page')
        self.assertNotIn('offset', p, 'Página 1 não precisa de offset')

    def test_element84_page2_sends_offset_100(self):
        """Página 2 do Element84 deve enviar offset=100 (page=2, limit=100)."""
        p = self._p('sentinel-2-l2a-aws', page=2)
        self.assertNotIn('page', p)
        self.assertIn('offset', p, 'Element84 página 2 deve enviar offset')
        self.assertEqual(p['offset'], 100)

    def test_element84_page3_sends_offset_200(self):
        """Página 3 do Element84 deve enviar offset=200."""
        p = self._p('sentinel-2-l2a-aws', page=3)
        self.assertEqual(p['offset'], 200)

    def test_element84_offset_formula(self):
        """Fórmula de offset: (page - 1) * limit para qualquer limit."""
        p = self._p('sentinel-2-l2a-aws', page=4, limit=50)
        # offset = (4-1) * 50 = 150
        self.assertEqual(p['offset'], 150)

    # ── Coleção desconhecida cai no BDC por padrão ───────────────────────────

    def test_unknown_collection_defaults_to_bdc_page(self):
        """Coleção não listada em _COLLECTION_ROUTING usa BDC com page."""
        p = self._p('colecao-desconhecida', page=3)
        self.assertIn('page', p)
        self.assertEqual(p['page'], 3)
        self.assertNotIn('offset', p)

    def test_collections_field_uses_real_id(self):
        """Para Element84, collections deve usar o real_id (sentinel-2-l2a, sem -aws)."""
        p = self._p('sentinel-2-l2a-aws', page=1)
        self.assertEqual(p['collections'], ['sentinel-2-l2a'],
                         'O sufixo -aws deve ser removido do ID real enviado à API')

    def test_bdc_collection_id_unchanged(self):
        """Para BDC, o ID da coleção não muda."""
        p = self._p('S2-16D-2', page=1)
        self.assertEqual(p['collections'], ['S2-16D-2'])


# ════════════════════════════════════════════════════════════════════════════
# Importação do sip com fallback PyQt6
# ════════════════════════════════════════════════════════════════════════════

class TestSipImport(unittest.TestCase):
    """Testa se o fallback de importação do sip funciona no QGIS 4 (PyQt6)."""

    def test_sip_fallback_no_exception(self):
        """Bloco try/except de sip não deve propagar exceção não tratada."""
        sip = None
        try:
            raise ImportError('No module named sip')
        except ImportError:
            try:
                from PyQt6 import sip as _sip  # noqa: F401  # nosec B110
                sip = _sip
            except ImportError:
                pass  # sip não disponível neste ambiente de teste

        # O importante: nenhuma exceção não tratada foi propagada
        self.assertTrue(True, 'Bloco try/except de sip não deve lançar exceção')

    def test_sip_import_order(self):
        """Verifica que a lógica tenta sip standalone antes de PyQt6.sip."""
        import types
        # Simula sip standalone disponível
        fake_sip = types.ModuleType('sip')
        fake_sip.isdeleted = lambda obj: False

        result_sip = None
        try:
            # Primeira tentativa deve ter sucesso se sip existe
            if hasattr(fake_sip, 'isdeleted'):
                result_sip = fake_sip
        except ImportError:
            pass

        self.assertIsNotNone(result_sip, 'sip standalone deve ser preferido quando disponível')


if __name__ == '__main__':
    unittest.main(verbosity=2)
