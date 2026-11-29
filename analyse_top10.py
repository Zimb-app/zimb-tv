#!/usr/bin/env python3
"""
analyse_top10.py — Compare les Top 10 hebdomadaires officiels de Netflix entre la France et la
Nouvelle-Calédonie (données publiques Netflix « all-weeks-countries.tsv », depuis 2021).

Idée : les goûts calédoniens sont proches des goûts français. Un titre qui reste plusieurs
semaines dans le Top 10 français sans JAMAIS apparaître dans le Top 10 calédonien pendant
cette période est un bon candidat « disponible en France, absent en NC » (et inversement).
Ce n'est pas une preuve : la vérification depuis la NC (verif.html / verif_nc.py) tranche.

Produit analyse_top10.json et un résumé lisible (analyse_top10.md).
"""

from __future__ import annotations

import csv
import io
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import requests

URLS = ["https://www.netflix.com/tudum/top10/data/all-weeks-countries.tsv",
        "https://top10.netflix.com/data/all-weeks-countries.tsv"]
A, B = "FR", "NC"
MIN_SEMAINES = 3          # semaines dans le Top 10 de A pour être candidat
MARGE = 2                 # semaines avant / après pendant lesquelles on cherche le titre dans le Top 10 de B


def download() -> str:
    for url in URLS:
        try:
            r = requests.get(url, timeout=120, headers={"User-Agent": "Mozilla/5.0 (analyse top10 personnelle)"})
            if r.ok and "country_iso2" in r.text[:500]:
                print(f"Téléchargé : {url} ({len(r.content) // 1024} Ko)")
                return r.text
            print(f"  {url} : HTTP {r.status_code}")
        except requests.RequestException as exc:
            print(f"  {url} : {exc}")
    sys.exit("Impossible de télécharger les données Top 10 de Netflix.")


def main() -> None:
    rows = list(csv.DictReader(io.StringIO(download()), delimiter="\t"))
    pays = sorted({r["country_iso2"] for r in rows})
    print(f"{len(rows)} lignes, {len(pays)} pays ; NC présent : {B in pays}")
    if B not in pays:
        sys.exit("La Nouvelle-Calédonie n'est pas dans les données.")

    # (pays, catégorie) -> titre -> semaines ; et semaines disponibles par pays
    weeks: dict[tuple, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    semaines_pays: dict[str, set] = defaultdict(set)
    for r in rows:
        c = r["country_iso2"]
        if c not in (A, B):
            continue
        titre = r["show_title"].strip()
        cat = "films" if r["category"].lower().startswith("film") else "series"
        weeks[(c, cat)][titre].add(r["week"])
        semaines_pays[c].add(r["week"])
    communes = sorted(semaines_pays[A] & semaines_pays[B])
    print(f"Semaines communes {A}/{B} : {len(communes)} ({communes[0]} → {communes[-1]})")

    def voisinage(ws: set) -> set:
        out = set()
        for w in ws:
            d = date.fromisoformat(w)
            out |= {(d + timedelta(weeks=k)).isoformat() for k in range(-MARGE, MARGE + 1)}
        return out

    resultats = {}
    for src, dst in ((A, B), (B, A)):
        cands = []
        for cat in ("films", "series"):
            dst_titles = weeks[(dst, cat)]
            for titre, ws in weeks[(src, cat)].items():
                ws = {w for w in ws if w in semaines_pays[dst]}
                if len(ws) < MIN_SEMAINES:
                    continue
                autour = voisinage(ws)
                vu_ailleurs = dst_titles.get(titre, set())
                if vu_ailleurs & autour:
                    continue                     # le titre a aussi été dans le Top 10 de l'autre pays
                cands.append({"titre": titre, "categorie": cat, "semaines": len(ws),
                              "de": min(ws), "a": max(ws),
                              "jamais_dans_l_autre": not vu_ailleurs,
                              "autres_semaines_ailleurs": sorted(vu_ailleurs)[:5]})
        cands.sort(key=lambda c: (-c["semaines"], c["titre"]))
        resultats[f"{src}_sans_{dst}"] = cands

    out = {"source": URLS[0], "semaines_communes": [communes[0], communes[-1], len(communes)],
           "min_semaines": MIN_SEMAINES, "marge_semaines": MARGE, **resultats}
    Path("analyse_top10.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = [f"# Top 10 Netflix : France vs Nouvelle-Calédonie\n",
          f"Semaines comparées : {len(communes)} ({communes[0]} → {communes[-1]}).",
          f"Candidat = au moins {MIN_SEMAINES} semaines dans le Top 10 d'un pays, jamais dans celui de l'autre "
          f"(± {MARGE} semaines). Indice, pas preuve.\n"]
    for key, titre in ((f"{A}_sans_{B}", "Dans le Top 10 France, jamais dans le Top 10 NC"),
                       (f"{B}_sans_{A}", "Dans le Top 10 NC, jamais dans le Top 10 France")):
        md.append(f"## {titre} ({len(resultats[key])})\n")
        md.append("| Titre | Catégorie | Semaines | Période |\n|---|---|---|---|")
        for c in resultats[key][:40]:
            md.append(f"| {c['titre']} | {c['categorie']} | {c['semaines']} | {c['de']} → {c['a']} |")
        md.append("")
    Path("analyse_top10.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:60]))


if __name__ == "__main__":
    main()
