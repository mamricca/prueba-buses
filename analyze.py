"""Analyze collected D8 vs 103 GPS traces and compare against STM theoretical schedules."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

# Reference coordinates (lat, lon, radius_m)
CHECKPOINTS = {
    "zonamerica": (-34.795247, -56.076045, 350.0),  # Ruta 8 y Ruta 102 (Zonamerica)
    "tres_cruces": (-34.8942, -56.1665, 300.0),     # Zona Tres Cruces
    "18_y_andes": (-34.9058, -56.1978, 250.0),      # 18 de Julio y Andes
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


def hmm_to_minutes(hmm: int) -> int:
    """Convert STM hmm integer (e.g. 1745 or 813) to minutes since midnight."""
    hour = hmm // 100
    minute = hmm % 100
    return hour * 60 + minute


def load_reference(ref_path: Path) -> dict | None:
    if not ref_path.exists():
        return None
    return json.loads(ref_path.read_text(encoding="utf-8"))


def load_records(data_dir: Path, date_filter: str | None) -> list[dict]:
    pattern = f"buses_{date_filter}.jsonl" if date_filter else "buses_*.jsonl"
    files = sorted(data_dir.glob(pattern))
    records: list[dict] = []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    return records


def theoretical_for_trip(
    ref: dict | None,
    variant_id: str,
    freq_id: str,
) -> dict | None:
    """Return theoretical times at checkpoints and stop-by-stop schedule for a trip."""
    if not ref:
        return None
    var_info = ref["variants"].get(variant_id)
    sched_rows = ref["schedules"].get(variant_id, {}).get(freq_id)
    if not var_info or not sched_rows:
        return None

    stop_by_ord = {s["ordinal"]: s for s in var_info["stops"]}
    time_by_ord = {ord_num: hmm_to_minutes(hmm) for ord_num, _, hmm in sched_rows}

    def closest_stop_ord(lat: float, lon: float) -> int | None:
        best_ord = None
        best_d = 500.0
        for s in var_info["stops"]:
            if s["ordinal"] not in time_by_ord:
                continue
            d = haversine_m(s["lat"], s["lon"], lat, lon)
            if d < best_d:
                best_d = d
                best_ord = s["ordinal"]
        return best_ord

    ord_za = closest_stop_ord(*CHECKPOINTS["zonamerica"][:2])
    ord_tc = closest_stop_ord(*CHECKPOINTS["tres_cruces"][:2])
    ord_an = closest_stop_ord(*CHECKPOINTS["18_y_andes"][:2])
    if ord_za is None or ord_an is None or ord_za >= ord_an:
        return None

    t_za = time_by_ord[ord_za]
    t_an = time_by_ord[ord_an]
    t_tc = time_by_ord[ord_tc] if ord_tc is not None and ord_za < ord_tc < ord_an else None

    stops_seq = []
    for ord_num in sorted(time_by_ord):
        if ord_za <= ord_num <= ord_an and ord_num in stop_by_ord:
            s = stop_by_ord[ord_num]
            stops_seq.append(
                {
                    "ordinal": ord_num,
                    "name": f"{s['calle']} y {s['esquina']}".strip(),
                    "lat": s["lat"],
                    "lon": s["lon"],
                    "theo_min": time_by_ord[ord_num],
                }
            )

    return {
        "theo_total": float(t_an - t_za),
        "theo_za_tc": float(t_tc - t_za) if t_tc is not None else None,
        "theo_tc_andes": float(t_an - t_tc) if t_tc is not None else None,
        "stops_seq": stops_seq,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Analiza tiempos D8 vs 103.")
    parser.add_argument("--date", help="Filtrar por fecha YYYY-MM-DD")
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    data_dir = base_dir / "data"
    ref = load_reference(base_dir / "reference" / "stm_d8_103.json")
    records = load_records(data_dir, args.date)
    if not records:
        print("No hay archivos en data/ todavía.")
        return 0

    trips: dict[tuple[str, str, str, str, str], dict] = defaultdict(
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
                str(bus.get("lineVariantId", "")),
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
    segment_delays: dict[str, list[tuple[str, str, float, float]]] = defaultdict(list)

    for (date_str, line, bus_id, var_id, freq_id), info in sorted(trips.items()):
        pts = sorted(set(info["points"]), key=lambda x: x[0])
        t_za = closest_pass_time(pts, *CHECKPOINTS["zonamerica"])
        if not t_za:
            continue
        t_tc = closest_pass_time(pts, *CHECKPOINTS["tres_cruces"], after=t_za)
        t_andes = closest_pass_time(pts, *CHECKPOINTS["18_y_andes"], after=t_za)
        if not t_andes:
            continue

        total_min = (t_andes - t_za).total_seconds() / 60.0
        za_to_tc = (t_tc - t_za).total_seconds() / 60.0 if t_tc else None
        tc_to_andes = (t_andes - t_tc).total_seconds() / 60.0 if t_tc else None

        theo = theoretical_for_trip(ref, var_id, freq_id)
        if theo:
            prev_stop = None
            prev_real_t = None
            cursor_t = t_za - dt.timedelta(minutes=2)
            for stop in theo["stops_seq"]:
                t_pass = closest_pass_time(pts, stop["lat"], stop["lon"], 180.0, after=cursor_t)
                if t_pass is not None:
                    if prev_stop is not None and prev_real_t is not None:
                        real_seg = (t_pass - prev_real_t).total_seconds() / 60.0
                        theo_seg = float(stop["theo_min"] - prev_stop["theo_min"])
                        if theo_seg > 0 and real_seg > 0:
                            segment_delays[line].append(
                                (prev_stop["name"], stop["name"], theo_seg, real_seg)
                            )
                    prev_stop = stop
                    prev_real_t = t_pass
                    cursor_t = t_pass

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
                "theo": theo,
            }
        )

    print("\n--- Viajes completos detectados (Zonamerica -> 18 y Andes) ---")
    if not completed_by_line:
        print("Todavía no hay viajes completos registrados en la ventana.")
        return 0

    for line in sorted(completed_by_line):
        rows = completed_by_line[line]
        totals = [r["total_min"] for r in rows]
        theo_totals = [r["theo"]["theo_total"] for r in rows if r["theo"]]
        theo_summary = (
            f" | Teórico prom: {statistics.mean(theo_totals):.1f} min "
            f"(desvío prom: {statistics.mean(totals) - statistics.mean(theo_totals):+.1f} min)"
            if theo_totals
            else ""
        )
        print(f"\nLínea {line} ({len(rows)} viajes):")
        print(
            f"  Real -> Promedio: {statistics.mean(totals):.1f} min | "
            f"Mediana: {statistics.median(totals):.1f} min | "
            f"Min: {min(totals):.1f} | Max: {max(totals):.1f}{theo_summary}"
        )
        for r in rows:
            theo_str = ""
            if r["theo"]:
                theo_t = r["theo"]["theo_total"]
                adj_arr = r["t_za"] + dt.timedelta(minutes=theo_t)
                diff = r["total_min"] - theo_t
                theo_str = (
                    f" | Teórico: {theo_t:.0f}m (llegaría {adj_arr:%H:%M}, desvío {diff:+.1f}m)"
                )
            tc_info = ""
            if r["za_to_tc"] is not None:
                tc_theo = ""
                if r["theo"] and r["theo"]["theo_za_tc"] is not None:
                    tc_theo = (
                        f" [teór {r['theo']['theo_za_tc']:.0f}m / {r['theo']['theo_tc_andes']:.0f}m]"
                    )
                tc_info = f" (ZA->3X: {r['za_to_tc']:.1f}m, 3X->Andes: {r['tc_to_andes']:.1f}m{tc_theo})"
            print(
                f"  {r['date']} | ZA {r['t_za']:%H:%M} -> Andes {r['t_andes']:%H:%M} "
                f"= {r['total_min']:.1f} min{theo_str}{tc_info}"
            )

        if segment_delays[line]:
            by_seg: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
            for a, b, th, rl in segment_delays[line]:
                by_seg[(a, b)].append((th, rl))
            ranked = sorted(
                by_seg.items(),
                key=lambda item: statistics.mean(x[1] - x[0] for x in item[1]),
                reverse=True,
            )[:5]
            print(f"  Tramos con mayor demora vs horario teórico ({line}):")
            for (a, b), vals in ranked:
                avg_th = statistics.mean(x[0] for x in vals)
                avg_rl = statistics.mean(x[1] for x in vals)
                print(
                    f"    {a} -> {b}: teórico {avg_th:.1f}m vs real {avg_rl:.1f}m "
                    f"({avg_rl - avg_th:+.1f}m, n={len(vals)})"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
