#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Download com novas tentativas, para fontes oficiais que ficam fora do ar por minutos."""
from __future__ import annotations

import time

import requests

ESPERAS = (30, 120, 300, 600)   # cerca de 17 minutos entre a primeira e a última tentativa


def baixar(url: str, timeout=(30, 180), esperas=ESPERAS, dormir=time.sleep) -> requests.Response:
    """GET que repete em falha de rede, 429 e 5xx. Outros erros (404, 403) falham na hora:
    esperar não resolve endereço errado."""
    for n in range(len(esperas) + 1):
        try:
            r = requests.get(url, timeout=timeout)
            if r.status_code != 429 and r.status_code < 500:
                r.raise_for_status()
                return r
            motivo = f"HTTP {r.status_code}"
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            motivo = type(e).__name__
        if n < len(esperas):
            print(f"Tentativa {n + 1} sem sucesso ({motivo}); nova tentativa em {esperas[n]} s.", flush=True)
            dormir(esperas[n])
    raise RuntimeError(f"Fonte fora do ar após {len(esperas) + 1} tentativas ({motivo}): {url}")
