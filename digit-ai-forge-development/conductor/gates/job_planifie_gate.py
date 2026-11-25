"""Gate « job planifié échu » (TF-2860) — la seizième discipline devient oracle exécutable.

Convention documentée dans `../../docs/run-playbook.md` § « Produit livrable — disciplines de
production » : un traitement planifié est échu au premier passage du planificateur sur une base
NEUVE, migrée, jamais sur la base d'un poste. Un paramètre de période se lit sans défaut forcé, ou
sa valeur se sème dans la migration qui l'introduit.

MESURE FONDATRICE (Produit-12, RS-54, 23/11/2026) : la période `periode_issues_minutes` vivait dans
le dictionnaire `DEFAUTS` sans qu'aucune migration la sème (les quatre périodes plus anciennes
l'étaient par `0001_init.sql`). `Job.periode_minutes` appelait `lire_entier(cle, 0)`, qui transmet
« 0 » comme défaut et court-circuite `DEFAUTS` : période 0, job jamais échu, sans erreur ni alerte,
du 22/11 16:26 UTC au 23/11 19:22 UTC en production. L'écran de supervision fusionnait `DEFAUTS` et
affichait 1 440 : le défaut était invisible. La suite de tests ne jouait jamais le planificateur sur
une base neuve migrée.

Convention de fichiers. Le produit écrit, depuis sa recette, un banc `jobs-planifies.json` (ou
`jobs_planifies.json`, n'importe où sous la racine, hors tests et dépendances) :

    {"base": "neuve-migree",
     "jobs": [{"job": "issues", "periode_minutes": 1440, "echu_au_premier_tick": true}]}

où chaque entrée dit ce que le planificateur a lu SUR UNE BASE NEUVE MIGRÉE : la période réellement
lue (jamais celle que l'écran affiche) et si le job est échu au premier passage.

Le gate relève

- J1 : un traitement planifié dans le code et aucun banc ;
- J2 : un banc sans aucun job, ou un job dont la période n'est pas un nombre strictement positif ;
- J3 : un job qui n'est pas échu au premier passage ;
- J4 : un banc qui ne déclare pas avoir été joué sur une base neuve migrée (`"base":
  "neuve-migree"`) ;
- J5 : une période lue avec un défaut forcé à 0, dans le code même (la ligne de l'incident).
  Exemption d'une ligne : le commentaire `# job-planifie: défaut zéro voulu`.

Ce que le gate ne juge pas (``non_juge``) : que chaque job du code figure au banc (les noms de jobs
sont ceux du produit), que la base du banc fût réellement neuve (le banc le déclare, la recette
l'écrit), que la valeur semée soit la bonne, et un planificateur que les mots du lexique ne
reconnaissent pas (rendu SKIP). Un paramètre absent de toute migration, mais lu sans défaut forcé,
n'est pas vu : c'est le banc, joué sur base neuve, qui le montre.
"""

from __future__ import annotations

import ast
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
_NOMS_DU_BANC = ("jobs-planifies.json", "jobs_planifies.json")
_BASE_NEUVE = "neuve-migree"
_GATE_ENTIER = "gate entier"
_EXEMPTION = "job-planifie: défaut zéro voulu"

# Un planificateur se reconnaît à ses mots : le lexique est fermé et déclaré en `non_juge`.
_PLANIFICATEUR = re.compile(
    r"(?i)\b(?:planificateur|scheduler|apscheduler|backgroundscheduler|crontab|beat_schedule|"
    r"periodic_task|tick)\b|schedule\.every\("
)
# Le nom d'une fonction, d'un attribut ou d'une variable qui porte une période.
_NOM_PERIODE = re.compile(
    r"(?i)(?:^|_)(?:periode|period|intervalle|interval|delai|delay|cadence|frequence)(?:_|\d|$)"
)
# Un appel qui lit un paramètre : `lire_entier`, `get`, `getenv`, `param…`, `read…`.
_LECTURE = re.compile(r"(?i)^(?:get|getenv|lire|read|param|setting|config)\w*$")
_MOTS_DE_CHEMIN = re.compile(r"(?i)planif|schedul|cron|job")

_REMEDES = {
    "J1": (
        "écrire un test qui migre une base NEUVE, démarre le planificateur et constate chaque job "
        "échu au premier passage, puis faire écrire par la recette le banc `jobs-planifies.json` "
        '(`{"base": "neuve-migree", "jobs": [{"job", "periode_minutes", "echu_au_premier_tick"}]}`)'
    ),
    "J2": (
        "lire la période que le planificateur lit réellement sur la base neuve migrée (jamais "
        "celle de l'écran de supervision) : une période de 0 ne fait jamais échoir le job ; "
        "semer la valeur dans la migration qui introduit le paramètre"
    ),
    "J3": (
        "rendre le job échu au premier passage d'une base neuve : semer sa période dans la "
        "migration qui l'introduit, ou lire le paramètre sans défaut forcé"
    ),
    "J4": (
        "jouer le banc sur une base neuve migrée de bout en bout (pas sur celle d'un poste) et "
        'écrire `"base": "neuve-migree"` seulement alors'
    ),
    "J5": (
        "lire le paramètre de période sans défaut forcé à 0 (laisser le défaut du dictionnaire "
        "jouer, ou lever une erreur nommée), et semer sa valeur dans la migration qui "
        f"l'introduit ; défaut zéro voulu : commentaire `# {_EXEMPTION}`"
    ),
}


class BancIllisible(ValueError):
    """Le banc des jobs est illisible ou n'a pas la forme attendue."""


def _constat(regle: str, fichier: Path | str, issue: str) -> dict[str, str]:
    return {"regle": regle, "file": str(fichier), "issue": issue, "remede": _REMEDES[regle]}


def _fichiers_python(racine: Path) -> Iterator[Path]:
    for chemin in sorted(racine.rglob("*.py")):
        relatif = chemin.relative_to(racine)
        if any(partie in _PARTIES_EXCLUES for partie in relatif.parts[:-1]):
            continue
        if relatif.name.startswith("test_") or relatif.name.endswith("_test.py"):
            continue
        yield chemin


def _lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace")


def _nom_appele(appel: ast.Call) -> str:
    cible = appel.func
    if isinstance(cible, ast.Name):
        return cible.id
    if isinstance(cible, ast.Attribute):
        return cible.attr
    return ""


def _est_zero(noeud: ast.expr) -> bool:
    return (
        isinstance(noeud, ast.Constant)
        and noeud.value == 0
        and not isinstance(noeud.value, bool)
    )


def _defaut_force_a_zero(appel: ast.Call) -> bool:
    """`lire_entier(cle, 0)`, `get(cle, 0)` ou `lire(cle, default=0)` : le défaut est zéro."""
    if not _LECTURE.match(_nom_appele(appel)):
        return False
    if any(_est_zero(a) for a in appel.args[1:]):
        return True
    return any(k.arg in ("default", "defaut") and _est_zero(k.value) for k in appel.keywords)


def _lectures_a_zero(valeur: ast.AST | None) -> Iterator[ast.Call]:
    if valeur is None:
        return
    for noeud in ast.walk(valeur):
        if isinstance(noeud, ast.Call) and _defaut_force_a_zero(noeud):
            yield noeud


def _noms_cibles(cible: ast.expr) -> Iterator[str]:
    if isinstance(cible, ast.Name):
        yield cible.id
    elif isinstance(cible, ast.Attribute):
        yield cible.attr
    elif isinstance(cible, ast.Tuple | ast.List):
        for element in cible.elts:
            yield from _noms_cibles(element)


def _periodes_a_zero(arbre: ast.AST) -> Iterator[ast.Call]:
    """Les lectures d'une période à défaut zéro : retour d'une fonction qui porte une période,
    ou valeur affectée à un nom qui en porte une."""
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.FunctionDef | ast.AsyncFunctionDef) and _NOM_PERIODE.search(
            noeud.name
        ):
            for interne in ast.walk(noeud):
                if isinstance(interne, ast.Return):
                    yield from _lectures_a_zero(interne.value)
        elif isinstance(noeud, ast.Assign):
            if any(_NOM_PERIODE.search(n) for c in noeud.targets for n in _noms_cibles(c)):
                yield from _lectures_a_zero(noeud.value)
        elif (
            isinstance(noeud, ast.AnnAssign)
            and noeud.value is not None
            and any(_NOM_PERIODE.search(n) for n in _noms_cibles(noeud.target))
        ):
            yield from _lectures_a_zero(noeud.value)


def releve_code(racine: Path) -> tuple[list[dict[str, str]], int]:
    """J5 sur le code ; rend les constats et le nombre de fichiers qui portent un planificateur."""
    constats: list[dict[str, str]] = []
    planificateurs = 0
    for chemin in _fichiers_python(racine):
        texte = _lire(chemin)
        planifie = bool(_PLANIFICATEUR.search(texte))
        planificateurs += planifie
        if not (planifie or _MOTS_DE_CHEMIN.search(chemin.name)):
            continue
        try:
            arbre = ast.parse(texte)
        except SyntaxError:
            continue
        lignes = texte.splitlines()
        vus: set[int] = set()
        for appel in _periodes_a_zero(arbre):
            if appel.lineno in vus:
                continue
            vus.add(appel.lineno)
            ligne = lignes[appel.lineno - 1] if appel.lineno <= len(lignes) else ""
            if _EXEMPTION in ligne:
                continue
            constats.append(
                _constat(
                    "J5",
                    f"{chemin}:{appel.lineno}",
                    f"la période est lue avec un défaut forcé à 0 (`{_nom_appele(appel)}`) : "
                    "sans valeur semée en base, le job n'est jamais échu, sans erreur ni alerte",
                )
            )
    return constats, planificateurs


def _bancs(racine: Path) -> list[Path]:
    trouves: list[Path] = []
    for chemin in sorted(racine.rglob("*.json")):
        relatif = chemin.relative_to(racine)
        if chemin.name not in _NOMS_DU_BANC:
            continue
        if any(partie in _PARTIES_EXCLUES - {"test", "tests"} for partie in relatif.parts[:-1]):
            continue
        trouves.append(chemin)
    return trouves


def lire_banc(chemin: Path) -> tuple[str, list[dict[str, Any]]]:
    """Le banc : `(base, jobs)`. Illisible → `BancIllisible`, jamais un PASS."""
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BancIllisible(f"banc des jobs illisible : {chemin} ({exc})") from exc
    base = ""
    jobs = brut
    if isinstance(brut, dict):
        base = str(brut.get("base", ""))
        jobs = brut.get("jobs")
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        raise BancIllisible(
            f"banc des jobs de forme inattendue : {chemin} (attendu une liste d'objets, ou "
            '{"base": …, "jobs": [...]})'
        )
    return base, jobs


def juger_banc(chemin: Path) -> list[dict[str, str]]:
    """J2 à J4 sur un banc."""
    base, jobs = lire_banc(chemin)
    constats: list[dict[str, str]] = []
    if base != _BASE_NEUVE:
        constats.append(
            _constat(
                "J4",
                chemin,
                f"le banc ne déclare pas avoir été joué sur une base neuve migrée "
                f'(`"base"` vaut « {base or "absent"} », attendu « {_BASE_NEUVE} ») : une base '
                "de poste porte des réglages que la production n'a pas",
            )
        )
    if not jobs:
        constats.append(
            _constat("J2", chemin, "le banc ne porte aucun job : rien n'est constaté échu")
        )
    for i, job in enumerate(jobs):
        nom = str(job.get("job") or f"jobs[{i}]")
        periode = job.get("periode_minutes")
        valide = isinstance(periode, int | float) and not isinstance(periode, bool) and periode > 0
        if not valide:
            constats.append(
                _constat(
                    "J2",
                    chemin,
                    f"le job « {nom} » a une période de {periode!r} minute(s) : un job dont la "
                    "période n'est pas strictement positive n'est jamais échu",
                )
            )
        if job.get("echu_au_premier_tick") is not True:
            constats.append(
                _constat(
                    "J3",
                    chemin,
                    f"le job « {nom} » n'est pas échu au premier passage du planificateur sur la "
                    "base neuve migrée",
                )
            )
    return constats


def run_job_planifie_gate(racine: Path, banc: Path | None = None) -> GateVerdict:
    """P-06 : racine absente ou sans planificateur ni banc → SKIP tracé, jamais PASS."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, planificateurs = releve_code(racine)
    bancs = [banc] if banc is not None else _bancs(racine)
    if not planificateurs and not bancs and not constats:
        return _non_juge("aucun traitement planifié dans le code Python")
    jobs = 0
    if planificateurs and not bancs:
        constats.append(
            _constat(
                "J1",
                racine,
                f"{planificateurs} fichier(s) portent un planificateur, aucun banc "
                f"`{_NOMS_DU_BANC[0]}` : rien ne constate chaque job échu sur une base neuve "
                "migrée",
            )
        )
    for chemin in bancs:
        constats.extend(juger_banc(chemin))
        jobs += len(lire_banc(chemin)[1])
    return GateVerdict(
        gate="job-planifie",
        passed=not constats,
        findings=[*constats, {"jobs": str(jobs), "bancs": str(len(bancs))}],
        log_ref=str(racine),
    )


def _non_juge(motif: str) -> GateVerdict:
    return GateVerdict(
        gate="job-planifie",
        passed=True,
        findings=[{"skipped": motif, "non_juge": _GATE_ENTIER}],
    )


_USAGE = "usage: python -m conductor.gates.job_planifie_gate <racine du code> [--banc <banc.json>]"


def _afficher(verdict: GateVerdict) -> int:
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"job-planifie gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            comptes = next((f for f in verdict.findings if "jobs" in f), {})
            print(
                f"job-planifie gate: PASS — {comptes.get('jobs', '0')} job(s) échu(s) au premier "
                "passage sur base neuve"
            )
        return 0
    durs = [f for f in verdict.findings if "regle" in f]
    print(f"job-planifie gate: FAIL ({len(durs)} constat(s))", file=sys.stderr)
    for f in durs:
        print(f"  - [{f['regle']}] {f['file']} : {f['issue']}", file=sys.stderr)
        print(f"      remède : {f['remede']}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : un dossier, et en option un banc explicite."""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if len(args) == 1 and not args[0].startswith("--"):
            return _afficher(run_job_planifie_gate(Path(args[0])))
        if len(args) == 3 and args[1] == "--banc" and not args[0].startswith("--"):
            return _afficher(run_job_planifie_gate(Path(args[0]), Path(args[2])))
    except BancIllisible as exc:
        print(f"job-planifie gate: {exc}", file=sys.stderr)
        return 2
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
