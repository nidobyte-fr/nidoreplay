# NidoReplay

Les replays de France TV et d'Arte et le programme TV de la TNT au même endroit, avec
téléchargement automatique des nouveaux épisodes, rangés pour Plex, Emby ou Jellyfin. **Bêta.**

*Self-hosted French TV guide and catch-up browser (France Télévisions, Arte), with automatic downloads.*

- **Replays** de France 2, 3, 4, 5, franceinfo et Arte : les derniers en ligne, jour par jour, ou par programme
- **Programme TV** de toutes les chaînes de la TNT sur une semaine
- **Abonnements** à un programme ou à une recherche : mots à garder ou à écarter, durée, jours et heures
- **Alertes** au choix pour chaque programme : épisode programmé à la télé, rappel, nouveau replay, téléchargement
- **Notifications** : téléphone ou ordinateur (push), Home Assistant et MQTT
- **Rangement** : dossier au choix, noms de fichiers reconnus par les serveurs multimédias
- **Plex, Emby et Jellyfin** : leur bibliothèque est mise à jour après chaque téléchargement
- **Journal** : tout ce que l'app a fait, et quand

Les replays protégés par DRM (TF1+, M6+ et une partie des films) ne sont pas
téléchargeables : NidoReplay ne contourne aucune protection. Usage strictement personnel.

## Installer

Chez soi, de quatre façons :

| | |
|---|---|
| **Application Windows** | `NidoReplay-Setup`, dans les [versions publiées](https://github.com/nidobyte-fr/nidoreplay/releases), pour Windows 10 et 11 en 64 bits : une fenêtre, sans serveur ni mot de passe |
| **Add-on Home Assistant** | dépôt [hassio-addons](https://github.com/nidobyte-fr/hassio-addons) |
| **Docker** | `docker compose up -d`, image `ghcr.io/nidobyte-fr/nidoreplay` (`amd64`, `aarch64`) |
| **Votre serveur** | `python start.py`, avec Python 3.11 ou plus récent et FFmpeg |

Le détail, les réglages et la mise à jour sont dans [DOCS.md](DOCS.md).

Licence [MIT](LICENSE), © Nidobyte.
