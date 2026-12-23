"""Download collected JSONL data from Cloudflare Worker/D1 into data/."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from collect import load_env


def http_get_text(url: str, token: str, timeout: int = 60) -> str:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.URLError:
        curl_bin = shutil.which("curl.exe") or shutil.which("curl")
        if not curl_bin:
            raise
        proc = subprocess.run(
            [curl_bin, "-fsS", "-H", f"Authorization: Bearer {token}", url],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return proc.stdout


def main() -> int:
    parser = argparse.ArgumentParser(description="Sincroniza datos desde Cloudflare D1.")
    parser.add_argument("--date", help="Fecha YYYY-MM-DD (por defecto hoy)")
    parser.add_argument("--status", action="store_true", help="Muestra resumen de días disponibles")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    load_env(base_dir / ".env")
    worker_url = (os.environ.get("CF_WORKER_URL") or "").rstrip("/")
    export_token = os.environ.get("CF_EXPORT_TOKEN") or ""
    if not worker_url or not export_token:
        print("Faltan CF_WORKER_URL / CF_EXPORT_TOKEN en .env")
        return 1

    if args.status:
        data = json.loads(http_get_text(f"{worker_url}/status", export_token, timeout=30))
        for row in data.get("days", []):
            print(
                f"{row['poll_date']} | {row['polls']} polls | "
                f"{row['first_poll'][11:]} -> {row['last_poll'][11:]}"
            )
        return 0

    target_date = args.date or f"{dt.datetime.now():%Y-%m-%d}"
    body = http_get_text(f"{worker_url}/export?date={target_date}", export_token, timeout=60)

    if not body.strip():
        print(f"No hay datos en D1 para {target_date}.")
        return 0

    out_dir = base_dir / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"buses_{target_date}.jsonl"
    out_path.write_text(body, encoding="utf-8")
    print(f"Descargados {len(body.splitlines())} polls -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
