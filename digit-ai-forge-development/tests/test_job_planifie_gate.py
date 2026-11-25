"""Gate « job planifié échu » (TF-2860) : un traitement planifié est échu au premier passage du
planificateur sur une base neuve migrée. Recette double sens : chaque règle a sa fixture rouge (la
forme du défaut mesuré chez Produit-12, RS-54) et sa fixture verte (le remède joué)."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

from conductor.gates.job_planifie_gate import (
    _REMEDES,
    BancIllisible,
    juger_banc,
    lire_banc,
    main,
    releve_code,
    run_job_planifie_gate,
)

# --- Le planificateur mesuré : une période lue avec un défaut forcé à 0 ----------------------

PLANIFICATEUR_MESURE = '''\
"""Planificateur du produit."""
from app.services import parametres


class Job:
    def __init__(self, nom: str, cle_periode: str) -> None:
        self.nom = nom
        self.cle_periode = cle_periode

    @property
    def periode_minutes(self) -> int:
        return parametres.lire_entier(self.cle_periode, 0)


def tick(jobs: list[Job]) -> None:
    for job in jobs:
        print(job.nom)
'''

PLANIFICATEUR_CORRIGE = PLANIFICATEUR_MESURE.replace(
    "lire_entier(self.cle_periode, 0)", "lire_entier(self.cle_periode)"
)

BANC_VERT: dict[str, Any] = {
    "base": "neuve-migree",
    "jobs": [
        {"job": "issues", "periode_minutes": 1440, "echu_au_premier_tick": True},
        {"job": "mails", "periode_minutes": 5, "echu_au_premier_tick": True},
    ],
}


def _depot(
    racine: Path,
    code: str | None = PLANIFICATEUR_CORRIGE,
    banc: Any = BANC_VERT,
    nom_banc: str = "jobs-planifies.json",
) -> Path:
    """Un produit : son planificateur et, si on le donne, le banc que sa recette a écrit."""
    if code is not None:
        (racine / "backend" / "app").mkdir(parents=True)
        (racine / "backend" / "app" / "planificateur.py").write_text(code, encoding="utf-8")
    if banc is not None:
        (racine / "forge").mkdir(exist_ok=True)
        (racine / "forge" / nom_banc).write_text(json.dumps(banc), encoding="utf-8")
    return racine


def _regles(racine: Path) -> list[str]:
    verdict = run_job_planifie_gate(racine)
    return [f["regle"] for f in verdict.findings if "regle" in f]


# --- Fixture verte : le produit corrigé passe -------------------------------------------------


def test_un_produit_dont_les_jobs_sont_echus_sur_base_neuve_passe(tmp_path: Path) -> None:
    verdict = run_job_planifie_gate(_depot(tmp_path))

    assert verdict.passed
    assert verdict.gate == "job-planifie"
    assert [f for f in verdict.findings if "regle" in f] == []
    assert {"jobs": "2", "bancs": "1"} in verdict.findings


# --- J5 : la ligne de l'incident --------------------------------------------------------------


def test_j5_la_periode_lue_avec_un_defaut_force_a_zero_est_refusee(tmp_path: Path) -> None:
    racine = _depot(tmp_path, code=PLANIFICATEUR_MESURE)

    verdict = run_job_planifie_gate(racine)

    assert not verdict.passed
    j5 = [f for f in verdict.findings if f.get("regle") == "J5"]
    assert len(j5) == 1
    assert j5[0]["file"].endswith("planificateur.py:12"), "la ligne de l'incident est nommée"
    assert "lire_entier" in j5[0]["issue"]
    assert "jamais échu" in j5[0]["issue"]
    assert "défaut forcé" in j5[0]["remede"]


def test_j5_le_remede_joue_fait_passer_le_meme_produit(tmp_path: Path) -> None:
    racine = _depot(tmp_path, code=PLANIFICATEUR_MESURE)
    assert "J5" in _regles(racine)

    (racine / "backend" / "app" / "planificateur.py").write_text(
        PLANIFICATEUR_CORRIGE, encoding="utf-8"
    )

    assert _regles(racine) == []
    assert run_job_planifie_gate(racine).passed


def test_j5_le_defaut_nomme_default_ou_lu_dans_l_environnement_est_aussi_refuse(
    tmp_path: Path,
) -> None:
    code = (
        "import os\n\n"
        "def tick() -> None:\n    pass\n\n"
        'periode_minutes = int(os.environ.get("PERIODE_MINUTES", 0))\n'
        "def intervalle() -> int:\n"
        '    return lire_entier("intervalle", default=0)\n'
    )
    racine = _depot(tmp_path, code=code)

    constats, _ = releve_code(racine)

    assert [c["regle"] for c in constats] == ["J5", "J5"]


def test_j5_un_defaut_non_nul_ou_une_autre_variable_n_est_pas_refuse(tmp_path: Path) -> None:
    code = (
        "def tick() -> None:\n    pass\n\n"
        "def periode_minutes() -> int:\n"
        '    return lire_entier("periode", 1440)\n\n'
        "def nombre_de_jobs() -> int:\n"
        '    return lire_entier("nombre", 0)\n'
    )
    racine = _depot(tmp_path, code=code)

    constats, _ = releve_code(racine)

    assert constats == []


def test_j5_un_defaut_zero_voulu_se_declare_par_son_commentaire(tmp_path: Path) -> None:
    code = PLANIFICATEUR_MESURE.replace(
        "lire_entier(self.cle_periode, 0)",
        "lire_entier(self.cle_periode, 0)  # job-planifie: défaut zéro voulu",
    )

    constats, _ = releve_code(_depot(tmp_path, code=code))

    assert constats == []


def test_j5_le_code_de_test_et_les_migrations_ne_sont_pas_lus(tmp_path: Path) -> None:
    racine = _depot(tmp_path)
    for dossier in ("tests", "migrations"):
        (racine / "backend" / dossier).mkdir()
        (racine / "backend" / dossier / "planificateur_fixture.py").write_text(
            PLANIFICATEUR_MESURE, encoding="utf-8"
        )

    constats, _ = releve_code(racine)

    assert constats == []


# --- J1 à J4 : le banc ------------------------------------------------------------------------


def test_j1_un_planificateur_sans_banc_est_refuse(tmp_path: Path) -> None:
    verdict = run_job_planifie_gate(_depot(tmp_path, banc=None))

    assert not verdict.passed
    j1 = [f for f in verdict.findings if f.get("regle") == "J1"]
    assert len(j1) == 1
    assert "base NEUVE" in j1[0]["remede"]
    assert "jobs-planifies.json" in j1[0]["issue"]


def test_j1_le_banc_ecrit_remedie_au_refus(tmp_path: Path) -> None:
    racine = _depot(tmp_path, banc=None)
    assert _regles(racine) == ["J1"]

    (racine / "forge").mkdir()
    (racine / "forge" / "jobs_planifies.json").write_text(json.dumps(BANC_VERT), encoding="utf-8")

    assert _regles(racine) == []


@pytest.mark.parametrize("periode", [0, -5, None, "1440", True])
def test_j2_un_job_dont_la_periode_n_est_pas_positive_est_refuse(
    tmp_path: Path, periode: Any
) -> None:
    banc = {
        "base": "neuve-migree",
        "jobs": [
            {"job": "issues", "periode_minutes": periode, "echu_au_premier_tick": True},
            {"job": "mails", "periode_minutes": 5, "echu_au_premier_tick": True},
        ],
    }

    constats = juger_banc(_banc(_depot(tmp_path, banc=banc)))

    assert [c["regle"] for c in constats] == ["J2"]
    assert "« issues »" in constats[0]["issue"], "le job fautif est nommé"
    assert "jamais échu" in constats[0]["issue"]


def test_j2_un_banc_sans_job_ne_constate_rien(tmp_path: Path) -> None:
    constats = juger_banc(_banc(_depot(tmp_path, banc={"base": "neuve-migree", "jobs": []})))

    assert [c["regle"] for c in constats] == ["J2"]
    assert "aucun job" in constats[0]["issue"]


def test_j3_un_job_non_echu_au_premier_passage_est_refuse(tmp_path: Path) -> None:
    banc = json.loads(json.dumps(BANC_VERT))
    banc["jobs"][1]["echu_au_premier_tick"] = False

    constats = juger_banc(_banc(_depot(tmp_path, banc=banc)))

    assert [c["regle"] for c in constats] == ["J3"]
    assert "« mails »" in constats[0]["issue"]


@pytest.mark.parametrize("base", [None, "", "poste", "neuve"])
def test_j4_un_banc_qui_ne_dit_pas_base_neuve_migree_est_refuse(
    tmp_path: Path, base: str | None
) -> None:
    banc = json.loads(json.dumps(BANC_VERT))
    if base is None:
        del banc["base"]
    else:
        banc["base"] = base

    constats = juger_banc(_banc(_depot(tmp_path, banc=banc)))

    assert [c["regle"] for c in constats] == ["J4"]
    assert "neuve-migree" in constats[0]["issue"]


def test_le_banc_peut_etre_une_simple_liste_et_alors_la_base_manque(tmp_path: Path) -> None:
    constats = juger_banc(_banc(_depot(tmp_path, banc=BANC_VERT["jobs"])))

    assert [c["regle"] for c in constats] == ["J4"]


def test_un_banc_ecrit_dans_les_tests_est_lu(tmp_path: Path) -> None:
    racine = _depot(tmp_path, banc=None)
    (racine / "backend" / "tests").mkdir()
    (racine / "backend" / "tests" / "jobs-planifies.json").write_text(
        json.dumps(BANC_VERT), encoding="utf-8"
    )

    assert run_job_planifie_gate(racine).passed


def _banc(racine: Path) -> Path:
    return racine / "forge" / "jobs-planifies.json"


# --- Ce que le gate ne sait pas : il le dit ---------------------------------------------------


def test_sans_planificateur_ni_banc_le_gate_dit_skip_et_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "app.py").write_text("def hello() -> str:\n    return 'x'\n", encoding="utf-8")

    code = main([str(tmp_path)])

    assert code == 0
    sortie = capsys.readouterr().out
    assert "SKIP (non jugé)" in sortie
    assert "PASS" not in sortie


def test_une_racine_absente_est_non_jugee(tmp_path: Path) -> None:
    verdict = run_job_planifie_gate(tmp_path / "absente")

    assert verdict.passed
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_un_banc_illisible_rend_exit_2_jamais_un_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    racine = _depot(tmp_path)
    _banc(racine).write_text("{ pas du json", encoding="utf-8")

    assert main([str(racine)]) == 2
    assert "illisible" in capsys.readouterr().err
    with pytest.raises(BancIllisible):
        lire_banc(_banc(racine))


def test_un_banc_de_forme_inattendue_rend_exit_2(tmp_path: Path) -> None:
    racine = _depot(tmp_path, banc={"base": "neuve-migree", "jobs": "issues"})

    assert main([str(racine)]) == 2


# --- La ligne de commande ---------------------------------------------------------------------


def test_le_cli_rend_exit_0_en_pass_et_1_en_fail_avec_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(_depot(tmp_path / "vert"))]) == 0
    assert "job-planifie gate: PASS — 2 job(s)" in capsys.readouterr().out

    assert main([str(_depot(tmp_path / "rouge", code=PLANIFICATEUR_MESURE))]) == 1
    erreur = capsys.readouterr().err
    assert "[J5]" in erreur
    assert "remède :" in erreur


def test_le_cli_accepte_un_banc_explicite_et_refuse_un_usage_faux(tmp_path: Path) -> None:
    racine = _depot(tmp_path, banc=None)
    banc = tmp_path / "banc-explicite.json"
    banc.write_text(json.dumps(BANC_VERT), encoding="utf-8")

    assert main([str(racine), "--banc", str(banc)]) == 0
    assert main([]) == 2
    assert main(["--banc", str(banc)]) == 2


def test_chaque_regle_a_son_remede() -> None:
    assert sorted(_REMEDES) == ["J1", "J2", "J3", "J4", "J5"]


# --- Le playbook ------------------------------------------------------------------------------

_PLAYBOOK = Path(__file__).resolve().parents[2] / "docs" / "run-playbook.md"


def _discipline() -> str:
    texte = _PLAYBOOK.read_text(encoding="utf-8")
    debut = texte.index("Un job planifié est échu au premier passage")
    fin = texte.index("## Quand lire les détails")
    suite = texte.find("\n- **", debut + 10)
    return texte[debut : suite if 0 < suite < fin else fin]


def test_le_playbook_porte_la_discipline_ses_regles_et_sa_mesure() -> None:
    discipline = _discipline()

    for regle in ("J1", "J2", "J3", "J4", "J5"):
        assert f"**{regle}," in discipline, f"{regle} manque à la discipline"
    assert "TF-2860" in discipline
    assert "RS-54" in discipline
    assert "base neuve" in discipline
    assert "Limites déclarées" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _discipline().split("```bash")[1].split("```")[0]
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)

    assert module is not None, "le playbook donne la commande du gate"
    assert module.group(1) == "conductor.gates.job_planifie_gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert "--banc" in bloc
    source = Path(importlib.import_module(module.group(1)).__file__ or "").read_text(
        encoding="utf-8"
    )
    assert "--banc" in source, "playbook et gate alignés sur l'option"
