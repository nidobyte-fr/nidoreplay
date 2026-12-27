# NidoReplay

## Démarrer

1. Ajoutez le partage de vos séries dans Home Assistant : **Paramètres > Système > Stockage >
   Ajouter un stockage réseau**, usage **Média**, avec un compte qui peut y écrire.
2. Ouvrez **NidoReplay** dans le panneau latéral, puis **Réglages > Dossier des séries**.
3. Dans **Catalogue**, choisissez un programme, puis **Suivre ce programme**.

## Abonnements

Un abonnement suit un programme, ou une recherche (vidéos dont le titre correspond, et épisodes des
programmes trouvés). L'aperçu montre les épisodes en ligne et ceux qui seront pris.

| Réglage | Effet |
|---|---|
| Épisodes à prendre | seulement les prochains, les derniers en ligne, ou tous |
| Garder / écarter si le titre contient | mots ou expressions séparés par des virgules |
| Durée minimale | écarte les vidéos plus courtes, quand la durée est connue |
| Dossier, jours, heures | propres à l'abonnement, sinon ceux des réglages |

Les extraits et bandes-annonces ne sont jamais pris. Une rediffusion d'un épisode déjà vu passer est
ignorée. Si un catalogue ne répond pas, il est relu une demi-heure plus tard.

## Téléchargements

Un à la fois, avec trois essais. La **plage de téléchargement** des réglages s'applique aux
abonnements ; une vidéo demandée à la main part tout de suite. Le fichier est préparé dans un dossier
caché `.nidoreplay` à côté de la destination, puis déplacé une fois complet.

Rangement : `Série/Season 01/Série - S01E02 - Titre.mp4`, ou la date de diffusion quand l'épisode
n'est pas numéroté : `Série/Season 2026/Série - 2026-12-27 - Titre.mp4`.

## Suppression après lecture

Laissez-la à votre serveur multimédia. Dans Plex : la série, **Modifier > Avancé > Supprimer les
épisodes après lecture**. Plex doit pouvoir écrire dans le dossier et seules les lectures du compte
administrateur comptent. Un épisode supprimé n'est pas téléchargé à nouveau.

## DRM

Un replay protégé est marqué **Protégé (DRM)** et n'est jamais retenté. C'est le cas de TF1+ et de M6+,
et parfois de films ou séries de France TV.

## Quand une chaîne change son site

Les catalogues lus ne sont pas documentés par les chaînes et peuvent changer. Si les téléchargements
échouent, essayez **Réglages > yt-dlp > Mettre à jour**. Si c'est le catalogue, une mise à jour de
l'add-on est nécessaire.

## Docker sans Home Assistant

Voir `docker-compose.yml` : définissez `NIDOREPLAY_PASSWORD` et le volume de vos séries sur `/media`.

## Sources

Téléchargement par [yt-dlp](https://github.com/yt-dlp/yt-dlp) et [FFmpeg](https://ffmpeg.org), guide
par [xmltvfr.fr](https://xmltvfr.fr).
