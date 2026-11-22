"""Gate « simulateur fidèle » (TF-2772) — la quinzième discipline devient oracle exécutable.

Convention documentée dans `../../docs/run-playbook.md` § « Produit livrable — disciplines de
production » : un fournisseur simulé ne produit jamais un format plus propre que son homologue
réel. Ses sorties se comparent à des échantillons réels anonymisés, champ par champ.

MESURE FONDATRICE (Produit-12, RS-43, 22/11/2026) : le mail simulé écrivait une date ISO là où OVH
rend l'en-tête ``Date`` au format RFC 2822, et la statistique des mails reçus valait 0 en
production alors que les tests passaient. Le test de la règle d'échange interne prenait un
collègue du domaine de la boîte quand l'agence en a deux : 41 brouillons sur 188 sont partis vers
des collègues.

Convention de fichiers. Un simulateur est un module Python hors tests dont le nom porte
``simule``, ``simulated``, ``simulateur``, ``fake``, ``fictif``, ``mock`` ou ``stub``
(``mail_simule.py`` simule le fournisseur ``mail``). Dans un dossier ``echantillons_reels``
(ou ``echantillons-reels``), le produit dépose

- ``<fournisseur>.reel.json`` : des échantillons RÉELS anonymisés de l'homologue (une liste
  d'objets, ou ``{"echantillons": [...]}``) ;
- ``<fournisseur>.simule.json`` : les sorties que le simulateur donne sur les mêmes champs, écrites
  par la recette du produit.

Le gate relève

- S1 : un simulateur sans échantillon réel ;
- S2 : un échantillon réel sans les sorties du simulateur ;
- S3 : un format que le simulateur produit et que le réel ne produit pas (date ISO contre
  RFC 2822) ;
- S4 : un format que le réel produit et que le simulateur ne produit jamais ;
- S5 : un champ présent d'un côté seulement ;
- S6 : moins de domaines d'adresses côté simulateur que côté réel (le collègue d'un seul domaine) ;
- S7 : un échantillon réel dont des adresses ne sont pas anonymisées (domaine non réservé).

Ce que le gate ne juge pas (``non_juge``) : les valeurs (seul le FORMAT est comparé), la justesse de
l'anonymisation au-delà des adresses, la représentativité des échantillons (un format absent des
échantillons reste invisible), et un simulateur dont le nom ne porte aucun des mots ci-dessus.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from conductor.contracts import GateVerdict

_PARTIES_EXCLUES = frozenset(
    {
        "test", "tests", "migrations", "node_modules", ".venv", "venv", "vendor", "dist",
        "build", "__pycache__", ".git", "site-packages", ".mypy_cache", ".pytest_cache",
    }
)
_DOSSIERS_D_ECHANTILLONS = ("echantillons_reels", "echantillons-reels")
_GATE_ENTIER = "gate entier"

# Le mot qui fait d'un module un simulateur, et ce qu'il faut en retirer pour nommer le fournisseur.
_MOT_SIMULATEUR = r"(?:simul[ée]\w*|simulated|simulateur|fake|fictif|mock|stub)"
_NOM_SIMULATEUR = re.compile(rf"(?i)(?:^|_){_MOT_SIMULATEUR}(?:_|\d|$)")
_RETRAIT_SIMULATEUR = re.compile(rf"(?i)(?:^|_){_MOT_SIMULATEUR}(?:_|$)")

# --- Formats : la signature d'une valeur ----------------------------------------------------

_ISO = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_RFC2822 = re.compile(
    r"^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun),\s*)?\d{1,2}\s+"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{2,4}\s+\d{2}:\d{2}(?::\d{2})?"
    r"(?:\s*(?:[+-]\d{4}|[A-Z]{1,5}))?(?:\s*\([^)]*\))?$"
)
_ADRESSE_NOMMEE = re.compile(r"^.*<[^@\s<>]+@[^@\s<>]+>\s*$")
_ADRESSE = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_URL = re.compile(r"^https?://\S+$")
_DOMAINE_RESERVE = re.compile(
    r"(?i)(?:^|\.)(?:example(?:\.(?:com|org|net))?|invalid|test|localhost)$"
)

_REMEDES = {
    "S1": (
        "déposer dans `echantillons_reels/` un `<fournisseur>.reel.json` : des échantillons "
        "réels anonymisés de l'homologue, avec chaque variante de format que la production a vue"
    ),
    "S2": (
        "faire écrire par la recette du produit le `<fournisseur>.simule.json` : ce que le "
        "simulateur rend sur les mêmes champs que l'échantillon réel"
    ),
    "S3": (
        "faire produire au simulateur le format du réel (celui de l'échantillon), jamais une "
        "forme plus propre : les tests passeraient sur un format que la production ne verra pas"
    ),
    "S4": (
        "faire produire au simulateur chaque variante vue dans le réel (champ vide, forme avec "
        "nom, fuseau), sinon aucun test ne l'éprouve"
    ),
    "S5": "aligner les champs du simulateur sur ceux du réel : ni champ en moins, ni champ inventé",
    "S6": (
        "faire couvrir au simulateur autant de domaines que le réel (une agence en porte "
        "plusieurs) : la règle d'échange interne se teste sur le collègue d'un AUTRE domaine"
    ),
    "S7": (
        "anonymiser les adresses de l'échantillon en gardant leur forme et le nombre de domaines "
        "distincts, sur des domaines réservés (`agence-a.example`, `.invalid`, `.test`)"
    ),
}


class EchantillonIllisible(ValueError):
    """Un fichier d'échantillons ou de sorties est illisible ou n'a pas la forme attendue."""


def _constat(regle: str, fichier: Path, issue: str) -> dict[str, str]:
    return {"regle": regle, "file": str(fichier), "issue": issue, "remede": _REMEDES[regle]}


def signature(valeur: object) -> str:
    """La FORME d'une valeur, jamais son contenu."""
    if valeur is None:
        return "nul"
    if isinstance(valeur, bool):
        return "booleen"
    if isinstance(valeur, int):
        return "entier"
    if isinstance(valeur, float):
        return "decimal"
    texte = str(valeur)
    if not texte.strip():
        return "vide"
    for nom, motif in (
        ("date-iso8601", _ISO),
        ("date-rfc2822", _RFC2822),
        ("adresse-avec-nom", _ADRESSE_NOMMEE),
        ("adresse", _ADRESSE),
        ("uuid", _UUID),
        ("url", _URL),
    ):
        if motif.match(texte.strip()):
            return nom
    return "texte-multiligne" if "\n" in texte else "texte"


def _domaine(texte: str) -> str:
    return texte.strip().rstrip(">").rsplit("@", 1)[-1].lower()


def _feuilles(valeur: object, chemin: str = "") -> Iterator[tuple[str, object]]:
    if isinstance(valeur, dict):
        for cle, sous in valeur.items():
            yield from _feuilles(sous, f"{chemin}.{cle}" if chemin else str(cle))
    elif isinstance(valeur, list):
        if not valeur:
            yield f"{chemin}[]", None
        for sous in valeur:
            yield from _feuilles(sous, f"{chemin}[]")
    else:
        yield chemin, valeur


def _lire(chemin: Path) -> list[Any]:
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EchantillonIllisible(f"illisible : {chemin} ({exc})") from exc
    liste = brut.get("echantillons") if isinstance(brut, dict) else brut
    if not isinstance(liste, list) or not liste:
        raise EchantillonIllisible(f"illisible : {chemin} (une liste d'échantillons est attendue)")
    return liste


def _profil(chemin: Path) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(formes par champ, domaines d'adresse par champ) d'un fichier d'échantillons."""
    formes: dict[str, set[str]] = {}
    domaines: dict[str, set[str]] = {}
    for echantillon in _lire(chemin):
        for champ, valeur in _feuilles(echantillon):
            forme = signature(valeur)
            formes.setdefault(champ, set()).add(forme)
            if forme in ("adresse", "adresse-avec-nom"):
                domaines.setdefault(champ, set()).add(_domaine(str(valeur)))
    return formes, domaines


def _adresses_non_anonymisees(chemin: Path) -> int:
    n = 0
    for echantillon in _lire(chemin):
        for _, valeur in _feuilles(echantillon):
            if signature(valeur) in ("adresse", "adresse-avec-nom") and not _DOMAINE_RESERVE.search(
                _domaine(str(valeur))
            ):
                n += 1
    return n


def comparer(reel: Path, simule: Path) -> list[dict[str, str]]:
    """Les constats d'une paire (échantillons réels, sorties du simulateur)."""
    constats: list[dict[str, str]] = []
    n_adresses = _adresses_non_anonymisees(reel)
    if n_adresses:
        constats.append(
            _constat(
                "S7",
                reel,
                f"{n_adresses} adresse(s) dont le domaine n'est pas réservé : l'échantillon ne "
                "peut pas être versé au dépôt tel quel",
            )
        )
    formes_reel, domaines_reel = _profil(reel)
    formes_simule, domaines_simule = _profil(simule)
    for champ in sorted(set(formes_reel) | set(formes_simule)):
        vus_reel, vus_simule = formes_reel.get(champ), formes_simule.get(champ)
        if vus_simule is None:
            constats.append(
                _constat("S5", simule, f"« {champ} » : champ du réel, absent du simulateur")
            )
        elif vus_reel is None:
            constats.append(
                _constat(
                    "S5", simule, f"« {champ} » : champ du simulateur que le réel ne porte pas"
                )
            )
        else:
            for forme in sorted(vus_simule - vus_reel):
                constats.append(
                    _constat(
                        "S3",
                        simule,
                        f"« {champ} » : le simulateur produit `{forme}`, le réel ne produit "
                        f"que `{', '.join(sorted(vus_reel))}`",
                    )
                )
            for forme in sorted(vus_reel - vus_simule):
                constats.append(
                    _constat(
                        "S4",
                        simule,
                        f"« {champ} » : le réel produit `{forme}`, le simulateur ne le produit "
                        "jamais",
                    )
                )
        n_reel, n_simule = len(domaines_reel.get(champ, ())), len(domaines_simule.get(champ, ()))
        if n_reel >= 2 and n_simule < n_reel:
            constats.append(
                _constat(
                    "S6",
                    simule,
                    f"« {champ} » : le réel porte {n_reel} domaines d'adresse, le simulateur "
                    f"{n_simule}",
                )
            )
    return constats


# --- Découverte ----------------------------------------------------------------------------


def _hors_exclus(racine: Path, chemin: Path, *, tests_exclus: bool) -> bool:
    parties = [p.lower() for p in chemin.relative_to(racine).parts[:-1]]
    exclus = _PARTIES_EXCLUES if tests_exclus else _PARTIES_EXCLUES - {"test", "tests"}
    return not any(p in exclus for p in parties)


def _simulateurs(racine: Path) -> list[tuple[Path, str]]:
    """(fichier, nom du fournisseur simulé) de chaque simulateur du code hors tests."""
    trouves: list[tuple[Path, str]] = []
    for chemin in sorted(racine.rglob("*.py")):
        if not _hors_exclus(racine, chemin, tests_exclus=True):
            continue
        nom = chemin.name
        if nom.startswith("test_") or nom.endswith("_test.py") or nom == "conftest.py":
            continue
        if _NOM_SIMULATEUR.search(chemin.stem):
            fournisseur = _RETRAIT_SIMULATEUR.sub("_", chemin.stem).strip("_") or chemin.stem
            trouves.append((chemin, fournisseur))
    return trouves


def _dossiers_d_echantillons(racine: Path) -> list[Path]:
    return [
        d
        for d in sorted(racine.rglob("*"))
        if d.is_dir()
        and d.name in _DOSSIERS_D_ECHANTILLONS
        and _hors_exclus(racine, d / "x", tests_exclus=False)
    ]


def relever_simulateurs(racine: Path) -> tuple[list[dict[str, str]], int, int]:
    """Constats bloquants, nombre de simulateurs jugés, nombre de champs comparés."""
    constats: list[dict[str, str]] = []
    dossiers = _dossiers_d_echantillons(racine)
    simulateurs = _simulateurs(racine)
    comparees = 0
    for fichier, fournisseur in simulateurs:
        candidats = [d / f"{fournisseur}.reel.json" for d in dossiers]
        reels = [c for c in candidats if c.is_file()]
        if not reels:
            constats.append(
                _constat(
                    "S1",
                    fichier,
                    f"le simulateur du fournisseur « {fournisseur} » n'a aucun échantillon réel "
                    f"(`{fournisseur}.reel.json`) : rien ne dit qu'il ressemble au réel",
                )
            )
            continue
        for reel in reels:
            simule = reel.with_name(f"{fournisseur}.simule.json")
            if not simule.is_file():
                constats.append(
                    _constat(
                        "S2",
                        reel,
                        f"l'échantillon réel de « {fournisseur} » n'a pas de sorties du "
                        f"simulateur (`{simule.name}`) à comparer",
                    )
                )
                continue
            constats.extend(comparer(reel, simule))
            comparees += len(_profil(reel)[0])
    return constats, len(simulateurs), comparees


def run_simulateur_fidele_gate(racine: Path) -> GateVerdict:
    """P-06 : racine absente ou sans aucun simulateur → SKIP tracé, jamais PASS."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, simulateurs, comparees = relever_simulateurs(racine)
    if not simulateurs:
        return _non_juge("aucun simulateur de fournisseur dans le code Python")
    return GateVerdict(
        gate="simulateur-fidele",
        passed=not constats,
        findings=[*constats, {"simulateurs": str(simulateurs), "champs": str(comparees)}],
        log_ref=str(racine),
    )


def _non_juge(motif: str) -> GateVerdict:
    return GateVerdict(
        gate="simulateur-fidele",
        passed=True,
        findings=[{"skipped": motif, "non_juge": _GATE_ENTIER}],
    )


_USAGE = (
    "usage: python -m conductor.gates.simulateur_fidele_gate <racine du code>\n"
    "       python -m conductor.gates.simulateur_fidele_gate --reel <echantillons.json> "
    "--simule <sorties.json>"
)


def _afficher(verdict: GateVerdict) -> int:
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"simulateur-fidele gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            comptes = next((f for f in verdict.findings if "simulateurs" in f), {})
            print(
                f"simulateur-fidele gate: PASS — {comptes.get('simulateurs', '0')} simulateur(s), "
                f"{comptes.get('champs', '0')} champ(s) comparé(s)"
            )
        return 0
    durs = [f for f in verdict.findings if "regle" in f]
    print(f"simulateur-fidele gate: FAIL ({len(durs)} constat(s))", file=sys.stderr)
    for f in durs:
        print(f"  - [{f['regle']}] {f['file']} : {f['issue']}", file=sys.stderr)
        print(f"      remède : {f['remede']}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : un dossier, ou une paire ``--reel`` / ``--simule``."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if len(args) == 1 and not args[0].startswith("--"):
            return _afficher(run_simulateur_fidele_gate(Path(args[0])))
        if len(args) == 4 and sorted(args[0::2]) == ["--reel", "--simule"]:
            options = dict(zip(args[0::2], args[1::2], strict=True))
            reel, simule = Path(options["--reel"]), Path(options["--simule"])
            constats = comparer(reel, simule)
            verdict = GateVerdict(
                gate="simulateur-fidele",
                passed=not constats,
                findings=[*constats, {"simulateurs": "1", "champs": str(len(_profil(reel)[0]))}],
            )
            return _afficher(verdict)
    except EchantillonIllisible as exc:
        print(f"simulateur-fidele gate: {exc}", file=sys.stderr)
        return 2
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
