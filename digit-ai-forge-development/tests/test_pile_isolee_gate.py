"""Gate « pile isolée » (TF-3003, TF-3010) : une pile Docker se lance plusieurs fois sur un poste.

Recette double sens, mesurée chez Produit-82 le 01/12/2026 : les ports et le nom de projet fixes
ont tenu deux vagues à un seul agent (RT-107), et un nom d'image commun à toutes les sessions a fait
échouer une mesure de durée (RT-114). Chaque règle a sa fixture rouge, la forme du défaut, et sa
fixture verte, le remède joué sur le même fichier. La méthode que le gate ne juge pas (la mesure
jouée depuis un commit) a sa preuve ici : le remède cité par le playbook est rejoué.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import re
import shutil
import subprocess
import tarfile
import textwrap
from pathlib import Path

import pytest

from conductor.gates.pile_isolee_gate import (
    _REMEDES,
    main,
    releve_piles,
    run_pile_isolee_gate,
)

# --- Le produit mesuré : tout y est fixe ------------------------------------------------------

COMPOSE_MESURE = """\
services:
  api:
    build: ./backend
    image: produit-api
    container_name: produit-api
    ports:
      - "8000:8000"
  db:
    image: postgres:16
    ports:
      - "127.0.0.1:5432:5432"
    volumes:
      - donnees:/var/lib/postgresql/data
volumes:
  donnees:
    name: produit-donnees
"""

COMPOSE_REGLABLE = """\
services:
  api:
    build: ./backend
    image: produit-api:${PILE:-local}
    ports:
      - "${PORT_API:-8000}:8000"
  db:
    image: postgres:16
    ports:
      - "127.0.0.1:${PORT_DB:-5432}:5432"
    volumes:
      - donnees:/var/lib/postgresql/data
volumes:
  donnees:
"""

MAKEFILE_MESURE = "test:\n\tdocker compose -p produit up -d --wait\n\tpytest\n"
MAKEFILE_REGLABLE = (
    "export PILE ?= local\nexport COMPOSE_PROJECT_NAME ?= produit-$(PILE)\n"
    "test:\n\tdocker compose up -d --wait\n\tpytest\n"
)


def _produit(racine: Path, compose: str = COMPOSE_REGLABLE, makefile: str | None = None) -> Path:
    racine.mkdir(parents=True, exist_ok=True)
    (racine / "docker-compose.yml").write_text(compose, encoding="utf-8")
    if makefile is not None:
        (racine / "Makefile").write_text(makefile, encoding="utf-8")
    return racine


def _regles(racine: Path) -> list[str]:
    verdict = run_pile_isolee_gate(racine)
    return [f["regle"] for f in verdict.findings if "regle" in f]


def _constats(racine: Path, regle: str) -> list[dict[str, str]]:
    return [f for f in run_pile_isolee_gate(racine).findings if f.get("regle") == regle]


# --- Fixture verte : tout se règle ------------------------------------------------------------


def test_une_pile_dont_les_ports_et_les_noms_se_reglent_passe(tmp_path: Path) -> None:
    verdict = run_pile_isolee_gate(_produit(tmp_path, makefile=MAKEFILE_REGLABLE))

    assert verdict.passed, verdict.findings
    assert verdict.gate == "pile-isolee"
    assert {"fichiers": "1", "illisibles": "0"} in verdict.findings
    assert [f for f in verdict.findings if "regle" in f] == []


# --- Fixture rouge : le produit mesuré --------------------------------------------------------


def test_le_produit_mesure_est_refuse_par_les_cinq_regles(tmp_path: Path) -> None:
    racine = _produit(tmp_path, COMPOSE_MESURE, MAKEFILE_MESURE)

    verdict = run_pile_isolee_gate(racine)

    assert not verdict.passed
    regles = sorted({f["regle"] for f in verdict.findings if "regle" in f})
    assert regles == ["I1", "I2", "I3", "I4", "I5"]


def test_le_remede_joue_fait_passer_le_meme_produit(tmp_path: Path) -> None:
    racine = _produit(tmp_path, COMPOSE_MESURE, MAKEFILE_MESURE)
    assert not run_pile_isolee_gate(racine).passed

    _produit(racine, COMPOSE_REGLABLE, MAKEFILE_REGLABLE)

    assert _regles(racine) == []
    assert run_pile_isolee_gate(racine).passed


# --- I1 : le port hôte ------------------------------------------------------------------------


def test_i1_chaque_port_hote_fixe_est_nomme_avec_sa_ligne(tmp_path: Path) -> None:
    constats = _constats(_produit(tmp_path, COMPOSE_MESURE), "I1")

    assert len(constats) == 2
    assert constats[0]["file"].endswith("docker-compose.yml:7"), "la ligne du port est nommée"
    assert constats[1]["file"].endswith("docker-compose.yml:11")
    assert "8000" in constats[0]["issue"] and "`api`" in constats[0]["issue"]
    assert "${PORT_API:-8000}" in constats[0]["remede"]


@pytest.mark.parametrize(
    "port",
    [
        "8000:8000",
        "127.0.0.1:8000:8000",
        "8000:8000/tcp",
        "${IP:-127.0.0.1}:8000:8000",
        "[::1]:8000:8000",
    ],
)
def test_i1_les_formes_de_port_hote_fixe_sont_refusees(tmp_path: Path, port: str) -> None:
    compose = f'services:\n  api:\n    image: x\n    ports:\n      - "{port}"\n'

    assert _regles(_produit(tmp_path, compose)) == ["I1"]


@pytest.mark.parametrize(
    "port",
    [
        "${PORT_API:-8000}:8000",
        "${PORT_API}:${PORT_API}",
        "$PORT_API:8000",
        "8000",
        "8000/tcp",
        "127.0.0.1::8000",
        "8000-8010:8000",
        "[::1]:8000",
    ],
)
def test_i1_un_port_reglable_ou_choisi_par_le_poste_passe(tmp_path: Path, port: str) -> None:
    compose = f'services:\n  api:\n    image: x\n    ports:\n      - "{port}"\n'

    assert run_pile_isolee_gate(_produit(tmp_path, compose)).passed


def test_i1_la_syntaxe_longue_est_lue(tmp_path: Path) -> None:
    fixe = (
        "services:\n  api:\n    image: x\n    ports:\n      - target: 80\n"
        "        published: 8080\n"
    )
    reglable = (
        "services:\n  api:\n    image: x\n    ports:\n      - target: 80\n"
        '        published: "${PORT_WEB:-8080}"\n'
    )
    sans_hote = "services:\n  api:\n    image: x\n    ports:\n      - target: 80\n"

    assert _regles(_produit(tmp_path / "a", fixe)) == ["I1"]
    assert run_pile_isolee_gate(_produit(tmp_path / "b", reglable)).passed
    assert run_pile_isolee_gate(_produit(tmp_path / "c", sans_hote)).passed


def test_i1_une_fusion_de_table_est_developpee(tmp_path: Path) -> None:
    compose = (
        "x-api: &api\n  image: x\n  ports:\n    - \"8000:8000\"\n"
        "services:\n  api:\n    <<: *api\n"
    )

    assert _regles(_produit(tmp_path, compose)) == ["I1"]


# --- I2 : le nom du conteneur -----------------------------------------------------------------


def test_i2_un_container_name_en_dur_est_refuse_puis_le_remede_passe(tmp_path: Path) -> None:
    fixe = "services:\n  api:\n    image: x\n    container_name: produit-api\n"
    constats = _constats(_produit(tmp_path, fixe), "I2")

    assert len(constats) == 1
    assert constats[0]["file"].endswith(":4")
    assert "produit-api" in constats[0]["issue"]

    suffixe = "services:\n  api:\n    image: x\n    container_name: produit-api-${PILE:-local}\n"
    assert run_pile_isolee_gate(_produit(tmp_path, suffixe)).passed
    retire = "services:\n  api:\n    image: x\n"
    assert run_pile_isolee_gate(_produit(tmp_path, retire)).passed


# --- I3 : le nom de projet dans les scripts ---------------------------------------------------


@pytest.mark.parametrize(
    "ligne",
    [
        "\tdocker compose -p produit up",
        "\tdocker compose --project-name produit up",
        "\tdocker-compose --project-name=produit up",
        "\tdocker compose -p 'produit' up",
        "COMPOSE_PROJECT_NAME := produit",
        "COMPOSE_PROJECT_NAME = produit",
        "export COMPOSE_PROJECT_NAME=produit",
    ],
)
def test_i3_un_nom_de_projet_en_dur_est_refuse(tmp_path: Path, ligne: str) -> None:
    racine = _produit(tmp_path, makefile=f"test:\n{ligne}\n")

    constats = _constats(racine, "I3")

    assert len(constats) == 1
    assert constats[0]["file"].endswith("Makefile:2") and "produit" in constats[0]["issue"]
    assert "${PILE:-local}" in constats[0]["remede"]


@pytest.mark.parametrize(
    "ligne",
    [
        "\tdocker compose -p produit-$(PILE) up",
        '\tdocker compose -p "produit-${PILE:-local}" up',
        "\tdocker compose up",
        "COMPOSE_PROJECT_NAME ?= produit",
        "COMPOSE_PROJECT_NAME ?= produit-$(PILE)",
        "export COMPOSE_PROJECT_NAME ?= produit-$(PILE)",
        "COMPOSE_PROJECT_NAME = produit-$(PILE)",
        "export COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME:-produit}",
        "# docker compose -p produit up",
        "\tpip install -p produit",
    ],
)
def test_i3_un_nom_reglable_ou_une_ligne_etrangere_passe(tmp_path: Path, ligne: str) -> None:
    racine = _produit(tmp_path, makefile=f"test:\n{ligne}\n")

    assert run_pile_isolee_gate(racine).passed, ligne


def test_i3_un_script_shell_est_lu_aussi(tmp_path: Path) -> None:
    racine = _produit(tmp_path)
    (racine / "scripts").mkdir()
    (racine / "scripts" / "serie.sh").write_text(
        "#!/bin/sh\ndocker compose -p produit up -d\n", encoding="utf-8"
    )

    constats = _constats(racine, "I3")

    assert len(constats) == 1 and constats[0]["file"].endswith("serie.sh:2")


def test_i3_un_script_sans_fichier_compose_n_est_pas_juge(tmp_path: Path) -> None:
    (tmp_path / "Makefile").write_text(MAKEFILE_MESURE, encoding="utf-8")

    assert run_pile_isolee_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


# --- I4 : l'image construite ------------------------------------------------------------------


def test_i4_une_image_construite_sous_un_nom_fixe_est_refusee(tmp_path: Path) -> None:
    fixe = "services:\n  api:\n    build: .\n    image: produit-api\n"
    constats = _constats(_produit(tmp_path, fixe), "I4")

    assert len(constats) == 1
    assert constats[0]["file"].endswith(":4")
    assert "produit-api" in constats[0]["issue"]


@pytest.mark.parametrize(
    "service",
    [
        "    build: .\n    image: produit-api:${PILE:-local}\n",
        "    build: .\n",
        "    image: postgres:16\n",
        "    build:\n      context: .\n    image: ${REGISTRE:-local}/produit\n",
    ],
)
def test_i4_un_service_sans_nom_d_image_fige_passe(tmp_path: Path, service: str) -> None:
    assert run_pile_isolee_gate(_produit(tmp_path, f"services:\n  api:\n{service}")).passed


# --- I5 : les volumes et les réseaux ----------------------------------------------------------


@pytest.mark.parametrize("rubrique", ["volumes", "networks"])
def test_i5_une_ressource_au_nom_fixe_est_refusee(tmp_path: Path, rubrique: str) -> None:
    compose = f"services:\n  api:\n    image: x\n{rubrique}:\n  commun:\n    name: produit-commun\n"
    constats = _constats(_produit(tmp_path, compose), "I5")

    assert len(constats) == 1
    assert constats[0]["file"].endswith(":6")
    assert "produit-commun" in constats[0]["issue"]


@pytest.mark.parametrize(
    "ressource",
    [
        "    name: produit-commun-${PILE:-local}\n",
        "    external: true\n    name: produit-commun\n",
        "    external:\n      name: produit-commun\n",
        "    driver: local\n",
    ],
)
def test_i5_une_ressource_reglable_ou_externe_passe(tmp_path: Path, ressource: str) -> None:
    compose = f"services:\n  api:\n    image: x\nvolumes:\n  commun:\n{ressource}"

    assert run_pile_isolee_gate(_produit(tmp_path, compose)).passed


def test_i5_une_ressource_vide_passe(tmp_path: Path) -> None:
    compose = "services:\n  a:\n    image: x\nvolumes:\n  v:\n"

    assert run_pile_isolee_gate(_produit(tmp_path, compose)).passed


# --- L'exemption d'une ligne ------------------------------------------------------------------


def test_une_ligne_exemptee_n_est_pas_un_constat(tmp_path: Path) -> None:
    compose = (
        "services:\n  api:\n    image: x\n    ports:\n"
        '      - "8000:8000"  # pile-isolee: fixe voulu\n'
        "    container_name: prod-api\n"
    )
    precedente = (
        "services:\n  api:\n    image: x\n    ports:\n"
        "      # pile-isolee: fixe voulu (pile de production)\n"
        '      - "8000:8000"\n'
    )

    assert _regles(_produit(tmp_path / "a", compose)) == ["I2"], "l'exemption vaut pour sa ligne"
    assert run_pile_isolee_gate(_produit(tmp_path / "b", precedente)).passed


def test_une_exemption_de_script_est_lue(tmp_path: Path) -> None:
    makefile = "test:\n\t# pile-isolee: fixe voulu\n\tdocker compose -p produit up\n"

    assert run_pile_isolee_gate(_produit(tmp_path, makefile=makefile)).passed


# --- Ce que le gate ne sait pas : il le dit ---------------------------------------------------


def test_un_produit_sans_fichier_compose_est_non_juge_et_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")

    assert main([str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert "SKIP (non jugé)" in sortie
    assert "PASS" not in sortie


def test_une_racine_absente_est_non_jugee(tmp_path: Path) -> None:
    assert run_pile_isolee_gate(tmp_path / "absente").findings[0]["non_juge"] == "gate entier"


def test_un_fichier_compose_illisible_est_dit_et_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _produit(tmp_path, "services: [\n  api: {")

    assert main([str(racine)]) == 0
    sortie = capsys.readouterr().out
    assert "illisible" in sortie and "SKIP" in sortie and "PASS" not in sortie


def test_un_fichier_illisible_a_cote_d_un_fichier_lisible_est_compte(tmp_path: Path) -> None:
    racine = _produit(tmp_path)
    (racine / "compose.override.yml").write_text("services: [\n", encoding="utf-8")

    constats, jugees, illisibles = releve_piles(racine)

    assert (constats, jugees, illisibles) == ([], 1, 1)
    assert {"fichiers": "1", "illisibles": "1"} in run_pile_isolee_gate(racine).findings


def test_les_dependances_et_les_copies_ne_sont_pas_lues(tmp_path: Path) -> None:
    racine = _produit(tmp_path)
    for dossier in ("node_modules/x", ".venv/y", "vendor/z"):
        (racine / dossier).mkdir(parents=True)
        (racine / dossier / "docker-compose.yml").write_text(COMPOSE_MESURE, encoding="utf-8")

    assert run_pile_isolee_gate(racine).passed


def test_un_fichier_compose_hors_de_la_racine_est_lu(tmp_path: Path) -> None:
    racine = tmp_path / "produit"
    _produit(racine / "deploy", COMPOSE_MESURE)

    assert not run_pile_isolee_gate(racine).passed


def test_les_noms_de_fichiers_compose_reconnus(tmp_path: Path) -> None:
    fixe = 'services:\n  a:\n    image: x\n    ports:\n      - "80:80"\n'
    for nom in ("docker-compose.dev.yml", "compose.yaml", "compose.test.yml"):
        racine = tmp_path / nom
        racine.mkdir()
        (racine / nom).write_text(fixe, encoding="utf-8")
        assert _regles(racine) == ["I1"], nom
    racine = tmp_path / "autre"
    racine.mkdir()
    (racine / "mon-compose.yml").write_text(fixe, encoding="utf-8")
    assert run_pile_isolee_gate(racine).findings[0]["non_juge"] == "gate entier"


# --- La ligne de commande ---------------------------------------------------------------------


def test_le_cli_rend_exit_0_en_pass_et_1_en_fail_avec_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(_produit(tmp_path / "vert"))]) == 0
    assert "pile-isolee gate: PASS — 1 fichier(s) compose" in capsys.readouterr().out

    assert main([str(_produit(tmp_path / "rouge", COMPOSE_MESURE))]) == 1
    erreur = capsys.readouterr().err
    assert "[I1]" in erreur and "[I2]" in erreur and "[I4]" in erreur and "[I5]" in erreur
    assert "remède :" in erreur


def test_le_cli_refuse_un_usage_faux() -> None:
    assert main([]) == 2
    assert main(["--x"]) == 2


def test_chaque_regle_a_son_remede() -> None:
    assert sorted(_REMEDES) == ["I1", "I2", "I3", "I4", "I5"]


# --- Le playbook ------------------------------------------------------------------------------

_PLAYBOOK = Path(__file__).resolve().parents[2] / "docs" / "run-playbook.md"


def _discipline() -> str:
    texte = _PLAYBOOK.read_text(encoding="utf-8")
    debut = texte.index("Une pile se lance plusieurs fois sur un poste")
    fin = texte.index("## Quand lire les détails")
    suite = texte.find("\n- **", debut + 10)
    return texte[debut : suite if 0 < suite < fin else fin]


def _blocs(langage: str) -> list[str]:
    blocs = re.findall(rf"```{langage}\r?\n(.*?)```", _discipline(), flags=re.DOTALL)
    return [textwrap.dedent(bloc).replace("\r\n", "\n") for bloc in blocs]


def _bloc_qui_cite(repere: str) -> str:
    trouves = [b for b in _blocs("bash") if repere in b]
    assert len(trouves) == 1, f"un seul bloc bash du playbook cite {repere!r}"
    return trouves[0]


def test_le_playbook_porte_la_discipline_ses_regles_et_ses_mesures() -> None:
    discipline = _discipline()

    for regle in ("I1", "I2", "I3", "I4", "I5"):
        assert f"**{regle}," in discipline, f"{regle} manque à la discipline"
    for repere in ("TF-3003", "TF-3010", "TF-3000", "RT-107", "RT-114", "Produit-82"):
        assert repere in discipline, f"{repere} manque à la discipline"
    assert "Limites déclarées" in discipline
    assert "# pile-isolee: fixe voulu" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _bloc_qui_cite("python -m conductor.gates")
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)

    assert module is not None, "le playbook donne la commande du gate"
    assert module.group(1) == "conductor.gates.pile_isolee_gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert "tests/test_pile_isolee_gate.py" in bloc


def test_le_gabarit_de_pile_du_playbook_passe_son_propre_gate(tmp_path: Path) -> None:
    """Jouer le remède qu'on recommande : le compose et le Makefile cités se jugent verts."""
    composes, makefiles = _blocs("yaml"), _blocs("make")
    assert composes and makefiles, "le playbook cite un compose et un Makefile réglables"

    racine = _produit(tmp_path, composes[0], makefiles[0])

    verdict = run_pile_isolee_gate(racine)
    assert verdict.passed, verdict.findings
    assert {"fichiers": "1", "illisibles": "0"} in verdict.findings


@pytest.mark.skipif(shutil.which("make") is None, reason="GNU Make absent du poste")
def test_le_makefile_du_playbook_transmet_le_nom_du_projet_a_la_commande(tmp_path: Path) -> None:
    """Défaut trouvé en jouant le gabarit : sans `export`, Make ne transmet rien à la commande."""
    entete = _blocs("make")[0].split("test:")[0]
    rappel = "\t@echo \"[$$COMPOSE_PROJECT_NAME] [$$PILE]\"\n"

    neutre = {k: v for k, v in os.environ.items() if k not in ("PILE", "COMPOSE_PROJECT_NAME")}

    def lire(makefile: str, **env: str) -> str:
        dossier = tmp_path / f"essai{len(list(tmp_path.iterdir()))}"
        dossier.mkdir()
        (dossier / "Makefile").write_text(makefile, encoding="utf-8", newline="\n")
        sortie = subprocess.run(
            ["make", "--no-print-directory", "-C", str(dossier), "essai"],
            check=True, capture_output=True, text=True,
            env={**neutre, **env},
        )
        return sortie.stdout.strip()

    assert lire(entete + "essai:\n" + rappel, PILE="m-abc12") == "[produit-m-abc12] [m-abc12]"
    assert lire(entete + "essai:\n" + rappel) == "[produit-local] [local]"
    sans_export = entete.replace("export ", "") + "essai:\n" + rappel
    assert lire(sans_export, PILE="m-abc12") == "[] [m-abc12]", "sans export, la valeur se perd"


def test_la_mesure_depuis_un_commit_cite_git_archive_du_commit(tmp_path: Path) -> None:
    bloc = _bloc_qui_cite("COMMIT=$(git rev-parse")

    assert 'git archive "$COMMIT"' in bloc
    assert "git stash" not in bloc and "cp -r" not in bloc, "jamais l'arbre tel qu'il est"


def test_une_mesure_depuis_un_commit_ne_porte_pas_le_travail_non_commite(tmp_path: Path) -> None:
    """Le remède de TF-3010 rejoué : la copie archivée est celle du commit, pas de l'arbre."""
    depot = tmp_path / "depot"
    depot.mkdir()

    def git(*args: str) -> str:
        sortie = subprocess.run(
            ["git", "-c", "user.name=essai", "-c", "user.email=essai@example.org", *args],
            cwd=depot, check=True, capture_output=True, text=True,
        )
        return sortie.stdout.strip()

    git("init", "-q")
    (depot / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    git("add", "test_a.py")
    git("commit", "-q", "-m", "essai")
    commit = git("rev-parse", "--short", "HEAD")
    # l'autre session modifie un test sans commit, et pose un fichier neuf
    (depot / "test_a.py").write_text("def test_a():\n    assert False\n", encoding="utf-8")
    (depot / "test_b.py").write_text("def test_b():\n    assert False\n", encoding="utf-8")

    archive = tmp_path / "serie.tar"
    git("archive", "--format=tar", "-o", str(archive), commit)
    serie = tmp_path / f"serie-{commit}"
    with tarfile.open(archive) as contenu:
        contenu.extractall(serie, filter="data")

    assert (serie / "test_a.py").read_text(encoding="utf-8").endswith("assert True\n")
    assert not (serie / "test_b.py").exists(), "un fichier non suivi n'entre pas dans la série"


def test_le_gate_se_lance_en_module() -> None:
    assert importlib.import_module("conductor.gates.pile_isolee_gate").main([]) == 2
