#!/usr/bin/env python3
"""verif_prime.py — Vérifie depuis une connexion en Nouvelle-Calédonie si les titres Prime Video affichés
par le site sont réellement sur Prime Video NC, et s'ils sont inclus dans l'abonnement ou payants.

Netflix et Prime Video choisissent le catalogue d'après l'adresse IP. Depuis la NC, Prime Video sert son
catalogue international (primevideo.com/region/eu), différent du catalogue français que donne TMDB.

Pour chaque titre :
  1. recherche du titre sur primevideo.com (titre français, puis titre original) ;
  2. choix du résultat dont le titre et le type (film / série) correspondent ;
  3. lecture de la fiche : message d'accès du titre principal
       « …tarif de X €/mois après l'essai » / « Inclus avec Prime » -> inclus dans l'abonnement
       « Disponible à l'achat » / « Acheter ou louer »             -> payant (achat / location)
       « S'abonner à … » (chaîne Prime Video Channels)             -> chaîne payante en plus
     pas de résultat correspondant                                 -> absent de Prime Video NC (ou titre différent)

Version d'essai : les résultats vont dans prime_resultats.json (rien n'est envoyé à la base).

Exemples :
  python verif_prime.py                 # les titres Prime Video des listes du site
  python verif_prime.py --limit 5 -v    # petit essai bavard
"""
from __future__ import annotations

import argparse
import html
import json
import random
import re
import sys
import time
import unicodedata
from datetime import date, datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
LISTES = ["catalogue_nc.json", "archive_nc.json", "recents_nc.json", "avenir_nc.json", "incontournables_nc.json"]
SITE = "https://tv.zimb.app/"
BASE = "https://www.primevideo.com/-/fr/region/eu"
SORTIE = ROOT / "prime_resultats.json"
UAS = [  # Chrome uniquement : avec d'autres navigateurs, Prime Video peut servir une page sans les données du titre
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]
STATS = {"pages": 0, "recu": 0}


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", html.unescape(s or "")).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " et ")
    s = re.sub(r"\b(saison|season)\s*\d+\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# ------------------------------------------------------------------ titres du site

def titres_prime(local: bool) -> list[dict]:
    vus: dict[str, dict] = {}
    for nom in LISTES:
        try:
            if local and (ROOT / nom).exists():
                data = json.loads((ROOT / nom).read_text(encoding="utf-8"))
            else:
                data = requests.get(SITE + nom, params={"v": int(time.time())}, timeout=60).json()
        except Exception as exc:
            log(f"  ! liste {nom} illisible : {exc}")
            continue
        for t in data.get("titres", []):
            noms = {p.get("nom") if isinstance(p, dict) else p for p in t.get("plateformes") or []}
            if any(n and n.startswith("Prime Video") or n == "Amazon Prime Video" for n in noms):
                vus.setdefault(t["id"], t)
    return list(vus.values())


# ------------------------------------------------------------------ prime video

def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": random.choice(UAS), "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                      "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.6"})
    return s


def get(s: requests.Session, url: str, **kw) -> requests.Response:
    r = s.get(url, timeout=30, **kw)
    STATS["pages"] += 1
    STATS["recu"] += len(r.content) // 6   # estimation : pages compressées (gzip ~6x)
    if r.status_code in (403, 429, 503):
        raise RuntimeError(f"Prime Video limite les requêtes (HTTP {r.status_code})")
    return r


CARD = re.compile(r'<article[^>]*data-card-title="([^"]*)"[^>]*data-card-entity-type="([^"]*)"[^>]*>(.*?)</article>', re.S)


def rechercher(s: requests.Session, phrase: str) -> list[dict]:
    r = get(s, f"{BASE}/search/ref=atv_nb_sr", params={"phrase": phrase})
    out = []
    for titre, kind, corps in CARD.findall(r.text):
        m = re.search(r'/detail/([A-Za-z0-9]+)', corps)
        if m:
            out.append({"titre": html.unescape(titre), "type": "serie" if "TV" in kind else "film", "id": m.group(1)})
    return out


def choisir(t: dict, cartes: list[dict]) -> dict | None:
    voulus = {norm(t.get("titre")), norm(t.get("titre_original"))} - {""}
    for c in cartes:
        if c["type"] == t["type"] and norm(c["titre"]) in voulus:
            return c
    return None


ACCES = [  # (motif dans le message d'accès, statut)
    (r"€/mois après l'essai|inclus avec prime|included with prime|regarder avec prime|essai gratuit", "inclus"),
    (r"s'abonner à|abonnez-vous à|subscribe to|chaîne|channel", "chaine"),
    (r"achat|acheter|louer|location|rent|buy", "payant"),
    (r"pas disponible|indisponible|not available|unavailable", "absent"),
]


def fiche(s: requests.Session, gid: str) -> dict:
    r = get(s, f"{BASE}/detail/{gid}")
    page = r.text
    if r.status_code == 404:
        return {"statut": "absent", "message": "fiche 404"}
    # Message d'accès du titre principal (pageTitleId), sinon le premier message de la page.
    principal = re.search(r'"pageTitleId":"(amzn1\.dv\.gti\.[^"]+)"', page)
    gti = re.escape(principal.group(1)) if principal else r'amzn1\.dv\.gti\.[^"]+'
    m = re.search(r'"' + gti + r'":\{"messages":\{"entitlementType":"[^"]*","focusMessage":\{"dvMessage":'
                  r'\{"attrs":\{[^}]*\},"string":"([^"]*)"', page)
    message = html.unescape(m.group(1)) if m else ""
    if not principal and not m:
        return {"statut": "indetermine", "message": f"page sans données du titre (HTTP {r.status_code}, {len(page) // 1024} Ko)"}
    prime = re.search(r'"isPrime":(true|false)', page)
    annee = re.search(r'"releaseYear":"?(\d{4})', page)
    statut = None
    for motif, st in ACCES:
        if message and re.search(motif, message, re.I):
            statut = st
            break
    if statut is None and prime:
        statut = "inclus" if prime.group(1) == "true" else "payant"
    return {"statut": statut or "indetermine", "message": message,
            "isPrime": prime.group(1) == "true" if prime else None,
            "annee_prime": int(annee.group(1)) if annee else None}


def verifier(s: requests.Session, t: dict, verbose: bool) -> dict:
    res = {"id": t["id"], "titre": t.get("titre"), "type": t["type"], "date": date.today().isoformat()}
    cartes, choix = [], None
    for phrase in dict.fromkeys([t.get("titre"), t.get("titre_original")]):
        if not phrase:
            continue
        cartes = rechercher(s, phrase)
        choix = choisir(t, cartes)
        if choix:
            break
        time.sleep(random.uniform(1, 2))
    if verbose:
        log(f"    résultats : {[c['titre'] for c in cartes[:5]]}")
    if not choix:
        res.update(statut="non_trouve", message="aucun résultat de même titre et même type",
                   proposes=[c["titre"] for c in cartes[:3]])
        return res
    res.update(prime_id=choix["id"], titre_prime=choix["titre"], lien=f"{BASE}/detail/{choix['id']}")
    time.sleep(random.uniform(1, 2))
    res.update(fiche(s, choix["id"]))
    # Film : l'année doit coller (sinon un homonyme a pu être pris).
    sortie = (t.get("date_sortie") or "")[:4]
    if t["type"] == "film" and sortie.isdigit() and res.get("annee_prime") and abs(res["annee_prime"] - int(sortie)) > 1:
        res["doute"] = f"année Prime {res['annee_prime']} ≠ sortie {sortie}"
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0, help="nombre de titres (défaut : tous)")
    ap.add_argument("--local", action="store_true", help="lire les listes du dossier plutôt que tv.zimb.app")
    ap.add_argument("--pause", type=float, nargs=2, default=[3.0, 6.0], metavar=("MIN", "MAX"))
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    titres = titres_prime(args.local)
    titres.sort(key=lambda t: -(t.get("popularite") or 0))
    if args.limit:
        titres = titres[: args.limit]
    log(f"{len(titres)} titres Prime Video à vérifier depuis la NC")
    s = session()
    resultats = []
    try:
        for i, t in enumerate(titres):
            if i:
                time.sleep(random.uniform(*args.pause))
            log(f"  [{i + 1}/{len(titres)}] {t.get('titre')} ({t['type']}, {(t.get('date_sortie') or '')[:4]})")
            try:
                res = verifier(s, t, args.verbose)
            except RuntimeError as exc:
                log(f"  ! {exc} : arrêt, on garde les résultats obtenus.")
                break
            except requests.RequestException as exc:
                res = {"id": t["id"], "titre": t.get("titre"), "statut": "erreur", "message": str(exc)[:200]}
            resultats.append(res)
            log(f"    -> {res['statut'].upper()}"
                + (f" « {res.get('titre_prime')} »" if res.get("titre_prime") else "")
                + (f" : {res['message']}" if res.get("message") else "")
                + (f"  ⚠ {res['doute']}" if res.get("doute") else ""))
            if (i + 1) % 10 == 0:
                SORTIE.write_text(json.dumps(resultats, ensure_ascii=False, indent=1), encoding="utf-8")
            if i and i % 15 == 0:
                s = session()
    except KeyboardInterrupt:
        log("Interrompu.")
    SORTIE.write_text(json.dumps(resultats, ensure_ascii=False, indent=1), encoding="utf-8")
    bilan: dict[str, int] = {}
    for r in resultats:
        bilan[r["statut"]] = bilan.get(r["statut"], 0) + 1
    log(f"Bilan : {bilan} · {STATS['pages']} pages, ~{STATS['recu'] // 1024} Ko reçus · détail dans {SORTIE.name}")


if __name__ == "__main__":
    main()
