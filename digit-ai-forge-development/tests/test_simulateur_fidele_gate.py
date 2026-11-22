"""Gate « simulateur fidèle » (TF-2772) : un fournisseur simulé ne produit jamais un format plus
propre que son homologue réel. Recette double sens : chaque règle a sa fixture rouge (la forme du
défaut mesuré chez Produit-12) et sa fixture verte (le remède joué)."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from conductor.gates.simulateur_fidele_gate import (
    _REMEDES,
    EchantillonIllisible,
    comparer,
    main,
    run_simulateur_fidele_gate,
    signature,
)

# --- Le fournisseur mesuré : un mail réel, un mail simulé ------------------------------------

COURRIER_REEL: list[dict[str, Any]] = [
    {
        "id": "m1",
        "date": "Tue, 17 Nov 2026 09:12:44 +0100",
        "de": "Camille Martin <camille@agence-a.example>",
        "a": ["client@clients.example"],
        "cc": [],
        "collegues": ["alex@agence-a.example", "sam@agence-b.example"],
        "objet": "Devis chambre double",
    },
    {
        "id": "m2",
        "date": "Wed, 18 Nov 2026 10:01:02 +0100 (CET)",
        "de": "Camille Martin <camille@agence-a.example>",
        "a": ["client@clients.example"],
        "cc": [],
        "collegues": ["alex@agence-a.example", "sam@agence-b.example"],
        "objet": "Re: Devis chambre double",
    },
]


def _simule(**changements: Any) -> list[dict[str, Any]]:
    """Les sorties d'un simulateur fidèle, puis ce que le test y abîme."""
    sorties = json.loads(json.dumps(COURRIER_REEL))
    for sortie in sorties:
        sortie.update(changements)
    return sorties  # type: ignore[no-any-return]


def _depot(
    racine: Path,
    simule: Sequence[dict[str, Any]] | None,
    reel: Sequence[dict[str, Any]] | None = COURRIER_REEL,
    *,
    module: str = "backend/app/fournisseurs/mail_simule.py",
) -> Path:
    """Un produit : son simulateur, ses échantillons réels et, si fournies, ses sorties."""
    fichier = racine / module
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text("class MailSimule:\n    pass\n", encoding="utf-8")
    dossier = racine / "backend" / "tests" / "echantillons_reels"
    dossier.mkdir(parents=True, exist_ok=True)
    if reel is not None:
        (dossier / "mail.reel.json").write_text(json.dumps(reel), encoding="utf-8")
    if simule is not None:
        (dossier / "mail.simule.json").write_text(json.dumps(simule), encoding="utf-8")
    return dossier


def _regles(racine: Path) -> list[str]:
    verdict = run_simulateur_fidele_gate(racine)
    return sorted(f["regle"] for f in verdict.findings if "regle" in f)


# --- Rouge : la mesure fondatrice ----------------------------------------------------------


def test_date_iso_la_ou_le_reel_rend_du_rfc2822_est_un_ECHEC(tmp_path: Path) -> None:
    """La statistique des mails reçus valait 0 en production : le simulateur écrivait une date
    ISO, OVH rend l'en-tête Date en RFC 2822, et les tests passaient sur la forme propre."""
    _depot(tmp_path, _simule(date="2026-11-17T09:12:44+01:00"))
    verdict = run_simulateur_fidele_gate(tmp_path)
    assert verdict.passed is False
    assert _regles(tmp_path) == ["S3", "S4"]
    s3 = next(f for f in verdict.findings if f.get("regle") == "S3")
    assert "date-iso8601" in s3["issue"] and "date-rfc2822" in s3["issue"]
    assert "« date »" in s3["issue"]
    assert "plus propre" in s3["remede"]


def test_collegue_d_un_seul_domaine_la_ou_l_agence_en_a_deux_est_un_ECHEC(
    tmp_path: Path,
) -> None:
    """41 brouillons sur 188 sont partis vers des collègues : le test de la règle d'échange
    interne prenait un collègue du domaine de la boîte, l'agence en a deux."""
    _depot(tmp_path, _simule(collegues=["alex@agence-a.example", "lou@agence-a.example"]))
    verdict = run_simulateur_fidele_gate(tmp_path)
    assert verdict.passed is False
    assert _regles(tmp_path) == ["S6"]
    s6 = next(f for f in verdict.findings if f.get("regle") == "S6")
    assert "2 domaines" in s6["issue"] and "1" in s6["issue"]
    assert "AUTRE domaine" in s6["remede"]


def test_adresse_simple_la_ou_le_reel_porte_un_nom_est_un_ECHEC(tmp_path: Path) -> None:
    _depot(tmp_path, _simule(de="camille@agence-a.example"))
    assert _regles(tmp_path) == ["S3", "S4"]


def test_champ_absent_du_simulateur_ou_invente_par_lui_est_un_ECHEC(tmp_path: Path) -> None:
    sorties = _simule()
    for sortie in sorties:
        del sortie["objet"]
        sortie["piece_jointe"] = "x.pdf"
    _depot(tmp_path, sorties)
    verdict = run_simulateur_fidele_gate(tmp_path)
    constats = [f["issue"] for f in verdict.findings if f.get("regle") == "S5"]
    assert len(constats) == 2
    assert any("« objet » : champ du réel" in c for c in constats)
    assert any("« piece_jointe » : champ du simulateur" in c for c in constats)


def test_variante_vide_du_reel_que_le_simulateur_ne_produit_jamais_est_un_ECHEC(
    tmp_path: Path,
) -> None:
    reel = json.loads(json.dumps(COURRIER_REEL))
    reel[1]["objet"] = ""
    _depot(tmp_path, _simule(), reel)
    verdict = run_simulateur_fidele_gate(tmp_path)
    s4 = next(f for f in verdict.findings if f.get("regle") == "S4")
    assert "`vide`" in s4["issue"] and "« objet »" in s4["issue"]


def test_simulateur_sans_echantillon_reel_est_un_ECHEC(tmp_path: Path) -> None:
    _depot(tmp_path, None, None)
    verdict = run_simulateur_fidele_gate(tmp_path)
    assert verdict.passed is False
    s1 = next(f for f in verdict.findings if f.get("regle") == "S1")
    assert "mail" in s1["issue"] and s1["file"].endswith("mail_simule.py")


def test_echantillon_reel_sans_sorties_du_simulateur_est_un_ECHEC(tmp_path: Path) -> None:
    _depot(tmp_path, None)
    assert _regles(tmp_path) == ["S2"]


def test_echantillon_non_anonymise_est_un_ECHEC_sans_citer_l_adresse(tmp_path: Path) -> None:
    reel = json.loads(json.dumps(COURRIER_REEL))
    reel[0]["a"] = ["marie.dupont@hotel-des-alpes.fr"]
    _depot(tmp_path, _simule(), reel)
    verdict = run_simulateur_fidele_gate(tmp_path)
    s7 = next(f for f in verdict.findings if f.get("regle") == "S7")
    assert "1 adresse(s)" in s7["issue"]
    assert "dupont" not in json.dumps(verdict.model_dump()), "le gate ne répète pas une adresse"


# --- Vert : le remède joué -----------------------------------------------------------------


def test_simulateur_fidele_passe(tmp_path: Path) -> None:
    """Le remède des constats (même format, mêmes variantes, deux domaines) fait passer le gate."""
    _depot(tmp_path, _simule())
    verdict = run_simulateur_fidele_gate(tmp_path)
    assert verdict.passed is True, verdict.findings
    assert verdict.findings[-1]["simulateurs"] == "1"
    assert int(verdict.findings[-1]["champs"]) >= 7


def test_le_simulateur_peut_couvrir_plus_de_domaines_que_l_echantillon(tmp_path: Path) -> None:
    sorties = _simule(collegues=["alex@agence-a.example", "sam@agence-b.example"])
    sorties[0]["collegues"].append("zoe@agence-c.example")
    _depot(tmp_path, sorties)
    assert _regles(tmp_path) == []


def test_la_valeur_change_le_format_non(tmp_path: Path) -> None:
    """Seul le FORMAT se compare : une autre date au même format est fidèle."""
    _depot(tmp_path, _simule(date="Thu, 19 Nov 2026 08:00:00 +0000"))
    assert _regles(tmp_path) == []


def test_le_nom_du_fournisseur_se_lit_dans_le_nom_du_module(tmp_path: Path) -> None:
    _depot(tmp_path, _simule(), module="backend/app/fournisseurs/simulateur_mail.py")
    assert _regles(tmp_path) == []
    racine2 = tmp_path / "autre"
    _depot(racine2, _simule(), module="backend/app/fournisseurs/mail_fake.py")
    assert _regles(racine2) == []


# --- Périmètre ---------------------------------------------------------------------------


def test_sans_simulateur_dans_le_code_est_SKIP_trace(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "mail.py").write_text("X = 1\n", encoding="utf-8")
    verdict = run_simulateur_fidele_gate(tmp_path)
    assert verdict.passed is True
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_racine_absente_est_SKIP_trace(tmp_path: Path) -> None:
    verdict = run_simulateur_fidele_gate(tmp_path / "absente")
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_un_module_de_test_n_est_pas_un_simulateur(tmp_path: Path) -> None:
    tests = tmp_path / "backend" / "tests"
    tests.mkdir(parents=True)
    (tests / "mail_simule.py").write_text("X = 1\n", encoding="utf-8")
    (tests / "test_mail_simule.py").write_text("X = 1\n", encoding="utf-8")
    assert run_simulateur_fidele_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


def test_un_nom_qui_ressemble_a_simule_sans_l_etre_n_est_pas_un_simulateur(
    tmp_path: Path,
) -> None:
    (tmp_path / "simulation_de_prix.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "stubborn.py").write_text("X = 1\n", encoding="utf-8")
    assert run_simulateur_fidele_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


def test_echantillons_illisibles_sont_un_usage_jamais_un_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dossier = _depot(tmp_path, _simule())
    (dossier / "mail.reel.json").write_text("{pas du json", encoding="utf-8")
    with pytest.raises(EchantillonIllisible):
        run_simulateur_fidele_gate(tmp_path)
    assert main([str(tmp_path)]) == 2
    assert "illisible" in capsys.readouterr().err


# --- Les formes, une à une ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("valeur", "forme"),
    [
        ("2026-11-17", "date-iso8601"),
        ("2026-11-17T09:12:44+01:00", "date-iso8601"),
        ("2026-11-17 09:12:44", "date-iso8601"),
        ("Tue, 17 Nov 2026 09:12:44 +0100", "date-rfc2822"),
        ("17 Nov 2026 09:12 GMT", "date-rfc2822"),
        ("Wed, 18 Nov 2026 10:01:02 +0100 (CET)", "date-rfc2822"),
        ("camille@agence-a.example", "adresse"),
        ("Camille Martin <camille@agence-a.example>", "adresse-avec-nom"),
        ('"Martin, Camille" <camille@agence-a.example>', "adresse-avec-nom"),
        ("3f2b8c1e-9d4a-4e7b-8a21-5c6d7e8f9a0b", "uuid"),
        ("https://exemple.invalid/page", "url"),
        ("", "vide"),
        ("   ", "vide"),
        (None, "nul"),
        (True, "booleen"),
        (3, "entier"),
        (2.5, "decimal"),
        ("bonjour", "texte"),
        ("deux\nlignes", "texte-multiligne"),
    ],
)
def test_signature_dit_la_forme_et_jamais_le_contenu(valeur: object, forme: str) -> None:
    assert signature(valeur) == forme


# --- CLI ---------------------------------------------------------------------------------


def test_cli_fail_nomme_la_regle_le_champ_et_le_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _depot(tmp_path, _simule(date="2026-11-17T09:12:44+01:00"))
    assert main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "[S3]" in err and "« date »" in err and "remède :" in err


def test_cli_pass_dit_ce_qui_a_ete_compare(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _depot(tmp_path, _simule())
    assert main([str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert sortie.startswith("simulateur-fidele gate: PASS — 1 simulateur(s)")
    assert "champ(s) comparé(s)" in sortie


def test_cli_skip_n_ecrit_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert sortie.startswith("simulateur-fidele gate: SKIP (non jugé)")
    assert "PASS" not in sortie


def test_cli_paire_reel_simule(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reel = tmp_path / "reel.json"
    reel.write_text(json.dumps({"echantillons": COURRIER_REEL}), encoding="utf-8")
    faux = tmp_path / "faux.json"
    faux.write_text(json.dumps(_simule(date="2026-11-17")), encoding="utf-8")
    bon = tmp_path / "bon.json"
    bon.write_text(json.dumps(_simule()), encoding="utf-8")
    assert main(["--reel", str(reel), "--simule", str(faux)]) == 1
    assert "[S3]" in capsys.readouterr().err
    assert main(["--simule", str(bon), "--reel", str(reel)]) == 0
    assert "PASS" in capsys.readouterr().out
    assert comparer(reel, bon) == []


def test_cli_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert main(["--reel", "a.json"]) == 2
    assert main(["a", "b"]) == 2
    assert "usage:" in capsys.readouterr().err


# --- Le playbook prescrit ce que le gate juge ------------------------------------------------

_PLAYBOOK = Path(__file__).resolve().parents[2] / "docs" / "run-playbook.md"
_REPERE = "Un simulateur rejoue le réel"


def _discipline() -> str:
    texte = _PLAYBOOK.read_text(encoding="utf-8")
    debut = texte.index("- **" + _REPERE)
    return texte[debut : texte.index("## Quand lire les détails", debut)]


def test_le_playbook_exige_chaque_regle_que_le_gate_juge() -> None:
    discipline = _discipline()
    for regle in ("S1", "S2", "S3", "S4", "S5", "S6", "S7"):
        assert f"**{regle}," in discipline, f"{regle} manque à la consigne de construction"
        assert regle in _REMEDES, f"{regle} : le gate ne juge pas ce que le playbook dit"
    assert "TF-2772" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _discipline().split("```bash")[1].split("```")[0]
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)
    assert module is not None, "le playbook donne la commande du gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert module.group(1) == "conductor.gates.simulateur_fidele_gate"
    source = Path(importlib.import_module(module.group(1)).__file__ or "").read_text(
        encoding="utf-8"
    )
    for option in ("--reel", "--simule"):
        assert option in bloc and option in source, f"{option} : playbook et gate alignés"
