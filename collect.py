"""Collector for Montevideo STM real-time bus positions (D8 and 103)."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN_URL = (
    "https://mvdapi-auth.montevideo.gub.uy/auth/realms/pci/protocol/openid-connect/token"
)
BUSES_URL = "https://api.montevideo.gub.uy/api/transportepublico/buses"
DEFAULT_LINES = "D8,103"


def load_env(env_path: Path) -> None:
    """Load key=value pairs from .env into os.environ if not already set."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


class MontevideoAPIClient:
    """Minimal OAuth2 client_credentials client for api.montevideo.gub.uy."""

    def __init__(self, client_id: str, client_secret: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._expires_at: float = 0.0

    def _refresh_token(self) -> str:
        body = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            TOKEN_URL,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        self._token = payload["access_token"]
        expires_in = int(payload.get("expires_in", 300))
        self._expires_at = time.time() + max(30, expires_in - 30)
        return self._token

    def get_token(self, force_refresh: bool = False) -> str:
        if force_refresh or not self._token or time.time() >= self._expires_at:
            return self._refresh_token()
        return self._token

    def get_buses(self, lines: str = DEFAULT_LINES) -> list[dict]:
        url = f"{BUSES_URL}?lines={urllib.parse.quote(lines)}"
        for attempt in range(2):
            token = self.get_token(force_refresh=(attempt == 1))
            req = urllib.request.Request(
                url,
                headers={"Authorization": f"Bearer {token}"},
                method="GET",
            )
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and attempt == 0:
                    continue
                raise
        raise RuntimeError("Failed to fetch buses after token refresh")


def parse_hhmm(value: str) -> dt.time:
    hour, minute = value.split(":")
    return dt.time(int(hour), int(minute))


def wait_until(target: dt.datetime) -> None:
    while True:
        remaining = (target - dt.datetime.now()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, 15.0))


def collect_once(
    client: MontevideoAPIClient,
    lines: str,
    data_dir: Path,
) -> tuple[Path, list[dict]]:
    now = dt.datetime.now()
    buses = client.get_buses(lines)
    data_dir.mkdir(parents=True, exist_ok=True)
    out_path = data_dir / f"buses_{now:%Y-%m-%d}.jsonl"
    record = {
        "polled_at": now.isoformat(timespec="seconds"),
        "count": len(buses),
        "buses": buses,
    }
    with out_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return out_path, buses


def summarize_buses(buses: list[dict]) -> str:
    counts: dict[str, int] = {}
    for bus in buses:
        line = str(bus.get("line", "?"))
        counts[line] = counts.get(line, 0) + 1
    parts = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
    return f"{len(buses)} buses ({parts})"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recolecta posiciones en tiempo real de D8 y 103."
    )
    parser.add_argument("--lines", default=DEFAULT_LINES, help="Líneas separadas por coma")
    parser.add_argument("--interval", type=int, default=30, help="Segundos entre consultas")
    parser.add_argument("--start", default="17:45", help="Hora inicio HH:MM")
    parser.add_argument("--end", default="19:30", help="Hora fin HH:MM")
    parser.add_argument("--once", action="store_true", help="Ejecuta una sola consulta y sale")
    parser.add_argument(
        "--now",
        action="store_true",
        help="Ignora hora de inicio y recolecta por --duration minutos",
    )
    parser.add_argument("--duration", type=int, default=105, help="Minutos si se usa --now")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    load_env(base_dir / ".env")
    client_id = os.environ.get("IM_CLIENT_ID")
    client_secret = os.environ.get("IM_CLIENT_SECRET")
    if not client_id or not client_secret:
        print("Error: faltan IM_CLIENT_ID / IM_CLIENT_SECRET en .env", file=sys.stderr)
        return 1

    client = MontevideoAPIClient(client_id, client_secret)
    data_dir = base_dir / "data"

    if args.once:
        out_path, buses = collect_once(client, args.lines, data_dir)
        print(f"[{dt.datetime.now():%H:%M:%S}] {summarize_buses(buses)} -> {out_path.name}")
        return 0

    now = dt.datetime.now()
    if args.now:
        start_dt = now
        end_dt = now + dt.timedelta(minutes=args.duration)
    else:
        start_t = parse_hhmm(args.start)
        end_t = parse_hhmm(args.end)
        start_dt = dt.datetime.combine(now.date(), start_t)
        end_dt = dt.datetime.combine(now.date(), end_t)
        if end_dt <= start_dt:
            print("Error: --end debe ser posterior a --start", file=sys.stderr)
            return 1
        if now > end_dt:
            print(
                f"La ventana {args.start}-{args.end} de hoy ya terminó. "
                "Usá --now para probar ahora o ejecutalo mañana antes de las 17:45."
            )
            return 0
        if now < start_dt:
            print(f"Esperando hasta las {args.start} para iniciar recolección...")
            wait_until(start_dt)

    print(f"Recolectando {args.lines} cada {args.interval}s hasta las {end_dt:%H:%M:%S}...")
    try:
        while dt.datetime.now() <= end_dt:
            loop_start = time.time()
            try:
                out_path, buses = collect_once(client, args.lines, data_dir)
                print(
                    f"[{dt.datetime.now():%H:%M:%S}] {summarize_buses(buses)} -> {out_path.name}",
                    flush=True,
                )
            except Exception as exc:
                print(f"[{dt.datetime.now():%H:%M:%S}] Error en consulta: {exc}", flush=True)

            elapsed = time.time() - loop_start
            sleep_for = max(1.0, args.interval - elapsed)
            if dt.datetime.now() + dt.timedelta(seconds=sleep_for) > end_dt:
                break
            time.sleep(sleep_for)
    except KeyboardInterrupt:
        print("\nRecolección detenida por el usuario.")

    print("Recolección finalizada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
