# Run Playbook — porte d'entrée unique (tous contextes)

> **Commence ici.** Ce playbook est l'unique point d'entrée pour piloter digit-ai-forge-development, quel
> que soit le contexte : nouveau projet, mise à jour de la forge, continuation d'un projet généré,
> ou reprise d'un projet externe. Il **détecte le contexte** et **route** vers le bon flux.
>
> Détails de référence (liés depuis ici, pas à lire d'abord) :
> [conductor-run-playbook](conductor-run-playbook.md) (phases A→E, pièces jointes, sections pilote) ·
> [unattended-run-playbook](superpowers/unattended-run-playbook.md) (sous-mode autonome « lance et reviens »).

## La méthode en un écran

```
[0] Forge & préflight (toujours)  ── met à jour la forge (outil externe) + vérifie l'environnement
        │
[-1] Détecte le contexte ───────────┬── Nouveau (from scratch) ─▶ greenfield · ScaffoldOnramp
        │                           ├── Continuation (projet forge) ─▶ brownfield · NoOnramp · complement
        │                           ├── Externe (repo non conforme) ─▶ brownfield · Adapter/Builder + HITL-0
        │                           └── MàJ forge seule ─▶ stop après [0]
        ▼
[Commun] cadrage ─▶ BMAD ─▶ ⛔HITL 1 ─▶ sprint (double gate + gate spec + non-régression) ─▶ ⛔HITL 2
        │
[Mode] standard gouverné  OU  unattended « lance et reviens » (2 gates globaux, merge A/B/C, notifs)
```

**Principe clé.** La forge est un **outil externe** : on l'exécute depuis sa propre copie, on
n'installe rien dans le projet cible. Les évolutions de la forge s'appliquent **au run** (après
`git pull` de la forge), pas par modification du projet.

## Matrice de contexte (Phase −1)

Quatre situations seulement se présentent à l'ouverture d'un run, et le tableau ci-dessous dit
à quel signal chacune se reconnaît, puis vers quel mode de construction elle route.

| Contexte | Signal | Mode / Onramp | Intent |
|---|---|---|---|
| **Nouveau** | pas de repo cible (idée + pièces jointes) | greenfield · `ScaffoldOnramp` (scaffold-first) | — |
| **Continuation** | repo généré par la forge, conforme (pyproject + DESIGN.md + CI) | brownfield · `NoOnramp` (pas de scaffold, baseline) | `complement` |
| **Externe** | repo existant non conforme — **stack quelconque** (FastAPI incomplet, ou toute autre techno) | brownfield · `AdapterOnramp` (FastAPI incomplet) / `BuilderOnramp` (profil résolu) + HITL-0 | `remediation` / `complement` / `both` |
| **MàJ forge seule** | on veut juste rafraîchir l'outil | — | — (stop après Phase 0) |

Le routage est automatique (`select_onramp` : `detect_stack` + `detect_distance`). Le reste du
lifecycle est **identique** pour les trois configurations de construction.

**Stack quelconque (P-14/P-15).** Un repo externe n'a plus besoin d'être FastAPI ou node-ts : la
forge **résout un `TargetProfile`** par cascade — ① manifeste `.forge/profile.toml` → ② profil curé →
③ inférence heuristique (rôles/commandes détectés) → ④ analyse LLM (opt-in). Un repo full-stack
(ex. backend Flask dans `backend/` + front React dans `frontend/`, sans marqueur racine) est
onrampé via `BuilderOnramp` + HITL-0, là où il était rejeté. Erreur **seulement** si le repo
n'expose aucun signal exploitable → fournir un manifeste (voir ci-dessous).

### Manifeste opposable `.forge/profile.toml` (P-18)

Pour décrire explicitement la stack (prioritaire sur toute détection) :

```toml
name = "flask-react"
has_ui = true

[roles]                 # rôle -> répertoire
backend  = "backend"
frontend = "frontend"

[pkg_managers]          # rôle -> gestionnaire
backend  = "pip"
frontend = "npm"

[commands.backend]      # commandes par rôle ; clé absente = non applicable (skip tracé)
test = "pytest"
[commands.frontend]
test  = "npm test"
build = "npm run build"
```

## Le prompt opérateur générique (copy-paste)

À coller dans une session Claude Code **ouverte dans le dossier de ton projet** (ou un dossier vide
pour un nouveau). **Aucune variable à remplir** : il localise/met à jour la forge, analyse le dossier,
déduit le contexte et te **propose** quoi faire avant d'exécuter.

```
# Mission — Run digit-ai-forge-development (porte d'entrée auto-détectée)

Tu t'exécutes DANS le dossier courant. Tu n'as AUCUNE variable à me faire remplir : tu localises et
mets à jour la forge, tu analyses le dossier courant, tu DÉDUIS le contexte et tu me PROPOSES quoi
faire, puis tu attends ma validation avant toute exécution. La forge est un OUTIL EXTERNE — on ne
l'installe pas dans le projet. Ne viole aucun garde-fou.

## Phase 0 — Forge & préflight (automatique)
1. Localise une copie de la forge `digit-ai-forge-development` :
   - cherche un clone existant (dossier courant, parent/voisin, ou `~/.forge-development/digit-ai-forge-development`) ;
   - trouvé → `git -C <forge> checkout main && git -C <forge> pull --ff-only` ;
   - absent → `git clone https://github.com/iguane39/digit-ai-forge-development ~/.forge-development/digit-ai-forge-development`.
   Puis `uv sync` dans la forge. Annonce le chemin retenu (FORGE) + `git -C <forge> log --oneline -1`.
2. Préflight (fail-fast) : `gh auth status` + `export GITHUB_PERSONAL_ACCESS_TOKEN=$(gh auth token)` ;
   `claude`, `uv`, `node`/`npx`, `git`, réseau. Renvoie une table OK/KO.

## Phase A — Diagnostic du dossier courant + PROPOSITION (n'exécute rien encore)
Analyse le dossier courant SANS le modifier, pour déduire le contexte :
- vide / aucun marqueur de projet → **Nouveau** (greenfield).
- marqueurs forge conformes (pyproject + DESIGN.md + CI) + artefacts `_bmad-output/` → **Continuation**
  d'un projet déjà démarré avec la méthode.
- repo existant non conforme (un marqueur manque, stack quelconque) → **Externe** (à normaliser).
Lis aussi : l'historique git et le dernier tag `run/<slug>/epic-<n>`, `_bmad-output/planning-artifacts/epics.md`
(stories déjà faites), un éventuel `PLAN.md`, et l'état des gates (baseline verte/rouge).
→ PRÉSENTE-moi alors : (1) le **contexte détecté** + les preuves trouvées ; (2) l'**intention proposée**
  (démarrer un nouveau SaaS / poursuivre avec les prochaines EPICs / remédier les rouges / onboarder un
  externe) ; (3) un **aperçu** de ce qui serait planifié ; (4) le **mode** suggéré (standard gouverné ou
  unattended « lance et reviens »). Si une baseline est rouge → signale-la (HITL-0) avec la question :
  cibler ces rouges, ou seulement « ne pas aggraver » ? **ATTENDS ma validation (ou ma correction).**

## Phase B — Exécution (après ma validation)
- Effets réels (run pilote) : `export CONDUCTOR_USE_CLAUDE_ANALYZER=1 CONDUCTOR_ENABLE_REAL_BMAD=1 CONDUCTOR_ENABLE_SPEC_REVIEW=1 CONDUCTOR_ENABLE_REAL_BAD=1`.
- Lance le conductor depuis la forge, ciblant le dossier courant :
  - **Nouveau** : `uv run --project "<FORGE>" python -m conductor run "<idée validée>"`
  - **Continuation** : `uv run --project "<FORGE>" python -m conductor run "<features validées>" --mode brownfield --repo "$(pwd)" --intent complement`
  - **Externe** : `uv run --project "<FORGE>" python -m conductor run "<objectif validé>" --mode brownfield --repo "$(pwd)" --intent <remediation|complement|both>`
- Options de cadrage (facultatives, valables pour les trois cas) : `--charter <chemin/DESIGN.md>`
  (charte client), `--target <slug>` (cible de production), `--style <slug>` (style design),
  `--scope <chemin.json>` (scope SaaS build/buy par brique).
- **Codes de retour** : `0` run complet · `2` **pause HITL** (légitime, la question est imprimée en
  clair — ne la traite JAMAIS comme un échec) · `1` erreur. Sortie machine systématique dans
  `<repo cible>/_forge-output/run-report.json`.
- **Réglages de plateforme à la création (D-178, TF-2228)** : un projet qui crée ou configure
  Supabase, GitHub ou Cloudflare joue `uv run --project "<FORGE>" python -m conductor.reglages_surs
  --projet "$(pwd)"` (secrets lus dans l'environnement, jamais dans un `.env`). Le script lit
  `references/REGLAGES-SURS-PAR-DEFAUT.json` du pilot, lit puis écrit puis relit chaque réglage
  classé `defaut`, n'écrit un réglage classé `decision` qu'avec un choix consigné
  (`--decisions <fichier.json>`), et applique les migrations de `supabase/migrations/` par l'API
  de gestion en HTTPS. `0` tout vert · `1` manque nommé (écart, variable absente, condition non
  tenue) · `2` registre ou décisions refusés. `--simulation` ne lance aucune commande.
- Flux : onramp → BMAD → **HITL 1** (valide PRD/archi) → sprint `/bad` sous double gate + gate
  spec-compliance + non-régression → **HITL 2** (PR-ready). À chaque HITL : récap, STOP, attends mon « go ».
- Si j'ai choisi le mode unattended : suis `<FORGE>/docs/superpowers/unattended-run-playbook.md`
  (2 gates globaux, politique de merge A/B/C, notifications) — n'invoque AUCUN arrêt de cérémonie
  (ni le gate « relis la spec » du brainstorming) : auto-valide, journalise, enchaîne.

## Défauts des skills (ne pas redemander)
- **Exécution = subagent-driven, TOUJOURS, jamais demandé** : ne pose PAS le choix subagent/inline
  du skill writing-plans (préférence « multi-agents par défaut ») — dans les deux modes.
- **finishing-a-branch** : pas de menu en cours de run (merge local si gate vert ; merge `main` à la revue finale).

## Bascule de mode à tout moment (avec portée)
- En mode **standard**, à CHAQUE arrêt de cérémonie, propose TOUJOURS — en plus des options
  normales — un choix de **portée d'autonomie** :
  1. **Pas à pas** (cette EPIC, puis je redemande) ;
  2. **Unattended — cette EPIC** (enchaîne ses sous-EPICs, re-checkpoint en fin d'EPIC) ;
  3. **Unattended — cette priorité** (toutes les EPICs de la priorité courante, re-checkpoint à la priorité suivante) ;
  4. **Unattended — tout** (jusqu'à la revue finale).
  Journalise la portée choisie ; enchaîne sans cérémonie jusqu'à la frontière, puis re-propose le
  choix (sauf « tout »). Permet d'avancer pas à pas, EPIC par EPIC, ou priorité par priorité.
- Les gates de **gouvernance** (HITL produit, revue finale, double gate, bloqueurs durs) restent
  quel que soit le choix.

## Garde-fous (NON négociables)
- 2 HITL préservés ; `auto_pr_merge=false` ; aucun merge sur `main` sans ma revue.
- Merges locaux par EPIC autorisés SI double gate vert ; merge GitHub = humain, à la fin.
- `/bad` uniquement sur un repo dont `main` est branch-protected ; jamais sur du code sensible sans revue.
- Ne supprime aucun garde-fou ; ne devine pas en silence sur l'irréversible (→ stop). Ne modifie rien
  en Phase A (diagnostic en lecture seule).
- Findings du gate spec persistés dans `SPEC_FINDINGS.md` (statut traité/non-traité).

### Garde-fous de plateforme du poste de construction

Un garde-fou de plateforme est une règle du poste ou de l'hébergeur qui refuse un geste de la
chaîne. Le registre de l'écosystème est `references/GARDE-FOUS-PLATEFORME.json` du pilot ; un
produit qui en rencontre un absent le remonte dans son lot de clôture.

- **Windows, stratégie de contrôle d'application : extensions compilées de SQLAlchemy 2.1
  bloquées (TF-1782, lot Produit-83 du 15/10/2026).** Sur un poste dont la stratégie refuse les
  DLL non approuvées, `import sqlalchemy` lève `ImportError: DLL load failed` sur les modules
  `*_cy.*.pyd`. Remède éprouvé chez le produit : installer SQLAlchemy en Python pur, le module
  livrant des équivalents purs que l'import retient seuls.

  ```toml
  [tool.uv]
  no-binary-package = ["sqlalchemy"]

  [tool.uv.extra-build-variables]
  sqlalchemy = { DISABLE_SQLALCHEMY_CEXT = "1" }
  ```

  Test : `uv run python -c "import sqlalchemy.engine._row_cy as m; print(m.__file__)"` imprime un
  chemin en `.py`, jamais en `.pyd` (rejoué le 15/10/2026 : installation pure, `_row_cy.py`).
  Limite déclarée : la stratégie dépend du poste. Le même jour, dans un environnement neuf d'un
  poste du parc, la roue compilée de SQLAlchemy 2.1.4 se chargeait (`_row_cy.cp312-win_amd64.pyd`) :
  le garde-fou s'applique où l'import échoue, et le produit le constate avant de l'appliquer.

## Sortie attendue
RUN LOG : version de la forge, contexte détecté + preuves, intention validée, baseline (+ rouges
signalés), EPICs planifiées / done / blocked, décisions, PR PR-ready (non mergées), findings spec,
coût/temps approximatifs.
```

## Sortie machine & codes de retour

Un run laisse une trace exploitable par un **outil** (CI, script, agent superviseur), en plus du
RUN LOG destiné à l'humain.

**Fichier** — `<repo cible>/_forge-output/run-report.json`, écrit dans les **trois** issues d'un run
(complet, pause HITL, échec) et écrasé à chaque run :

```json
{
  "status": "complete",
  "generated_at": "2026-08-04T12:30:45Z",
  "idea": "un CRM pour artisans",
  "mode": "greenfield",
  "target": "generated/un-crm-pour-artisans",
  "detail": "",
  "sprint": { "results": [], "hitl2_approved": false, "merged": false }
}
```

`status` vaut `complete` · `hitl-pending` · `error` ; `sprint` est le `SprintReport` de l'étape E,
`null` tant qu'elle n'a pas rendu son bilan ; `detail` porte la question HITL ou le message
d'erreur. `merged` reste verrouillé à `false` (décision 07).

**Codes de retour de `conductor run`**

| Code | Sens | Réaction attendue |
|---|---|---|
| `0` | run complet (E a rendu son bilan) | lire `run-report.json`, passer à la revue HITL 2 |
| `2` | **pause HITL** — pas un échec | traiter la question imprimée, approuver, relancer |
| `1` | erreur | lire `detail` (rapport) ou stderr, corriger, relancer |

Un `2` est une pause **par conception** : en automatisation ou en CI, ne le confonds pas avec un
échec (sinon la gouvernance HITL passe pour une panne).

## Options de cadrage du CLI

Le run s'exécute sans aucune de ces options ; elles servent à écarter un défaut quand le
contexte l'exige. Le tableau donne, pour chacune, la valeur retenue à défaut et ce qu'elle change.

| Flag | Défaut | Rôle |
|---|---|---|
| `--mode` | `greenfield` | `greenfield` / `brownfield` |
| `--repo` | — | repo cible existant (exigé en brownfield) |
| `--intent` | `remediation` | `remediation` / `complement` / `both` |
| `--charter` | `design/DESIGN.md` | chemin du `DESIGN.md` client (charte de marque) |
| `--target` | `fastapi-saas` | slug de la cible de production |
| `--style` | `digitai` | slug du style design retenu |
| `--scope` | — | fichier JSON du scope SaaS (build/buy par brique) |

Format de `--scope` — une liste de briques, validée par les contrats pydantic ; un fichier
illisible, un JSON malformé ou un schéma non respecté sort en code `1` avec un message explicite
(aucune trace Python) :

```json
[
  { "name": "billing", "decision": "buy" },
  { "name": "analytics", "decision": "skip" }
]
```

`decision` ∈ `build` · `buy` · `skip`. Les briques de **t0** (`multi-tenancy`, `rbac`, `auth-sso`)
restent forcées en `build` quoi que contienne le fichier (décision canonique 05), et un nom hors
catalogue est rejeté tôt.

## Traçabilité des exigences (RV-1)

Convention éprouvée sur le premier produit réel construit via la forge (mode dégradé, 3 tranches
Opus, 581 tests), à présent standardisée : **chaque test cite l'identifiant de l'exigence qu'il
vérifie**, dans sa docstring (`"""E-042 — une facture ne peut être créée sans client
rattaché."""`) ou dans son nom. Un nom Python ne peut pas porter le tiret : il cite l'exigence par
un souligné, `test_facture_sans_client_E_042`, que le gate ramène à `E-042` (TF-1780, lot
Produit-83 du 15/10/2026 : la forme à tiret lève SyntaxError).

- **Source des identifiants — arbitrage D-V3 (décidé le 11/08/2026, TF-0008)** : le référentiel
  amont **officiel** est `EXIGENCES.json` (forge-conception) — dans tout run de l'écosystème
  forge, il fait foi et n'a pas de concurrent : la décision n'est plus re-payée à chaque produit.
  BMAD n'est **pas un second amont** : c'est la voie de planification interne de cette forge
  (PRD/épics **dérivés** de l'amont quand l'écosystème est là) et la seule source admise en
  usage **standalone**, hors écosystème (`_bmad-output/planning-artifacts/epics.md`) — usage
  alors consigné comme dégradé au ledger du run.
- **Gate de complétude** : par grep — 100 % des exigences MVP doivent avoir **au moins un test**
  qui les cite. Un identifiant sans test citant fait échouer le gate. Le gate exécutable est
  `conductor.gates.traceability_gate` ; il prend un ou plusieurs dossiers de tests et ne compte,
  côté interface, que les fichiers `*.test.*` et `*.spec.*`.

```bash
# Le gate (exit 0 PASS, 1 exigences MVP non citées, 2 usage)
uv run python -m conductor.gates.traceability_gate forge/etapes/conception/EXIGENCES.json \
  backend/tests e2e frontend/src

# Le même contrôle à la main. EXIGENCES.json est un OBJET : les exigences sont sous .exigences
# (TF-1779). tr retire le retour chariot que jq émet sous Windows, sans quoi comm ne rapproche rien.
comm -23 <(jq -r '.exigences[] | select(.palier == "MVP") | .id' EXIGENCES.json | tr -d '\r' | sort -u) \
         <(grep -rhoE 'E[-_][0-9]{3}' backend/tests e2e frontend/src \
             --include='*.py' --include='*.test.ts' --include='*.test.tsx' --include='*.spec.ts' \
           | tr _ - | sort -u)
# attendu : aucune ligne
```

Mesuré le 15/10/2026 sur le référentiel réel d'un produit (80 exigences, 74 MVP) : l'ancien filtre
`.[].id` s'arrête sur « Cannot index string with string "id" » (exit 5) ; le filtre corrigé lit
74 identifiants ; limité à `backend/tests`, il en déclare 4 non cités, que les tests d'interface et
de parcours citent ; sur les trois dossiers, aucune ligne.

> **Source unique des disciplines de livrable (TF-0007).** Les deux sections ci-dessous —
> auditabilité (RV-2) et disciplines de production (RV-3/RV-4, lois 1-4) — sont la référence
> unique de ce que doit respecter tout produit construit par cette forge. Elles ne se copient
> pas ailleurs : le `CLAUDE.md` du pilot et celui d'un produit y renvoient (lien), ils ne
> dupliquent pas cette prose. Toute évolution des disciplines se fait ici, une seule fois.

## Produit auditable — contrat avec l'auditeur aval (RV-2)

Checklist à appliquer **dès la construction**, pas seulement à l'audit : sur le premier produit
réel, l'auditabilité par `digit-ai-forge-tests` a été découverte trop tard (aller-retour évitable).
C'est un **contrat d'interopérabilité** avec l'auditeur de l'écosystème. Sa source est
digit-ai-forge-tests, `README.md`, section « Contrat du projet audité » (conventions par pan,
effet de chacune quand elle manque), complétée par la section « Structure attendue du projet
cible ». La liste ci-dessous en reprend les points que la construction doit tenir ; en cas
d'écart, la section de forge-tests fait foi (TF-1781, lot Produit-83 du 15/10/2026) :

- app exposée en **instance module** `app.main:app`, exercée par la suite. Une fabrique est
  admise si le projet la désigne par `FORGE_TESTS_APP="module:attribut"` (pan `api` du contrat).
- couche SQL **observable** : `Engine` SQLAlchemy (pas un driver bas niveau opaque à l'auditeur).
- contraintes nommées `<type>_<table>_<colonne>` (`ck_*`, `uq_*`).
- déclarations `responses=` / `status_code` **exactes** — ce que l'app émet doit être déclaré,
  pas seulement les cas heureux.
- migrations `-- +migrate Up/Down` exercées **aller/retour/rejeu**.

## Produit livrable — disciplines de production (RV-3, RV-4)

Retours de la production v0.1.0 du premier produit réel construit via la forge : trois défauts
constatés une fois livré — fixtures de démo visibles dans l'UI de production (aucune frontière
prod/démo n'était spécifiée), catalogues et tarifs de modèles IA codés en dur (périmés à la
livraison), CTA repris de la maquette sans être câblés. Généralisés en trois disciplines
vérifiables (rejointes ici par la loi 3, surface implicite, pour couvrir les quatre lois
transverses du pilot), à appliquer **dès la construction** — même logique que le contrat RV-2 :
découvrir ça à l'audit ou en prod coûte un aller-retour évitable.

**La liste s'allonge par MESURE, jamais par précaution**, et chaque entrée porte le fait qui l'a
faite naître. Deux disciplines sont entrées le 24/08/2026, toutes deux nées d'une même journée de
production sur un produit réel : *la cause préservée jusqu'à l'écran* (une instruction fausse
affichée à l'utilisateur pour six causes sur sept) et *la vérification post-déploiement* (un run
vert de bout en bout qui met une panne totale en service). Une septième a suivi le même jour —
*l'interrupteur d'authentification et son garde sur un FAIT* (un `client_id` faux survivant neuf
jours, cinq recettes inter-profils jamais vertes). Une huitième est entrée le 05/09/2026 —
*l'adresse d'un statique porte la version* (une feuille de style d'avant le composant rendue sur
le poste pendant que le serveur répondait 200 sur la feuille à jour). Une neuvième et une dixième
sont entrées le 12/09/2026, sur deux mandats humains distincts du même jour : *le viewport de
conception* (E5 — « Full HD par défaut, responsive jusqu'au 4K ») et *le plancher d'écriture du
produit* (`references\ECRITURE.md`, décisions D-1 (a) et D-3 (a) de la synthèse 20260911j). Une
onzième est entrée le 14/09/2026, décidée par l'étude d'opportunité « socle de la chaîne »
(20260914a, TF-1040) — *une porte prouve qu'elle sait dire non*. Une douzième est entrée le
17/09/2026, mesurée le 11/09/2026 chez Produit-11 (RT-61, TF-1042) — *la parité entre
l'environnement de test et l'image servie*, jumelle de la règle O-10 d'`oracle-ops.mjs`
(forge-ops) qui verrouille le manifeste SERVI à l'empreinte. Une treizième est entrée le
05/11/2026, mesurée chez Produit-86 (TF-2172) — *une saisie refusée se dit sous son champ*.
Une quatorzième est entrée le 22/11/2026, mesurée chez Produit-12 (TF-2774) — *un appel d'IA se
règle pour le modèle servi, et son arrêt se lit*.
Une quinzième l'a rejointe le même jour, mesurée chez Produit-12 (TF-2772) — *un simulateur
rejoue le réel*.
Une seizième et une dix-septième sont entrées le 25/11/2026, mesurées chez Produit-12 le 23/11/2026
(TF-2860, TF-2863) — *un job planifié est échu au premier passage d'une base neuve* et *la
version servie se lit à une seule source*.
Une dix-huitième est entrée le 05/12/2026, mesurée chez Produit-82 le 01/12/2026 (TF-3000, TF-3003,
TF-3010) — *une pile se lance plusieurs fois sur un poste, et une mesure se joue depuis un commit*.
**Dix-huit disciplines à ce jour.**

- **Frontière démo/production.** Tout artefact de démonstration (fixtures, comptes, données
  simulées, endpoints de peuplement) vit derrière un drapeau d'environnement explicite
  (`*_MODE_DEMO` ou équivalent), absent par défaut. L'endpoint de peuplement de la qualif
  (utilisé par l'étape MEP du pilot) relève du **même régime** — ce n'est pas une exception
  silencieuse sous prétexte qu'il sert l'outillage de mise en production.

  Test : le build de production démarré sans le drapeau ne présente **aucune** donnée de
  démonstration — grep des marqueurs de fixtures dans le build + test d'UI vérifiant l'absence.

  ```bash
  # Exemple : marqueurs de démo qui fuiraient dans un build de prod sans le drapeau
  MODE_DEMO=0 <commande_build_prod>
  grep -rE '(fixture|demo|fournisseur-simule|jeu-de-mails)' <dossier_build> \
    && echo "FUITE DÉMO" || echo "OK"
  ```

- **Données volatiles en base.** Catalogues, tarifs, référentiels susceptibles de vieillir ne
  sont **jamais** des constantes du code — table éditable, avec date et source de relevé. Une
  donnée volatile est une donnée, pas du code (loi pilot) : un catalogue codé en dur est
  périmé dès la livraison, pas seulement à terme.

  Test : grep des littéraux suspects (noms de modèles, prix) hors migrations de peuplement
  datées.

  ```bash
  # Exemple : noms de modèles / tarifs en dur hors migration de peuplement
  grep -rnE '"(gpt-|claude-|gemini-)[a-z0-9.-]+"|[0-9]+[.,][0-9]{2}\s*(€|\$|USD|EUR)' \
    --include='*.py' backend/app | grep -v 'migrations/.*_seed_.*\.py'
  ```

  Produit qui appelle OpenAI ou Gemini : le skill `integre-openai-gemini` de cette forge
  (`.claude/skills/integre-openai-gemini/`) fournit la forme de la table des modèles, le référentiel
  daté du pilot où lire les identifiants (`references\MODELES-TIERS.json`), les arrêts datés connus
  (`references/modeles-et-dates.md`, `references/migrations.md`) et un contrôle plus large que le grep
  ci-dessus, qui couvre aussi les plongements, l'audio, l'image et les prix :
  `node .claude/skills/integre-openai-gemini/scripts/controle-modeles.mjs <dossier du code> --autorise <fichier de peuplement>`.

- **Zéro affordance inerte.** Tout élément interactif présent dans les gabarits a un effet
  observable testé — câblé — ou n'est pas repris de la maquette. Toute affordance est câblée ou
  n'existe pas (loi pilot) : un bouton qui ne fait rien n'est pas un défaut mineur, c'est une
  promesse rompue envers l'utilisateur.

  Test : le pan `interface` de forge-tests (contrôle statique des affordances inertes, ajouté
  le 05/08/2026) passe à 100 % — chaque élément interactif des gabarits est nommé et jugé câblé.

  ```bash
  uv run --project "<forge-tests>" python -m forge_tests "<repo>" --pans interface --json
  # couverture interface : ratio 1.0 attendu, zéro élément inerte nommé
  ```

  Limites déclarées par le pan (`non_juge`) : « câblé » est une présomption par coïncidence de
  chaîne entre le gabarit et le JS du projet ; les composants `.jsx`/`.tsx`/`.vue`/`.svelte`
  sont hors périmètre du contrôle statique.

- **Surface implicite proposée d'office, jamais omise en silence (loi pilot, loi 3).** L'oubli
  n'existe pas : la surface implicite d'un SaaS (aide, onboarding, compte, favicon, états vides
  guidés) est proposée d'office en amont, à l'étape conception (`enumere-la-surface`), en
  exigences candidates. Le périmètre de cette forge est de ne jamais la faire disparaître
  silencieusement pendant la construction : ce que le PRD/BMAD reçoit en entrée doit ressortir
  soit construit et tracé (EXIGENCES.json / epics), soit explicitement écarté avec motif — jamais
  absent sans trace.

  Test : au HITL 1 (validation PRD/architecture), le PRD statue explicitement, un par un, sur les
  cinq éléments (aide, onboarding, compte, favicon, états vides guidés) — implémenté (tracé) ou
  écarté (motif consigné). Pas de grep fiable ici : la surface implicite est un contenu de PRD,
  pas un marqueur de code — la revue humaine du HITL 1 est le contrôle ; un des cinq éléments sans
  statut consigné bloque l'approbation.

- **Cause préservée jusqu'à l'écran (TF-0569, 24/08/2026).** Toute erreur qui traverse la
  frontière client porte une cause LISIBLE PAR LA MACHINE — type d'erreur ou clé de message — et
  le client partagé est le seul chemin. L'appel qui ne peut pas l'emprunter se justifie et
  **réutilise le même typage** : `throw new Error("upload failed: " + status)` dans un client qui
  lève partout ailleurs une erreur typée fait retomber sept causes distinctes sur le message
  générique.

  Mesure qui fait naître la discipline : `frontend/src/api/demandes.ts` levait une erreur nue là
  où tout le reste du client levait `ApiError`. Le mappeur `errorKey()` ne reconnaissant que le
  type, SEPT causes arrivaient à l'écran sous une seule phrase — « Une erreur est survenue.
  Réessayez. » : format non accepté, document au-delà de 100 Mo, onzième document, total au-delà
  de 1 Go, refus antivirus, droits insuffisants, coupure réseau. **Dans six cas sur sept,
  l'instruction affichée était FAUSSE** : elle demande de rejouer exactement le geste qui ne peut
  pas aboutir. Cet appel était le SEUL à ne pas passer par `apiFetch`, un envoi
  `multipart/form-data` interdisant d'imposer le `Content-Type` — l'exception technique était
  réelle, sa conséquence sur le typage ne l'était pas.

  Corollaire, et il vaut seul : **un message par défaut ne prescrit jamais un geste.** « Réessayez »
  sur un refus définitif est une instruction fausse, et une instruction fausse coûte plus qu'une
  absence d'instruction — l'utilisateur la suit. Le message par défaut dit ce qui est arrivé et
  qu'on ne sait pas pourquoi ; le geste n'apparaît qu'avec une cause identifiée.

  Test : aucun `throw new Error(` dans la couche client, et chaque cause de refus du serveur a sa
  clé de message dans les catalogues de traduction — les deux nombres se comparent, ils ne se
  supposent pas.

  ```bash
  # 1. aucune erreur nue dans la couche client (le typage partagé est le seul chemin)
  grep -rn 'throw new Error(' frontend/src/api* && echo "ERREUR NUE" || echo "OK"
  # 2. autant de clés de message que de causes de refus déclarées côté serveur
  grep -rhoE '"(unsupported_type|too_large|too_many|total_too_large|antivirus)"' backend/app \
    | sort -u | wc -l
  grep -rhoE 'error\.(unsupported_type|too_large|too_many|total_too_large|antivirus)' frontend/src \
    | sort -u | wc -l
  ```

  Limites déclarées : le grep voit les erreurs nues levées LITTÉRALEMENT, pas celles qu'une
  bibliothèque tierce lève à l'intérieur d'un `fetch` ; et il compare des NOMBRES de causes, pas
  la justesse du texte affiché — un message présent mais faux reste un défaut de relecture.

  **L'AUTRE BOUT DU FIL, mesuré le même jour (TF-0575).** La même famille a frappé côté SERVEUR six
  heures après, et la récurrence est l'argument : cette discipline s'étend plutôt que de se
  dédoubler, parce que deux disciplines pour une même cause se lisent comme deux sujets. Le fait :
  le filet à exceptions de dernier recours (`ServerErrorMiddleware` de Starlette) est monté à
  l'EXTÉRIEUR de toute la pile utilisateur, donc de `CORSMiddleware`. Son `500` part sans
  `access-control-allow-origin`, le navigateur REFUSE de lire la réponse, `fetch` rejette, et
  l'interface affiche « Connexion perdue. Vérifiez votre réseau puis réessayez. » **Un utilisateur
  dont le réseau allait parfaitement bien a été invité à le vérifier, pour une variable
  d'environnement fausse.** Vérifié sur pièces : le `401` de la MÊME route porte bien les en-têtes
  (il passe par `ExceptionMiddleware`, à l'intérieur) ; seul le `500` non géré ne les porte pas.

  La règle générique tient en une phrase : **une réponse d'erreur émise hors de la pile qui pose
  les en-têtes est illisible par le client, et le client la rapporte comme une panne de réseau.**
  Le pire des symptômes : il accuse l'utilisateur.

  Deux contrôles, tous deux mécanisables, et le second ne demande aucune exécution :

  ```bash
  # 1. TEST DE PROPRIÉTÉ DU MONTAGE — dix lignes, et il échoue si quelqu'un déplace le middleware.
  #    Dans une application servant un client d'une AUTRE ORIGINE, une exception NON PRÉVUE doit
  #    produire une réponse portant les en-têtes CORS.
  <lanceur_de_tests> -k "exception_imprevue_reste_lisible_par_le_navigateur"

  # 2. CONTRÔLE STATIQUE DE L'ORDRE DES MIDDLEWARES. `add_middleware` empile À L'ENVERS : le
  #    premier ajouté est le plus INTÉRIEUR. Un filet à exceptions ajouté APRÈS le middleware CORS
  #    est donc inopérant, et rien ne le signale.
  grep -n 'add_middleware' backend/app/main.py
  # attendu : le filet à exceptions AVANT la ligne CORSMiddleware (donc plus intérieur)
  ```

  Limite déclarée : le contrôle statique lit l'ordre des appels dans un fichier, il ne suit pas un
  montage construit dynamiquement (boucle, table de configuration). Le test de propriété, lui, le
  voit dans tous les cas — c'est pourquoi les deux existent et qu'aucun ne remplace l'autre.

- **Aucun déploiement n'est réussi avant d'avoir été vérifié CONTRE L'URL SERVIE (TF-0574,
  24/08/2026).** L'étape de déploiement ne s'arrête pas à `terraform apply` et aux migrations :
  elle appelle, contre l'instance réellement servie, un point de PRÉPARATION qui **tente** une
  connexion à chaque dépendance déclarée et rend leur état une par une, puis un smoke fonctionnel
  qui traverse **chaque adaptateur d'infrastructure** — base, stockage, file de messages,
  antivirus, coffre de secrets. Cette étape **fait échouer le run**, sinon elle rejoint la famille
  des portes décoratives.

  Un point de SANTÉ (`/healthz`) ne suffit pas et ne peut pas suffire : il prouve que le processus
  a démarré, rien de plus. Le point de PRÉPARATION (`/readyz`) est un contrat différent — il essaie,
  et il dit lequel a échoué.

  Mesure qui fait naître la discipline : `APPROVAL_CLAMAV_HOST` valait `clamav`, le nom du service
  dans `docker-compose.yml`, recopié tel quel dans l'infrastructure **six fois** (l'API, le worker,
  quatre tâches planifiées). Ce nom résout sur un poste de développement et **nulle part** en
  Container Apps : chaque téléversement levait `socket.gaierror [Errno -2] Name or service not
  known`. **Le run qui a mis cette panne totale en service était VERT DE BOUT EN BOUT**, recette
  bout-en-bout bloquante de 28 tests comprise. Le défaut a été signalé par un UTILISATEUR et
  diagnostiqué en lisant les journaux du conteneur après coup.

  **Le point structurel, et c'est lui qui généralise** : toutes les portes de la chaîne
  s'exécutaient EN LOCAL, où la valeur fautive est la BONNE valeur — la recette bout-en-bout monte
  `docker compose`, dans lequel le service s'appelle littéralement `clamav`. *Une suite verte y est
  la preuve du contraire de ce qu'on cherche.* Aucune porte locale, si complète soit-elle, ne peut
  voir cette classe de défaut : **une valeur de configuration juste en local et fausse en cible est
  invisible pour tout ce qui s'exécute en local.**

  Test, en quatre contrôles dont trois comparent des NOMBRES plutôt que de supposer :

  ```bash
  # 1. l'étape de déploiement est SUIVIE d'une vérification, et elle est bloquante
  grep -nA4 'terraform apply' <fichier_de_pipeline> | grep -E 'readyz|smoke|continueOnError'
  # attendu : une vérification présente, et AUCUN continueOnError sur elle

  # 2. le point de préparation connaît AUTANT de dépendances que le code déclare d'adaptateurs
  curl -sf "$URL_SERVIE/readyz" | jq -r '.dependances | keys[]' | sort -u | wc -l
  ls backend/app/adapters/*.py | wc -l          # les deux nombres se comparent

  # 3. le pan qualif de forge-tests est joué CONTRE L'URL DÉPLOYÉE, pas à la main sur un poste
  grep -n 'FORGE_TESTS_QUALIF_URL' <fichier_de_pipeline>

  # 4. APRÈS déploiement — la feuille et le script SERVIS portent la version déployée (TF-0798).
  #    On lit la page servie, on en extrait les adresses de statiques, on compare leur version à
  #    celle qu'on vient de mettre en service : deux nombres, aucune supposition.
  VERSION_DEPLOYEE="$(git describe --tags --always)"   # ou la version que le pipeline publie
  curl -sf "$URL_SERVIE/" \
    | grep -oE '(href|src)="[^"]+\.(css|js|mjs)[^"]*"' | grep -c "$VERSION_DEPLOYEE"
  curl -sf "$URL_SERVIE/" \
    | grep -coE '(href|src)="/[^"]+\.(css|js|mjs)[^"]*"'   # les deux nombres se comparent
  #    et l'en-tête du statique lui-même est explicite, jamais absent :
  curl -sI "$URL_SERVIE/static/app.css?v=$VERSION_DEPLOYEE" | grep -i 'cache-control'
  # attendu : une ligne Cache-Control — son ABSENCE est le défaut mesuré le 01/09/2026
  ```

  Limites déclarées : le point de préparation dit qu'une connexion s'ouvre, pas qu'un droit est
  suffisant — un jeton valide pour se connecter et insuffisant pour écrire passera. Le
  décompte des adaptateurs suppose un adaptateur par fichier ; une architecture qui en groupe
  plusieurs par module doit publier sa liste au lieu de la faire deviner. Et le contrôle 4 lit la
  page d'accueil servie : une application dont les statiques ne sont référencés que par des pages
  authentifiées doit viser une de ces pages, sinon elle compare zéro à zéro — un « les deux
  nombres sont égaux » sur deux zéros est le faux vert le plus facile à obtenir.

- **L'interrupteur d'authentification, et son garde sur un FAIT (TF-0592, 24/08/2026).** Dès que
  le produit délègue son identité à un fournisseur d'entreprise — Entra ID, Google Workspace,
  Okta, un IdP SAML —, il porte un **réglage d'authentification déclaré** (`AUTH_MODE` ou
  équivalent) dont le **défaut est le mode SÛR**, et deux gardes **fail-closed** l'encadrent.

  Pourquoi l'interrupteur, avant de parler du garde : *on ne peut pas tester de bout en bout ce
  qu'on ne peut pas authentifier*, et on ne peut pas authentifier N identités distinctes sans N
  comptes réels chez le fournisseur. Or les recettes qui comptent le plus sont celles qui
  traversent plusieurs identités. Sans interrupteur, le produit invente son substitut — et la
  façon la plus tentante de l'inventer, écrire la session à la main dans le stockage du
  navigateur, saute le seul mécanisme qui aurait vu l'erreur : le contrôle d'audience de la
  bibliothèque cliente, qu'une session désérialisée ne rejoue jamais.

  **Le garde ne porte JAMAIS sur le NOM de l'environnement.** `environment == "dev"` ne
  discrimine rien : un environnement Dev cloud porte exactement cette valeur **avec un
  fournisseur réel**. Il porte sur un fait vérifiable au démarrage, dans les deux sens — le mode
  local exige un **émetteur privé**, le mode cible exige une **audience unique**. Un mode
  d'authentification simulé atteignable sur un environnement servi n'est pas une commodité, c'est
  une faille ; le service **refuse de démarrer** plutôt que de servir dans le doute.

  Mesure qui fait naître la discipline : le contournement en place a laissé survivre un
  `client_id` FAUX pendant **neuf jours**, avec trois fichiers portant trois valeurs du même
  identifiant dont deux fausses (`.env.development`, le générateur de configuration, le module de
  profils). Les cinq recettes inter-profils ont échoué au **premier** passage réel en intégration
  continue, après n'avoir **jamais** été vertes — ni à leur écriture, ni depuis. Une demi-journée
  de diagnostic. Et le premier correctif, qui remplaçait la fabrication par une vraie connexion
  par profil, **passait `tsc`, `eslint`, 137 tests unitaires ET le harnais de connexion** en
  cassant quand même les cinq recettes : le choix de profil vivait dans un stockage que l'état
  persisté de la recette ne sauvegarde pas. D'où le corollaire, qui est une règle de code et pas
  de configuration : **la clé qui permet de RELIRE une session vit au même endroit que la
  session** — les séparer recrée la divergence qu'on corrige, sous une forme moins visible.

  Test, en quatre contrôles dont deux portent sur l'ABSENCE et se jouent donc contre un
  démarrage réel plutôt que sur du texte :

  ```bash
  # 1. le réglage existe et son défaut est le mode SÛR (aucune valeur = fournisseur réel)
  grep -rnE 'AUTH_MODE' <racine_backend> | grep -E 'default|fallback|or "'
  # attendu : le repli est le mode CIBLE, jamais le mode local

  # 2. le garde du mode local refuse de démarrer sans émetteur privé — on le VÉRIFIE en le jouant
  AUTH_MODE=local OIDC_ISSUER=https://login.microsoftonline.com/... <commande_demarrage>
  # attendu : exit non nul, message nommant l'émetteur — un démarrage réussi ici est le défaut

  # 3. le garde du mode cible refuse une audience multiple (la liste n'est bornée qu'au local)
  AUTH_MODE=cible OIDC_AUDIENCES='a,b' <commande_demarrage>
  # attendu : exit non nul

  # 4. AUCUN garde ne s'appuie sur le nom de l'environnement pour décider du mode
  grep -rnE '(ENVIRONMENT|ENV|STAGE)\s*[=!]=\s*["\']?(dev|prod)' <racine_backend> | grep -iE 'auth|oidc|issuer|audience'
  # attendu : aucune ligne — un nom d'environnement n'est pas un fait
  ```

  Limites déclarées : les contrôles 2 et 3 exigent de DÉMARRER le service, donc ils vivent dans la
  recette et non dans une porte statique — un garde présent mais inefficace est indiscernable d'un
  garde absent par simple lecture. Et le contrôle 4 lit un vocabulaire : un garde qui compare le
  nom d'environnement via une variable intermédiaire lui échappe. Le versant CONCEPTION de la même
  classe est tenu par la règle EA8 d'`oracle-ears` (forge-conception), qui exige les quatre
  réponses dès que la délégation est nommée dans une exigence.

- **L'adresse d'un fichier statique porte la version, et son en-tête de cache est explicite
  (TF-0798, 05/09/2026).** Toute adresse de fichier statique écrite par un gabarit de rendu du
  produit — feuille de style, script, module — porte la **version de l'application**
  (`?v=<version_app>`) **ou une empreinte de contenu dans son nom** (`app.4f3c9a21.css`), et le
  produit déclare un `Cache-Control` cohérent : **long pour ce qui est empreinté ou versionné,
  court pour le HTML** qui porte ces adresses.

  Mesure qui fait naître la discipline : `curl -sI` sur `app.css` d'une production, le 01/09/2026
  — **200, feuille à jour côté serveur, AUCUN `Cache-Control`** — pendant que le poste de
  l'utilisateur rendait une feuille d'avant le composant livré. Le correctif tenait en un global
  de gabarits (`version_app`) et un `?v=` sur trois adresses des quatre gabarits de tête.

  **Ce qui généralise, et c'est le pire des deux effets.** Sans version dans l'adresse, une mise
  en production ne change pas ce que les postes affichent tant que l'heuristique de cache du
  navigateur n'expire pas — et cette heuristique n'est pas la même pour deux fichiers demandés à
  deux instants différents. Les deux moitiés du produit ne reviennent donc PAS ensemble :
  **script neuf + feuille vieille = une fonctionnalité qui marche et s'affiche cassée**, chez
  certains utilisateurs seulement, pendant une durée que personne ne contrôle. Aucune porte de la
  chaîne ne voit cet état : le serveur répond 200 sur un fichier à jour, la recette bout-en-bout
  demande la page avec un cache vide, et le défaut ne vit que dans le navigateur d'un tiers.

  Et le corollaire, qui explique pourquoi l'en-tête compte autant que l'adresse : **le HTML ne se
  met jamais en cache longtemps.** C'est lui qui porte l'adresse versionnée ; un HTML figé une
  année ne fait pas découvrir la nouvelle adresse, il fige les deux. Long au contenu empreinté,
  court au document qui le nomme — l'inverse annule le versionnement sans rien signaler.

  **Choix du mécanisme (le lot le laissait ouvert)** : `?v=<version_app>` est le **défaut de la
  forge**, l'empreinte de contenu est **acceptée à égalité**. Motif mesuré : le versionnement par
  requête ne demande ni chaîne de construction, ni manifeste, ni réécriture de noms — un global
  de gabarits suffit, et il couvre les pages rendues côté serveur, précisément celles qu'aucun
  bundler n'empreinte. Refuser l'empreinte serait faux dans l'autre sens : la sortie d'un bundler
  l'est déjà, et lui imposer en plus un `?v=` n'ajoute rien. La propriété exigée est la même dans
  les deux cas — *l'adresse change quand le contenu change* — et c'est elle que le gate juge, pas
  la forme retenue.

  Test : le gate `static-cache` de cette forge, joué sur le projet **instancié** (contrôle
  statique, aucun réseau), puis la vérification post-déploiement contre l'URL servie (contrôle 4
  de la discipline précédente).

  ```bash
  # Recette DOUBLE SENS — un projet instancié avec des statiques nus doit être REFUSÉ,
  # le même projet versionné doit PASSER. Un gate qui ne rend jamais de constat ne prouve rien.
  uv run --project "<FORGE>" python -m conductor.gates.static_cache_gate "<repo>"
  # attendu : exit 1 + « [statique-nu] … : adresse '/static/app.css' sans version ni empreinte »
  # après correctif (`?v={{ version_app }}` posé, Cache-Control déclaré) : exit 0, « PASS »

  # Le double sens est joué à chaque recette de la forge, sur des fixtures rouges ET vertes :
  uv run --project "<FORGE>" pytest tests/test_static_cache_gate.py
  ```

  Limites déclarées : le gate lit les adresses écrites **littéralement** dans les gabarits de
  rendu (`.html`, `.htm`, `.jinja`, `.jinja2`, `.j2`) — une adresse entièrement construite à
  l'exécution (concaténation, aide de gabarit qui ne nomme pas le fichier) lui échappe, comme
  elle échappe à tout contrôle statique. Une ressource d'une autre origine (CDN tiers) est hors
  périmètre : sa fraîcheur ne se décide pas depuis le produit. Le contrôle de l'en-tête vérifie
  qu'un `Cache-Control` est **déclaré** dans le code serveur ou la configuration d'infrastructure,
  et qu'aucune durée longue ne vise le HTML ; il ne vérifie pas que la règle déclarée s'applique
  bien à la route servie — seul le contrôle 4 post-déploiement le fait, contre l'URL réelle. Un
  `<meta http-equiv="Cache-Control">` n'est délibérément PAS accepté comme déclaration : les
  navigateurs l'ignorent, et l'accepter fabriquerait un vert sur une règle sans effet.

- **Tout écran de bureau se conçoit à 1920 px, et se vérifie jusqu'au 4K (TF-1066, 12/09/2026,
  règle E5).** Toute maquette ou tout écran de bureau part d'une largeur de 1920 px — jamais de
  1280, jamais de 1440. Les grilles gagnent des colonnes en largeur, pas des marges. Aucun
  conteneur de mise en page ne porte de hauteur fixe. La mesure de lecture reste portée par le
  conteneur (même principe que E4) : une prose ne s'étire pas sur la largeur d'un écran 4K.

  Mesure qui fait naître la discipline : règle humaine du 12/09/2026, posée après un constat
  répété — un composant conçu à 1280 s'étire ou se perd une fois porté à 3840, et aucune largeur
  de référence commune n'existait entre les maquettes et les écrans construits.

  Test : le gate visuel de fin de development joue `render_page.py --widths
  3840,2560,1920,1440,1024,768,390` (grille par défaut du socle une fois étendue) et refuse tout
  défaut bloquant, à quelque largeur que ce soit.

  ```bash
  # gate visuel — sept largeurs, aucun défaut bloquant accepté à aucune d'elles
  python render_page.py "<écran ou page rendue>" --widths 3840,2560,1920,1440,1024,768,390
  # attendu : exit 0, zéro défaut bloquant listé pour CHAQUE largeur — un seul défaut à 3840 suffit à faire échouer le gate
  ```

  Limites déclarées : `render_page.py` vit dans le socle `digit-ai-page-html` de forge-design, pas
  dans ce dépôt — cette discipline cite un contrat de sortie du development, pas un outil que
  cette forge livre elle-même. Le rendu est statique : un composant qui ne s'affiche qu'après une
  interaction (ouverture, focus) échappe au contrôle, au même titre que les états ouverts de la
  section H.

- **Les textes du produit suivent le plancher d'écriture, et ses textes d'application vivent dans
  un fichier de ressources (TF-1064, 12/09/2026).** Tout produit construit par cette forge hérite
  `forge\ECRITURE.md` du pilot — copie conforme — et son hook `ecriture`
  (`forge\hooks\factory.mjs ecriture`), joué à l'écriture de chaque `.md`. Les textes
  d'application (libellés, erreurs, états vides, aide) suivent la règle E-12 en trois formes : un
  libellé nomme ce que la personne contrôle, une erreur dit ce qui s'est passé puis comment
  réparer, un état vide invite à agir. Ces chaînes vivent dans un fichier de ressources
  extractible (JSON, `.arb`, `.po`, `.properties`), jamais en littéraux dispersés dans le code —
  condition pour que l'oracle T4 de forge-design puisse les lire. Un message de commit porte un
  sujet puis un corps, en phrases de trente-cinq mots au plus ; un sujet nu « fix », « wip » ou
  « update » n'est jamais accepté. Le gate de fin de development joue
  `node forge\hooks\factory.mjs ecriture --fichier <chaque .md écrit par le run>` sur tout texte
  que le PostToolUse n'a pas déjà couvert.

  Mesure qui fait naître la discipline : relevé du 11/09/2026, ce playbook ne citait ni les textes
  d'application ni les messages de commit, alors que le plancher d'écriture existait déjà chez le
  pilot pour les documents (TF-0932, TF-0511).

  Test :

  ```bash
  # 1. les chaînes d'application vivent dans un fichier de ressources, pas en littéraux :
  #    texte entre deux balises JSX, puis valeur d'un attribut que la personne lit ou entend
  grep -rnE '>[[:space:]]*[A-Za-zÀ-ÿ][^<>{}=&|_]*</' frontend/src --include=*.tsx \
    | grep -v -E 'locales/|i18n/'
  grep -rnE '(aria-label|title|placeholder|alt|label)="[^"{]*[A-Za-zÀ-ÿ]{2,}[^"]*"' frontend/src \
    --include=*.tsx | grep -v -E 'locales/|i18n/'
  # attendu : aucune ligne — un résultat signale un libellé qui a échappé au fichier de ressources

  # 2. le sujet d'un message de commit n'est jamais un mot nu
  git log --format=%s -20 | grep -iE '^(fix|wip|update)\W*$'
  # attendu : aucune ligne

  # 3. le gate de fin de development rejoue le hook sur les .md que PostToolUse n'a pas couverts
  node forge\hooks\factory.mjs ecriture --fichier docs\run-playbook.md
  ```

  Mesure qui a resserré le contrôle 1 (TF-1786, lot Produit-83 du 15/10/2026) : l'ancien motif,
  toute chaîne entre guillemets, signalait 17 fichiers d'un produit déjà internationalisé, pour
  des valeurs d'attributs (`"col"` 30 fois, `"button"` 26 fois). Rejoué le même jour en lecture
  seule : 0 fichier sur ce produit avec les deux motifs ci-dessus ; sur un second produit React
  sans fichier de ressources, 51 fichiers sur 59, 358 textes entre balises et 65 attributs lus,
  tous des libellés affichés sur l'échantillon relu.

  Limites déclarées : le grep du contrôle 1 est une coïncidence de chaîne, pas une analyse du DOM
  ni du bundle compilé. Lui échappent un libellé construit par concaténation, un texte écrit en
  expression (`{"Annuler"}`, `cond ? "Oui" : "Non"`) et un texte qui court sur plusieurs lignes
  entre ses balises. Le contrôle 2 lit le
  sujet du commit, jamais son corps : un « fix » noyé dans une phrase plus longue n'est pas visé,
  seul le mot nu l'est. L'oracle T4 lui-même n'est pas joué ici : il est confié à forge-design
  (revue, lot de travaux du 12/09) — cette forge garantit seulement le support qu'il lira.

- **Une porte prouve qu'elle sait dire non — CE N'EST UNE PORTE QUE SI ELLE A ÉTÉ VUE ROUGE AU
  MOINS UNE FOIS, preuve nommée (TF-1040, 14/09/2026, étude d'opportunité « socle de la chaîne »
  20260914a, options O1 puis O2).** Un contrôle qualifié de porte (son échec doit bloquer un
  déploiement ou un merge) déclare, quelque part dans le dépôt qui le porte, la preuve datée
  qu'il a déjà échoué sur une fixture rouge — sinon rien ne distingue « ce contrôle protège »
  de « ce contrôle est vert par construction et ne proteste jamais ». Et un contrôle dont le
  code de sortie est NEUTRALISÉ dans la chaîne (`|| true`, `continue-on-error: true`, `|| exit
  0` accolé à une commande de lint/test/build) n'est déjà plus une porte, quelle que soit sa
  preuve passée : la chaîne ne peut plus l'entendre dire non.

  Mesure qui fait naître la discipline (Produit-11, RT-59, 11/09/2026) : six contrôles déclarés
  « porte » dans une chaîne de produit tiers sont VERTS PAR CONSTRUCTION — aucun n'a jamais été
  vu rouge, aucune fixture ne le permettrait, et rien dans le socle ne l'exigeait ni ne le
  mesurait. La présence d'un contrôle avait été prise pour sa fiabilité.

  Test : `conductor/gates/porte_neutralisee_gate.py` liste, dans les fichiers de chaîne CI
  (`.github/workflows/*.yml`), chaque ligne qui neutralise le code de sortie d'une commande de
  contrôle (lint/test/check/gate/ruff/mypy/pytest) — un total non vide est un FAIL nommant le
  fichier et la ligne.

  ```bash
  uv run python -m conductor.gates.porte_neutralisee_gate .
  # attendu, dépôt sain : « porte-neutralisee gate: PASS »
  # attendu, contrôle neutralisé : exit 1 + « [fichier:ligne] … neutralise le code de sortie
  # d'un contrôle » — chaque occurrence nommée, jamais un total anonyme
  ```

  Limites déclarées : ce gate voit la NEUTRALISATION du code de sortie, jamais l'ABSENCE de
  preuve « vue rouge » elle-même — cette preuve reste une déclaration humaine, datée, à côté du
  contrôle (aucun mécanisme ne peut constater qu'un contrôle EST CAPABLE d'échouer sans le
  faire réellement échouer une fois, ce qui sort du périmètre d'un gate statique). Le motif de
  neutralisation reconnu est une coïncidence de chaîne (mêmes limites que `demo_markers_gate`) :
  une neutralisation construite dynamiquement (variable, script intermédiaire) lui échappe.

- **La parité entre l'environnement de TEST et l'image SERVIE se contrôle, elle ne se suppose
  pas (TF-1042, mesure Produit-11 du 11/09/2026).** Sur un projet conteneurisé, trois faits se
  vérifient ensemble : la version d'interpréteur déclarée par la chaîne CI est celle de l'image
  servie (`FROM python:...` du Dockerfile) ; le manifeste de dépendances de TEST inclut (⊇) le
  manifeste de RUNTIME que le Dockerfile installe ; l'image finale rejoue un import Python des
  modules qu'elle installe. Aucun des trois n'était demandé par le socle avant cette discipline.

  Mesure qui fait naître la discipline : la chaîne testait en Python 3.12 (quatre tâches
  `UsePythonVersion` d'un pipeline Azure DevOps) pendant que l'image servie partait de
  `python:3.11-slim` — une dépendance ou une syntaxe disponible en 3.12 et absente en 3.11
  passait la porte de tests et échouait au démarrage du conteneur, APRÈS la porte, au moment où
  le coût est maximal. Second effet mesuré le même jour, tenu côté `digit-ai-forge-ops` (règle
  O-10 d'`oracle-ops.mjs`, TF-1042) : le manifeste qui composait l'image SERVIE épinglait chaque
  paquet à une VERSION mais aucun à une EMPREINTE de contenu (37 paquets, zéro hash) — une
  version republiée sous le même numéro entrait sans être vue. Les deux disciplines sont
  jumelles : celle-ci tient la parité de CONSTRUCTION, O-10 tient le verrou du manifeste SERVI.

  Test : `conductor/gates/runtime_parity_gate.py`, joué sur le projet cible (contrôle statique,
  aucune exécution, aucun réseau) — quatre sous-contrôles indépendants (le quatrième, pour un
  Worker, depuis TF-1998), chacun SKIP tracé quand son objet est absent plutôt qu'un échec
  fabriqué.

  ```bash
  # Recette DOUBLE SENS — le MÊME projet paritaire (CI et image sur la même version, manifeste
  # de test couvrant le runtime, import rejoué) passe ; sa chaîne CI reposée en 3.12 pendant que
  # l'image reste en 3.11 (le défaut mesuré chez Produit-11) est refusée.
  uv run python -m conductor.gates.runtime_parity_gate "<repo cible>"
  # attendu, projet paritaire : « runtime-parity gate: PASS »
  # attendu, CI 3.12 / image 3.11 : exit 1 + « [interpreteur-disparite] <fichier>:<ligne> :
  # CI déclare Python 3.12, l'image servie part de python:3.11 … » — une ligne par tâche CI
  # déclarante, jamais un total anonyme
  # attendu, projet sans Dockerfile ni configuration Wrangler : PASS, constat « skipped » tracé
  # (SANS_OBJET) — jamais un échec fabriqué faute de matière à juger

  # Le double sens est joué à chaque recette de la forge, sur des fixtures rouges ET vertes :
  uv run python -m pytest tests/test_runtime_parity_gate.py tests/test_runtime_parity_gate_workers.py
  ```

  Limites déclarées : périmètre v0 borné comme `O-10` d'oracle-ops — un seul `Dockerfile` à la
  racine du projet cible (pas de recherche récursive multi-Dockerfile), manifeste runtime au
  format `requirements.txt` (pip) référencé par un `-r <fichier>.txt` littéral dans le
  Dockerfile, image de base `python:...` officielle nommée littéralement (une image dérivée sans
  ce nom, ou une chaîne CI sans version Python déclarée, rend le sous-contrôle 1 SKIP tracé,
  jamais un FAIL par défaut). Les formats de verrou hors `requirements.txt` (poetry.lock,
  uv.lock, pyproject `[project.dependencies]`) sont hors périmètre v0, comme pour O-10. Le
  sous-contrôle 3 lit une coïncidence de chaîne (`RUN ... python -c "import ..."` ou un script
  nommant `smoke`/`import-test`) — un test d'import exécuté par un moyen qui ne nomme aucun de
  ces motifs littéralement lui échappe.

  **Sous-contrôle 4, un Worker Cloudflare (TF-1998, 29/10/2026).** Un Worker n'a pas d'image :
  son runtime est fixé par la `compatibility_date` et les `compatibility_flags` de sa
  configuration Wrangler (`wrangler.json`, `wrangler.jsonc` ou `wrangler.toml`). Le gate compare
  ce qui sert à ce qui teste : la configuration Vitest des Workers (`cloudflareTest()` de
  `@cloudflare/vitest-plugin`, ou l'ancien `@cloudflare/vitest-pool-workers`) et le harnais
  `createTestHarness` de wrangler. Cinq constats, chacun avec sa fixture rouge et son remède joué
  vert dans `tests/test_runtime_parity_gate_workers.py` :

  - `compat-date-absente` : pas de `compatibility_date` à la racine. Wrangler l'exige pour
    déployer (« At a minimum, the `name`, `main` and `compatibility_date` keys are required »).
  - `compat-test-date-implicite` : la configuration de test ne nomme ni `wrangler.configPath` ni
    `compatibilityDate`. Les tests prennent alors « the latest locally available date ».
  - `compat-date-disparite` et `compat-flags-disparite` : la date ou les drapeaux du test
    diffèrent du servi. Les options `miniflare` du test priment sur la configuration Wrangler.
  - `compat-env-disparite` : un environnement `env.<nom>` surcharge la date ou les drapeaux, et
    aucun test ne le sélectionne. Le harnais charge la racine par défaut.

  Sources lues le 29/10/2026 sur developers.cloudflare.com : « Configuration - Wrangler » (mise à
  jour du 29/10/2026), « Vitest integration » et sa page « Configuration » (20/08/2026),
  « Configure the test harness » (27/07/2026), « Compatibility dates » (23/04/2026). Limites :
  configurations à la racine seulement, valeurs littérales seulement (une date posée par une
  variable est tracée, jamais devinée). L'option `environment` de `cloudflareTest` ne vaut pas
  sélection d'environnement, la page ne lui prête que « bindings and variables ». Aucun
  `wrangler` ni Miniflare n'était installé sur le poste de construction : le gate est prouvé sur
  des configurations synthétiques, pas sur un Worker exécuté.

- **Une saisie refusée se dit sous son champ, avec la saisie reprise et la forme attendue
  (TF-2172, 05/11/2026, règle E-19 du plancher d'écriture).** Quand un sprint construit ou
  modifie un formulaire d'application, la consigne de construction exige le motif : le
  composant `corpus/composants/saisie-erreurs.js` et `.css` de forge-design, ou un équivalent
  qui tient les cinq règles que son juge, `oracle-erreurs-formulaire`, vérifie. Le motif vaut
  pour les trois sources de refus, rendues par la même voie : la règle du navigateur (`required`,
  `type`, `pattern`, `min`, `max`, `minlength`), la règle du produit et le refus du serveur.

  - **EF1, champ désigné.** Le champ porte `aria-invalid="true"` et un message neuf, visible, relié
    par `aria-describedby` ou `aria-errormessage`. Un refus affiché ailleurs, en bandeau ou en
    alerte, sans champ désigné, est bloquant.
  - **EF2, message près du champ.** À 120 px au plus du champ et dans la fenêtre, jamais en tête
    de page.
  - **EF3, saisie reprise et forme attendue.** « « monappli » n'est pas un domaine complet.
    Écris-le ainsi : monappli.domaine-du-client.fr. » Un code interne (`CIBLE_INVALIDE`) ne
    s'affiche jamais seul.
  - **EF4, envoi retenu.** Aucune requête d'écriture ni navigation ne part tant qu'un champ est
    invalide.
  - **EF5, vérification à la sortie du champ.** L'erreur apparaît quand la personne quitte le
    champ, et s'efface dès que la valeur est corrigée.

  Le refus du serveur se rend lui aussi sous son champ (`SaisieErreurs.refuser(form, { nom:
  message })` du composant). L'API renvoie donc la cause PAR CHAMP, le nom du champ et une cause
  lisible, comme l'exige la discipline « cause préservée jusqu'à l'écran » : un code seul force le
  client à l'afficher en bandeau. Les messages vivent dans le fichier de ressources de la
  discipline des textes d'application.

  Mesure qui fait naître la discipline : le 05/11/2026, un formulaire de Produit-86 répondait
  « Refusé : CIBLE_INVALIDE » en bandeau en tête de page, sans champ désigné, avec un exemple
  générique et seulement à l'envoi. Les 15 juges de `run-oracles-design` avaient rendu PASS le
  04/11 sur ces écrans : aucun n'envoie une valeur fausse, aucun ne regarde où tombe l'erreur.

  Test : le gate de sprint `conductor/gates/formulaire_erreurs_gate.py` lance
  `oracle-erreurs-formulaire` de forge-design sur l'instance SERVIE, quand l'application porte
  au moins un formulaire. L'oracle saisit une valeur fausse par champ, quitte le champ, tente l'envoi, et
  mesure où le refus se dit. Le gate refuse sur FAIL en nommant la règle et le remède.

  ```bash
  # servir l'application (instance locale ou de qualification), puis donner l'adresse de CHAQUE
  # écran qui porte un formulaire ; <FORGE-DESIGN> est le dépôt digit-ai-forge-design
  uv run --project "<FORGE>" python -m conductor.gates.formulaire_erreurs_gate \
    "<repo cible>" "<FORGE-DESIGN>" "<adresse d'un écran>" ["<autre adresse>" …]
  # attendu, formulaire au composant : « formulaire-erreurs gate: PASS — N champ(s) éprouvé(s) »
  # attendu, refus en bandeau : exit 1 + « [EF1] <écran> : … » et la ligne « remède : … »,
  # une paire de lignes par constat
  # attendu, application sans formulaire, ou formulaire sans instance servie : exit 0 +
  # « formulaire-erreurs gate: SKIP (non jugé) — <motif> », jamais « PASS »
  # instance locale en TLS auto-signé : --accepter-certificat-local ; écran derrière une
  # connexion : --etat-connexion <fichier>
  ```

  La recette joue le double sens sur une vraie instance servie en local : le même formulaire est
  refusé avec son erreur en bandeau, accepté une fois bâti avec le composant.

  ```bash
  uv run python -m pytest tests/test_formulaire_erreurs_gate.py
  ```

  Un SKIP alors que l'application porte un formulaire (aucune adresse fournie) est un point
  ouvert : le sprint ne se clôt pas dessus sans le consigner à son rapport. Le même oracle est
  enrôlé chez forge-design dans `run-oracles-design --instance`.

  Limites déclarées : l'oracle intercepte et refuse toute requête d'écriture, pour ne rien créer
  chez l'instance. Il n'observe donc jamais un refus venu du serveur, et un PASS ne dit rien du
  rendu de ce refus, qui se juge à la main ou par le composant. La valeur fausse vient des
  contraintes natives du champ ou de `data-valeur-fausse` : un champ sans contrainte ni
  déclaration n'est pas éprouvé, et une règle qui n'existe que côté serveur doit être déclarée par
  `data-valeur-fausse` pour être jouée. L'oracle éprouve un champ à la fois, douze champs par
  écran au plus, et ne juge ni la justesse de l'exemple ni le ton du message. Le gate repère un
  formulaire par la balise `<form` dans les gabarits et les composants : un formulaire construit
  sans cette balise lui échappe et rend un SKIP « aucun formulaire ».

- **Un appel d'IA se règle pour le modèle servi, et son arrêt se lit (TF-2774, 22/11/2026).**
  Un connecteur écrit pour un modèle ancien ne se reporte pas tel quel sur un modèle récent : celui-ci
  peut réfléchir par défaut, et la réflexion consomme la même limite de sortie que le texte. Le
  gabarit d'un connecteur d'IA exige, pour chaque traitement (une rédaction, une classification et
  une extraction ne se règlent pas pareil) :

  - **IA2, effort et réflexion réglés.** L'appel pose le paramètre d'effort ou de réflexion que
    l'API du modèle servi offre, et la limite de sortie qui en tient compte. Ces paramètres changent
    d'un modèle à l'autre : on relit la page du fournisseur le jour de l'écriture. Pour l'API
    Messages d'Anthropic, le skill `claude-api` du poste donnait le 03/11/2026 `output_config.effort`
    et `thinking: {type: "adaptive"}` ; la valeur choisie se prouve sur un banc, jamais par défaut.
  - **IA3, arrêt lu.** Chaque réponse est lue par son `stop_reason` (`finish_reason` chez OpenAI,
    `finishReason` chez Gemini), et ce motif d'arrêt est tracé.
  - **IA4, troncature et refus traités comme des échecs.** `max_tokens` et `refusal` ne rendent
    jamais un texte : ils lèvent un échec nommé, tracé et compté, que l'appelant sait montrer. Une
    réponse coupée se confondrait sinon avec une réponse finie, et un texte vide avec un résultat.
  - **IA5, valeur périssable datée et sourcée.** La règle « données volatiles en base » reste la
    règle. Si un identifiant de modèle ou un tarif doit rester en dur (valeur de repli), il porte au-dessus
    de lui sa source et sa date de relevé : `# source : <adresse>, lue le AAAA-MM-JJ`.
  - **IA6, alerte de péremption.** Une fonction compare cette date au jour et trace un
    avertissement au-delà d'un âge fixé (`verifier_peremption`). Une date que rien ne compare ne sert
    à rien.
  - **IA1, un repli se montre.** Quand l'appel d'IA échoue, le connecteur relance l'erreur sous un
    nom, ou la trace ET la compte comme repli. Il ne rend jamais une chaîne vide, ni l'entrée
    reçue, comme si la fonction avait réussi : la statistique compterait un appel au fournisseur
    prévu pour chaque repli, et personne ne le saurait.
  - **IA8, le test de connexion joue le modèle servi.** Le test de connexion d'un fournisseur d'IA
    joue le modèle réglé de CHAQUE traitement, un test par traitement, jamais le dernier modèle du
    catalogue. Sinon la clé et le modèle validés ne sont pas ceux de la production.
  - **IA7, un traitement de rédaction convient d'une sortie de refus.** Quand le modèle juge
    qu'aucune réponse ne convient, il doit pouvoir le dire sous une forme que le produit reconnaît :
    une ligne marquée (`REFUS : <motif>`), lue AVANT tout dépôt, jamais un commentaire en prose.
    Le produit reconnaît toujours la ligne, car un modèle peut refuser sans y avoir été invité ; la
    consigne n'en ouvre l'usage qu'aux cas où personne ne lira la réponse (là où un humain relit,
    un brouillon à corriger vaut mieux qu'un refus muet). Cette consigne se règle au plus juste :
    trop large, elle fait refuser des cas qui ont une réponse.

  Mesure qui fait naître la discipline : le 22/11/2026, chez Produit-12, sans réglage d'effort ni de
  réflexion et avec `max_tokens` à 1 500, 15 rédactions réelles sur 20 s'arrêtaient à la limite et
  12 rendaient un texte vide, sans erreur ; `stop_reason` n'était jamais lu. En effort bas, 20 sur 20
  aboutissaient. Le tarif et la liste des modèles étaient écrits en dur, sans date de source. Le
  même jour (TF-2766, RS-37), 188 brouillons rédigés en production en 14 jours étaient le modèle
  d'entrée tel quel (similarité 0,94 à 1,00) : le connecteur rendait une chaîne vide sur toute
  erreur, sans trace, et le modèle partait, tandis que la statistique comptait 188 appels au
  fournisseur prévu ; le test de connexion jouait le dernier modèle du catalogue, la rédaction un
  autre. Encore le même jour (TF-2775, RS-46), sans sortie de refus convenue, 7 rédactions réelles
  sur 20 au banc déposaient le commentaire du modèle (« Pas de brouillon… ») comme texte rédigé,
  plus 2 textes ouverts sur « Objet : » ; une consigne de refus trop large a fait passer les refus à
  18 sur 20.

  Test : le gate `conductor/gates/appel_ia_gate.py` lit le code Python du produit, hors tests et
  migrations, et refuse en nommant la règle, la ligne et le remède. Il lit aussi un BANC : le
  fichier JSON de ce que le fournisseur ACTIF a rendu sur des entrées réelles ou représentatives
  (`entree`, `sortie`, `traitement`, et si possible `modele_regle`, `modele_servi`, `refus`), plus
  `test_connexion` (le modèle que chaque test de connexion a joué). La recette du produit écrit ce
  fichier ; le gate refuse sur B1 (sortie vide sans refus déclaré), B2 (sortie à 0,94 ou plus de son
  entrée : un repli a pris la place de la fonction), B3 (modèle servi différent du modèle réglé) et
  B4 (test de connexion sur un autre modèle que celui du traitement), B5 (commentaire du modèle
  déposé comme texte rédigé, ou sortie ouverte sur un début interdit par `--debut-interdit "Objet :"`)
  et B6 (taux de refus d'un traitement au-delà de `--taux-refus-max`, par exemple `0.2` ; sans seuil,
  le taux se mesure et se dit « non jugé »). Un banc illisible rend exit 2, jamais un PASS. Le
  taux de refus se mesure sur banc RÉEL avant la mise en production : c'est une dépense que le
  porteur décide, pas un essai que la forge lance seule.

  ```bash
  uv run --project "<FORGE>" python -m conductor.gates.appel_ia_gate "<repo cible>/backend" \
    --banc "<repo cible>/forge/banc-ia.json" --taux-refus-max 0.2
  # attendu, connecteur réglé et arrêt traité : « appel-ia gate: PASS — N connecteur(s) jugé(s) »
  # attendu, connecteur sans réglage : exit 1 + « [IA2] <fichier>:<ligne> : … » et « remède : … »
  # attendu, aucun appel de fournisseur d'IA dans le code : exit 0 + « appel-ia gate: SKIP
  # (non jugé) — … », jamais « PASS »
  ```

  La recette joue le double sens : le connecteur mesuré chez Produit-12 est refusé (IA2 et IA3), sa
  version corrigée passe.

  ```bash
  uv run python -m pytest tests/test_appel_ia_gate.py
  ```

  Limites déclarées : le gate lit la présence d'un réglage, pas sa valeur ni son adéquation à
  chaque traitement ; il lit la présence d'un traitement de la troncature et du refus, pas le fait
  qu'il lève un échec plutôt qu'il ne rende un texte ; il voit le nom ou la forme d'une ligne de
  refus dans le code, pas qu'elle soit lue avant le dépôt (le banc B5 le prouve) ; il reconnaît
  une consigne de rédaction à ses mots (« brouillon », « rédige », « réponse au message ») ; il
  ne juge que le Python (un connecteur
  JavaScript ou TypeScript est signalé « non jugé »). Un connecteur dont le fournisseur s'appelle
  par un client maison non reconnu rend un SKIP. La mesure sur banc réel avant la mise en
  production reste due.

- **Un simulateur rejoue le réel, il ne le nettoie pas (TF-2772, 22/11/2026).** Un fournisseur
  simulé (mail, IA, paiement, stockage) sert aux tests parce que le réel coûte ou n'est pas
  disponible. Il ne vaut que s'il produit les formats que le réel produit : un simulateur plus
  propre que son homologue fait passer des tests sur un format que la production ne verra jamais.
  Chaque simulateur du produit est donc ancré à des échantillons réels anonymisés de son
  homologue, et une recette compare les deux sur les mêmes champs. Dans un dossier
  `echantillons_reels/` (par exemple `backend/tests/echantillons_reels/`), le produit dépose pour
  chaque fournisseur `<fournisseur>.reel.json` (la liste des échantillons réels) et la recette
  écrit `<fournisseur>.simule.json` (ce que le simulateur rend sur les mêmes champs). Le simulateur
  `mail_simule.py` simule le fournisseur `mail`.

  - **S1, un simulateur a ses échantillons réels.** Un module dont le nom porte `simule`,
    `simulated`, `simulateur`, `fake`, `fictif`, `mock` ou `stub` n'existe pas sans
    `<fournisseur>.reel.json` : on relève dans la production les échantillons de chaque variante
    vue, pas un seul cas heureux.
  - **S2, la recette écrit les sorties du simulateur.** Un échantillon réel sans
    `<fournisseur>.simule.json` ne compare rien.
  - **S3, aucun format que le réel ne produit pas.** Le mail simulé écrivait une date ISO, OVH rend
    l'en-tête `Date` en RFC 2822.
  - **S4, chaque variante du réel est produite.** Champ vide, adresse avec nom, fuseau, parenthèse
    de commentaire : une variante que le simulateur ne rend jamais n'est éprouvée par aucun test.
  - **S5, mêmes champs.** Ni champ en moins, ni champ inventé.
  - **S6, autant de domaines que le réel.** Une agence en a deux : un test de la règle d'échange
    interne qui prend un collègue du seul domaine de la boîte laisse la règle sans épreuve.
  - **S7, des échantillons anonymisés.** Les adresses gardent leur forme et leur nombre de domaines
    distincts, sur des domaines réservés (`agence-a.example`, `.invalid`, `.test`) : un échantillon
    n'entre au dépôt qu'ainsi.

  Mesure qui fait naître la discipline : le 22/11/2026, chez Produit-12 (RS-43), le mail simulé
  portait une date ISO quand OVH rend l'en-tête `Date` en RFC 2822 : la statistique des mails reçus
  valait 0 en production, et le test passait. Le test de la règle d'échange interne prenait un
  collègue du domaine de la boîte quand l'agence en a deux : 41 brouillons sur 188 sont partis vers
  des collègues.

  Test : le gate `conductor/gates/simulateur_fidele_gate.py` compare les FORMATS (la valeur change,
  la forme non : date ISO, date RFC 2822, adresse, adresse avec nom, vide, nul…) champ par champ, et
  le nombre de domaines d'adresse. Il refuse en nommant la règle, le champ et le remède.

  ```bash
  uv run --project "<FORGE>" python -m conductor.gates.simulateur_fidele_gate "<repo cible>"
  # une paire isolée : --reel <échantillons réels> --simule <sorties du simulateur>
  uv run --project "<FORGE>" python -m conductor.gates.simulateur_fidele_gate \
    --reel "<échantillons>.reel.json" --simule "<sorties>.simule.json"
  # attendu, simulateur fidèle : « simulateur-fidele gate: PASS — N simulateur(s), M champ(s) »
  # attendu, date ISO contre RFC 2822 : exit 1 + « [S3] … « date » : … » et « remède : … »
  # attendu, aucun simulateur dans le code : exit 0 + « simulateur-fidele gate: SKIP (non jugé) »
  # attendu, échantillons illisibles : exit 2, jamais un PASS
  ```

  La recette joue le double sens : le simulateur à la date ISO et au collègue d'un seul domaine est
  refusé, le même simulateur rendu fidèle passe.

  ```bash
  uv run python -m pytest tests/test_simulateur_fidele_gate.py
  ```

  Limites déclarées : seul le FORMAT se compare, jamais la valeur ; un format absent des
  échantillons reste invisible, donc leur représentativité est une affaire du produit (une variante
  que la production n'a pas encore montrée n'est pas jugée) ; l'anonymisation n'est jugée que sur
  les adresses ; un simulateur dont le nom ne porte aucun des mots ci-dessus n'est pas reconnu et
  rend un SKIP ; la comparaison suppose des sorties en JSON, le produit écrit la conversion.

- **Un job planifié est échu au premier passage d'une base neuve (TF-2860, 25/11/2026).** Un
  traitement planifié qui ne tourne pas ne produit ni erreur ni alerte : rien ne le signale tant
  qu'une sortie attendue ne manque pas. Tout job planifié du produit porte donc un test qui migre
  une base NEUVE, démarre le planificateur et constate le job échu au premier passage ; et un
  paramètre de période se lit sans défaut forcé, ou sa valeur se sème dans la migration qui
  l'introduit. La recette du produit écrit le banc `jobs-planifies.json`
  (`{"base": "neuve-migree", "jobs": [{"job", "periode_minutes", "echu_au_premier_tick"}]}`) :
  la période que le planificateur a LUE sur cette base, jamais celle que l'écran de supervision
  affiche.

  - **J1, un planificateur a son banc.** Un module du produit qui porte un planificateur sans
    `jobs-planifies.json` ne prouve rien : personne n'a constaté un job échu sur une base neuve.
  - **J2, une période strictement positive.** Une période de 0 (ou absente, négative, non
    numérique) ne fait jamais échoir le job ; un banc sans aucun job ne constate rien.
  - **J3, échu au premier passage.** Un job qui attend sa période avant son premier passage n'est
    pas constaté ; un job semé en retard l'est tard.
  - **J4, une base neuve migrée.** Le banc dit `"base": "neuve-migree"` : une base de poste porte
    des réglages que la production n'a pas, et rejoue un mécanisme qui n'existe pas en production.
  - **J5, aucune période lue avec un défaut forcé à 0.** `lire_entier(cle, 0)` transmet « 0 » et
    court-circuite le dictionnaire des défauts. Exemption d'une ligne, quand zéro est voulu
    (« désactivé ») : le commentaire `# job-planifie: défaut zéro voulu`.

  Mesure qui fait naître la discipline : le 23/11/2026, chez Produit-12 (RS-54), la période
  `periode_issues_minutes` vivait dans le dictionnaire `DEFAUTS` sans qu'aucune migration la sème
  (les 4 périodes plus anciennes l'étaient par `0001_init.sql`). `Job.periode_minutes` appelait
  `lire_entier(cle, 0)` : période 0, job jamais échu, du 22/11 16:26 UTC au 23/11 19:22 UTC en
  production, sans erreur. L'écran de supervision fusionnait `DEFAUTS` et affichait 1 440 ; la
  suite de tests ne jouait jamais le planificateur sur une base neuve migrée.

  Test : le gate `conductor/gates/job_planifie_gate.py` lit le code Python du produit, hors tests
  et migrations (J5, la ligne et le remède nommés), et le banc (J1 à J4).

  ```bash
  uv run --project "<FORGE>" python -m conductor.gates.job_planifie_gate "<repo cible>/backend" \
    [--banc "<repo cible>/forge/jobs-planifies.json"]
  # attendu, jobs échus sur base neuve : « job-planifie gate: PASS — N job(s) échu(s) … »
  # attendu, période lue avec un défaut forcé : exit 1 + « [J5] <fichier>:<ligne> : … » et « remède : … »
  # attendu, aucun planificateur dans le code : exit 0 + « job-planifie gate: SKIP (non jugé) — … »
  # attendu, banc illisible : exit 2, jamais un PASS
  ```

  La recette joue le double sens : le planificateur mesuré chez Produit-12 est refusé (J5), puis le
  même passe une fois la lecture corrigée et le banc écrit.

  ```bash
  uv run python -m pytest tests/test_job_planifie_gate.py
  ```

  Limites déclarées : le gate lit la forme d'un défaut forcé (un nom de période et un appel de
  lecture dont le défaut est 0), pas toutes ses formes ; il ne sait pas qu'un job du code manque au
  banc (les noms de jobs sont ceux du produit) ; la base du banc est NEUVE parce que le banc le
  dit : la recette l'écrit, le gate ne la rejoue pas ; qu'une valeur soit SEMÉE dans la migration
  qui introduit le paramètre n'est pas lu dans les fichiers de migration, seul le banc joué sur une
  base neuve le montre ; un planificateur dont aucun mot n'est reconnu (`planificateur`,
  `scheduler`, `apscheduler`, `crontab`, `tick`…) rend un SKIP.

- **La version servie se lit à une seule source (TF-2863, 25/11/2026).** La version qu'un produit
  Python annonce (route de santé, pied de page, en-tête) se lit à UNE source :
  `importlib.metadata.version("<paquet>")`, que `pyproject.toml` alimente. Une constante `VERSION`
  recopiée dans le code est une seconde source, et elle diverge au premier changement de version
  sans qu'aucun test le voie. Faute de lire la version du paquet, la constante est livrée avec un
  test de parité qui la compare à `pyproject.toml` ou à `importlib.metadata`. Le gabarit amont que
  le scaffold copie (`full-stack-fastapi-template`) n'est pas modifié par cette forge, et
  `targets/fastapi-saas` ne porte aucune brique : la règle vit ici et dans le gate, pas dans un
  fichier de gabarit.

  - **V1, aucune constante qui diffère du paquet.** `VERSION`, `__version__` ou `APP_VERSION` vaut
    autre chose que la version de `pyproject.toml` : le produit annonce une version que son paquet
    n'a pas.
  - **V2, une constante égale sans test de parité.** Elle vaut la version du paquet aujourd'hui et
    divergera au prochain changement : retirer la constante, ou livrer le test qui la compare.

  Mesure qui fait naître la discipline : le 23/11/2026, chez Produit-12 (RS-57), `pyproject.toml` et
  la constante `VERSION` de `app/__init__.py` portaient la version, et aucun test ne les comparait.
  L'image 0.9.2, construite depuis `2eedc6b`, répondait « 0.9.1 » sur `/sante` : vu au contrôle M-2
  du staging seulement, après un audit complet et 1 475 tests verts.

  Test : le gate `conductor/gates/version_unique_gate.py` lit `pyproject.toml` et les constantes de
  version du code Python hors tests, et cherche le test de parité dans les tests.

  ```bash
  uv run --project "<FORGE>" python -m conductor.gates.version_unique_gate "<repo cible>/backend"
  # attendu, une seule source : « version-unique gate: PASS — N produit(s), une seule source de version »
  # attendu, constante 0.9.1 et paquet 0.9.2 : exit 1 + « [V1] <fichier>:<ligne> : … » et « remède : … »
  # attendu, aucune version lue par le code : exit 0 + « version-unique gate: SKIP (non jugé) — … »
  ```

  La recette joue le double sens : le produit mesuré (constante à 0.9.1, paquet à 0.9.2) est refusé,
  le même passe une fois la version lue par `importlib.metadata`.

  ```bash
  uv run python -m pytest tests/test_version_unique_gate.py
  ```

  Limites déclarées : le gate ne lit que `pyproject.toml` et les constantes Python (un
  `package.json`, un `Dockerfile` ou une étiquette d'image porteurs d'une version ne sont pas
  jugés) ; un test de parité se reconnaît à ses mots (la constante, et `pyproject` ou
  `importlib.metadata`), pas à son effet ; il ne vérifie pas que le paquet lu par
  `importlib.metadata` est le bon ; un code qui ne lit aucune version rend un SKIP.

- **Une pile se lance plusieurs fois sur un poste, et une mesure se joue depuis un commit
  (TF-3003, TF-3010, TF-3000, 05/12/2026).** Plusieurs agents d'une même vague, ou plusieurs
  sessions du même produit, lancent la pile Docker du produit en même temps sur le même poste.
  Ses ports hôte, son nom de projet et les noms de ses images, conteneurs, volumes et réseaux se
  règlent donc par l'environnement : une valeur écrite en dur est une ressource que deux piles se
  disputent. Une série de tests ne se mesure pas non plus dans un dossier que d'autres sessions
  modifient.

  **Convention de pile.** Une variable `PILE` porte le suffixe de la session ou de la copie de
  travail (le commit court mesuré, ou le nom de la copie). Le nom du projet Compose
  est `<produit>-<PILE>`, chaque port hôte vient d'une variable `PORT_<SERVICE>` dont la valeur par
  défaut reste celle d'aujourd'hui, et toute image construite par le produit porte `PILE` en
  étiquette. Gabarit, que le produit recopie dans son `docker-compose.yml` :

  ```yaml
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
  ```

  et, dans le `Makefile` qui lance la série :

  ```make
  export PILE ?= local
  export COMPOSE_PROJECT_NAME ?= produit-$(PILE)
  test:
  	docker compose up -d --wait
  	pytest
  ```

  Le `export` compte : sans lui, GNU Make ne transmet pas `COMPOSE_PROJECT_NAME` à la commande
  qu'il lance (mesuré le 05/12/2026 avec GNU Make 4.4.1 : la commande lit une valeur vide,
  alors que `export` lui donne `produit-m-abc12` pour `PILE=m-abc12`).

  Le gabarit amont que le scaffold copie (`full-stack-fastapi-template`) n'est pas modifié par cette
  forge, et `targets/fastapi-saas` ne porte aucune brique : la règle vit ici et dans le gate, comme
  pour la discipline précédente. Un volume ou un conteneur sans `name:` ni `container_name:` prend
  le nom du projet, et une image construite sans `image:` prend aussi le nom du projet : c'est le
  comportement documenté de Compose, non rejoué ici.

  - **I1, un port hôte réglable.** Une entrée `ports:` qui publie un port hôte écrit en dur
    (`"8000:8000"`, `published: 8080`) interdit à une seconde pile du poste de démarrer. Sont
    admis : `"${PORT_API:-8000}:8000"`, le port du conteneur seul (`"8000"`, le poste choisit) et
    une plage.
  - **I2, aucun `container_name` en dur.** Un nom de conteneur fixe empêche un second lancement ;
    le retirer, ou le suffixer par `PILE`.
  - **I3, un nom de projet lu de l'environnement.** `docker compose -p produit` ou
    `COMPOSE_PROJECT_NAME := produit` dans un Makefile ou un script fait lancer la même pile à
    deux copies de travail. `COMPOSE_PROJECT_NAME ?= …` et toute valeur interpolée passent.
  - **I4, une image construite ne porte pas un nom fixe.** Un service avec `build:` et
    `image: produit-api` reconstruit la même étiquette depuis chaque copie : la dernière
    reconstruction remplace l'image que les autres sessions utilisent.
  - **I5, un volume ou un réseau sans `name:` en dur.** Hors `external`, deux piles écriraient dans
    la même ressource.

  Exemption d'une ligne, quand le partage est voulu (une pile de production, un volume externe) :
  le commentaire `# pile-isolee: fixe voulu`, sur la ligne ou sur la ligne qui la précède.

  **Trois règles de méthode, que nul gate ne juge** : un gate lit des fichiers, pas la manière
  dont une session lance sa série. Elles se tiennent à la lecture et à la revue.

  - **Une vague se découpe par groupe de fichiers indépendants, un agent et une pile par
    groupe.** Les agents d'un même groupe se suivent ; ceux de groupes distincts tournent en
    parallèle, chacun avec son `PILE` et ses ports. Une vague à un seul agent parce que la pile
    est fixe est le défaut que I1 à I5 retirent.
  - **Une mesure de durée ou de verdict se joue depuis un commit, jamais depuis un dossier que
    d'autres modifient.** La copie est extraite par `git archive` : elle ne porte ni le travail
    non commité d'une autre session, ni ses fichiers neufs. Un fichier d'environnement ignoré par
    git n'y entre pas non plus ; le produit en fournit un à la copie par sa propre voie, jamais par
    une copie de dossier.
  - **Deux séries, la rapide pendant l'écriture et la complète en fin de vague.** La rapide joue
    les seuls tests du groupe de fichiers touché, sans reconstruire la pile ; la complète se joue
    une fois, depuis le commit de fin de vague, par le bloc ci-dessous. Une série complète jouée à
    chaque passe de chaque agent est le coût que le retour mesure.

  ```bash
  COMMIT=$(git rev-parse --short HEAD)       # le commit à mesurer
  SERIE="${TMPDIR:-/tmp}/serie-$COMMIT"      # un dossier propre à cette mesure
  mkdir -p "$SERIE" && git archive "$COMMIT" | tar -x -C "$SERIE"
  cd "$SERIE" && PILE="m-$COMMIT" make test  # le Makefile lit PILE, donc nomme la pile
  ```

  Mesures qui font naître la discipline, au retour de Produit-82 du 01/12/2026, rapportées par le
  produit et non rejouées ici. RT-107 (TF-3003) : les ports et le nom de projet de
  `docker-compose.yml` étaient fixes ; les deux vagues du 01/12 ont tourné avec un seul agent
  chacune (3 h 37, puis plus de 4 h), soit plus de 7 h d'agents en série sur la journée. RT-114
  (TF-3010) : pendant une mesure de durée des tests, une autre session du produit a modifié des
  tests sans commit et reconstruit une image au nom commun à toutes les sessions ; la mesure dans le
  dossier partagé a échoué pour cette seule raison, 27,1 minutes de série perdues et un essai entier
  rejoué dans une copie `git archive`. RT-104 (TF-3000) : `make test` durait 46 minutes, la pile
  reconstruite, 200 tests l'un après l'autre (600 s), puis 4 parcours navigateur en série, et la
  série était jouée 2 fois par vague.

  Test : le gate `conductor/gates/pile_isolee_gate.py` lit les fichiers compose du produit
  (`docker-compose*.yml|yaml`, `compose*.yml|yaml`) et ses scripts de lancement (Makefile, `*.mk`,
  `*.sh`, `*.ps1`, `justfile`).

  ```bash
  uv run --project "<FORGE>" python -m conductor.gates.pile_isolee_gate "<repo cible>"
  # attendu, pile réglable : « pile-isolee gate: PASS — N fichier(s) compose, ports, noms et ressources réglables »
  # attendu, port 8000:8000 en dur : exit 1 + « [I1] <fichier>:<ligne> : … » et « remède : … »
  # attendu, aucun fichier compose : exit 0 + « pile-isolee gate: SKIP (non jugé) — … »
  # attendu, tous les fichiers compose illisibles : exit 0 + SKIP qui dit « illisible(s) », jamais un PASS

  # La recette joue le double sens : le produit mesuré (ports, nom de projet, image, conteneur et
  # volume en dur) est refusé par les cinq règles, puis le même passe une fois les valeurs réglables.
  # Elle juge aussi le gabarit ci-dessus, et rejoue la mesure depuis un commit : la copie `git archive`
  # n'emporte ni la modification non commitée d'un test, ni un fichier non suivi.
  uv run python -m pytest tests/test_pile_isolee_gate.py
  ```

  Limites déclarées : le gate lit la FORME des fichiers, pas l'environnement de l'appel : une pile
  réglable que deux sessions lancent avec le même `PILE` entre en collision, et le gate ne le voit
  pas ; un nom de projet posé dans un fichier d'environnement (`.env*`, jamais lus) ou dans la ligne
  de commande d'une chaîne CI n'est pas jugé ; un `name:` de premier niveau écrit en dur dans le
  fichier compose n'est pas jugé non plus, parce que sa priorité sur `COMPOSE_PROJECT_NAME` n'a pas
  été mesurée ici (`docker compose config` sans `--quiet` est refusé par le hook des fichiers
  d'environnement) ; un port fixé par `network_mode: host` ou par l'image
  elle-même, un fichier compose généré ou inclus par `include:` ne sont pas jugés ; un script qui
  lance Docker sans le mot `compose` sur la ligne n'est pas lu ; les trois règles de méthode ne
  portent aucun contrôle. Un produit sans fichier compose rend un SKIP.

## Quand lire les détails
- **Phases A→E, classification de pièces jointes, sections pilote** → [conductor-run-playbook](conductor-run-playbook.md).
- **Sous-mode autonome (2 gates, merge A/B/C, notifications, reprise)** → [unattended-run-playbook](superpowers/unattended-run-playbook.md).
- **Pilotes manuels des effets réels** → [docs/pilots/](pilots/).
