"""Recommend D8 vs 103 based on historical travel time, wait time, day type, and weather."""

from __future__ import annotations

import argparse
import datetime as dt
import statistics
from collections import defaultdict
from pathlib import Path

from analyze import (
    CHECKPOINTS,
    DIRECTION_SPEC,
    classify_direction,
    closest_pass_time,
    load_records,
    load_reference,
    theoretical_for_trip,
)
from context import day_category, fetch_hourly_weather, weather_at


def hhmm_to_min(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def circular_diff_min(a: int, b: int) -> int:
    return abs(a - b)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Recomienda D8 o 103 según hora de salida, día y clima."
    )
    parser.add_argument("--hora", default="17:45", help="Hora de salida HH:MM (default 17:45)")
    parser.add_argument(
        "--sentido",
        choices=["vuelta", "ida"],
        default="vuelta",
        help="vuelta (ZA->Andes) o ida (Andes->ZA)",
    )
    parser.add_argument("--ventana", type=int, default=25, help="Minutos +/- alrededor de --hora")
    parser.add_argument(
        "--tipo",
        choices=["habil", "sabado", "domingo", "feriado", "todos"],
        default="habil",
        help="Tipo de día (default: habil)",
    )
    parser.add_argument(
        "--lluvia",
        choices=["todos", "seco", "lluvia"],
        default="todos",
        help="Filtrar por condición climática",
    )
    args = parser.parse_args()

    direction = "inbound" if args.sentido == "vuelta" else "outbound"
    spec = DIRECTION_SPEC[direction]
    target_min = hhmm_to_min(args.hora)

    base_dir = Path(__file__).resolve().parent
    records = load_records(base_dir / "data", None)
    if not records:
        print("No hay datos en data/ todavía.")
        return 0

    ref = load_reference(base_dir / "reference" / "stm_d8_103.json")

    trips: dict[tuple[str, str, str, str, str, str], dict] = defaultdict(
        lambda: {"points": []}
    )
    all_dates: set[str] = set()
    for rec in records:
        for bus in rec.get("buses", []):
            td = classify_direction(bus)
            if td != direction:
                continue
            coords = (bus.get("location") or {}).get("coordinates") or []
            if len(coords) != 2:
                continue
            ts = dt.datetime.fromisoformat(bus["timestamp"])
            d_str = ts.strftime("%Y-%m-%d")
            all_dates.add(d_str)
            k = (
                d_str,
                str(bus.get("line", "")),
                str(bus.get("busId", "")),
                str(bus.get("lineVariantId", "")),
                str(bus.get("frecuencyId", "")),
                td,
            )
            trips[k]["points"].append((ts, float(coords[1]), float(coords[0])))

    weather_cache = fetch_hourly_weather(
        sorted(all_dates), base_dir / "reference" / "weather_montevideo.json"
    )

    matched_by_line: dict[str, list[dict]] = defaultdict(list)
    days_by_line: dict[str, set[str]] = defaultdict(set)

    for (d_str, line, bus_id, var_id, freq_id, _), info in trips.items():
        day_obj = dt.date.fromisoformat(d_str)
        cat = day_category(day_obj)
        if args.tipo != "todos" and cat != args.tipo:
            continue

        pts = sorted(set(info["points"]), key=lambda x: x[0])
        t_start = closest_pass_time(pts, *CHECKPOINTS[spec["start_cp"]])
        if not t_start:
            continue
        start_min = t_start.hour * 60 + t_start.minute
        if circular_diff_min(start_min, target_min) > args.ventana:
            continue

        t_end = closest_pass_time(pts, *CHECKPOINTS[spec["end_cp"]], after=t_start)
        if not t_end:
            continue

        w = weather_at(weather_cache, t_start)
        is_rain = bool(w and w.get("precip_mm", 0.0) > 0.2)
        if args.lluvia == "lluvia" and not is_rain:
            continue
        if args.lluvia == "seco" and is_rain:
            continue

        theo = theoretical_for_trip(ref, var_id, freq_id, spec["start_cp"], spec["end_cp"])
        matched_by_line[line].append(
            {
                "date": d_str,
                "cat": cat,
                "rain": is_rain,
                "t_start": t_start,
                "travel_min": (t_end - t_start).total_seconds() / 60.0,
                "theo_min": theo["theo_total"] if theo else None,
            }
        )
        days_by_line[line].add(d_str)

    print(
        f"Recomendación para {spec['title']} alrededor de las {args.hora} "
        f"(±{args.ventana}m | día: {args.tipo} | clima: {args.lluvia})"
    )
    if not matched_by_line:
        print("Todavía no hay suficientes viajes históricos para esa combinación de filtros.")
        return 0

    window_span = 2.0 * args.ventana
    summary_scores: list[tuple[float, str, float, float]] = []

    for line in sorted(matched_by_line):
        rows = matched_by_line[line]
        travels = [r["travel_min"] for r in rows]
        theos = [r["theo_min"] for r in rows if r["theo_min"] is not None]
        avg_travel = statistics.mean(travels)
        med_travel = statistics.median(travels)

        # Estimate expected wait time = half the average headway in the window
        n_days = max(1, len(days_by_line[line]))
        buses_per_window = len(rows) / n_days
        avg_headway = window_span / buses_per_window
        est_wait = avg_headway / 2.0
        est_total = est_wait + avg_travel
        summary_scores.append((est_total, line, est_wait, avg_travel))

        theo_txt = (
            f" | Teórico: {statistics.mean(theos):.1f}m "
            f"(desvío {avg_travel - statistics.mean(theos):+.1f}m)"
            if theos
            else ""
        )
        print(
            f"\nLínea {line} ({len(rows)} viajes en {n_days} día/s):"
            f"\n  Viaje: {avg_travel:.1f} min prom (mediana {med_travel:.1f}m, "
            f"mín {min(travels):.1f}m, máx {max(travels):.1f}m){theo_txt}"
            f"\n  Frecuencia observada: ~cada {avg_headway:.1f} min "
            f"(espera est. ~{est_wait:.1f} min) -> Puerta a puerta: ~{est_total:.1f} min"
        )

        dry = [r["travel_min"] for r in rows if not r["rain"]]
        wet = [r["travel_min"] for r in rows if r["rain"]]
        if dry and wet:
            print(
                f"  Clima: seco {statistics.mean(dry):.1f}m (n={len(dry)}) vs "
                f"lluvia {statistics.mean(wet):.1f}m (n={len(wet)})"
            )

    if len(summary_scores) >= 2:
        summary_scores.sort()
        best_tot, best_line, best_wait, best_trav = summary_scores[0]
        second_tot, second_line, _, _ = summary_scores[1]
        diff = second_tot - best_tot
        print(
            f"\n=> Conviene tomar el {best_line}: ~{best_tot:.1f} min total "
            f"(~{best_wait:.1f}m espera + {best_trav:.1f}m viaje), "
            f"ahorrás ~{diff:.1f} min frente al {second_line}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
