"""Gate « appel d'IA » (TF-2774) : un appel d'IA se règle pour le modèle servi, son arrêt se lit,
et ses valeurs périssables disent d'où elles viennent. Recette double sens : chaque règle a sa
fixture rouge (la forme du défaut mesuré chez Produit-12) et sa fixture verte (le remède joué)."""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from conductor.gates.appel_ia_gate import (
    _REMEDES,
    BancIllisible,
    main,
    relever_appels_ia,
    run_appel_ia_gate,
)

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


# --- IA1 : le repli silencieux (TF-2766) ---------------------------------------------------

REPLI_SILENCIEUX = '''\
import anthropic

_ECHECS = ("max_tokens", "refusal")


def _appeler(client: anthropic.Anthropic, modele: str, consigne: str) -> str:
    r = client.messages.create(
        model=modele,
        max_tokens=4000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": consigne}],
    )
    if r.stop_reason in _ECHECS:
        raise RuntimeError(r.stop_reason)
    return str(r.content[0].text)


def rediger(client: anthropic.Anthropic, modele: str, consigne: str) -> str:
    try:
        return _appeler(client, modele, consigne)
    except Exception:
        return ""
'''


def test_repli_qui_rend_une_chaine_vide_sans_trace_est_un_ECHEC(tmp_path: Path) -> None:
    """188 brouillons de production étaient le modèle d'entrée : le connecteur rendait une chaîne
    vide sur toute erreur, sans trace. Le repli se pose dans la fonction PUBLIQUE, pas dans celle
    qui porte l'appel : le gate suit un niveau d'appel."""
    _ecrire(tmp_path, "backend/app/fournisseurs/ia_claude.py", REPLI_SILENCIEUX)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is False
    assert _regles(tmp_path) == ["IA1"]
    ia1 = next(f for f in verdict.findings if f.get("regle") == "IA1")
    assert ia1["ligne"] == "21"
    assert "return ''" in ia1["issue"]
    assert "tracer ET la compter" in ia1["remede"]


def test_repli_par_pass_est_un_ECHEC(tmp_path: Path) -> None:
    code = REPLI_SILENCIEUX.replace('        return ""', "        pass")
    _ecrire(tmp_path, "app/ia.py", code)
    verdict = run_appel_ia_gate(tmp_path)
    assert next(f for f in verdict.findings if f.get("regle") == "IA1")["issue"].count("pass")


def test_repli_qui_trace_est_accepte(tmp_path: Path) -> None:
    """Le remède proposé (tracer le repli) fait passer le gate : une sortie de repli reste
    possible, elle n'est plus silencieuse."""
    code = REPLI_SILENCIEUX.replace(
        '    except Exception:\n        return ""',
        '    except Exception:\n        journal.warning("repli de rediger")\n        return ""',
    ).replace("_ECHECS = (", "journal = logging.getLogger(__name__)\n_ECHECS = (").replace(
        "import anthropic", "import logging\n\nimport anthropic", 1
    )
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == []


def test_repli_qui_compte_est_accepte(tmp_path: Path) -> None:
    code = REPLI_SILENCIEUX.replace(
        '    except Exception:\n        return ""',
        '    except Exception:\n        compteurs.incr("repli_ia")\n        return ""',
    )
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == []


def test_repli_qui_releve_l_erreur_est_accepte(tmp_path: Path) -> None:
    code = REPLI_SILENCIEUX.replace(
        '    except Exception:\n        return ""',
        '    except Exception as exc:\n        raise RedactionEchouee("echec") from exc',
    )
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == []


def test_une_exception_qui_n_entoure_aucun_appel_d_ia_n_est_pas_un_repli(tmp_path: Path) -> None:
    """Un `except: return ""` autour d'un `json.loads` n'est pas le défaut mesuré."""
    code = REPLI_SILENCIEUX + (
        "\n\ndef lire(texte: str) -> dict:\n    import json\n    try:\n"
        "        return json.loads(texte)\n    except ValueError:\n        return {}\n"
    ).replace("dict:", "dict[str, str]:")
    _ecrire(tmp_path, "app/ia.py", code)
    lignes = [
        f["ligne"] for f in run_appel_ia_gate(tmp_path).findings if f.get("regle") == "IA1"
    ]
    assert lignes == ["21"], "seul le repli de l'appel d'IA est relevé"


# --- IA8 : le test de connexion (TF-2766) --------------------------------------------------

TEST_DE_CONNEXION_FAUTIF = CONNECTEUR_CORRIGE + '''

def tester_connexion(client: anthropic.Anthropic, catalogue: list[str]) -> bool:
    r = client.messages.create(
        model=catalogue[-1],
        max_tokens=16,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": "ping"}],
    )
    return r.stop_reason == "end_turn"
'''


def test_test_de_connexion_qui_joue_le_dernier_modele_du_catalogue_est_un_ECHEC(
    tmp_path: Path,
) -> None:
    """Le test de connexion validait le dernier modèle du catalogue, la rédaction en servait un
    autre : la clé et le modèle testés n'étaient pas ceux de la production."""
    _ecrire(tmp_path, "app/ia.py", TEST_DE_CONNEXION_FAUTIF)
    verdict = run_appel_ia_gate(tmp_path)
    ia8 = next(f for f in verdict.findings if f.get("regle") == "IA8")
    assert "catalogue[-1]" in ia8["issue"]
    assert verdict.passed is False


def test_test_de_connexion_qui_joue_un_modele_ecrit_en_dur_est_un_ECHEC(tmp_path: Path) -> None:
    code = TEST_DE_CONNEXION_FAUTIF.replace("catalogue[-1]", '"un-modele-en-dur"')
    _ecrire(tmp_path, "app/ia.py", code)
    assert "IA8" in _regles(tmp_path)


def test_test_de_connexion_qui_joue_le_modele_du_traitement_passe(tmp_path: Path) -> None:
    """Le remède du constat (jouer le modèle réglé du traitement) fait passer le gate."""
    code = TEST_DE_CONNEXION_FAUTIF.replace("catalogue: list[str]", "modele_du_traitement: str")
    code = code.replace("catalogue[-1]", "modele_du_traitement")
    _ecrire(tmp_path, "app/ia.py", code)
    assert _regles(tmp_path) == []


# --- Le banc : ce que le fournisseur ACTIF a rendu (TF-2766) ---------------------------------

MODELE_DE_REPONSE = (
    "Bonjour, merci pour votre message. Nous avons bien reçu votre demande de devis pour la "
    "chambre double du 14 au 18 mars et nous revenons vers vous sous 48 heures avec une "
    "proposition détaillée, tarifs et conditions d'annulation compris. Cordialement, l'équipe."
)
BROUILLON_REEL = (
    "Madame Durand, votre séjour du 14 au 18 mars est confirmé pour deux personnes. Le tarif "
    "convenu est de 640 euros, acompte de 30 % à verser avant le 1er mars. Nous restons à "
    "votre disposition pour toute précision. Bien à vous, Camille."
)


def _banc(racine: Path, mesures: Sequence[Mapping[str, object]],
          connexions: list[dict[str, str]] | None = None) -> Path:
    contenu = {"mesures": mesures, "test_connexion": connexions or []}
    fichier = racine / "banc.json"
    fichier.write_text(json.dumps(contenu), encoding="utf-8")
    return fichier


def _regles_du_banc(racine: Path, banc: Path) -> list[str]:
    return sorted(f["regle"] for f in run_appel_ia_gate(racine, banc).findings if "regle" in f)


def test_banc_dont_la_sortie_est_l_entree_est_un_ECHEC(tmp_path: Path) -> None:
    """Mesure fondatrice : 188 brouillons de production, similarité 0,94 à 1,00 au modèle."""
    banc = _banc(tmp_path, [{"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                             "sortie": MODELE_DE_REPONSE}])
    verdict = run_appel_ia_gate(tmp_path, banc)
    assert verdict.passed is False
    constat = next(f for f in verdict.findings if f.get("regle") == "B2")
    assert "identique" in constat["issue"] and constat["ligne"] == "1"


def test_banc_dont_la_sortie_ne_change_qu_un_mot_est_un_ECHEC(tmp_path: Path) -> None:
    proche = MODELE_DE_REPONSE.replace("Cordialement", "Bien cordialement")
    banc = _banc(tmp_path, [{"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                             "sortie": proche}])
    assert _regles_du_banc(tmp_path, banc) == ["B2"]


def test_banc_dont_la_sortie_est_redigee_passe(tmp_path: Path) -> None:
    banc = _banc(tmp_path, [{"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                             "sortie": BROUILLON_REEL}])
    verdict = run_appel_ia_gate(tmp_path, banc)
    assert verdict.passed is True, verdict.findings
    assert not verdict.findings[0].get("non_juge"), "un banc a été jugé : PASS, pas SKIP"


def test_banc_a_sortie_vide_est_un_ECHEC_sauf_refus_declare(tmp_path: Path) -> None:
    vide = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "sortie": "  "}
    assert _regles_du_banc(tmp_path, _banc(tmp_path, [vide])) == ["B1"]
    refus = {**vide, "refus": True}
    assert _regles_du_banc(tmp_path, _banc(tmp_path, [refus])) == []


def test_banc_dont_le_modele_servi_n_est_pas_le_modele_regle_est_un_ECHEC(
    tmp_path: Path,
) -> None:
    mesure = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "sortie": BROUILLON_REEL,
              "modele_regle": "modele-a", "modele_servi": "modele-b"}
    assert _regles_du_banc(tmp_path, _banc(tmp_path, [mesure])) == ["B3"]
    assert _regles_du_banc(
        tmp_path, _banc(tmp_path, [{**mesure, "modele_servi": "modele-a"}])
    ) == []


def test_banc_sans_modele_servi_releve_est_signale_non_juge(tmp_path: Path) -> None:
    mesure = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "sortie": BROUILLON_REEL,
              "modele_regle": "modele-a"}
    verdict = run_appel_ia_gate(tmp_path, _banc(tmp_path, [mesure]))
    assert verdict.passed is True
    assert any("modele_servi" in f.get("skipped", "") for f in verdict.findings)


def test_test_de_connexion_du_banc_doit_jouer_le_modele_regle_du_traitement(
    tmp_path: Path,
) -> None:
    """Le test de connexion jouait le dernier modèle du catalogue, la rédaction un autre."""
    mesure = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "sortie": BROUILLON_REEL,
              "modele_regle": "modele-a", "modele_servi": "modele-a"}
    faux = _banc(tmp_path, [mesure], [{"traitement": "brouillon", "modele": "modele-z"}])
    assert _regles_du_banc(tmp_path, faux) == ["B4"]
    vrai = _banc(tmp_path, [mesure], [{"traitement": "brouillon", "modele": "modele-a"}])
    assert _regles_du_banc(tmp_path, vrai) == []
    inconnu = _banc(tmp_path, [mesure], [{"traitement": "classement", "modele": "modele-a"}])
    assert _regles_du_banc(tmp_path, inconnu) == ["B4"]


def test_banc_en_simple_liste_est_lu(tmp_path: Path) -> None:
    fichier = tmp_path / "banc.json"
    fichier.write_text(json.dumps([{"entree": "a b c d e f g", "sortie": "a b c d e f g"}]),
                       encoding="utf-8")
    assert _regles_du_banc(tmp_path, fichier) == ["B2"]


def test_banc_illisible_n_est_jamais_un_pass(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fichier = tmp_path / "banc.json"
    fichier.write_text("{pas du json", encoding="utf-8")
    with pytest.raises(BancIllisible):
        run_appel_ia_gate(tmp_path, fichier)
    assert main([str(tmp_path), "--banc", str(fichier)]) == 2
    assert "banc illisible" in capsys.readouterr().err
    forme = tmp_path / "forme.json"
    forme.write_text('{"mesures": 3}', encoding="utf-8")
    with pytest.raises(BancIllisible):
        run_appel_ia_gate(tmp_path, forme)
    assert main([str(tmp_path), "--banc", str(tmp_path / "absent.json")]) == 2


def test_cli_banc_fail_nomme_la_mesure_et_le_remede(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    banc = _banc(tmp_path, [{"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                             "sortie": MODELE_DE_REPONSE}])
    assert main([str(tmp_path), "--banc", str(banc)]) == 1
    err = capsys.readouterr().err
    assert "[B2]" in err and "banc.json:1" in err and "remède :" in err and "ACTIF" in err


def test_cli_banc_pass_compte_les_mesures(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    banc = _banc(tmp_path, [{"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                             "sortie": BROUILLON_REEL}])
    assert main([str(tmp_path), "--banc", str(banc)]) == 0
    assert "1 mesure(s) de banc" in capsys.readouterr().out


def test_cli_option_inconnue_est_un_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["racine", "--inconnue"]) == 2
    assert "usage:" in capsys.readouterr().err


# --- IA7, B5, B6 : la rédaction par IA et sa sortie de refus (TF-2775) -----------------------

REDACTION_SANS_REFUS = '''\
import anthropic

CONSIGNE = "Rédige un brouillon de réponse au message reçu, dans le ton de l'agence."
_ECHECS = ("max_tokens", "refusal")


def brouillon(client: anthropic.Anthropic, modele: str, message: str) -> str:
    r = client.messages.create(
        model=modele,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=CONSIGNE,
        messages=[{"role": "user", "content": message}],
    )
    if r.stop_reason in _ECHECS:
        raise RuntimeError(r.stop_reason)
    return str(r.content[0].text)
'''

REDACTION_AVEC_REFUS = REDACTION_SANS_REFUS.replace(
    "_ECHECS = (",
    'LIGNE_DE_REFUS = "REFUS :"\n_ECHECS = (',
).replace(
    "    return str(r.content[0].text)",
    "    texte = str(r.content[0].text)\n"
    "    if texte.startswith(LIGNE_DE_REFUS):\n"
    "        raise RuntimeError(texte)\n"
    "    return texte",
)


def test_redaction_par_ia_sans_ligne_de_refus_est_un_ECHEC(tmp_path: Path) -> None:
    """7 rédactions réelles sur 20 écrivaient « Pas de brouillon… » en prose, et le produit le
    déposait comme brouillon : aucune sortie de refus n'était convenue."""
    _ecrire(tmp_path, "app/brouillon.py", REDACTION_SANS_REFUS)
    verdict = run_appel_ia_gate(tmp_path)
    assert verdict.passed is False
    assert _regles(tmp_path) == ["IA7"]
    ia7 = next(f for f in verdict.findings if f.get("regle") == "IA7")
    assert ia7["ligne"] == "3", "la ligne de la consigne de rédaction"
    assert "REFUS" in ia7["remede"] and "taux de refus" in ia7["remede"]


def test_redaction_avec_ligne_de_refus_reconnue_passe(tmp_path: Path) -> None:
    """Le remède proposé (une ligne de refus marquée, reconnue avant tout dépôt) fait passer."""
    _ecrire(tmp_path, "app/brouillon.py", REDACTION_AVEC_REFUS)
    assert run_appel_ia_gate(tmp_path).passed is True


def test_la_ligne_de_refus_peut_etre_reconnue_dans_un_autre_fichier(tmp_path: Path) -> None:
    _ecrire(tmp_path, "app/brouillon.py", REDACTION_SANS_REFUS)
    _ecrire(tmp_path, "app/refus.py", 'MARQUEUR_REFUS = "REFUS :"\n')
    assert _regles(tmp_path) == []


def test_un_nom_de_ligne_de_refus_suffit_au_gate_statique(tmp_path: Path) -> None:
    code = REDACTION_SANS_REFUS.replace("_ECHECS = (", "ligne_de_refus = 'x'\n_ECHECS = (")
    _ecrire(tmp_path, "app/brouillon.py", code)
    assert _regles(tmp_path) == []


def test_un_connecteur_qui_ne_redige_pas_n_a_pas_besoin_de_refus(tmp_path: Path) -> None:
    code = REDACTION_SANS_REFUS.replace(
        "Rédige un brouillon de réponse au message reçu, dans le ton de l'agence.",
        "Classe le message reçu parmi les rubriques données et réponds par son numéro.",
    )
    _ecrire(tmp_path, "app/classement.py", code)
    assert _regles(tmp_path) == []


def test_une_consigne_de_redaction_en_docstring_ne_compte_pas(tmp_path: Path) -> None:
    code = '"""Rédige un brouillon de réponse au message reçu."""\n' + REDACTION_SANS_REFUS.replace(
        "Rédige un brouillon de réponse au message reçu, dans le ton de l'agence.",
        "Classe le message reçu parmi les rubriques données.",
    )
    _ecrire(tmp_path, "app/brouillon.py", code)
    assert _regles(tmp_path) == []


def _rediges(n: int) -> list[dict[str, object]]:
    return [
        {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "sortie": BROUILLON_REEL}
        for _ in range(n)
    ]


def _refuses(n: int) -> list[dict[str, object]]:
    return [
        {"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
         "sortie": "REFUS : le message n'appelle aucune réponse", "refus": True}
        for _ in range(n)
    ]


def test_banc_dont_la_sortie_est_un_commentaire_du_modele_est_un_ECHEC(tmp_path: Path) -> None:
    """« Pas de brouillon… » déposé comme brouillon : 7 rédactions réelles sur 20 au banc."""
    commentaire = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                   "sortie": "Pas de brouillon : ce message n'appelle aucune réponse."}
    banc = _banc(tmp_path, [*_rediges(13), *[commentaire] * 7])
    verdict = run_appel_ia_gate(tmp_path, banc)
    assert verdict.passed is False
    assert [f["regle"] for f in verdict.findings if "regle" in f] == ["B5"] * 7


def test_le_meme_texte_declare_en_refus_n_est_pas_un_commentaire_depose(tmp_path: Path) -> None:
    refus = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE, "refus": True,
             "sortie": "Pas de brouillon : ce message n'appelle aucune réponse."}
    assert _regles_du_banc(tmp_path, _banc(tmp_path, [refus])) == []


def test_banc_dont_la_sortie_s_ouvre_sur_un_en_tete_interdit_est_un_ECHEC(
    tmp_path: Path,
) -> None:
    """2 textes sur 20 s'ouvraient sur « Objet : » : l'en-tête n'est pas le texte demandé."""
    avec_objet = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
                  "sortie": "Objet : votre séjour\n\n" + BROUILLON_REEL}
    banc = _banc(tmp_path, [avec_objet])
    assert _regles_du_banc(tmp_path, banc) == [], "sans consigne, l'en-tête n'est pas jugé"
    verdict = run_appel_ia_gate(tmp_path, banc, debuts_interdits=["objet :"])
    assert [f["regle"] for f in verdict.findings if "regle" in f] == ["B5"]
    assert verdict.passed is False


def test_taux_de_refus_au_dela_du_seuil_est_un_ECHEC(tmp_path: Path) -> None:
    """Une consigne de refus trop large a fait passer les refus à 18 sur 20."""
    banc = _banc(tmp_path, [*_rediges(2), *_refuses(18)])
    verdict = run_appel_ia_gate(tmp_path, banc, taux_refus_max=0.35)
    assert verdict.passed is False
    constat = next(f for f in verdict.findings if f.get("regle") == "B6")
    assert "18 sur 20" in constat["issue"] and "90%" in constat["issue"]
    assert "consigne de refus" in constat["remede"]


def test_taux_de_refus_sous_le_seuil_passe(tmp_path: Path) -> None:
    banc = _banc(tmp_path, [*_rediges(16), *_refuses(4)])
    assert run_appel_ia_gate(tmp_path, banc, taux_refus_max=0.35).passed is True


def test_taux_de_refus_sans_seuil_est_mesure_et_non_juge(tmp_path: Path) -> None:
    banc = _banc(tmp_path, [*_rediges(13), *_refuses(7)])
    verdict = run_appel_ia_gate(tmp_path, banc)
    assert verdict.passed is True
    notice = next(f for f in verdict.findings if "refus sur" in f.get("skipped", ""))
    assert "7 refus sur 20 (35%)" in notice["skipped"] and "non jugé" in notice["skipped"]


def test_le_taux_de_refus_se_juge_par_traitement(tmp_path: Path) -> None:
    """Un classement qui ne refuse jamais ne dilue pas le refus d'une rédaction."""
    classement = [{"traitement": "classement", "entree": "a b c", "sortie": "2"}] * 20
    banc = _banc(tmp_path, [*_refuses(10), *classement])
    verdict = run_appel_ia_gate(tmp_path, banc, taux_refus_max=0.3)
    assert [f["regle"] for f in verdict.findings if "regle" in f] == ["B6"]


def test_cli_taux_et_debut_interdit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    banc = _banc(tmp_path, [*_rediges(2), *_refuses(18)])
    assert main([str(tmp_path), "--banc", str(banc), "--taux-refus-max", "0.35"]) == 1
    assert "[B6]" in capsys.readouterr().err
    objet = {"traitement": "brouillon", "entree": MODELE_DE_REPONSE,
             "sortie": "Objet : x\n" + BROUILLON_REEL}
    banc = _banc(tmp_path, [objet])
    assert main([str(tmp_path), "--banc", str(banc), "--debut-interdit", "Objet :"]) == 1
    assert "[B5]" in capsys.readouterr().err


@pytest.mark.parametrize("seuil", ["1.5", "-0.1", "beaucoup"])
def test_cli_seuil_hors_de_zero_a_un_est_un_usage(
    seuil: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path), "--taux-refus-max", seuil]) == 2
    assert "usage:" in capsys.readouterr().err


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
    for regle in ("IA1", "IA2", "IA3", "IA4", "IA5", "IA6", "IA7", "IA8"):
        assert f"**{regle}," in discipline, f"{regle} manque à la consigne de construction"
        assert regle in _REMEDES, f"{regle} : le gate ne juge pas ce que le playbook dit"
    for regle in ("B1", "B2", "B3", "B4", "B5", "B6"):
        assert f"{regle} (" in discipline, f"{regle} : le banc est décrit au playbook"
        assert regle in _REMEDES, f"{regle} : le gate ne juge pas ce que le playbook dit"
    assert "TF-2774" in discipline and "TF-2766" in discipline and "TF-2775" in discipline


def test_la_commande_du_playbook_est_celle_du_gate() -> None:
    bloc = _discipline().split("```bash")[1].split("```")[0]
    module = re.search(r"python -m (conductor\.gates\.\w+)", bloc)
    assert module is not None, "le playbook donne la commande du gate"
    assert importlib.util.find_spec(module.group(1)) is not None, "le module cité existe"
    assert module.group(1) == "conductor.gates.appel_ia_gate"
    for option in ("--banc", "--taux-refus-max", "--debut-interdit"):
        assert option in _discipline() and option in gate_source(), f"{option} : playbook et gate"
    assert "--banc" in bloc and "--taux-refus-max" in bloc


def gate_source() -> str:
    module = importlib.import_module("conductor.gates.appel_ia_gate")
    return Path(module.__file__ or "").read_text(encoding="utf-8")
