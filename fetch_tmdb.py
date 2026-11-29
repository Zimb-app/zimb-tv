#!/usr/bin/env python3
"""
fetch_tmdb.py — Relève chaque jour le catalogue COMPLET des principales plateformes
de streaming via l'API TMDB, et en déduit le manifeste des AJOUTS du jour.

Principe :
  1. pour chaque plateforme (PLATEFORMES) et chaque région (REGIONS : NC, FR), on
     liste tous ses films et séries en abonnement (identifiants seulement) ;
  2. on compare avec l'état de la veille (etat_catalogue.json) :
       - présent aujourd'hui, absent avant  -> AJOUT (même si c'est un vieux titre) ;
       - absent aujourd'hui                -> « manquant » ; retiré après 3 jours
         d'absence (les données TMDB fluctuent : on ne crie pas au départ trop tôt) ;
       - un titre retiré qui revient dans les 30 jours n'est pas un ajout ;
  3. le premier relevé d'une plateforme sert de référence : aucun ajout ce jour-là ;
  4. on ajoute les nouvelles saisons des séries en cours de diffusion ;
  5. chaque ajout reçoit ses détails, toutes ses plateformes, et une étiquette :
       « recent » (film < 1 an, série lancée < 1 an, nouvelle saison < 60 jours)
       ou arrivée d'un titre plus ancien.

Fichiers produits :
  catalogue_nc.json    les ajouts du jour (journée de Nouméa) ;
  archive_nc.json      les ajouts des 7 jours précédents ;
  etat_catalogue.json  le catalogue relevé de chaque plateforme (id -> date d'arrivée) ;
  recents_nc.json      « à l'affiche » : contenus récents disponibles en ce moment
                       (films et séries sortis depuis 60 jours, séries avec un
                       épisode depuis 14 jours), les plus populaires d'abord ;
  avenir_nc.json       « à venir » : nouvelles séries, nouvelles saisons et films
                       annoncés sur les plateformes dans les 60 prochains jours ;
  incontournables_nc.json  « en tout temps » : les 200 titres les mieux classés de tout
                       le catalogue relevé, selon une note pondérée par le nombre de votes ;
  catalogue_complet.json  tout le catalogue relevé, en version compacte (une ligne par
                       titre : id, titre, année, note, votes, affiche, plateformes), pour la
                       recherche « en tout temps » ; chargé par la page seulement à la recherche ;
  deja_vus.json        saisons déjà signalées (pour ne pas les annoncer deux fois).

Les vérifications de disponibilité NC sont dans Supabase, pas dans ces fichiers.

Variables d'environnement :
  TMDB_TOKEN   (obligatoire) jeton TMDB v4 (« eyJ… ») ou clé API v3.
  REGIONS      régions séparées par des virgules (défaut : NC,FR)
  PLATEFORMES  plateformes suivies, séparées par des virgules
  ARCHIVE_DAYS jours d'archive (défaut : 7)
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p"
NETFLIX_PROVIDER_ID = 8
NETFLIX_NETWORK_ID = 213
LANG = "fr-FR"

TOKEN = os.environ.get("TMDB_TOKEN", "").strip()
REGIONS = [r.strip().upper() for r in os.environ.get("REGIONS", "NC,FR").split(",") if r.strip()]
PAGES = int(os.environ.get("PAGES", "2"))
PLATEFORMES = [p.strip() for p in os.environ.get(
    "PLATEFORMES", "Netflix,Prime Video,Disney+,Apple TV+,Canal+,Max,Paramount+,Crunchyroll"
).split(",") if p.strip()]
ARCHIVE_DAYS = int(os.environ.get("ARCHIVE_DAYS", "7"))
SEEN_DAYS = 730
RECENT_DAYS = int(os.environ.get("RECENT_DAYS", "365"))
SAISON_DAYS = int(os.environ.get("SAISON_DAYS", "60"))
EN_COURS_DAYS = 30
TZ = ZoneInfo("Pacific/Noumea")      # « aujourd'hui » = la journée en Nouvelle-Calédonie
CATALOGUE = Path("catalogue_nc.json")
ARCHIVE = Path("archive_nc.json")
SEEN = Path("deja_vus.json")
ETAT = Path("etat_catalogue.json")
AFFICHE = Path("recents_nc.json")
AFFICHE_DAYS = int(os.environ.get("AFFICHE_DAYS", "60"))      # films / séries sortis depuis moins de N jours
AFFICHE_EPISODE_DAYS = 14                                    # séries avec un épisode depuis moins de N jours
AFFICHE_MAX = int(os.environ.get("AFFICHE_MAX", "60"))       # nombre de titres « à l'affiche »
AVENIR = Path("avenir_nc.json")
INCONTOURNABLES = Path("incontournables_nc.json")
COMPLET = Path("catalogue_complet.json")
RESUMES_DIR = Path("resumes")              # résumés du catalogue complet, répartis en RESUMES_SHARDS fichiers
RESUMES_SHARDS = 1024
INCONTOURNABLES_MAX = int(os.environ.get("INCONTOURNABLES_MAX", "200"))
VOTES_MIN = {"movie": 1000, "tv": 300}     # votes TMDB minimum pour entrer dans le classement
VOTES_POIDS = {"movie": 3000, "tv": 800}   # « m » de la note pondérée : en dessous, la note est tirée vers la moyenne
AVENIR_DAYS = int(os.environ.get("AVENIR_DAYS", "60"))       # sorties annoncées dans les N prochains jours
AVENIR_MAX = 80
# Chaînes TMDB (« networks ») des plateformes : origine des séries, connue même avant leur sortie.
NETWORKS = {"Netflix": [213], "Prime Video": [1024], "Disney+": [2739], "Apple TV+": [2552], "Max": [3186],
            "Paramount+": [4330], "Canal+": [285], "Crunchyroll": [1112]}
ABSENCE_DAYS = 3          # absences consécutives avant de considérer un titre comme retiré
RETOUR_DAYS = 30          # un titre retiré qui revient avant ce délai n'est pas un ajout
WORKERS = 8               # requêtes TMDB en parallèle
# Anciens champs de vérification (désormais dans Supabase) : retirés des fichiers.
OBSOLETE = ("netflix_id", "verifie_nc", "disponible_nc", "date_verification", "erreur_verif",
            "wikidata_tente_le", "url_netflix")

session = requests.Session()
if TOKEN.startswith("eyJ"):
    session.headers["Authorization"] = f"Bearer {TOKEN}"
    AUTH_PARAMS: dict = {}
else:
    AUTH_PARAMS = {"api_key": TOKEN}
session.headers["Accept"] = "application/json"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def tmdb(path: str, **params) -> dict:
    """Appel GET à TMDB avec gestion du rate-limit (429) et des erreurs réseau."""
    url = f"{API}{path}"
    params = {**AUTH_PARAMS, **params}
    for attempt in range(5):
        try:
            r = session.get(url, params=params, timeout=20)
        except requests.RequestException as exc:
            print(f"  ! réseau ({exc}), nouvel essai…", file=sys.stderr)
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "2")) + 1)
            continue
        if r.status_code == 401:
            sys.exit("Erreur 401 : TMDB_TOKEN invalide ou absent.")
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Échec répété sur {path}")


def genre_map(media: str) -> dict[int, str]:
    data = tmdb(f"/genre/{media}/list", language=LANG)
    fr = {"News": "Actualités", "Reality": "Téléréalité", "Soap": "Feuilleton", "Talk": "Talk-show", "Kids": "Enfants"}
    out = {g["id"]: fr.get(g["name"], g["name"]) for g in data.get("genres", [])}
    # Liste de genres unique films + séries (les genres composés des séries sont éclatés).
    for gid, name in out.items():
        if media == "movie" or gid not in TV_ALIAS:
            GENRE_NAMES.setdefault(gid, name)
    return out


# Genres composés des séries TMDB -> genres des films (une seule liste pour filtrer partout)
TV_ALIAS = {10759: [28, 12],    # Action & Adventure -> Action, Aventure
            10765: [878, 14],   # Science-Fiction & Fantastique -> Science-Fiction, Fantastique
            10768: [10752],     # Guerre & Politique -> Guerre
            10762: [10751]}     # Kids -> Familial
GENRE_NAMES: dict[int, str] = {}

# Thèmes : regroupements de mots-clés TMDB (en anglais sur TMDB), plus précis que les genres.
# Les id des mots-clés sont retrouvés à chaque relevé (/search/keyword) ; ceux introuvables sont signalés.
THEMES = [
    ("Enquêtes policières", ["police procedural", "detective", "police investigation", "murder investigation",
                             "police detective", "criminal investigation", "investigation", "homicide detective"]),
    ("Polar & gangsters", ["gangster", "mafia", "organized crime", "drug cartel", "crime boss", "mobster"]),
    ("Casse & braquage", ["heist", "bank robbery", "robbery"]),
    ("Faits divers & true crime", ["true crime", "serial killer", "murder"]),
    ("Juridique & procès", ["lawyer", "courtroom", "legal drama", "trial", "attorney"]),
    ("Médical & hôpital", ["hospital", "medical drama", "doctor", "surgeon"]),
    ("Espionnage", ["spy", "espionage", "secret agent", "cia", "mi6"]),
    ("Super-héros", ["superhero", "superhero team", "marvel cinematic universe (mcu)", "dc extended universe (dceu)"]),
    ("Adapté d'une BD ou d'un manga", ["based on comic", "based on manga", "based on graphic novel"]),
    ("Inspiré d'une histoire vraie", ["based on true story", "biography", "historical figure"]),
    ("Adapté d'un livre", ["based on novel or book", "based on young adult novel"]),
    ("Thriller psychologique", ["psychological thriller", "mind game", "paranoia"]),
    ("Surnaturel & fantômes", ["supernatural", "ghost", "haunted house", "possession", "demon"]),
    ("Vampires & loups-garous", ["vampire", "werewolf"]),
    ("Zombies", ["zombie", "zombie apocalypse"]),
    ("Post-apocalyptique & dystopie", ["post-apocalyptic future", "dystopia", "apocalypse"]),
    ("Voyage dans le temps", ["time travel", "time loop"]),
    ("Espace", ["space", "outer space", "space travel", "astronaut"]),
    ("Intelligence artificielle & robots", ["artificial intelligence (a.i.)", "robot", "android", "cyborg"]),
    ("Fantasy médiévale & dragons", ["sword and sorcery", "dragon", "magic", "high fantasy", "medieval"]),
    ("Seconde Guerre mondiale", ["world war ii", "nazi", "holocaust"]),
    ("Survie", ["survival", "survival horror", "stranded"]),
    ("Catastrophe", ["natural disaster", "disaster", "earthquake", "tsunami"]),
    ("Arts martiaux", ["martial arts", "kung fu", "samurai"]),
    ("Sport", ["sports", "football (soccer)", "boxing", "basketball", "sports documentary"]),
    ("Comédie romantique", ["romantic comedy"]),
    ("Ados & lycée", ["coming of age", "high school", "teenager", "teen drama"]),
    ("Famille & dessins animés", ["family", "cartoon", "kids"]),
    ("Noël", ["christmas", "holiday"]),
    ("Stand-up & humour", ["stand-up comedy", "sketch comedy"]),
    ("Cuisine", ["cooking", "cooking competition", "chef"]),
    ("Nature & animaux", ["nature", "wildlife", "animal", "nature documentary"]),
    ("Musique & comédies musicales", ["musical", "music", "concert", "rock band"]),
    ("Téléréalité & jeux", ["reality tv", "competition", "dating show", "game show"]),
    ("Mini-séries", ["miniseries"]),
    ("Anime", ["anime"]),
]
# Langue d'origine (déjà dans les données TMDB, sans requête supplémentaire)
LANG_THEMES = [("Productions françaises", ["fr"]), ("Séries et films coréens", ["ko"]), ("Japonais", ["ja"]),
               ("Hispanique", ["es"]), ("Indien (Bollywood…)", ["hi", "ta", "te", "ml", "kn", "bn", "mr"]),
               ("Britannique & anglophone", ["en"]), ("Allemand & nordique", ["de", "sv", "da", "no", "fi", "is"]),
               ("Italien", ["it"]), ("Turc", ["tr"]), ("Chinois", ["zh", "cn"]), ("Thaï", ["th"])]
THEME_BASE, LANG_BASE = 1000, 2000         # codes des thèmes dans la liste unique des genres
THEME_PAGES = int(os.environ.get("THEME_PAGES", "25"))   # pages relevées par thème, plateforme et type (20 titres/page)
THEME_MAP: dict[str, set[int]] = {}        # id du titre -> codes de thèmes (mots-clés)
LANG_CODE = {lang: LANG_BASE + i for i, (_, langs) in enumerate(LANG_THEMES) for lang in langs}


def init_theme_names() -> None:
    for i, (name, _) in enumerate(THEMES):
        GENRE_NAMES[THEME_BASE + i] = name
    for i, (name, _) in enumerate(LANG_THEMES):
        GENRE_NAMES[LANG_BASE + i] = name


def theme_codes(key: str, lang: str | None) -> list[int]:
    codes = sorted(THEME_MAP.get(key, ()))
    if lang in LANG_CODE:
        codes.append(LANG_CODE[lang])
    return codes


def resolve_keywords(words: list[str]) -> list[int]:
    ids = []
    for w in words:
        res = tmdb("/search/keyword", query=w).get("results", [])
        exact = [r["id"] for r in res if r.get("name", "").lower() == w.lower()]
        if exact:
            ids.extend(exact)
        else:
            print(f"    mot-clé TMDB introuvable : « {w} »")
    return ids


def collect_themes() -> None:
    """Pour chaque thème, relève les titres des plateformes suivies portant ses mots-clés."""
    jobs = []
    for i, (name, words) in enumerate(THEMES):
        ids = resolve_keywords(words)
        if not ids:
            print(f"  ! thème « {name} » : aucun mot-clé trouvé, ignoré")
            continue
        for region in REGIONS:
            for plateforme, pids in platform_ids(region).items():
                for media in ("movie", "tv"):
                    jobs.append((THEME_BASE + i, media, {"with_keywords": "|".join(map(str, ids)),
                                 "with_watch_providers": "|".join(map(str, pids)), "watch_region": region,
                                 "with_watch_monetization_types": "flatrate", "sort_by": "popularity.desc",
                                 "language": LANG}))

    def run(job):
        code, media, f = job
        first = tmdb(f"/discover/{media}", page=1, **f)
        pages = [first] + [tmdb(f"/discover/{media}", page=n, **f) for n in range(2, min(first.get("total_pages", 1), THEME_PAGES) + 1)]
        return code, media, [r["id"] for d in pages for r in d.get("results", [])]

    for code, media, ids in _pool.map(run, jobs):
        for tid in ids:
            THEME_MAP.setdefault(f"{media}-{tid}", set()).add(code)
    counts = {}
    for codes in THEME_MAP.values():
        for c in codes:
            counts[c] = counts.get(c, 0) + 1
    print("  Thèmes : " + ", ".join(f"{GENRE_NAMES[c]} {n}" for c, n in sorted(counts.items(), key=lambda kv: -kv[1])))


def add_themes(entry: dict) -> None:
    """Ajoute les thèmes (mots-clés et langue d'origine) aux genres d'une fiche."""
    names = [GENRE_NAMES[c] for c in theme_codes(entry["id"], entry.get("langue_originale")) if c in GENRE_NAMES]
    entry["genres"] = list(dict.fromkeys([g for g in entry.get("genres", []) if g in GENRE_NAMES.values()] + names))


def unify_genres(ids: list[int], media: str) -> list[int]:
    out: list[int] = []
    for g in ids or []:
        for u in (TV_ALIAS.get(g, [g]) if media == "tv" else [g]):
            if u not in out:
                out.append(u)
    return out


def discover(media: str, label: str, **filters) -> list[tuple[dict, str]]:
    """Parcourt PAGES pages d'un /discover et renvoie (résultat, source)."""
    out = []
    for page in range(1, PAGES + 1):
        data = tmdb(f"/discover/{media}", language=LANG, page=page, **filters)
        results = data.get("results", [])
        out.extend((r, label) for r in results)
        if page >= data.get("total_pages", 0):
            break
    print(f"  {media:5} {label:18} {len(out):4} résultats")
    return out


def list_catalog(media: str, pids: list[int], region: str) -> dict[str, dict]:
    """Tous les titres d'une plateforme pour un type et une région : {"movie-123": raw}.
    Trié par titre (ordre stable entre les pages). TMDB plafonne à 500 pages (10 000
    résultats) : au-delà, on découpe par périodes de sortie."""
    date_field = "primary_release_date" if media == "movie" else "first_air_date"
    base = {
        "with_watch_providers": "|".join(map(str, pids)),
        "watch_region": region,
        "with_watch_monetization_types": "flatrate",
        "sort_by": "original_title.asc" if media == "movie" else "original_name.asc",
        "include_adult": "false",
        "language": LANG,
    }
    out: dict[str, dict] = {}

    def pages(filters: dict, lo: str | None, hi: str | None) -> None:
        f = dict(filters)
        if lo: f[f"{date_field}.gte"] = lo
        if hi: f[f"{date_field}.lte"] = hi
        first = tmdb(f"/discover/{media}", page=1, **f)
        total = first.get("total_results", 0)
        if total > 10000 and lo and hi and lo < hi:
            d_lo, d_hi = date.fromisoformat(lo), date.fromisoformat(hi)
            mid = d_lo + (d_hi - d_lo) / 2
            pages(filters, lo, mid.isoformat())
            pages(filters, (mid + timedelta(days=1)).isoformat(), hi)
            return
        if total > 10000 and not lo:       # premier appel sans période : on découpe
            pages(filters, "1900-01-01", date.today().isoformat())
            return
        results = [first] + list(_pool.map(lambda n: tmdb(f"/discover/{media}", page=n, **f),
                                           range(2, min(first.get("total_pages", 1), 500) + 1)))
        for data in results:
            for raw in data.get("results", []):
                out[f"{media}-{raw['id']}"] = raw

    pages(base, None, None)
    return out


_pool = ThreadPoolExecutor(max_workers=WORKERS)


def image(path: str | None, size: str) -> str | None:
    return f"{IMG}/{size}{path}" if path else None


def build_entry(raw: dict, media: str, genres: dict[int, str]) -> dict:
    is_movie = media == "movie"
    return {
        "id": f"{media}-{raw['id']}",
        "tmdb_id": raw["id"],
        "type": "film" if is_movie else "serie",
        "titre": raw.get("title") if is_movie else raw.get("name"),
        "titre_original": raw.get("original_title") if is_movie else raw.get("original_name"),
        "langue_originale": raw.get("original_language"),
        "resume": (raw.get("overview") or "").strip(),
        "affiche": image(raw.get("poster_path"), "w342"),
        "fond": image(raw.get("backdrop_path"), "w780"),
        "date_sortie": (raw.get("release_date") if is_movie else raw.get("first_air_date")) or None,
        "note_tmdb": round(raw.get("vote_average") or 0, 1),
        "votes_tmdb": raw.get("vote_count") or 0,
        "popularite": round(raw.get("popularity") or 0, 1),
        "genres": [GENRE_NAMES[g] for g in unify_genres(raw.get("genre_ids", []), media) if g in GENRE_NAMES],
        "lien_tmdb": f"https://www.themoviedb.org/{media}/{raw['id']}",
    }


def french_fallback(entry: dict) -> None:
    """Si TMDB n'a pas de résumé français, on prend le résumé anglais."""
    media = "movie" if entry["type"] == "film" else "tv"
    data = tmdb(f"/{media}/{entry['tmdb_id']}", language="en-US")
    entry["resume"] = (data.get("overview") or "").strip()
    entry["resume_langue"] = "en" if entry["resume"] else None


def canon_platform(name: str) -> str | None:
    """Nom canonique d'une plateforme TMDB (regroupe « Netflix basic with Ads »,
    « Amazon Prime Video with Ads »…). None pour les « channels » revendus par
    Amazon/Apple, qui feraient doublon."""
    n = name.lower().strip()
    if "channel" in n:
        return None
    rules = (("netflix", "Netflix"), ("amazon prime video", "Prime Video"), ("prime video", "Prime Video"),
             ("disney", "Disney+"), ("apple tv", "Apple TV+"), ("canal+", "Canal+"), ("canal plus", "Canal+"),
             ("hbo max", "Max"), ("paramount", "Paramount+"), ("crunchyroll", "Crunchyroll"), ("binge", "Binge"))
    for key, value in rules:
        if key in n:
            return value
    if n == "max" or n.startswith("max "):
        return "Max"
    if n == "stan" or n.startswith("stan "):
        return "Stan"
    return name.strip()


# Boutiques de location / achat : jamais des plateformes d'abonnement (le filtre « flatrate »
# de TMDB ne suffit pas à les écarter quand elles sont mêlées à d'autres plateformes).
STORE_IDS = {2, 3, 7, 10, 35, 68, 192, 1774}   # Apple TV (boutique), Google Play, Vudu, Amazon Video, Rakuten, Microsoft, YouTube…
_platform_cache: dict[str, dict[str, list[int]]] = {}


def platform_ids(region: str) -> dict[str, list[int]]:
    """{plateforme suivie: [id TMDB…]} pour une région (les id varient selon les pays)."""
    if region in _platform_cache:
        return _platform_cache[region]
    out: dict[str, set[int]] = {}
    names: dict[int, str] = {}
    for media in ("movie", "tv"):
        for p in tmdb(f"/watch/providers/{media}", watch_region=region, language=LANG).get("results", []):
            if p["provider_id"] in STORE_IDS:
                continue
            name = canon_platform(p.get("provider_name", ""))
            if name in PLATEFORMES:
                out.setdefault(name, set()).add(p["provider_id"])
                names[p["provider_id"]] = p.get("provider_name", "")
    for k, v in sorted(out.items()):
        print(f"  {region} {k:<12} <- " + ", ".join(f"{names[i]} ({i})" for i in sorted(v)))
    _platform_cache[region] = {k: sorted(v) for k, v in out.items()}
    return _platform_cache[region]


def title_details(entry: dict) -> dict:
    """Détails TMDB + plateformes en un seul appel."""
    media = "movie" if entry["type"] == "film" else "tv"
    return tmdb(f"/{media}/{entry['tmdb_id']}", language=LANG, append_to_response="watch/providers")


def apply_details(entry: dict, data: dict) -> None:
    """Plateformes, lien « où regarder » et récence d'un titre, à partir de title_details()."""
    prov = (data.get("watch/providers") or {}).get("results", {})
    found: dict[str, dict] = {}
    for region in REGIONS:
        for p in (prov.get(region) or {}).get("flatrate", []):
            name = canon_platform(p.get("provider_name", ""))
            if not name:
                continue
            item = found.setdefault(name, {"nom": name, "regions": [], "logo": image(p.get("logo_path"), "w92")})
            if region not in item["regions"]:
                item["regions"].append(region)
    # Plateformes par lesquelles le titre a été trouvé, même si TMDB ne les liste pas (encore) ici.
    for name in entry.get("trouve_via", []):
        found.setdefault(name, {"nom": name, "regions": [], "logo": None})
    order = {name: i for i, name in enumerate(PLATEFORMES)}
    entry["plateformes"] = sorted(found.values(), key=lambda x: (order.get(x["nom"], 99), x["nom"]))
    entry["lien_plateformes"] = next(((prov.get(r) or {}).get("link") for r in ("NC", "FR") if (prov.get(r) or {}).get("link")), None)
    if not entry.get("resume") and (data.get("overview") or "").strip():
        entry["resume"] = data["overview"].strip()
    if entry["type"] == "film":
        entry["recence"] = {"motif": "film", "date": data.get("release_date") or entry.get("date_sortie")}
    else:
        last = data.get("last_episode_to_air") or {}
        nxt = data.get("next_episode_to_air") or {}
        entry["recence"] = {
            "motif": "serie", "date": data.get("first_air_date") or entry.get("date_sortie"),
            "saison": last.get("season_number"), "episode": last.get("episode_number"),
            "dernier_episode": last.get("air_date"), "nb_saisons": data.get("number_of_seasons"),
            # chaque saison (hors épisodes spéciaux, saison 0) : numéro, date du premier épisode, nombre d'épisodes
            "saisons": [{"numero": x["season_number"], "date": x.get("air_date"), "episodes": x.get("episode_count")}
                        for x in data.get("seasons") or [] if (x.get("season_number") or 0) >= 1],
            # prochain épisode annoncé (date, saison, épisode), ou None
            "prochain": ({"date": nxt.get("air_date"), "saison": nxt.get("season_number"), "episode": nxt.get("episode_number")}
                         if nxt.get("air_date") else None),
        }


def est_recent(entry: dict, today_d: date) -> bool:
    """Vrai pour un contenu récent (voir l'en-tête du fichier). Met à jour le motif."""
    rec = entry.get("recence") or {}
    lim = (today_d - timedelta(days=RECENT_DAYS)).isoformat()
    if entry["type"] == "film":
        return (rec.get("date") or entry.get("date_sortie") or "") >= lim
    if (rec.get("date") or entry.get("date_sortie") or "") >= lim:
        rec["motif"] = "serie"
        return True
    if (rec.get("dernier_episode") or "") >= (today_d - timedelta(days=SAISON_DAYS)).isoformat() and (rec.get("saison") or 0) >= 1:
        rec["motif"] = "saison"
        return True
    return False


def read_json(path: Path, default):
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    return default


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(path)


def main() -> None:
    if not TOKEN:
        sys.exit("TMDB_TOKEN n'est pas défini (variable d'environnement ou secret GitHub).")

    today_d = datetime.now(TZ).date()
    today = today_d.isoformat()
    archive_from = (today_d - timedelta(days=ARCHIVE_DAYS)).isoformat()
    t0 = time.time()

    existing = {t["id"]: t for f in (CATALOGUE, ARCHIVE) for t in read_json(f, {}).get("titres", [])}
    seen_file = read_json(SEEN, {})
    seen: dict[str, str] = seen_file.get("titres", seen_file) if isinstance(seen_file, dict) else {}
    etat = read_json(ETAT, {"plateformes": {}})
    genres = {"movie": genre_map("movie"), "tv": genre_map("tv")}

    # 1) Catalogue complet de chaque plateforme (toutes régions suivies confondues)
    catalogues: dict[str, dict[str, dict]] = {}
    for region in REGIONS:
        ids = platform_ids(region)
        if not ids:
            print(f"  {region} : aucune plateforme connue de TMDB")
        for plateforme, pids in ids.items():
            cat = catalogues.setdefault(plateforme, {})
            for media in ("movie", "tv"):
                found = list_catalog(media, pids, region)
                print(f"  {region} {plateforme:<14} {media:5} {len(found):6} titres")
                cat.update(found)

    # 1 bis) Thèmes (mots-clés TMDB) sur les plateformes suivies
    init_theme_names()
    collect_themes()

    # 2) Comparaison avec la veille -> ajouts, absences, retraits
    ajouts: dict[str, dict] = {}          # id -> {"raw":…, "media":…, "plateformes": set()}
    bilan = []
    for plateforme, cat in catalogues.items():
        st = etat["plateformes"].get(plateforme)
        if not cat:
            print(f"  ! {plateforme} : catalogue vide aujourd'hui, ignoré (incident TMDB ?)")
            continue
        if st is None:                     # premier relevé : référence, pas d'ajout
            etat["plateformes"][plateforme] = {"present": {k: today for k in sorted(cat)}, "manquant": {}, "retire": {},
                                               "reference": today}
            bilan.append(f"{plateforme} : référence ({len(cat)} titres)")
            continue
        present, manquant, retire = st["present"], st.setdefault("manquant", {}), st.setdefault("retire", {})
        n_add = n_out = 0
        for key, raw in cat.items():
            if key in present:
                manquant.pop(key, None)
                continue
            back = retire.pop(key, None)
            present[key] = today
            if back and back >= (today_d - timedelta(days=RETOUR_DAYS)).isoformat():
                continue                   # simple retour après une fluctuation
            media = "movie" if key.startswith("movie-") else "tv"
            a = ajouts.setdefault(key, {"raw": raw, "media": media, "plateformes": set()})
            a["plateformes"].add(plateforme)
            n_add += 1
        for key in [k for k in present if k not in cat]:
            first_missing = manquant.setdefault(key, today)
            if first_missing <= (today_d - timedelta(days=ABSENCE_DAYS - 1)).isoformat():
                present.pop(key); manquant.pop(key); retire[key] = today
                n_out += 1
        retire_from = (today_d - timedelta(days=RETOUR_DAYS)).isoformat()
        st["retire"] = {k: v for k, v in sorted(retire.items()) if v >= retire_from}
        st["present"] = dict(sorted(present.items()))
        st["manquant"] = dict(sorted(manquant.items()))
        bilan.append(f"{plateforme} : {len(cat)} titres, +{n_add} ajouts, -{n_out} retirés, {len(manquant)} manquants")
    print("\n".join("  " + b for b in bilan))

    merged: dict[str, dict] = {k: {f: v for f, v in t.items() if f not in OBSOLETE} for k, t in existing.items()
                               if "motif_ajout" in t}   # les titres d'avant le manifeste n'étaient pas de vrais ajouts
    for key, a in ajouts.items():
        if key in merged:                  # déjà annoncé cette semaine : on complète les plateformes
            merged[key]["ajout_sur"] = sorted(set(merged[key].get("ajout_sur", [])) | a["plateformes"])
            continue
        entry = build_entry(a["raw"], a["media"], genres[a["media"]])
        entry.update({"date_ajout": today, "ajout_sur": sorted(a["plateformes"]), "trouve_via": sorted(a["plateformes"]),
                      "motif_ajout": "catalogue", "sources": []})
        merged[key] = entry

    # 3) Nouvelles saisons des séries déjà présentes et en cours de diffusion
    saisons = 0
    amorcage_saisons = not (isinstance(seen_file, dict) and seen_file.get("saisons_depuis"))   # 1er passage : mémoriser sans annoncer
    en_cours_from = (today_d - timedelta(days=EN_COURS_DAYS)).isoformat()
    candidats: dict[str, tuple[dict, str]] = {}
    for region in REGIONS:
        for plateforme, pids in platform_ids(region).items():
            for raw, _ in discover("tv", f"{region}/{plateforme}/en_cours", sort_by="popularity.desc",
                                   with_watch_providers="|".join(map(str, pids)), watch_region=region,
                                   with_watch_monetization_types="flatrate",
                                   **{"air_date.gte": en_cours_from, "air_date.lte": today}):
                key = f"tv-{raw['id']}"
                if key not in merged and key not in ajouts:
                    candidats.setdefault(key, (raw, plateforme))
    details = dict(zip(candidats, _pool.map(lambda kv: title_details({"type": "serie", "tmdb_id": kv[1][0]["id"]}),
                                             candidats.items())))
    for key, (raw, plateforme) in candidats.items():
        data = details.get(key) or {}
        last = data.get("last_episode_to_air") or {}
        n = last.get("season_number") or 0
        skey = f"{key}#s{n}"
        recent = (last.get("air_date") or "") >= (today_d - timedelta(days=SAISON_DAYS)).isoformat()
        if n >= 2 and recent and skey not in seen and not amorcage_saisons:
            entry = build_entry(raw, "tv", genres["tv"])
            entry.update({"date_ajout": today, "ajout_sur": [], "trouve_via": [plateforme], "motif_ajout": "saison", "sources": []})
            apply_details(entry, data)
            merged[key] = entry
            saisons += 1
        if n:
            seen.setdefault(skey, today)
    print(f"Nouvelles saisons : {saisons} (sur {len(candidats)} séries en cours de diffusion)"
          + (" — premier passage : saisons mémorisées, non annoncées" if amorcage_saisons else ""))

    # 4) Ne garder que la fenêtre affichée, puis détails + plateformes de chaque titre
    merged = {k: t for k, t in merged.items() if (t.get("date_ajout") or "") >= archive_from}
    # les séries relevées avant l'ajout de la liste des saisons sont redétaillées une fois
    a_detailler = [t for t in merged.values() if "recence" not in t or t.get("date_ajout") == today
                   or (t["type"] == "serie" and "saisons" not in t["recence"])]
    for entry, data in zip(a_detailler, _pool.map(lambda t: _safe_details(t), a_detailler)):
        entry.setdefault("trouve_via", ["Netflix"])
        if data:
            apply_details(entry, data)
    for entry in merged.values():
        entry["recent"] = est_recent(entry, today_d)
        rec = entry.get("recence") or {}
        if entry["type"] == "serie" and rec.get("saison"):
            seen.setdefault(f"{entry['id']}#s{rec['saison']}", entry.get("date_ajout") or today)
        if not entry.get("resume") and "resume_langue" not in entry:
            french_fallback(entry)

    # 5) « À l'affiche » : le récent disponible en ce moment, quel que soit le jour d'arrivée
    affiche = collect_affiche(today_d, genres, {**{k: v for k, v in merged.items()}})
    print(f"À l'affiche : {len(affiche)} titres")
    avenir = collect_avenir(today_d, genres)
    print(f"À venir : {len(avenir)} titres")
    incontournables = collect_incontournables(catalogues, genres)
    print(f"En tout temps : {len(incontournables)} incontournables")

    for lst in (list(merged.values()), affiche, avenir, incontournables):
        for e in lst:
            add_themes(e)

    def sort_key(t):
        return (t.get("date_ajout") or "", t.get("recent") is True, t.get("popularite") or 0)

    du_jour = sorted((t for t in merged.values() if t.get("date_ajout") == today), key=sort_key, reverse=True)
    archive = sorted((t for t in merged.values() if archive_from <= (t.get("date_ajout") or "") < today),
                     key=sort_key, reverse=True)
    common = {
        "mis_a_jour": now_iso(),
        "jour": today,
        "fuseau": "Pacific/Noumea",
        "regions_tmdb": REGIONS,
        "plateformes_suivies": PLATEFORMES,
        "genres_liste": sorted((v for k, v in GENRE_NAMES.items() if k < THEME_BASE), key=lambda n: n.lower()),
        "themes_liste": [GENRE_NAMES[THEME_BASE + i] for i in range(len(THEMES))],
        "langues_liste": [GENRE_NAMES[LANG_BASE + i] for i in range(len(LANG_THEMES))],
        "bilan": bilan,
        "catalogues": {k: len(v) for k, v in sorted(catalogues.items(), key=lambda kv: -len(kv[1]))},
        "reference": sorted(k for k, v in etat["plateformes"].items() if v.get("reference") == today),
        "source": "TMDB (themoviedb.org) — ce produit utilise l'API TMDB mais n'est ni approuvé ni certifié par TMDB.",
    }
    etat["mis_a_jour"] = today
    write_json(CATALOGUE, {**common, "nb_titres": len(du_jour), "nb_archive": len(archive), "nb_affiche": len(affiche), "nb_avenir": len(avenir),
                           "nb_incontournables": len(incontournables) or read_json(INCONTOURNABLES, {}).get("nb_titres", 0), "titres": du_jour})
    write_json(ARCHIVE, {**common, "archive_depuis": archive_from, "nb_titres": len(archive), "titres": archive})
    write_json(AFFICHE, {**common, "nb_titres": len(affiche), "titres": affiche})
    write_json(AVENIR, {**common, "nb_titres": len(avenir), "titres": avenir})
    if incontournables:                    # catalogue vide (incident TMDB) : on garde la liste précédente
        write_json(INCONTOURNABLES, {**common, "nb_titres": len(incontournables), "titres": incontournables})
    if any(catalogues.values()):
        write_complet(catalogues)
    write_json(ETAT, etat)
    seen_from = (today_d - timedelta(days=SEEN_DAYS)).isoformat()
    write_json(SEEN, {"saisons_depuis": (seen_file.get("saisons_depuis") if isinstance(seen_file, dict) else None) or today,
                      "titres": dict(sorted((k, v) for k, v in seen.items() if "#s" in k and v >= seen_from))})
    print(f"OK : {len(du_jour)} ajouts aujourd'hui ({sum(1 for t in du_jour if t['recent'])} récents, {saisons} nouvelles saisons), "
          f"{len(archive)} en archive · {time.time() - t0:.0f} s")


def collect_affiche(today_d: date, genres: dict, connus: dict[str, dict]) -> list[dict]:
    """Films et séries récents disponibles maintenant sur les plateformes suivies."""
    today = today_d.isoformat()
    since = (today_d - timedelta(days=AFFICHE_DAYS)).isoformat()
    ep_since = (today_d - timedelta(days=AFFICHE_EPISODE_DAYS)).isoformat()
    found: dict[str, tuple[dict, str, set]] = {}
    for region in REGIONS:
        for plateforme, pids in platform_ids(region).items():
            base = {"with_watch_providers": "|".join(map(str, pids)), "watch_region": region,
                    "with_watch_monetization_types": "flatrate", "sort_by": "popularity.desc"}
            queries = [("movie", {"primary_release_date.gte": since, "primary_release_date.lte": today}),
                       ("tv", {"first_air_date.gte": since, "first_air_date.lte": today}),
                       ("tv", {"air_date.gte": ep_since, "air_date.lte": today})]
            for media, extra in queries:
                for raw, _ in discover(media, f"{region}/{plateforme}/affiche", **base, **extra):
                    key = f"{media}-{raw['id']}"
                    found.setdefault(key, (raw, media, set()))[2].add(plateforme)
    keys = sorted(found, key=lambda k: -(found[k][0].get("popularity") or 0))[: AFFICHE_MAX * 2]
    entries = []
    for key in keys:
        raw, media, plats = found[key]
        e = dict(connus[key]) if key in connus else build_entry(raw, media, genres[media])
        e.setdefault("trouve_via", sorted(plats))
        entries.append(e)
    for e, data in zip(entries, _pool.map(_safe_details, entries)):
        if data:
            apply_details(e, data)
    out = []
    for e in entries:
        rec = e.get("recence") or {}
        sortie = rec.get("date") or e.get("date_sortie") or ""
        if e["type"] == "film" and sortie >= since:
            e["motif_affiche"], e["date_affiche"] = "film", sortie
        elif e["type"] == "serie" and sortie >= since:
            e["motif_affiche"], e["date_affiche"] = "serie", sortie
        elif e["type"] == "serie" and (rec.get("dernier_episode") or "") >= ep_since:
            e["motif_affiche"], e["date_affiche"] = "saison", rec["dernier_episode"]
        else:
            continue
        e["recent"] = True
        out.append(e)
    out.sort(key=lambda t: -(t.get("popularite") or 0))
    return out[:AFFICHE_MAX]


def collect_avenir(today_d: date, genres: dict) -> list[dict]:
    """Sorties annoncées : nouvelles séries et nouvelles saisons (par chaîne d'origine),
    films déjà rattachés à une plateforme. Triées par date de sortie."""
    start = (today_d + timedelta(days=1)).isoformat()
    end = (today_d + timedelta(days=AVENIR_DAYS)).isoformat()
    found: dict[str, tuple[dict, str, set]] = {}
    for plateforme in PLATEFORMES:
        nets = NETWORKS.get(plateforme)
        if not nets:
            continue
        base = {"with_networks": "|".join(map(str, nets)), "sort_by": "popularity.desc"}
        for extra in ({"first_air_date.gte": start, "first_air_date.lte": end},   # nouvelles séries
                      {"air_date.gte": start, "air_date.lte": end}):              # épisodes annoncés
            for raw, _ in discover("tv", f"{plateforme}/a_venir", **base, **extra):
                found.setdefault(f"tv-{raw['id']}", (raw, "tv", set()))[2].add(plateforme)
    for region in REGIONS:                       # films déjà annoncés sur une plateforme
        for plateforme, pids in platform_ids(region).items():
            for raw, _ in discover("movie", f"{region}/{plateforme}/a_venir", sort_by="popularity.desc",
                                   with_watch_providers="|".join(map(str, pids)), watch_region=region,
                                   **{"primary_release_date.gte": start, "primary_release_date.lte": end}):
                found.setdefault(f"movie-{raw['id']}", (raw, "movie", set()))[2].add(plateforme)
    keys = sorted(found, key=lambda k: -(found[k][0].get("popularity") or 0))[: AVENIR_MAX * 3]
    entries = []
    for key in keys:
        raw, media, plats = found[key]
        e = build_entry(raw, media, genres[media])
        e["trouve_via"] = sorted(plats)
        entries.append(e)
    out = []
    for e, data in zip(entries, _pool.map(_safe_details, entries)):
        if data:
            apply_details(e, data)
        if e["type"] == "film":
            d = (data or {}).get("release_date") or e.get("date_sortie") or ""
            if start <= d <= end:
                e["motif_avenir"], e["date_avenir"] = "film", d
        else:
            nxt = (data or {}).get("next_episode_to_air") or {}
            first = (data or {}).get("first_air_date") or e.get("date_sortie") or ""
            if start <= first <= end:
                e["motif_avenir"], e["date_avenir"] = "serie", first
            elif nxt.get("episode_number") == 1 and start <= (nxt.get("air_date") or "") <= end:
                e["motif_avenir"], e["date_avenir"] = "saison", nxt["air_date"]
                e["saison_avenir"] = nxt.get("season_number")
        if e.get("motif_avenir"):
            e["recent"] = True
            out.append(e)
    out.sort(key=lambda t: (t["date_avenir"], -(t.get("popularite") or 0)))
    return out[:AVENIR_MAX]


def write_complet(catalogues: dict[str, dict[str, dict]]) -> None:
    """Catalogue complet compact, une ligne par titre (diffs git lisibles d'un jour à l'autre)."""
    plats = sorted(catalogues, key=lambda p: -len(catalogues[p]))
    rows: dict[str, list] = {}
    for i, p in enumerate(plats):
        for key, raw in catalogues[p].items():
            if key not in rows:
                media = "movie" if key.startswith("movie-") else "tv"
                d = (raw.get("release_date") if media == "movie" else raw.get("first_air_date")) or ""
                rows[key] = [key, raw.get("title") or raw.get("name") or "", d[:4], round(raw.get("vote_average") or 0, 1),
                             raw.get("vote_count") or 0, raw.get("poster_path") or "", 0,
                             unify_genres(raw.get("genre_ids", []), media) + theme_codes(key, raw.get("original_language"))]
            rows[key][6] |= 1 << i
    head = {"mis_a_jour": now_iso(), "plateformes": plats, "image": f"{IMG}/w342",
            "genres": {str(k): v for k, v in sorted(GENRE_NAMES.items(), key=lambda kv: kv[1])},
            "champs": ["id", "titre", "annee", "note", "votes", "affiche", "plateformes (bits, dans l'ordre de « plateformes »)", "genres (codes)"],
            "nb_titres": len(rows)}
    tmp = COMPLET.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(head, ensure_ascii=False)[:-1] + ', "titres": [\n')
        lines = [json.dumps(rows[k], ensure_ascii=False) for k in sorted(rows)]
        fh.write(",\n".join(lines) + "\n]}\n")
    tmp.replace(COMPLET)
    write_resumes(catalogues)


def resume_shard(key: str) -> int:
    """Fichier de résumés d'un titre : numéro TMDB modulo RESUMES_SHARDS (même règle côté page)."""
    return int(key.split("-", 1)[1]) % RESUMES_SHARDS


def write_resumes(catalogues: dict[str, dict[str, dict]]) -> None:
    """Résumés en français du catalogue complet, en petits fichiers chargés à la demande par la page.
    Un fichier n'est réécrit que si son contenu change (diffs git minimes d'un jour à l'autre)."""
    shards: dict[int, dict[str, str]] = {}
    for cat in catalogues.values():
        for key, raw in cat.items():
            text = (raw.get("overview") or "").strip()
            if text:
                shards.setdefault(resume_shard(key), {})[key] = text
    RESUMES_DIR.mkdir(exist_ok=True)
    changed = 0
    for n in range(RESUMES_SHARDS):
        path = RESUMES_DIR / f"{n:04d}.json"
        content = json.dumps(dict(sorted(shards.get(n, {}).items())), ensure_ascii=False, indent=0) + "\n"
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            path.write_text(content, encoding="utf-8")
            changed += 1
    print(f"Résumés : {sum(len(v) for v in shards.values())} titres, {changed} fichiers mis à jour sur {RESUMES_SHARDS}")


def collect_incontournables(catalogues: dict[str, dict[str, dict]], genres: dict) -> list[dict]:
    """Les mieux classés de tout le catalogue relevé (toutes plateformes), par note pondérée :
    score = v/(v+m)·note + m/(v+m)·moyenne, v = votes, m = VOTES_POIDS (à la IMDb)."""
    pool: dict[str, tuple[dict, set]] = {}
    for plateforme, cat in catalogues.items():
        for key, raw in cat.items():
            pool.setdefault(key, (raw, set()))[1].add(plateforme)
    notes = [r.get("vote_average") or 0 for r, _ in pool.values() if (r.get("vote_count") or 0) >= 100]
    moyenne = sum(notes) / len(notes) if notes else 6.5
    scored = []
    for key, (raw, plats) in pool.items():
        media = "movie" if key.startswith("movie-") else "tv"
        v, note = raw.get("vote_count") or 0, raw.get("vote_average") or 0
        if v < VOTES_MIN[media]:
            continue
        m = VOTES_POIDS[media]
        scored.append((v / (v + m) * note + m / (v + m) * moyenne, key, raw, media, plats))
    scored.sort(key=lambda x: -x[0])
    entries = []
    for rang, (score, key, raw, media, plats) in enumerate(scored[:INCONTOURNABLES_MAX], 1):
        e = build_entry(raw, media, genres[media])
        e.update(trouve_via=sorted(plats), rang=rang, score=round(score, 2))
        entries.append(e)
    for e, data in zip(entries, _pool.map(_safe_details, entries)):
        if data:
            apply_details(e, data)
        if not e.get("resume") and "resume_langue" not in e:
            french_fallback(e)
    return entries


def _safe_details(entry: dict) -> dict:
    try:
        return title_details(entry)
    except Exception as exc:  # une erreur sur un titre ne bloque pas le reste
        print(f"  ! détails de {entry['id']} : {exc}", file=sys.stderr)
        return {}


if __name__ == "__main__":
    main()
