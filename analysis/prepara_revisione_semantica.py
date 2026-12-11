"""
prepara_revisione_semantica.py  —  SkillPath AI
================================================
Prepara la revisione ALLA CIECA del raccomandatore semantico
(src/course_recommender_semantico.py).

Per ognuna delle 30 competenze di docs/revisione_corsi_pulito.md prende i 5
corsi in inglese più simili su tutto il catalogo, senza soglia, e:
  - divide a caso le competenze in 15 di SVILUPPO (per scegliere la soglia) e
    15 di TEST (per misurarla), con seme fisso;
  - scrive docs/revisione_semantica_sviluppo.md e docs/revisione_semantica_test.md
    nello stesso formato di revisione_corsi_pulito.md, SENZA punteggi e con i
    corsi in ordine casuale, così chi giudica non sa quale corso è primo;
  - riporta i giudizi già dati in revisione_corsi.md e revisione_corsi_pulito.md
    per le stesse coppie (competenza, titolo);
  - salva i punteggi in outputs/punteggi_semantici.csv, con il punteggio
    normalizzato (z) rispetto a tutti i corsi ammessi per quella competenza.

Non sovrascrive file esistenti: se uno dei file di uscita c'è già, si ferma.

Uso (dalla radice del progetto):
    .venv\\Scripts\\python analysis/prepara_revisione_semantica.py
"""

import argparse
import csv
import json
import random
import re
import sys
from pathlib import Path

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR / "src"))
from build_course_index import load_csv, parse_skills          # noqa: E402
from course_recommender_semantico import CourseRecommenderSemantico  # noqa: E402

REVISIONE_PULITO = BASE_DIR / "docs" / "revisione_corsi_pulito.md"
REVISIONE_ORIG = BASE_DIR / "docs" / "revisione_corsi.md"
INDICE_CAMPIONE = BASE_DIR / "config" / "course_index.json"
SEME_CAMPIONE = 42          # seme con cui è stato estratto il campione originale


def leggi_giudizi(path: Path) -> dict[tuple[str, str], str]:
    """(etichetta competenza, titolo corso) → S/P/N, come in rivedi_corsi.py."""
    giudizi, comp = {}, None
    for riga in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^## \d+\. (.+)$", riga)
        if m:
            comp = m.group(1).strip()
            continue
        m = re.match(r"^- \[([SPN])\] \*\*(.+?)\*\*", riga)
        if m and comp:
            giudizi[(comp, m.group(2).strip())] = m.group(1)
    return giudizi


def competenze_campione(n_attese: int = 30) -> list[str]:
    """
    I 30 id ESCO di revisione_corsi_pulito.md, ricostruiti come li ha estratti
    rivedi_corsi.py (random.sample con seme 42 sulle chiavi ordinate di
    course_index.json). Si controlla che le etichette coincidano con il file.
    """
    chiavi = sorted(json.loads(INDICE_CAMPIONE.read_text(encoding="utf-8")).keys())
    return random.Random(SEME_CAMPIONE).sample(chiavi, n_attese)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seme", type=int, default=2026,
                    help="Seme per la divisione sviluppo/test e l'ordine dei corsi")
    ap.add_argument("--k", type=int, default=5, help="Corsi per competenza")
    ap.add_argument("--lingue", nargs="+", default=["en"])
    args = ap.parse_args()

    out_div = BASE_DIR / "outputs" / "divisione_competenze_semantica.json"
    out_csv = BASE_DIR / "outputs" / "punteggi_semantici.csv"
    out_md = {g: BASE_DIR / "docs" / f"revisione_semantica_{g}.md"
              for g in ("sviluppo", "test")}
    esistenti = [p for p in [out_div, out_csv, *out_md.values()] if p.exists()]
    if esistenti:
        sys.exit("Questi file esistono già e non vengono sovrascritti:\n  "
                 + "\n  ".join(str(p) for p in esistenti))

    rec = CourseRecommenderSemantico()

    # ── 1. Le 30 competenze, verificate contro revisione_corsi_pulito.md ──────
    ids = competenze_campione()
    etichette_md = re.findall(r"^## \d+\. (.+)$",
                              REVISIONE_PULITO.read_text(encoding="utf-8"), re.M)
    etichette_id = [rec._esco[i]["label"] for i in ids]
    if [e.strip() for e in etichette_md] != etichette_id:
        sys.exit("Le competenze ricostruite non coincidono con "
                 "revisione_corsi_pulito.md: controllare il campionamento.")
    numero_orig = {i: n for n, i in enumerate(ids, 1)}

    # ── 2. Divisione sviluppo / test ──────────────────────────────────────────
    rng = random.Random(args.seme)
    sviluppo = set(rng.sample(ids, len(ids) // 2))
    gruppi = {"sviluppo": [i for i in ids if i in sviluppo],
              "test":     [i for i in ids if i not in sviluppo]}

    # ── 3. Corsi più simili e punteggi ────────────────────────────────────────
    gap = [{"id": i, "label": rec._esco[i]["label"]} for i in ids]
    roadmap = rec.recommend(gap, top_skills=len(gap), courses_per_skill=args.k,
                            soglia=None, lingue=tuple(args.lingue))
    sim = rec.similarita(gap)
    ammessi = np.isin(rec._lingua, args.lingue)
    per_id = {item["skill_id"]: item for item in roadmap}

    # Tag dei corsi, per mostrarli come nella revisione precedente
    tag_per_url = {r.get("Course URL", "").strip(): parse_skills(r.get("Skills", ""))
                   for r in load_csv(BASE_DIR / "config" / "Coursera.csv")}

    g_orig, g_pulito = leggi_giudizi(REVISIONE_ORIG), leggi_giudizi(REVISIONE_PULITO)
    giudizi = {**g_orig, **g_pulito}
    # Coppie giudicate in modo diverso nei due file: casella lasciata vuota
    conflitti = {k for k in g_orig if k in g_pulito and g_orig[k] != g_pulito[k]}

    righe_csv, conteggi = [], {}
    for gruppo, lista in gruppi.items():
        md = [
            "# Revisione alla cieca del raccomandatore semantico — "
            f"competenze di {gruppo.upper()}",
            "",
            f"{len(lista)} delle 30 competenze di `revisione_corsi_pulito.md` "
            f"(divisione casuale con seme {args.seme}). Per ogni competenza, i "
            f"{args.k} corsi in inglese più simili per testo, senza soglia, "
            "**in ordine casuale**: l'ordine non dice quale corso il sistema "
            "ritiene migliore.",
            "",
            "## Come compilare",
            "",
            "Per ogni corso, sostituisci `[ ]` con uno di:",
            "",
            "- `[S]` **pertinente** — il corso insegna davvero quella competenza",
            "- `[P]` **parziale** — attinente all'area ma non alla competenza",
            "- `[N]` **non pertinente** — non c'entra",
            "",
            "Le caselle già compilate riportano il giudizio dato in "
            "`revisione_corsi.md` o `revisione_corsi_pulito.md` per la stessa "
            "coppia (competenza, corso). Non guardare `outputs/punteggi_semantici.csv` "
            "prima di aver finito.",
            "",
            "---",
            "",
        ]
        nuovi = riportati = 0
        for n, sid in enumerate(lista, 1):
            voce = rec._esco[sid]
            etich = voce["label"]
            descr = (voce.get("description") or "")[:400].strip()
            md.append(f"## {n}. {etich}")
            md.append("")
            if descr:
                md += [f"> {descr}", ""]
            corsi = per_id[sid]["courses"]
            riga_sim = sim[ids.index(sid)][ammessi]   # tutti i corsi ammessi
            media, dev = float(riga_sim.mean()), float(riga_sim.std())
            for rango, c in enumerate(corsi, 1):
                g_prec = giudizi.get((etich, c["title"]), "")
                if (etich, c["title"]) in conflitti:
                    g_prec = ""
                righe_csv.append({
                    "gruppo": gruppo, "n_nel_file": n,
                    "n_revisione_pulito": numero_orig[sid],
                    "esco_id": sid, "competenza": etich,
                    "rango": rango, "titolo": c["title"],
                    "fornitore": c["provider"], "url": c["url"],
                    "lingua": c.get("lingua", ""), "livello": c["level"],
                    "rating": c["rating"],
                    "similarita": f"{c['similarita']:.4f}",
                    "z_similarita": f"{(c['similarita'] - media) / dev:.3f}",
                    "media_tutti_corsi": f"{media:.4f}",
                    "devst_tutti_corsi": f"{dev:.4f}",
                    "giudizio_precedente": g_prec,
                })
            for c in rng.sample(corsi, len(corsi)):       # ordine casuale
                g_prec = giudizi.get((etich, c["title"]), " ")
                if (etich, c["title"]) in conflitti:
                    g_prec = " "
                if g_prec.strip():
                    riportati += 1
                else:
                    nuovi += 1
                tag = tag_per_url.get(c["url"], [])
                tag_txt = ", ".join(tag[:6]) + (" …" if len(tag) > 6 else "")
                md.append(f"- [{g_prec}] **{c['title']}** — {c['provider']}  ")
                md.append(f"      tag «{tag_txt}» · livello {c['level']}")
            md.append("")
        md += [
            "---",
            "",
            "## Esito",
            "",
            "| indicatore | valore |",
            "|---|---|",
            "| corsi giudicati | |",
            "| pertinenti (S) | |",
            "| parziali (P) | |",
            "| non pertinenti (N) | |",
            "| competenze con almeno un corso pertinente | |",
            "",
        ]
        out_md[gruppo].write_text("\n".join(md), encoding="utf-8")
        conteggi[gruppo] = {"competenze": len(lista), "coppie": nuovi + riportati,
                            "giudizi_riportati": riportati, "giudizi_nuovi": nuovi}

    out_div.write_text(json.dumps({
        "seme": args.seme,
        "origine": "30 competenze di docs/revisione_corsi_pulito.md "
                   "(random.sample seme 42 su config/course_index.json)",
        "sviluppo": [{"id": i, "label": rec._esco[i]["label"],
                      "n_revisione_pulito": numero_orig[i]} for i in gruppi["sviluppo"]],
        "test": [{"id": i, "label": rec._esco[i]["label"],
                  "n_revisione_pulito": numero_orig[i]} for i in gruppi["test"]],
        "conteggi": conteggi,
        "lingue": args.lingue, "corsi_per_competenza": args.k,
        "conflitti_giudizi_precedenti": len(conflitti),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(righe_csv[0]))
        w.writeheader()
        w.writerows(righe_csv)

    for g, c in conteggi.items():
        print(f"{g:9s} competenze {c['competenze']}, coppie {c['coppie']}, "
              f"giudizi già dati {c['giudizi_riportati']}, nuovi {c['giudizi_nuovi']}")
    print(f"Conflitti tra i giudizi precedenti: {len(conflitti)}")
    print("Scritti:", *(str(p.relative_to(BASE_DIR)) for p in
                        [out_div, out_csv, *out_md.values()]), sep="\n  ")


if __name__ == "__main__":
    main()
