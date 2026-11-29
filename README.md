# Streaming NC — nouveautés des plateformes, et Netflix vérifié en Nouvelle-Calédonie

Site : https://tv.zimb.app

```
GitHub Actions (quotidien)                                     GitHub Pages (tv.zimb.app)
fetch_tmdb.py ── TMDB (FR / NC, 8 plateformes) ──> catalogue_nc.json ───┐
                                                    archive_nc.json ─────┤
                                                                         ├──> index.html
verif.html (navigateur) ─┐                                               │
verif_nc.py (Termux/PC) ─┴─ netflix.com/nc/title/… ──> Supabase ─────────┘
                            (depuis une IP en NC)      table tv_verifications
```

| Fichier | Rôle |
|---|---|
| `.github/workflows/quotidien.yml` | Chaque jour (06:17 heure NC), à la main ou à chaque push : catalogues, API, fiches, mise en ligne. |
| `zimb_db.py`, `zimb_etat.py` | Base commune zimb (Supabase) : publication du catalogue ; listes et état gardés entre deux relevés. |
| `fetch_tmdb.py` | Interroge TMDB pour les principales plateformes (Netflix, Prime Video, Disney+, Apple TV+, Canal+, Max, Paramount+, Crunchyroll) en France et en NC, plus les séries Netflix Original. Pour chaque titre : toutes ses plateformes, résumé en français (repli anglais), affiche, note. |
| `index.html` | Le site : affiches, résumés, notes TMDB, badges « Dispo NC / Pas en NC / Non vérifié », recherche, filtres, tris. Fusionne le catalogue et les vérifications lues dans Supabase. |
| `verif.html` | Vérification depuis le navigateur (extension CORS), enregistrement en direct dans Supabase après connexion par lien e-mail. |
| `verif_nc.py` | Même vérification en ligne de commande (PC, Termux sur Android), automatisable. |
| `config.js` | URL et clé **publique** Supabase, partagées par les pages. |
| `catalogue_nc.json` | Les nouveautés **du jour** (journée de Nouméa). Écrit uniquement par le workflow. |
| `archive_nc.json` | Les nouveautés des **7 jours précédents**. Au-delà, un titre disparaît. |
| `etat_catalogue.json` | Catalogue relevé de chaque plateforme (id → date d'arrivée), base du manifeste. |
| `deja_vus.json` | Saisons déjà signalées, pour ne pas les annoncer deux fois. |

## Manifeste des ajouts

- **Relevé complet** : chaque matin, `fetch_tmdb.py` relève le **catalogue complet** de chaque plateforme suivie
  (France + NC), sous forme d'identifiants, dans `etat_catalogue.json`. Le bilan (« Netflix : 7 412 titres,
  +18 ajouts ») est affiché dans la barre du bas.
- **Ajout** : un titre présent aujourd'hui qui ne l'était pas hier, **même ancien** (« Arrivée · film de 1994 »).
  S'y ajoutent les **nouvelles saisons** des séries en cours de diffusion.
- **Étiquette de chaque ajout** : *Nouveauté* (film sorti il y a moins d'un an, série lancée il y a moins d'un an),
  *Arrivée* (titre plus ancien) ou *Nouvelle saison*. Un filtre permet de les trier.
- **Données qui fluctuent** : un titre n'est considéré comme retiré qu'après 3 jours d'absence. S'il revient dans les
  30 jours, ce n'est pas un ajout.
- **Premier relevé** d'une plateforme : il sert de référence, avec zéro ajout.
- **« Aujourd'hui »** affiche les ajouts du jour (heure de Nouméa), **« Archive 7 jours »** ceux de la semaine,
  chargés seulement quand on ouvre l'onglet.
- **Plateformes** : chaque titre liste toutes ses plateformes, avec un filtre par plateforme et un filtre
  « sur plusieurs plateformes ».
- **Pourquoi la France** : TMDB n'a presque rien sur la NC, et le catalogue Netflix NC est proche du français.
  Seule la vérification locale dit ce qui est vraiment disponible en NC.

## Les quatre onglets

| Onglet | Contenu | Fichier |
|---|---|---|
| **Aujourd'hui** | Le manifeste : titres arrivés sur une plateforme depuis le relevé de la veille, et nouvelles saisons | `catalogue_nc.json` |
| **À l'affiche** | Contenus récents disponibles maintenant : films et séries sortis depuis 60 jours, séries avec un épisode depuis 14 jours | `recents_nc.json` |
| **À venir** | Sorties annoncées dans les 60 jours : nouvelles séries et nouvelles saisons (d'après la chaîne d'origine TMDB), films déjà rattachés à une plateforme | `avenir_nc.json` |
| **En tout temps** | Les 200 incontournables de tout le catalogue (note pondérée par le nombre de votes). Une recherche dans cet onglet porte sur **tout le catalogue relevé** (~30 000 titres), chargé seulement à la première recherche | `incontournables_nc.json`, `catalogue_complet.json` |
| **Archive 7 jours** | Les ajouts des 7 jours précédents | `archive_nc.json` |

## Genres, thèmes et langues

Le menu « Genres, thèmes, langues » propose trois sections de cases à cocher. Plusieurs cases cochées dans une même
section élargissent la sélection (« ou ») ; d'une section à l'autre, elles l'affinent (« et »).

- **Genres** : les genres TMDB, films et séries harmonisés.
- **Thèmes** : regroupements de **mots-clés TMDB** (liste `THEMES` dans `fetch_tmdb.py`) : Enquêtes policières,
  Polar & gangsters, Casse & braquage, Juridique, Médical, Espionnage, Super-héros, Inspiré d'une histoire vraie,
  Zombies, Voyage dans le temps, Noël, Mini-séries, Anime… Les numéros des mots-clés sont retrouvés à chaque relevé ;
  ceux qui sont introuvables sont signalés dans le journal du workflow. Les mots-clés étant ajoutés par les
  contributeurs TMDB, un thème n'est pas exhaustif.
- **Langue d'origine** : Productions françaises, coréennes, japonaises, hispaniques, indiennes…

## Où sont les données

- **Rien dans Git** : le dépôt ne contient que le code.
- **Listes et état** (`catalogue_nc.json`, archive, à l'affiche, à venir, incontournables, catalogue complet,
  `etat_catalogue.json`, `deja_vus.json`, cache des vidéos, départs) : base commune zimb (Supabase, table `zimb.etat`),
  téléchargés au début de chaque relevé et renvoyés à la fin (`zimb_etat.py`).
- **Site publié** : construit dans `_site/` (page, listes, résumés, API, fiches) et mis en ligne sur GitHub Pages par
  le workflow. `etat_catalogue.json`, `deja_vus.json` et le cache des vidéos ne sont pas publiés.
- **Vérifications NC** (`netflix_id`, `disponible_nc`, `date_verification`…), pour les titres Netflix uniquement :
  table `tv_verifications` du projet Supabase **zimb** (base commune). Les fiches non mises à jour depuis 8 jours sont
  supprimées automatiquement à chaque écriture, comme les titres sortis de l'archive.
  - Lecture publique (clé publishable dans `config.js`).
  - Écriture réservée (RLS) :
    - aux e-mails listés dans la table `tv_admins`, connectés depuis `verif.html` ;
    - au script, via la fonction `tv_script_upsert` et un jeton dédié (`TV_SCRIPT_TOKEN`) qui ne donne accès
      qu'à cette table.

## Mise en place

1. **Secrets** de l'organisation Zimb-app : `TMDB_TOKEN` (« API Read Access Token » TMDB, v4) et `SUPABASE_SECRET_KEY`.
2. **Pages** en mode « GitHub Actions » ; domaine `tv.zimb.app`, enregistrement DNS **CNAME** `tv` → `zimb-app.github.io`.
3. **Supabase (connexion par lien e-mail)** : dans le projet zimb, *Authentication → URL Configuration →
   Redirect URLs*, ajoutez `https://tv.zimb.app/verif.html`. Sans cela, le lien reçu par e-mail renvoie vers
   l'adresse par défaut du projet au lieu de `verif.html`.

## Vérification depuis le navigateur (`verif.html`)

https://tv.zimb.app/verif.html

1. **Connexion** : saisissez votre e-mail, puis ouvrez le lien reçu dans le même navigateur.
2. **CORS** : activez une extension « Allow CORS » (Chrome ordinateur ; sur Android, Kiwi Browser ou Edge).
   La page teste d'abord si CORS passe. Désactivez l'extension après usage.
3. **Lancer** : les résultats sont enregistrés en direct et visibles tout de suite sur le site. Hors connexion,
   ils sont gardés dans le navigateur et envoyés à la connexion suivante.

## Vérification depuis un PC en Nouvelle-Calédonie (le plus simple)

1. Installez **Python 3** (python.org ; sous Windows, cochez « Add python.exe to PATH »), puis dans un terminal :
   `pip install requests`
2. Téléchargez le dépôt (bouton **Code → Download ZIP** sur GitHub) et dézippez-le.
3. Sur https://tv.zimb.app/verif.html (connecté), générez le jeton du script, puis collez-le dans un fichier
   **`token.txt`** à côté de `verif_nc.py` (ce fichier n'est jamais envoyé sur GitHub).
4. Lancez : **double-clic sur `verif_nc.cmd`** (Windows) ou `./verif_nc.sh` (Mac/Linux).

Au démarrage, le script **teste un titre témoin** absent de Netflix NC (« Les Sisters ») : s'il le voit disponible
(VPN actif, connexion vue hors NC, détection à corriger), il s'arrête sans rien enregistrer.

| Commande | Effet |
|---|---|
| `verif_nc.cmd` | 40 titres des listes du site (ajouts, à l'affiche, archive, incontournables) |
| `verif_nc.cmd --limit 200` | 200 titres |
| `verif_nc.cmd --tout --limit 500` | inclut **tout le catalogue Netflix France** (~11 000 titres), les plus populaires d'abord |
| `verif_nc.cmd --pause 5 10` | pauses plus courtes entre deux titres (défaut 8 à 15 s) |
| `verif_nc.cmd --max-jour 300` | plafond de titres testés par jour, tous runs confondus (défaut 400) |
| `verif_nc.cmd --dry-run -v` | teste sans rien enregistrer, avec le détail |

Comptez ~18 s par titre (~200 titres par heure) et au plus **400 titres par jour** : au-delà, Netflix finit par
limiter la connexion (erreurs HTTP 500, code NSES-UHX dans le navigateur), y compris pour votre propre usage.
Le script reprend là où il s'est arrêté (titres jamais vérifiés d'abord), donc quelques jours suffisent pour tout
le catalogue. Les résultats sont re-testés après 30 jours.

Protections : une erreur HTTP 500 isolée est retentée une fois après ~1 min ; après 3 erreurs d'affilée (ou 8 dans
le run), le script s'arrête en gardant ce qui est déjà enregistré. Attendez alors quelques heures avant de relancer.

## Vérification en ligne de commande (`verif_nc.py`)

Plus besoin de clone git : le script lit le catalogue sur le site et écrit dans Supabase.

1. Sur `verif.html` (connecté), ouvrez « Jeton pour le script » puis **Générer un nouveau jeton**.
2. Sur la machine en NC :

```bash
pip install requests
curl -O https://tv.zimb.app/verif_nc.py      # ou : git clone https://github.com/Zimb/zimb-tv.git
export TV_SCRIPT_TOKEN="tvnc_…"              # à mettre dans ~/.bashrc
python verif_nc.py --limit 5 -v              # premier essai
```

Options :

| Option | Effet |
|---|---|
| `--limit N` | Titres testés par run (défaut 40). |
| `--max-jour N` | Titres testés par jour au maximum, tous runs confondus (défaut 400). |
| `--pause MIN MAX` | Pause aléatoire entre deux titres, en secondes (défaut 8 15). |
| `--recheck-days N` | Re-tester un titre après N jours (défaut 30). |
| `--max-kb N` | Ko lus au maximum par page Netflix (défaut 64). |
| `--dry-run` | Teste sans rien enregistrer. C'est le mode utilisé automatiquement si `TV_SCRIPT_TOKEN` est absent. |
| `--catalogue fichier.json` | Utilise un catalogue local. |
| `-v` | Affiche le détail des requêtes. |

**Automatiser :**
- **Windows (Planificateur de tâches)** : `verif_auto.cmd` lance le script sans fenêtre à fermer et écrit le
  journal dans `verif_nc.log`. Pour un lancement chaque soir à 20 h, ouvrez une invite de commandes dans le dossier
  du script et tapez :
  ```
  schtasks /create /tn "Zimb verif Netflix NC" /sc daily /st 20:00 /tr "\"%CD%\verif_auto.cmd\""
  ```
  Par défaut : `--tout --limit 400` (environ 2 h). Le PC doit être allumé et connecté en NC, sans VPN.
  Pour tester tout de suite : `schtasks /run /tn "Zimb verif Netflix NC"` ; pour supprimer :
  `schtasks /delete /tn "Zimb verif Netflix NC" /f`.
- **Cron (Linux, macOS, Termux avec `cronie`)** :
  ```
  40 9 * * * TV_SCRIPT_TOKEN=tvnc_… python ~/verif_nc.py >> ~/verif_nc.log 2>&1
  ```
- **Termux** : `termux-job-scheduler --script ~/verif.sh --period-ms 86400000 --network unmetered --persisted true`

## Comment la disponibilité NC est détectée

Établi le 29/11/2026 en comparant, depuis la NC, des titres dont on connaissait la réponse (`verif_nc.py --sonde`) :

| Cas | Ce que renvoie `netflix.com/nc/title/<id>` |
|---|---|
| Titre inconnu en NC (ex. Les Sisters) | **HTTP 404**, page `page-404` |
| Titre connu mais **absent** en NC (ex. Hunger Games : La Révolte 1) | fiche normale (HTTP 200) **avec `"isAvailable":false`** et `data-uia="locally-unavailable"` |
| Titre disponible (ex. Stranger Things, Squid Game) | fiche avec **`"isAvailable":true`** |

Ces marqueurs se trouvent vers 400 à 800 Ko de la page, d'où la lecture jusqu'à 1,5 Mo. Le texte « Ce titre n'est
actuellement pas disponible dans votre pays » est présent sur **toutes** les pages (traductions embarquées) : ce
n'est pas un critère. Sans marqueur, le résultat est « indéterminé » et le titre n'est pas enregistré comme vérifié.
Le script et `verif.html` testent ces trois titres témoins au démarrage (« Contrôle ») et s'arrêtent au moindre écart.

## Limites à connaître

- TMDB ne couvre en général pas la NC : la France sert de source de nouveautés. Pour Netflix, la disponibilité
  réelle en NC vient des vérifications. Pour les autres plateformes, on affiche le catalogue français.
- Tous les titres n'ont pas d'ID Netflix sur Wikidata ; ceux-là restent « Non vérifié » (Wikidata est réinterrogé
  tous les 7 jours).
- La détection repose sur la redirection et le contenu de la page publique Netflix, qui peut changer.
  Lancez `-v` pour voir le détail, et ajustez `UNAVAILABLE_MARKERS` si besoin.
- Un VPN actif fausserait le résultat.
- Ce produit utilise l'API TMDB mais n'est ni approuvé ni certifié par TMDB.
