"""Gate « version unique » (TF-2863) : la version qu'un produit Python annonce se lit à une seule
source. Recette double sens : chaque règle a sa fixture rouge (la forme du défaut mesuré chez
Produit-12, RS-57 : l'image 0.9.2 répondait 0.9.1) et sa fixture verte (le remède joué)."""

from __future__ import annotations

import importlib
import importlib.util
import re
from pathlib import Path

import pytest

from conductor.gates.version_unique_gate import (
    _REMEDES,
    main,
    releve_versions,
    run_version_unique_gate,
)

PYPROJECT = '[project]\nname = "produit"\nversion = "{version}"\n'
PYPROJECT_DYNAMIQUE = '[project]\nname = "produit"\ndynamic = ["version"]\n'

# --- Le produit mesuré : deux sources, la constante est restée à 0.9.1 -----------------------

INIT_MESURE = '"""Produit."""\n\nVERSION = "0.9.1"\n'
INIT_UNE_SOURCE = (
    '"""Produit."""\n\nfrom importlib.metadata import version\n\nVERSION = version("produit")\n'
)

TEST_DE_PARITE = (
    "import tomllib\nfrom pathlib import Path\n\nfrom app import VERSION\n\n\n"
    "def test_la_version_servie_est_celle_du_paquet() -> None:\n"
    '    pyproject = Path(__file__).parents[1] / "pyproject.toml"\n'
    '    assert VERSION == tomllib.loads(pyproject.read_text())["project"]["version"]\n'
)


def _produit(
    racine: Path,
    init: str = INIT_UNE_SOURCE,
    version: str = "0.9.2",
    pyproject: str | None = None,
    test: str | None = None,
) -> Path:
    (racine / "app").mkdir(parents=True)
    (racine / "pyproject.toml").write_text(
        PYPROJECT.format(version=version) if pyproject is None else pyproject, encoding="utf-8"
    )
    (racine / "app" / "__init__.py").write_text(init, encoding="utf-8")
    if test is not None:
        (racine / "tests").mkdir()
        (racine / "tests" / "test_version.py").write_text(test, encoding="utf-8")
    return racine


def _regles(racine: Path) -> list[str]:
    verdict = run_version_unique_gate(racine)
    return [f["regle"] for f in verdict.findings if "regle" in f]


# --- Fixture verte : une seule source ---------------------------------------------------------


def test_une_version_lue_par_importlib_metadata_seule_passe(tmp_path: Path) -> None:
    verdict = run_version_unique_gate(_produit(tmp_path))

    assert verdict.passed
    assert verdict.gate == "version-unique"
    assert {"produits": "1"} in verdict.findings
    assert [f for f in verdict.findings if "regle" in f] == []


def test_une_version_dynamique_est_la_source_unique(tmp_path: Path) -> None:
    racine = _produit(tmp_path, init=INIT_MESURE, pyproject=PYPROJECT_DYNAMIQUE)

    assert run_version_unique_gate(racine).passed


# --- V1 : la divergence mesurée ---------------------------------------------------------------


def test_v1_la_constante_restee_a_0_9_1_quand_le_paquet_est_0_9_2_est_refusee(
    tmp_path: Path,
) -> None:
    verdict = run_version_unique_gate(_produit(tmp_path, init=INIT_MESURE, version="0.9.2"))

    assert not verdict.passed
    v1 = [f for f in verdict.findings if f.get("regle") == "V1"]
    assert len(v1) == 1
    assert v1[0]["file"].endswith("__init__.py:3"), "la ligne de la constante est nommée"
    assert "0.9.1" in v1[0]["issue"] and "0.9.2" in v1[0]["issue"], "les deux versions sont dites"
    assert "importlib.metadata.version" in v1[0]["remede"]


def test_v1_le_remede_joue_fait_passer_le_meme_produit(tmp_path: Path) -> None:
    racine = _produit(tmp_path, init=INIT_MESURE, version="0.9.2")
    assert _regles(racine) == ["V1"]

    (racine / "app" / "__init__.py").write_text(INIT_UNE_SOURCE, encoding="utf-8")

    assert _regles(racine) == []
    assert run_version_unique_gate(racine).passed


# --- V2 : deux sources égales sans parité -----------------------------------------------------


def test_v2_deux_sources_egales_sans_test_de_parite_sont_refusees(tmp_path: Path) -> None:
    verdict = run_version_unique_gate(_produit(tmp_path, init=INIT_MESURE, version="0.9.1"))

    assert not verdict.passed
    v2 = [f for f in verdict.findings if f.get("regle") == "V2"]
    assert len(v2) == 1
    assert "divergera" in v2[0]["issue"]
    assert "tomllib" in v2[0]["remede"]


def test_v2_un_test_de_parite_livre_le_fait_passer(tmp_path: Path) -> None:
    racine = _produit(tmp_path, init=INIT_MESURE, version="0.9.1", test=TEST_DE_PARITE)

    verdict = run_version_unique_gate(racine)

    assert verdict.passed, verdict.findings
    assert _regles(racine) == []


def test_v2_un_test_qui_ne_compare_rien_ne_vaut_pas_un_test_de_parite(tmp_path: Path) -> None:
    racine = _produit(
        tmp_path,
        init=INIT_MESURE,
        version="0.9.1",
        test="def test_autre_chose() -> None:\n    assert 1 + 1 == 2\n",
    )

    assert _regles(racine) == ["V2"]


def test_v2_un_test_qui_cite_pyproject_sans_la_constante_ne_vaut_pas_non_plus(
    tmp_path: Path,
) -> None:
    racine = _produit(
        tmp_path,
        init=INIT_MESURE,
        version="0.9.1",
        test="def test_pyproject() -> None:\n    assert 'pyproject' != 'autre'\n",
    )

    assert _regles(racine) == ["V2"]


@pytest.mark.parametrize("nom", ["VERSION", "__version__", "APP_VERSION"])
def test_les_trois_noms_de_constante_sont_lus(tmp_path: Path, nom: str) -> None:
    racine = _produit(tmp_path, init=f'{nom} = "1.0.0"\n', version="2.0.0")

    constats, jugees = releve_versions(racine)

    assert [c["regle"] for c in constats] == ["V1"]
    assert jugees == 1


def test_une_chaine_qui_n_est_pas_une_version_n_est_pas_une_constante_de_version(
    tmp_path: Path,
) -> None:
    racine = _produit(tmp_path, init='VERSION = "inconnue"\nAPI_VERSION = "v2"\n', version="1.0.0")

    assert run_version_unique_gate(racine).findings[0].get("non_juge") == "gate entier"


def test_le_code_de_test_n_est_pas_une_source(tmp_path: Path) -> None:
    racine = _produit(tmp_path)
    (racine / "tests").mkdir()
    (racine / "tests" / "test_x.py").write_text('VERSION = "0.0.1"\n', encoding="utf-8")

    assert run_version_unique_gate(racine).passed


# --- Ce que le gate ne sait pas : il le dit ---------------------------------------------------


def test_un_code_qui_ne_lit_aucune_version_est_non_juge_et_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _produit(tmp_path, init='"""Produit."""\n')

    assert main([str(racine)]) == 0
    sortie = capsys.readouterr().out
    assert "SKIP (non jugé)" in sortie
    assert "PASS" not in sortie


def test_sans_pyproject_le_gate_dit_skip(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text('VERSION = "1.0.0"\n', encoding="utf-8")

    verdict = run_version_unique_gate(tmp_path)

    assert verdict.passed
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_une_racine_absente_est_non_jugee(tmp_path: Path) -> None:
    assert run_version_unique_gate(tmp_path / "absente").findings[0]["non_juge"] == "gate entier"


def test_un_pyproject_illisible_est_ignore_sans_planter(tmp_path: Path) -> None:
    racine = _produit(tmp_path, pyproject="[project\nversion =")

    assert run_version_unique_gate(racine).findings[0]["non_juge"] == "gate entier"


# --- La ligne de commande ---------------------------------------------------------------------


def test_le_cli_rend_exit_0_en_pass_et_1_en_fail_avec_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(_produit(tmp_path / "vert"))]) == 0
    assert "version-unique gate: PASS — 1 produit(s)" in capsys.readouterr().out

    assert main([str(_produit(tmp_path / "rouge", init=INIT_MESURE))]) == 1
    erreur = capsys.readouterr().err
    assert "[V1]" in erreur
    assert "remède :" in erreur


def test_le_cli_refuse_un_usage_faux() -> None:
    assert main([]) == 2
    assert main(["--x"]) == 2


def test_chaque_regle_a_son_remede() -> None:
    assert sorted(_REMEDES) == ["V1", "V2"]


# --- Le playbook ------------------------------------------------------------------------------

_PLAYBOOK = Path(__file__).resolve().parents[2] / "docs" / "run-playbook.md"


def _discipline() -> str:
    texte = _PLAYBOOK.read_text(encoding="utf-8")
    debut = texte.index("La version servie se lit à une seule source")
    fin = texte.index("## Quand lire les détails")
    suite = texte.find("\n- **", debut + 10)
    return texte[debut : suite if 0 < suite < fin else fin]


def test_le_playbook_porte_la_discipline_ses_regles_et_sa_mesure() -> None:
    discipline = _discipline()

    for regle in ("V1", "V2"):
        assert f"**{regle}," in discipline, f"{regle} manque à la discipline"
    assert "TF-2863" in discipline
    assert "RS-57" in discipline
    assert "importlib.metadata.version" in discipline
    assert "0.9.2" in discipline and "0.9.1" in discipline
    assert "Limites déclarées" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _discipline().split("```bash")[1].split("```")[0]
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)

    assert module is not None, "le playbook donne la commande du gate"
    assert module.group(1) == "conductor.gates.version_unique_gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert importlib.import_module(module.group(1)) is not None

