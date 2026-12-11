"""
build_course_embeddings.py  —  SkillPath AI
============================================
Costruisce config/course_embeddings.npz: un vettore per ogni corso Coursera,
usato da course_recommender_semantico.py per cercare i corsi più simili a una
competenza ESCO.

Testo del corso = titolo + tag puliti + primi 500 caratteri della descrizione
senza URL: lo stesso formato di analysis/similarita_corso_competenza.py, su cui
è stata misurata la capacità di separare i corsi pertinenti.

Uso (dalla radice del progetto, solo CPU):
    python src/build_course_embeddings.py
    python src/build_course_embeddings.py --csv config/Coursera.csv --out config/course_embeddings.npz
    python src/build_course_embeddings.py --solo-lingua   # aggiunge la lingua, vettori invariati

La lingua di ogni corso (campo "lingua") è ricavata con langdetect da titolo e
descrizione: serve al raccomandatore per tenere solo i corsi nelle lingue ammesse.
"""

import argparse
import os
import re
import time
from collections import Counter
from pathlib import Path

import numpy as np

from build_course_index import _safe_float, load_csv, normalize_level, parse_skills

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CSV = BASE_DIR / "config" / "Coursera.csv"
DEFAULT_OUT = BASE_DIR / "config" / "course_embeddings.npz"
MODELLO = "intfloat/multilingual-e5-base"
MAX_DESCR = 500
_URL_RE = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)


def pulisci_descrizione(testo: str, max_car: int = MAX_DESCR) -> str:
    """Toglie gli URL e taglia a max_car caratteri sull'ultima parola intera."""
    testo = re.sub(r"\s+", " ", _URL_RE.sub("", testo or "")).strip()
    if len(testo) > max_car:
        testo = testo[:max_car].rsplit(" ", 1)[0]
    return testo


def testo_corso(riga_csv: dict) -> str:
    """Titolo. tag1, tag2, ... . descrizione (stesso formato dell'analisi)."""
    tag = parse_skills(riga_csv.get("Skills", ""))
    parti = [riga_csv["Course Name"].strip()]
    if tag:
        parti.append(", ".join(tag))
    descr = pulisci_descrizione(riga_csv.get("Course Description", ""))
    if descr:
        parti.append(descr)
    return ". ".join(parti)


def rileva_lingua(riga_csv: dict) -> str:
    """
    Lingua del corso (codice ISO 639-1, es. "en", "es") ricavata da titolo e
    descrizione completa, senza URL. langdetect è probabilistico: il seme
    fisso rende il risultato ripetibile. "?" se il testo è vuoto.
    """
    from langdetect import DetectorFactory, LangDetectException, detect
    DetectorFactory.seed = 0
    testo = f"{riga_csv['Course Name']}. {riga_csv.get('Course Description', '')}"
    # � compare dove il CSV non era UTF-8 valido (letto con errors="replace")
    testo = re.sub(r"\s+", " ", _URL_RE.sub("", testo).replace("�", "")).strip()
    try:
        return detect(testo)
    except LangDetectException:
        return "?"


def carica_corsi(csv_path: Path) -> tuple[list[dict], list[dict]]:
    """Righe del CSV con un corso per URL (alcune righe sono ripetute)."""
    righe = load_csv(csv_path)
    corsi, uniche, visti = [], [], set()
    for r in righe:
        url = r.get("Course URL", "").strip()
        chiave = url or r["Course Name"].strip()
        if chiave in visti:
            continue
        visti.add(chiave)
        uniche.append(r)
        corsi.append({
            "title":    r["Course Name"].strip(),
            "url":      url,
            "rating":   _safe_float(r.get("Course Rating", "0")),
            "level":    normalize_level(r.get("Difficulty Level", "")),
            "provider": r.get("University", "").strip(),
            "lingua":   rileva_lingua(r),
        })
    print(f"[course_embeddings] {len(righe)} righe nel CSV → {len(corsi)} corsi unici")
    return corsi, uniche


def aggiungi_lingua(csv_path: Path, npz_path: Path) -> dict:
    """
    Aggiunge (o aggiorna) la lingua dei corsi in un .npz già costruito, senza
    ricalcolare i vettori. Controlla che i corsi siano gli stessi e nello
    stesso ordine, confrontando gli URL.
    """
    corsi, _ = carica_corsi(csv_path)
    dati = dict(np.load(npz_path, allow_pickle=False))
    if dati["url"].tolist() != [c["url"] for c in corsi]:
        raise SystemExit("[course_embeddings] Il CSV non corrisponde all'indice: "
                         "ricostruiscilo con python src/build_course_embeddings.py")
    dati["lingua"] = np.array([c["lingua"] for c in corsi])
    # Scrive prima su un file temporaneo: se si interrompe, l'indice resta intatto
    tmp = npz_path.with_name(npz_path.stem + "_tmp.npz")
    np.savez_compressed(tmp, **dati)
    os.replace(tmp, npz_path)
    conta = Counter(c["lingua"] for c in corsi)
    print(f"[course_embeddings] Lingue: {dict(conta.most_common())}")
    print(f"[course_embeddings] Aggiornato {npz_path} (vettori invariati)")
    return dict(conta)


def build(csv_path: Path, out_path: Path, batch_size: int = 32) -> dict:
    t0 = time.perf_counter()
    corsi, uniche = carica_corsi(csv_path)
    testi = [testo_corso(r) for r in uniche]

    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from sentence_transformers import SentenceTransformer
    modello = SentenceTransformer(MODELLO, device="cpu")
    t1 = time.perf_counter()
    vettori = modello.encode(
        [f"passage: {t}" for t in testi],
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=True,
        convert_to_numpy=True,
    ).astype(np.float32)
    t_enc = time.perf_counter() - t1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_path,
        vettori=vettori,
        title=np.array([c["title"] for c in corsi]),
        url=np.array([c["url"] for c in corsi]),
        rating=np.array([c["rating"] for c in corsi], dtype=np.float32),
        level=np.array([c["level"] for c in corsi]),
        provider=np.array([c["provider"] for c in corsi]),
        lingua=np.array([c["lingua"] for c in corsi]),
        modello=np.array(MODELLO),
        prefisso=np.array("passage: "),
        max_descr=np.array(MAX_DESCR),
    )
    t_tot = time.perf_counter() - t0
    peso_mb = out_path.stat().st_size / 1024 / 1024
    print(f"[course_embeddings] Vettori: {vettori.shape}  — embedding {t_enc:.1f} s,"
          f" totale {t_tot:.1f} s")
    print(f"[course_embeddings] Salvato {out_path}  ({peso_mb:.1f} MB)")
    return {"corsi": len(corsi), "secondi_embedding": t_enc,
            "secondi_totali": t_tot, "peso_mb": peso_mb}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=str(DEFAULT_CSV))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--solo-lingua", action="store_true",
                    help="Aggiunge solo la lingua a un indice esistente, "
                         "senza ricalcolare i vettori")
    args = ap.parse_args()
    if args.solo_lingua:
        aggiungi_lingua(Path(args.csv), Path(args.out))
    else:
        build(Path(args.csv), Path(args.out), args.batch_size)


if __name__ == "__main__":
    main()
