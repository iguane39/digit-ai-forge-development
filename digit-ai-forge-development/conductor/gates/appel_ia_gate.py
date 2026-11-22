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

TF-2766 (Produit-12, RS-37, 22/11/2026) ajoute le repli et le banc. 188 brouillons rédigés en
production en 14 jours étaient le modèle d'entrée tel quel (similarité 0,94 à 1,00) : le connecteur
rendait une chaîne vide sur toute erreur, sans trace, et la statistique comptait 188 appels au
fournisseur prévu. Le test de connexion jouait le dernier modèle du catalogue, la rédaction un
autre. Le gate relève donc aussi, dans le code,

- IA1 : un ``except`` qui avale l'erreur d'un appel d'IA sans la relancer, la tracer ni la compter ;
- IA8 : un test de connexion qui joue un modèle choisi à la main (écrit en dur, ``modeles[-1]``,
  ``max``) au lieu du modèle réglé d'un traitement ;

et, sur un BANC (``--banc``, ce que le fournisseur ACTIF a rendu),

- B1 : une sortie vide sans refus déclaré ; B2 : une sortie qui ressemble à son entrée à 0,94 ou
  plus ; B3 : un modèle servi différent du modèle réglé ; B4 : un test de connexion qui ne joue
  pas le modèle réglé du traitement.

TF-2775 (Produit-12, RS-46, 22/11/2026) ajoute le refus. Quand le modèle juge qu'aucune réponse
ne convient, il l'écrit en prose (« Pas de brouillon… ») et le produit le déposait comme brouillon :
7 rédactions réelles sur 20 au banc du 22/11, plus 2 textes ouverts sur « Objet : ». Une consigne
de refus trop large a fait passer les refus à 18 sur 20. Le gate relève donc

- IA7 : un connecteur dont la consigne demande de rédiger, sans ligne de refus convenue nulle part
  dans le code (``MARQUEUR_REFUS``, ``REFUS :``) ;
- B5 : sur le banc, un commentaire du modèle déposé comme texte rédigé, ou une sortie qui s'ouvre
  sur un début interdit (``--debut-interdit``) ;
- B6 : un taux de refus au-delà du seuil donné (``--taux-refus-max``), par traitement ; sans seuil,
  le taux est mesuré et dit « non jugé ».

Ce que le gate ne juge pas (``non_juge``) : la valeur du réglage (un effort mal choisi passe), que
le réglage soit propre à CHAQUE traitement, que le traitement d'une troncature ou d'un refus soit
un échec tracé plutôt qu'un texte rendu, et les connecteurs écrits en TypeScript ou JavaScript.
Il ne juge pas non plus que la ligne de refus soit LUE avant le dépôt (IA7 voit son nom ou sa
forme dans le code, B5 la prouve au banc), ni qu'elle soit bornée aux cas où personne ne lira la
réponse. La mesure sur banc réel reste due avant la mise en production.
"""

from __future__ import annotations

import ast
import difflib
import json
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

# --- Repli silencieux et test de connexion (TF-2766) ------------------------------------------

# Un segment de nom d'appel qui montre l'échec : journal, avertissement, compteur, trace.
_TRACE = re.compile(
    r"(?i)^(?:_?log\w*|journal\w*|warn\w*|error|exception|critical|capture_\w+|trac\w+"
    r"|metric\w*|counter|compt\w+|incr\w*|inc|enregistr\w+)$"
)
_NOM_TEST_CONNEXION = re.compile(
    r"(?i)(?:test|tester|verif\w*|verify|check|ping|sonder)\w*"
    r"(?:connexion|connection|cle|key|fournisseur|provider)|(?:connexion|connection)\w*(?:test|check)"
)

# Mesuré chez Produit-12 : 188 brouillons de production à 0,94 à 1,00 de leur modèle d'entrée.
SEUIL_RESSEMBLANCE = 0.94

# --- Rédaction par IA et sortie de refus (TF-2775) --------------------------------------------

# La consigne d'un traitement de rédaction : elle demande un brouillon, une réponse à un message.
_CONSIGNE_DE_REDACTION = re.compile(
    r"(?i)\b(?:brouillon|r[ée]dige\w*|draft|r[ée]ponse\s+(?:au|à|a)\s+(?:mail|courriel|message))\b"
)
# Le nom d'une ligne de refus convenue (``MARQUEUR_REFUS``, ``ligne_de_refus``) ou la ligne
# elle-même, courte, qui s'ouvre sur ``REFUS :``.
_MARQUEUR_DE_REFUS = re.compile(
    r"(?i)(?:marqueur|ligne|prefixe|prefix|marker|sentinelle|sentinel)_?(?:de_)?refus"
    r"|refus_?(?:marqueur|marker|prefix|prefixe|ligne|convenu)"
)
_LIGNE_DE_REFUS = re.compile(r"(?i)^\s*refus\s*:")
# Un commentaire du modèle qui tient lieu de texte : « Pas de brouillon… », « Je ne peux pas… ».
_COMMENTAIRE_DU_MODELE = re.compile(
    r"(?i)^\s*(?:pas\s+de\s+(?:brouillon|r[ée]ponse)|aucune?\s+(?:r[ée]ponse|brouillon)"
    r"|je\s+(?:ne\s+)?(?:peux|vais|dois)\s+(?:pas|ne)|il\s+n'y\s+a\s+pas\s+(?:lieu|de)"
    r"|no\s+(?:draft|reply|response)|i\s+(?:can't|cannot|won't))"
)

_REMEDES = {
    "IA7": (
        "convenir d'une ligne de refus marquée (`REFUS : <motif>`), la faire reconnaître par le "
        "produit avant tout dépôt, la borner aux cas où personne ne lira la réponse, puis "
        "mesurer le taux de refus sur banc réel (`--banc`, `--taux-refus-max`)"
    ),
    "B5": (
        "reconnaître le refus par sa ligne marquée (`REFUS : <motif>`) avant tout dépôt ; un "
        "commentaire du modèle ou un en-tête hors du texte demandé ne se dépose jamais comme "
        "texte rédigé"
    ),
    "B6": (
        "resserrer la consigne de refus (trop large, elle fait refuser des cas qui ont une "
        "réponse) puis rejouer le banc ; le seuil se choisit avant la mise en production"
    ),
    "B1": (
        "traiter une sortie vide comme un échec nommé, régler la réflexion et la limite de sortie "
        "(IA2) puis rejouer le banc"
    ),
    "B2": (
        "un repli ne livre jamais son entrée : le tracer et le compter (IA1), puis rejouer le "
        "banc avec le fournisseur ACTIF"
    ),
    "B3": (
        "relever le modèle servi dans la réponse du fournisseur, le comparer au réglage et le "
        "tracer ; régler le traitement sur le modèle qui sert"
    ),
    "B4": (
        "jouer, dans le test de connexion, le modèle réglé du traitement testé, un test par "
        "traitement"
    ),
    "IA1": (
        "relancer l'erreur sous un nom (`RedactionEchouee`), ou la tracer ET la compter comme "
        "repli ; une sortie de repli ne ressemble jamais à une sortie réussie"
    ),
    "IA8": (
        "jouer, dans le test de connexion, le modèle réglé du traitement testé (celui que la "
        "production sert), un test par traitement"
    ),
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
    redaction: int = 0  # ligne de la consigne de rédaction d'un connecteur, 0 s'il n'y en a pas
    marqueur_de_refus: bool = False  # le code nomme ou reconnaît une ligne de refus convenue
    replis: list[tuple[int, str]] = field(default_factory=list)  # (ligne, forme du repli)
    tests_de_connexion: list[tuple[int, str]] = field(default_factory=list)  # (ligne, modèle)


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


def _est_appel_ia(n: ast.AST, docstrings: set[int]) -> bool:
    """Un appel de client d'IA, ou l'adresse d'un fournisseur (appel HTTP direct)."""
    if isinstance(n, ast.Call):
        return bool(_APPEL_IA.search(_nom_pointe(n.func)))
    return (
        isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and id(n) not in docstrings
        and len(n.value) < 300
        and bool(_URL_FOURNISSEUR.search(n.value))
    )


def _premier_appel(arbre: ast.AST, docstrings: set[int]) -> int:
    """Ligne du premier appel de fournisseur d'IA du fichier, 0 s'il n'y en a pas."""
    lignes = [
        getattr(n, "lineno", 0) for n in ast.walk(arbre) if _est_appel_ia(n, docstrings)
    ]
    return min(lignes) if lignes else 0


def _fonctions_appelantes(arbre: ast.AST, docstrings: set[int]) -> set[str]:
    """Noms des fonctions qui appellent un fournisseur d'IA, directement ou par une autre
    fonction du même fichier (jusqu'à trois niveaux) : le repli d'un connecteur se pose
    souvent dans la fonction publique, pas dans celle qui porte l'appel."""
    fonctions = [
        f for f in ast.walk(arbre) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    appelantes = {
        f.name for f in fonctions if any(_est_appel_ia(x, docstrings) for x in ast.walk(f))
    }
    for _ in range(3):
        plus = {
            f.name
            for f in fonctions
            if any(
                isinstance(x, ast.Call) and _nom_pointe(x.func).rsplit(".", 1)[-1] in appelantes
                for x in ast.walk(f)
            )
        }
        if plus <= appelantes:
            break
        appelantes |= plus
    return appelantes


def _touche_l_ia(n: ast.AST, appelantes: set[str], docstrings: set[int]) -> bool:
    return any(
        _est_appel_ia(x, docstrings)
        or (isinstance(x, ast.Call) and _nom_pointe(x.func).rsplit(".", 1)[-1] in appelantes)
        for x in ast.walk(n)
    )


def _consigne_de_redaction(arbre: ast.AST, docstrings: set[int]) -> int:
    """Ligne de la première consigne qui demande à l'IA de rédiger un texte, 0 sinon."""
    lignes = [
        n.lineno
        for n in ast.walk(arbre)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and id(n) not in docstrings
        and len(n.value) >= 20
        and _CONSIGNE_DE_REDACTION.search(n.value)
    ]
    return min(lignes) if lignes else 0


def _est_trace(n: ast.AST) -> bool:
    """Un échec se montre : il est relancé, ou tracé, ou compté."""
    for x in ast.walk(n):
        if isinstance(x, ast.Raise):
            return True
        if isinstance(x, ast.Call) and any(
            _TRACE.match(segment) for segment in _nom_pointe(x.func).split(".")
        ):
            return True
    return False


def _replis_silencieux(
    arbre: ast.AST, docstrings: set[int], appelantes: set[str]
) -> list[tuple[int, str]]:
    """(ligne, forme) de chaque handler qui avale l'erreur d'un appel d'IA sans la montrer."""
    trouves: list[tuple[int, str]] = []
    for t in ast.walk(arbre):
        if not isinstance(t, ast.Try) or not any(
            _touche_l_ia(s, appelantes, docstrings) for s in t.body
        ):
            continue
        for h in t.handlers:
            if any(_est_trace(s) for s in h.body):
                continue
            retours = [x for s in h.body for x in ast.walk(s) if isinstance(x, ast.Return)]
            forme = ast.unparse(retours[0]) if retours else "pass"
            trouves.append((h.lineno, forme[:60]))
    return trouves


def _modele_de_l_appel(appel: ast.Call) -> ast.expr | None:
    for mot in appel.keywords:
        if mot.arg in ("model", "modele"):
            return mot.value
    for d in ast.walk(appel):
        if isinstance(d, ast.Dict):
            for cle, valeur in zip(d.keys, d.values, strict=True):
                if isinstance(cle, ast.Constant) and cle.value == "model":
                    return valeur
    return None


def _modele_choisi_a_la_main(valeur: ast.expr) -> bool:
    """Le modèle d'un test de connexion ne vient pas du réglage d'un traitement quand il est écrit
    en dur, tiré d'une liste par son rang (``modeles[-1]``) ou choisi par ``max``/``sorted``."""
    if isinstance(valeur, ast.Constant):
        return isinstance(valeur.value, str)
    if isinstance(valeur, ast.Subscript):
        rang = valeur.slice
        return isinstance(rang, ast.Constant | ast.UnaryOp)
    if isinstance(valeur, ast.Call):
        return _nom_pointe(valeur.func).rsplit(".", 1)[-1] in ("max", "min", "sorted", "next")
    return False


def _tests_de_connexion(arbre: ast.AST) -> list[tuple[int, str]]:
    """(ligne, expression) du modèle joué par un test de connexion qui ne le tient pas d'un
    traitement."""
    trouves: list[tuple[int, str]] = []
    for f in ast.walk(arbre):
        if not isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not _NOM_TEST_CONNEXION.search(f.name):
            continue
        for x in ast.walk(f):
            if isinstance(x, ast.Call) and _APPEL_IA.search(_nom_pointe(x.func)):
                modele = _modele_de_l_appel(x)
                if modele is not None and _modele_choisi_a_la_main(modele):
                    trouves.append((x.lineno, ast.unparse(modele)[:60]))
    return trouves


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
    premier_appel = _premier_appel(arbre, docstrings)
    appelantes = _fonctions_appelantes(arbre, docstrings) if premier_appel else set()
    jetons = _jetons(arbre, docstrings)
    return _Fichier(
        chemin=chemin,
        premier_appel=premier_appel,
        redaction=_consigne_de_redaction(arbre, docstrings) if premier_appel else 0,
        marqueur_de_refus=any(
            _MARQUEUR_DE_REFUS.search(j) or _LIGNE_DE_REFUS.match(j) for j in jetons
        ),
        jetons=jetons,
        arrets_traites=_arrets_traites(arbre),
        litteraux=_litteraux(arbre, docstrings, texte.splitlines()),
        replis=_replis_silencieux(arbre, docstrings, appelantes) if premier_appel else [],
        tests_de_connexion=_tests_de_connexion(arbre) if premier_appel else [],
    )


# --- Le gate ---------------------------------------------------------------------------------


def _constats_du_connecteur(f: _Fichier) -> list[dict[str, str]]:
    constats: list[dict[str, str]] = []
    for ligne, forme in f.replis:
        constats.append(
            _constat(
                "IA1",
                f.chemin,
                ligne,
                f"l'erreur d'un appel d'IA est avalée sans trace ni échec (`{forme}`) : un repli "
                "silencieux remplace la fonction, et la production ne le voit pas",
            )
        )
    for ligne, modele in f.tests_de_connexion:
        constats.append(
            _constat(
                "IA8",
                f.chemin,
                ligne,
                f"le test de connexion joue `{modele}`, un modèle choisi à la main : il valide "
                "un autre modèle que celui que chaque traitement sert",
            )
        )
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
    redacteurs: list[_Fichier] = []
    alerte_de_peremption = False
    refus_convenu = False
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
        if f.redaction:
            redacteurs.append(f)
        refus_convenu = refus_convenu or f.marqueur_de_refus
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
    if redacteurs and not refus_convenu:
        for f in redacteurs:
            constats.append(
                _constat(
                    "IA7",
                    f.chemin,
                    f.redaction,
                    "traitement de rédaction par IA sans sortie de refus convenue : quand le "
                    "modèle juge qu'aucune réponse ne convient, il l'écrit en prose, et ce "
                    "commentaire part comme texte rédigé",
                )
            )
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


# --- Le banc : ce que le fournisseur ACTIF a rendu (TF-2766) ---------------------------------


class BancIllisible(ValueError):
    """Le fichier de banc est illisible ou n'a pas la forme attendue."""


def _lire_banc(chemin: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Les mesures et les tests de connexion d'un banc JSON : une liste de mesures, ou un objet
    ``{"mesures": [...], "test_connexion": [...]}``."""
    try:
        brut = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BancIllisible(f"banc illisible : {chemin} ({exc})") from exc
    connexions: object = []
    if isinstance(brut, dict):
        mesures: object = brut.get("mesures")
        connexions = brut.get("test_connexion", [])
    else:
        mesures = brut
    if not isinstance(mesures, list) or not isinstance(connexions, list):
        raise BancIllisible(f"banc illisible : {chemin} (une liste de mesures est attendue)")
    if not all(isinstance(m, dict) for m in [*mesures, *connexions]):
        raise BancIllisible(f"banc illisible : {chemin} (chaque mesure est un objet)")
    return mesures, connexions


def _ressemblance(a: str, b: str) -> float:
    a, b = " ".join(a.split())[:4000], " ".join(b.split())[:4000]
    if not a or not b:
        return 0.0
    comparaison = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if comparaison.real_quick_ratio() < SEUIL_RESSEMBLANCE:
        return 0.0
    return comparaison.ratio()


def relever_banc(
    chemin: Path,
    *,
    taux_refus_max: float | None = None,
    debuts_interdits: Sequence[str] = (),
) -> tuple[list[dict[str, str]], list[dict[str, str]], int]:
    """Constats bloquants, notices non bloquantes et nombre de mesures d'un banc."""
    mesures, connexions = _lire_banc(chemin)
    refus_par_traitement: dict[str, list[int]] = {}  # traitement → [refus, mesures]
    constats: list[dict[str, str]] = []
    notices: list[dict[str, str]] = []

    def constat(regle: str, i: int, issue: str, objet: str = "mesure") -> None:
        constats.append(_constat(regle, chemin, i, f"{objet} {i} : {issue}"))

    reglages: dict[str, set[str]] = {}
    sans_modele_servi = 0
    for i, m in enumerate(mesures, start=1):
        traitement = str(m.get("traitement") or "(sans nom)")
        entree = str(m.get("entree") or "")
        sortie = str(m.get("sortie") or "")
        refus = m.get("refus") is True
        compte = refus_par_traitement.setdefault(traitement, [0, 0])
        compte[0] += int(refus)
        compte[1] += 1
        regle, servi = m.get("modele_regle"), m.get("modele_servi")
        if regle:
            reglages.setdefault(traitement, set()).add(str(regle))
        if regle and servi and regle != servi:
            constat(
                "B3", i, f"« {traitement} » est réglé sur `{regle}` mais le fournisseur a servi "
                f"`{servi}`",
            )
        elif regle and not servi:
            sans_modele_servi += 1
        if not sortie.strip() and not refus:
            constat("B1", i, f"« {traitement} » rend une sortie vide, sans refus déclaré")
        elif sortie.strip() and _ressemblance(entree, sortie) >= SEUIL_RESSEMBLANCE:
            constat(
                "B2", i, f"« {traitement} » rend son entrée à l'identique (ressemblance "
                f"≥ {SEUIL_RESSEMBLANCE:.2f}) : un repli a pris la place de la fonction",
            )
        if sortie.strip() and not refus:
            if _COMMENTAIRE_DU_MODELE.match(sortie):
                constat(
                    "B5", i, f"« {traitement} » dépose un commentaire du modèle comme texte "
                    f"rédigé (« {' '.join(sortie.split())[:40]} »)",
                )
            for debut in debuts_interdits:
                if sortie.lstrip().casefold().startswith(debut.casefold()):
                    constat(
                        "B5", i, f"« {traitement} » ouvre sur « {debut} », un en-tête hors du "
                        "texte demandé",
                    )
    for traitement, (n_refus, total) in sorted(refus_par_traitement.items()):
        taux = n_refus / total
        if taux_refus_max is not None and taux > taux_refus_max:
            constats.append(
                _constat(
                    "B6", chemin, len(mesures), f"taux de refus de « {traitement} » : "
                    f"{n_refus} sur {total} ({taux:.0%}), au-delà du seuil de "
                    f"{taux_refus_max:.0%}",
                )
            )
        elif n_refus and taux_refus_max is None:
            notices.append(
                {
                    "skipped": f"{chemin} : « {traitement} » {n_refus} refus sur {total} "
                    f"({taux:.0%}), aucun seuil fourni (`--taux-refus-max`), non jugé",
                    "non_juge": str(chemin),
                }
            )
    for j, c in enumerate(connexions, start=1):
        traitement = str(c.get("traitement") or "(sans nom)")
        joue = str(c.get("modele") or "")
        regles = reglages.get(traitement)
        if not regles:
            constat(
                "B4", j, f"« {traitement} » n'a aucune mesure réglée à laquelle se comparer",
                "test de connexion",
            )
        elif joue not in regles:
            constat(
                "B4", j, f"« {traitement} » joue `{joue}`, le traitement est réglé sur "
                f"`{', '.join(sorted(regles))}`",
                "test de connexion",
            )
    if sans_modele_servi:
        notices.append(
            {
                "skipped": f"{chemin} : {sans_modele_servi} mesure(s) sans `modele_servi` relevé "
                "dans la réponse du fournisseur, le modèle réellement servi n'est pas comparé",
                "non_juge": str(chemin),
            }
        )
    return constats, notices, len(mesures)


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


def run_appel_ia_gate(
    racine: Path,
    banc: Path | None = None,
    *,
    taux_refus_max: float | None = None,
    debuts_interdits: Sequence[str] = (),
) -> GateVerdict:
    """P-06 : racine absente ou sans aucun appel d'IA ni littéral, et sans banc → SKIP tracé,
    jamais PASS. Un banc illisible lève ``BancIllisible`` : un banc demandé et non lu n'est
    pas un banc passé."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, illisibles, mesure = relever_appels_ia(racine)
    notices = [*illisibles, *_notices_hors_python(racine)]
    mesures = 0
    if banc is not None:
        constats_banc, notices_banc, mesures = relever_banc(
            banc, taux_refus_max=taux_refus_max, debuts_interdits=debuts_interdits
        )
        constats += constats_banc
        notices += notices_banc
    if not constats and not mesure["connecteurs"] and not mesure["litteraux"] and not mesures:
        motif = "aucun appel de fournisseur d'IA dans le code Python"
        if notices:
            motif += f" ({len(notices)} fichier(s) non jugé(s) : JS, TS ou illisible)"
        return _non_juge(motif)
    bloquants = [c for c in constats if "regle" in c]
    return GateVerdict(
        gate="appel-ia",
        passed=not bloquants,
        findings=[
            *constats,
            *notices,
            {"connecteurs": str(mesure["connecteurs"]), "mesures": str(mesures)},
        ],
        log_ref=str(racine),
    )


_USAGE = (
    "usage: python -m conductor.gates.appel_ia_gate <racine du code> [--banc <fichier.json>] "
    "[--taux-refus-max <0 à 1>] [--debut-interdit <texte>]…"
)


@dataclass
class _Ligne:
    racine: Path
    banc: Path | None = None
    taux_refus_max: float | None = None
    debuts_interdits: list[str] = field(default_factory=list)


def _lire_argv(args: Sequence[str]) -> _Ligne | None:
    """La ligne de commande lue ; ``None`` si ce n'est pas celle du gate."""
    positionnels: list[str] = []
    ligne = _Ligne(racine=Path())
    i = 0
    while i < len(args):
        option = args[i]
        valeur = args[i + 1] if i + 1 < len(args) else None
        if option == "--banc" and valeur is not None:
            ligne.banc = Path(valeur)
            i += 1
        elif option == "--debut-interdit" and valeur is not None:
            ligne.debuts_interdits.append(valeur)
            i += 1
        elif option == "--taux-refus-max" and valeur is not None:
            try:
                ligne.taux_refus_max = float(valeur)
            except ValueError:
                return None
            if not 0 <= ligne.taux_refus_max <= 1:
                return None
            i += 1
        elif option.startswith("--"):
            return None
        else:
            positionnels.append(option)
        i += 1
    if len(positionnels) != 1:
        return None
    ligne.racine = Path(positionnels[0])
    return ligne


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : ``python -m conductor.gates.appel_ia_gate <racine du code> [--banc <json>]
    [--taux-refus-max <0 à 1>] [--debut-interdit <texte>]…``."""
    lu = _lire_argv(list(sys.argv[1:] if argv is None else argv))
    if lu is None:
        print(_USAGE, file=sys.stderr)
        return 2
    try:
        verdict = run_appel_ia_gate(
            lu.racine,
            lu.banc,
            taux_refus_max=lu.taux_refus_max,
            debuts_interdits=lu.debuts_interdits,
        )
    except BancIllisible as exc:
        print(f"appel-ia gate: {exc}", file=sys.stderr)
        return 2
    notices = [f["skipped"] for f in verdict.findings if "non_juge" in f]
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"appel-ia gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            comptes = next((f for f in verdict.findings if "connecteurs" in f), {})
            mesures = comptes.get("mesures", "0")
            banc = f", {mesures} mesure(s) de banc" if mesures != "0" else ""
            connecteurs = comptes.get("connecteurs", "0")
            print(f"appel-ia gate: PASS — {connecteurs} connecteur(s) jugé(s){banc}")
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
