#!/usr/bin/env python3
"""chercher_exclus_nc.py — Cherche des films disponibles sur Netflix NC mais absents de Netflix France.

1. Wikidata : films ayant un identifiant Netflix (P1874) et un identifiant TMDB (P4947), les plus connus
   d'abord (nombre d'articles Wikipédia) ;
2. on retire ceux du catalogue Netflix France relevé par le site (catalogue_complet.json, données TMDB FR) ;
3. on teste les restants sur netflix.com/nc depuis la connexion locale (même détection que verif_nc.py).

À lancer depuis la NC. Résultats dans exclus_nc.json. Rien n'est envoyé à la base.
  python chercher_exclus_nc.py --limit 60
"""
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import requests

import verif_nc as v

ROOT = Path(__file__).resolve().parent
SORTIE = ROOT / "exclus_nc.json"
SPARQL = """SELECT ?item ?itemLabel ?tmdb ?nid ?liens (YEAR(MIN(?d)) AS ?annee) WHERE {
  ?item wdt:P1874 ?nid ; wdt:P4947 ?tmdb ; wikibase:sitelinks ?liens .
  FILTER(?liens >= %d && xsd:integer(?nid) >= %d)
  OPTIONAL { ?item wdt:P577 ?d }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,en". }
} GROUP BY ?item ?itemLabel ?tmdb ?nid ?liens ORDER BY DESC(?liens) LIMIT %d"""


def candidats(min_liens: int, max_wd: int, min_id: int = 0) -> list[dict]:
    r = requests.get(v.WIKIDATA_SPARQL, params={"query": SPARQL % (min_liens, min_id, max_wd), "format": "json"},
                     headers={"User-Agent": v.WIKIDATA_UA, "Accept": "application/sparql-results+json"}, timeout=180)
    r.raise_for_status()
    out = {}
    for b in r.json()["results"]["bindings"]:
        g = lambda k: b.get(k, {}).get("value")
        out.setdefault(g("tmdb"), {"id": f"movie-{g('tmdb')}", "titre": g("itemLabel"), "netflix_id": g("nid"),
                                   "annee": g("annee"), "liens": int(g("liens"))})
    return list(out.values())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=60, help="films testés sur Netflix NC (défaut 60)")
    ap.add_argument("--min-liens", type=int, default=25, help="articles Wikipédia minimum (notoriété, défaut 25)")
    ap.add_argument("--pause", type=float, nargs=2, default=[4.0, 8.0], metavar=("MIN", "MAX"))
    ap.add_argument("--id-min", type=int, default=80000000,
                    help="identifiant Netflix minimum (défaut 80000000 : titres de l'ère streaming ; les anciens "
                         "identifiants 6xxxxxxx sont surtout des titres retirés partout)")
    args = ap.parse_args()

    local = ROOT / "catalogue_complet.json"  # sinon, la version publiée (les données ne sont plus dans le dépôt)
    fr = (json.loads(local.read_text(encoding="utf-8")) if local.exists()
          else requests.get(v.COMPLET_URL, params={"v": int(time.time())}, timeout=120).json())
    nf = fr["plateformes"].index("Netflix")
    netflix_fr = {row[0] for row in fr["titres"] if row[6] >> nf & 1}
    v.log(f"Catalogue Netflix France relevé : {len(netflix_fr)} titres")

    v.log("Wikidata : films avec identifiant Netflix…")
    films = candidats(args.min_liens, 4000, args.id_min)
    deja = json.loads(SORTIE.read_text(encoding="utf-8"))["testes"] if SORTIE.exists() else []
    deja_ids = {f["id"] for f in deja}
    films = [f for f in films if f["id"] not in deja_ids]
    hors_fr = [f for f in films if f["id"] not in netflix_fr]
    v.log(f"Wikidata : {len(films)} films connus avec identifiant Netflix, dont {len(hors_fr)} absents de Netflix France")

    v.controle(False)
    s = v.new_netflix_session()
    trouves, testes = [], []
    try:
        for i, f in enumerate(hors_fr[: args.limit]):
            if i:
                time.sleep(random.uniform(*args.pause))
            try:
                dispo, _ = v.check_netflix(s, f["netflix_id"], False)
            except v.Blocked as exc:
                v.log(f"  ! Netflix limite les requêtes ({exc}) : arrêt.")
                break
            except requests.RequestException as exc:
                v.log(f"  erreur réseau : {exc}")
                continue
            f["dispo_nc"] = dispo
            testes.append(f)
            etat = {True: "DISPONIBLE EN NC", False: "absent", None: "indéterminé"}[dispo]
            v.log(f"  [{i + 1}] {f['titre']} ({f['annee']}) netflix {f['netflix_id']} -> {etat}")
            if dispo:
                trouves.append(f)
            if i and i % 15 == 0:
                s = v.new_netflix_session()
    except KeyboardInterrupt:
        v.log("Interrompu.")
    anciens_trouves = [f for f in deja if f.get("dispo_nc")]
    SORTIE.write_text(json.dumps({"trouves": anciens_trouves + trouves, "testes": deja + testes},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
    v.log(f"Bilan : {len(trouves)} films disponibles sur Netflix NC mais absents de Netflix France, sur {len(testes)} testés.")
    for f in trouves:
        v.log(f"   + {f['titre']} ({f['annee']}) https://www.netflix.com/nc/title/{f['netflix_id']}")


if __name__ == "__main__":
    main()
