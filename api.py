"""API publique v1 de tv.zimb.app.

Relit les listes publiées (catalogue_nc, recents_nc, avenir_nc, incontournables_nc, archive_nc) et y ajoute
la disponibilité Netflix vérifiée en NC, lue dans Supabase (table tv_verifications, clé publique de config.js).

Contrat commun aux projets zimb (tv, play, cine, news) :
  api/v1/index.json      description du projet et liste des fichiers
  api/v1/catalogue.json  éléments sous une forme commune, pour une recherche transversale :
      id, type, titre, sous_titre, description, image, url, etiquettes, dispo_nc, date, note (sur 10), details
dispo_nc : true / false pour les titres Netflix vérifiés depuis la NC, null sinon (non vérifié).

Lancement : python api.py   (après fetch_tmdb.py, dans le workflow quotidien)
"""
import json, os, re, sys, urllib.parse, urllib.request

import shutil

import zimb_db    # base commune zimb (Supabase) : révisions, journal, fichiers de l'API
import fiches     # un endpoint et une page par titre
from datetime import datetime, timezone

ICI = os.path.dirname(os.path.abspath(__file__))
SORTIE = os.path.abspath(os.environ.get("SORTIE") or os.path.join(ICI, "_site"))  # le site publié, jamais commité
# la page, la page de vérification et les listes qu'elles lisent (etat_catalogue, deja_vus et le cache des vidéos restent internes)
SITE_FICHIERS = ("index.html", "verif.html", "config.js", "CNAME", "catalogue_nc.json", "archive_nc.json", "recents_nc.json",
                 "avenir_nc.json", "incontournables_nc.json", "catalogue_complet.json")
SITE = "https://tv.zimb.app"
LISTES = [  # fichier, code, libellé
    ("catalogue_nc.json", "aujourdhui", "Aujourd'hui"),
    ("recents_nc.json", "a_laffiche", "À l'affiche"),
    ("avenir_nc.json", "a_venir", "À venir"),
    ("incontournables_nc.json", "incontournables", "Incontournable"),
    ("archive_nc.json", "archive", "Archive 7 jours"),
]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def config_supabase():
    txt = open(os.path.join(ICI, "config.js"), encoding="utf-8").read()
    val = lambda k: re.search(rf'{k}:\s*"([^"]+)"', txt).group(1)
    return val("supabaseUrl"), val("supabaseKey"), val("table")


def verifications(ids):
    """{id: {netflix_id, verifie_nc, disponible_nc, date_verification}} pour les titres vérifiés."""
    url, cle, table = config_supabase()
    out = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 80):
        lot = ",".join(f'"{x}"' for x in ids[i:i + 80])
        q = urllib.parse.urlencode({"select": "id,netflix_id,verifie_nc,disponible_nc,date_verification", "id": f"in.({lot})"})
        req = urllib.request.Request(f"{url}/rest/v1/{table}?{q}", headers={"apikey": cle, "Authorization": f"Bearer {cle}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            for v in json.load(r):
                out[v["id"]] = v
    return out


def element(t, listes, verif):
    noms = [p["nom"] for p in t.get("plateformes") or []]
    annee = (t.get("date_sortie") or "")[:4]
    v = verif.get(t["id"])
    dispo = v.get("disponible_nc") if v and v.get("verifie_nc") else None
    note = t.get("note_tmdb") if t.get("votes_tmdb") else None
    return {
        "id": f"tv:{t['id']}",
        "type": t.get("type"),  # film | serie
        "titre": t.get("titre"),
        "sous_titre": " · ".join(x for x in ("Film" if t.get("type") == "film" else "Série", annee, ", ".join(noms)) if x),
        "description": t.get("resume") or None,
        "image": t.get("affiche"),
        "url": t.get("lien_plateformes") or t.get("lien_tmdb"),
        "etiquettes": [lib for code, lib in listes] + noms + (t.get("genres") or []),
        "dispo_nc": dispo,
        "date": t.get("date_ajout") or t.get("date_avenir") or t.get("date_sortie"),
        "note": note,
        "details": {
            "tmdb_id": t.get("tmdb_id"),
            "titre_original": t.get("titre_original"),
            "langue_originale": t.get("langue_originale"),
            "fond": t.get("fond"),
            "date_sortie": t.get("date_sortie"),
            "votes_tmdb": t.get("votes_tmdb"),
            "popularite": t.get("popularite"),
            "genres": t.get("genres") or [],
            "plateformes": t.get("plateformes") or [],
            "listes": [code for code, lib in listes],
            "date_ajout": t.get("date_ajout"),
            "ajout_sur": t.get("ajout_sur"),
            "motif_ajout": t.get("motif_ajout"),
            "date_avenir": t.get("date_avenir"),
            "recence": t.get("recence"),
            "rang_incontournable": t.get("rang"),
            "lien_tmdb": t.get("lien_tmdb"),
            "netflix": ({"id": v.get("netflix_id"), "verifie_nc": v.get("verifie_nc"), "disponible_nc": v.get("disponible_nc"),
                         "date_verification": v.get("date_verification")} if v else None),
        },
    }


def departs(dossier):
    """api/v1/departs.json : titres retirés d'une plateforme ces 30 derniers jours (absents 3 jours de suite).
    Relevé sur le catalogue français de chaque plateforme (TMDB), comme les arrivées. Le titre et l'affiche
    viennent du catalogue complet, sinon de la version précédente du fichier, sinon de TMDB (TMDB_TOKEN)."""
    from datetime import date, timedelta
    etat = json.load(open(os.path.join(ICI, "etat_catalogue.json"), encoding="utf-8"))
    complet = json.load(open(os.path.join(ICI, "catalogue_complet.json"), encoding="utf-8"))
    connus = {t[0]: t for t in complet.get("titres", [])}
    f = os.path.join(dossier, "departs.json")
    avant = {(d["id"], d["plateforme"]): d for d in (json.load(open(f, encoding="utf-8")).get("departs", []) if os.path.exists(f) else [])}
    limite = (date.today() - timedelta(days=30)).isoformat()
    jeton = os.environ.get("TMDB_TOKEN", "").strip()
    out = []
    for plateforme, st in (etat.get("plateformes") or {}).items():
        for cle, jour in sorted((st.get("retire") or {}).items(), key=lambda x: x[1], reverse=True):
            if jour < limite:
                continue
            d = avant.get((f"tv:{cle}", plateforme))
            if not d:
                d = {"id": f"tv:{cle}", "plateforme": plateforme, "date_depart": jour, "type": "film" if cle.startswith("movie") else "serie",
                     "lien_tmdb": f"https://www.themoviedb.org/{cle.replace('-', '/')}"}
                t = connus.get(cle)
                if t:
                    d.update(titre=t[1], annee=t[2] or None, affiche=(complet["image"] + t[5]) if t[5] else None)
                elif jeton:
                    try:
                        genre, num = cle.split("-", 1)
                        req = urllib.request.Request(f"https://api.themoviedb.org/3/{genre}/{num}?language=fr-FR",
                                                     headers={"Authorization": f"Bearer {jeton}", "Accept": "application/json"})
                        x = json.load(urllib.request.urlopen(req, timeout=20))
                        d.update(titre=x.get("title") or x.get("name"),
                                 annee=(x.get("release_date") or x.get("first_air_date") or "")[:4] or None,
                                 affiche=f"https://image.tmdb.org/t/p/w342{x['poster_path']}" if x.get("poster_path") else None)
                    except Exception:
                        pass
            out.append(d)
    out.sort(key=lambda d: d["date_depart"], reverse=True)
    nouveau = {"version": 1, "projet": "tv", "jours": 30, "source": "catalogues français des plateformes, via TMDB",
               "departs": out}
    ancien = json.load(open(f, encoding="utf-8")) if os.path.exists(f) else {}
    if {k: v for k, v in ancien.items() if k != "maj"} != nouveau:
        from datetime import datetime, timezone
        json.dump(dict(nouveau, maj=datetime.now(timezone.utc).isoformat(timespec="minutes")),
                  open(f, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    return len(out)


def videos_tmdb(titres):
    """Bandes-annonces YouTube de TMDB (français d'abord, sinon anglais), gardées dans videos_tmdb.json.
    Seuls les titres jamais cherchés, ou cherchés il y a plus de 30 jours, sont demandés (150 au plus par relevé)."""
    from datetime import date, timedelta
    f = os.path.join(ICI, "videos_tmdb.json")
    cache = json.load(open(f, encoding="utf-8")) if os.path.exists(f) else {}
    jeton = os.environ.get("TMDB_TOKEN", "").strip()
    if not jeton:
        return cache
    limite, faits = (date.today() - timedelta(days=30)).isoformat(), 0
    for t in titres:
        cle = t["id"]
        if cle in cache and cache[cle].get("vu", "") >= limite:
            continue
        if faits >= 150:
            break
        genre, num = cle.split("-", 1)
        try:
            req = urllib.request.Request(f"https://api.themoviedb.org/3/{genre}/{num}/videos?language=fr-FR&include_video_language=fr,en",
                                         headers={"Authorization": f"Bearer {jeton}", "Accept": "application/json"})
            res = json.load(urllib.request.urlopen(req, timeout=20)).get("results", [])
        except Exception:
            continue
        faits += 1
        rang = lambda v: (v.get("iso_639_1") != "fr", v.get("type") != "Trailer", not v.get("official"), v.get("type") != "Teaser")
        choix = sorted([v for v in res if v.get("site") == "YouTube" and v.get("key") and v.get("type") in ("Trailer", "Teaser")], key=rang)[:1]
        cache[cle] = {"vu": date.today().isoformat(),
                      "videos": [{"type": "youtube", "id": v["key"], "titre": v.get("name") or "Bande-annonce", "langue": v.get("iso_639_1")} for v in choix]}
    json.dump(cache, open(f, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return cache


def main():
    titres, listes, maj = {}, {}, None
    for fichier, code, lib in LISTES:
        f = os.path.join(ICI, fichier)
        if not os.path.exists(f):
            continue
        d = json.load(open(f, encoding="utf-8"))
        maj = max(filter(None, (maj, d.get("mis_a_jour"))))
        for t in d.get("titres") or []:
            titres.setdefault(t["id"], t)
            listes.setdefault(t["id"], []).append((code, lib))
    try:
        verif = verifications(titres)
    except Exception as e:  # Supabase injoignable : l'API sort quand même, sans disponibilité NC
        print(f"Vérifications NC indisponibles : {e}")
        verif = {}
    elements = [element(t, listes[i], verif) for i, t in titres.items()]
    videos = videos_tmdb(list(titres.values()))
    for e in elements:
        cle = e["id"].split(":", 1)[1]
        e["medias"] = (videos.get(cle) or {}).get("videos", [])[:1]  # une seule : TMDB donne souvent la même bande-annonce en double (VF/VO, remise en ligne)
        noms = [p["nom"] for p in e["details"].get("plateformes") or []]
        e["action"] = f"Voir sur {noms[0]}" if len(noms) == 1 else "Où regarder"
    fiches.preparer(elements, SITE)
    dossier = os.path.join(SORTIE, "api", "v1")
    os.makedirs(dossier, exist_ok=True)
    catalogue = {"version": 1, "projet": "tv", "maj": maj, "elements": elements}
    index = {
        "version": 1,
        "projet": "tv",
        "nom": "Streaming NC",
        "description": "Nouveautés des plateformes de streaming, et disponibilité Netflix vérifiée en Nouvelle-Calédonie.",
        "site": SITE,
        "maj": maj,
        "frequence": "quotidienne (06:17, heure de Nouméa) ; disponibilité Netflix NC à chaque vérification",
        "fichiers": {"catalogue": f"{SITE}/api/v1/catalogue.json", "manifeste": f"{SITE}/api/v1/manifeste.json",
                     "departs": f"{SITE}/api/v1/departs.json",
                     "element": f"{SITE}/api/v1/elements/<slug>.json", "page": f"{SITE}/f/<slug>/",
                     "catalogue_complet": f"{SITE}/catalogue_complet.json"},
        "types": ["film", "serie"],
        "listes": {code: lib for _, code, lib in LISTES},
        "total": len(elements),
        "verifies_nc": sum(1 for e in elements if e["dispo_nc"] is not None),
        "source": "TMDB (themoviedb.org) : ce produit utilise l'API TMDB mais n'est ni approuvé ni certifié par TMDB.",
    }
    # Popularité et nombre de votes TMDB bougent chaque jour pour presque tous les titres :
    # ils ne créent pas de révision à eux seuls.
    volatils = ("details.popularite", "details.votes_tmdb")
    r = zimb_db.publier("tv", catalogue["elements"], volatils=volatils,
                        nouveaute=lambda e: e["details"].get("date_ajout"),  # arrivée sur la plateforme
                        score=lambda e: e["details"].get("popularite") or 0)
    rev = zimb_db.exporter(dossier, "tv", SITE, entete={"maj": maj}, volatils=volatils)
    a, m, sup = r["ajouts"], r["modifs"], r["suppressions"]
    print(f"révision {rev} : {a} ajouts, {m} modifs, {sup} suppressions")
    index["revision"] = rev

    def sections(e):
        d = e["details"]
        lignes = ""
        for p in d.get("plateformes") or []:
            logo = f'<img src="{fiches.E(p["logo"])}" alt="" width="22" height="22" style="vertical-align:middle;margin-right:8px">' if p.get("logo") else ""
            nf = d.get("netflix") if p["nom"] == "Netflix" else None
            verif = ""
            if nf and nf.get("verifie_nc"):
                verif = (f'<span style="color:var(--green)">vérifié disponible en NC le {fiches.E(nf.get("date_verification"))}</span>' if nf.get("disponible_nc")
                         else f'<span style="color:var(--red)">absent en NC (vérifié le {fiches.E(nf.get("date_verification"))})</span>')
            elif p["nom"] == "Netflix":
                verif = '<span class="note">disponibilité en NC pas encore vérifiée</span>'
            else:
                verif = '<span class="note">catalogue français ; disponibilité en NC non vérifiée</span>'
            lignes += f"<li><span>{logo}{fiches.E(p['nom'])}</span>{verif}</li>"
        lien = f'<p><a href="{fiches.E(e["url"])}" rel="noopener">Toutes les offres (JustWatch, via TMDB)</a></p>' if e.get("url") else ""
        return [("Où regarder", f'<ul class="lignes">{lignes}</ul>{lien}')] if lignes else []

    def infos(e):
        d = e["details"]
        rec = d.get("recence") or {}
        saisons = rec.get("nb_saisons")
        return [("Titre original", fiches.E(d.get("titre_original")) if d.get("titre_original") != e.get("titre") else None),
                ("Langue d'origine", fiches.E(d.get("langue_originale"))),
                ("Sortie", fiches.E(d.get("date_sortie"))),
                ("Saisons", fiches.E(saisons) if saisons else None),
                ("Genres", fiches.E(", ".join(d.get("genres") or []))),
                ("Note TMDB", fiches.E(f"{e['note']:.1f}".replace(".", ",") + f" ({d.get('votes_tmdb')} votes)") if e.get("note") else None),
                ("Arrivé le", fiches.E(d.get("date_ajout"))),
                ("Fiche TMDB", f'<a href="{fiches.E(d.get("lien_tmdb"))}" rel="noopener">themoviedb.org</a>' if d.get("lien_tmdb") else None)]

    mention = ('<a href="https://www.themoviedb.org" rel="noopener"><img src="https://www.themoviedb.org/assets/v4/logos/v2/blue_short-8e7b30f73a4020692ccca9c88bafe5dcb6f8a62a4c6bc55cd9ba82bb2cd95f6c.svg" alt="TMDB" height="12"></a>'
               "Films et séries : TMDB. Ce site utilise TMDB et les API de TMDB, mais n'est ni approuvé, ni certifié, ni autrement validé par TMDB.")
    ecr, sup_f = fiches.publier(SORTIE, SITE, "Streaming NC", elements, sections=sections, infos=infos, categorie="tv", mention=mention,
                                    badge_nc=lambda e: "Netflix" in (e.get("etiquettes") or []))
    print(f"Fiches : {ecr} fichiers écrits, {sup_f} supprimés")
    with open(os.path.join(dossier, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, separators=(",", ":"))
    try:
        n_dep = departs(dossier)
    except Exception as e:  # le fichier des départs ne doit jamais bloquer l'API
        print(f"Départs non calculés : {e}")
        n_dep = "?"
    for nom in SITE_FICHIERS:
        if os.path.exists(os.path.join(ICI, nom)):
            shutil.copy(os.path.join(ICI, nom), os.path.join(SORTIE, nom))
    if os.path.isdir(os.path.join(ICI, "resumes")):  # résumés du catalogue complet, chargés à la demande par la page
        shutil.copytree(os.path.join(ICI, "resumes"), os.path.join(SORTIE, "resumes"), dirs_exist_ok=True)
    print(f"api/v1 : {len(elements)} titres, dont {index['verifies_nc']} vérifiés en NC ; {n_dep} départs sur 30 jours")


if __name__ == "__main__":
    main()
