"""Analyze collected D8 vs 103 GPS traces between Zonamerica and 18 y Andes."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

# Reference coordinates (lat, lon)
CHECKPOINTS = {
    "zonamerica": (-34.7897, -56.0764, 400.0),   # Ruta 8 frente a Zonamerica
    "tres_cruces": (-34.8942, -56.1665, 300.0),  # Zona Tres Cruces
    "18_y_andes": (-34.9058, -56.1978, 250.0),   # 18 de Julio y Andes
}

INBOUND_DEST_KEYWORDS = (
    "ADUANA",
    "INDEPENDENCIA",
    "CIUDADELA",
    "CIUDAD VIEJA",
    "CENTRO",
    "PLAZA ESPAÑA",
)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def is_inbound(bus: dict) -> bool:
    dest = str(bus.get("destination", "")).upper()
    return any(kw in dest for kw in INBOUND_DEST_KEYWORDS)


def closest_pass_time(
    points: list[tuple[dt.datetime, float, float]],
    target_lat: float,
    target_lon: float,
    radius_m: float,
    after: dt.datetime | None = None,
) -> dt.datetime | None:
    """Return timestamp of closest approach inside radius_m (optionally after a given time)."""
    best_t: dt.datetime | None = None
    best_d = radius_m
    for ts, lat, lon in points:
        if after and ts <= after:
            continue
        d = haversine_m(lat, lon, target_lat, target_lon)
        if d <= best_d:
            best_d = d
            best_t = ts
    return best_t


def load_records(data_dir: Path, date_filter: str | None) -> list[dict]:
    pattern = f"buses_{date_filter}.jsonl" if date_filter else "buses_*.jsonl"
    files = sorted(data_dir.glob(pattern))
    records: list[dict] = []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="Analiza tiempos D8 vs 103.")
    parser.add_argument("--date", help="Filtrar por fecha YYYY-MM-DD")
    args = parser.parse_args()

    data_dir = Path(__file__).resolve().parent / "data"
    records = load_records(data_dir, args.date)
    if not records:
        print("No hay archivos en data/ todavía.")
        return 0

    trips: dict[tuple[str, str, str, str], dict] = defaultdict(
        lambda: {"points": [], "destination": "", "subline": "", "frecuency": ""}
    )
    destinations_seen: set[tuple[str, str]] = set()

    for rec in records:
        for bus in rec.get("buses", []):
            line = str(bus.get("line", ""))
            dest = str(bus.get("destination", ""))
            destinations_seen.add((line, dest))
            if not is_inbound(bus):
                continue
            coords = (bus.get("location") or {}).get("coordinates") or []
            if len(coords) != 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            ts = dt.datetime.fromisoformat(bus["timestamp"])
            date_str = ts.strftime("%Y-%m-%d")
            key = (
                date_str,
                line,
                str(bus.get("busId", "")),
                str(bus.get("frecuencyId", "")),
            )
            trips[key]["points"].append((ts, lat, lon))
            trips[key]["destination"] = dest
            trips[key]["subline"] = str(bus.get("subline", ""))
            trips[key]["frecuency"] = str(bus.get("frecuency", ""))

    print("Destinos observados en los datos:")
    for line, dest in sorted(destinations_seen):
        tag = "INBOUND" if any(k in dest.upper() for k in INBOUND_DEST_KEYWORDS) else "OUTBOUND"
        print(f"  [{tag}] {line} -> {dest}")

    completed_by_line: dict[str, list[dict]] = defaultdict(list)
    for (date_str, line, bus_id, freq_id), info in sorted(trips.items()):
        pts = sorted(set(info["points"]), key=lambda x: x[0])
        t_za = closest_pass_time(pts, *CHECKPOINTS["zonamerica"])
        if not t_za:
            continue
        t_tc = closest_pass_time(pts, *CHECKPOINTS["tres_cruces"], after=t_za)
        t_andes = closest_pass_time(pts, *CHECKPOINTS["18_y_andes"], after=t_za)
        if not t_andes:
            continue
        total_min = (t_andes - t_za).total_seconds() / 60.0
        tc_to_andes = (t_andes - t_tc).total_seconds() / 60.0 if t_tc else None
        za_to_tc = (t_tc - t_za).total_seconds() / 60.0 if t_tc else None
        completed_by_line[line].append(
            {
                "date": date_str,
                "bus_id": bus_id,
                "frecuency": info["frecuency"],
                "t_za": t_za,
                "t_andes": t_andes,
                "total_min": total_min,
                "za_to_tc": za_to_tc,
                "tc_to_andes": tc_to_andes,
            }
        )

    print("\n--- Viajes completos detectados (Zonamerica -> 18 y Andes) ---")
    if not completed_by_line:
        print("Todavía no hay viajes completos registrados en la ventana.")
        return 0

    for line in sorted(completed_by_line):
        rows = completed_by_line[line]
        totals = [r["total_min"] for r in rows]
        print(f"\nLínea {line} ({len(rows)} viajes):")
        print(
            f"  Promedio: {statistics.mean(totals):.1f} min | "
            f"Mediana: {statistics.median(totals):.1f} min | "
            f"Min: {min(totals):.1f} | Max: {max(totals):.1f}"
        )
        for r in rows:
            tc_info = (
                f" (ZA->3X: {r['za_to_tc']:.1f}m, 3X->Andes: {r['tc_to_andes']:.1f}m)"
                if r["za_to_tc"] is not None
                else ""
            )
            print(
                f"  {r['date']} | sale ZA {r['t_za']:%H:%M} -> Andes {r['t_andes']:%H:%M} "
                f"= {r['total_min']:.1f} min{tc_info}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
