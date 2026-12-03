# -*- coding: utf-8 -*-
"""
rth_dialog_results — Mixin de busca STAC e exibição de cards de cenas
rth_dialog_results — RTH dialog mixin for STAC search and scene card display

# Copyright (C) 2026 Luciano dos Santos Cardoso Junior
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License v3
"""

# Biblioteca padrão para erros HTTP / Standard library for HTTP errors
import urllib.error

# Módulos Qt para widgets / Qt modules for widgets
from qgis.PyQt.QtWidgets import QApplication, QWidget, QGridLayout, QLabel
from qgis.PyQt.QtCore import Qt, QThread, pyqtSignal

# Importa busca STAC e bbox do canvas / Import STAC search and canvas bbox
from .rth_stac_api import (search_stac, search_stac_pc, get_bbox_from_canvas,
                           provider_label_for, _route_for, STAC_PC, STAC_ELEMENT84)
# Importa widget de card de cena / Import scene card widget
from .rth_scene_card import SceneCard

# Número de colunas no grid de cards / Number of columns in the card grid
_GRID_COLS = 4


class _PageLoader(QThread):
    """Executa a busca STAC em background para não travar a UI / Runs STAC search in background to keep UI responsive."""

    done   = pyqtSignal(list, int, object, object)  # features, total, next_body, prev_body
    failed = pyqtSignal(str)

    def __init__(self, fn, args, kwargs):
        super().__init__()
        self._fn     = fn
        self._args   = args
        self._kwargs = kwargs

    def run(self):
        try:
            result = self._fn(*self._args, **self._kwargs)
            if len(result) == 4:
                self.done.emit(*result)
            else:
                # search_stac retorna 2-tuple — completa com None, None
                self.done.emit(result[0], result[1], None, None)
        except urllib.error.URLError as e:
            self.failed.emit('URL:{}'.format(e.reason))
        except Exception as e:
            self.failed.emit(str(e))


class ResultsMixin:
    """Busca STAC, exibição de cards de cenas e seleção / STAC search, scene card display and selection."""

    def _on_puxar_clicked(self):
        """Executa a busca STAC com os parâmetros do formulário / Run STAC search with form parameters."""
        collection_id = self.combo_colecao.currentData()
        if not collection_id:
            self._set_status('Selecione uma coleção / Select a collection', error=True)
            return

        # Formata datas ISO 8601 / Format dates ISO 8601
        date_ini  = self.date_inicial.date().toString('yyyy-MM-dd') + 'T00:00:00Z'
        date_fim  = self.date_final.date().toString('yyyy-MM-dd') + 'T23:59:59Z'
        cloud_max = self.slider_nuvem.value()

        try:
            bbox = get_bbox_from_canvas(self.iface)
        except Exception as e:
            self._set_status('Erro ao obter extent: {} / Error getting extent: {}'.format(e, e), error=True)
            return

        # Armazena parâmetros da busca para paginação / Store search params for pagination
        self._search_params = {
            'collection_id': collection_id,
            'bbox':          bbox,
            'date_ini':      date_ini,
            'date_fim':      date_fim,
            'cloud_max':     cloud_max,
        }
        self._current_page   = 1
        self._total_matched  = 0
        self._next_body      = None
        self._prev_body      = None
        self._loading_more   = False
        self._e84_all_loaded = False

        # Conecta detecção de scroll (uma vez) para infinite scroll do Element84
        # Connect scroll detection (once) for Element84 infinite scroll
        if not getattr(self, '_scroll_connected', False):
            self.scroll_resultados.verticalScrollBar().valueChanged.connect(
                self._on_scroll_value_changed)
            self._scroll_connected = True

        self._load_page(1)

    def _load_page(self, page, cursor_body=None, _quiet=False):
        """Inicia carregamento de página em background / Start page loading in background.

        :param _quiet: True para infinite scroll — não desabilita btn_puxar nem mostra 'Carregando pág.'
        """
        p = self._search_params
        if not _quiet:
            if page == 1:
                self._set_status('Buscando... / Searching...')
            else:
                self._set_status('Carregando página {} / Loading page {}...'.format(page, page))
            self.btn_puxar.setEnabled(False)
            if hasattr(self, 'btn_prev_page'):
                self.btn_prev_page.setEnabled(False)
            if hasattr(self, 'btn_next_page'):
                self.btn_next_page.setEnabled(False)

        # Cancela loader anterior se ainda estiver rodando
        # Cancel previous loader if still running
        if hasattr(self, '_page_loader') and self._page_loader and self._page_loader.isRunning():
            self._page_loader.quit()
            self._page_loader.wait(2000)

        endpoint, _ = _route_for(p['collection_id'])
        # PC e Element84 usam paginação por cursor (token no link next/previous).
        # PC and Element84 use cursor-based pagination (token in next/previous link).
        if endpoint in (STAC_PC, STAC_ELEMENT84):
            fn     = search_stac_pc
            args   = (p['collection_id'], p['bbox'], p['date_ini'], p['date_fim'], p['cloud_max'])
            kwargs = {'cursor_body': cursor_body}
        else:
            fn     = search_stac
            args   = (p['collection_id'], p['bbox'], p['date_ini'], p['date_fim'], p['cloud_max'])
            kwargs = {'page': page}

        self._page_loader = _PageLoader(fn, args, kwargs)
        self._page_loader.done.connect(lambda f, t, nb, pb: self._on_page_loaded(page, f, t, nb, pb))
        self._page_loader.failed.connect(self._on_page_failed)
        self._page_loader.start()

    def _on_page_loaded(self, page, features, total, next_body, prev_body):
        """Callback executado na thread principal quando o loader termina / Callback on main thread when loader finishes."""
        self._current_page  = page
        self._total_matched = total
        self._next_body     = next_body
        self._prev_body     = prev_body
        self._loading_more  = False

        # Element84 usa infinite scroll via janela de datas — _on_page_loaded só é chamado
        # para a carga inicial (page=1). Cargas subsequentes usam _on_e84_more_loaded.
        # Element84 uses date-window infinite scroll — _on_page_loaded is only called for
        # the initial load (page=1). Subsequent loads use _on_e84_more_loaded.
        self._results = features

        self._populate_results(features, append=False)
        self._update_page_controls()

        col_id = self._search_params.get('collection_id', '')
        loaded = len(getattr(self, '_cards', []))
        if total > 0 and loaded < total:
            self._set_status(
                '{} carregadas de {} / {} loaded of {} — {}'.format(
                    loaded, total, loaded, total, col_id))
        else:
            count = total if total > 0 else loaded
            self._set_status('{} cenas encontradas / {} scenes found — {}'.format(
                count, count, col_id))

        self.btn_puxar.setEnabled(True)

    def _on_page_failed(self, msg):
        """Callback de erro do loader / Loader error callback."""
        self._loading_more = False
        self.btn_puxar.setEnabled(True)
        self._update_page_controls()
        p = self._search_params
        if msg.startswith('URL:'):
            provider = provider_label_for(p['collection_id'])
            self._set_status(
                'Este Provedor ({0}) se encontra indisponivel no momento, '
                'tente os outros provedores ou tente mais tarde / '
                'Provider ({0}) is currently unavailable, '
                'try another provider or try again later.'.format(provider),
                error=True)
        else:
            self._set_status('Erro: {} / Error: {}'.format(msg, msg), error=True)

    def _cancel_thumbs_now(self):
        """Cancela workers de thumbnail imediatamente / Cancel thumbnail workers immediately."""
        if hasattr(self, '_thumb_cancel'):
            self._thumb_cancel[0] = True

    def _on_prev_page(self):
        """Navega para a página anterior / Navigate to the previous page."""
        self._cancel_thumbs_now()
        page      = getattr(self, '_current_page', 1)
        prev_body = getattr(self, '_prev_body', None)
        if prev_body:
            self._load_page(page - 1, cursor_body=prev_body)
        elif page > 1:
            self._load_page(page - 1)

    def _on_next_page(self):
        """Navega para a próxima página / Navigate to the next page."""
        self._cancel_thumbs_now()
        page      = getattr(self, '_current_page', 1)
        total     = getattr(self, '_total_matched', 0)
        next_body = getattr(self, '_next_body', None)
        if next_body:
            self._load_page(page + 1, cursor_body=next_body)
        elif page * 100 < total:
            self._load_page(page + 1)

    def _on_scroll_value_changed(self, value):
        """Detecta fim do scroll e carrega mais para Element84 / Detect scroll end and load more for Element84."""
        col_id   = getattr(self, '_search_params', {}).get('collection_id', '')
        endpoint = _route_for(col_id)[0] if col_id else ''
        if endpoint != STAC_ELEMENT84:
            return
        vbar = self.scroll_resultados.verticalScrollBar()
        # Dispara quando está a 300px ou menos do fim / Trigger when 300px or less from the bottom
        if vbar.maximum() > 0 and value >= vbar.maximum() - 300:
            self._trigger_load_more()

    def _trigger_load_more(self):
        """Carrega mais cenas Element84 usando janela de datas (oldest datetime → date_ini).
        Load more Element84 scenes using a date window (oldest datetime → date_ini)."""
        if getattr(self, '_loading_more', False):
            return
        if getattr(self, '_e84_all_loaded', False):
            return
        if not getattr(self, '_results', []):
            return

        from datetime import datetime, timedelta, timezone

        datetimes = [
            f.get('properties', {}).get('datetime', '')
            for f in self._results
            if f.get('properties', {}).get('datetime')
        ]
        if not datetimes:
            return
        oldest_dt_str = min(datetimes)

        p = self._search_params
        if oldest_dt_str <= p['date_ini']:
            self._e84_all_loaded = True
            self._update_page_controls()
            return

        try:
            dt = datetime.fromisoformat(oldest_dt_str.replace('Z', '+00:00'))
            new_date_fim = (dt - timedelta(seconds=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        except Exception:
            return

        self._loading_more = True
        self._set_status('Carregando mais... / Loading more...')

        if hasattr(self, '_page_loader') and self._page_loader and self._page_loader.isRunning():
            self._page_loader.quit()
            self._page_loader.wait(2000)

        args   = (p['collection_id'], p['bbox'], p['date_ini'], new_date_fim, p['cloud_max'])
        kwargs = {'cursor_body': None}
        self._page_loader = _PageLoader(search_stac_pc, args, kwargs)
        self._page_loader.done.connect(self._on_e84_more_loaded)
        self._page_loader.failed.connect(self._on_page_failed)
        self._page_loader.start()

    def _on_e84_more_loaded(self, features, total, next_body, prev_body):
        """Callback para append de cenas Element84 via janela de datas / Callback for Element84 date-window append."""
        self._loading_more = False

        if not features:
            self._e84_all_loaded = True
            self._update_page_controls()
            self._set_status('Todas as cenas carregadas / All scenes loaded')
            self.btn_puxar.setEnabled(True)
            return

        existing_ids = {f.get('id') for f in self._results}
        new_features = [f for f in features if f.get('id') not in existing_ids]

        if not new_features:
            self._e84_all_loaded = True
            self._update_page_controls()
            self.btn_puxar.setEnabled(True)
            return

        self._results = self._results + new_features
        self._populate_results(new_features, append=True)
        self._update_page_controls()

        loaded = len(self._cards)
        self._set_status('{} cenas carregadas / {} scenes loaded'.format(loaded, loaded))
        self.btn_puxar.setEnabled(True)

    def _update_page_controls(self):
        """Atualiza texto e estado dos controles de paginação / Update pagination controls text and state."""
        page      = getattr(self, '_current_page', 1)
        total     = getattr(self, '_total_matched', 0)
        next_body = getattr(self, '_next_body', None)
        prev_body = getattr(self, '_prev_body', None)
        pages     = max(1, (total + 99) // 100) if total > 0 else 1
        loaded    = len(getattr(self, '_cards', []))

        col_id   = getattr(self, '_search_params', {}).get('collection_id', '')
        endpoint = _route_for(col_id)[0] if col_id else ''

        if endpoint == STAC_ELEMENT84:
            # Infinite scroll — sem botões de página, label mostra progresso de carregamento
            # Infinite scroll — no page buttons, label shows loading progress
            all_loaded = getattr(self, '_e84_all_loaded', False)
            if hasattr(self, 'lbl_page_info'):
                if all_loaded:
                    self.lbl_page_info.setText(
                        'Todas as {} cenas carregadas / All {} scenes loaded'.format(loaded, loaded))
                else:
                    self.lbl_page_info.setText(
                        '{} cenas carregadas • scroll ↓ para mais / {} scenes loaded • scroll ↓ for more'.format(
                            loaded, loaded))
                self.lbl_page_info.setVisible(True)
            for w in ('btn_prev_page', 'btn_next_page'):
                if hasattr(self, w):
                    getattr(self, w).setVisible(False)

        elif endpoint == STAC_PC:
            # Cursor-based: só navega se o body do cursor estiver disponível
            # Cursor-based: navigate only when cursor body is available
            if hasattr(self, 'lbl_page_info'):
                if total > 0:
                    self.lbl_page_info.setText(
                        'Pág. {} ({}) • {} cenas / Pg. {} ({}) • {} scenes'.format(
                            page, pages, total, page, pages, total))
                else:
                    self.lbl_page_info.setText('Página {} / Page {}'.format(page, page))
            has_prev = prev_body is not None
            has_next = next_body is not None
            if hasattr(self, 'btn_prev_page'):
                self.btn_prev_page.setEnabled(has_prev)
            if hasattr(self, 'btn_next_page'):
                self.btn_next_page.setEnabled(has_next)
            visible = has_prev or has_next
            for w in ('btn_prev_page', 'btn_next_page', 'lbl_page_info'):
                if hasattr(self, w):
                    getattr(self, w).setVisible(visible)

        else:
            # BDC/INPE — paginação por número de página
            # BDC/INPE — page-number pagination
            if hasattr(self, 'lbl_page_info'):
                self.lbl_page_info.setText(
                    'Pág. {} ({}) • {} cenas / Pg. {} ({}) • {} scenes'.format(
                        page, pages, total, page, pages, total))
            has_prev = page > 1
            has_next = total > 0 and page < pages
            if hasattr(self, 'btn_prev_page'):
                self.btn_prev_page.setEnabled(has_prev)
            if hasattr(self, 'btn_next_page'):
                self.btn_next_page.setEnabled(has_next)
            visible = has_prev or has_next
            for w in ('btn_prev_page', 'btn_next_page', 'lbl_page_info'):
                if hasattr(self, w):
                    getattr(self, w).setVisible(visible)

    def _populate_results(self, features, append=False):
        """Cria cards no scroll area e inicia carregamento assíncrono de thumbnails / Create cards in scroll area and start async thumbnail loading.

        :param append: True para adicionar ao grid existente (Element84 infinite scroll) /
                       True to add to existing grid (Element84 infinite scroll)
        """
        if not append:
            # Busca nova — cancela thumbnails antigos e recria tudo
            # Fresh search — cancel old thumbnails and rebuild everything
            if hasattr(self, '_thumb_cancel'):
                self._thumb_cancel[0] = True
            self._thumb_cancel = [False]
            self._cards = []
            self._selected_card_idx = None

            has = len(features) > 0
            self.btn_virtualizar.setEnabled(has)
            self.btn_baixar.setEnabled(has)

            inner = QWidget()
            inner.setStyleSheet('background: #111;')
            grid  = QGridLayout(inner)
            grid.setSpacing(8)
            grid.setContentsMargins(8, 8, 8, 8)
            grid.setColumnStretch(_GRID_COLS, 1)

            if not features:
                lbl = QLabel('Nenhuma cena encontrada / No scenes found')
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setStyleSheet('color: #666; font-size:13px;')
                grid.addWidget(lbl, 0, 0, 1, _GRID_COLS)

            self._inner_widget = inner
            self._grid         = grid
            self.scroll_resultados.setWidget(inner)
            self.scroll_resultados.setWidgetResizable(True)

        # Adiciona novos cards ao grid (funciona para fresh load e append)
        # Add new cards to grid (works for both fresh load and append)
        offset = len(self._cards)
        for i, feature in enumerate(features):
            idx  = offset + i
            card = SceneCard(idx, feature, parent=self._inner_widget)
            card.selected.connect(self._on_card_clicked)
            self._grid.addWidget(card, idx // _GRID_COLS, idx % _GRID_COLS)
            self._cards.append(card)

        # Habilita download se agora há cards / Enable download if there are now cards
        if append and self._cards:
            self.btn_virtualizar.setEnabled(True)
            self.btn_baixar.setEnabled(True)

        # Inicia carregamento apenas para os cards novos
        # Start loading only for the new cards
        for card in self._cards[offset:]:
            card.load_thumb(self._thumb_cancel)

    def _on_card_clicked(self, idx):
        """Seleciona o card clicado e desseleciona o anterior / Select clicked card and deselect previous."""
        if self._selected_card_idx is not None and self._selected_card_idx < len(self._cards):
            self._cards[self._selected_card_idx].set_selected(False)
        self._selected_card_idx = idx
        self._cards[idx].set_selected(True)
        self._selected_item = self._results[idx]

    def _deselect_all(self):
        """Desmarca todos os checkboxes e limpa a seleção atual / Uncheck all checkboxes and clear current selection."""
        for card in self._cards:
            card.chk.setChecked(False)
        if self._selected_card_idx is not None and self._selected_card_idx < len(self._cards):
            self._cards[self._selected_card_idx].set_selected(False)
        self._selected_card_idx = None
        self._selected_item     = None

    def _get_checked_features(self):
        """Retorna features com checkbox marcado ou a selecionada como fallback / Return checkbox-checked features or current selection as fallback."""
        checked = [
            self._results[i]
            for i, card in enumerate(self._cards)
            if card.is_checked()
        ]
        if checked:
            return checked
        if self._selected_item is not None:
            return [self._selected_item]
        return []
