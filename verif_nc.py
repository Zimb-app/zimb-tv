#!/usr/bin/env python3
"""
verif_nc.py — Vérifie depuis une connexion en Nouvelle-Calédonie si les titres
du catalogue sont réellement disponibles sur Netflix NC, et enregistre les
résultats dans la base Supabase du site (table tv_verifications).

À lancer sur une machine LOCALE en NC (PC, Termux sur Android…), car Netflix
détermine le catalogue selon l'adresse IP.

Étapes :
  1. télécharge le catalogue (https://tv.zimb.app/catalogue_nc.json) et les
     vérifications déjà en base ;
  2. pour les titres sans identifiant Netflix, interroge Wikidata
     (propriété P1874 « Netflix ID », via les ID TMDB P4947/P4983) ;
  3. teste https://www.netflix.com/nc/title/<id> (User-Agent de navigateur,
     pauses aléatoires, seuls les premiers Ko de la page sont lus) ;
  4. envoie les résultats à Supabase (aucun git, aucun clone nécessaire).

Variable d'environnement :
  TV_SCRIPT_TOKEN  jeton généré sur https://tv.zimb.app/verif.html (connecté,
                   rubrique « Jeton pour le script »). Il permet uniquement
                   d'écrire dans tv_verifications. Sans lui : --dry-run forcé.

Exemples :
  python verif_nc.py                 # run normal (40 titres max)
  python verif_nc.py --limit 5 -v    # petit run bavard
  python verif_nc.py --dry-run       # teste sans rien enregistrer
"""

from __future__ import annotations

import argparse
import json
import random
import re
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CATALOGUE_URL = os.environ.get("CATALOGUE_URL", "https://tv.zimb.app/catalogue_nc.json")
ARCHIVE_URL = os.environ.get("ARCHIVE_URL", CATALOGUE_URL.rsplit("/", 1)[0] + "/archive_nc.json")
AFFICHE_URL = os.environ.get("AFFICHE_URL", CATALOGUE_URL.rsplit("/", 1)[0] + "/recents_nc.json")
TOUT_URL = os.environ.get("TOUT_URL", CATALOGUE_URL.rsplit("/", 1)[0] + "/incontournables_nc.json")
COMPLET_URL = os.environ.get("COMPLET_URL", CATALOGUE_URL.rsplit("/", 1)[0] + "/catalogue_complet.json")
TOKEN_FILE = ROOT / "token.txt"            # alternative à la variable TV_SCRIPT_TOKEN (fichier ignoré par git)
# Témoin : sur Netflix France mais constaté absent de Netflix NC (29/11/2026). Sert à contrôler la détection.
TEMOIN = {"id": "tv-74974", "tmdb_id": 74974, "type": "serie", "titre": "Les Sisters", "netflix_id": "81616116"}
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://rtygalgkixjttiezdcym.supabase.co")
# Clé publique (lecture seule grâce aux règles RLS) : elle peut figurer dans le code.
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "sb_publishable_BvcBt8lwp1wM5sD5_zn2rQ_R7ngt8-p")
TABLE = "tv_verifications"
FIELDS = ("netflix_id", "verifie_nc", "disponible_nc", "date_verification", "wikidata_tente_le", "erreur_verif")

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
WIKIDATA_UA = "catalogue-nc-verif/1.0 (script personnel; python-requests)"
NETFLIX_URL = "https://www.netflix.com/nc/title/{id}"

BROWSER_UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_6) AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0.0.0 Safari/537.36",
]

# Marqueurs HTML observés sur les pages « titre indisponible » de Netflix.
# Netflix change régulièrement ses pages : ajustez si besoin (option -v).
# Critère établi le 29/11/2026 depuis la NC (sondes sur Les Sisters, Hunger Games, Stranger Things, Squid Game) :
#   - titre inconnu en NC       -> HTTP 404 (page « page-404 ») ;
#   - titre connu, absent en NC -> page titre normale (200) MAIS "isAvailable":false et data-uia="locally-unavailable" ;
#   - titre disponible          -> "isAvailable":true.
# Attention : le texte « Ce titre n'est actuellement pas disponible dans votre pays » figure sur TOUTES les pages
# (traductions embarquées) : ce n'est pas un critère. Les marqueurs sont vers 400-800 Ko de la page.
ABSENT_MARKERS = ('"isavailable":false', 'data-uia="locally-unavailable"', 'data-uia="page-404"')
PRESENT_MARKERS = ('"isavailable":true',)


class Blocked(Exception):
    """Netflix limite ou bloque les requêtes : on arrête le run proprement."""


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------- supabase

def sb_headers() -> dict:
    return {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json", "User-Agent": WIKIDATA_UA}


def is_netflix(t: dict) -> bool:
    plats = t.get("plateformes")
    return plats is None or any(p.get("nom") == "Netflix" for p in plats)


def load_catalogue(path: str | None) -> list[dict]:
    """Ajouts du jour, « à l'affiche » et archive (7 jours), titres présents sur Netflix uniquement."""
    if path:
        titres = json.loads(Path(path).read_text(encoding="utf-8")).get("titres", [])
    else:
        titres = []
        for url in (CATALOGUE_URL, AFFICHE_URL, ARCHIVE_URL, TOUT_URL):
            r = requests.get(url, params={"v": int(time.time())}, timeout=60, headers={"User-Agent": WIKIDATA_UA})
            if r.status_code == 404 and url != CATALOGUE_URL:
                continue
            r.raise_for_status()
            titres += r.json().get("titres", [])
    uniques = {t["id"]: t for t in titres}
    return [t for t in uniques.values() if is_netflix(t)]


def load_complet() -> list[dict]:
    """Tous les titres Netflix du catalogue France relevé, les plus populaires (votes TMDB) d'abord."""
    r = requests.get(COMPLET_URL, params={"v": int(time.time())}, timeout=120, headers={"User-Agent": WIKIDATA_UA})
    r.raise_for_status()
    d = r.json()
    nf = d["plateformes"].index("Netflix")
    out = []
    for row in d["titres"]:
        key, titre, annee, note, votes, _affiche, bits = row[:7]
        if bits >> nf & 1:
            media, tid = key.split("-", 1)
            out.append({"id": key, "tmdb_id": int(tid), "type": "film" if media == "movie" else "serie",
                        "titre": titre, "votes": votes})
    out.sort(key=lambda t: -t["votes"])
    return out


def load_verifications() -> dict[str, dict]:
    out: dict[str, dict] = {}
    offset = 0
    while True:
        r = requests.get(f"{SUPABASE_URL}/rest/v1/{TABLE}", headers=sb_headers(), timeout=60,
                         params={"select": "*", "order": "id", "limit": 1000, "offset": offset})
        r.raise_for_status()
        rows = r.json()
        out.update({row["id"]: row for row in rows})
        if len(rows) < 1000:
            return out
        offset += 1000


def save_supabase(rows: list[dict], token: str) -> int:
    """Envoie les lignes via la fonction tv_script_upsert (vérifie le jeton côté base)."""
    total = 0
    for i in range(0, len(rows), 500):
        chunk = rows[i:i + 500]
        for attempt in range(1, 4):
            try:
                r = requests.post(f"{SUPABASE_URL}/rest/v1/rpc/tv_script_upsert", headers=sb_headers(),
                                  json={"p_token": token, "p_rows": chunk}, timeout=60)
            except requests.RequestException as exc:
                log(f"Supabase : {exc} (essai {attempt}/3)")
                time.sleep(5 * attempt)
                continue
            if r.ok:
                total += int(r.json() or 0)
                break
            if "jeton invalide" in r.text:
                sys.exit("Supabase refuse le jeton : régénérez-le sur tv.zimb.app/verif.html "
                         "et mettez à jour TV_SCRIPT_TOKEN.")
            log(f"Supabase HTTP {r.status_code} : {r.text[:200]} (essai {attempt}/3)")
            time.sleep(5 * attempt)
        else:
            raise RuntimeError("Échec de l'envoi à Supabase après 3 essais")
    return total


# ---------------------------------------------------------------------- wikidata

def wikidata_netflix_ids(titres: list[dict]) -> dict[str, str]:
    """Renvoie {id_catalogue: netflix_id} via Wikidata, par lots de 50."""
    found: dict[str, str] = {}
    props = {"film": "P4947", "serie": "P4983"}
    for kind, prop in props.items():
        ids = [str(t["tmdb_id"]) for t in titres if t["type"] == kind]
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            values = " ".join(f'"{x}"' for x in chunk)
            query = f"""
                SELECT ?tmdb ?netflix WHERE {{
                  VALUES ?tmdb {{ {values} }}
                  ?item wdt:{prop} ?tmdb ; wdt:P1874 ?netflix .
                }}"""
            for attempt in range(3):
                try:
                    r = requests.get(WIKIDATA_SPARQL, params={"query": query, "format": "json"},
                                     headers={"User-Agent": WIKIDATA_UA,
                                              "Accept": "application/sparql-results+json"},
                                     timeout=60)
                    if r.status_code == 429:
                        time.sleep(int(r.headers.get("Retry-After", "10")))
                        continue
                    r.raise_for_status()
                    break
                except requests.RequestException as exc:
                    log(f"Wikidata : {exc} (essai {attempt + 1}/3)")
                    time.sleep(5)
            else:
                continue
            for row in r.json()["results"]["bindings"]:
                key = f"{'movie' if kind == 'film' else 'tv'}-{row['tmdb']['value']}"
                netflix_id = row["netflix"]["value"].strip()
                if netflix_id.isdigit():
                    found.setdefault(key, netflix_id)
            time.sleep(1)
    return found


# ----------------------------------------------------------------------- netflix

def new_netflix_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": random.choice(BROWSER_UAS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.6",
        "DNT": "1",
        "Upgrade-Insecure-Requests": "1",
    })
    return s



# Octets lus au maximum par page (modifiable avec --max-kb) : les marqueurs sont loin dans la page.
MAX_BYTES = 1536 * 1024
STATS = {"pages": 0, "transfere": 0, "lu": 0}


def read_head(r: requests.Response, netflix_id: str) -> tuple[bool | None, int]:
    """Lit la page par morceaux jusqu'à trouver un marqueur de disponibilité (voir plus haut),
    ou jusqu'à MAX_BYTES. Renvoie (True / False / None si indéterminé, octets lus)."""
    tail = ""
    lu = 0
    for chunk in r.iter_content(chunk_size=16384):
        lu += len(chunk)
        window = (tail + chunk.decode("utf-8", errors="ignore")).lower()
        if any(m in window for m in ABSENT_MARKERS):
            return False, lu
        if any(m in window for m in PRESENT_MARKERS):
            return True, lu
        tail = window[-200:]                      # un marqueur peut être à cheval sur deux morceaux
        if lu >= MAX_BYTES:
            break
    return None, lu


def check_netflix(s: requests.Session, netflix_id: str, verbose: bool) -> tuple[bool | None, str]:
    """Renvoie (disponible, url_finale). Lève Blocked en cas de limitation.

    La requête est faite en streaming : seuls les premiers Ko de la page sont
    téléchargés, puis la connexion est fermée."""
    url = NETFLIX_URL.format(id=netflix_id)
    with s.get(url, timeout=30, allow_redirects=True, stream=True) as r:
        final = r.url
        status = r.status_code
        decision, lu = None, 0
        page_titre = f"/title/{netflix_id}" in final
        if status == 200 and page_titre:
            decision, lu = read_head(r, netflix_id)
        try:
            transfere = r.raw.tell() or lu  # octets reçus (compressés) ; 0 avec certaines versions -> octets lus
        except Exception:
            transfere = lu
    STATS["pages"] += 1
    STATS["lu"] += lu
    STATS["transfere"] += transfere

    if verbose:
        log(f"    HTTP {status} -> {final} ({transfere / 1024:.0f} Ko reçus, {lu / 1024:.0f} Ko lus)")
    if status in (403, 429, 503):
        raise Blocked(f"HTTP {status} sur {url}")
    if status == 404:
        return False, final
    if status >= 400:
        raise requests.HTTPError(f"HTTP {status} sur {url}")

    # Redirection vers l'accueil / une autre page : le titre n'existe pas ici.
    if not page_titre:
        return False, final

    # Netflix géolocalise par IP : si l'URL finale pointe un autre pays,
    # le résultat ne concerne pas la NC.
    m = re.search(r"netflix\.com/([a-z]{2}(?:-[a-z]{2})?)/title/", final)
    if m and not m.group(1).startswith("nc"):
        log(f"    ! redirigé vers le pays '{m.group(1)}' : votre IP est-elle bien en NC ?")

    if decision is None:
        log(f"    ? aucun marqueur de disponibilité dans les {MAX_BYTES // 1024} premiers Ko : indéterminé "
            "(le titre restera à vérifier). Essayez --sonde " + netflix_id + " pour voir la page.")
    return decision, final


PAUSE = (3.0, 7.0)


def polite_pause(i: int) -> None:
    if not i:
        return
    pause = random.uniform(*PAUSE)
    if i % 20 == 0:
        pause += random.uniform(15, 30)  # pause plus longue tous les 20 titres
    time.sleep(pause)


SONDE_MOTS = ("og:title", "application/ld+json", "not available", "unavailable", "pas disponible",
              "n'est pas disponible", "isAvailable", "isPlayable", "availability", "title-not-available",
              "page-404", "notavailable", "\"playable\"", "unplayable")


def sonde(ids: list[str]) -> None:
    """Télécharge chaque page titre EN ENTIER (3 Mo max) et indique où apparaissent les mots révélateurs.
    Sert à régler la détection : comparer un titre absent de NC (Les Sisters 81616116) et un titre présent."""
    s = new_netflix_session()
    for nid in ids:
        url = NETFLIX_URL.format(id=nid)
        try:
            r = s.get(url, timeout=60, allow_redirects=True, stream=True)
            body = r.raw.read(3_000_000, decode_content=True)
        except requests.RequestException as exc:
            print(f"\n=== {nid} : erreur réseau {exc}")
            continue
        text = body.decode("utf-8", errors="ignore")
        low = text.lower()
        print(f"\n=== {nid} : HTTP {r.status_code} -> {r.url} ({len(body) // 1024} Ko)")
        print("    redirections :", " -> ".join(f"{h.status_code} {h.url}" for h in r.history) or "aucune")
        m = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
        print("    <title> :", (m.group(1).strip()[:120] if m else "—"))
        for mot in SONDE_MOTS:
            i = low.find(mot.lower())
            if i < 0:
                print(f"    {mot:<22} absent")
            else:
                extrait = re.sub(r"\s+", " ", text[max(0, i - 70): i + 110])
                print(f"    {mot:<22} à {i // 1024} Ko ({low.count(mot.lower())}×) : …{extrait}…")
        time.sleep(3)


# Témoins constatés depuis la NC le 29/11/2026 : (numéro Netflix, titre, disponible en NC ?)
TEMOINS = [("81616116", "Les Sisters", False),                  # inconnu en NC : page 404
           ("70305908", "Hunger Games : La Révolte 1", False),  # fiche servie mais indisponible
           ("80057281", "Stranger Things", True)]


def controle(verbose: bool) -> None:
    """Vérifie la détection sur des titres dont on connaît la réponse. Au moindre écart, arrêt sans rien
    enregistrer (VPN actif, connexion vue hors NC, ou page Netflix qui a changé)."""
    s = new_netflix_session()
    for nid, titre, attendu in TEMOINS:
        dispo, final = check_netflix(s, nid, verbose)
        if dispo is not attendu:
            vu = {True: "disponible", False: "absent", None: "indéterminé"}[dispo]
            sys.exit(f"CONTRÔLE ÉCHOUÉ : « {titre} » (Netflix {nid}) vu {vu}, attendu "
                     f"{'disponible' if attendu else 'absent'}.\n  Page obtenue : {final}\n  Causes possibles : VPN actif, "
                     f"connexion vue hors NC, ou page Netflix modifiée (essayez --sonde {nid}). Rien n'a été enregistré.")
        time.sleep(2)
    log("Contrôle OK : " + ", ".join(f"{t} {'disponible' if a else 'absent'}" for _, t, a in TEMOINS) + " — comme attendu.")


# -------------------------------------------------------------------------- main

def select_titles(titres: list[dict], limit: int, recheck_days: int) -> list[dict]:
    today = date.today()
    cutoff = (today - timedelta(days=recheck_days)).isoformat()
    jamais = [t for t in titres if not t.get("verifie_nc")]
    anciens = [t for t in titres if t.get("verifie_nc") and (t.get("date_verification") or "") < cutoff]
    anciens.sort(key=lambda t: t.get("date_verification") or "")
    return (jamais + anciens)[:limit]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=40, help="titres testés sur Netflix par run (défaut 40)")
    ap.add_argument("--recheck-days", type=int, default=30, help="re-tester après N jours (défaut 30)")
    ap.add_argument("--wikidata-retry-days", type=int, default=7,
                    help="réinterroger Wikidata pour un ID introuvable après N jours (défaut 7)")
    ap.add_argument("--dry-run", "--no-push", action="store_true", help="teste sans rien enregistrer")
    ap.add_argument("--catalogue", help="fichier catalogue local au lieu de " + CATALOGUE_URL)
    ap.add_argument("--max-kb", type=int, default=1536,
                    help="Ko lus au maximum par page Netflix (défaut 1536 : les marqueurs sont vers 400-800 Ko)")
    ap.add_argument("--tout", action="store_true",
                    help="vérifier aussi tout le catalogue Netflix France relevé (~11 000 titres, les plus populaires d'abord)")
    ap.add_argument("--pause", type=float, nargs=2, metavar=("MIN", "MAX"), default=[3.0, 7.0],
                    help="pause aléatoire entre deux titres, en secondes (défaut 3 7)")
    ap.add_argument("--sans-controle", action="store_true", help="ne pas faire le contrôle avec le titre témoin")
    ap.add_argument("--sonde", nargs="+", metavar="ID_NETFLIX",
                    help="diagnostic : télécharge ces pages titre en entier et affiche les mots révélateurs, puis s'arrête")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.sonde:
        sonde(args.sonde)
        return
    global PAUSE
    PAUSE = (max(1.0, args.pause[0]), max(args.pause[0], args.pause[1]))

    token = os.environ.get("TV_SCRIPT_TOKEN", "").strip()
    if not token and TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if not token and not args.dry_run:
        log("TV_SCRIPT_TOKEN absent : mode --dry-run (rien ne sera enregistré).")
        args.dry_run = True

    global MAX_BYTES
    MAX_BYTES = max(8, args.max_kb) * 1024

    if not args.sans_controle:
        controle(args.verbose)

    catalogue = load_catalogue(args.catalogue)
    if args.tout:
        connus = {t["id"] for t in catalogue}
        complet = [t for t in load_complet() if t["id"] not in connus]
        log(f"Mode --tout : {len(complet)} titres Netflix du catalogue complet en plus des listes du site")
        catalogue += complet
    db = load_verifications()
    # État courant = catalogue + ce qui est déjà en base.
    titres = [{**t, **{k: db[t["id"]][k] for k in FIELDS if t["id"] in db}} for t in catalogue]
    by_id = {t["id"]: t for t in titres}
    log(f"Catalogue : {len(titres)} titres, {len(db)} fiches déjà en base")
    today = date.today().isoformat()
    updates: dict[str, dict] = {}

    def record(tid: str, **fields) -> None:
        updates.setdefault(tid, {}).update(fields)
        by_id[tid].update(fields)

    try:
        # 1) Identifiants Netflix manquants -> Wikidata
        retry_cutoff = (date.today() - timedelta(days=args.wikidata_retry_days)).isoformat()
        sans_id = [t for t in titres if not t.get("netflix_id")
                   and (t.get("wikidata_tente_le") or "") < retry_cutoff]
        if args.tout:   # en mode complet : juste de quoi remplir ce passage (~60 % des titres ont un ID Wikidata)
            pas_faits = [t for t in sans_id if not t.get("verifie_nc")]
            sans_id = pas_faits[: max(200, args.limit * 3)]
        if sans_id:
            log(f"Wikidata : recherche de {len(sans_id)} identifiants Netflix…")
            found = wikidata_netflix_ids(sans_id)
            log(f"Wikidata : {len(found)} trouvés")
            for t in sans_id:
                if t["id"] in found:
                    record(t["id"], wikidata_tente_le=today, netflix_id=found[t["id"]])
                else:
                    record(t["id"], wikidata_tente_le=today)

        # 2) Test de disponibilité sur netflix.com/nc
        candidats = [t for t in titres if t.get("netflix_id")]
        a_tester = select_titles(candidats, args.limit, args.recheck_days)
        log(f"Netflix : {len(a_tester)} titres à tester (sur {len(candidats)} avec ID Netflix)")

        s = new_netflix_session()
        try:
            # Cookies initiaux, comme un navigateur (on ne lit que les en-têtes).
            s.get("https://www.netflix.com/nc/", timeout=30, stream=True).close()
        except requests.RequestException:
            pass

        for i, t in enumerate(a_tester):
            polite_pause(i)
            log(f"  [{i + 1}/{len(a_tester)}] {t['titre']} (netflix {t['netflix_id']})")
            try:
                dispo, final = check_netflix(s, t["netflix_id"], args.verbose)
            except Blocked as exc:
                log(f"  ! Netflix limite les requêtes ({exc}) : arrêt du run, on garde les résultats obtenus.")
                break
            except requests.RequestException as exc:
                log(f"    erreur réseau : {exc}")
                record(t["id"], erreur_verif=str(exc)[:200])
                continue
            if dispo is None:
                record(t["id"], erreur_verif="indéterminé : aucun marqueur de disponibilité dans la page")
                log("    -> indéterminé (non enregistré comme vérifié)")
                continue
            record(t["id"], verifie_nc=True, disponible_nc=dispo, date_verification=today, erreur_verif=None)
            log(f"    -> {'DISPONIBLE' if dispo else 'indisponible'} en NC")
            if i and i % 15 == 0:
                s = new_netflix_session()  # change de User-Agent de temps en temps
    except KeyboardInterrupt:
        log("Interrompu : enregistrement des résultats déjà obtenus…")
    finally:
        if STATS["pages"]:
            log(f"Données : {STATS['pages']} pages, {STATS['transfere'] / 1024:.0f} Ko reçus "
                f"(~{STATS['transfere'] / STATS['pages'] / 1024:.0f} Ko par titre)")
        if not updates:
            log("Rien à enregistrer.")
        elif args.dry_run:
            log(f"--dry-run : {len(updates)} fiches auraient été enregistrées.")
            if args.verbose:
                print(json.dumps(updates, ensure_ascii=False, indent=2))
        else:
            rows = []
            for tid in updates:
                t = by_id[tid]
                row = {"id": tid, "tmdb_id": t["tmdb_id"], "type": t["type"], "titre": t.get("titre")}
                row.update({k: t.get(k) for k in FIELDS})
                row["verifie_nc"] = bool(row["verifie_nc"])
                rows.append(row)
            n = save_supabase(rows, token)
            dispo = sum(1 for r in rows if r["disponible_nc"] is True)
            log(f"Supabase : {n} fiches enregistrées ({dispo} disponibles en NC)")


if __name__ == "__main__":
    main()
