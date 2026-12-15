#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
CMC COLLECTOR 2 — RANGO 101-500  (v1: 7 días, CSV mínimo + volumen)
Columnas: snapshot_id, timestamp, cmc_id, name, symbol, slug,
          cmc_rank, market_cap, volume_24h
Ordenado por cmc_rank ascendente.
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

START_N = 101
LIMIT_N = 400

# ============================================================
# ARCHIVOS
# ============================================================

DATA_DIR = Path("data") / "cmc"
CSV_101_500 = DATA_DIR / "market_history_101_500.csv"

DIAS_VENTANA = 7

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
    "cmc_rank",
    "market_cap",
    "volume_24h",
    "percent_change_24h",
    "date_added",   # 👈 NUEVO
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
# FETCH CMC
# ============================================================

def fetch_monedas(api_key):
    headers = {
        "Accepts": "application/json",
        "X-CMC_PRO_API_KEY": api_key,
    }
    params = {
        "start": START_N,
        "limit": LIMIT_N,
        "convert": "USD",
        "sort": "market_cap",
        "sort_dir": "desc",
        "cryptocurrency_type": "all",
    }

    print(f"Consultando CoinMarketCap (ranks {START_N}-{START_N + LIMIT_N - 1})...")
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
# CONSTRUIR REGISTROS
# ============================================================

def build_records(coins, timestamp):
    snapshot_id = create_snapshot_id(timestamp)
    records = []

    for coin in coins:
        q = coin.get("quote", {}).get("USD", {})
        rank = (coin.get("cmc_rank") or 99999)
        seg = segmento(rank)

        if seg not in ("101_200", "201_300", "301_400", "401_500"):
            continue

        records.append({
            "snapshot_id": snapshot_id,
            "timestamp": timestamp.replace(microsecond=0).isoformat(),
            "cmc_id": coin.get("id"),
            "name": coin.get("name"),
            "symbol": coin.get("symbol"),
            "slug": coin.get("slug"),
            "cmc_rank": rank,
            "market_cap": safe_float(q.get("market_cap")),
            "volume_24h": safe_float(q.get("volume_24h")),
            "percent_change_24h": safe_float(q.get("percent_change_24h")),
            "date_added": coin.get("date_added"),   # 👈 NUEVO
        })

    records.sort(key=lambda r: r["cmc_rank"])
    return records


# ============================================================
# GUARDAR (append al archivo activo)
# ============================================================

def save_records(records, archivo):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    file_exists = archivo.exists()

    records = sorted(records, key=lambda r: r["cmc_rank"])

    with archivo.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(records)

    print(f"Guardado: {len(records)} registros → {archivo.name} (ordenados por rank)")


# ============================================================
# ROTACIÓN INTELIGENTE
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
    df = df.sort_values(["timestamp", "cmc_rank"])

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
    print("🚨 CMC COLLECTOR — RANGO 101-500 (CSV mínimo + volumen)")
    print("=" * 100)

    api_key = get_api_key()
    timestamp = datetime.now(timezone.utc)
    coins = fetch_monedas(api_key)

    rango101_200 = []
    rango201_300 = []
    rango301_400 = []
    rango401_500 = []

    for coin in coins:
        rank = (coin.get("cmc_rank") or 99999)
        if 101 <= rank <= 200:
            rango101_200.append(coin)
        elif 201 <= rank <= 300:
            rango201_300.append(coin)
        elif 301 <= rank <= 400:
            rango301_400.append(coin)
        elif 401 <= rank <= 500:
            rango401_500.append(coin)

    print()
    print("División:")
    print(f"  101-200:   {len(rango101_200)}")
    print(f"  201-300:   {len(rango201_300)}")
    print(f"  301-400:   {len(rango301_400)}")
    print(f"  401-500:   {len(rango401_500)}")

    records = build_records(coins, timestamp)
    save_records(records, CSV_101_500)

    print("\n📦 Rotación de archivos activos...")
    rotar_archivo_activo(CSV_101_500, "101_500")

    print()
    print("=" * 100)
    print("✅ CAPTURA 101-500 FINALIZADA")
    print("=" * 100)
    print(f"Snapshot: {timestamp.isoformat()}")
    print(f"Monedas 101-500 guardadas: {len(records)}")
    print(f"Archivo activo: {CSV_101_500}")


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
