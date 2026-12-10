# CodeMode Gateway

Passerelle MCP en lecture seule fondée sur FastMCP 4.2.6. Le portail gère les
connexions personnelles, le catalogue et les rôles. Le portail Vue et son API
`/api/v1` partagent une origine. Le service MCP fournit `search`, `get_schema`
et `execute` sur une adresse distincte. Les résultats intermédiaires d’un bloc
restent dans Monty.

## Démonstration Docker

```sh
docker compose up --build --wait
```

Ouvrir [le portail](http://localhost:8080) et se connecter avec `alice` /
`demo-alice`. Les comptes `bob` / `demo-bob` et `admin` / `demo-admin`
permettent de vérifier l’isolation et l’administration. Ces comptes et les secrets
du dossier `config/demo` sont des fixtures locales.

1. Dans **My connections**, saisir `demo-jira-alice` et `demo-github-alice`
   dans les fiches correspondantes. Pour Bob, utiliser le suffixe `-bob`.
   Cliquer sur **Enable** pour chaque MCP à utiliser. Cette étape s’applique
   aussi à Bitbucket avec son jeton partagé, à l’inventaire HTTP sans
   authentification et à l’inventaire sécurisé avec certificat client.
   Le bouton de gestion du jeton ouvre une fenêtre de saisie dédiée.
2. Ouvrir **Explore tools** sur chaque MCP à utiliser. Le filtre **Tool status**
   affiche les outils disponibles par défaut. Choisir **Excluded** pour voir les
   outils exclus, ou **All tools** pour comparer les deux sections. Activer
   **Demo tool filters** pour essayer sans identifiants. Le filtre du catalogue
   autorise `get_asset` et exclut `get_ticket` et `list_asset_kinds`.
3. Dans **My MCP tokens**, générer un jeton. Il est affiché une fois et expire au
   bout de 365 jours. Charger la valeur dans la variable `CODEMODE_MCP_TOKEN`
   du processus OpenCode et copier la configuration V1 ou V2 affichée dans le
   portail. L’adresse MCP est `http://localhost:8081/mcp`.
4. Vérifier la connexion avec `opencode mcp list`. Demander à l’agent le résumé
   du ticket `DEMO-1` et le propriétaire du dépôt `demo`. Avec les connexions
   Jira et GitHub actives, le bloc suivant renvoie les données du compte.

Chaque MCP est désactivé par défaut pour le compte. Son activation rend
**Explore tools** accessible et permet de consulter les descriptions et
schémas annoncés. Tous les outils marqués **Available** deviennent alors
utilisables sans activation supplémentaire. Les outils marqués **Excluded**
sont consultables via le filtre à titre informatif et restent non exécutables.
Le compteur indique le nombre de comptes dont la connexion est activée.

Dans **My connections**, la recherche couvre le nom, la description, les tags
et le type des MCP. Elle se combine avec les filtres par tag, authentification
et état de connexion. Dans **MCP Catalog**, l’assistant **Add MCP** accompagne
la saisie de l’URL, le choix de l’icône, l’authentification et la sélection
des outils. Pour essayer une
URL hors des suggestions dans la démo, saisir `http://inventory-custom:8080/mcp`
et ajouter le sélecteur `get_asset`. **User connections** ouvre une
fenêtre avec l’état des connexions individuelles. Dans **Users**, les
administrateurs consultent les statistiques individuelles, gèrent les rôles
et suppriment les comptes.

Dans **Administration → Service accounts**, un administrateur crée des
comptes indépendants de l’annuaire OIDC. Copier le mot de passe affiché à
la création et le conserver dans un coffre de secrets. Depuis l’écran de
connexion, saisir le login et le mot de passe dans le formulaire dédié.
Le compte possède ses propres connexions, outils, jetons MCP et statistiques.

Dans **My connections**, **Add private MCP** permet d’ajouter un serveur pour
son propre compte. Pour l’essayer, saisir `http://inventory-custom:8080/mcp`,
choisir **No authentication** et ajouter `get_asset` aux outils autorisés.
Après l’enregistrement, activer le MCP puis vérifier l’outil dans **Explore tools**.
Le MCP et son outil sont visibles uniquement par le compte qui les a ajoutés.

```python
ticket = await call_tool("jira___get_ticket", {"ticket_id": "DEMO-1"})
repository = await call_tool("github___get_repository", {"repository": "demo"})
return {"summary": ticket["summary"], "owner": repository["owner"]}
```

Pour tester le profil de repli, appliquer `CODEMODE_PROFILE=search-only` à
Compose. Ce profil utilise la transformation de recherche BM25 de FastMCP.

## Points d’entrée et identités

| Composant | Adresse de démo | Identité |
| --- | --- | --- |
| Portail `codemode-portal` | `http://localhost:8080` | OIDC via Keycloak ou formulaire de compte de service |
| Passerelle `codemode-mcp --mode bearer` | `http://localhost:8081/mcp` | `Authorization: Bearer …` |
| Passerelle `codemode-mcp --mode trusted-header` | `https://mcp-trusted:8443/mcp`, réseau Docker privé | Certificat client de la source et `X-CodeMode-Subject` |

Le backend `demo-source` illustre le dernier flux. Il authentifie le compte de
démo, reconstruit le header et contacte le port privé en mTLS. Le portail et les
deux modes MCP ont des processus indépendants. PostgreSQL reste sur les réseaux
privés. Les secrets récupérables sont chiffrés avec Fernet. Les jetons MCP et
les identifiants de session sont stockés sous forme d’empreintes.

Une désactivation masque les outils concernés et bloque les nouveaux appels.
Supprimer un MCP efface ses connexions et les jetons amont enregistrés.
Supprimer un compte efface ses
sessions, ses jetons MCP et ses connexions personnelles. Si la personne peut
encore se connecter via l’IdP, sa prochaine connexion crée un nouveau
compte **User**.

## Authentifier un MCP amont

Dans **Add MCP**, choisir la configuration du déploiement, un jeton Bearer,
OAuth **Client credentials**, ou **Mutual TLS**. Pour une authentification
gérée depuis le portail, **Shared by the organization** permet à
l’administrateur de fournir les identifiants. Avec **Configured by each user**,
chaque utilisateur les fournit dans **My connections** puis active le MCP.
Le choix de la portée de l’authentification et l’activation individuelle du
MCP sont deux opérations distinctes.

Le YAML définit les destinations et les justificatifs des profils autorisés.
Il approuve aussi les origines des MCP et serveurs OAuth configurés dans le
portail. **MCP endpoint** accepte les URL `http://` et `https://` approuvées.
[Configurer un MCP amont](docs/deployment.md#ajouter-un-mcp-amont)
Pour une clé API saisie par chaque utilisateur, ajouter ce bloc au profil.

```yaml
auth:
  header: X-API-Key
  value: "{token}"
```

Pour un Bearer, utiliser `header: Authorization` et
`value: "Bearer {token}"`. Les jetons personnels sont chiffrés avec Fernet
dans PostgreSQL. Avec `auth.token_file`, le YAML référence un jeton commun
monté côté serveur. Chaque utilisateur active le MCP ; tous ses outils
autorisés deviennent alors disponibles. Omettre `auth` pour utiliser un MCP
qui ne demande aucun jeton.

Pour le mTLS sortant, ajouter un bloc `tls` à l’entrée HTTPS du MCP avec les
chemins du certificat et de la clé client. Il peut être utilisé seul ou avec
un jeton configuré. L’exploitation fournit les fichiers par un montage
en lecture seule. La fiche de connexion affiche **No user authentication**
et l’administration identifie le certificat client géré.
[Configuration mTLS](docs/deployment.md#mtls-vers-un-mcp-amont)

## Choisir les outils MCP exposés

Les clients CodeMode utilisent le nom public `namespace___outil`, par exemple
`jira___get_ticket`. La passerelle appelle le serveur MCP avec son nom d’origine
`get_ticket`. Les sélecteurs `allowed_tools` utilisent aussi les noms d’origine,
sous forme de noms exacts, de groupes de noms ou d’expressions régulières.

```yaml
allowed_tools:
  - name: get_ticket
  - names: [list_projects, get_project]
  - regex: 'list_[a-z_]+'
```

La passerelle expose automatiquement les outils annoncés en lecture seule par
le MCP amont, dont les schémas sont valides et qui correspondent aux
sélecteurs. **Explore tools** affiche aussi, dans une section dédiée, les
outils exclus qui restent non exécutables. [Guide des sélecteurs](docs/deployment.md#choisir-les-outils-exposés)

## Vérification et déploiement

```sh
uv sync --locked --all-groups
make check
make web-check
make test-postgres
make benchmark
make docker-smoke
make audit sbom
npm --prefix frontend audit --omit=dev
```

Pour la recette navigateur, démarrer la démo Docker, installer Chromium
pour Playwright et lancer `make web-test`.

```sh
npm --prefix frontend exec -- playwright install chromium
CODEMODE_E2E_URL=http://localhost:8080 make web-test
```

`make docker-smoke` démarre la démo, teste la connexion Keycloak, le parcours
avec deux utilisateurs, la gestion des rôles et du catalogue, les contrôles
mTLS et les images sous deux UID.
`make check` vérifie le formatage, Ruff, le typage et la présence d’une
docstring sur chaque fonction Python maintenue, privée comme publique.
`make test` exécute la suite disponible sans services et impose 80 % de
couverture des lignes. `make test-postgres` lance la suite complète avec
PostgreSQL et Redis éphémères, impose 90 % sur les lignes et les branches au
global, ainsi qu’au moins 80 % de lignes dans chaque module applicatif Python
manuscrit. Les migrations, benchmarks et scripts d’exploitation restent hors
de cette métrique runtime ; ils sont néanmoins soumis aux docstrings, à Ruff,
au typage et à leurs validations dédiées. `make web-check`
compile le portail, vérifie ses types et impose 80 % par fichier sur les
lignes, branches, fonctions et instructions du code applicatif frontend
manuscrit. Le benchmark `cl100k_base` compare le coût en tokens d’un
catalogue fixe de 100 outils, avec vérification des résultats. Son premier
démarrage télécharge le tokenizer.

Voir le [guide de déploiement et d’exploitation](docs/deployment.md) pour les
configurations SaaS, les rôles PostgreSQL et la frontière réseau OpenShift.
