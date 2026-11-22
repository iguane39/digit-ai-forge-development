"""Gate « appel d'IA » (TF-2774) — la quatorzième discipline devient oracle exécutable.

Convention documentée dans `../../docs/run-playbook.md` § « Produit livrable — disciplines de
production » : un appel d'IA se règle pour le modèle SERVI, son arrêt se lit, et les valeurs
périssables qu'il porte (liste de modèles, tarif) disent d'où elles viennent et quand.

MESURE FONDATRICE (Produit-12, RS-45, 22/11/2026) : un connecteur écrit pour un modèle ancien
tournait sur un modèle récent qui réfléchit par défaut. Sans réglage d'effort ni de réflexion,
avec ``max_tokens`` à 1 500, 15 rédactions réelles sur 20 s'arrêtaient à la limite et 12 rendaient
un texte vide, sans erreur : ``stop_reason`` n'était jamais lu. En effort bas, 20 sur 20
aboutissaient. Le tarif et la liste des modèles étaient écrits en dur, sans date de source.

Contrôle STATIQUE (analyse syntaxique des fichiers Python, même posture heuristique que
``ai_antipatterns_gate``) : il relève, par fichier qui appelle un fournisseur d'IA,

- IA2 : aucun réglage d'effort ni de réflexion (``effort``, ``thinking``, ``reasoning``…) ;
- IA3 : aucune lecture de l'arrêt (``stop_reason``, ``finish_reason``…) ;
- IA4 : l'arrêt est lu mais ni la troncature (``max_tokens``) ni le refus (``refusal``) ne sont
  traités ;

et, sur tout le code hors tests et migrations,

- IA5 : un identifiant de modèle ou un tarif écrit en dur sans date ni source à côté ;
- IA6 : de tels littéraux datés sans aucune alerte de péremption nulle part dans le code.

Ce que le gate ne juge pas (``non_juge``) : la valeur du réglage (un effort mal choisi passe), que
le réglage soit propre à CHAQUE traitement, que le traitement d'une troncature ou d'un refus soit
un échec tracé plutôt qu'un texte rendu, et les connecteurs écrits en TypeScript ou JavaScript.
La mesure sur banc réel reste due avant la mise en production.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from conductor.contracts import GateVerdict

# --- Périmètre ---------------------------------------------------------------------------

_PARTIES_EXCLUES = frozenset(
    {
        "test", "tests", "migrations", "node_modules", ".venv", "venv", "vendor", "dist",
        "build", "__pycache__", ".git", "site-packages", ".mypy_cache", ".pytest_cache",
    }
)
_EXTENSIONS_NON_JUGEES = (".ts", ".tsx", ".js", ".mjs")
_GATE_ENTIER = "gate entier"

# --- Reconnaissance d'un appel de fournisseur d'IA ------------------------------------------

_APPEL_IA = re.compile(
    r"(?:^|\.)(?:messages\.(?:create|stream)|chat\.completions\.create|responses\.create"
    r"|generate_?[cC]ontent(?:_stream)?)$"
)
_URL_FOURNISSEUR = re.compile(
    r"api\.anthropic\.com|api\.openai\.com|generativelanguage\.googleapis\.com|/v1/messages\b"
)
# Un appel JS/TS : même reconnaissance, par coïncidence de chaîne (le fichier n'est pas jugé).
_APPEL_IA_TEXTE = re.compile(
    r"\.messages\.(?:create|stream)\s*\(|chat\.completions\.create\s*\(|\.responses\.create\s*\("
    r"|generateContent\s*\(|api\.anthropic\.com|api\.openai\.com"
)

# --- Jetons cherchés -------------------------------------------------------------------------

_REGLAGES = frozenset(
    {
        "effort", "thinking", "reasoning", "reasoning_effort", "thinking_budget",
        "thinkingBudget", "thinkingConfig", "thinking_config",
    }
)
_LECTURES_ARRET = frozenset({"stop_reason", "finish_reason", "stopReason", "finishReason"})
_RAISONS_D_ARRET = frozenset(
    {
        "end_turn", "max_tokens", "stop_sequence", "tool_use", "refusal", "pause_turn", "stop",
        "length", "content_filter", "tool_calls", "STOP", "MAX_TOKENS", "SAFETY", "RECITATION",
        "PROHIBITED_CONTENT", "OTHER",
    }
)
_TRONCATURES = frozenset({"max_tokens", "length", "MAX_TOKENS"})
_REFUS = frozenset({"refusal", "content_filter", "SAFETY", "PROHIBITED_CONTENT"})

# --- Littéraux périssables --------------------------------------------------------------------

_ID_MODELE = re.compile(
    r"^(?:claude-[a-z0-9][a-z0-9.\-]*|gpt-[a-z0-9][a-z0-9.\-]*|gemini-[a-z0-9][a-z0-9.\-]*"
    r"|o[1-9](?:-(?:mini|pro|preview)(?:-[0-9\-]+)?)?|text-embedding-[a-z0-9.\-]+)$"
)
_NOM_TARIF = re.compile(
    r"(?i)tarif|pric(?:e|ing)|prix|per_?m(?:tok|illion)|cout_?(?:entree|sortie|par)|cost_?per"
)
_DATE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b"
    r"|\b\d{1,2}\s+(?:janv|f[ée]vr|mars|avr|mai|juin|juil|ao[uû]t|sept|oct|nov|d[ée]c)"
    r"[a-zéû]*\.?\s+\d{4}\b",
    re.IGNORECASE,
)
_SOURCE = re.compile(
    r"source|relev[ée]|\blu le\b|https?://|d'apr[eè]s|selon|r[ée]f[ée]rentiel|mesur[ée]",
    re.IGNORECASE,
)
_PEREMPTION = re.compile(
    r"(?i)(?:^|_)(?:p[ée]remp\w*|perime[es]?|stale\w*|obsol\w+|outdated|vieill\w+)(?:_|$)"
)

_REMEDES = {
    "IA2": (
        "régler l'effort ou la réflexion de chaque traitement pour le modèle servi (paramètre "
        "que l'API de ce modèle offre, relu à la date du jour), puis mesurer un banc : aucune "
        "sortie vide, aucune troncature"
    ),
    "IA3": "lire `stop_reason` (ou `finish_reason`) de chaque réponse et le tracer",
    "IA4": (
        "traiter la troncature (`max_tokens`) et le refus (`refusal`) comme des échecs tracés, "
        "jamais comme un texte rendu"
    ),
    "IA5": (
        "poser au-dessus du littéral un commentaire « source : <adresse> lue le AAAA-MM-JJ », "
        "ou lire la valeur d'une table éditable alimentée depuis un référentiel daté"
    ),
    "IA6": (
        "ajouter une alerte de péremption : une fonction `verifier_peremption` qui compare la "
        "date de source à la date du jour et trace un avertissement au-delà d'un âge fixé"
    ),
}


@dataclass
class _Fichier:
    """Ce que l'analyse d'un fichier source a relevé."""

    chemin: Path
    premier_appel: int = 0
    jetons: set[str] = field(default_factory=set)
    arrets_traites: set[str] = field(default_factory=set)
    litteraux: list[tuple[int, str, bool]] = field(default_factory=list)  # (ligne, quoi, daté)


def _constat(regle: str, fichier: Path, ligne: int, issue: str) -> dict[str, str]:
    return {
        "regle": regle,
        "file": str(fichier),
        "ligne": str(ligne),
        "issue": issue,
        "remede": _REMEDES[regle],
    }


def _est_exclu(chemin: Path, racine: Path) -> bool:
    relatif = chemin.relative_to(racine)
    if any(part.lower() in _PARTIES_EXCLUES for part in relatif.parts[:-1]):
        return True
    nom = chemin.name
    return nom.startswith("test_") or nom.endswith("_test.py") or nom == "conftest.py"


def _fichiers(racine: Path, extensions: tuple[str, ...]) -> Iterator[Path]:
    for chemin in sorted(racine.rglob("*")):
        if chemin.is_file() and chemin.suffix in extensions and not _est_exclu(chemin, racine):
            yield chemin


# --- Analyse syntaxique --------------------------------------------------------------------


def _nom_pointe(n: ast.AST) -> str:
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        base = _nom_pointe(n.value)
        return f"{base}.{n.attr}" if base else n.attr
    if isinstance(n, ast.Call):
        return _nom_pointe(n.func)
    if isinstance(n, ast.Subscript):
        return _nom_pointe(n.value)
    return ""


def _docstrings(arbre: ast.AST) -> set[int]:
    ids: set[int] = set()
    for n in ast.walk(arbre):
        if isinstance(n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            premier = n.body[0] if n.body else None
            if (
                isinstance(premier, ast.Expr)
                and isinstance(premier.value, ast.Constant)
                and isinstance(premier.value.value, str)
            ):
                ids.add(id(premier.value))
    return ids


def _jetons(arbre: ast.AST, docstrings: set[int]) -> set[str]:
    """Identifiants et chaînes courtes que le CODE porte — jamais un commentaire."""
    jetons: set[str] = set()
    for n in ast.walk(arbre):
        if isinstance(n, ast.Name):
            jetons.add(n.id)
        elif isinstance(n, ast.Attribute):
            jetons.add(n.attr)
        elif isinstance(n, ast.keyword | ast.arg):
            jetons.add(n.arg or "")  # `**options` n'a pas de nom : jeton vide, sans effet
        elif isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            jetons.add(n.name)
        elif (
            isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and id(n) not in docstrings
            and len(n.value) < 80
        ):
            jetons.add(n.value)
    return jetons


def _chaines(n: ast.AST) -> Iterator[str]:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        yield n.value
    elif isinstance(n, ast.Tuple | ast.List | ast.Set):
        for e in n.elts:
            yield from _chaines(e)


def _arrets_traites(arbre: ast.AST) -> set[str]:
    """Raisons d'arrêt que le code TRAITE : comparées, filtrées, ou clés d'une table d'arrêts.

    La clé ``max_tokens`` d'une charge utile de requête n'en fait pas partie : c'est un réglage
    envoyé, pas un arrêt traité.
    """
    traitees: set[str] = set()
    for n in ast.walk(arbre):
        if isinstance(n, ast.Compare):
            for operande in (n.left, *n.comparators):
                traitees.update(_chaines(operande))
        elif isinstance(n, ast.MatchValue):
            traitees.update(_chaines(n.value))
        elif isinstance(n, ast.Assign | ast.AnnAssign):
            valeur = n.value
            if isinstance(valeur, ast.Tuple | ast.List | ast.Set):
                traitees.update(_chaines(valeur))
        elif isinstance(n, ast.Dict):
            cles = [
                k.value
                for k in n.keys
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            ]
            connues = [c for c in cles if c in _RAISONS_D_ARRET]
            if len(connues) >= 2 and 2 * len(connues) >= len(n.keys):
                traitees.update(connues)
    return traitees


def _premier_appel(arbre: ast.AST, docstrings: set[int]) -> int:
    """Ligne du premier appel de fournisseur d'IA du fichier, 0 s'il n'y en a pas."""
    lignes: list[int] = []
    for n in ast.walk(arbre):
        if isinstance(n, ast.Call) and _APPEL_IA.search(_nom_pointe(n.func)) or (
            isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and id(n) not in docstrings
            and len(n.value) < 300
            and _URL_FOURNISSEUR.search(n.value)
        ):
            lignes.append(n.lineno)
    return min(lignes) if lignes else 0


def _parents(arbre: ast.AST) -> dict[ast.AST, ast.AST]:
    return {enfant: n for n in ast.walk(arbre) for enfant in ast.iter_child_nodes(n)}


def _fenetre(noeud: ast.AST, parents: dict[ast.AST, ast.AST], lignes: list[str]) -> str:
    """Le texte où chercher la date et la source d'un littéral : sa phrase de code et les cinq
    lignes qui la précèdent (une signature de fonction ne couvre que sa propre ligne)."""
    courant: ast.AST | None = noeud
    while courant is not None and not isinstance(courant, ast.stmt):
        courant = parents.get(courant)
    debut = getattr(noeud, "lineno", 1)
    fin = debut
    if courant is not None:
        debut = courant.lineno
        fin = courant.end_lineno or courant.lineno
        if isinstance(courant, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            debut = getattr(noeud, "lineno", debut)
            fin = debut
    return "\n".join(lignes[max(0, debut - 6) : fin])


def _est_nombre(n: ast.AST) -> bool:
    return (
        isinstance(n, ast.Constant)
        and isinstance(n.value, int | float)
        and not isinstance(n.value, bool)
    )


def _contient_nombre(n: ast.AST) -> bool:
    return any(_est_nombre(x) for x in ast.walk(n))


def _litteraux(
    arbre: ast.AST, docstrings: set[int], lignes: list[str]
) -> list[tuple[int, str, bool]]:
    """Identifiants de modèle et tarifs écrits en dur : (ligne, ce que c'est, daté et sourcé)."""
    parents = _parents(arbre)
    trouves: dict[int, tuple[int, str, bool]] = {}
    for n in ast.walk(arbre):
        quoi = ""
        if (
            isinstance(n, ast.Constant)
            and isinstance(n.value, str)
            and id(n) not in docstrings
            and _ID_MODELE.match(n.value)
        ):
            quoi = f"identifiant de modèle « {n.value} »"
        elif isinstance(n, ast.Assign | ast.AnnAssign) and n.value is not None:
            cibles = n.targets if isinstance(n, ast.Assign) else [n.target]
            noms = [_nom_pointe(c).rsplit(".", 1)[-1] for c in cibles]
            if any(_NOM_TARIF.search(nom) for nom in noms) and _contient_nombre(n.value):
                quoi = f"tarif « {noms[0]} »"
        if not quoi:
            continue
        fenetre = _fenetre(n, parents, lignes)
        date_et_source = bool(_DATE.search(fenetre) and _SOURCE.search(fenetre))
        # Un seul constat par phrase de code : une liste de modèles n'en fait qu'un.
        cle = _debut_de_phrase(n, parents)
        if cle not in trouves or (trouves[cle][2] and not date_et_source):
            trouves[cle] = (cle, quoi, date_et_source)
    return list(trouves.values())


def _debut_de_phrase(noeud: ast.AST, parents: dict[ast.AST, ast.AST]) -> int:
    courant: ast.AST | None = noeud
    while courant is not None and not isinstance(courant, ast.stmt):
        courant = parents.get(courant)
    if courant is None or isinstance(
        courant, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
    ):
        return getattr(noeud, "lineno", 1)
    return courant.lineno


def _analyser(chemin: Path) -> _Fichier | None:
    """``None`` quand le fichier n'est pas de la syntaxe Python lisible."""
    texte = chemin.read_text(encoding="utf-8", errors="ignore")
    try:
        arbre = ast.parse(texte)
    except SyntaxError:
        return None
    docstrings = _docstrings(arbre)
    return _Fichier(
        chemin=chemin,
        premier_appel=_premier_appel(arbre, docstrings),
        jetons=_jetons(arbre, docstrings),
        arrets_traites=_arrets_traites(arbre),
        litteraux=_litteraux(arbre, docstrings, texte.splitlines()),
    )


# --- Le gate ---------------------------------------------------------------------------------


def _constats_du_connecteur(f: _Fichier) -> list[dict[str, str]]:
    constats: list[dict[str, str]] = []
    if not f.jetons & _REGLAGES:
        constats.append(
            _constat(
                "IA2",
                f.chemin,
                f.premier_appel,
                "appel d'IA sans réglage d'effort ni de réflexion : un modèle récent réfléchit "
                "par défaut et peut épuiser `max_tokens` avant d'écrire une ligne",
            )
        )
    if not f.jetons & _LECTURES_ARRET:
        constats.append(
            _constat(
                "IA3",
                f.chemin,
                f.premier_appel,
                "l'arrêt de la réponse n'est jamais lu : une réponse coupée ou refusée se "
                "confond avec une réponse finie",
            )
        )
    else:
        manques = []
        if not f.arrets_traites & _TRONCATURES:
            manques.append("la troncature (`max_tokens`)")
        if not f.arrets_traites & _REFUS:
            manques.append("le refus (`refusal`)")
        if manques:
            constats.append(
                _constat(
                    "IA4",
                    f.chemin,
                    f.premier_appel,
                    "l'arrêt est lu mais ne traite pas " + " ni ".join(manques),
                )
            )
    return constats


def relever_appels_ia(
    racine: Path,
) -> tuple[list[dict[str, str]], list[dict[str, str]], dict[str, int]]:
    """Les constats bloquants, les fichiers non jugés, et le dénombrement de ce qui l'a été."""
    constats: list[dict[str, str]] = []
    non_juges: list[dict[str, str]] = []
    connecteurs = 0
    datés: list[_Fichier] = []
    alerte_de_peremption = False
    for chemin in _fichiers(racine, (".py",)):
        f = _analyser(chemin)
        if f is None:
            non_juges.append(
                {
                    "skipped": f"{chemin} : syntaxe Python illisible, fichier non jugé",
                    "non_juge": str(chemin),
                }
            )
            continue
        if f.premier_appel:
            connecteurs += 1
            constats.extend(_constats_du_connecteur(f))
        for ligne, quoi, date_et_source in f.litteraux:
            if not date_et_source:
                constats.append(
                    _constat(
                        "IA5",
                        chemin,
                        ligne,
                        f"{quoi} écrit en dur sans date de source : il vieillit sans que rien "
                        "ne le dise",
                    )
                )
        if any(daté for _, _, daté in f.litteraux):
            datés.append(f)
        if any(_PEREMPTION.search(j) for j in f.jetons):
            alerte_de_peremption = True
    if datés and not alerte_de_peremption:
        premier = datés[0]
        ligne = next(ligne for ligne, _, daté in premier.litteraux if daté)
        constats.append(
            _constat(
                "IA6",
                premier.chemin,
                ligne,
                "des littéraux de modèle ou de tarif portent leur date, mais aucune alerte de "
                "péremption n'existe dans le code : la date ne sert à rien tant que rien ne la "
                "compare au jour",
            )
        )
    return (
        constats,
        non_juges,
        {"connecteurs": connecteurs, "litteraux": sum(len(f.litteraux) for f in datés)},
    )


def _non_juge(motif: str) -> GateVerdict:
    return GateVerdict(
        gate="appel-ia", passed=True, findings=[{"skipped": motif, "non_juge": _GATE_ENTIER}]
    )


def _notices_hors_python(racine: Path) -> list[dict[str, str]]:
    notices: list[dict[str, str]] = []
    for chemin in _fichiers(racine, _EXTENSIONS_NON_JUGEES):
        texte = chemin.read_text(encoding="utf-8", errors="ignore")
        if _APPEL_IA_TEXTE.search(texte):
            notices.append(
                {
                    "skipped": f"{chemin} : appel d'IA en JavaScript ou TypeScript, non jugé",
                    "non_juge": str(chemin),
                }
            )
    return notices


def run_appel_ia_gate(racine: Path) -> GateVerdict:
    """P-06 : racine absente ou sans aucun appel d'IA ni littéral → SKIP tracé, jamais PASS."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, illisibles, mesure = relever_appels_ia(racine)
    notices = [*illisibles, *_notices_hors_python(racine)]
    if not constats and not mesure["connecteurs"] and not mesure["litteraux"]:
        motif = "aucun appel de fournisseur d'IA dans le code Python"
        if notices:
            motif += f" ({len(notices)} fichier(s) non jugé(s) : JS, TS ou illisible)"
        return _non_juge(motif)
    bloquants = [c for c in constats if "regle" in c]
    return GateVerdict(
        gate="appel-ia",
        passed=not bloquants,
        findings=[*constats, *notices, {"connecteurs": str(mesure["connecteurs"])}],
        log_ref=str(racine),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : ``python -m conductor.gates.appel_ia_gate <racine du code>``."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        print("usage: python -m conductor.gates.appel_ia_gate <racine du code>", file=sys.stderr)
        return 2
    verdict = run_appel_ia_gate(Path(args[0]))
    notices = [f["skipped"] for f in verdict.findings if "non_juge" in f]
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"appel-ia gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            connecteurs = next(
                (f["connecteurs"] for f in verdict.findings if "connecteurs" in f), "0"
            )
            print(f"appel-ia gate: PASS — {connecteurs} connecteur(s) jugé(s)")
            for notice in notices:
                print(f"  non jugé : {notice}")
        return 0
    durs = [f for f in verdict.findings if "regle" in f]
    print(f"appel-ia gate: FAIL ({len(durs)} constat(s))", file=sys.stderr)
    for f in durs:
        print(f"  - [{f['regle']}] {f['file']}:{f['ligne']} : {f['issue']}", file=sys.stderr)
        print(f"      remède : {f['remede']}", file=sys.stderr)
    for notice in notices:
        print(f"  non jugé : {notice}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
