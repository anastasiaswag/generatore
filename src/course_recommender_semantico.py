"""
course_recommender_semantico.py  —  SkillPath AI
=================================================
Raccomandatore di corsi basato sulla somiglianza del TESTO: per ogni competenza
mancante confronta etichetta + descrizione ESCO con il testo di tutti i corsi
(titolo + tag + inizio descrizione) e restituisce i più simili.

Sostituisce CourseRecommender senza toccare l'app: recommend() accetta gli
stessi parametri e restituisce lo stesso formato. Differenze:
  - i corsi sono ordinati per somiglianza, non per rating;
  - min_rating di default è 0 (nessun filtro): il rating è solo un filtro;
  - `soglia` (default None) scarta i corsi meno simili; se nessuno la supera,
    la competenza resta con lista vuota;
  - `lingue` (default solo inglese) tiene solo i corsi nelle lingue indicate;
  - ogni corso ha in più i campi "similarita" e "lingua".

PREREQUISITO:
    python src/build_course_embeddings.py   → config/course_embeddings.npz

USO:
    from course_recommender_semantico import CourseRecommenderSemantico
    rec = CourseRecommenderSemantico()
    roadmap = rec.recommend(match_result["skill_gap"])

PROVA RAPIDA:
    python src/course_recommender_semantico.py --prova
"""

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_EMB = BASE_DIR / "config" / "course_embeddings.npz"
DEFAULT_SKILLS = BASE_DIR / "dataset" / "source_it" / "skills.json"


class CourseRecommenderSemantico:

    def __init__(self, emb_path: str | Path = DEFAULT_EMB,
                 skills_path: str | Path = DEFAULT_SKILLS):
        emb_path = Path(emb_path)
        if not emb_path.exists():
            raise FileNotFoundError(
                f"course_embeddings.npz non trovato: {emb_path}\n"
                f"  Esegui prima: python src/build_course_embeddings.py")
        dati = np.load(emb_path, allow_pickle=False)
        self._vettori = dati["vettori"]                       # (n_corsi, 768)
        self._corsi = [
            {"title": t, "platform": "Coursera", "url": u, "level": l,
             "rating": float(r), "provider": p}
            for t, u, r, l, p in zip(dati["title"].tolist(), dati["url"].tolist(),
                                     dati["rating"].tolist(), dati["level"].tolist(),
                                     dati["provider"].tolist())
        ]
        self._rating = dati["rating"]
        self._level = dati["level"]
        # Lingua di ogni corso (langdetect); assente negli indici vecchi
        self._lingua = dati["lingua"] if "lingua" in dati.files else None
        if self._lingua is not None:
            for c, l in zip(self._corsi, self._lingua.tolist()):
                c["lingua"] = l
        self.model_name = str(dati["modello"])

        # Etichetta e descrizione ESCO per id (le descrizioni non sono nel gap)
        with open(skills_path, encoding="utf-8") as f:
            raw = json.load(f)
        voci = raw.values() if isinstance(raw, dict) else raw
        self._esco = {v["id"]: v for v in voci if isinstance(v, dict) and "id" in v}

        self._model = None                      # caricato alla prima query
        self._cache_skill: dict[str, np.ndarray] = {}

    # ── Embedding delle competenze ────────────────────────────────────────────

    def testo_competenza(self, skill: dict) -> str:
        """Etichetta + descrizione ESCO. Se l'id non è in ESCO, usa ciò che c'è."""
        voce = self._esco.get(skill.get("id", ""), {})
        label = skill.get("label") or voce.get("label") or skill.get("id", "")
        descr = (skill.get("description") or voce.get("description") or "").strip()
        return f"{label}. {descr}" if descr else label

    def _embedding(self, skills: list[dict]) -> np.ndarray:
        """Un vettore per competenza (prefisso "query: "), con cache in memoria."""
        da_fare = [s for s in skills
                   if self._chiave(s) not in self._cache_skill]
        if da_fare:
            if self._model is None:
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                from sentence_transformers import SentenceTransformer
                self._model = SentenceTransformer(self.model_name, device="cpu")
            vettori = self._model.encode(
                [f"query: {self.testo_competenza(s)}" for s in da_fare],
                normalize_embeddings=True, convert_to_numpy=True)
            for s, v in zip(da_fare, vettori):
                self._cache_skill[self._chiave(s)] = v.astype(np.float32)
        return np.stack([self._cache_skill[self._chiave(s)] for s in skills])

    @staticmethod
    def _chiave(skill: dict) -> str:
        return skill.get("id") or skill.get("label", "")

    def similarita(self, skills: list[dict]) -> np.ndarray:
        """Matrice (n_skill, n_corsi) delle similarità con TUTTI i corsi."""
        return self._embedding(skills) @ self._vettori.T

    # ── API pubblica (stesso formato di CourseRecommender.recommend) ─────────

    def recommend(
        self,
        skill_gap:         list[dict],
        top_skills:        int = 5,
        courses_per_skill: int = 3,
        min_rating:        float = 0.0,
        level_filter:      str | None = None,
        soglia:            float | None = None,
        lingue:            tuple[str, ...] | None = ("en",),
    ) -> list[dict]:
        """
        Args:
            skill_gap:         skill mancanti da JobMatchingEngine.match()
            top_skills:        quante skill considerare (default 5)
            courses_per_skill: corsi per skill, i più simili (default 3)
            min_rating:        filtro opzionale sul rating (default 0 = nessuno)
            level_filter:      "beginner"|"intermediate"|"advanced"|None
            soglia:            somiglianza minima; None = nessuna soglia
            lingue:            codici ISO delle lingue ammesse (default solo
                               inglese); None = tutte le lingue

        Returns:
            Lista di dict {skill_id, skill_label, priority, priority_score,
            reuse_level, courses: [...], n_available}
        """
        skills = skill_gap[:top_skills]
        if not skills:
            return []

        # Filtri opzionali, uguali per tutte le competenze
        ammessi = np.ones(len(self._corsi), dtype=bool)
        if min_rating > 0:
            ammessi &= self._rating >= min_rating
        if level_filter:
            ammessi &= self._level == level_filter.lower()
        if lingue is not None:
            if self._lingua is None:
                raise ValueError(
                    "L'indice non contiene la lingua dei corsi: esegui "
                    "python src/build_course_embeddings.py --solo-lingua, "
                    "oppure passa lingue=None")
            ammessi &= np.isin(self._lingua, list(lingue))

        sim = self.similarita(skills)                     # (n_skill, n_corsi)
        result = []
        for skill, riga in zip(skills, sim):
            validi = ammessi.copy()
            if soglia is not None:
                validi &= riga >= soglia
            idx = np.flatnonzero(validi)
            ordine = idx[np.argsort(-riga[idx], kind="stable")]
            courses = [{**self._corsi[i], "similarita": round(float(riga[i]), 4)}
                       for i in ordine[:courses_per_skill]]
            skill_id = skill.get("id", "")
            result.append({
                "skill_id":       skill_id,
                "skill_label":    skill.get("label", skill_id),
                "priority":       skill.get("priority", 0),
                "priority_score": skill.get("priority_score", 0.0),
                "reuse_level":    skill.get("reuse_level", ""),
                "courses":        courses,
                "n_available":    int(len(idx)),
            })
        return result

    def coverage(self, skill_gap: list[dict], soglia: float | None = None) -> dict:
        """Quante skill del gap hanno almeno un corso (con soglia, se data)."""
        total = len(skill_gap)
        if soglia is None:
            covered = total if self._corsi else 0
        else:
            sim = self._embedding(skill_gap) @ self._vettori.T if total else []
            covered = int(sum((riga >= soglia).any() for riga in sim))
        return {"gap_size": total, "covered": covered,
                "not_covered": total - covered,
                "coverage_pct": round(covered / total * 100, 1) if total else 0.0}

    def stats(self) -> dict:
        return {"corsi_totali": len(self._corsi), "modello": self.model_name,
                "dimensione_vettori": int(self._vettori.shape[1])}


# ── Prova rapida ──────────────────────────────────────────────────────────────

PROVA = [
    "eseguire il debug di un software",
    "guidare un gruppo",
    "carne halal",
]


def _prova(k: int) -> None:
    t0 = time.perf_counter()
    rec = CourseRecommenderSemantico()
    t_load = time.perf_counter() - t0
    per_label = {}
    for v in rec._esco.values():
        per_label.setdefault(v.get("label", "").strip().lower(), v)
    gap = []
    for lab in PROVA:
        v = per_label.get(lab.lower())
        if v is None:
            print(f"  ! competenza non trovata in ESCO: {lab}")
            continue
        gap.append({"id": v["id"], "label": v["label"],
                    "reuse_level": v.get("reuse_level", "")})
    t1 = time.perf_counter()
    roadmap = rec.recommend(gap, top_skills=len(gap), courses_per_skill=k)
    t_rec = time.perf_counter() - t1
    print(f"\nIndice: {rec.stats()['corsi_totali']} corsi, caricato in {t_load:.1f} s;"
          f" raccomandazioni (con caricamento modello) in {t_rec:.1f} s")
    for item in roadmap:
        print(f"\n  {item['skill_label']}")
        for c in item["courses"]:
            print(f"    {c['similarita']:.3f}  {c['title'][:60]}  "
                  f"— {c['provider'][:30]}  ★{c['rating']:.1f}  [{c['level']}]")


def main() -> None:
    ap = argparse.ArgumentParser(description="Raccomandatore di corsi semantico")
    ap.add_argument("--prova", action="store_true",
                    help="Stampa i primi corsi per 3 competenze di esempio")
    ap.add_argument("-k", type=int, default=5)
    args = ap.parse_args()
    if args.prova:
        _prova(args.k)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
