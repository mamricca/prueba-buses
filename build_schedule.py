"""Build compact weekday schedule & stop reference for lines D8 and 103."""

from __future__ import annotations

import csv
import io
import json
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

WFS_URL = "https://geoserver.montevideo.gub.uy/geoserver/wfs"
PASADA_ZIP_URL = "https://datos-abiertos.montevideo.gub.uy/uptu_pasada_variante.zip"


def fetch_stops_d8_103() -> dict[str, dict]:
    params = urllib.parse.urlencode(
        {
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": "imm:v_uptu_paradas",
            "srsName": "EPSG:4326",
            "outputFormat": "application/json",
            "CQL_FILTER": "desc_linea IN ('D8','103')",
        }
    )
    req = urllib.request.Request(
        f"{WFS_URL}?{params}",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        geojson = json.loads(resp.read().decode("utf-8"))

    variants: dict[str, dict] = {}
    for feat in geojson.get("features", []):
        props = feat["properties"]
        lon, lat = feat["geometry"]["coordinates"]
        var_id = str(props["cod_variante"])
        if var_id not in variants:
            variants[var_id] = {
                "line": str(props["desc_linea"]),
                "stops": [],
            }
        variants[var_id]["stops"].append(
            {
                "ordinal": int(props["ordinal"]),
                "stop_id": int(props["cod_ubic_parada"]),
                "calle": props.get("calle") or "",
                "esquina": props.get("esquina") or "",
                "lat": round(float(lat), 6),
                "lon": round(float(lon), 6),
            }
        )

    for info in variants.values():
        info["stops"].sort(key=lambda s: s["ordinal"])
    return variants


def fetch_weekday_schedules(variant_ids: set[str]) -> dict[str, dict[str, list[list[int]]]]:
    """Return {variant_id: {frecuencia_str: [[ordinal, stop_id, hmm], ...]}} for tipo_dia=1."""
    req = urllib.request.Request(
        PASADA_ZIP_URL,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw_zip = resp.read()

    schedules: dict[str, dict[str, list[list[int]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        csv_name = zf.namelist()[0]
        with zf.open(csv_name) as raw_csv:
            reader = csv.DictReader(
                io.TextIOWrapper(raw_csv, encoding="utf-8", errors="replace"),
                delimiter=";",
            )
            for row in reader:
                if row.get("tipo_dia") != "1":
                    continue
                var_id = str(row.get("cod_variante", "")).strip()
                if var_id not in variant_ids:
                    continue
                freq = str(row.get("frecuencia", "")).strip()
                schedules[var_id][freq].append(
                    [
                        int(row["ordinal"]),
                        int(row["cod_ubic_parada"]),
                        int(row["hora"]),
                    ]
                )

    for var_freqs in schedules.values():
        for freq_rows in var_freqs.values():
            freq_rows.sort(key=lambda x: x[0])
    return {k: dict(v) for k, v in schedules.items()}


def main() -> int:
    print("Descargando paradas de D8 y 103 desde GeoServer IM...")
    variants = fetch_stops_d8_103()
    print(f"Variantes encontradas: {len(variants)}")

    print("Descargando horarios teóricos (tipo_dia=1, hábiles)...")
    schedules = fetch_weekday_schedules(set(variants.keys()))
    print(f"Variantes con horarios hábiles: {len(schedules)}")

    out_dir = Path(__file__).resolve().parent / "reference"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "stm_d8_103.json"
    out_path.write_text(
        json.dumps(
            {"variants": variants, "schedules": schedules},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    size_kb = out_path.stat().st_size / 1024
    print(f"Guardado {out_path} ({size_kb:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
