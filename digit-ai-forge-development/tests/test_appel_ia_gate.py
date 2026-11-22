"""Gate « appel d'IA » (TF-2774) : un appel d'IA se règle pour le modèle servi, son arrêt se lit,
et ses valeurs périssables disent d'où elles viennent. Recette double sens : chaque règle a sa
fixture rouge (la forme du défaut mesuré chez Produit-12) et sa fixture verte (le remède joué)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from conductor.gates.appel_ia_gate import _REMEDES, main, relever_appels_ia, run_appel_ia_gate

# --- Les fixtures : le connecteur de Produit-12 tel qu'il a été mesuré, puis corrigé ----------

CONNECTEUR_FAUTIF = '''\
"""Connecteur d'IA."""
import anthropic


def rediger(client: anthropic.Anthropic, modele: str, consigne: str) -> str:
    reponse = client.messages.create(
        model=modele,
        max_tokens=1500,
        messages=[{"role": "user", "content": consigne}],
    )
    return "".join(b.text for b in reponse.content if b.type == "text")
'''

CONNECTEUR_CORRIGE = '''\
"""Connecteur d'IA."""
import logging

import anthropic

journal = logging.getLogger(__name__)
_ECHECS = ("max_tokens", "refusal")


class RedactionEchouee(RuntimeError):
    pass


def rediger(client: anthropic.Anthropic, modele: str, effort: str, consigne: str) -> str:
    reponse = client.messages.create(
        model=modele,
        max_tokens=4000,
        output_config={"effort": effort},
        messages=[{"role": "user", "content": consigne}],
    )
    if reponse.stop_reason in _ECHECS:
        journal.warning("redaction en echec : %s", reponse.stop_reason)
        raise RedactionEchouee(reponse.stop_reason)
    return "".join(b.text for b in reponse.content if b.type == "text")
'''


def _ecrire(racine: Path, chemin: str, contenu: str) -> Path:
    fichier = racine / chemin
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(contenu, encoding="utf-8")
    return fichier


def _regles(racine: Path) -> list[str]:
    constats, _, _ = relever_appels_ia(racine)
    return sorted(c["regle"] for c in constats if "regle" in c)


# --- Rouge : la mesure fondatrice -----------------------------------------------------------


def test_connecteur_sans_reglage_ni_arret_lu_est_un_ECHEC(tmp_path: Path) -> None:
    """15 rédactions sur 20 coupées, 12 vides, sans erreur : ni effort, ni stop_reason lu."""
    _ecrire(tmp_path, "backend/app/fournisseurs/ia_claude.py", CONNECTEUR_FAUTIF)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is False
    assert _regles(tmp_path) == ["IA2", "IA3"]
    ia2 = next(f for f in verdict.findings if f.get("regle") == "IA2")
    assert ia2["file"].endswith("ia_claude.py")
    assert ia2["ligne"] == "6", "la ligne de l'appel, pas celle du fichier"
    assert "effort" in ia2["remede"]


def test_reglage_present_mais_arret_jamais_lu_reste_un_ECHEC(tmp_path: Path) -> None:
    """L'effort bas règle le symptôme du banc, pas la classe : une troncature passerait encore."""
    code = CONNECTEUR_FAUTIF.replace(
        "max_tokens=1500,", 'max_tokens=1500,\n        output_config={"effort": "low"},'
    )
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == ["IA3"]


def test_arret_lu_sans_traiter_troncature_ni_refus_est_un_ECHEC(tmp_path: Path) -> None:
    code = CONNECTEUR_FAUTIF.replace(
        "max_tokens=1500,", 'max_tokens=1500,\n        output_config={"effort": "low"},'
    ).replace(
        "    return",
        "    if reponse.stop_reason != 'end_turn':\n        print('arret')\n    return",
    )
    _ecrire(tmp_path, "app/ia.py", code)
    verdict = run_appel_ia_gate(tmp_path)
    ia4 = next(f for f in verdict.findings if f.get("regle") == "IA4")
    assert "troncature" in ia4["issue"] and "refus" in ia4["issue"]


def test_la_cle_max_tokens_de_la_requete_ne_vaut_pas_traitement_de_la_troncature(
    tmp_path: Path,
) -> None:
    """`max_tokens=` est un réglage envoyé : il ne prouve pas que l'arrêt est traité."""
    code = '''\
import httpx


def appeler(cle: str) -> str:
    r = httpx.post(
        "https://api.anthropic.com/v1/messages",
        json={"model": "m", "max_tokens": 900, "thinking": {"type": "adaptive"}},
    ).json()
    if r["stop_reason"] == "refusal":
        raise RuntimeError("refus")
    return str(r["content"])
'''
    _ecrire(tmp_path, "app/http_ia.py", code)
    verdict = run_appel_ia_gate(tmp_path)
    ia4 = next(f for f in verdict.findings if f.get("regle") == "IA4")
    assert "troncature" in ia4["issue"]
    assert "refus" not in ia4["issue"], "le refus, lui, est traité"


# --- Vert : le remède joué ----------------------------------------------------------------


def test_connecteur_corrige_passe(tmp_path: Path) -> None:
    """Le remède que le constat propose (effort réglé, arrêt lu et traité) fait passer le gate."""
    _ecrire(tmp_path, "backend/app/fournisseurs/ia_claude.py", CONNECTEUR_CORRIGE)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is True, verdict.findings
    assert _regles(tmp_path) == []


def test_reglage_et_arret_en_commentaire_ne_comptent_pas(tmp_path: Path) -> None:
    """Un commentaire « effort » ou « stop_reason » n'est pas un réglage : seul le code compte."""
    code = "# effort low, lire stop_reason max_tokens refusal\n" + CONNECTEUR_FAUTIF
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == ["IA2", "IA3"]


def test_table_des_arrets_par_dictionnaire_est_reconnue(tmp_path: Path) -> None:
    code = CONNECTEUR_CORRIGE.replace(
        '_ECHECS = ("max_tokens", "refusal")',
        '_ECHECS = {"max_tokens": "coupee", "refusal": "refusee", "end_turn": "ok"}',
    )
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == []


def test_connecteur_openai_est_juge_avec_ses_propres_jetons(tmp_path: Path) -> None:
    code = '''\
def rediger(client, modele):
    r = client.chat.completions.create(model=modele, reasoning_effort="low", messages=[])
    if r.choices[0].finish_reason in ("length", "content_filter"):
        raise RuntimeError("echec")
    return r.choices[0].message.content
'''
    _ecrire(tmp_path, "app/openai_ia.py", code)
    assert run_appel_ia_gate(tmp_path).passed is True


# --- Périmètre ---------------------------------------------------------------------------


def test_les_tests_et_les_migrations_ne_sont_pas_juges(tmp_path: Path) -> None:
    _ecrire(tmp_path, "tests/test_ia.py", CONNECTEUR_FAUTIF)
    _ecrire(tmp_path, "app/migrations/0004_seed.py", 'MODELES = ["claude-x-1"]\n')
    _ecrire(tmp_path, "app/conftest.py", CONNECTEUR_FAUTIF)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is True
    assert verdict.findings[0]["non_juge"] == "gate entier", "rien de jugé : SKIP, pas PASS"


def test_racine_sous_un_dossier_tests_reste_jugee(tmp_path: Path) -> None:
    """Seules les parties DANS la racine excluent : une racine posée sous `tests/` se juge."""
    racine = tmp_path / "tests" / "produit"
    _ecrire(racine, "ia.py", CONNECTEUR_FAUTIF)
    assert _regles(racine) == ["IA2", "IA3"]


def test_un_fichier_qui_n_appelle_aucun_fournisseur_n_est_pas_un_connecteur(
    tmp_path: Path,
) -> None:
    _ecrire(tmp_path, "app/util.py", "def f(effort_total: int) -> int:\n    return effort_total\n")
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is True
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_url_de_fournisseur_dans_une_docstring_n_est_pas_un_appel(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/doc.py", '"""Voir https://api.anthropic.com/v1/messages."""\nX = 1\n')
    assert run_appel_ia_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


def test_racine_absente_est_SKIP_trace(tmp_path: Path) -> None:
    verdict = run_appel_ia_gate(tmp_path / "absente")
    assert verdict.passed is True
    assert verdict.findings[0]["non_juge"] == "gate entier"


def test_syntaxe_illisible_est_non_jugee_sans_masquer_le_reste(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/casse.py", "def (:\n")
    _ecrire(tmp_path, "app/ia.py", CONNECTEUR_FAUTIF)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is False
    assert any("casse.py" in f.get("skipped", "") for f in verdict.findings)


def test_connecteur_javascript_est_signale_non_juge(tmp_path: Path) -> None:
    _ecrire(tmp_path, "src/ia.ts", "const r = await client.messages.create({ model });\n")
    _ecrire(tmp_path, "app/util.py", "X = 1\n")
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is True
    assert "1 fichier(s) non jugé(s)" in verdict.findings[0]["skipped"]
    assert verdict.findings[0]["non_juge"] == "gate entier", "rien de jugé : SKIP, jamais PASS"


# --- IA5 / IA6 : valeurs périssables en dur --------------------------------------------------


def test_identifiant_de_modele_en_dur_sans_date_est_un_ECHEC(tmp_path: Path) -> None:
    _ecrire(tmp_path, "backend/app/services/config_ia.py",
            'MODELES = ["claude-sonnet-x-1", "claude-haiku-x-1"]\n')
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is False
    constats = [f for f in verdict.findings if f.get("regle") == "IA5"]
    assert len(constats) == 1, "une liste de modèles ne fait qu'un constat"
    assert constats[0]["ligne"] == "1"


def test_tarif_en_dur_sans_date_est_un_ECHEC(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/couts.py", "TARIF_PAR_MTOK = {'entree': 2.0, 'sortie': 10.0}\n")
    assert _regles(tmp_path) == ["IA5"]


def test_date_sans_source_ne_suffit_pas(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/couts.py", "# 2026-11-22\nTARIF_PAR_MTOK = 2.0\n")
    assert _regles(tmp_path) == ["IA5"]


PEREMPTION = '''\
from datetime import date

RELEVE_LE = date(2026, 11, 22)


def verifier_peremption(age_max_jours: int = 90) -> bool:
    return (date.today() - RELEVE_LE).days > age_max_jours
'''


def test_litteraux_dates_et_sources_avec_alerte_de_peremption_passent(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/config_ia.py", (
        "# source : https://exemple.invalid/tarifs, lue le 2026-11-22\n"
        "TARIF_PAR_MTOK = {'entree': 2.0, 'sortie': 10.0}\n"
        "MODELE_DE_REPLI = 'claude-x-1'  # source : référentiel du pilot, relevé le 2026-11-22\n"
    ))
    _ecrire(tmp_path, "app/peremption.py", PEREMPTION)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is True, verdict.findings
    assert not verdict.findings[0].get("non_juge"), "des littéraux ont été jugés : PASS, pas SKIP"


def test_litteraux_dates_sans_alerte_de_peremption_sont_un_ECHEC(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/config_ia.py", (
        "# source : https://exemple.invalid/tarifs, lue le 2026-11-22\n"
        "TARIF_PAR_MTOK = {'entree': 2.0, 'sortie': 10.0}\n"
    ))
    assert _regles(tmp_path) == ["IA6"]


def test_perimetre_n_est_pas_une_alerte_de_peremption(tmp_path: Path) -> None:
    """Le mot « périmètre » ne doit pas faire croire à une alerte : l'alerte se nomme."""
    _ecrire(tmp_path, "app/config_ia.py", (
        "# source : https://exemple.invalid/tarifs, lue le 2026-11-22\n"
        "TARIF_PAR_MTOK = 2.0\n"
        "def perimetre() -> int:\n    return 1\n"
    ))
    assert _regles(tmp_path) == ["IA6"]


def test_signature_avec_modele_par_defaut_est_jugee_sur_sa_ligne(tmp_path: Path) -> None:
    """Une date au bas de la fonction ne rachète pas le défaut de sa signature."""
    _ecrire(tmp_path, "app/ia.py", (
        "def rediger(modele: str = 'claude-x-1') -> str:\n"
        "    # source : référentiel, lu le 2026-11-22\n"
        "    return modele\n"
    ))
    assert _regles(tmp_path) == ["IA5"]


def test_identifiant_dans_une_docstring_n_est_pas_un_litteral(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/ia.py", '"""Le modèle claude-x-1 est lu en base."""\nX = 1\n')
    assert run_appel_ia_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


def test_chaine_qui_ressemble_a_un_modele_sans_l_etre_n_est_pas_signalee(
    tmp_path: Path,
) -> None:
    _ecrire(tmp_path, "app/x.py",
            "CODE = 'claude-code is a tool, not an id'\nN = 'o1 est un nom'\n")
    assert run_appel_ia_gate(tmp_path).findings[0]["non_juge"] == "gate entier"


# --- CLI ---------------------------------------------------------------------------------


def test_cli_fail_nomme_la_regle_et_le_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _ecrire(tmp_path, "app/ia.py", CONNECTEUR_FAUTIF)
    assert main([str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "[IA2]" in err and "[IA3]" in err
    assert "remède :" in err


def test_cli_pass_dit_combien_de_connecteurs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _ecrire(tmp_path, "app/ia.py", CONNECTEUR_CORRIGE)
    assert main([str(tmp_path)]) == 0
    assert capsys.readouterr().out.startswith("appel-ia gate: PASS — 1 connecteur(s) jugé(s)")


def test_cli_skip_n_ecrit_jamais_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert sortie.startswith("appel-ia gate: SKIP (non jugé)")
    assert "PASS" not in sortie


def test_cli_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage:" in capsys.readouterr().err


# --- Le playbook prescrit ce que le gate juge ------------------------------------------------

_PLAYBOOK = Path(__file__).resolve().parents[2] / "docs" / "run-playbook.md"
_REPERE = "Un appel d'IA se règle pour le modèle servi, et son arrêt se lit"


def _discipline() -> str:
    texte = _PLAYBOOK.read_text(encoding="utf-8")
    debut = texte.index("- **" + _REPERE)
    return texte[debut : texte.index("## Quand lire les détails", debut)]


def test_le_playbook_exige_chaque_regle_que_le_gate_juge() -> None:
    discipline = _discipline()
    for regle in ("IA2", "IA3", "IA4", "IA5", "IA6"):
        assert f"**{regle}," in discipline, f"{regle} manque à la consigne de construction"
        assert regle in _REMEDES, f"{regle} : le gate ne juge pas ce que le playbook dit"
    assert "TF-2774" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _discipline().split("```bash")[1].split("```")[0]
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)
    assert module is not None, "le playbook donne la commande du gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert module.group(1) == "conductor.gates.appel_ia_gate"
