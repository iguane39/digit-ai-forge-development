"""Gate « pile isolée » (TF-3003, TF-3010) — la dix-huitième discipline devient oracle exécutable.

Convention documentée dans `../../docs/run-playbook.md` § « Produit livrable — disciplines de
production » : la pile Docker d'un produit se lance PLUSIEURS FOIS sur un même poste, par des
agents d'une même vague ou par des sessions du même produit, sans que l'une prenne ce qui est à
l'autre. Ses ports hôte, son nom de projet, ses noms d'images, de conteneurs, de volumes et de
réseaux se règlent donc par l'environnement ; une valeur écrite en dur est une ressource que
deux piles se disputent.

MESURES FONDATRICES (Produit-82, 01/12/2026, deux retours distincts) :

- RT-107 (TF-3003) : les ports et le nom de projet de `docker-compose.yml` étaient fixes. Les deux
  vagues du 01/12 ont tourné avec UN agent chacune (3 h 37, puis plus de 4 h), alors que leurs
  fichiers se découpaient en groupes indépendants : plus de 7 h d'agents en série sur la journée.
- RT-114 (TF-3010) : pendant une mesure de durée des tests, une autre session du produit a
  reconstruit une image de conteneur au nom commun à toutes les sessions. La mesure, jouée dans le
  dossier partagé, a échoué pour cette seule cause : 27,1 minutes de série perdues et un essai
  entier rejoué.

Le gate relève, dans les fichiers compose du produit (`docker-compose*.yml|yaml`,
`compose*.yml|yaml`) et dans ses scripts de lancement (Makefile, `*.mk`, `*.sh`, `*.ps1`,
`justfile`) :

- I1 : un port hôte fixe (`"8000:8000"`, `published: 8080`). Réglable : `"${PORT_API:-8000}:8000"`,
  ou le seul port du conteneur (`"8000"`, le poste choisit le port hôte) ;
- I2 : un `container_name` écrit en dur ;
- I3 : un nom de projet Compose écrit en dur dans un script (`docker compose -p produit`,
  `COMPOSE_PROJECT_NAME=produit`, `COMPOSE_PROJECT_NAME := produit`) ;
- I4 : un service construit (`build:`) dont l'image porte un nom écrit en dur
  (`image: produit-api`) : deux copies de travail reconstruisent la même étiquette ;
- I5 : un volume ou un réseau déclaré avec un `name:` en dur, hors `external` : deux piles écrivent
  dans le même volume.

Exemption d'une ligne, quand le partage est voulu (une pile de production, un volume externe
nommé) : le commentaire `# pile-isolee: fixe voulu`, sur la ligne ou sur la ligne qui la précède.

Ce que le gate ne juge pas (``non_juge``) : qu'une pile réglable soit RÉGLÉE par la session qui la
lance (le gate lit la forme du fichier, pas l'environnement de l'appel) ; un nom de projet posé
dans un fichier d'environnement (`.env*`, jamais lus) ou dans la ligne de commande d'une chaîne
CI ; un `name:` de premier niveau écrit en dur dans le fichier compose (sa priorité sur
`COMPOSE_PROJECT_NAME` n'a pas été mesurée) ; un port fixé par `network_mode: host` ou par l'image
elle-même ; un fichier compose généré ou inclus par `include:` ; et un produit sans fichier
compose (rendu SKIP).
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

import yaml

from conductor.contracts import GateVerdict

_PARTIES_EXCLUES = frozenset(
    {
        "node_modules", ".venv", "venv", "vendor", "dist", "build", "__pycache__", ".git",
        "site-packages", ".mypy_cache", ".pytest_cache",
    }
)
_GATE_ENTIER = "gate entier"
_EXEMPTION = "pile-isolee: fixe voulu"
_NOM_COMPOSE = re.compile(r"^(?:docker-)?compose[\w.-]*\.ya?ml$")
_NOM_SCRIPT = re.compile(r"^(?:g?makefile|justfile|[\w.-]+\.(?:mk|sh|ps1))$", re.IGNORECASE)
_INTERPOLATION = re.compile(r"\$\{[^}]*\}|\$\w+")
_PORT_FIXE = re.compile(r"^\d+$")
_PROJET_EN_LIGNE = re.compile(r"(?:^|\s)(?:-p|--project-name)(?:\s+|=)(?P<nom>[^\s;&|]+)")
_PROJET_PAR_VARIABLE = re.compile(
    r"\bCOMPOSE_PROJECT_NAME\s*(?P<op>\?=|:=|=)\s*(?P<nom>[^\s;&|#]*)"
)

_REMEDES = {
    "I1": (
        "rendre le port hôte réglable en gardant la valeur actuelle par défaut : "
        "`\"${PORT_API:-8000}:8000\"` ; ou ne publier que le port du conteneur (`\"8000\"`), le "
        "poste choisit alors le port hôte"
    ),
    "I2": (
        "retirer `container_name` (Compose nomme le conteneur d'après le nom du projet) ; sinon "
        "le suffixer par la pile : `produit-api-${PILE:-local}`"
    ),
    "I3": (
        "lire le nom du projet de l'environnement, suffixé par la pile : "
        "`export COMPOSE_PROJECT_NAME ?= produit-$(PILE)` dans un Makefile (sans `export`, Make ne "
        "le transmet pas à la commande), "
        "`-p \"produit-${PILE:-local}\"` dans un script"
    ),
    "I4": (
        "retirer `image:` (Compose nomme l'image d'après le nom du projet) ; sinon suffixer son "
        "étiquette par la pile : `produit-api:${PILE:-local}`"
    ),
    "I5": (
        "retirer `name:` (Compose préfixe le volume ou le réseau du nom du projet) ; sinon le "
        "suffixer par la pile : `produit-donnees-${PILE:-local}` ; un volume externe voulu se "
        "déclare `external: true`"
    ),
}


def _constat(regle: str, fichier: Path | str, ligne: int, issue: str) -> dict[str, str]:
    return {
        "regle": regle,
        "file": f"{fichier}:{ligne}",
        "issue": issue,
        "remede": _REMEDES[regle],
    }


def _sans_partie_exclue(racine: Path, chemin: Path) -> bool:
    return not any(p in _PARTIES_EXCLUES for p in chemin.relative_to(racine).parts[:-1])


def _lire(chemin: Path) -> str:
    return chemin.read_text(encoding="utf-8", errors="replace")


def _fichiers(racine: Path, motif: re.Pattern[str]) -> Iterator[Path]:
    for chemin in sorted(racine.rglob("*")):
        if (
            chemin.is_file()
            and motif.match(chemin.name)
            and _sans_partie_exclue(racine, chemin)
        ):
            yield chemin


def _exempte(lignes: list[str], ligne: int) -> bool:
    """Le commentaire d'exemption sur la ligne (1-based) ou sur celle qui la précède."""
    if _EXEMPTION in lignes[ligne - 1]:
        return True
    precedente = lignes[ligne - 2].lstrip() if ligne >= 2 else ""
    return precedente.startswith("#") and _EXEMPTION in precedente


def _litteral(valeur: str) -> bool:
    return bool(valeur.strip()) and "$" not in valeur


# --- Lecture d'un fichier compose -------------------------------------------------------------


def _paires(noeud: yaml.Node | None) -> list[tuple[str, yaml.Node]]:
    """Les paires (clé scalaire, valeur) d'une table, fusions `<<` développées."""
    if not isinstance(noeud, yaml.MappingNode):
        return []
    sortie: list[tuple[str, yaml.Node]] = []
    for cle, valeur in noeud.value:
        if not isinstance(cle, yaml.ScalarNode):
            continue
        if cle.value == "<<":
            fusions = valeur.value if isinstance(valeur, yaml.SequenceNode) else [valeur]
            for fusion in fusions:
                sortie.extend(_paires(fusion))
        else:
            sortie.append((cle.value, valeur))
    return sortie


def _champ(noeud: yaml.Node | None, nom: str) -> yaml.Node | None:
    return next((v for k, v in reversed(_paires(noeud)) if k == nom), None)


def _scalaire(noeud: yaml.Node | None) -> str | None:
    return noeud.value if isinstance(noeud, yaml.ScalarNode) else None


def _ligne(noeud: yaml.Node) -> int:
    return int(noeud.start_mark.line) + 1


def _port_hote_fixe(port: yaml.Node) -> str | None:
    """Le port hôte écrit en dur d'une entrée `ports:`, ou None (réglable, éphémère ou plage)."""
    if isinstance(port, yaml.ScalarNode):
        texte = _INTERPOLATION.sub("$V", port.value.strip().split("/")[0])
        if ":" not in texte:
            return None  # port du conteneur seul : le poste choisit le port hôte
        gauche = texte.rsplit(":", 1)[0]
        if gauche.startswith("[") and gauche.endswith("]"):
            return None  # adresse seule, port hôte laissé au poste
        hote = gauche.rsplit(":", 1)[-1]
        return hote if _PORT_FIXE.match(hote) else None
    publie = _scalaire(_champ(port, "published"))
    if publie is not None and _PORT_FIXE.match(publie.strip()):
        return publie.strip()
    return None


def _releve_compose(chemin: Path, texte: str) -> list[dict[str, str]]:
    """I1, I2, I4 et I5 d'un fichier compose lisible."""
    racine = yaml.compose(texte)
    lignes = texte.splitlines()
    constats: list[dict[str, str]] = []

    def ajouter(regle: str, ligne: int, issue: str) -> None:
        if not _exempte(lignes, ligne):
            constats.append(_constat(regle, chemin, ligne, issue))

    for service, definition in _paires(_champ(racine, "services")):
        ports = _champ(definition, "ports")
        for port in ports.value if isinstance(ports, yaml.SequenceNode) else []:
            hote = _port_hote_fixe(port)
            if hote is not None:
                ajouter(
                    "I1",
                    _ligne(port),
                    f"le service `{service}` publie le port hôte {hote} en dur : deux piles du "
                    "même poste se disputent ce port, la seconde ne démarre pas",
                )
        nom = _champ(definition, "container_name")
        if nom is not None and _litteral(_scalaire(nom) or ""):
            ajouter(
                "I2",
                _ligne(nom),
                f"le service `{service}` fixe `container_name: {_scalaire(nom)}` : un second "
                "lancement du produit refuse de créer un conteneur du même nom",
            )
        image = _champ(definition, "image")
        if (
            _champ(definition, "build") is not None
            and image is not None
            and _litteral(_scalaire(image) or "")
        ):
            ajouter(
                "I4",
                _ligne(image),
                f"le service `{service}` est construit sous le nom fixe "
                f"`{_scalaire(image)}` : la reconstruction d'une session remplace l'image "
                "que les autres sessions utilisent",
            )
    for rubrique in ("volumes", "networks"):
        for ressource, definition in _paires(_champ(racine, rubrique)):
            nom = _champ(definition, "name")
            externe = _champ(definition, "external")
            if externe is not None and (
                not isinstance(externe, yaml.ScalarNode) or externe.value.lower() == "true"
            ):
                continue  # ressource externe : le partage est voulu
            if nom is not None and _litteral(_scalaire(nom) or ""):
                ajouter(
                    "I5",
                    _ligne(nom),
                    f"{'le volume' if rubrique == 'volumes' else 'le réseau'} `{ressource}` "
                    f"s'appelle `{_scalaire(nom)}` en dur : deux piles écrivent dans la même "
                    "ressource",
                )
    return constats


# --- Lecture d'un script de lancement ---------------------------------------------------------


def _releve_script(chemin: Path, texte: str) -> list[dict[str, str]]:
    """I3 : un nom de projet Compose écrit en dur dans un script."""
    lignes = texte.splitlines()
    constats: list[dict[str, str]] = []
    for numero, ligne in enumerate(lignes, start=1):
        if ligne.lstrip().startswith("#") or _exempte(lignes, numero):
            continue
        noms: list[str] = []
        if "compose" in ligne:
            noms += [m.group("nom") for m in _PROJET_EN_LIGNE.finditer(ligne)]
        noms += [
            m.group("nom")
            for m in _PROJET_PAR_VARIABLE.finditer(ligne)
            if m.group("op") != "?="
        ]
        for nom in noms:
            if _litteral(nom.strip("\"'")):
                constats.append(
                    _constat(
                        "I3",
                        chemin,
                        numero,
                        f"le nom de projet Compose est écrit en dur (`{nom}`) : deux copies de "
                        "travail lancent la même pile et se remplacent mutuellement",
                    )
                )
    return constats


# --- Le gate ----------------------------------------------------------------------------------


def releve_piles(racine: Path) -> tuple[list[dict[str, str]], int, int]:
    """Les constats I1 à I5, le nombre de fichiers compose jugés et celui des illisibles."""
    constats: list[dict[str, str]] = []
    jugees = 0
    illisibles = 0
    for chemin in _fichiers(racine, _NOM_COMPOSE):
        try:
            constats += _releve_compose(chemin, _lire(chemin))
        except yaml.YAMLError:
            illisibles += 1
            continue
        jugees += 1
    if jugees:
        for chemin in _fichiers(racine, _NOM_SCRIPT):
            constats += _releve_script(chemin, _lire(chemin))
    return constats, jugees, illisibles


def run_pile_isolee_gate(racine: Path) -> GateVerdict:
    """P-06 : racine absente, sans fichier compose ou illisible → SKIP tracé, jamais PASS."""
    if not racine.exists():
        return _non_juge(f"racine absente : {racine}")
    constats, jugees, illisibles = releve_piles(racine)
    if not jugees:
        if illisibles:
            return _non_juge(f"{illisibles} fichier(s) compose illisible(s), aucun jugé")
        return _non_juge("aucun fichier compose (`docker-compose*.yml`, `compose*.yml`)")
    return GateVerdict(
        gate="pile-isolee",
        passed=not constats,
        findings=[*constats, {"fichiers": str(jugees), "illisibles": str(illisibles)}],
        log_ref=str(racine),
    )


def _non_juge(motif: str) -> GateVerdict:
    return GateVerdict(
        gate="pile-isolee",
        passed=True,
        findings=[{"skipped": motif, "non_juge": _GATE_ENTIER}],
    )


_USAGE = "usage: python -m conductor.gates.pile_isolee_gate <racine du produit>"


def _afficher(verdict: GateVerdict) -> int:
    if verdict.passed:
        entier = [f["skipped"] for f in verdict.findings if f.get("non_juge") == _GATE_ENTIER]
        if entier:
            print(f"pile-isolee gate: SKIP (non jugé) — {' ; '.join(entier)}")
        else:
            comptes = next((f for f in verdict.findings if "fichiers" in f), {})
            print(
                f"pile-isolee gate: PASS — {comptes.get('fichiers', '0')} fichier(s) compose, "
                "ports, noms et ressources réglables"
            )
        return 0
    durs = [f for f in verdict.findings if "regle" in f]
    print(f"pile-isolee gate: FAIL ({len(durs)} constat(s))", file=sys.stderr)
    for f in durs:
        print(f"  - [{f['regle']}] {f['file']} : {f['issue']}", file=sys.stderr)
        print(f"      remède : {f['remede']}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entrée CLI : la racine du produit."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1 and not args[0].startswith("--"):
        return _afficher(run_pile_isolee_gate(Path(args[0])))
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
