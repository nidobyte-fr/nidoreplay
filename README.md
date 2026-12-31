# NidoReplay (add-on Home Assistant)

Les replays de France TV et d'Arte et le programme TV de la TNT au même endroit, avec
téléchargement automatique des nouveaux épisodes, rangés pour Plex, Emby ou Jellyfin.

*Self-hosted French TV guide and catch-up browser (France Télévisions, Arte), with automatic downloads.*

- **Replays** de France 2, 3, 4, 5, franceinfo et Arte : les derniers en ligne, jour par jour, ou par programme
- **Programme TV** de toutes les chaînes de la TNT sur une semaine
- **Abonnements** à un programme ou à une recherche : mots à garder ou à écarter, durée, jours et heures
- **Suivi sans téléchargement** : averti d'une sortie en ligne ou avant un passage à la télé, sur toutes les chaînes de la TNT
- **Notifications** : téléphone ou ordinateur (push), Home Assistant et MQTT
- **Rangement** : dossier au choix, noms de fichiers reconnus par les serveurs multimédias

Les replays protégés par DRM (TF1+, M6+ et une partie des films) ne sont pas
téléchargeables : l'add-on ne contourne aucune protection. Usage strictement personnel.

Architectures : `amd64`, `aarch64`. Fonctionne aussi en Docker sans Home
Assistant. Voir [DOCS.md](DOCS.md).
