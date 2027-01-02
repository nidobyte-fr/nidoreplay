# Changelog

## 0.4.6

- Mise à jour de yt-dlp plus sûre : le fichier téléchargé est contrôlé, et l'ancienne version reste en place si la
  nouvelle ne démarre pas.
- Nouvelle installation possible : une application Windows, dans sa propre fenêtre, sans serveur ni mot de passe.
  L'installateur est joint à cette version. Il n'est pas encore signé : Windows ou votre antivirus peut afficher un
  avertissement.

## 0.4.5

- Corrigé : sur Android, l'icône des notifications montre l'écran de NidoReplay au lieu d'un carré vide.
- Corrigé : Home Assistant ne prend plus l'arrêt de l'app pour un plantage.

## 0.4.4

- Plex, Emby et Jellyfin : connectez votre serveur dans les réglages, et sa bibliothèque est analysée après
  chaque téléchargement.
- Journal : un nouvel onglet montre 90 jours d'actions, dont les vidéos supprimées par un autre logiciel.
- Épisodes en attente : l'heure prévue du téléchargement est affichée partout, et annoncée après **Vérifier**.
- Dates expliquées : mise en ligne par la chaîne, découverte par NidoReplay, téléchargement.
- Corrigé : un dossier de série supprimé, par exemple par Plex, est recréé au téléchargement suivant. Rien n'est
  créé si le partage réseau semble absent, pour ne pas remplir le disque du système.
- Corrigé : la liste des téléchargements suit l'ordre dans lequel ils seront faits.

## 0.4.3

- Installation sans conteneur : avec un Python trop ancien, `start.py` indique la version nécessaire au lieu de s'arrêter sur une erreur.
- Rien ne change dans l'add-on Home Assistant ni dans l'image Docker.

## 0.4.2

- NidoReplay a son propre dépôt : https://github.com/nidobyte-fr/nidoreplay. L'add-on Home Assistant garde
  ses réglages et ses données.
- Installation sans conteneur, sur votre propre serveur : `python start.py`.
- Docker : `docker-compose.yml` utilise l'image publiée, sans la construire sur votre machine.

## 0.4.1

- Passages à la télé : soyez averti dès qu'un nouvel épisode est programmé, dans un seul message par
  programme.
- Rappel télé au choix : la veille, le matin même, ou de 5 minutes à 3 heures avant.
- Téléchargements annoncés en un seul message par série : « 3 nouveaux épisodes téléchargés ».
- Chaque abonnement choisit ses alertes : épisode programmé, rappel télé (avec son propre moment), nouveau
  replay, épisodes téléchargés.
- Dates en clair dans les messages : « demain à 20:45 », « jeudi 7 janvier à 20:45 ».
- MQTT : nouveau type `programme` pour un passage qui apparaît dans le guide.

## 0.4.0

- Suivre un programme sans le télécharger : soyez averti d'une nouvelle sortie en ligne, avant un passage
  à la télé, ou des deux. Le téléchargement devient une case à cocher de l'abonnement.
- Suivre une émission de n'importe quelle chaîne de la TNT depuis le programme TV.
- Le prochain passage à la télé s'affiche sur chaque abonnement, et une étoile marque les programmes
  suivis dans la grille.
- Notifications, à activer dans les réglages : sur le téléphone ou l'ordinateur (push), par les services
  `notify` de Home Assistant, ou par MQTT. Un tableau choisit ce que chaque destination reçoit.
- MQTT : un événement pour vos automatisations, et deux capteurs (dernier épisode téléchargé et prochaine
  diffusion), créés tout seuls dans Home Assistant.
- L'add-on demande maintenant l'accès à l'API de Home Assistant et au broker MQTT, pour ces envois seulement.

## 0.3.5

- Une vidéo déplacée ou renommée dans le dossier de sa série est retrouvée, au lieu d'être annoncée supprimée.
- Partage réseau absent : « Dossier inaccessible » au lieu de « Fichier supprimé ».
- Téléchargements : tri par date de téléchargement, titre, date de diffusion, taille ou état.

## 0.3.4

- La page s'ouvre sur les replays : dernières vidéos de toutes les chaînes, jour par jour.
- Bouton **Télécharger** directement sous chaque vidéo.
- Le programme TV s'ouvre sur le moment de la journée en cours.
- Nouvel onglet **Mes vidéos** : tout ce qui occupe le disque, série par série, même sans abonnement.
- **Regarder** : lecture des vidéos téléchargées dans la page, avec leurs sous-titres.
- Les vidéos sont toujours enregistrées en MP4, quel que soit le format envoyé par la chaîne.
- Les fichiers incomplets d'un téléchargement annulé ou abandonné sont effacés ; ceux qui restent d'une
  version précédente sont signalés dans **Mes vidéos**.

## 0.3.3

- Sécurité : une page piégée ne peut plus bloquer la lecture du catalogue.
- Accès par le port direct : signature de connexion renforcée. Il faut se reconnecter une fois.
- Installé depuis la branche `dev`, NidoReplay s'appelle « NidoReplay (dev) » et affiche un repère « DEV ».
- L'en-tête ne déborde plus sur les très petits écrans.

## 0.3.2

- Sur téléphone, les onglets passent en bas de l'écran, en icônes.
- Heures de vérification : un champ par heure, au lieu d'une liste à taper.
- Page installable sur un téléphone quand elle est ouverte par son accès direct en HTTPS.
- Bouton À propos (version, licence, bibliothèques), copyright en bas de page et icône d'onglet.

## 0.3.1

- Une vignette qui ne se charge pas laisse un fond neutre au lieu d'une icône d'image cassée.

## 0.3.0

- **Docker : la page est maintenant sur le port 8102** au lieu de 8099. Pour garder l'ancien, remettez
  `8099:8099` dans `docker-compose.yml`. Rien ne change dans Home Assistant.
- Interface en français et en anglais, avec un bouton de langue dans l'en-tête.
- Home Assistant : accès direct facultatif à la page par un port, fermé par défaut et protégé par la
  nouvelle option `admin_password`.

## 0.2.0

- Bouton **Dossier** sur chaque abonnement : vidéos déjà présentes dans le dossier de la série, avec
  leur taille et leur date, même déposées par un autre outil. Elles peuvent y être supprimées.
- Ces vidéos sont aussi affichées à la création d'un abonnement, et lors du choix d'un dossier.
- Si le dossier choisi porte déjà le nom de la série, les épisodes y sont rangés directement au lieu
  d'un sous-dossier du même nom. Un dossier existant est réutilisé même si sa casse diffère.
- Bouton jour/nuit et lien vers GitHub dans l'en-tête.

## 0.1.3

- Réglages et documentation : retrait des indications sur la suppression après lecture, que l'add-on ne
  gère pas.

## 0.1.2

- Suppression d'une vidéo depuis l'onglet Téléchargements, avec confirmation : le fichier et ses
  sous-titres sont effacés, l'épisode n'est pas repris. Les autres lignes se retirent de la liste.
- Extraits et bandes-annonces reconnus aussi par leur titre, et masqués dans le catalogue.
- Réglage **Durée minimale** (5 minutes par défaut) pour tous les abonnements, contrôlé avec la durée
  réelle avant de télécharger.

## 0.1.1

- Abonnement : les plus récents ou tous les épisodes **qui manquent**. Ce qui est déjà dans le dossier
  de la série (même numéro, date ou titre) n'est pas repris.
- Bouton **Rattraper** dans les épisodes d'un abonnement : prend ce qui manque parmi les derniers.
- Bouton **Télécharger automatiquement** directement sur la vignette d'un programme ; dans une
  recherche, les programmes passent avant les épisodes.
- Les erreurs des catalogues sont écrites dans le journal.

## 0.1.0

- Première version : catalogue de replay de France Télévisions et d'Arte, programme TV des chaînes
  de la TNT, abonnements à un programme ou à une recherche, vérification et téléchargement
  planifiés, rangement pour Plex, Emby et Jellyfin.
