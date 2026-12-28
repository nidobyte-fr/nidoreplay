# Changelog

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
