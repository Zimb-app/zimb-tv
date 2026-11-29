// Configuration publique du site (ces valeurs sont faites pour être visibles :
// la clé « publishable » ne permet que ce que les règles RLS autorisent,
// c'est-à-dire lire tv_verifications. L'écriture exige un compte admin ou le jeton du script).
window.TV_CONFIG = {
  supabaseUrl: "https://rtygalgkixjttiezdcym.supabase.co",
  supabaseKey: "sb_publishable_BvcBt8lwp1wM5sD5_zn2rQ_R7ngt8-p",
  table: "tv_verifications",
};

(() => {
  const { supabaseUrl, supabaseKey, table } = window.TV_CONFIG;
  const base = `${supabaseUrl}/rest/v1/${table}`;
  const headers = { apikey: supabaseKey, Authorization: `Bearer ${supabaseKey}` };

  async function get(query, extra = {}) {
    const r = await fetch(`${base}?${query}`, { headers: { ...headers, ...extra }, cache: "no-store" });
    if (!r.ok && r.status !== 206) throw new Error("Supabase HTTP " + r.status);
    return r;
  }

  // Lignes de la table pour une liste d'id (par lots, pour garder des URL courtes).
  window.tvVerifsByIds = async function (ids, columns = "id,netflix_id,verifie_nc,disponible_nc,date_verification") {
    const out = {};
    for (let i = 0; i < ids.length; i += 60) {
      const list = ids.slice(i, i + 60).map((id) => `"${id}"`).join(",");
      const rows = await (await get(`select=${columns}&id=in.(${encodeURIComponent(list)})`)).json();
      for (const row of rows) out[row.id] = row;
    }
    return out;
  };

  // Nombre de lignes correspondant à un filtre, sans les télécharger.
  window.tvCount = async function (filter) {
    const r = await get(`select=id&${filter}`, { Prefer: "count=exact", "Range-Unit": "items", Range: "0-0" });
    const total = (r.headers.get("content-range") || "").split("/")[1];
    return total && total !== "*" ? +total : (await r.json()).length;
  };

  // Seulement les id correspondant à un filtre (pour les filtres « dispo / pas en NC »).
  window.tvIdsWhere = async function (filter) {
    const ids = new Set();
    for (let offset = 0; ; offset += 1000) {
      const rows = await (await get(`select=id&${filter}&order=id&limit=1000&offset=${offset}`)).json();
      rows.forEach((r) => ids.add(r.id));
      if (rows.length < 1000) return ids;
    }
  };

  // Date de la dernière vérification enregistrée.
  window.tvLastUpdate = async function () {
    const rows = await (await get("select=updated_at&order=updated_at.desc&limit=1")).json();
    return rows[0]?.updated_at || null;
  };

  // Toutes les lignes, colonnes choisies : réservé à verif.html, au moment de lancer une vérification.
  window.tvLoadAll = async function (columns) {
    const out = {};
    for (let offset = 0; ; offset += 1000) {
      const rows = await (await get(`select=${columns}&order=id&limit=1000&offset=${offset}`)).json();
      for (const row of rows) out[row.id] = row;
      if (rows.length < 1000) return out;
    }
  };
})();
