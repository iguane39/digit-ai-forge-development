"""Gate « version unique » (TF-2863) — la dix-septième discipline devient oracle exécutable.

Convention documentée dans `../../docs/run-playbook.md` § « Produit livrable — disciplines de
production » : la version qu'un produit Python annonce (sa route de santé, son pied de page) se lit
à UNE source, `importlib.metadata.version(<paquet>)`, que `pyproject.toml` alimente. Une constante
`VERSION` recopiée dans le code est une seconde source : elle diverge au premier changement de
version, sans qu'aucun test le voie.

MESURE FONDATRICE (Produit-12, RS-57, 23/11/2026) : `pyproject.toml` et la constante `VERSION` de
`app/__init__.py` portaient la version, et aucun test ne les comparait. L'image 0.9.2, construite
depuis `2eedc6b`, répondait « 0.9.1 » sur `/sante` : vu au contrôle M-2 du staging seulement, après
un audit complet et 1 475 tests verts.

Le gate relève

- V1 : une constante de version du code (`VERSION`, `__version__`, `APP_VERSION`) qui diffère de la
  version de `pyproject.toml` (l'incident) ;
- V2 : une constante égale à la version de `pyproject.toml` aujourd'hui, sans test de parité qui la
  compare à `pyproject.toml` ou à `importlib.metadata` : elle divergera au prochain changement.

Une version lue par `importlib.metadata` seule, sans constante littérale, ou une version déclarée
`dynamic` dans `pyproject.toml`, est la source unique : PASS.

Ce que le gate ne juge pas (``non_juge``) : les versions déclarées hors de `pyproject.toml` et de
constantes Python (un `package.json`, un `Dockerfile`, une étiquette d'image), la FORME d'un test de
parité (il le reconnaît à ses mots : la constante et `pyproject` ou `importlib.metadata`), que le
paquet lu par `importlib.metadata` soit le bon, et un code qui ne lit aucune version (rendu SKIP).
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path

from conductor.contracts import GateVerdict

_PARTIES_EXCLUES = frozenset(
    {
        "node_modules", ".venv", "venv", "vendor", "dist", "build", "__pycache__", ".git",
        "site-packages", ".mypy_cache", ".pytest_cache",
    }
)
_PARTIES_DE_TEST = frozenset({"test", "tests"})
_GATE_ENTIER = "gate entier"
_NOMS_DE_VERSION = frozenset({"VERSION", "__version__", "APP_VERSION"})
_VERSION = re.compile(r"^\d+(?:\.\d+){1,3}(?:[-+.]?[0-9A-Za-z.]+)*$")
_LECTURE_METADATA = re.compile(r"importlib\.metadata|from importlib import metadata")

_REMEDES = {
    "V1": (
        "lire la version à une seule source : `importlib.metadata.version(\"<paquet>\")` dans le "
        "code (ou `dynamic = [\"version\"]` dans `pyproject.toml`), et retirer la constante "
        "littérale ; à défaut, aligner la constante et livrer un test de parité"
    ),
    "V2": (
        "retirer la constante littérale au profit de `importlib.metadata.version(\"<paquet>\")`, "
        "ou livrer un test qui compare la constante à la version de `pyproject.toml` (lue par "
        "`tomllib`) ou à `importlib.metadata`"
    ),
}


def _constat(regle: str, fichier: Path | str, issue: str) -> dict[str, str]:
    return {"regle": regle, "file": str(fichier), "issue": issue, "remede": _REMEDES[regle]}


def _sans_partie_exclue(racine: Path, chemin: Path) -> bool:
    return not any(p in _PARTIES_EXCLUES for p in chemin.relative_to(racine).parts[:-1])


def _est_un_test(racine: Path, chemin: Path) -> bool:
    relatif = chemin.relative_to(racine)
    return (
        any(p in _PARTIES_DE_TEST for p in relatif.parts[:-1])
        or relatif.name.startswith("test_")
        or relatif.name.endswith("_test.py")
    )


def _lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace")


def _projets(racine: Path) -> Iterator[tuple[Path, str | None, bool]]:
    """Chaque `pyproject.toml` : (chemin, version statique ou None, version dynamique)."""
    for chemin in sorted(racine.rglob("pyproject.toml")):
        if not _sans_partie_exclue(racine, chemin):
            continue
        try:
            projet = tomllib.loads(_lire(chemin)).get("project", {})
        except tomllib.TOMLDecodeError:
            continue
        version = projet.get("version")
        dynamique = "version" in projet.get("dynamic", [])
        if isinstance(version, str) or dynamique:
            yield chemin, version if isinstance(version, str) else None, dynamique


def _constantes(chemin: Path) -> Iterator[tuple[str, str, int]]:
    """Les constantes de version littérales d'un module : (nom, valeur, ligne)."""
    try:
        arbre = ast.parse(_lire(chemin))
    except SyntaxError:
        return
    for noeud in arbre.body:
        cibles: list[ast.expr] = []
        valeur: ast.expr | None = None
        if isinstance(noeud, ast.Assign):
            cibles, valeur = list(noeud.targets), noeud.value
        elif isinstance(noeud, ast.AnnAssign) and noeud.value is not None:
            cibles, valeur = [noeud.target], noeud.value
        if not (isinstance(valeur, ast.Constant) and isinstance(valeur.value, str)):
            continue
        if not _VERSION.match(valeur.value):
            continue
        for cible in cibles:
            if isinstance(cible, ast.Name) and cible.id in _NOMS_DE_VERSION:
                yield cible.id, valeur.value, noeud.lineno


def _parite_testee(dossier: Path, nom: str) -> bool:
    """Un test qui nomme la constante et la compare à `pyproject` ou à `importlib.metadata`."""
    for chemin in sorted(dossier.rglob("*.py")):
        if not _sans_partie_exclue(dossier, chemin) or not _est_un_test(dossier, chemin):
            continue
        texte = _lire(chemin)
        if re.search(rf"\b{re.escape(nom)}\b", texte) and (
            "pyproject" in texte or _LECTURE_METADATA.search(texte)
        ):
            return True
    return False


def releve_versions(racine: Path) -> tuple[list[dict[str, str]], int]:
    """V1 et V2 ; rend les constats et le nombre de produits dont la version a été jugée."""
    constats: list[dict[str, str]] = []
    jugees = 0
    for pyproject, version, dynamique in _projets(racine):
        dossier = pyproject.parent
        constantes = [
            (chemin, nom, valeur, ligne)
            for chemin in sorted(dossier.rglob("*.py"))
            if _sans_partie_exclue(dossier, chemin) and not _est_un_test(dossier, chemin)
            for nom, valeur, ligne in _constantes(chemin)
        ]
        lit_metadata = any(
            _LECTURE_METADATA.search(_lire(chemin))
            for chemin in sorted(dossier.rglob("*.py"))
            if _sans_partie_exclue(dossier, chemin) and not _est_un_test(dossier, chemin)
        )
        if not constantes and not lit_metadata:
            continue  # le code ne lit aucune version : rien à comparer
        jugees += 1
        if dynamique:
            continue  # une seule source par construction
        for chemin, nom, valeur, ligne in constantes:
            if valeur != version:
                constats.append(
                    _constat(
                        "V1",
                        f"{chemin}:{ligne}",
                        f"`{nom}` vaut « {valeur} » et `pyproject.toml` vaut « {version} » : le "
                        "produit annoncera une version que son paquet n'a pas",
                    )
                )
            elif not _parite_testee(dossier, nom):
                constats.append(
                    _constat(
                        "V2",
                        f"{chemin}:{ligne}",
                        f"`{nom}` recopie la version de `pyproject.toml` (« {valeur} ») sans test "
                        "de parité : elle divergera au prochain changement de version, sans alerte",
                    )
                )
    return constats, jugees


def run_version_unique_gate(racine: Path) -> GateVerdict:
    """P-06 : racine absente ou sans version lue par le code → SKIP tracé, jamais PASS."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, jugees = releve_versions(racine)
    if not jugees:
        return _non_juge("aucun `pyproject.toml` dont une version est lue par le code Python")
    return GateVerdict(
        gate="version-unique",
        passed=not constats,
        findings=[*constats, {"produits": str(jugees)}],
        log_ref=str(racine),
    )


def _non_juge(motif: str) -> GateVerdict:
    return GateVerdict(
        gate="version-unique",
        passed=True,
        findings=[{"skipped": motif, "non_juge": _GATE_ENTIER}],
    )


_USAGE = "usage: python -m conductor.gates.version_unique_gate <racine du produit>"


def _afficher(verdict: GateVerdict) -> int:
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"version-unique gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            comptes = next((f for f in verdict.findings if "produits" in f), {})
            print(
                f"version-unique gate: PASS — {comptes.get('produits', '0')} produit(s), "
                "une seule source de version"
            )
        return 0
    durs = [f for f in verdict.findings if "regle" in f]
    print(f"version-unique gate: FAIL ({len(durs)} constat(s))", file=sys.stderr)
    for f in durs:
        print(f"  - [{f['regle']}] {f['file']} : {f['issue']}", file=sys.stderr)
        print(f"      remède : {f['remede']}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : la racine du produit."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1 and not args[0].startswith("--"):
        return _afficher(run_version_unique_gate(Path(args[0])))
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
