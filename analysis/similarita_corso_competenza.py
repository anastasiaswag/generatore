"""
similarita_corso_competenza.py  —  SkillPath AI
================================================
Misura se la similarità tra il TESTO del corso (titolo + tag + inizio della
descrizione) e la competenza ESCO (etichetta + descrizione) separa i corsi
giudicati pertinenti [S] da quelli non pertinenti [N] nelle revisioni manuali.

Uso (dalla radice del progetto):
    .venv\\Scripts\\python analysis/similarita_corso_competenza.py
    .venv\\Scripts\\python analysis/similarita_corso_competenza.py \\
        --giudizi docs/revisione_corsi.md docs/revisione_corsi_pulito.md \\
        --bootstrap 5000 --seme 0

Scrive outputs/similarita_corso_competenza.json (riassunto) e
outputs/similarita_corso_competenza_coppie.csv (una riga per coppia).
"""

import argparse
import csv
import json
import os
import random
import re
import sys
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if not (BASE_DIR / "src").exists():          # lanciato da fuori dal progetto
    BASE_DIR = Path.cwd()
sys.path.insert(0, str(BASE_DIR / "src"))
from build_course_index import load_csv, parse_skills  # noqa: E402

MODELLO = "intfloat/multilingual-e5-base"
MAX_DESCR = 500
_URL_RE = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)


# ── Lettura dei giudizi ───────────────────────────────────────────────────────

def leggi_giudizi(path: Path) -> list[dict]:
    """Una riga per corso giudicato, con competenza, descrizione e punteggio."""
    out, comp, descr = [], None, ""
    righe = path.read_text(encoding="utf-8").splitlines()
    for i, riga in enumerate(righe):
        m = re.match(r"^## \d+\. (.+)$", riga)
        if m:
            comp, descr = m.group(1).strip(), ""
            continue
        if comp and riga.startswith("> ") and not descr:
            descr = riga[2:].strip()
            continue
        m = re.match(r"^- \[([SPN])\] \*\*(.+?)\*\* — (.+?)\s*$", riga)
        if m and comp:
            dettagli = righe[i + 1] if i + 1 < len(righe) else ""
            t = re.search(r"tag «(.+?)»", dettagli)
            p = re.search(r"punteggio tag↔competenza ([\d.]+)", dettagli)
            out.append({
                "competenza": comp, "descr_comp": descr,
                "giudizio": m.group(1), "titolo": m.group(2).strip(),
                "universita": m.group(3).strip(),
                "tag_indice": t.group(1) if t else "",
                "punteggio_tag": float(p.group(1)) if p else None,
            })
    return out


def unisci(file_giudizi: list[Path]) -> tuple[list[dict], list[dict]]:
    """
    Una coppia (competenza, corso) può comparire in più file: va contata una
    volta sola. Se i giudizi coincidono la coppia è tenuta, se no finisce
    tra i disaccordi ed è esclusa dall'analisi principale.
    Il punteggio del tag è quello dell'ULTIMO file in cui la coppia compare.
    """
    coppie: dict[tuple[str, str], dict] = {}
    for f in file_giudizi:
        for r in leggi_giudizi(f):
            k = (r["competenza"], r["titolo"])
            if k not in coppie:
                coppie[k] = {**r, "giudizi": {f.name: r["giudizio"]}}
            else:
                coppie[k]["giudizi"][f.name] = r["giudizio"]
                if r["punteggio_tag"] is not None:
                    coppie[k]["punteggio_tag"] = r["punteggio_tag"]
                    coppie[k]["tag_indice"] = r["tag_indice"]
    concordi, disaccordi = [], []
    for c in coppie.values():
        valori = set(c["giudizi"].values())
        c["giudizio"] = valori.pop() if len(valori) == 1 else "?"
        (concordi if c["giudizio"] != "?" else disaccordi).append(c)
    return concordi, disaccordi


# ── Testi ─────────────────────────────────────────────────────────────────────

def pulisci_descrizione(testo: str) -> str:
    testo = re.sub(r"\s+", " ", _URL_RE.sub("", testo or "")).strip()
    if len(testo) > MAX_DESCR:
        testo = testo[:MAX_DESCR].rsplit(" ", 1)[0]
    return testo


def testo_corso(riga_csv: dict) -> str:
    tag = parse_skills(riga_csv.get("Skills", ""))
    parti = [riga_csv["Course Name"].strip()]
    if tag:
        parti.append(", ".join(tag))
    descr = pulisci_descrizione(riga_csv.get("Course Description", ""))
    if descr:
        parti.append(descr)
    return ". ".join(parti)


# ── Statistiche ───────────────────────────────────────────────────────────────

def auc(pos: list[float], neg: list[float]) -> float:
    """P(punteggio di un positivo > di un negativo), pareggi contati 1/2."""
    if not pos or not neg:
        return float("nan")
    vinte = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return vinte / (len(pos) * len(neg))


def auc_di(righe, chiave, positivi, negativi):
    pos = [r[chiave] for r in righe if r["giudizio"] in positivi]
    neg = [r[chiave] for r in righe if r["giudizio"] in negativi]
    return auc(pos, neg)


def bootstrap_per_competenza(righe, chiavi, positivi, negativi,
                             n=5000, seme=0):
    """
    Ricampiona le COMPETENZE (non i singoli corsi): i corsi della stessa
    competenza non sono indipendenti tra loro. Ritorna gli intervalli al 95%
    per ogni chiave e per la differenza chiavi[0] - chiavi[1].
    """
    rng = random.Random(seme)
    gruppi: dict[str, list[dict]] = {}
    for r in righe:
        gruppi.setdefault(r["competenza"], []).append(r)
    nomi = list(gruppi)
    campioni = {k: [] for k in chiavi}
    diff = []
    for _ in range(n):
        estratte = [r for g in rng.choices(nomi, k=len(nomi)) for r in gruppi[g]]
        valori = [auc_di(estratte, k, positivi, negativi) for k in chiavi]
        if any(v != v for v in valori):      # nan: mancano S o N
            continue
        for k, v in zip(chiavi, valori):
            campioni[k].append(v)
        if len(chiavi) == 2:
            diff.append(valori[0] - valori[1])

    def ic(xs):
        xs = sorted(xs)
        return xs[int(0.025 * len(xs))], xs[int(0.975 * len(xs)) - 1]

    return {k: ic(v) for k, v in campioni.items()}, (ic(diff) if diff else None)


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--giudizi", nargs="+", default=[
        "docs/revisione_corsi.md", "docs/revisione_corsi_pulito.md"])
    ap.add_argument("--csv", default="config/Coursera.csv")
    ap.add_argument("--out-json", default="outputs/similarita_corso_competenza.json",
                    help="Riassunto: conteggi, medie, AUC con intervalli")
    ap.add_argument("--out-csv",
                    default="outputs/similarita_corso_competenza_coppie.csv",
                    help="Tabella per coppia (giudizio, similarità, punteggio tag)")
    ap.add_argument("--bootstrap", type=int, default=5000,
                    help="Ripetizioni del bootstrap (almeno 1000)")
    ap.add_argument("--seme", type=int, default=0)
    args = ap.parse_args()
    if args.bootstrap < 1000:
        ap.error("--bootstrap deve essere almeno 1000")

    file_giudizi = [BASE_DIR / g for g in args.giudizi]
    lette = {f.name: len(leggi_giudizi(f)) for f in file_giudizi}
    concordi, disaccordi = unisci(file_giudizi)
    n_uniche = len(concordi) + len(disaccordi)
    print("Giudizi letti: " + ", ".join(f"{k} = {v}" for k, v in lette.items()))
    print(f"Coppie (competenza, corso) uniche: {n_uniche}"
          f"  — doppioni tolti: {sum(lette.values()) - n_uniche}"
          f"  — giudizi in disaccordo tra i file: {len(disaccordi)}")
    for d in disaccordi:
        print(f"   ! {d['competenza'][:45]} | {d['titolo'][:45]} | {d['giudizi']}")

    # Abbinamento al CSV: prima per (titolo, università), poi per solo titolo
    righe_csv = load_csv(BASE_DIR / args.csv)
    per_tit_uni, per_tit = {}, {}
    for r in righe_csv:
        t = r["Course Name"].strip()
        per_tit_uni.setdefault((t, r["University"].strip()), r)
        per_tit.setdefault(t, []).append(r)
    righe, mancanti = [], []
    for c in concordi:
        r = per_tit_uni.get((c["titolo"], c["universita"]))
        if r is None and len(per_tit.get(c["titolo"], [])) == 1:
            r = per_tit[c["titolo"]][0]
        if r is None:
            mancanti.append(c)
            continue
        c["testo_corso"] = testo_corso(r)
        c["testo_comp"] = f"{c['competenza']}. {c['descr_comp']}".strip(". ")
        righe.append(c)
    print(f"Corsi trovati nel CSV: {len(righe)}  — non trovati: {len(mancanti)}")
    for m in mancanti:
        print(f"   ? {m['titolo']} — {m['universita']}")

    # Embedding: competenza = query, corso = passage (come semantic_mapper.py)
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from sentence_transformers import SentenceTransformer
    modello = SentenceTransformer(MODELLO, device="cpu")
    e_comp = modello.encode([f"query: {r['testo_comp']}" for r in righe],
                            normalize_embeddings=True, batch_size=16)
    e_cors = modello.encode([f"passage: {r['testo_corso']}" for r in righe],
                            normalize_embeddings=True, batch_size=16)
    for r, a, b in zip(righe, e_comp, e_cors):
        r["similarita"] = float((a * b).sum())

    conta = {g: sum(r["giudizio"] == g for r in righe) for g in "SPN"}
    comp_con_s_n = {r["competenza"] for r in righe if r["giudizio"] == "S"} & \
                   {r["competenza"] for r in righe if r["giudizio"] == "N"}
    print(f"\nGiudizi usati: S={conta['S']}  P={conta['P']}  N={conta['N']}"
          f"  (competenze: {len({r['competenza'] for r in righe})})")

    def media(g, k):
        xs = [r[k] for r in righe if r["giudizio"] == g and r[k] is not None]
        return sum(xs) / len(xs) if xs else float("nan")

    print("\nMedia per giudizio      similarità testo   punteggio tag")
    for g in "SPN":
        print(f"   {g}                    {media(g, 'similarita'):.3f}"
              f"              {media(g, 'punteggio_tag'):.3f}")

    # Tre confronti. Il punteggio del tag (esco_match_score) è quello scritto
    # nei file di revisione, arrotondato a 3 decimali.
    con_tag = [r for r in righe if r["punteggio_tag"] is not None]
    confronti = {}
    for nome, pos, neg in [("S contro resto", "S", "PN"),
                           ("S+P contro N", "SP", "N"),
                           ("S contro N", "S", "N")]:
        sotto = [r for r in con_tag if r["giudizio"] in pos + neg]
        a_sim = auc_di(sotto, "similarita", pos, neg)
        a_tag = auc_di(sotto, "punteggio_tag", pos, neg)
        ic, ic_diff = bootstrap_per_competenza(
            sotto, ["similarita", "punteggio_tag"], pos, neg,
            n=args.bootstrap, seme=args.seme)
        confronti[nome] = {
            "positivi": len([r for r in sotto if r["giudizio"] in pos]),
            "negativi": len([r for r in sotto if r["giudizio"] in neg]),
            "auc_similarita_testo": round(a_sim, 4),
            "ic95_similarita_testo": [round(x, 4) for x in ic["similarita"]],
            "auc_esco_match_score": round(a_tag, 4),
            "ic95_esco_match_score": [round(x, 4) for x in ic["punteggio_tag"]],
            "differenza": round(a_sim - a_tag, 4),
            "ic95_differenza": [round(x, 4) for x in ic_diff],
        }
        print(f"\nAUC {nome}  ({confronti[nome]['positivi']} contro "
              f"{confronti[nome]['negativi']})  [IC 95% bootstrap per competenza]")
        print(f"   similarità testo:  {a_sim:.3f}  "
              f"[{ic['similarita'][0]:.3f} – {ic['similarita'][1]:.3f}]")
        print(f"   esco_match_score:  {a_tag:.3f}  "
              f"[{ic['punteggio_tag'][0]:.3f} – {ic['punteggio_tag'][1]:.3f}]")
        print(f"   differenza:        {a_sim - a_tag:+.3f}  "
              f"[{ic_diff[0]:+.3f} – {ic_diff[1]:+.3f}]")

    # Dentro la stessa competenza: il corso S ha più similarità dei corsi N?
    vinte = tot = 0
    for comp in comp_con_s_n:
        s = [r["similarita"] for r in righe if r["competenza"] == comp and r["giudizio"] == "S"]
        n = [r["similarita"] for r in righe if r["competenza"] == comp and r["giudizio"] == "N"]
        for x in s:
            for y in n:
                tot += 1
                vinte += (x > y) + 0.5 * (x == y)
    print(f"\nConfronti S-N nella stessa competenza: {tot} "
          f"(competenze con sia S sia N: {len(comp_con_s_n)})"
          + (f" — S più simile in {vinte:g} su {tot}" if tot else ""))

    riassunto = {
        "data": date.today().isoformat(),
        "modello": MODELLO,
        "file_giudizi": [str(g) for g in args.giudizi],
        "giudizi_letti": lette,
        "coppie_uniche": n_uniche,
        "doppioni_tolti": sum(lette.values()) - n_uniche,
        "coppie_in_disaccordo": len(disaccordi),
        "coppie_non_trovate_nel_csv": len(mancanti),
        "coppie_usate": len(righe),
        "conteggi": conta,
        "competenze": len({r["competenza"] for r in righe}),
        "medie": {g: {"similarita_testo": round(media(g, "similarita"), 4),
                      "esco_match_score": round(media(g, "punteggio_tag"), 4)}
                  for g in "SPN"},
        "bootstrap": {"ripetizioni": args.bootstrap, "seme": args.seme,
                      "unita": "competenza"},
        "confronti": confronti,
        "stessa_competenza_S_contro_N": {
            "competenze": len(comp_con_s_n), "confronti": tot,
            "S_piu_simile": vinte},
    }
    out_json = BASE_DIR / args.out_json
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(riassunto, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(f"\nRiassunto scritto in {args.out_json}")

    campi = ["competenza", "titolo", "universita", "giudizio", "similarita",
             "punteggio_tag", "tag_indice", "testo_corso"]
    with open(BASE_DIR / args.out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campi, extrasaction="ignore")
        w.writeheader()
        for r in sorted(righe, key=lambda r: -r["similarita"]):
            w.writerow({**r, "similarita": f"{r['similarita']:.4f}"})
    print(f"Tabella scritta in {args.out_csv}")


if __name__ == "__main__":
    main()
