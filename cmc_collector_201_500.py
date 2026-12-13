#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
CMC COLLECTOR — RANGO 201-500  (v1: momentum temprano, 7 días)
- Misma arquitectura que el collector 201-300
- Captura el TOP 500 de CMC y se queda con ranks 201..500
- Guarda en data/cmc/market_history_201_500.csv (archivo activo 7 días)
- Rankings por segmento: 201_300, 301_400, 401_500
"""

import csv
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pandas as pd
import requests


# ============================================================
# CONFIGURACIÓN
# ============================================================

CMC_API_URL = (
    "https://pro-api.coinmarketcap.com/v1/"
    "cryptocurrency/listings/latest"
)

TOP_N = 500          # pedimos hasta 500
RANGO_MIN = 201      # pero solo guardamos 201..500
RANGO_MAX = 500

# ============================================================
# ARCHIVOS (v1: archivo activo de 7 días)
# ============================================================

DATA_DIR = Path("data") / "cmc"
CSV_201_500 = DATA_DIR / "market_history_201_500.csv"   # Archivo activo

DIAS_VENTANA = 7     # hoy + 6 anteriores (análisis semanal)

TIMEOUT = 30


# ============================================================
# TELEGRAM
# ============================================================

def enviar_telegram(msg):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram no configurado")
        return False
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        data = {"chat_id": chat_id, "text": msg}
        r = requests.post(url, data=data, timeout=20)
        return r.status_code == 200 and r.json().get("ok", False)
    except Exception as e:
        print(f"Error Telegram: {e}")
        return False


# ============================================================
# COLUMNAS
# ============================================================

CSV_COLUMNS = [
    "snapshot_id", "timestamp",
    "cmc_id", "name", "symbol", "slug",
    "cmc_rank", "segment",
    "price",
    "percent_change_1h", "percent_change_24h", "percent_change_7d",
    "percent_change_30d", "percent_change_60d", "percent_change_90d",
    "volume_24h", "volume_change_24h",
    "market_cap", "market_cap_dominance",
    "volume_marketcap_ratio", "marketcap_volume_ratio",
    "is_top100", "is_top200", "is_top300", "is_top400", "is_top500",
    "rank_gainer_500", "rank_loser_500", "rank_volume_500",
    "rank_gainer_segment", "rank_volume_segment",
    # --- columnas nuevas de momentum temprano ---
    "trend_score", "is_accelerating",
]


# ============================================================
# UTILIDADES
# ============================================================

def get_api_key():
    api_key = os.getenv("CMC_API_KEY")
    if not api_key:
        print("ERROR: No existe CMC_API_KEY.")
        sys.exit(1)
    return api_key


def safe_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def create_snapshot_id(timestamp):
    return timestamp.strftime("%Y%m%d_%H%M%S")


def segmento(rank):
    """Segmentos detallados para 201-500."""
    if rank <= 100:
        return "top100"
    if rank <= 200:
        return "101_200"
    if rank <= 300:
        return "201_300"
    if rank <= 400:
        return "301_400"
    if rank <= 500:
        return "401_500"
    return "outside"


# ============================================================
# MOMENTUM TEMPRANO
# ============================================================

def calcular_trend_score(change_1h, change_24h, change_7d, vol_mcap_ratio):
    """
    Score simple y robusto (0..100 aprox).
    - Favorece subidas sostenidas (7d) + aceleración (24h)
    - Bonus por rotación (vol/mcap) alta
    - Nulls ignorados (no penalizan)
    """
    score = 0.0
    n = 0

    if change_7d is not None:
        # normaliza 7d: +20% = 40 pts, +50% = 100 pts (cap)
        score += max(min(change_7d * 2.0, 100.0), -50.0)
        n += 1
    if change_24h is not None:
        # normaliza 24h: +10% = 50 pts, +20% = 100 pts (cap)
        score += max(min(change_24h * 5.0, 100.0), -50.0)
        n += 1
    if change_1h is not None:
        # pequeño peso, evita ruido
        score += max(min(change_1h * 10.0, 50.0), -50.0)
        n += 1
    if vol_mcap_ratio is not None:
        # rotación: ratio 5% = 25 pts, 20% = 100 pts (cap)
        score += max(min(vol_mcap_ratio * 5.0, 100.0), 0.0)
        n += 1

    if n == 0:
        return None
    return round(score / n, 2)


def calcular_is_accelerating(change_24h, change_7d):
    """
    True si:
      - 7d > 0 (tendencia positiva)
      - 24h > (7d/7)  (acelera vs media diaria)
      - 24h > 0       (mínimo positivo)
    """
    if change_24h is None or change_7d is None:
        return 0
    try:
        if change_7d <= 0 or change_24h <= 0:
            return 0
        media_diaria = change_7d / 7.0
        return 1 if change_24h > media_diaria else 0
    except Exception:
        return 0


# ============================================================
# FETCH CMC
# ============================================================

def fetch_monedas(api_key):
    headers = {
        "Accepts": "application/json",
        "X-CMC_PRO_API_KEY": api_key,
    }
    params = {
        "start": 1,
        "limit": TOP_N,
        "convert": "USD",
        "sort": "market_cap",
        "sort_dir": "desc",
        "cryptocurrency_type": "all",
    }

    print(f"Consultando CoinMarketCap (TOP {TOP_N})...")
    r = requests.get(CMC_API_URL, headers=headers, params=params, timeout=TIMEOUT)
    print(f"HTTP: {r.status_code}")

    if r.status_code != 200:
        print(r.text)
        r.raise_for_status()

    payload = r.json()
    status = payload.get("status", {})

    if status.get("error_code", 0) != 0:
        print("ERROR CMC:", status)
        sys.exit(1)

    data = payload.get("data", [])
    if not data:
        print("ERROR: CMC no devolvió monedas.")
        sys.exit(1)

    print(f"Monedas recibidas: {len(data)}")
    print(f"Credits utilizados: {status.get('credit_count')}")
    return data


# ============================================================
# RANKINGS
# ============================================================

def calculate_rankings(coins):
    """Rankings globales sobre el TOP 500 completo."""
    def change_24h(c):
        q = c.get("quote", {}).get("USD", {})
        return safe_float(q.get("percent_change_24h"))

    def volume(c):
        q = c.get("quote", {}).get("USD", {})
        return safe_float(q.get("volume_24h"))

    losers = sorted(
        coins,
        key=lambda c: (change_24h(c) if change_24h(c) is not None else float("inf")),
    )
    gainers = sorted(
        coins,
        key=lambda c: (change_24h(c) if change_24h(c) is not None else float("-inf")),
        reverse=True,
    )
    volumes = sorted(
        coins,
        key=lambda c: (volume(c) if volume(c) is not None else float("-inf")),
        reverse=True,
    )

    return (
        {c["id"]: p for p, c in enumerate(losers, start=1)},
        {c["id"]: p for p, c in enumerate(gainers, start=1)},
        {c["id"]: p for p, c in enumerate(volumes, start=1)},
    )


def calculate_segment_rankings(coins):
    """Rankings por segmento: 201_300, 301_400, 401_500."""
    resultado = {}
    segmentos = {"201_300": [], "301_400": [], "401_500": []}

    for coin in coins:
        rank = (coin.get("cmc_rank") or 99999)
        seg = segmento(rank)
        if seg in segmentos:
            segmentos[seg].append(coin)

    for seg, lista in segmentos.items():
        if not lista:
            continue

        def ch(c):
            return safe_float(c.get("quote", {}).get("USD", {}).get("percent_change_24h"))

        def vol(c):
            return safe_float(c.get("quote", {}).get("USD", {}).get("volume_24h"))

        gainers = sorted(
            lista,
            key=lambda c: ch(c) if ch(c) is not None else float("-inf"),
            reverse=True,
        )
        volumes = sorted(
            lista,
            key=lambda c: vol(c) if vol(c) is not None else float("-inf"),
            reverse=True,
        )

        resultado[seg] = {
            "gainer": {c["id"]: p for p, c in enumerate(gainers, start=1)},
            "volume": {c["id"]: p for p, c in enumerate(volumes, start=1)},
        }

    return resultado


# ============================================================
# CONSTRUIR REGISTROS
# ============================================================

def build_records(coins, timestamp):
    snapshot_id = create_snapshot_id(timestamp)
    loser_rank, gainer_rank, volume_rank = calculate_rankings(coins)
    segment_rankings = calculate_segment_rankings(coins)

    records = []

    for coin in coins:
        q = coin.get("quote", {}).get("USD", {})
        rank = (coin.get("cmc_rank") or 99999)
        seg = segmento(rank)

        # Solo guardamos 201..500
        if seg not in ("201_300", "301_400", "401_500"):
            continue

        price = safe_float(q.get("price"))
        volume_24h = safe_float(q.get("volume_24h"))
        market_cap = safe_float(q.get("market_cap"))
        change_1h = safe_float(q.get("percent_change_1h"))
        change_24h = safe_float(q.get("percent_change_24h"))
        change_7d = safe_float(q.get("percent_change_7d"))

        if volume_24h is not None and market_cap is not None and market_cap > 0:
            volume_marketcap_ratio = volume_24h / market_cap * 100
            marketcap_volume_ratio = market_cap / volume_24h if volume_24h > 0 else None
        else:
            volume_marketcap_ratio = None
            marketcap_volume_ratio = None

        seg_gainer = None
        seg_volume = None
        if seg in segment_rankings:
            seg_gainer = segment_rankings[seg]["gainer"].get(coin.get("id"))
            seg_volume = segment_rankings[seg]["volume"].get(coin.get("id"))

        trend_score = calcular_trend_score(
            change_1h, change_24h, change_7d, volume_marketcap_ratio
        )
        is_accel = calcular_is_accelerating(change_24h, change_7d)

        records.append({
            "snapshot_id": snapshot_id,
            "timestamp": timestamp.replace(microsecond=0).isoformat(),
            "cmc_id": coin.get("id"),
            "name": coin.get("name"),
            "symbol": coin.get("symbol"),
            "slug": coin.get("slug"),
            "cmc_rank": rank,
            "segment": seg,
            "price": price,
            "percent_change_1h": change_1h,
            "percent_change_24h": change_24h,
            "percent_change_7d": change_7d,
            "percent_change_30d": safe_float(q.get("percent_change_30d")),
            "percent_change_60d": safe_float(q.get("percent_change_60d")),
            "percent_change_90d": safe_float(q.get("percent_change_90d")),
            "volume_24h": volume_24h,
            "volume_change_24h": safe_float(q.get("volume_change_24h")),
            "market_cap": market_cap,
            "market_cap_dominance": safe_float(q.get("market_cap_dominance")),
            "volume_marketcap_ratio": volume_marketcap_ratio,
            "marketcap_volume_ratio": marketcap_volume_ratio,
            "is_top100": 0,
            "is_top200": 0,
            "is_top300": 1 if rank <= 300 else 0,
            "is_top400": 1 if rank <= 400 else 0,
            "is_top500": 1,
            "rank_gainer_500": gainer_rank.get(coin.get("id")),
            "rank_loser_500": loser_rank.get(coin.get("id")),
            "rank_volume_500": volume_rank.get(coin.get("id")),
            "rank_gainer_segment": seg_gainer,
            "rank_volume_segment": seg_volume,
            "trend_score": trend_score,
            "is_accelerating": is_accel,
        })

    return records


# ============================================================
# GUARDAR (append al archivo activo)
# ============================================================

def save_records(records, archivo):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    file_exists = archivo.exists()

    with archivo.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(records)

    print(f"Guardado: {len(records)} registros → {archivo.name}")


# ============================================================
# ROTACIÓN INTELIGENTE (7 días)
# ============================================================

def rotar_archivo_activo(csv_path, tipo):
    if not csv_path.exists():
        return

    print(f"  🔄 Rotando {csv_path.name}...")

    try:
        df = pd.read_csv(csv_path, low_memory=False)
    except Exception as e:
        print(f"  ⚠️ Error leyendo {csv_path.name}: {e}")
        return

    if len(df) == 0:
        return

    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce", format="mixed")
    df = df.dropna(subset=["timestamp"])
    df = df.sort_values("timestamp")

    hoy = datetime.now(timezone.utc).date()
    fecha_corte = hoy - timedelta(days=DIAS_VENTANA - 1)

    df_viejos = df[df["timestamp"].dt.date < fecha_corte]
    df_recientes = df[df["timestamp"].dt.date >= fecha_corte]

    if len(df_viejos) > 0:
        for fecha, grupo in df_viejos.groupby(df_viejos["timestamp"].dt.date):
            archivo_diario = DATA_DIR / f"market_history_{tipo}_{fecha.isoformat()}.csv"
            grupo.to_csv(archivo_diario, index=False)
            print(f"  📁 Día {fecha} extraído → {archivo_diario.name} ({len(grupo):,} filas)")

    df_recientes.to_csv(csv_path, index=False)
    print(f"  ✅ {csv_path.name} conserva {len(df_recientes):,} filas "
          f"(desde {df_recientes['timestamp'].min()} hasta {df_recientes['timestamp'].max()})")


# ============================================================
# MAIN
# ============================================================

def main():
    print("\n" + "=" * 100)
    print("🚨 CMC COLLECTOR — RANGO 201-500 (v1: momentum temprano, 7 días)")
    print("=" * 100)

    api_key = get_api_key()
    timestamp = datetime.now(timezone.utc)
    coins = fetch_monedas(api_key)

    rango201_300 = []
    rango301_400 = []
    rango401_500 = []

    for coin in coins:
        rank = (coin.get("cmc_rank") or 99999)
        if 201 <= rank <= 300:
            rango201_300.append(coin)
        elif 301 <= rank <= 400:
            rango301_400.append(coin)
        elif 401 <= rank <= 500:
            rango401_500.append(coin)

    print()
    print("División TOP 500:")
    print(f"  201-300:   {len(rango201_300)}")
    print(f"  301-400:   {len(rango301_400)}")
    print(f"  401-500:   {len(rango401_500)}")

    records = build_records(coins, timestamp)
    save_records(records, CSV_201_500)

    print("\n📦 Rotación de archivos activos...")
    rotar_archivo_activo(CSV_201_500, "201_500")

    # Resumen rápido de candidatos con momentum temprano
    top_momentum = sorted(
        [r for r in records if r["trend_score"] is not None],
        key=lambda r: r["trend_score"],
        reverse=True,
    )[:10]

    if top_momentum:
        print("\n🔥 TOP 10 momentum temprano (trend_score):")
        for r in top_momentum:
            accel = "⚡" if r["is_accelerating"] else "  "
            print(f"  {accel} #{r['cmc_rank']:>3} {r['symbol']:<8} "
                  f"score={r['trend_score']:>6.2f}  "
                  f"24h={r['percent_change_24h']:+.2f}%  "
                  f"7d={r['percent_change_7d']:+.2f}%")

    print()
    print("=" * 100)
    print("✅ CAPTURA 201-500 FINALIZADA")
    print("=" * 100)
    print(f"Snapshot: {timestamp.isoformat()}")
    print(f"Monedas 201-500 guardadas: {len(records)}")
    print(f"Archivo activo: {CSV_201_500}")


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
