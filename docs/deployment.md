# Configuration et exploitation

## Séparer les services sur OpenShift

Construire les cibles `portal`, `mcp` et `worker` du Dockerfile. Déployer trois
Deployments avec des service accounts distincts et les deux Services d’entrée
du portail et de la passerelle.
L’image du portail sert les fichiers Vue compilés et l’API `/api/v1`
sur la même origine. Le client OIDC reste côté serveur.

| Service | Ports du Service | Route |
| --- | --- | --- |
| `codemode-portal` | `http` vers 8080 | Hôte du portail, TLS à l’entrée |
| `codemode-mcp` | `bearer` vers 8080, `trusted` vers 8443 si activé | Hôte MCP, `spec.port.targetPort: bearer` |

Le port `trusted` est opt-in. Chaque processus MCP écoute sur son port avec un
worker. Le conteneur privé porte le certificat serveur, sa clé privée et la CA
réservée au client de confiance. Uvicorn termine mTLS. Le port privé reste sur
le ClusterIP. Le certificat serveur doit couvrir le DNS utilisé par la source.
Configurer celle-ci pour vérifier ce nom. Émettre le certificat client avec
l’usage `clientAuth`, sous la CA de cette intégration. Lors d’une rotation de
CA, déployer les deux autorités pendant la transition, remplacer le certificat
client, puis retirer l’ancienne autorité.

Définir un refus par défaut et autoriser explicitement le routeur sur le port
Bearer et sur le portail, puis la source sur le seul port privé. Exemple de
règle privée à ajouter aux politiques du déploiement MCP. Adapter les labels
aux objets effectivement gérés par l’équipe plateforme.

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: codemode-mcp-trusted
spec:
  podSelector:
    matchLabels: {app: codemode-mcp}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: trusted-source}
          podSelector:
            matchLabels: {app: approved-backend}
      ports:
        - {protocol: TCP, port: 8443}
```

Vérifier toutes les politiques qui sélectionnent ces pods, car leurs règles
s’additionnent. Réserver les labels et secrets de la source à ses opérateurs.
Tester la frontière depuis un pod du portail, le routeur et un pod non
autorisé sur le cluster cible. Les contrôles Docker sont des tests locaux.
[NetworkPolicy Kubernetes](https://kubernetes.io/docs/concepts/services-networking/network-policies/)

Mettre le portail en egress vers PostgreSQL, l’IdP et
les MCP amont approuvés pour tester les connexions et consulter leurs outils.
Réserver à MCP les flux vers les amonts approuvés, PostgreSQL, DNS et le
collecteur OTLP éventuel. Pour les destinations SaaS à IP variables, faire
appliquer l’autorisation des hôtes par le contrôle egress de la plateforme.
Autoriser les services privés nécessaires par des règles explicites et
vérifier que le DNS approuvé ne permet pas de joindre d’autres destinations.
Utiliser la SCC restrictive, le UID alloué au namespace, `readOnlyRootFilesystem`,
`allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]` et seccomp
`RuntimeDefault`. Désactiver le montage du token de service account si
inutilisé. Monter un `emptyDir` mémoire de 128 MiB sur `/tmp`. Prévoir 70 s
pour l’arrêt et de la mémoire pour les exécutions Monty concurrentes.

Les ports Web et Bearer exposent `/health/live` et `/health/ready`.
Le port privé impose mTLS jusqu’aux requêtes HTTP de santé. Pour sa sonde
de vivacité, utiliser TCP ou une commande locale, sans distribuer de
certificat client supplémentaire. Restreindre `/metrics` au collecteur.

## Paramètres et stockage

- **Communs.** Monter `CODEMODE_DATABASE_URL_FILE` avec le rôle du service,
  `CODEMODE_FERNET_KEYRING_FILE` avec l’objet JSON ordonné des clés, et
  `CODEMODE_MANIFEST` avec les profils approuvés, dont les mêmes identifiants
  et paramètres de transport pour le portail et les passerelles.
- **Portail.** Fixer `PORTAL_PUBLIC_URL`, `PORTAL_MCP_URL`, `OIDC_ISSUER`,
  `OIDC_CLIENT_ID` et `OIDC_CLIENT_SECRET_FILE`. Enregistrer le callback
  exact `/auth/callback` chez l’IdP. Les endpoints OIDC d’arrière-plan peuvent être
  configurés explicitement. Définir `PORTAL_FRONTEND_DIR` sur le répertoire
  des fichiers statiques lorsque
  le portail tourne en dehors de son image.
- **MCP.** Définir `CODEMODE_ALLOWED_HOSTS` et, pour les clients navigateur
  autorisés, `CODEMODE_ALLOWED_ORIGINS`. En mode privé configurer
  `CODEMODE_TRUSTED_SOURCE`, `CODEMODE_MCP_TLS_CERT_FILE`,
  `CODEMODE_MCP_TLS_KEY_FILE` et `CODEMODE_MCP_CLIENT_CA_FILE`. Provisionner
  les correspondances entre la source privée et les comptes dans PostgreSQL
  lors de l’installation de cette intégration. Déployer sans les options
  de démonstration.
- **PostgreSQL.** Créer les rôles `codemode_owner`, `codemode_portal`,
  `codemode_mcp` et `codemode_worker`. Le premier possède la base applicative ou le schéma
  d’installation. Lancer `alembic -c /app/alembic.ini upgrade head` dans un
  job avec le fichier d’URL du rôle propriétaire. Les migrations installent
  les privilèges SQL des rôles de runtime. Prévoir des connexions PostgreSQL
  TLS avec vérification du serveur en production.

Le rôle MCP peut lire les identités, les états de connexion, le catalogue
publié et les justificatifs, puis enregistrer des événements d’audit. Le rôle
du portail gère le catalogue, les comptes, les connexions et les jetons
personnels.
Les deux services utilisent le même trousseau Fernet.
Les clés, le secret client OIDC et les certificats privés restent en dehors
de PostgreSQL.

### Initialisation et premier administrateur

Utiliser une base PostgreSQL neuve et provisionner `codemode_worker` avant
d’initialiser le schéma. En Compose, le job `usage-db-bootstrap` provisionne
le rôle avec les identifiants de démo. Lancer les commandes suivantes depuis
l’image MCP, avec l’URL de connexion du rôle propriétaire et le manifeste
monté.

```sh
alembic -c /app/alembic.ini upgrade head
python -m code_mode_gateway.catalog.bootstrap
```

Le job importe les connecteurs initiaux du manifeste. Les imports et les
identifiants publiés sont mémorisés dans PostgreSQL. Un identifiant
supprimé reste réservé pour empêcher le réimport du MCP et la réutilisation
d’un ancien accès. Son namespace peut être repris pour un nouvel identifiant.
Les services démarrent après l’import. En Compose, les jobs `migrate` et
`catalog-import` réalisent ces étapes.

```sh
docker compose up --build --wait
```

Sur une installation neuve, la première connexion crée un compte **User**.
Promouvoir explicitement le compte identifié par son `iss` et son `sub`
depuis un job d’exploitation doté du rôle propriétaire.

```sh
python -m code_mode_gateway.portal.bootstrap_admin --issuer "$OIDC_ISSUER" --subject "$ADMIN_OIDC_SUB"
```

Les promotions suivantes et les suppressions passent par **Users**.
La suppression efface les sessions Web, les jetons MCP, les connexions
personnelles du compte. Le dernier administrateur actif est protégé. Une
personne toujours autorisée chez l’IdP peut se
reconnecter et obtenir un nouveau compte **User**. Keycloak fournit
l’identité OIDC de la démo et le job de peuplement prépare son premier
administrateur.

### Comptes de service

Dans le portail Vue (`PORTAL_FRONTEND_DIR`), les administrateurs OIDC gèrent
les comptes de service dans **Service accounts**. Le login est définitif.
Le portail génère le mot de passe à la création et à chaque rotation,
l’affiche une seule fois et stocke uniquement son hash Argon2id. Conserver
le mot de passe dans un coffre de secrets. Le rôle PostgreSQL du portail
est le seul rôle d’exécution qui peut lire les hashes.

Le compte se connecte au portail avec son login et son mot de passe et reste
sans droits d’administration. Les actions effectuées dans cette session
sont attribuées au compte de service. Les jetons MCP du compte s’utilisent
comme les autres jetons Bearer.

La rotation s’applique aux nouvelles connexions Web. Les sessions Web et
les jetons MCP déjà émis restent valides. En cas de compromission, suspendre
le compte pour fermer toutes ses sessions et révoquer ses jetons, puis
changer le mot de passe avant de le réactiver et de créer de nouveaux jetons.
Le formulaire local ne limite pas le nombre de tentatives de connexion.

### Mesure d’usage et worker

Construire la cible `worker` du Dockerfile et démarrer `codemode-worker`
dans un Deployment indépendant. Monter `CODEMODE_DATABASE_URL_FILE` avec
le rôle `codemode_worker` et `CODEMODE_USAGE_REDIS_URL_FILE` avec son URL Redis.
Monter dans chaque passerelle sa propre URL Redis de publication. Les fichiers
d’URL peuvent utiliser `rediss://` avec validation TLS. Le worker accède
uniquement à Redis, PostgreSQL et DNS. Lui appliquer la SCC restrictive et
les mêmes contraintes de système de fichiers que le portail. Garder son
endpoint Prometheus sur le port interne 9090 et limiter l’accès au collecteur.

Utiliser une instance Redis dédiée et persistante avec `noeviction`. Restreindre
les deux comptes Redis à la famille de clés `codemode:usage:{usage}:*` et aux
commandes de leurs rôles, comme dans la configuration ACL de Compose. La
passerelle configurée renvoie `502` si Redis refuse la mesure, y compris pendant
une exécution Monty. La sonde de disponibilité du MCP reste accessible. Le
portail lit PostgreSQL avec son rôle habituel et affiche la date du dernier
signal du worker.

Le worker traite les événements par lots de 1 000 au plus ou dans les 60 secondes
suivant le premier événement du lot. Le curseur et les totaux sont validés dans
la même transaction, puis les événements traités sont supprimés de Redis.
Les agrégats expirent après 90 jours et les messages
de plus de 7 jours sont écartés. Surveiller le retard, les expirations,
`codemode_usage_worker_ready` et les changements de génération après une perte
ou une restauration Redis. En Compose, le volume `usage-redis-data` conserve
le flux AOF. Un crash Redis peut perdre les dernières écritures avec la
synchronisation de démo `everysec`. [Persistance Redis](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/)

### Rotation des clés Fernet

Pour la rotation, distribuer la nouvelle clé en deuxième position, puis la
passer en première position après mise à jour des deux services. Effectuer un
rechiffrement contrôlé des lignes au repos avec le rôle propriétaire.

```sh
python -m code_mode_gateway.persistence.rekey --batch-size 100
```

Le job utilise les mêmes fichiers d’URL et de trousseau que les services,
avec un verrou PostgreSQL dédié et des transactions bornées. Vérifier une
restauration avant de retirer une ancienne clé. En cas de restauration depuis une sauvegarde,
réappliquer les révocations et les suppressions intervenues après sa
création avant de rouvrir le trafic.

## Ajouter un MCP amont

Depuis **MCP Catalog**, saisir l’URL complète du serveur dans **MCP endpoint**,
choisir une icône, configurer l’authentification et sélectionner les outils.
Une URL définie dans le manifeste reprend le profil correspondant et son
transport lorsque l’assistant utilise la configuration du déploiement. Les
origines déclarées dans `custom_endpoint_origins` permettent aussi de saisir
un nouveau chemin et de définir l’authentification dans le portail. Une origine
comprend le schéma, l’hôte et le port. Restreindre les sorties réseau du
portail et de la passerelle à ces destinations. Le connecteur démarre
désactivé. **User connections**
affiche les états individuels dans une fenêtre. Supprimer un MCP efface les
connexions, les jetons amont et les tentatives OAuth associées. Les jetons MCP
émis pour le compte restent valides pour
ses autres connecteurs. Dans **Edit MCP**, l’administrateur peut modifier
l’endpoint, le profil, l’authentification et les identifiants. Le remplacement
de la destination, du profil d’accès ou de l’identifiant du portail exige
la confirmation **Reset existing access**. Cette réinitialisation efface
les accès rattachés au MCP. Les utilisateurs le configurent puis l’activent à
nouveau. Si seul le préfixe change, les noms publics des outils reprennent le
nouveau préfixe et les accès sont conservés. Utiliser HTTPS pour
les SaaS et réserver HTTP aux services internes explicitement approuvés.

```yaml
custom_endpoint_origins:
  - http://mcp.example.internal:8080
  - https://mcp.example.internal
oauth_token_origins:
  - https://idp.example.internal
```

Avec cette configuration, **Add MCP** et **Add private MCP** acceptent
`http://mcp.example.internal:8080/mcp`. Le mTLS utilise une URL `https://`.

### Authentification depuis le portail

Dans l’étape **Authentication**, le choix **Shared by the organization**
associe les secrets au MCP. **Configured by each user** associe un jeu de
secrets à chaque compte qui configure le MCP depuis **My connections**.
Chaque compte active ensuite le MCP ; tous les outils disponibles deviennent
immédiatement utilisables. Les secrets récupérables sont chiffrés avec Fernet
dans PostgreSQL. L’administrateur peut remplacer
les secrets partagés dans **Edit MCP**. Un changement de méthode, de portée
ou d’URL OAuth réinitialise les accès après confirmation. Si la nouvelle
configuration utilise un secret partagé, l’administrateur le renseigne
pour enregistrer le changement.

| Méthode | Données à fournir |
| --- | --- |
| **Bearer token** | Jeton transmis dans `Authorization: Bearer …` |
| **OAuth client credentials** | Identifiant client et secret client, URL du token ou document `/.well-known/openid-configuration`, et, si nécessaire, les scopes séparés par des espaces |
| **Mutual TLS** | Certificat client, clé privée PEM sans mot de passe, et CA PEM facultative pour le serveur, avec 16 Kio maximum par fichier |

Pour OAuth, autoriser les provenances du serveur de jetons et de la
découverte dans `oauth_token_origins` et dans les règles de sortie réseau.
Le document de découverte doit correspondre à l’émetteur attendu et
annoncer un endpoint de jeton sur la même origine. Le flux
`client_credentials` obtient un jeton Bearer à partir des identifiants du
client. Utiliser HTTPS pour les justificatifs en production.
[OAuth 2.0 Client Credentials](https://www.rfc-editor.org/rfc/rfc6749.html#section-4.4)
· [OpenID Connect Discovery](https://openid.net/specs/openid-connect-discovery-1_0.html)

Le chargement d’une paire PEM utilise des fichiers privés temporaires sous
`/tmp`, supprimés avant l’ouverture de la connexion. Le serveur MCP est
vérifié avec sa CA et son nom d’hôte. L’authentification mTLS montée depuis
le manifeste reste disponible avec la configuration du déploiement.

### MCP privés par compte

Dans **My connections**, **Add private MCP** ouvre le même assistant pour
les serveurs appartenant à un compte. Le portail vérifie l’origine déclarée
dans `custom_endpoint_origins`, l’origine OAuth si nécessaire et les règles
des outils. Les modes sans authentification, Bearer, OAuth et mTLS sont
disponibles. Pour les trois derniers, le propriétaire enregistre ses propres
justificatifs dans sa fiche de connexion. L’activation du MCP rend ses
outils autorisés disponibles automatiquement.

La passerelle vérifie le propriétaire au moment de la découverte et avant
chaque appel. Le MCP privé reste dans **My connections** pour ce compte.
Le portail attribue un namespace unique. La suppression du MCP ou de son
compte propriétaire efface ses connexions et ses justificatifs.
Le propriétaire peut modifier la destination et le mode d’accès
dans **My connections**. Il confirme la réinitialisation de ses accès avant
d’enregistrer le changement. Les identifiants d’un MCP privé sont attribués
par le portail.

Pour un jeton personnel, l’utilisateur colle sa valeur dans le portail.
Définir `auth.header` comme le nom du header et
`auth.value` comme un format contenant exactement une occurrence de
`{token}`. Exemple pour une authentification Bearer.

```yaml
auth:
  header: Authorization
  value: "Bearer {token}"
```

Un service qui attend le jeton brut sous `X-API-Key` utilise
`header: X-API-Key` et `value: "{token}"`. Si l’amont attend
`Authorization: Basic …`, la valeur peut être `"Basic {token}"` et
l’utilisateur fournit la valeur déjà encodée attendue par le service.
Les headers de routage, ceux du protocole MCP et les assertions d’identité
sont réservés.

Pour imposer un jeton aux utilisateurs autorisés, ajouter `auth.token_file`.
Ce jeton s’applique à la découverte comme aux appels d’outils.

```yaml
auth:
  header: X-API-Key
  value: "{token}"
  token_file: /run/secrets/upstream-token
```

Le jeton configuré est partagé par les utilisateurs autorisés de la passerelle.
Monter son fichier en lecture seule dans les services qui appellent l’amont.
Un manifeste avec `auth.token` contient lui-même le secret et doit être
protégé comme tel. Pour un amont sans jeton, omettre `auth`.
L’activation globale publie le MCP dans le portail. Pour
chaque profil, y compris partagé, anonyme ou mTLS, le compte doit choisir
**Enable** pour accéder au MCP. Tous les outils disponibles sont alors publiés
pour ce compte. Lorsqu’un MCP personnel passe au mode partagé, ses jetons
personnels restent chiffrés. Après activation, la passerelle applique les
paramètres d’authentification du profil.

L’adaptateur `atlassian` ajoute `tools=all` à l’URL Rovo officielle.
L’adaptateur `github` impose l’hôte distant officiel et une variante
`/readonly`. Vérifier que le tenant autorise des jetons personnels avec
les permissions requises avant d’activer l’instance.

### mTLS vers un MCP amont

Configurer `tls` dans l’entrée du MCP et utiliser une URL HTTPS. Le
certificat client et sa clé privée forment une paire obligatoire. Les
chemins sont absolus à l’intérieur du conteneur. Exemple de manifeste
pour un service qui authentifie la passerelle avec son certificat client.

```yaml
version: 1
upstreams:
  - id: secure-inventory
    namespace: secure-inventory
    url: https://inventory.platform.svc.cluster.local:8443/mcp
    tls:
      client_cert_file: /run/secrets/upstream-inventory/client.pem
      client_key_file: /run/secrets/upstream-inventory/client.key
      ca_file: /run/secrets/upstream-inventory/server-ca.pem
    allowed_tools: [{name: get_asset}]
```

Le client vérifie le certificat serveur et l’hôte de l’URL. Si `ca_file`
est renseigné, son bundle PEM constitue l’ensemble des autorités
approuvées pour cet amont. En l’absence de ce champ, le client utilise
le magasin d’autorités par défaut du runtime.
[Transport HTTP personnalisé FastMCP](https://gofastmcp.com/docs/clients/transports#custom-http-client)

Le bloc `auth` peut s’ajouter au bloc `tls` si le MCP exige également un
jeton système. Dans ce cas, le manifeste référence le fichier du jeton via
`auth.token_file`.
L’exploitation déploie le certificat client et sa clé privée PEM sans
phrase de passe dans des volumes `Secret` en lecture seule. Donner les
droits de lecture au processus MCP et au portail qui teste les connexions
et explore les outils. Les fichiers du certificat restent hors de
PostgreSQL. La fiche utilisateur indique **No user authentication**.
L’administration indique **Client certificate managed by your organization**.

Les connexions amont nouvellement ouvertes lisent les fichiers montés.
Lors d’une rotation, vérifier la nouvelle paire et la chaîne de confiance
sur l’amont, puis effectuer le déploiement progressif des manifests et
des montages mis à jour. Pour un changement d’autorité, prévoir la
coexistence des autorités pendant la transition lorsque l’infrastructure
le permet. Vérifier la découverte et un appel en lecture seule après le
déploiement.

Le port privé `trusted-header` utilise une configuration distincte pour
authentifier les clients **entrants** de la passerelle. Dans Compose,
l’inventaire sécurisé est disponible en interne à
`https://secure-inventory:8443/mcp`. Les processus du portail et de la
passerelle utilisent le certificat client de démonstration monté en
lecture seule. L’inventaire HTTP reste disponible séparément.

Le job Compose conserve les paires de certificats de démo existantes au
redémarrage. Pour remplacer des certificats expirés, arrêter les services
mTLS et leurs clients pendant la rotation.

```sh
docker compose stop portal mcp mcp-trusted demo-source secure-inventory
docker compose run --rm --no-deps demo-certs python -m code_mode_gateway.demo_setup --rotate
docker compose up --wait
```

### Classer les MCP dans le portail

Les administrateurs peuvent choisir ou modifier l’icône dans **MCP Catalog**.
Ouvrir le menu **MCP icon** pour voir les choix. Le champ **Search icons**
filtre les icônes par nom et par mot-clé. Par exemple, `sql` affiche
**Database** et `command` affiche **Terminal**.
Pour un MCP importé, `icon: terminal` dans le manifeste définit l’icône initiale.
Le choix **Automatic** reprend l’icône par défaut de la fiche.

Les tags se modifient dans **MCP Catalog**. La clé facultative `tags` de
chaque entrée `upstreams` du manifeste renseigne les tags lors de l’import.
Par exemple, `tags: [Development, Issue tracking]` affiche deux tags dans
la fiche du MCP. Une entrée accepte jusqu’à douze tags distincts de quarante
caractères maximum chacun.

Dans **My connections**, la recherche consulte les noms, descriptions et tags
ainsi que le type et l’état de la connexion. L’utilisateur peut combiner le
texte avec les filtres **Tag**, **Authentication** et **Status**.

### Choisir les outils exposés

Depuis la suppression de l’activation individuelle des outils, la migration
initiale `20261206_01` ne crée plus la table `enabled_tools`. Pour retrouver
le schéma actuel, utiliser une nouvelle base de développement et appliquer
`alembic upgrade head`. Une base déjà à cette révision ne rejoue pas la
migration et conserve l’ancienne table inutilisée.

`allowed_tools` accepte des noms amont exacts, des groupes sous `names` et
des expressions régulières sous `regex`. Utiliser une forme par entrée.
Les regex s’appliquent au nom amont complet de l’outil. Le moteur
rejette les expressions non prises en charge, comme les lookaheads et les
références arrière, au chargement du YAML ou à l’enregistrement Web. CodeMode expose les outils
annoncés en lecture seule par le MCP amont et dont le schéma est valide.

Les outils sont publiés sous la forme `namespace___outil`, par exemple
`secure-inventory___get_asset`. Le serveur MCP amont reçoit son nom d’origine
`get_asset` lors de l’appel.

```yaml
allowed_tools:
  - name: list_projects
  - names: [get_issue, list_issues]
  - regex: 'get_[a-z_]+_details'
  - name: get_repository
```

L’explorateur du portail interroge la même réponse `tools/list` que la
passerelle. **Tool status** affiche les outils **Available** par défaut.
Choisir **Excluded** pour consulter les outils exclus, ou **All tools**
pour afficher les deux sections avec une pagination commune. Le filtre se
combine avec la recherche. Un outil est disponible seulement
s’il correspond à `allowed_tools`, annonce explicitement une lecture non
destructive, possède un nom public valide, des schémas valides et ne révèle
aucun justificatif. Dès que la connexion est active, tous les outils disponibles
sont publiés automatiquement.

Les outils exclus restent consultables pour diagnostiquer le catalogue amont,
mais ils ne sont jamais publiés par la passerelle ni exécutables. L’explorateur
indique leurs motifs d’exclusion. Il conserve les aperçus de schéma valides et
bornés. Lorsque les deux aperçus sont présents, ouvrir **Input schema** ou
**Output schema** ouvre les deux. Les schémas invalides et les métadonnées
sensibles sont masqués.
L’accès à l’explorateur nécessite une connexion activée par le compte. Les
MCP personnels exigent également un jeton enregistré. L’explorateur consulte
les définitions amont avec `tools/list`.

Le compteur inclut les comptes non suspendus dont la connexion est activée,
avec un jeton enregistré pour les MCP qui en exigent un. Désactiver la
connexion retire immédiatement tous ses outils disponibles des deux entrées de
la passerelle et du profil `search-only`, y compris pour les appels suivants
d’un bloc CodeMode en cours.

Lister les noms d’outils de lecture candidats avec un justificatif du tenant
pilote lu depuis un fichier temporaire à permissions restreintes. Vous
pouvez aussi préciser les noms exacts à vérifier en fin de commande.

```sh
uv run --locked code-mode-catalog --manifest /chemin/catalogue.yaml \
  --token-file /chemin/jeton-pilote github
```

Le flag `--token-file` s’applique uniquement aux connexions personnelles.
Le catalogue inspecte les MCP sans jeton personnel directement depuis le
manifeste. Pour un MCP en mTLS, rendre les chemins de certificats disponibles
dans l’environnement qui exécute la commande.
Activer une instance à jeton personnel via l’administration après relecture
du YAML. Tester l’authentification et les permissions du jeton sur les
tenants autorisés avant mise en production. Suspendre les comptes sortants
dans CodeMode. Le Bearer est vérifié localement et survit à
l’expiration de la session OIDC du portail.

[Catalogue Rovo](https://developer.atlassian.com/cloud/rovo-mcp/guides/supported-tools/),
[Serveur MCP GitHub](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md#remote-mcp-toolsets)
