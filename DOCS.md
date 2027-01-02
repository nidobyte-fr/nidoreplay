# NidoReplay

## Installer

Les réglages sont les mêmes partout : des variables d'environnement, décrites dans
[.env.example](.env.example). `NIDOREPLAY_PASSWORD` est obligatoire hors Home Assistant.

### Add-on Home Assistant

Ajoutez le dépôt [nidobyte-fr/hassio-addons](https://github.com/nidobyte-fr/hassio-addons) à la boutique,
puis installez NidoReplay. La page s'ouvre depuis le panneau latéral, sans mot de passe. Pour l'ouvrir
aussi par une adresse à part, définissez **admin_password** dans la configuration, puis donnez un numéro
au port 8099 dans la partie **Réseau**.

### Docker

1. Récupérez `docker-compose.yml` et `.env.example`.
2. Copiez `.env.example` sous le nom `.env`, puis indiquez le mot de passe et `MEDIA`, le dossier de vos séries.
3. Lancez `docker compose up -d`. La page est sur le port 8102.

### Sur votre serveur, sans conteneur

NidoReplay est une application web Python (ASGI). Elle ne vise aucun système en particulier ; il faut
Python 3.11 ou plus récent, et [FFmpeg](https://ffmpeg.org) accessible dans le `PATH`.

1. Téléchargez une [version publiée](https://github.com/nidobyte-fr/nidoreplay/releases), ou clonez le dépôt.
2. Copiez `.env.example` sous le nom `.env`, puis indiquez le mot de passe et `NIDOREPLAY_ROOTS`, les
   dossiers où l'app peut ranger des vidéos.
3. Lancez `python start.py` : il installe les dépendances dans `.venv`, puis démarre la page sur
   `http://127.0.0.1:8102`.

Le démarrage automatique, l'utilisateur système et le proxy restent à votre choix. Pour un gestionnaire de
services, la commande est `python start.py`, à lancer dans n'importe quel dossier. Pour utiliser votre
propre serveur ASGI, le module est `app.main:app`, avec **un seul** processus ; `python start.py --prepare`
installe sans démarrer et affiche la commande complète.

### Application Windows

Pour se servir de NidoReplay sur un seul ordinateur, sans rien héberger. Téléchargez `NidoReplay-Setup`
dans les [versions publiées](https://github.com/nidobyte-fr/nidoreplay/releases) et lancez-le, sous
Windows 10 ou 11 en 64 bits : Python et FFmpeg sont inclus, les droits d'administrateur ne sont pas demandés.
L'installateur n'est pas signé : si Windows affiche un avertissement, choisissez **Informations
complémentaires**, puis **Exécuter quand même**.

- NidoReplay s'ouvre dans sa propre fenêtre, sans mot de passe. Il n'est pas joignable par le réseau.
- Les vidéos vont dans `Vidéos\NidoReplay`. Choisissez un autre dossier, ou un partage réseau, dans les réglages.
- La croix range la fenêtre près de l'horloge, et les téléchargements prévus continuent. Un clic droit sur
  l'icône permet de **Quitter**.
- **Démarrer avec Windows** se choisit à l'installation, puis dans les réglages ou par un clic droit sur l'icône.
- Rien n'est vérifié quand l'ordinateur est éteint ou en veille : la vérification manquée se fait au retour.
- Les notifications sont celles de Windows. Home Assistant et MQTT ne sont pas proposés.

Cette forme s'ajoute aux trois installations communes aux apps Nidobyte, et vise un seul système : c'est un
écart voulu, pour les personnes qui n'hébergent rien. Le code de l'app est le même ; ce qui est propre à Windows est
dans le dossier `windows`, où `construire.py` fabrique l'installateur.

### Accès depuis Internet

Passez par un proxy HTTPS, jamais par le port directement. Les liens de la page sont relatifs : un
sous-dossier convient aussi. Dix mots de passe faux en cinq minutes bloquent la connexion.

## Mettre à jour

- **Add-on** : depuis la boutique.
- **Application Windows** : lancez le nouvel installateur par-dessus. Abonnements et réglages sont gardés.
- **Docker** : récupérez le nouveau `docker-compose.yml`, puis `docker compose up -d`.
- **Serveur** : remplacez les fichiers par ceux de la nouvelle version, en gardant `.env` et `data`, puis
  relancez `python start.py`. Les dépendances sont mises à jour si besoin.

## Sauvegarder

Abonnements, historique et réglages tiennent dans un seul dossier : `/data` dans l'add-on, inclus dans les
sauvegardes de Home Assistant, `data` en Docker et sur un serveur (`NIDOREPLAY_DATA` pour en changer), `%LOCALAPPDATA%\NidoReplay` sous Windows.
Arrêtez l'app avant de le copier. Il passe d'une installation à l'autre ; les dossiers de destination sont
alors à choisir à nouveau si leurs chemins changent. Vos vidéos sont dans vos propres dossiers.

## Démarrer

1. Ajoutez le partage de vos séries dans Home Assistant : **Paramètres > Système > Stockage >
   Ajouter un stockage réseau**, usage **Média**, avec un compte qui peut y écrire.
2. Ouvrez **NidoReplay** dans le panneau latéral, puis **Réglages > Dossier des séries**.
3. Dans **Replays**, choisissez une chaîne, **Programmes**, puis **Télécharger automatiquement**.

## Replays et programme TV

**Replays** s'ouvre sur les dernières vidéos de toutes les chaînes, classées par jour. Choisissez une
chaîne pour voir aussi la liste de ses programmes, ou cherchez un titre. Une vidéo se télécharge en un
clic, sans abonnement.

**Programme TV** montre la grille de la TNT, de la veille à la semaine suivante, ouverte sur le moment
de la journée. **Trouver en replay** cherche l'émission sur les chaînes prises en charge.

## Abonnements

Un abonnement suit un programme, ou une recherche (vidéos dont le titre correspond, et épisodes des
programmes trouvés). L'aperçu montre les épisodes en ligne et ceux qui seront pris.

| Réglage | Effet |
|---|---|
| Épisodes à prendre | seulement les prochains, les plus récents qui manquent, ou tous ceux qui manquent |
| Garder / écarter si le titre contient | mots ou expressions séparés par des virgules |
| Durée minimale | écarte les vidéos plus courtes ; vide : celle des réglages |
| Dossier, jours, heures | propres à l'abonnement, sinon ceux des réglages |

Un épisode **manque** s'il n'est pas dans le dossier de la série : les fichiers sont reconnus par leur
numéro (`S01E02`, `1x02`), leur date ou leur titre, même déposés par un autre outil. Un épisode que
NidoReplay a déjà téléchargé puis que vous avez supprimé ne compte pas comme manquant. Pour un
abonnement existant, **Épisodes > Rattraper** reprend ce qui manque parmi les derniers.

Les extraits et bandes-annonces ne sont jamais pris : ils sont reconnus par le type que donne la chaîne,
par leur titre et par la **durée minimale** des réglages (5 minutes par défaut). Ils restent
téléchargeables à la main. Une rediffusion d'un épisode déjà vu passer est
ignorée. Si un catalogue ne répond pas, il est relu une demi-heure plus tard.

## Téléchargements

Un à la fois, avec trois essais. La **plage de téléchargement** des réglages s'applique aux
abonnements ; une vidéo demandée à la main part tout de suite. Le fichier est préparé dans un dossier
caché `.nidoreplay` à côté de la destination, puis déplacé une fois complet.

Le dossier choisi est celui qui contient vos séries : un sous-dossier par série y est utilisé ou créé.
Vous pouvez aussi choisir directement le dossier de la série, s'il porte son nom. Supprimé entre-temps, par
exemple par un serveur multimédia qui efface les vidéos vues, il est recréé au téléchargement suivant. Il ne
l'est pas si son dossier parent est absent ou vide : le partage réseau est peut-être débranché, et la vidéo
remplirait le disque du système. Il ne l'est pas non plus s'il est directement dans `/media` ou `/share`.

Rangement : `Série/Season 01/Série - S01E02 - Titre.mp4`, ou la date de diffusion quand l'épisode
n'est pas numéroté : `Série/Season 2026/Série - 2026-12-27 - Titre.mp4`.

Les vidéos sont toujours enregistrées en `.mp4`. L'image et le son ne sont pas réencodés : ils gardent la
qualité de la chaîne. Si elle propose plusieurs encodages à la même définition, H.264 et AAC sont
choisis, car ce sont les plus largement lus.

La liste se trie par date de téléchargement, titre, date de mise en ligne, taille ou état ; la flèche inverse
l'ordre. Ce qui est en cours ou en attente reste en tête. Les 200 lignes les plus récentes sont affichées.

Vous pouvez déplacer ou renommer une vidéo dans le dossier de sa série : elle est retrouvée par son nom,
sinon par son numéro d'épisode, sa date ou son titre. Ailleurs, elle est indiquée **N'est plus dans le dossier**.

### Les dates d'un épisode

- **En ligne** : jour où la chaîne a mis le replay en ligne.
- **Repéré** (l'œil) : première fois que NidoReplay l'a vu, lors d'une vérification.
- **Téléchargé** : fin du téléchargement. **Téléchargement prévu** pour un épisode qui attend.

Une date écrite dans le titre vient de la chaîne, souvent celle du passage à la télé : un feuilleton peut être
en ligne plusieurs jours avant.

## Mes vidéos

Cet onglet montre tout ce que NidoReplay a rangé sur le disque, série par série, de la plus lourde à la
plus légère, avec la place occupée et la place libre. Une série y reste tant qu'il y a des fichiers, même
sans abonnement ou après un changement de dossier dans les réglages. Les vidéos déposées par un autre
outil dans le dossier d'une de ces séries y sont aussi ; les autres dossiers ne sont pas parcourus.

**Regarder** lit la vidéo dans la page, avec ses sous-titres. Le fichier est envoyé tel quel, sans
conversion : c'est le navigateur qui sait, ou non, lire son format. S'il refuse, la page le dit.
**Ouvrir à part** lit la vidéo dans un nouvel onglet.

**Restes de téléchargements** n'apparaît que s'il existe des fichiers incomplets que plus aucun
téléchargement n'utilise. **Tout effacer** les supprime. Un téléchargement annulé, ou abandonné après
trois essais, efface les siens tout seul.

## Suppression

Dans **Mes vidéos** et **Téléchargements**, **Supprimer** efface le fichier et ses sous-titres, après
confirmation.

**Dossier**, sur un abonnement, montre toutes les vidéos présentes dans le dossier de la série et
permet aussi de les supprimer.

Un épisode supprimé, ici ou directement dans le dossier, n'est pas téléchargé à nouveau.

## Suivre sans télécharger

Un abonnement peut télécharger les nouveaux épisodes, avertir, ou les deux. Pour chaque programme,
choisissez les annonces voulues : nouvel épisode programmé à la télé, rappel avant le passage (au moment
choisi dans les réglages, ou à un moment propre au programme), nouveau replay, épisodes téléchargés.

Depuis **Replays**, ouvrez un programme puis **Être averti**. Depuis **Programme TV**, ouvrez une émission
puis **Suivre** : c'est possible sur toutes les chaînes du guide, mais seulement pour les passages à la télé.

Le passage à la télé est trouvé par le titre. Si le guide en emploie un autre, indiquez-le dans **Titre
dans le programme TV**. Un titre d'un seul mot doit être exact. Le guide est relu une fois par jour et
couvre environ une semaine. La rediffusion d'un épisode déjà annoncé ne l'est pas à nouveau, si le guide
donne de quoi la reconnaître.

## Notifications

Dans **Réglages > Notifications**, un tableau dit qui reçoit quoi. Chaque ligne est une destination, chaque
colonne un type d'annonce. Rien n'est envoyé par défaut. **Envoyer un essai** vérifie les notifications des
appareils et de Home Assistant.

| Annonce | Quand | Pour |
|---|---|---|
| **Programmé** | un nouveau passage apparaît dans le guide, relu une fois par jour | abonnements qui le demandent |
| **Rappel télé** | la veille à 19 h, le jour même à 9 h, ou de 5 minutes à 3 heures avant | abonnements qui le demandent |
| **Replay** | un nouveau replay est en ligne | abonnements qui le demandent |
| **Téléchargé** | les épisodes sont dans votre dossier | téléchargements à la main, et abonnements sauf choix contraire |

Plusieurs épisodes d'un même programme tiennent dans un seul message. Les téléchargements d'une série sont
annoncés quand il n'en reste plus à prendre, au plus tard après trois heures. Ce qui est déjà dans le guide
quand vous commencez à suivre un programme n'est pas annoncé comme nouveau. Une émission quotidienne donne
environ un message **Programmé** par jour, puisque le guide avance d'un jour à la fois.

- **Cet appareil** : notification du navigateur, même quand la page est fermée. La page doit être
  ouverte en HTTPS, de préférence par son accès direct. Sur iPhone et iPad, ajoutez-la d'abord à l'écran
  d'accueil. À activer sur chaque appareil.
- **Home Assistant** : une ligne par service `notify`, dont l'application Home Assistant de
  chaque téléphone. Seulement dans l'add-on.
- **MQTT** : crée un appareil NidoReplay dans Home Assistant. Le broker est celui que Home Assistant
  annonce, comme Mosquitto. Tout décocher retire l'appareil.

Les notifications du navigateur passent par le service de son éditeur (Google, Mozilla, Apple ou
Microsoft), chiffrées. L'image est chargée depuis le site de la chaîne.

## Plex, Emby et Jellyfin

Dans **Réglages > Serveurs multimédias**, connectez votre serveur avec son adresse et sa clé. Après un
téléchargement, NidoReplay lui demande d'analyser sa bibliothèque, et l'épisode y apparaît. Quand plusieurs
épisodes d'une série se suivent, une seule demande part à la fin, au plus tard dix minutes après le premier.

- **Plex** : le [jeton](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)
  du compte propriétaire. Une fois connecté, vous pouvez choisir la bibliothèque à analyser.
- **Emby et Jellyfin** : une clé API, créée dans leur tableau de bord. Toutes les bibliothèques sont analysées.

Le serveur doit voir le dossier où NidoReplay range les vidéos. S'il ne répond pas, trois nouveaux essais
suivent en une demi-heure environ. Son adresse peut être sur le réseau local, puisque c'est là que se trouve un
serveur multimédia : NidoReplay n'y envoie que ces demandes, sans suivre de redirection.

## Journal

L'onglet **Journal** garde 90 jours d'actions : vérifications, téléchargements, échecs, fichiers supprimés ou
déplacés, même par un autre logiciel, notifications et demandes aux serveurs. Une suppression faite ailleurs
est notée quand la page est ouverte, à l'heure où NidoReplay la constate.

## MQTT dans Home Assistant

| Entité | Contenu | Sujet |
|---|---|---|
| Événement **Programme suivi** | `programme`, `bientot`, `en_ligne` ou `telecharge`, un par épisode, avec les détails en attributs | `nidoreplay/programme` |
| Capteur **Dernier épisode téléchargé** | nom, fichier et taille | `nidoreplay/dernier` |
| Capteur **Prochaine diffusion** | date et heure, chaîne et titre ; les dix prochaines dans l'attribut `a_venir` | `nidoreplay/prochaine` |

Les types cochés pour MQTT déclenchent l'événement ; les deux capteurs sont toujours là. **Prochaine diffusion**
compte tous les abonnements actifs.

Exemple d'automatisation (vérifiez le nom de l'entité chez vous) :

```yaml
triggers:
  - trigger: state
    entity_id: event.nidoreplay_programme_suivi
    not_from: unavailable
conditions:
  - "{{ trigger.to_state.attributes.event_type == 'bientot' }}"
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.to_state.attributes.serie }} sur {{ trigger.to_state.attributes.chaine }}"
```

## DRM

Un replay protégé est marqué **Protégé (DRM)** et n'est jamais retenté. C'est le cas de TF1+ et de M6+,
et parfois de films ou séries de France TV.

## Quand une chaîne change son site

Les catalogues lus ne sont pas documentés par les chaînes et peuvent changer. Si les téléchargements
échouent, essayez **Réglages > yt-dlp > Mettre à jour**. Si c'est le catalogue, une mise à jour de
NidoReplay est nécessaire.

## Installer sur un téléphone

Ouvrez la page par son accès direct en HTTPS (pas depuis le panneau de Home Assistant), puis, dans le
menu du navigateur, choisissez **Installer l'application** ou **Ajouter à l'écran d'accueil**.

## Vie privée

Les vignettes des programmes sont chargées par votre navigateur depuis les sites des chaînes, qui
voient donc son adresse IP. La page fonctionne aussi sans elles.

La clé d'un serveur multimédia est gardée dans le dossier de données, donc dans ses sauvegardes. Elle n'est
jamais affichée, et n'est envoyée qu'à ce serveur.

## Sources

Téléchargement par [yt-dlp](https://github.com/yt-dlp/yt-dlp) et [FFmpeg](https://ffmpeg.org), guide
par [xmltvfr.fr](https://xmltvfr.fr).
